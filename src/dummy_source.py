"""A static example of the typed CFP source contract.

This source is deliberately unregistered. It never affects a real refresh.
"""
from __future__ import annotations

import datetime

from cfp import CFP, CFPFilters, apply_common_filters
from source_api import SourceContext


_DUMMY_CFPS = (
    CFP(
        name="Dummy Python Conf 2027",
        source="dummy",
        event_date=datetime.date(2027, 6, 1),
        cfp_close=datetime.date(2027, 3, 1),
        location="Paris",
        country="France",
        topics=("python", "ai"),
        languages=(),
        benefits=(),
        event_url="https://dummy.example/python",
        cfp_url="https://dummy.example/python/cfp",
        event_type="conference",
    ),
    CFP(
        name="Dummy Rust Summit 2020",
        source="dummy",
        event_date=datetime.date(2020, 8, 1),
        cfp_close=datetime.date(2020, 1, 1),
        location="Online",
        country="Online",
        topics=("rust",),
        event_url="https://dummy.example/rust",
        cfp_url="https://dummy.example/rust/cfp",
        event_type="summit",
    ),
    CFP(
        name="Dummy Closed Workshop 2027",
        source="dummy",
        event_date=datetime.date(2027, 9, 1),
        cfp_close=datetime.date(2027, 4, 1),
        location="Berlin",
        country="Germany",
        topics=("ai",),
        event_url="https://dummy.example/closed",
        cfp_url="https://dummy.example/closed/cfp",
        event_type="workshop",
        metadata={"closed": True},
    ),
    CFP(
        name="Dummy Unscheduled Meetup",
        source="dummy",
        event_date_text="TBA",
        cfp_close_text="Unstated",
        event_url="https://dummy.example/unscheduled",
        event_type="meetup",
    ),
)


class DummySource:
    """Return deterministic example CFPs without network or file access."""

    name = "dummy"

    def __init__(self, context: SourceContext) -> None:
        self.context = context

    def get_cfps(self, filters: CFPFilters) -> list[CFP]:
        cfps = list(_DUMMY_CFPS)
        if filters.apply_source_filters:
            cutoff = filters.close_on_or_after or datetime.date.min
            cfps = [
                cfp
                for cfp in cfps
                if cfp.cfp_close is None or cfp.cfp_close >= cutoff
            ]
        return apply_common_filters(cfps, filters)
