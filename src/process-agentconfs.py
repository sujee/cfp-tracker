#!/usr/bin/env python3
"""Collect robotics speaking CFPs from the structured AgentConfs event listing."""
from __future__ import annotations

import datetime as _dt
import re
import sys
from pathlib import Path

from cfp import CFP, CFPFilters, apply_common_filters, parse_date
from country import normalize_country
from http_cache import fetch_json
from listing_source import iso_prefix, run_main, with_domain_topics
from source_api import SourceContext
from source_filters import ignored_topics

SOURCE = "agentconfs"
EVENTS_URL = "https://agentconfs.com/data/events.json"
_ACADEMIC_PROVENANCE = re.compile(r"ccf-deadlines|ai-deadlines|openreview|arxiv", re.IGNORECASE)
_ROBOTICS = re.compile(r"\brobots?\b|robotics|physical[ ._-]*ai|embodied|humanoid|mechatron", re.IGNORECASE)


def _validate(data) -> bool:
    if not isinstance(data, dict) or not isinstance(data.get("events"), list):
        raise ValueError("agentconfs: expected an object with an events list")
    if not all(isinstance(event, dict) for event in data["events"]):
        raise ValueError("agentconfs: expected every event to be an object")
    return True


def _fetch(cache_path: Path | None, offline: bool):
    return fetch_json(
        EVENTS_URL,
        cache_path,
        "agentconfs-events.json",
        offline=offline,
        source=SOURCE,
        validator=_validate,
    )


def is_robotics_event(event: dict) -> bool:
    """Select physical-robot events without treating Robot Framework as robotics."""
    name = str(event.get("name") or "")
    full_name = str(event.get("full_name") or "")
    if "robocon" in name.casefold() or "robot framework" in full_name.casefold():
        return False
    tags = event.get("topic_tags")
    text = " ".join([
        name,
        full_name,
        " ".join(str(tag) for tag in tags) if isinstance(tags, list) else "",
    ])
    return bool(_ROBOTICS.search(text))


def is_current_speaking_cfp(event: dict, cutoff) -> bool:
    """Require an unexpired close and exclude research-paper submission calls."""
    if not is_robotics_event(event):
        return False
    if str(event.get("type") or "").strip().casefold() == "academic conference":
        return False
    sources = event.get("sources")
    provenance = str(sources.get("cfp") or "") if isinstance(sources, dict) else ""
    if _ACADEMIC_PROVENANCE.search(provenance):
        return False
    close = iso_prefix(event.get("cfp_close"))
    return bool(
        str(event.get("name") or "").strip()
        and close
        and close >= cutoff.isoformat()
        and str(event.get("cfp_url") or "").strip()
    )


def _location(event: dict) -> tuple[str, str]:
    if str(event.get("format") or "").casefold() == "online":
        return "Online", "Online"
    city = str(event.get("city") or "").strip()
    country = normalize_country(event.get("country"))
    location = ", ".join(part for part in (city, country) if part) or "—"
    return location, country


def to_cfp(event: dict, domain_topics: bool = True) -> CFP:
    location, country = _location(event)
    tags = event.get("topic_tags")
    topics = (
        [label for tag in tags if (label := str(tag).strip())]
        if isinstance(tags, list)
        else []
    )
    if domain_topics:
        topics = with_domain_topics(topics)
    event_kind = str(event.get("type") or "conference").strip().casefold()
    if event_kind not in {"conference", "meetup", "summit", "workshop", "hackathon", "webinar", "other"}:
        event_kind = "conference"
    return CFP(
        name=str(event.get("name") or "").strip(),
        source=SOURCE,
        event_date=parse_date(event.get("start_date")),
        location=location,
        country=country or None,
        cfp_close=parse_date(event.get("cfp_close")),
        topics=tuple(topics),
        event_url=str(event.get("official_url") or "").strip() or None,
        cfp_url=str(event.get("cfp_url") or "").strip() or None,
        event_type=event_kind,
    )


def _collect_cfps(
    cutoff, today, cache_path=None, offline=False, *, apply_filters: bool = True
) -> list[CFP]:
    ignored = ignored_topics(apply_filters)
    cfps: list[CFP] = []
    seen = set()
    for event in _fetch(cache_path, offline)["events"]:
        name = str(event.get("name") or "").strip()
        if not name:
            continue
        if apply_filters:
            if not is_current_speaking_cfp(event, cutoff):
                continue
            cfp = to_cfp(event)
        else:
            if not parse_date(event.get("cfp_close")) or not str(
                event.get("cfp_url") or ""
            ).strip():
                continue
            robotics = (
                is_robotics_event(event)
                and "robot framework" not in name.casefold()
            )
            cfp = to_cfp(event, domain_topics=robotics)
        if any(term in cfp.name.lower() for term in ignored):
            continue
        key = (cfp.name.casefold(), cfp.cfp_close, cfp.cfp_url)
        if key in seen:
            continue
        seen.add(key)
        cfps.append(cfp)
    cfps.sort(key=lambda cfp: (cfp.cfp_close or _dt.date.min, cfp.name.casefold()))
    return cfps


class AgentConfsSource:
    name = SOURCE

    def __init__(self, context: SourceContext) -> None:
        self.context = context

    def get_cfps(self, filters: CFPFilters) -> list[CFP]:
        cutoff = filters.close_on_or_after or _dt.date.min
        cfps = _collect_cfps(
            cutoff,
            filters.as_of,
            self.context.cache,
            offline=self.context.offline,
            apply_filters=filters.apply_source_filters,
        )
        return apply_common_filters(cfps, filters)


def main() -> int:
    return run_main(AgentConfsSource)


if __name__ == "__main__":
    sys.exit(main())
