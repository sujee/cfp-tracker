#!/usr/bin/env python3
"""Wrapper that runs the full CFP pipeline (per-CFP files)."""
from __future__ import annotations

import argparse
import datetime
import importlib.util
import subprocess
from collections import Counter
import sys
from pathlib import Path

from cfp import CFPFilters
from paths import ARCHIVE_DIR, DATA_DIR
from reconcile import reconcile_cfps
from source_api import SourceContext, get_cfps
from source_filters import ignored_topics
from sources import SOURCE_NAMES, cutoff_for, registered_sources

BOLD = "\033[1m"
RESET = "\033[0m"


def _tty() -> bool:
    return sys.stdout.isatty()


def _style(text: str, code: str) -> str:
    return f"{code}{text}{RESET}" if _tty() else text


def _archive_orphans(data_dir: Path, archive_dir: Path, result, skipped_sources, retain_after=None):
    """Load the hyphenated archive CLI as a library for one planned move pass."""
    path = Path(__file__).resolve().with_name("archive-orphans.py")
    spec = importlib.util.spec_from_file_location("cfp_archive_orphans", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"could not load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.archive_orphans(
        data_dir,
        archive_dir,
        result.produced,
        skip_sources=skipped_sources,
        superseded=result.superseded,
        retain_after=retain_after,
    )


def included_event_types() -> set[str]:
    """Resolve and validate the configured event-type allow-list."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from cfp_writer import EVENT_TYPES, _event_type_included

    return {event_type for event_type in EVENT_TYPES if _event_type_included(event_type)}


# Source scripts, priorities, and collection live in sources.py.


def selected_sources() -> list[str]:
    """Resolve and validate the configured source allow-list.

    Unknown names, non-string entries, and an empty list raise ``ValueError``
    before anything runs (same fail-loudly contract as ``EVENT_TYPES``).
    """
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import config as _cfg

    configured = getattr(_cfg, "INPUT_SOURCES", None)
    if configured is None:
        return list(SOURCE_NAMES)
    if isinstance(configured, str) or not hasattr(configured, "__iter__"):
        raise ValueError("config.INPUT_SOURCES must be a list of source names")
    names: list[str] = []
    for item in configured:
        if not isinstance(item, str) or not item.strip():
            raise ValueError("config.INPUT_SOURCES must contain nonempty source names")
        name = item.strip()
        if name not in SOURCE_NAMES:
            raise ValueError(
                f"Unknown config.INPUT_SOURCES value: {name!r}; "
                f"choose from {', '.join(SOURCE_NAMES)}"
            )
        if name not in names:
            names.append(name)
    if not names:
        raise ValueError("config.INPUT_SOURCES must not be empty")
    return names


def collect_event_type_counts(data_dir: Path) -> dict[str, Counter]:
    """Count live CFP notes by stored source and resolved event type."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from cfp_writer import (
        FrontmatterError,
        _as_str,
        _event_name,
        _read_frontmatter,
        infer_event_type,
    )

    counts: dict[str, Counter] = {}
    if not data_dir.is_dir():
        return counts
    for path in sorted(data_dir.rglob("*.md")):
        try:
            fm, _ = _read_frontmatter(path)
        except (OSError, FrontmatterError):
            continue
        if _as_str(fm.get("type")) != "cfp":
            continue
        source = _as_str(fm.get("source")) or "unknown"
        event_type = _as_str(fm.get("event_type")).strip() or infer_event_type(_event_name(fm))
        counts.setdefault(source, Counter())[event_type] += 1
    return counts


def event_type_summary_lines(
    counts: dict[str, Counter], summaries: list[dict], included: set[str]
) -> list[str]:
    """Format a source × event-type matrix, starring configured types."""
    if not counts:
        return []
    from cfp_writer import EVENT_TYPES

    rows = [
        (summary["source"], "manual" if summary["source"] == "manual input" else summary["source"])
        for summary in summaries
    ]
    used = {key for _, key in rows}
    rows.extend((source, source) for source in sorted(set(counts) - used))
    event_types = list(EVENT_TYPES)
    event_types += sorted(
        {event_type for counter in counts.values() for event_type in counter}
        - set(event_types)
    )
    labels = {
        event_type: event_type + (" ★" if event_type in included else "")
        for event_type in event_types
    }
    name_w = max(len(label) for label, _ in rows + [("Total", "")]) + 2
    name_w = max(name_w, len("source") + 2)
    totals = Counter()
    for counter in counts.values():
        totals.update(counter)
    widths = {
        event_type: max(len(labels[event_type]), len(str(totals[event_type]))) + 2
        for event_type in event_types
    }
    header = f"{'source':<{name_w}}" + "".join(
        f"{labels[event_type]:>{widths[event_type]}}" for event_type in event_types
    )
    lines = [
        "",
        _style(" Event types (live notes; ★ = included in EVENT_TYPES)", BOLD),
        header,
        "-" * len(header),
    ]
    for label, source in rows:
        total = Counter(counts.get(source, Counter()))
        lines.append(
            f"{label:<{name_w}}"
            + "".join(
                f"{total[event_type]:>{widths[event_type]}}" for event_type in event_types
            )
        )
    lines.append("-" * len(header))
    lines.append(
        f"{'Total':<{name_w}}"
        + "".join(f"{totals[event_type]:>{widths[event_type]}}" for event_type in event_types)
    )
    return lines


def print_summary(
    summaries: list[dict],
    data_dir: Path,
    archived: int = 0,
    archive_dir: Path | None = None,
    included: set[str] | None = None,
) -> None:
    if not summaries:
        return
    new_total = sum(s["new"] for s in summaries)
    updated_total = sum(s["updated"] for s in summaries)
    unchanged_total = sum(s["unchanged"] for s in summaries)
    found_total = sum(s["found"] for s in summaries)

    name_w = max(len(s["source"]) for s in summaries) + 2
    name_w = max(name_w, len("Total"))
    header = (
        f"{'source':<{name_w}}{'found':>7}{'new':>7}{'updated':>9}{'unchanged':>11}"
    )

    lines = [
        "",
        "=" * len(header),
        _style(" CFP refresh summary", BOLD),
        "=" * len(header),
        header,
        "-" * len(header),
    ]
    for s in summaries:
        lines.append(
            f"{s['source']:<{name_w}}{s['found']:>7}{s['new']:>7}{s['updated']:>9}{s['unchanged']:>11}"
        )
    lines.append("-" * len(header))
    lines.append(
        f"{'Total':<{name_w}}{found_total:>7}{new_total:>7}{updated_total:>9}{unchanged_total:>11}"
    )

    # Count notes actually on disk (what cfps.base reads).
    on_disk = sum(1 for _ in data_dir.rglob("*.md")) if data_dir.is_dir() else 0

    lines.append("")
    lines.append(
        _style(
            f"  Found {found_total} CFPs across {len(summaries)} source(s)  ·  "
            f"{new_total} new  ·  {updated_total} updated  ·  {unchanged_total} already current",
            BOLD,
        )
    )
    lines.append(f"  {on_disk} notes on disk in {data_dir}")
    if archived:
        lines.append(f"  {archived} archived (orphans and merged duplicates) -> {archive_dir}")
    if included is None:
        included = included_event_types()
    lines.extend(event_type_summary_lines(collect_event_type_counts(data_dir), summaries, included))
    lines.append("=" * len(header))
    print("\n".join(lines))


def main() -> int:
    ap = argparse.ArgumentParser(description="Collect, reconcile, and archive CFP notes.")
    ap.add_argument(
        "--out", default=str(DATA_DIR), help=f"Live notes directory (default: {DATA_DIR})."
    )
    ap.add_argument("--input", default="input")
    ap.add_argument(
        "--archive",
        default=None,
        help=f"Archive destination (default: 'archived' beside --out, i.e. {ARCHIVE_DIR}).",
    )
    ap.add_argument(
        "--no-archive",
        action="store_true",
        help="Do not archive orphan or merged duplicate notes. Revision renames still occur.",
    )
    ap.add_argument("--today", default=datetime.date.today().isoformat())
    ap.add_argument(
        "--months-back",
        type=int,
        default=3,
        help="Lookback in 30-day units (default: 3, approximately 90 days).",
    )
    ap.add_argument(
        "--past-days",
        "--days-back",
        type=int,
        default=None,
        dest="past_days",
        help="Exact lookback in days. Overrides --months-back.",
    )
    ap.add_argument(
        "--cache",
        default=str(Path(__file__).resolve().parent.parent / "cache"),
        help="Shared HTTP cache directory.",
    )
    ap.add_argument(
        "--offline",
        action="store_true",
        help="Read only cached responses; do not access the network.",
    )
    # Accepted for compatibility with older wrapper commands. No report is built.
    ap.add_argument("--focus-tags", help=argparse.SUPPRESS)
    for legacy in ("--no-focus", "--no-frontmatter", "--no-backup"):
        ap.add_argument(legacy, action="store_true", help=argparse.SUPPRESS)
    ap.add_argument(
        "--prestige",
        default=None,
        help="Curated ranking table; default prestige.md at the repo root when present.",
    )
    ap.add_argument(
        "--no-prestige", action="store_true", help="Do not stamp curated prestige tiers."
    )
    args = ap.parse_args()
    included = included_event_types()
    selected = selected_sources()
    skipped_sources = {name for name in SOURCE_NAMES if name not in selected}

    here = Path(__file__).resolve().parent
    data_dir = Path(args.out).resolve()
    input_dir = Path(args.input).resolve()
    archive_dir = Path(args.archive).resolve() if args.archive else data_dir.parent / "archived"
    today = datetime.date.fromisoformat(args.today)
    cutoff = cutoff_for(today, args.months_back, args.past_days)
    context = SourceContext(
        cache=Path(args.cache).resolve(),
        input_dir=input_dir,
        offline=args.offline,
    )
    filters = CFPFilters.current(today, cutoff, ignored_topics())

    available = []
    for name in selected:
        if name == "manual" and not input_dir.is_dir():
            # Missing manual input is an unavailable source, not an empty source.
            print(f"skipping {name}: input dir not found: {input_dir}")
            skipped_sources.add(name)
            continue
        available.append(name)

    cfps_by_source = {}
    for name in available:
        print(f"> collecting {name}")
        try:
            collection = get_cfps(
                registered_sources(context, [name]), filters, strict=True
            )
            cfps_by_source.update(collection.by_source)
        except Exception as exc:
            print(f"source failed before note writes: {name}: {exc}", file=sys.stderr)
            return 1

    try:
        result = reconcile_cfps(
            data_dir,
            cfps_by_source,
            today=args.today,
            skipped_sources=skipped_sources,
        )
        archived = 0
        if not args.no_archive and data_dir.is_dir():
            moved = _archive_orphans(
                data_dir,
                archive_dir,
                result,
                skipped_sources,
                retain_after=cutoff,
            )
            archived = len(moved)
    except (OSError, ValueError) as exc:
        print(f"refresh failed: {exc}", file=sys.stderr)
        return 1

    # Curated ranking (prestige.md) -> `tier` on the matching notes. Runs last on
    # purpose: archiving has moved the orphans aside, and a refresh must never
    # undo a curated value. Silent when the table is absent (a fresh clone).
    prestige_file = (
        Path(args.prestige).resolve() if args.prestige else here.parent / "prestige.md"
    )
    if not args.no_prestige and prestige_file.is_file() and data_dir.is_dir():
        cmd = [
            sys.executable, str(here / "apply-prestige.py"),
            "--data", str(data_dir), "--list", str(prestige_file),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.stdout:
            print(proc.stdout, end="")
        if proc.stderr:
            print(proc.stderr, end="", file=sys.stderr)
        if proc.returncode != 0:
            print(f"step failed (exit {proc.returncode}): {cmd}", file=sys.stderr)
            return proc.returncode

    print_summary(result.summary_rows(), data_dir, archived, archive_dir, included)
    print("done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
