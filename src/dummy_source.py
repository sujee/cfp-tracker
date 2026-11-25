"""A static example of the typed CFP source contract.

This source is deliberately unregistered. It never affects a real refresh.
"""
from __future__ import annotations

import datetime

from cfp import CFP, CFPFilters, cfps_from_rows
from source_api import SourceContext


def collect_rows(
    cutoff: datetime.date,
    *,
    apply_filters: bool = True,
) -> list[dict]:
    """Return fresh static rows with the usual native cutoff behavior."""
    rows = [
        {
            "name": "Dummy Python Conf 2027",
            "event_date": "2027-06-01",
            "location": "Paris",
            "country": "France",
            "cfp_close": "2027-03-01",
            "topics": ["python", "ai"],
            "languages": [],
            "benefits": [],
            "event_url": "https://dummy.example/python",
            "cfp_url": "https://dummy.example/python/cfp",
            "event_type": "conference",
        },
        {
            "name": "Dummy Rust Summit 2020",
            "event_date": "2020-08-01",
            "location": "Online",
            "country": "Online",
            "cfp_close": "2020-01-01",
            "topics": ["rust"],
            "event_url": "https://dummy.example/rust",
            "cfp_url": "https://dummy.example/rust/cfp",
            "event_type": "summit",
        },
        {
            "name": "Dummy Closed Workshop 2027",
            "event_date": "2027-09-01",
            "location": "Berlin",
            "country": "Germany",
            "cfp_close": "2027-04-01",
            "topics": ["ai"],
            "event_url": "https://dummy.example/closed",
            "cfp_url": "https://dummy.example/closed/cfp",
            "event_type": "workshop",
            "closed": True,
        },
        {
            "name": "Dummy Unscheduled Meetup",
            "event_date": "TBA",
            "location": "",
            "country": "",
            "cfp_close": "Unstated",
            "topics": [],
            "event_url": "https://dummy.example/unscheduled",
            "cfp_url": "",
            "event_type": "meetup",
        },
    ]
    if not apply_filters:
        return rows

    selected = []
    for row in rows:
        try:
            close = datetime.date.fromisoformat(row["cfp_close"][:10])
        except ValueError:
            close = None
        if close is not None and close < cutoff:
            continue
        selected.append(row)
    return selected


class DummySource:
    """Return deterministic example CFPs without network or file access."""

    name = "dummy"

    def __init__(self, context: SourceContext) -> None:
        self.context = context

    def get_cfps(self, filters: CFPFilters) -> list[CFP]:
        rows = collect_rows(
            filters.close_on_or_after or datetime.date.min,
            apply_filters=filters.apply_source_filters,
        )
        return cfps_from_rows(rows, source=self.name, filters=filters)
