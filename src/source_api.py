"""Common source contract and side-effect-free multi-source collection."""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from cfp import CFP, CFPFilters, cfp_from_row, cfp_to_row


@dataclass(frozen=True, slots=True)
class SourceContext:
    """Runtime dependencies supplied to every source at construction."""

    cache: Path
    input_dir: Path
    offline: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "cache", Path(self.cache))
        object.__setattr__(self, "input_dir", Path(self.input_dir))


class CFPSource(Protocol):
    """The interface every registered CFP source implements."""

    name: str

    def get_cfps(self, filters: CFPFilters) -> list[CFP]:
        """Return normalized CFPs without writing notes or other consumer state."""
        ...


@dataclass
class CFPCollection:
    """Typed CFPs and non-fatal source errors from one collection run."""

    by_source: dict[str, list[CFP]]
    errors: dict[str, Exception]
    legacy_source_order: tuple[str, ...] | None = None

    def __post_init__(self) -> None:
        # Accept the previous dictionary shape at the compatibility boundary.
        self.by_source = {
            source: [
                item if isinstance(item, CFP) else cfp_from_row(item, source=source)
                for item in cfps
            ]
            for source, cfps in self.by_source.items()
        }
        self.errors = {
            source: error if isinstance(error, Exception) else RuntimeError(str(error))
            for source, error in self.errors.items()
        }

    @property
    def cfps(self) -> list[CFP]:
        """Return typed CFPs in source iteration order."""
        return [cfp for cfps in self.by_source.values() for cfp in cfps]

    @property
    def error_messages(self) -> dict[str, str]:
        """Return serializable errors for reports and compatibility consumers."""
        return {source: str(error) for source, error in self.errors.items()}

    @property
    def rows_by_source(self) -> dict[str, list[dict]]:
        """Return legacy rows for the note pipeline and existing report consumers."""
        return {
            source: [cfp_to_row(cfp) for cfp in cfps]
            for source, cfps in self.by_source.items()
        }

    @property
    def rows(self) -> list[dict]:
        """Return legacy rows in registry order when a wrapper supplies it."""
        by_source = self.rows_by_source
        if self.legacy_source_order is not None:
            return [
                row
                for source in self.legacy_source_order
                for row in by_source.get(source, [])
            ]
        return [row for rows in by_source.values() for row in rows]

    def raise_for_errors(self) -> None:
        """Enforce an all-sources-must-succeed consumer contract."""
        if self.errors:
            source = next(iter(self.errors))
            error = self.errors[source]
            raise RuntimeError(f"CFP source {source} failed: {error}") from error


def get_cfps(
    sources: Iterable[CFPSource],
    filters: CFPFilters,
    *,
    strict: bool = True,
) -> CFPCollection:
    """Collect source objects with strict or isolated per-source failures."""
    by_source: dict[str, list[CFP]] = {}
    errors: dict[str, Exception] = {}
    for source in sources:
        if source.name in by_source:
            raise ValueError(f"duplicate CFP source instance: {source.name!r}")
        try:
            by_source[source.name] = source.get_cfps(filters)
        except Exception as exc:
            if strict:
                raise
            by_source[source.name] = []
            errors[source.name] = exc
    return CFPCollection(by_source, errors)
