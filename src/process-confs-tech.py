#!/usr/bin/env python3
"""Parse CFPs from confs.tech (github.com/tech-conferences/conference-data)."""
from __future__ import annotations

import argparse
import datetime as _dt
import re
import sys
import urllib.error
from dataclasses import replace
from pathlib import Path

from cfp import CFP, CFPFilters, apply_common_filters, parse_date
from http_cache import fetch_json
from paths import DATA_DIR
from source_api import SourceContext
from source_filters import confs_tech_topics, ignored_topics

GITHUB_API = "https://api.github.com/repos/tech-conferences/conference-data/contents/conferences"
RAW_BASE = "https://raw.githubusercontent.com/tech-conferences/conference-data/master/conferences"


def _validate_listing(data, year: int) -> bool:
    if not isinstance(data, list) or not data:
        raise ValueError(f"confs.tech {year}: expected a nonempty topic listing")
    topic_items = []
    for item in data:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str):
            raise ValueError(f"confs.tech {year}: malformed topic listing entry")
        if item["name"].endswith(".json"):
            topic_items.append(item)
    if not topic_items:
        raise ValueError(f"confs.tech {year}: topic listing contains no JSON files")
    return True


def _validate_topic_events(data, year: int, filename: str) -> bool:
    if not isinstance(data, list):
        raise ValueError(f"confs.tech {year}/{filename}: expected a list of events")
    if not all(isinstance(event, dict) for event in data):
        raise ValueError(
            f"confs.tech {year}/{filename}: expected every event to be an object"
        )
    return True


def _fetch_json(
    url: str,
    cache_path: Path | None = None,
    cache_key: str | None = None,
    offline: bool = False,
    validator=None,
):
    """Fetch JSON through the shared online-first cache."""
    return fetch_json(
        url,
        cache_path,
        cache_key,
        offline=offline,
        source="confs.tech",
        accept="application/vnd.github+json",
        validator=validator,
    )


_DISCOVERED: set[str] = set()


def _collect_cfps(
    cutoff: _dt.date,
    today: _dt.date,
    cache_path: Path | None = None,
    offline: bool = False,
    *,
    apply_filters: bool = True,
) -> list[CFP]:
    cfps: list[CFP] = []
    seen = {}
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import cfp_writer as _writer

    selected_topics = {
        topic.replace("_", "-") for topic in confs_tech_topics(apply_filters)
    }
    ignored = ignored_topics(apply_filters)

    for year in (today.year, today.year + 1):
        try:
            listing = _fetch_json(
                f"{GITHUB_API}/{year}",
                cache_path,
                f"confs-tech-listing-{year}.json",
                offline=offline,
                validator=lambda data, year=year: _validate_listing(data, year),
            )
        except Exception as exc:
            if (
                year == today.year + 1
                and isinstance(exc, urllib.error.HTTPError)
                and exc.code == 404
            ):
                continue
            raise RuntimeError(
                f"confs.tech: could not list conferences/{year}: {exc}"
            ) from exc
        _validate_listing(listing, year)
        topic_items = [item for item in listing if item["name"].endswith(".json")]

        for item in topic_items:
            topic = item["name"].removesuffix(".json")
            _DISCOVERED.add(topic)
            if (
                selected_topics
                and topic != "general"
                and topic.lower().replace("_", "-") not in selected_topics
            ):
                continue
            try:
                data = _fetch_json(
                    f"{RAW_BASE}/{year}/{item['name']}",
                    cache_path,
                    f"confs-tech-{year}-{item['name']}",
                    offline=offline,
                    validator=lambda data, year=year, filename=item["name"]: (
                        _validate_topic_events(data, year, filename)
                    ),
                )
            except Exception as exc:
                raise RuntimeError(
                    f"confs.tech: could not fetch {year}/{item['name']}: {exc}"
                ) from exc
            _validate_topic_events(data, year, item["name"])
            for ev in data:
                cfp_end = parse_date(ev.get("cfpEndDate"))
                if cfp_end is None or (apply_filters and cfp_end < cutoff):
                    continue
                name = ev.get("name") or ""
                if not apply_filters and not (name and ev.get("cfpUrl")):
                    continue
                if any(t in name.lower() for t in ignored):
                    continue
                start = parse_date(ev.get("startDate"))
                online = ev.get("online") is True
                country = "Online" if online else (ev.get("country") or "")
                loc_parts = [ev.get("city"), ev.get("country")]
                loc = "Online" if online else (", ".join(p for p in loc_parts if p) or "—")
                key = (
                    re.sub(r"[^a-z0-9]", "", name.lower()),
                    cfp_end,
                    start,
                    loc.casefold(),
                    _writer._url_key(ev.get("cfpUrl")),
                )
                topic_values = () if topic == "general" else (topic,)
                if key in seen:
                    previous = cfps[seen[key]]
                    cfps[seen[key]] = replace(
                        previous,
                        topics=tuple(dict.fromkeys(previous.topics + topic_values)),
                    )
                    continue
                seen[key] = len(cfps)
                event_url = str(ev.get("url") or "").strip()
                cfp_url = str(ev.get("cfpUrl") or "").strip()
                cfps.append(
                    CFP(
                        name=name.strip(),
                        source="confs.tech",
                        cfp_url=cfp_url or None,
                        event_url=event_url or None,
                        event_date=start,
                        cfp_close=cfp_end,
                        location=loc,
                        country=country or None,
                        topics=topic_values,
                    )
                )
    return cfps


class ConfsTechSource:
    name = "confs.tech"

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


DISCOVERED_TOPICS_PATH = Path(__file__).resolve().with_name("discovered-topics.txt")


def write_discovered_topics(topics: set[str], path: Path | str | None = None) -> None:
    """Write upstream topic names for reference; never used for extraction."""
    dest = Path(path) if path is not None else DISCOVERED_TOPICS_PATH
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text("".join(f"{topic}\n" for topic in sorted(topics)), encoding="utf-8")
    except OSError as exc:
        print(f"could not write {dest}: {exc}", file=sys.stderr)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(DATA_DIR))
    ap.add_argument("--today", default=_dt.date.today().isoformat())
    ap.add_argument("--months-back", type=int, default=1)
    ap.add_argument("--cache", default=str(Path(__file__).resolve().parent.parent / "cache"))
    ap.add_argument("--manifest", default=None)
    ap.add_argument("--superseded-manifest", default=None)
    ap.add_argument(
        "--offline",
        action="store_true",
        help="Read only cached responses; do not access the network.",
    )
    ap.add_argument(
        "--write-discovered-topics",
        action="store_true",
        help="Write the upstream topic reference after a successful fetch.",
    )
    args = ap.parse_args()

    today = _dt.date.fromisoformat(args.today)
    cutoff = today - _dt.timedelta(days=30 * max(1, args.months_back))

    context = SourceContext(
        cache=Path(args.cache), input_dir=Path("input"), offline=args.offline
    )
    filters = CFPFilters.current(today, cutoff, ignored_topics())
    cfps = ConfsTechSource(context).get_cfps(filters)
    if args.write_discovered_topics:
        write_discovered_topics(_DISCOVERED)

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

    print(summary_line("confs.tech", len(cfps), counts["new"], counts["updated"],
                       counts["unchanged"] + counts["skipped"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
