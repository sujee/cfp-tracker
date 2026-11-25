"""Discover official recording collections with cached, resumable network requests."""
from __future__ import annotations

import datetime
import hashlib
import html
import json
import re
import subprocess
import time
import threading
import urllib.error
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit, urlunsplit

from agenda import folded, name_key
from http_cache import write_text_atomic

RECORDING_WORDS = re.compile(
    r"\b(recordings?|videos?|on[ -]demand|watch(?:\s+the)?\s+talks?|talks?\s+(?:videos?|recordings?)|sessions?\s+(?:videos?|recordings?))\b",
    re.IGNORECASE,
)
PROMOTIONAL = re.compile(
    r"\b(teaser|trailer|countdown|promo|sponsor(?:ship)?|aftermovie|interview|highlights?|coming soon)\b",
    re.IGNORECASE,
)
YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be", "www.youtu.be"}


def clean_url(url: str, base: str = "") -> str:
    """Resolve a link and remove share-tracking parameters."""
    absolute = urljoin(base, html.unescape(url.strip()))
    parts = urlsplit(absolute)
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        return ""
    query = "&".join(
        item for item in parts.query.split("&")
        if item and not item.casefold().startswith(("utm_", "fbclid=", "gclid="))
    )
    return urlunsplit((parts.scheme, parts.netloc, parts.path, query, ""))


def youtube_collection_url(url: str) -> str:
    """Keep collection URLs and reject individual videos without a playlist."""
    parts = urlsplit(url)
    host = (parts.hostname or "").casefold()
    if host not in YOUTUBE_HOSTS:
        return ""
    query = parse_qs(parts.query)
    if query.get("list"):
        return f"https://www.youtube.com/playlist?list={query['list'][0]}"
    if host in {"youtu.be", "www.youtu.be"}:
        return ""
    if parts.path.startswith("/playlist") and query.get("list"):
        return urlunsplit(parts._replace(fragment=""))
    return ""


class LinkParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.anchors: list[tuple[str, str]] = []
        self._href = ""
        self._text: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self._href = dict(attrs).get("href", "")
            self._text = []

    def handle_data(self, data):
        if self._href:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._href:
            self.anchors.append((self._href, " ".join("".join(self._text).split())))
            self._href = ""
            self._text = []


def collection_year(text: str) -> int | None:
    years = [int(value) for value in re.findall(r"\b(20\d{2})\b", text)]
    return max(years) if years else None


def series_tokens(name: str) -> set[str]:
    ignored = {
        "a", "an", "and", "at", "conference", "conf", "day", "days", "dev",
        "developer", "developers", "edition", "event", "for", "global", "international",
        "of", "on", "playlist", "recordings", "sessions", "summit", "talks", "the", "workshop",
    }
    return {token for token in name_key(name, include_year=False).split() if token not in ignored}


def conference_match_score(name: str, text: str) -> float:
    required = series_tokens(name)
    if not required:
        return 0.0
    candidate = set(name_key(text, include_year=False).split())
    compact_name = "".join(name_key(name, include_year=False).split())
    compact_candidate = "".join(name_key(text, include_year=False).split())
    if len(compact_name) >= 6 and compact_name == compact_candidate:
        return 1.0
    return len(required & candidate) / len(required)


def official_channel_match(name: str, channel: str) -> bool:
    """Identify obvious conference-owned channels, not merely related uploaders."""
    required = series_tokens(name)
    channel_tokens = set(name_key(channel, include_year=False).split())
    if not required or not channel_tokens:
        return False
    compact_name = "".join(name_key(name, include_year=False).split())
    compact_channel = "".join(channel_tokens)
    if len(compact_name) >= 6 and (compact_name in compact_channel or compact_channel in compact_name):
        return True
    overlap = required & channel_tokens
    return len(overlap) >= max(1, (len(required) + 1) // 2) and not overlap <= {
        "ai", "cloud", "code", "data", "java", "open", "source", "tech"
    }


def website_candidates(event_url: str, page: str) -> list[dict]:
    """Accept recording collections linked by the conference's own website."""
    parser = LinkParser()
    parser.feed(page)
    candidates = []
    seen = set()
    for href, text in parser.anchors:
        url = clean_url(href, event_url)
        if not url:
            continue
        youtube = youtube_collection_url(url)
        is_youtube = (urlsplit(url).hostname or "").casefold() in YOUTUBE_HOSTS
        recording_page = bool(RECORDING_WORDS.search(text)) and not is_youtube and urlsplit(url).netloc != urlsplit(event_url).netloc
        local_recording_page = bool(RECORDING_WORDS.search(text)) and not is_youtube and urlsplit(url).path != urlsplit(event_url).path
        if not youtube and not recording_page and not local_recording_page:
            continue
        target = youtube or url
        if target in seen:
            continue
        seen.add(target)
        if youtube:
            kind = "youtube-playlist" if "playlist" in youtube else "youtube-channel"
        else:
            kind = "recording-page"
        candidates.append({
            "url": target,
            "kind": kind,
            "provider": "event-website",
            "confidence": "official-link",
            "edition_year": collection_year(f"{text} {target}"),
            "evidence": f"Official event website links this collection as {text.strip() or 'recordings'!r}.",
        })
    return candidates


class Discovery:
    """A cached website and yt-dlp search client."""

    def __init__(
        self,
        cache_dir: Path,
        *,
        offline: bool = False,
        delay: float = 2.0,
        yt_dlp: str = "yt-dlp",
        runner: Callable | None = None,
        today: datetime.date | None = None,
    ):
        self.cache_dir = Path(cache_dir)
        self.offline = offline
        self.delay = max(0.0, delay)
        self.yt_dlp = yt_dlp
        self.runner = runner
        self.today = today or datetime.date.today()
        self._youtube_guard = threading.Lock()
        self._youtube_access_failures = 0
        self._youtube_block_reason = ""

    def _youtube_blocked(self) -> str:
        with self._youtube_guard:
            return self._youtube_block_reason

    def _record_youtube_error(self, error: str) -> None:
        access_error = any(term in error.casefold() for term in (
            "sign in", "not a bot", "captcha", "consent", "429", "too many requests"
        ))
        if not access_error:
            return
        with self._youtube_guard:
            self._youtube_access_failures += 1
            if self._youtube_access_failures >= 3 and not self._youtube_block_reason:
                self._youtube_block_reason = (
                    "YouTube discovery stopped after three access errors. "
                    f"Last error: {error}"
                )

    def _path(self, prefix: str, key: str, suffix: str) -> Path:
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
        return self.cache_dir / prefix / f"{digest}.{suffix}"

    def _load(self, path: Path) -> str | None:
        try:
            return path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None

    def website(self, event_url: str) -> tuple[list[dict], str]:
        if not event_url.startswith(("http://", "https://")):
            return [], "no event URL"
        path = self._path("website", event_url, "html")
        cached = self._load(path)
        if cached is not None:
            return website_candidates(event_url, cached), "cache"
        if self.offline:
            return [], "website not cached"
        try:
            request = urllib.request.Request(event_url, headers={"User-Agent": "cfp-recording-finder/1.0"})
            with urllib.request.urlopen(request, timeout=20) as response:
                content_type = response.headers.get("Content-Type", "")
                if "html" not in content_type and "text/plain" not in content_type:
                    return [], f"unsupported content type: {content_type}"
                page = response.read(2_000_001).decode("utf-8", errors="replace")
            if len(page) > 2_000_000:
                return [], "event page exceeds 2 MB"
            write_text_atomic(path, page)
            return website_candidates(event_url, page), "live"
        except (OSError, UnicodeError, urllib.error.URLError) as exc:
            return [], str(exc)

    def youtube(self, name: str, year: int, max_editions: int = 3) -> tuple[list[dict], list[str]]:
        issues = []
        blocked = self._youtube_blocked()
        if blocked:
            return [], [blocked]
        series_name = " ".join(re.sub(r"\b20\d{2}\b", " ", name).split())
        for edition in range(year, max(year - max_editions, 1900), -1):
            blocked = self._youtube_blocked()
            if blocked:
                issues.append(blocked)
                break
            query = f"{series_name} {edition}"
            entries, error = self._search(query)
            if error:
                self._record_youtube_error(error)
                issues.append(f"{query}: {error}")
                if self.offline:
                    continue
                # Search failures are usually account blocks or network failures.
                # Repeating them for older editions only increases request pressure.
                break
            found = self._youtube_candidates(name, edition, entries)
            if found:
                return found, issues
            if self.delay:
                time.sleep(self.delay)
        return [], issues

    def _search(self, query: str) -> tuple[list[dict], str]:
        path = self._path("youtube", query, "json")
        cached = self._load(path)
        if cached is not None:
            try:
                data = json.loads(cached)
                if data.get("error"):
                    return [], str(data["error"])
                return list(data.get("entries", [])), ""
            except (json.JSONDecodeError, TypeError, ValueError) as exc:
                return [], f"invalid cache: {exc}"
        if self.offline:
            return [], "search not cached"
        if self.runner is not None:
            result = self.runner(query)
            entries, error = result
        else:
            search_url = "https://www.youtube.com/results?" + urlencode(
                {"search_query": query, "sp": "EgIQAw%3D%3D"}
            )
            command = [
                self.yt_dlp, "--ignore-config", "--no-cache-dir", "--flat-playlist",
                "--playlist-end", "10", "--dump-single-json", "--no-warnings", search_url,
            ]
            try:
                completed = subprocess.run(command, capture_output=True, text=True, timeout=60)
            except (OSError, subprocess.SubprocessError) as exc:
                return [], str(exc)
            if completed.returncode:
                error = completed.stderr.strip()[-1000:]
                # Cache failures only briefly during a process run, not permanently.
                return [], error
            try:
                result_data = json.loads(completed.stdout)
                entries, error = list(result_data.get("entries", [])), ""
            except (json.JSONDecodeError, TypeError, ValueError) as exc:
                return [], f"invalid yt-dlp output: {exc}"
        write_text_atomic(path, json.dumps({"entries": entries} if not error else {"error": error}))
        return entries, error

    def _youtube_candidates(self, name: str, edition: int, entries: list[dict]) -> list[dict]:
        candidates = []
        for entry in entries:
            title = str(entry.get("title") or "")
            url = clean_url(
                str(entry.get("url") or entry.get("webpage_url") or ""),
                "https://www.youtube.com",
            )
            collection = youtube_collection_url(url)
            matched_title = collection_year(title) == edition and conference_match_score(name, title) >= 0.75
            if collection and matched_title and not PROMOTIONAL.search(title):
                candidates.append({
                    "url": collection,
                    "kind": "youtube-playlist",
                    "provider": "youtube-search",
                    "confidence": "needs-verification",
                    "edition_year": edition,
                    "evidence": f"YouTube collection title {title!r} matches the conference and {edition} edition.",
                    "channel": str(entry.get("channel") or entry.get("uploader") or ""),
                    "channel_id": str(entry.get("channel_id") or ""),
                })
        unique = {}
        for candidate in candidates:
            unique.setdefault(candidate["url"], candidate)
        return list(unique.values())


def choose_recording(candidates: list[dict]) -> dict | None:
    """Choose the newest verified collection, preferring event-site provenance."""
    verified = [item for item in candidates if item.get("confidence") == "verified"]
    if not verified:
        return None
    return sorted(
        verified,
        key=lambda item: (item.get("edition_year") or 0, item["provider"] == "event-website", item["url"]),
        reverse=True,
    )[0]
