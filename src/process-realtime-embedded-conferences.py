#!/usr/bin/env python3
"""Collect robotics deadlines from the automaticDai conference listing."""
from __future__ import annotations

import datetime
import re
import sys
from pathlib import Path

from cfp import CFP, CFPFilters, apply_common_filters, parse_date
from http_cache import fetch_json
from listing_source import conference_start_date, iso_prefix, run_main, with_domain_topics
from source_api import SourceContext
from source_filters import ignored_topics

SOURCE = "realtime-embedded-conferences"
DATA_URL = "https://automaticdai.github.io/realtime-embedded-conferences/assets/data/conferences.json"
_LINK = re.compile(r"^\[([^]]+)]\((https?://[^)]+)\)\s*$")
_OFFICIAL_CFP = re.compile(r"\[(?:official\s+CFP|call\s+for\s+papers)]\((https?://[^)]+)\)", re.IGNORECASE)
_PHYSICAL_AI = re.compile(r"physical[ ._-]*ai|embodied[ ._-]*ai", re.IGNORECASE)


def _validate(data) -> bool:
    if not isinstance(data, list) or not all(isinstance(item, dict) for item in data):
        raise ValueError("realtime-embedded-conferences: expected a list of objects")
    return True


def _fetch(cache_path: Path | None, offline: bool):
    return fetch_json(
        DATA_URL,
        cache_path,
        "realtime-embedded-conferences.json",
        offline=offline,
        source=SOURCE,
        validator=_validate,
    )


def _linked_name(raw: str) -> tuple[str, str]:
    match = _LINK.match(str(raw or "").strip())
    if match:
        return match.group(1).strip(), match.group(2).strip()
    return str(raw or "").strip(), ""


def _cfp_url(record: dict, fallback: str) -> str:
    match = _OFFICIAL_CFP.search(str(record.get("remarks") or ""))
    return match.group(1) if match else fallback


def _is_current(record: dict, cutoff) -> bool:
    if record.get("category") != "Robotics & Learning":
        return False
    if record.get("status") != "upcoming" or record.get("deadline_precision") != "day":
        return False
    close = iso_prefix(record.get("deadline"))
    return bool(close and close >= cutoff.isoformat())


def to_cfp(record: dict, domain_topics: bool = True) -> CFP:
    name, event_url = _linked_name(record.get("name"))
    where = str(record.get("where") or "").strip()
    topics = []
    if domain_topics:
        topics = ["robotics"]
        if _PHYSICAL_AI.search(f"{name} {record.get('remarks') or ''}"):
            topics.append("physical ai")
        topics = with_domain_topics(topics)
    return CFP(
        name=name,
        source=SOURCE,
        event_date=parse_date(conference_start_date(record.get("when"))),
        location=where if where and where != "(TBD)" else "—",
        cfp_close=parse_date(record.get("deadline")),
        topics=tuple(topics),
        event_url=event_url or None,
        cfp_url=_cfp_url(record, event_url) or None,
        event_type="workshop" if record.get("type") == "workshop" else "conference",
    )


def _collect_cfps(
    cutoff, today, cache_path=None, offline=False, *, apply_filters: bool = True
) -> list[CFP]:
    ignored = ignored_topics(apply_filters)
    cfps: list[CFP] = []
    seen = set()
    for record in _fetch(cache_path, offline):
        if apply_filters:
            if not _is_current(record, cutoff):
                continue
        elif not iso_prefix(record.get("deadline")):
            continue
        if not _linked_name(record.get("name"))[0]:
            continue
        cfp = to_cfp(
            record,
            domain_topics=(
                apply_filters or record.get("category") == "Robotics & Learning"
            ),
        )
        if (
            (not apply_filters and (not cfp.cfp_close or not cfp.cfp_url))
            or any(term in cfp.name.lower() for term in ignored)
        ):
            continue
        key = (cfp.name.casefold(), cfp.cfp_close, cfp.cfp_url)
        if key in seen:
            continue
        seen.add(key)
        cfps.append(cfp)
    cfps.sort(key=lambda cfp: (cfp.cfp_close or datetime.date.min, cfp.name.casefold()))
    return cfps


class RealtimeEmbeddedConferencesSource:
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
    return run_main(RealtimeEmbeddedConferencesSource)


if __name__ == "__main__":
    sys.exit(main())
