"""Canonical source registry and side-effect-free collection for a full refresh."""
from __future__ import annotations

import datetime
import importlib.util
import sys
from dataclasses import dataclass
from pathlib import Path


SRC_DIR = Path(__file__).resolve().parent


@dataclass(frozen=True)
class SourceSpec:
    name: str
    script: str
    priority: int


LISTING_SOURCES = (
    "agentconfs",
    "realtime-embedded-conferences",
    "ieee-ras",
    "ccf-deadlines",
)

# The priority belongs here, not in the writer and wrapper independently. Lower
# numbers describe richer sources and win when current rows identify one CFP.
SOURCE_SPECS = (
    SourceSpec("developers.events", "process-developer-events.py", 1),
    SourceSpec("cfp.ninja", "process-cfp-ninja.py", 2),
    SourceSpec("python-deadlines", "process-python-deadlines.py", 3),
    SourceSpec("agentconfs", "process-agentconfs.py", 4),
    SourceSpec("confs.tech", "process-confs-tech.py", 5),
    SourceSpec("adato-tracker", "process-adato-tracker.py", 6),
    SourceSpec("open-tech-cfps", "process-open-tech-cfps.py", 7),
    SourceSpec("realtime-embedded-conferences", "process-realtime-embedded-conferences.py", 8),
    SourceSpec("ieee-ras", "process-ieee-ras.py", 9),
    SourceSpec("ccf-deadlines", "process-ccf-deadlines.py", 10),
    SourceSpec("manual", "process-manual-input.py", 0),
)
SOURCE_NAMES = tuple(spec.name for spec in SOURCE_SPECS)
SOURCE_SCRIPTS = {spec.name: spec.script for spec in SOURCE_SPECS}
SOURCE_PRIORITY = {spec.name: spec.priority for spec in SOURCE_SPECS}


@dataclass(frozen=True)
class RunContext:
    today: datetime.date
    cutoff: datetime.date
    cache: Path
    input_dir: Path
    offline: bool = False


@dataclass
class CFPCollection:
    """Normalized CFP rows and non-fatal source errors from one collection run."""

    rows_by_source: dict[str, list[dict]]
    errors: dict[str, str]

    @property
    def rows(self) -> list[dict]:
        """Return rows in source-registry order for list-oriented consumers."""
        return [row for name in SOURCE_NAMES for row in self.rows_by_source.get(name, [])]

    def raise_for_errors(self) -> None:
        """Enforce the CFP note pipeline's all-sources-must-succeed contract."""
        if self.errors:
            source = next(iter(self.errors))
            raise RuntimeError(f"CFP source {source} failed: {self.errors[source]}")


_MODULES = {}


def load_source(name: str):
    """Load a hyphenated adapter once without executing its CLI entry point."""
    if name not in SOURCE_SCRIPTS:
        raise ValueError(f"unknown CFP source: {name!r}")
    if name not in _MODULES:
        module_name = "cfp_source_" + name.replace(".", "_").replace("-", "_")
        spec = importlib.util.spec_from_file_location(
            module_name, SRC_DIR / SOURCE_SCRIPTS[name]
        )
        if spec is None or spec.loader is None:
            raise ImportError(f"could not load CFP source {name}")
        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        spec.loader.exec_module(module)
        _MODULES[name] = module
    return _MODULES[name]


def collect_source(
    name: str, context: RunContext, *, apply_filters: bool = True
) -> list[dict]:
    """Return normalized CFP rows without writing notes or applying writer filters."""
    module = load_source(name)
    options = {"offline": context.offline, "apply_filters": apply_filters}
    if name == "developers.events":
        return module.collect_rows(
            context.cutoff, context.cache, context.offline, apply_filters=apply_filters
        )
    if name == "cfp.ninja":
        rows = module.collect_rows(
            context.cutoff, context.today, context.cache, **options
        )
    elif name == "python-deadlines":
        rows = module.collect_rows(
            context.cutoff, context.today, context.cache, **options
        )
    elif name == "confs.tech":
        rows = module.collect_rows(
            context.cutoff, context.today, context.cache, **options
        )
    elif name == "adato-tracker":
        rows = module.collect_rows(
            context.cutoff, context.today, context.cache, **options
        )
    elif name == "open-tech-cfps":
        rows = module.collect_rows(context.cutoff, context.cache, **options)
    elif name in LISTING_SOURCES:
        rows = module.collect_rows(
            context.cutoff, context.today, context.cache, **options
        )
    elif name == "manual":
        return module.collect_rows(
            context.input_dir,
            cache=context.cache,
            today=context.today,
            offline=context.offline,
            apply_filters=apply_filters,
        )
    else:  # Registry validation makes this unreachable.
        raise ValueError(f"unsupported CFP source: {name!r}")
    return [{**row, "source": name} for row in rows]


def collect_cfps(
    context: RunContext,
    names=SOURCE_NAMES,
    *,
    apply_filters: bool = True,
    strict: bool = True,
) -> CFPCollection:
    """Collect a reusable CFP list from selected registered source parsers.

    Consumer-owned topic filters default to the CFP tracker's behavior. Set
    ``apply_filters=False`` for other consumers. Non-strict runs retain errors
    beside successful rows so a recording search can remain resumable.
    """
    rows_by_source: dict[str, list[dict]] = {}
    errors: dict[str, str] = {}
    for name in names:
        try:
            rows_by_source[name] = collect_source(
                name, context, apply_filters=apply_filters
            )
        except Exception as exc:
            if strict:
                raise
            rows_by_source[name] = []
            errors[name] = str(exc)
    return CFPCollection(rows_by_source, errors)


def collect_all(names, context: RunContext) -> dict[str, list[dict]]:
    """Compatibility wrapper for the shared strict CFP-list collector."""
    return collect_cfps(context, names).rows_by_source


def cutoff_for(
    today: datetime.date, months_back: int = 1, past_days: int | None = None
) -> datetime.date:
    """Resolve the one lookback policy used by every network source."""
    days = past_days if past_days is not None else 30 * max(1, months_back)
    return today - datetime.timedelta(days=days)
