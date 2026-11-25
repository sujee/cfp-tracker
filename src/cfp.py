"""Typed CFP domain objects and consumer-owned collection filters."""
from __future__ import annotations

import datetime
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any


_RAW_EVENT_DATE = "_source_event_date_text"
_RAW_CFP_CLOSE = "_source_cfp_close_text"
_PRESENT_LIST_KEYS = "_source_present_list_keys"
_INTERNAL_KEYS = {_RAW_EVENT_DATE, _RAW_CFP_CLOSE, _PRESENT_LIST_KEYS}
_STANDARD_KEYS = {
    "name",
    "source",
    "cfp_url",
    "event_url",
    "event_date",
    "cfp_close",
    "location",
    "country",
    "topics",
    "languages",
    "benefits",
    "event_type",
}


@dataclass(frozen=True, slots=True)
class CFP:
    """One source's normalized CFP or deadline round for an event edition."""

    name: str
    source: str
    cfp_url: str | None = None
    event_url: str | None = None
    event_date: datetime.date | None = None
    cfp_close: datetime.date | None = None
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
        object.__setattr__(self, "metadata", MappingProxyType(dict(self.metadata)))


@dataclass(frozen=True, slots=True)
class CFPFilters:
    """Explicit consumer filters plus the legacy native-source scope switch.

    ``include_closed`` controls explicit source close markers. The inclusive
    cutoff controls old deadlines independently.
    """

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


def _optional_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _tuple_of_text(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        value = [value]
    return tuple(text for item in value if (text := str(item).strip()))


def _date_value(value: Any) -> datetime.date | None:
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


def cfp_from_row(row: Mapping[str, Any], *, source: str | None = None) -> CFP:
    """Convert a legacy normalized row without losing its source date text."""
    metadata = {
        key: value for key, value in row.items() if key not in _STANDARD_KEYS
    }
    metadata[_RAW_EVENT_DATE] = row.get("event_date")
    metadata[_RAW_CFP_CLOSE] = row.get("cfp_close")
    metadata[_PRESENT_LIST_KEYS] = frozenset(
        key for key in ("benefits", "languages") if key in row
    )
    return CFP(
        name=str(row.get("name") or "").strip(),
        source=str(source or row.get("source") or "").strip(),
        cfp_url=_optional_text(row.get("cfp_url")),
        event_url=_optional_text(row.get("event_url")),
        event_date=_date_value(row.get("event_date")),
        cfp_close=_date_value(row.get("cfp_close")),
        location=_optional_text(row.get("location")),
        country=_optional_text(row.get("country")),
        topics=_tuple_of_text(row.get("topics")),
        languages=_tuple_of_text(row.get("languages")),
        benefits=_tuple_of_text(row.get("benefits")),
        event_type=_optional_text(row.get("event_type")),
        metadata=metadata,
    )


def _date_text(
    parsed: datetime.date | None, raw: Any, *, unknown: str = ""
) -> str:
    if parsed is not None:
        if raw is not None and _date_value(raw) == parsed:
            return str(raw)
        return parsed.isoformat()
    if raw is not None:
        return str(raw)
    return unknown


def cfp_to_row(cfp: CFP) -> dict[str, Any]:
    """Serialize a CFP to the legacy writer and reconciler row shape."""
    row = {
        key: value
        for key, value in cfp.metadata.items()
        if key not in _INTERNAL_KEYS
    }
    row.update(
        {
            "name": cfp.name,
            "event_date": _date_text(
                cfp.event_date,
                cfp.metadata.get(_RAW_EVENT_DATE),
                unknown="TBA",
            ),
            "location": cfp.location or "",
            "country": cfp.country or "",
            "cfp_close": _date_text(
                cfp.cfp_close, cfp.metadata.get(_RAW_CFP_CLOSE)
            ),
            "topics": list(cfp.topics),
            "event_url": cfp.event_url or "",
            "cfp_url": cfp.cfp_url or "",
            "source": cfp.source,
        }
    )
    present_lists = cfp.metadata.get(_PRESENT_LIST_KEYS, frozenset())
    if cfp.benefits or "benefits" in present_lists:
        row["benefits"] = list(cfp.benefits)
    if cfp.languages or "languages" in present_lists:
        row["languages"] = list(cfp.languages)
    if cfp.event_type:
        row["event_type"] = cfp.event_type
    return row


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


def cfps_from_rows(
    rows: Iterable[Mapping[str, Any]],
    *,
    source: str,
    filters: CFPFilters,
) -> list[CFP]:
    """Adapt a legacy parser to the typed source contract."""
    cfps = [cfp_from_row(row, source=source) for row in rows]
    return apply_common_filters(cfps, filters)
