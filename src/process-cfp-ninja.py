#!/usr/bin/env python3
"""Parse CFPs from cfp.ninja — an open-source CFP platform (github.com/sreday/cfp.ninja).

Public API, no auth::

    https://cfp.ninja/api/v0/events?per_page=100&page=N

Each record carries the CFP window (``cfp_open_at`` / ``cfp_close_at``), the
conference dates, location/country, tags and speaker benefits
(``travel_covered`` / ``hotel_covered`` / ``honorarium_provided``).  The public
submission page is ``https://cfp.ninja/e/<slug>`` (the SPA route is ``/e/:slug``).

The API marks past deadlines ``"open"`` the same way developers.events does, so
filter on ``cfp_close_at`` — never on ``cfp_status``.

Usage::

    python3 src/process-cfp-ninja.py --out data
    python3 src/process-cfp-ninja.py --out /tmp/scratch --today 2026-11-01
"""
from __future__ import annotations

import argparse
import datetime as _dt
import re
import sys
from pathlib import Path

API_URL = "https://cfp.ninja/api/v0/events"
PER_PAGE = 100
CFP_PAGE = "https://cfp.ninja/e"  # public submission page: /e/<slug>

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cfp import CFP, CFPFilters, apply_common_filters, parse_date
from http_cache import fetch_json
from paths import DATA_DIR
from source_api import SourceContext
from source_filters import ignored_topics


def _validate_event_page(data) -> int:
    if not isinstance(data, dict) or not isinstance(data.get("data"), list):
        raise ValueError("cfp.ninja: expected an object with a data list")
    if not all(isinstance(event, dict) for event in data["data"]):
        raise ValueError("cfp.ninja: expected every event to be an object")
    pagination = data.get("pagination") or {}
    if not isinstance(pagination, dict):
        raise ValueError("cfp.ninja: expected pagination to be an object")
    try:
        total_pages = int(pagination.get("total_pages") or 1)
    except (TypeError, ValueError) as exc:
        raise ValueError("cfp.ninja: invalid pagination.total_pages") from exc
    if total_pages < 1:
        raise ValueError("cfp.ninja: pagination.total_pages must be positive")
    return total_pages


def _fetch_page(
    url: str,
    cache_path: Path | None = None,
    cache_key: str | None = None,
    offline: bool = False,
):
    """Fetch JSON through the shared online-first cache."""
    return fetch_json(
        url,
        cache_path,
        cache_key,
        offline=offline,
        source="cfp.ninja",
        validator=_validate_event_page,
    )


def fetch_events(cache_path: Path | None = None, offline: bool = False) -> list[dict]:
    """Every event across all pages of the public cfp.ninja API."""
    events: list[dict] = []
    page = 1
    while True:
        url = f"{API_URL}?per_page={PER_PAGE}&page={page}"
        data = _fetch_page(
            url, cache_path, f"cfp-ninja-events-{page}.json", offline=offline
        )
        total_pages = _validate_event_page(data)
        events.extend(data["data"])
        if page >= total_pages:
            break
        page += 1
    return events


def benefits_of(event: dict) -> tuple[str, ...]:
    """Return the speaker benefits stated by the organizer."""
    out = []
    if event.get("travel_covered"):
        out.append("travel")
    if event.get("hotel_covered"):
        out.append("hotel")
    if event.get("honorarium_provided"):
        out.append("honorarium")
    return tuple(out)


def _collect_cfps(
    cutoff: _dt.date,
    today: _dt.date,
    cache_path: Path | None = None,
    offline: bool = False,
    *,
    apply_filters: bool = True,
) -> list[CFP]:
    """Collect CFPs whose native deadline is on or after *cutoff*.

    Deduplication key is ``(normalized name, cfp_close)`` — the same conference
    can legitimately reappear with a revised deadline.  ``cfp_status`` is ignored
    (it reports ``open`` for years-old rows); the date is the only filter.
    """
    ignored = ignored_topics(apply_filters)
    cfps: list[CFP] = []
    seen = set()
    for event in fetch_events(cache_path, offline=offline):
        close = parse_date(event.get("cfp_close_at"))
        if close is None or (apply_filters and close < cutoff):
            continue
        name = (event.get("name") or "").strip()
        if not name:
            continue
        if not apply_filters and not event.get("slug"):
            continue
        if any(t in name.lower() for t in ignored):
            continue
        tags = [t.strip() for t in (event.get("tags") or "").split(",") if t.strip()]
        if any(any(ig in t.lower() for ig in ignored) for t in tags):
            continue
        key = (re.sub(r"[^a-z0-9]", "", name.lower()), close)
        if key in seen:
            continue
        seen.add(key)

        start = parse_date(event.get("start_date"))
        online = bool(event.get("is_online"))
        country = (event.get("country") or "").strip()
        if not country and online:
            country = "Online"
        loc = (event.get("location") or "").strip() or country or "—"
        slug = event.get("slug") or ""
        event_url = str(event.get("website") or "").strip()
        cfp_url = f"{CFP_PAGE}/{slug}" if slug else ""

        cfps.append(
            CFP(
                name=name,
                source="cfp.ninja",
                cfp_url=cfp_url or None,
                event_url=event_url or None,
                event_date=start,
                cfp_close=close,
                location=loc,
                country=country or None,
                topics=tuple(tags),
                benefits=benefits_of(event),
            )
        )

    cfps.sort(key=lambda cfp: (cfp.cfp_close or _dt.date.min, cfp.name.lower()))
    return cfps


class CfpNinjaSource:
    name = "cfp.ninja"

    def __init__(self, context: SourceContext) -> None:
        self.context = context

    def get_cfps(self, filters: CFPFilters) -> list[CFP]:
        cutoff = filters.close_on_or_after or _dt.date.min
        today = filters.as_of
        cfps = _collect_cfps(
            cutoff,
            today,
            self.context.cache,
            offline=self.context.offline,
            apply_filters=filters.apply_source_filters,
        )
        return apply_common_filters(cfps, filters)


def main() -> int:
    ap = argparse.ArgumentParser(description="Parse CFPs from cfp.ninja.")
    ap.add_argument("--out", default=str(DATA_DIR))
    ap.add_argument("--today", default=_dt.date.today().isoformat())
    ap.add_argument("--months-back", type=int, default=1)
    ap.add_argument(
        "--cache",
        default=str(Path(__file__).resolve().parent.parent / "cache"),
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
    cfps = CfpNinjaSource(context).get_cfps(filters)

    data_dir = Path(args.out).resolve()
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from cfp_writer import emit_cfps, summary_line

    counts = emit_cfps(
        data_dir,
        cfps,
        manifest=Path(args.manifest) if args.manifest else None,
        superseded_manifest=Path(args.superseded_manifest) if args.superseded_manifest else None,
        today=args.today,
    )

    print(summary_line("cfp.ninja", len(cfps), counts["new"], counts["updated"],
                       counts["unchanged"] + counts["skipped"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
