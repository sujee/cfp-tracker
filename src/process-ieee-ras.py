#!/usr/bin/env python3
"""Collect paper-submission deadlines from the official IEEE RAS iCalendar feed."""
from __future__ import annotations

import datetime
import re
import sys
from pathlib import Path

from cfp import CFP, CFPFilters, apply_common_filters
from http_cache import fetch_text
from listing_source import run_main, with_domain_topics
from source_api import SourceContext
from source_filters import ignored_topics

SOURCE = "ieee-ras"
CALENDAR_URL = "https://www.ieee-ras.org/events/category/important-dates/deadlines/list/?ical=1"
_SUBMISSION = re.compile(r"^(?:Deadlines|Call for Papers)\s*-\s*Paper submission deadline:\s*", re.IGNORECASE)


def _validate(text: str) -> bool:
    if "BEGIN:VCALENDAR" not in text or "BEGIN:VEVENT" not in text:
        raise ValueError("ieee-ras: expected a nonempty iCalendar feed")
    return True


def _fetch(cache_path: Path | None, offline: bool) -> str:
    return fetch_text(
        CALENDAR_URL,
        cache_path,
        "ieee-ras-deadlines.ics",
        offline=offline,
        source=SOURCE,
        validator=_validate,
    )


def _unfold(text: str) -> list[str]:
    lines = []
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if line.startswith((" ", "\t")) and lines:
            lines[-1] += line[1:]
        else:
            lines.append(line)
    return lines


def _unescape(value: str) -> str:
    return value.replace("\\,", ",").replace("\\;", ";").replace("\\n", " ").replace("\\\\", "\\")


def parse_events(text: str) -> list[dict]:
    """Parse VEVENT mappings from normalized, unfolded iCalendar input."""
    events = []
    current = None
    for line in _unfold(text):
        if line == "BEGIN:VEVENT":
            current = {}
            continue
        if line == "END:VEVENT":
            if current is not None:
                events.append(current)
            current = None
            continue
        if current is None or ":" not in line:
            continue
        property_text, value = line.split(":", 1)
        key = _unescape(property_text.split(";", 1)[0].upper())
        current[key] = _unescape(value)
    return events


def _event_name(summary: str) -> str:
    return _SUBMISSION.sub("", summary).strip()


def to_cfp(event: dict, close: datetime.date) -> CFP:
    url = str(event.get("URL") or "").strip()
    return CFP(
        name=_event_name(str(event.get("SUMMARY") or "")),
        source=SOURCE,
        location="—",
        cfp_close=close,
        topics=tuple(with_domain_topics(["robotics"])),
        event_url=url,
        cfp_url=url,
    )


def _collect_cfps(
    cutoff, today, cache_path=None, offline=False, *, apply_filters: bool = True
) -> list[CFP]:
    ignored = ignored_topics(apply_filters)
    cfps: list[CFP] = []
    seen = set()
    for event in parse_events(_fetch(cache_path, offline)):
        if "deadlines" not in str(event.get("CATEGORIES") or "").casefold():
            continue
        summary = str(event.get("SUMMARY") or "")
        if not _SUBMISSION.search(summary) or not _event_name(summary):
            continue
        try:
            close = datetime.datetime.strptime(event.get("DTSTART", ""), "%Y%m%d").date()
        except ValueError:
            continue
        if apply_filters and close < cutoff:
            continue
        cfp = to_cfp(event, close)
        if not cfp.cfp_url or any(term in cfp.name.lower() for term in ignored):
            continue
        key = (cfp.name.casefold(), close, cfp.cfp_url)
        if key in seen:
            continue
        seen.add(key)
        cfps.append(cfp)
    cfps.sort(key=lambda cfp: (cfp.cfp_close or datetime.date.min, cfp.name.casefold()))
    return cfps


class IeeeRasSource:
    name = SOURCE

    def __init__(self, context: SourceContext) -> None:
        self.context = context

    def get_cfps(self, filters: CFPFilters) -> list[CFP]:
        cfps = _collect_cfps(
            filters.close_on_or_after or datetime.date.min,
            filters.as_of,
            self.context.cache,
            self.context.offline,
            apply_filters=filters.apply_source_filters,
        )
        return apply_common_filters(cfps, filters)


def main() -> int:
    return run_main(IeeeRasSource)


if __name__ == "__main__":
    sys.exit(main())
