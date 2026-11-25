"""Canonical source registry and compatibility wrappers for CFP collection."""
from __future__ import annotations

import datetime
import importlib.util
import sys
from dataclasses import dataclass
from pathlib import Path

from cfp import CFP, CFPFilters, cfp_to_row
from source_api import CFPCollection, CFPSource, SourceContext, get_cfps
from source_filters import ignored_topics


SRC_DIR = Path(__file__).resolve().parent


@dataclass(frozen=True)
class SourceSpec:
    name: str
    script: str
    priority: int
    source_class: str


LISTING_SOURCES = (
    "agentconfs",
    "realtime-embedded-conferences",
    "ieee-ras",
    "ccf-deadlines",
)

# Lower numbers describe richer sources and win when current rows identify one
# CFP. Source construction remains lazy so importing the registry has no parser
# or network side effects.
SOURCE_SPECS = (
    SourceSpec("developers.events", "process-developer-events.py", 1, "DevelopersEventsSource"),
    SourceSpec("cfp.ninja", "process-cfp-ninja.py", 2, "CfpNinjaSource"),
    SourceSpec("python-deadlines", "process-python-deadlines.py", 3, "PythonDeadlinesSource"),
    SourceSpec("agentconfs", "process-agentconfs.py", 4, "AgentConfsSource"),
    SourceSpec("confs.tech", "process-confs-tech.py", 5, "ConfsTechSource"),
    SourceSpec("adato-tracker", "process-adato-tracker.py", 6, "AdatoTrackerSource"),
    SourceSpec("open-tech-cfps", "process-open-tech-cfps.py", 7, "OpenTechCfpsSource"),
    SourceSpec(
        "realtime-embedded-conferences",
        "process-realtime-embedded-conferences.py",
        8,
        "RealtimeEmbeddedConferencesSource",
    ),
    SourceSpec("ieee-ras", "process-ieee-ras.py", 9, "IeeeRasSource"),
    SourceSpec("ccf-deadlines", "process-ccf-deadlines.py", 10, "CcfDeadlinesSource"),
    SourceSpec("manual", "process-manual-input.py", 0, "ManualInputSource"),
)
SOURCE_NAMES = tuple(spec.name for spec in SOURCE_SPECS)
SOURCE_SCRIPTS = {spec.name: spec.script for spec in SOURCE_SPECS}
SOURCE_PRIORITY = {spec.name: spec.priority for spec in SOURCE_SPECS}
_SPECS = {spec.name: spec for spec in SOURCE_SPECS}


@dataclass(frozen=True)
class RunContext:
    """Legacy run options used to construct source context and filters."""

    today: datetime.date
    cutoff: datetime.date
    cache: Path
    input_dir: Path
    offline: bool = False

    def source_context(self) -> SourceContext:
        return SourceContext(
            cache=self.cache,
            input_dir=self.input_dir,
            offline=self.offline,
        )


def filters_for(context: RunContext, apply_filters: bool = True) -> CFPFilters:
    """Translate the legacy boolean into explicit consumer filters."""
    if apply_filters:
        return CFPFilters.current(
            context.today,
            context.cutoff,
            ignored_topics(),
        )
    return CFPFilters.all(context.today)


_MODULES = {}


def load_source(name: str):
    """Load a hyphenated adapter once without executing its CLI entry point."""
    if name not in _SPECS:
        raise ValueError(f"unknown CFP source: {name!r}")
    if name not in _MODULES:
        module_name = "cfp_source_" + name.replace(".", "_").replace("-", "_")
        spec = importlib.util.spec_from_file_location(
            module_name, SRC_DIR / _SPECS[name].script
        )
        if spec is None or spec.loader is None:
            raise ImportError(f"could not load CFP source {name}")
        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        spec.loader.exec_module(module)
        _MODULES[name] = module
    return _MODULES[name]


def create_source(name: str, context: SourceContext) -> CFPSource:
    """Construct a registered source without source-specific dispatch."""
    if name not in _SPECS:
        raise ValueError(f"unknown CFP source: {name!r}")
    spec = _SPECS[name]
    source_type = getattr(load_source(name), spec.source_class)
    source = source_type(context)
    if source.name != name:
        raise ValueError(
            f"registered CFP source {name!r} created {source.name!r}"
        )
    return source


@dataclass(frozen=True)
class _RegisteredSource:
    """Defer registration and imports so non-strict collection can isolate them."""

    name: str
    context: SourceContext

    def get_cfps(self, filters: CFPFilters) -> list[CFP]:
        return create_source(self.name, self.context).get_cfps(filters)


def collect_source(
    name: str, context: RunContext, *, apply_filters: bool = True
) -> list[dict]:
    """Compatibility wrapper returning legacy rows from the typed source API."""
    source = create_source(name, context.source_context())
    cfps = source.get_cfps(filters_for(context, apply_filters))
    return [cfp_to_row(cfp) for cfp in cfps]


def collect_cfps(
    context: RunContext,
    names=SOURCE_NAMES,
    *,
    apply_filters: bool = True,
    strict: bool = True,
) -> CFPCollection:
    """Collect registered sources through the common typed source coordinator."""
    selected = (
        _RegisteredSource(name, context.source_context())
        for name in names
    )
    collection = get_cfps(
        selected,
        filters_for(context, apply_filters),
        strict=strict,
    )
    collection.legacy_source_order = SOURCE_NAMES
    return collection


def collect_all(names, context: RunContext) -> dict[str, list[dict]]:
    """Compatibility wrapper for the shared strict CFP-list collector."""
    return collect_cfps(context, names).rows_by_source


def cutoff_for(
    today: datetime.date, months_back: int = 1, past_days: int | None = None
) -> datetime.date:
    """Resolve the one lookback policy used by every network source."""
    days = past_days if past_days is not None else 30 * max(1, months_back)
    return today - datetime.timedelta(days=days)
