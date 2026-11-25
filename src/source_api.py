"""Common source contract and side-effect-free multi-source collection."""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from cfp import CFP, CFPFilters


@dataclass(frozen=True, slots=True)
class SourceContext:
    """Runtime dependencies supplied to every source at construction."""

    cache: Path | None
    input_dir: Path
    offline: bool = False

    def __post_init__(self) -> None:
        if self.cache is not None:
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

    @property
    def cfps(self) -> list[CFP]:
        """Return typed CFPs in source iteration order."""
        return [cfp for cfps in self.by_source.values() for cfp in cfps]

    @property
    def error_messages(self) -> dict[str, str]:
        """Return serializable errors for reports."""
        return {source: str(error) for source, error in self.errors.items()}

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
