#!/usr/bin/env python3
"""Parse CFPs from Open Tech CFPs (CC BY 4.0, Sessionize-derived).

Public static JSON, with no authentication:

    https://1kevgriff.github.io/OpenTechCFPs/api/open.json
    https://1kevgriff.github.io/OpenTechCFPs/api/closed.json

``cfp_close_utc`` is the authoritative deadline. ``status`` is only correct at
``generated_at`` and is deliberately not used for date filtering.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import re
import sys
from pathlib import Path

from cfp import CFP, CFPFilters, apply_common_filters
from http_cache import fetch_json
from paths import DATA_DIR
from source_api import SourceContext
from source_filters import ignored_topics

API_BASE = "https://1kevgriff.github.io/OpenTechCFPs/api"
SOURCE = "open-tech-cfps"

sys.path.insert(0, str(Path(__file__).resolve().parent))
from country import country_name_from_alpha2


def _validate_feed(data, kind: str = "response") -> bool:
    if not isinstance(data, dict) or not isinstance(data.get("cfps"), list):
        raise ValueError(f"Open Tech CFPs {kind}: expected an object with a cfps list")
    if not all(isinstance(event, dict) for event in data["cfps"]):
        raise ValueError(f"Open Tech CFPs {kind}: expected every CFP to be an object")
    return True


def _fetch_json(
    url: str,
    cache_path: Path | None = None,
    cache_key: str | None = None,
    offline: bool = False,
):
    """Fetch JSON through the shared online-first cache."""
    kind = url.rsplit("/", 1)[-1].removesuffix(".json")
    return fetch_json(
        url,
        cache_path,
        cache_key,
        offline=offline,
        source=SOURCE,
        validator=lambda data: _validate_feed(data, kind),
    )


def _text(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def _parse_utc(value) -> _dt.datetime | None:
    """Parse an offset-aware ISO datetime and normalize it to UTC."""
    raw = _text(value)
    if not raw:
        return None
    if raw.endswith(("Z", "z")):
        raw = raw[:-1] + "+00:00"
    try:
        parsed = _dt.datetime.fromisoformat(raw)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(_dt.timezone.utc)


def _parse_date(value) -> _dt.date | None:
    raw = _text(value)
    if not raw:
        return None
    try:
        return _dt.date.fromisoformat(raw)
    except ValueError:
        return None


def benefits_of(event: dict) -> tuple[str, ...]:
    """Map only explicit speaker expense coverage to the note's benefits."""
    perks = event.get("perks")
    if not isinstance(perks, dict):
        return ()
    covered = {
        key
        for key, value in perks.items()
        if isinstance(value, str) and value.strip().lower() == "expenses covered"
    }
    benefits = []
    if "travel" in covered:
        benefits.append("travel")
    if "accommodation" in covered:
        benefits.append("hotel")
    # ``fee: free for speakers`` is admission, not an honorarium.
    return tuple(benefits)


def fetch_records(cache_path: Path | None = None, offline: bool = False) -> list[dict]:
    records = []
    for kind in ("open", "closed"):
        data = _fetch_json(
            f"{API_BASE}/{kind}.json",
            cache_path,
            f"open-tech-cfps-{kind}.json",
            offline=offline,
        )
        _validate_feed(data, kind)
        records.extend(data["cfps"])
    return records


def _collect_cfps(
    cutoff: _dt.date,
    cache_path: Path | None = None,
    offline: bool = False,
    *,
    apply_filters: bool = True,
) -> list[CFP]:
    """Return current and recently closed CFPs with an actionable CFP URL."""
    ignored = ignored_topics(apply_filters)
    cutoff_utc = _dt.datetime.combine(cutoff, _dt.time.min, tzinfo=_dt.timezone.utc)
    cfps: list[CFP] = []
    seen: set[str] = set()
    seen_conferences: set[tuple[str, _dt.date]] = set()

    # The newest record wins a duplicate conference. This matters when a
    # Sessionize page is renamed or superseded but keeps the same name/deadline.
    records = sorted(
        fetch_records(cache_path, offline=offline),
        key=lambda event: _parse_utc(event.get("updated"))
        or _dt.datetime.min.replace(tzinfo=_dt.timezone.utc),
        reverse=True,
    )
    for event in records:
        close = _parse_utc(event.get("cfp_close_utc"))
        if close is None or (apply_filters and close < cutoff_utc):
            continue
        name = _text(event.get("name"))
        cfp_url = _text(event.get("url"))
        if not name or not cfp_url:
            continue

        topics = []
        tags = event.get("tags")
        if isinstance(tags, list):
            for value in tags:
                tag = _text(value)
                if tag and tag.lower() != "untagged":
                    topics.append(tag)
        if any(t in name.lower() for t in ignored):
            continue
        if any(any(term in tag.lower() for term in ignored) for tag in topics):
            continue

        identities = {f"url:{cfp_url}"}
        event_id = _text(event.get("id"))
        if event_id:
            identities.add(f"id:{event_id}")
        if seen & identities:
            continue
        # Notes are keyed by normalized name + UTC close date. Distinct source
        # IDs sharing that key would rewrite one another in a single run.
        conference_key = (re.sub(r"[^a-z0-9]", "", name.lower()), close.date())
        if conference_key in seen_conferences:
            continue
        seen.update(identities)
        seen_conferences.add(conference_key)

        start = _parse_date(event.get("event_start"))
        online = event.get("online") is True
        country = "Online" if online else country_name_from_alpha2(event.get("country"))
        location = _text(event.get("location")) or ("Online" if online else country) or "—"
        cfps.append(
            CFP(
                name=name,
                source=SOURCE,
                event_date=start,
                location=location,
                country=country or None,
                cfp_close=close.date(),
                topics=tuple(topics),
                event_url=_text(event.get("website")) or None,
                cfp_url=cfp_url,
                benefits=benefits_of(event),
            )
        )

    cfps.sort(
        key=lambda cfp: (
            cfp.cfp_close or _dt.date.min,
            cfp.name.lower(),
            cfp.cfp_url or "",
        )
    )
    return cfps


class OpenTechCfpsSource:
    name = SOURCE

    def __init__(self, context: SourceContext) -> None:
        self.context = context

    def get_cfps(self, filters: CFPFilters) -> list[CFP]:
        cutoff = filters.close_on_or_after or _dt.date.min
        cfps = _collect_cfps(
            cutoff,
            self.context.cache,
            offline=self.context.offline,
            apply_filters=filters.apply_source_filters,
        )
        return apply_common_filters(cfps, filters)


def main() -> int:
    ap = argparse.ArgumentParser(description="Parse CFPs from Open Tech CFPs.")
    ap.add_argument("--out", default=str(DATA_DIR))
    ap.add_argument("--today", default=_dt.date.today().isoformat())
    ap.add_argument("--months-back", type=int, default=1)
    ap.add_argument(
        "--cache", default=str(Path(__file__).resolve().parent.parent / "cache")
    )
    ap.add_argument("--manifest", default=None)
    ap.add_argument("--superseded-manifest", default=None)
    ap.add_argument(
        "--offline",
        action="store_true",
        help="Read only cached responses; do not access the network.",
    )
    args = ap.parse_args()

    today = _dt.date.fromisoformat(args.today)
    cutoff = today - _dt.timedelta(days=30 * max(1, args.months_back))
    context = SourceContext(
        cache=Path(args.cache), input_dir=Path("input"), offline=args.offline
    )
    filters = CFPFilters.current(today, cutoff, ignored_topics())
    cfps = OpenTechCfpsSource(context).get_cfps(filters)

    data_dir = Path(args.out).resolve()
    from cfp_writer import emit_cfps, summary_line

    counts = emit_cfps(
        data_dir,
        cfps,
        manifest=Path(args.manifest) if args.manifest else None,
        superseded_manifest=Path(args.superseded_manifest) if args.superseded_manifest else None,
        today=args.today,
    )

    print(
        summary_line(
            SOURCE,
            len(cfps),
            counts["new"],
            counts["updated"],
            counts["unchanged"] + counts["skipped"],
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
