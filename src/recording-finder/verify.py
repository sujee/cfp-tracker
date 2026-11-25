"""Verify playlist identity, edition, content, publication dates, and metadata ownership."""
from __future__ import annotations

import datetime
import json
import re
import subprocess
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from agenda import AgendaEvent, folded, name_key
from discovery import PROMOTIONAL, collection_year, conference_match_score
from http_cache import write_text_atomic


def playlist_id(url: str) -> str:
    return parse_qs(urlsplit(url).query).get("list", [""])[0]


def requested_edition_year(source_row: dict) -> int | None:
    """Prefer the event date, then use an explicit year in the conference name."""
    date_match = re.match(r"^(\d{4})-", str(source_row.get("event_date") or ""))
    if date_match:
        return int(date_match.group(1))
    years = re.findall(r"\b20\d{2}\b", str(source_row.get("name") or ""))
    return int(years[0]) if years else None


def explicit_regions(value: str) -> set[str]:
    tokens = set(folded(value).split())
    regions = set()
    for region, names in {
        "europe": {"europe", "european", "eu"},
        "north-america": {"na"},
        "asia-pacific": {"asia", "apac"},
        "australia": {"australia", "australian"},
    }.items():
        if tokens & names:
            regions.add(region)
    if "north america" in folded(value):
        regions.add("north-america")
    return regions


def resolve_recording_event(
    source_row: dict, edition_year: int, agenda_events: list[AgendaEvent]
) -> tuple[AgendaEvent | None, str]:
    """Resolve the actual recording edition, with disambiguation by location."""
    source_name = str(source_row.get("name") or "")
    series = name_key(source_name, include_year=False)
    exact = [
        event for event in agenda_events
        if event.start_date.startswith(f"{edition_year:04d}-")
        and name_key(event.name, include_year=False).replace(" ", "") == series.replace(" ", "")
    ]
    if len(exact) == 1:
        return exact[0], "exact series and edition"
    scored = []
    for event in agenda_events:
        if not event.start_date.startswith(f"{edition_year:04d}-"):
            continue
        score = conference_match_score(source_name, event.name)
        if score >= 0.75:
            scored.append((score, event))
    if not scored:
        return None, "recording edition is absent from the agenda"
    best_score = max(score for score, _event in scored)
    best = [event for score, event in scored if score == best_score]
    if len(best) == 1:
        return best[0], "normalized series and edition"
    location_terms = set(name_key(source_row.get("location")).split()) | set(name_key(source_row.get("country")).split())
    located = [event for event in best if location_terms & set(name_key(event.location).split())]
    if len(located) == 1:
        return located[0], "series, edition, and location"
    return None, f"ambiguous recording edition across {len(best)} agenda events"


class YouTubeVerifier:
    def __init__(self, cache_dir: Path, *, yt_dlp: str = "yt-dlp", offline: bool = False):
        self.cache_dir = Path(cache_dir)
        self.yt_dlp = yt_dlp
        self.offline = offline
        self._versions_checked = False

    def _extract(self, url: str) -> tuple[dict, str]:
        import hashlib

        path = self.cache_dir / "verified-playlists" / (hashlib.sha256(url.encode()).hexdigest() + ".json")
        if path.is_file():
            try:
                return json.loads(path.read_text(encoding="utf-8")), "cache"
            except json.JSONDecodeError:
                return {}, "invalid playlist cache"
        if self.offline:
            return {}, "playlist not cached"
        command = [
            self.yt_dlp, "--ignore-config", "--no-cache-dir", "--flat-playlist",
            "--playlist-items", "1:8", "--dump-single-json", "--no-warnings", url,
        ]
        try:
            result = subprocess.run(command, capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.SubprocessError) as exc:
            return {}, str(exc)
        if result.returncode:
            return {}, result.stderr.strip()[-1000:]
        try:
            data = json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            return {}, f"invalid playlist metadata: {exc}"
        write_text_atomic(path, json.dumps(data))
        return data, "live"

    def _feed(self, collection_id: str) -> tuple[list[datetime.date], list[str], str]:
        import hashlib

        url = f"https://www.youtube.com/feeds/videos.xml?playlist_id={collection_id}"
        path = self.cache_dir / "playlist-feeds" / (hashlib.sha256(url.encode()).hexdigest() + ".xml")
        text = path.read_text(encoding="utf-8") if path.is_file() else ""
        if not text and self.offline:
            return [], [], "playlist feed not cached"
        if not text:
            try:
                request = urllib.request.Request(url, headers={"User-Agent": "cfp-recording-finder/1.0"})
                with urllib.request.urlopen(request, timeout=20) as response:
                    text = response.read(1_000_001).decode("utf-8", errors="replace")
                if len(text) > 1_000_000:
                    return [], [], "playlist feed exceeds 1 MB"
                write_text_atomic(path, text)
            except (OSError, urllib.error.URLError) as exc:
                return [], [], str(exc)
        try:
            root = ET.fromstring(text)
        except ET.ParseError as exc:
            return [], [], f"invalid playlist feed: {exc}"
        dates = []
        titles = []
        for entry in root.findall("{http://www.w3.org/2005/Atom}entry"):
            published = entry.findtext("{http://www.w3.org/2005/Atom}published", "")
            try:
                dates.append(datetime.date.fromisoformat(published[:10]))
            except ValueError:
                pass
            title = entry.findtext("{http://www.w3.org/2005/Atom}title", "")
            if title:
                titles.append(title)
        if not dates:
            return [], titles, "playlist feed has no publication dates"
        return dates, titles, ""

    def _previous_edition_channels(
        self, source_row: dict, agenda_events: list[AgendaEvent], store
    ) -> tuple[set[str], str]:
        """Reuse channel ownership evidence from exact earlier-series metadata."""
        source_series = name_key(source_row.get("name"), include_year=False).replace(" ", "")
        if not source_series:
            return set(), ""
        matched = [
            event for event in agenda_events
            if name_key(event.name, include_year=False).replace(" ", "") == source_series
        ]
        channels = set()
        evidence = []
        source_location = set(name_key(source_row.get("location")).split())
        for event in matched:
            same_edition_count = sum(
                candidate.start_date[:4] == event.start_date[:4]
                and name_key(candidate.name, include_year=False).replace(" ", "") == source_series
                for candidate in agenda_events
            )
            if same_edition_count > 1:
                event_location = set(name_key(event.location).split())
                if not source_location & event_location:
                    continue
            previous_url = store.recording_for(event.event_id)
            if not playlist_id(previous_url):
                continue
            previous, status = self._extract(previous_url)
            channel_id = str(previous.get("channel_id") or "")
            if channel_id:
                channels.add(channel_id)
                evidence.append(event.event_id)
        return channels, f"Matching channel ownership already occurs in metadata for {', '.join(evidence[:3])}."

    def verify(
        self,
        candidate: dict,
        source_row: dict,
        agenda_events: list[AgendaEvent],
        manually_approved: bool = False,
        store=None,
    ) -> tuple[dict | None, str]:
        """Return an addition only when all repository recording gates pass."""
        if candidate.get("provider") != "youtube-search" and candidate.get("kind") != "youtube-playlist":
            return None, "non-YouTube recording pages require manual date review"
        trusted_channels = set()
        trust_evidence = ""
        if candidate.get("provider") == "youtube-search" and not manually_approved:
            if store is None:
                return None, "YouTube search ownership requires manual review or prior-edition evidence"
            trusted_channels, trust_evidence = self._previous_edition_channels(
                source_row, agenda_events, store
            )
            if not trusted_channels:
                return None, "YouTube search ownership requires manual review or prior-edition evidence"
            if candidate.get("channel_id") and candidate["channel_id"] not in trusted_channels:
                return None, "YouTube search channel does not match prior-edition ownership evidence"
        collection_id = playlist_id(candidate["url"])
        if not collection_id:
            return None, "not an edition playlist"
        metadata, status = self._extract(candidate["url"])
        if not metadata:
            return None, f"playlist verification failed: {status}"
        metadata_channel_id = str(metadata.get("channel_id") or candidate.get("channel_id") or "")
        if trusted_channels and metadata_channel_id not in trusted_channels:
            return None, "playlist channel does not match prior-edition ownership evidence"
        title = str(metadata.get("title") or "")
        edition = collection_year(title)
        if edition is None:
            return None, "playlist title does not identify its edition year"
        if (
            candidate.get("provider") == "youtube-search"
            and candidate.get("edition_year") not in {None, edition}
        ):
            return None, "playlist title and discovery evidence disagree on the edition"
        if conference_match_score(source_row.get("name", ""), title) < 0.75:
            return None, "playlist title does not match the conference series"
        requested_year = requested_edition_year(source_row)
        if requested_year is not None and edition > requested_year:
            return None, "recording edition is later than the requested conference edition"
        if PROMOTIONAL.search(title):
            return None, "collection is promotional rather than talk recordings"
        event, resolution = resolve_recording_event(source_row, int(edition), agenda_events)
        if event is None:
            return None, resolution
        if conference_match_score(event.name, title) < 0.75:
            return None, "playlist title conflicts with the resolved conference location or series"
        event_regions = explicit_regions(event.name)
        playlist_regions = explicit_regions(title)
        if event_regions and playlist_regions and event_regions.isdisjoint(playlist_regions):
            return None, "playlist region conflicts with the resolved conference edition"
        titles = [str(item.get("title") or "") for item in metadata.get("entries") or []]
        dates, feed_titles, feed_error = self._feed(collection_id)
        titles.extend(feed_titles)
        content_titles = [item for item in titles if item and not PROMOTIONAL.search(item)]
        if not content_titles:
            return None, "no non-promotional recording titles are visible"
        event_date = datetime.date.fromisoformat(event.start_date)
        if not dates or max(dates) < event_date:
            reason = feed_error or f"latest visible publication {max(dates) if dates else 'unknown'} predates {event_date}"
            return None, f"recording date is unverified: {reason}"
        verification_evidence = (
            f"{trust_evidence} Playlist metadata confirms {title!r}. "
            f"{resolution} confirms the edition. "
            "Playlist feed confirms publication on or after the event date."
        ).strip()
        base_evidence = str(candidate.get("evidence") or "").strip()
        if verification_evidence not in base_evidence:
            base_evidence = f"{base_evidence} {verification_evidence}".strip()
        verified = dict(candidate)
        verified.update({
            "confidence": "verified",
            "edition_year": int(edition),
            "event_id": event.event_id,
            "recording_event_name": event.name,
            "recording_event_date": event.start_date,
            "edition_relation": "same" if edition == datetime.date.fromisoformat(event.start_date).year else "earlier",
            "collection_title": title,
            "channel": metadata.get("channel") or metadata.get("uploader") or candidate.get("channel", ""),
            "channel_id": metadata.get("channel_id") or candidate.get("channel_id", ""),
            "sample_titles": content_titles[:8],
            "latest_publication_date": max(dates).isoformat(),
            "evidence": base_evidence,
        })
        # Relation describes the requested CFP row, not the playlist event itself.
        if requested_year is not None:
            verified["edition_relation"] = "same" if requested_year == edition else "earlier"
        return verified, "verified"
