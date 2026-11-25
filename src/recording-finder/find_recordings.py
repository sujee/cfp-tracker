#!/usr/bin/env python3
"""Find and import recordings for conferences exposed by the CFP source API."""
from __future__ import annotations

import argparse
import datetime
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT_SRC = HERE.parent
for path in (HERE, PROJECT_SRC):
    sys.path.insert(0, str(path))

from runner import run
from sources import SOURCE_NAMES


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(
        description="Collect every registered CFP source and discover official recording collections."
    )
    result.add_argument(
        "--agenda-repo",
        required=True,
        help="developers-conferences-agenda checkout to compare and update.",
    )
    result.add_argument("--cache", default="cache/recording-finder")
    result.add_argument("--input", default="input")
    result.add_argument(
        "--output",
        default="reports/New conference recordings",
        help="Report basename. The tool writes .md and .json files.",
    )
    result.add_argument("--today", default=datetime.date.today().isoformat())
    result.add_argument(
        "--first-year", type=int, default=1900,
        help="Earliest CFP close year to collect. Default includes every available year.",
    )
    result.add_argument(
        "--source", action="append", choices=SOURCE_NAMES,
        help="Collect only this registered source. Repeat to select several. Default: all.",
    )
    result.add_argument("--max-events", type=int, default=0, help=argparse.SUPPRESS)
    result.add_argument(
        "--max-editions", type=int, default=3,
        help="Try at most this many past years during YouTube search. Default: 3.",
    )
    result.add_argument("--delay", type=float, default=2.0, help="Seconds between a worker's YouTube searches.")
    result.add_argument("--workers", type=int, default=2, help="Concurrent discovery jobs. Default: 2.")
    result.add_argument("--yt-dlp", default="yt-dlp")
    result.add_argument(
        "--approvals",
        help="JSON URL map or list with verified=true for agent-reviewed YouTube ownership.",
    )
    result.add_argument("--offline", action="store_true", help="Use only cached source and discovery responses.")
    result.add_argument("--dry-run", action="store_true", help="Write reports without changing METADATA.csv.")
    return result


def main() -> int:
    args = parser().parse_args()
    if args.first_year < 1 or args.first_year > 9999:
        parser().error("--first-year must be between 1 and 9999")
    if args.max_editions < 1:
        parser().error("--max-editions must be at least 1")
    if args.delay < 0:
        parser().error("--delay cannot be negative")
    if not 1 <= args.workers <= 8:
        parser().error("--workers must be between 1 and 8")
    return run(args)


if __name__ == "__main__":
    raise SystemExit(main())
