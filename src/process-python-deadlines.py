#!/usr/bin/env python3
"""Parse CFPs from PythonDeadlin.es (jesperdramsch/python-deadlines)."""
from __future__ import annotations

import argparse
import datetime as _dt
import re
import sys
import urllib.error
from pathlib import Path

import yaml

from cfp import CFP, CFPFilters, apply_common_filters, parse_date
from http_cache import fetch_text
from paths import DATA_DIR
from source_api import SourceContext
from source_filters import ignored_topics

YAML_URL = "https://raw.githubusercontent.com/jesperdramsch/python-deadlines/main/_data/conferences.yml"


def _validate_text(text: str) -> bool:
    data = yaml.safe_load(text)
    if not isinstance(data, list) or not data:
        raise ValueError("python-deadlines: expected a nonempty YAML list")
    if not all(isinstance(item, dict) for item in data):
        raise ValueError("python-deadlines: expected every entry to be a mapping")
    return True


def _fetch_text(
    url: str,
    cache_path: Path | None = None,
    cache_key: str | None = None,
    offline: bool = False,
):
    return fetch_text(
        url,
        cache_path,
        cache_key,
        offline=offline,
        source="python-deadlines",
        validator=_validate_text,
    )


def _collect_cfps(
    cutoff: _dt.date,
    today: _dt.date,
    cache_path: Path | None = None,
    offline: bool = False,
    *,
    apply_filters: bool = True,
) -> list[CFP]:
    ignored = ignored_topics(apply_filters)

    text = _fetch_text(YAML_URL, cache_path, "python-deadlines-conferences.yml", offline=offline)
    data = yaml.safe_load(text)
    if not isinstance(data, list):
        return []

    cfps: list[CFP] = []
    seen: set[tuple[str, _dt.date]] = set()
    for ev in data:
        if not isinstance(ev, dict):
            continue
        name = str(ev.get("conference") or "").strip()
        if not name:
            continue
        if any(t in name.lower() for t in ignored):
            continue
        cfp_end = parse_date(ev.get("cfp"))
        if cfp_end is None or (apply_filters and cfp_end < cutoff):
            continue
        cfp_link = str(ev.get("cfp_link") or "").strip()
        if not cfp_link:
            continue
        key = (re.sub(r"[^a-z0-9]", "", name.lower()), cfp_end)
        if key in seen:
            continue
        seen.add(key)

        start = parse_date(ev.get("start"))
        place = str(ev.get("place") or "").strip()
        sub = ev.get("sub")
        if isinstance(sub, list):
            topics = [str(t).strip().lower() for t in sub if str(t).strip()]
        else:
            topics = [t.strip().lower() for t in str(sub or "").split(",") if t.strip()]
        event_url = str(ev.get("link") or "").strip()

        cfps.append(
            CFP(
                name=name,
                source="python-deadlines",
                cfp_url=cfp_link,
                event_url=event_url or None,
                event_date=start,
                cfp_close=cfp_end,
                location=place or None,
                topics=tuple(topics),
            )
        )
    return cfps


class PythonDeadlinesSource:
    name = "python-deadlines"

    def __init__(self, context: SourceContext) -> None:
        self.context = context

    def get_cfps(self, filters: CFPFilters) -> list[CFP]:
        cutoff = filters.close_on_or_after or _dt.date.min
        today = filters.as_of
        cfps = _collect_cfps(
            cutoff,
            today,
            self.context.cache,
            offline=self.context.offline,
            apply_filters=filters.apply_source_filters,
        )
        return apply_common_filters(cfps, filters)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(DATA_DIR))
    ap.add_argument("--today", default=_dt.date.today().isoformat())
    ap.add_argument("--months-back", type=int, default=1)
    ap.add_argument("--cache", default=str(Path(__file__).resolve().parent.parent / "cache"))
    ap.add_argument("--manifest", default=None)
    ap.add_argument("--superseded-manifest", default=None)
    ap.add_argument("--offline", action="store_true")
    args = ap.parse_args()

    today = _dt.date.fromisoformat(args.today)
    cutoff = today - _dt.timedelta(days=30 * max(1, args.months_back))

    context = SourceContext(
        cache=Path(args.cache), input_dir=Path("input"), offline=args.offline
    )
    filters = CFPFilters.current(today, cutoff, ignored_topics())
    cfps = PythonDeadlinesSource(context).get_cfps(filters)

    data_dir = Path(args.out).resolve()
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from cfp_writer import emit_cfps, summary_line

    counts = emit_cfps(
        data_dir,
        cfps,
        manifest=Path(args.manifest) if args.manifest else None,
        superseded_manifest=Path(args.superseded_manifest) if args.superseded_manifest else None,
        today=args.today,
    )

    print(summary_line("python-deadlines", len(cfps), counts["new"], counts["updated"],
                      counts["unchanged"] + counts["skipped"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())