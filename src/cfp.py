"""Typed CFP domain objects and consumer-owned collection filters."""
from __future__ import annotations

import datetime
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any


@dataclass(frozen=True, slots=True)
class CFP:
    """One source's normalized CFP or deadline round for an event edition."""

    name: str
    source: str
    cfp_url: str | None = None
    event_url: str | None = None
    event_date: datetime.date | None = None
    cfp_close: datetime.date | None = None
    event_date_text: str | None = None
    cfp_close_text: str | None = None
    location: str | None = None
    country: str | None = None
    topics: tuple[str, ...] = ()
    languages: tuple[str, ...] = ()
    benefits: tuple[str, ...] = ()
    event_type: str | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("CFP name must not be blank")
        if not self.source.strip():
            raise ValueError("CFP source must not be blank")
        for label, value in (("event_date", self.event_date), ("cfp_close", self.cfp_close)):
            if value is not None and not isinstance(value, datetime.date):
                raise TypeError(f"CFP {label} must be datetime.date or None")
        object.__setattr__(self, "metadata", MappingProxyType(dict(self.metadata)))

    @property
    def event_date_value(self) -> str:
        """Return the exact source date text, an ISO date, or ``TBA``."""
        return _date_text(self.event_date, self.event_date_text, unknown="TBA")

    @property
    def cfp_close_value(self) -> str:
        """Return the exact source deadline text, an ISO date, or an empty string."""
        return _date_text(self.cfp_close, self.cfp_close_text)


@dataclass(frozen=True, slots=True)
class CFPFilters:
    """Explicit consumer filters plus the native-source scope switch."""

    as_of: datetime.date
    close_on_or_after: datetime.date | None = None
    include_closed: bool = True
    excluded_topics: frozenset[str] = frozenset()
    apply_source_filters: bool = False

    @classmethod
    def current(
        cls,
        as_of: datetime.date,
        close_on_or_after: datetime.date,
        excluded_topics: Iterable[str] = (),
    ) -> CFPFilters:
        """Build the note pipeline's current and recently closed filter set."""
        return cls(
            as_of=as_of,
            close_on_or_after=close_on_or_after,
            include_closed=False,
            excluded_topics=frozenset(term.casefold() for term in excluded_topics),
            apply_source_filters=True,
        )

    @classmethod
    def all(cls, as_of: datetime.date) -> CFPFilters:
        """Build broad filters while retaining each parser's data validation."""
        return cls(as_of=as_of)


def parse_date(value: Any) -> datetime.date | None:
    """Parse a date or its leading ISO date without inventing unknown values."""
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    text = str(value or "").strip()
    if len(text) < 10:
        return None
    try:
        return datetime.date.fromisoformat(text[:10])
    except ValueError:
        return None


def _date_text(
    parsed: datetime.date | None, raw: str | None, *, unknown: str = ""
) -> str:
    if parsed is not None:
        if raw is not None and parse_date(raw) == parsed:
            return raw
        return parsed.isoformat()
    if raw is not None:
        return raw
    return unknown


def apply_common_filters(
    cfps: Iterable[CFP], filters: CFPFilters
) -> list[CFP]:
    """Apply consumer filters with inclusive dates and topic exclusions.

    Native source filters own the cutoff in current mode. This preserves manual
    table rows, whose parser deliberately has no rolling close-date cutoff.
    """
    excluded = tuple(
        term.casefold().strip()
        for term in filters.excluded_topics
        if term.strip()
    )
    selected = []
    for cfp in cfps:
        if (
            not filters.apply_source_filters
            and filters.close_on_or_after is not None
            and cfp.cfp_close is not None
            and cfp.cfp_close < filters.close_on_or_after
        ):
            continue
        if not filters.include_closed and cfp.metadata.get("closed"):
            continue
        searchable = [cfp.name.casefold(), *(topic.casefold() for topic in cfp.topics)]
        if any(
            term in value
            for term in excluded
            for value in searchable
        ):
            continue
        selected.append(cfp)
    return selected
