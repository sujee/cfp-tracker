"""Shared-CFP recording discovery pipeline."""
from __future__ import annotations

import dataclasses
import datetime
import json
import re
import sys
from collections import Counter
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from agenda import MetadataStore, name_key, parse_agenda, event_id_for_cfp
from cfp import CFP, CFPFilters
from discovery import Discovery, choose_recording
from http_cache import write_text_atomic
from reconcile import select_current_groups
from source_api import CFPCollection, SourceContext, get_cfps
from sources import SOURCE_NAMES, registered_sources
from verify import YouTubeVerifier


ACADEMIC_ROUND = re.compile(
    r"\s+\((abstract|submission|rebuttal|decision)(?::[^)]*)?\)\s*$",
    re.IGNORECASE,
)


def _json_default(value):
    """Serialize typed source values without converting them for processing."""
    if isinstance(value, CFP):
        return {
            field.name: getattr(value, field.name)
            for field in dataclasses.fields(value)
        }
    if isinstance(value, Mapping):
        return dict(value)
    if isinstance(value, (datetime.date, datetime.datetime)):
        return value.isoformat()
    if isinstance(value, (set, frozenset)):
        return sorted(value)
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def unique_conferences(collection: CFPCollection) -> list[CFP]:
    """Share current-CFP selection, then search once per academic event edition."""
    usable = {
        source: [cfp for cfp in cfps if cfp.name.strip()]
        for source, cfps in collection.by_source.items()
    }
    groups = select_current_groups(usable)
    cfps = [group[0].cfp for group in groups]
    editions: dict[tuple[str, str, str], CFP] = {}
    for cfp in cfps:
        original_name = cfp.name
        event_name = (
            ACADEMIC_ROUND.sub("", original_name).strip()
            if cfp.source == "ccf-deadlines" else original_name
        )
        key = (
            cfp.event_date_value,
            event_name.casefold(),
            (cfp.location or "").casefold(),
        )
        existing = editions.get(key)
        if existing is None:
            editions[key] = dataclasses.replace(
                cfp,
                name=event_name,
                metadata={
                    **cfp.metadata,
                    "cfp_round_names": (
                        [original_name] if event_name != original_name else []
                    ),
                    "alternatives": [],
                },
            )
        else:
            editions[key] = dataclasses.replace(
                existing,
                metadata={
                    **existing.metadata,
                    "cfp_round_names": [
                        *existing.metadata["cfp_round_names"], original_name
                    ],
                    "alternatives": [*existing.metadata["alternatives"], cfp],
                },
            )
    return sorted(
        editions.values(),
        key=lambda cfp: (cfp.event_date_value, cfp.name.casefold()),
    )


def load_approvals(path: Path | None) -> dict[str, dict]:
    if path is None:
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, list):
        return {item["url"]: item for item in data if item.get("verified") is True}
    return {url: value for url, value in data.items() if value.get("verified") is True}


def _recording_result(cfp: CFP, **fields) -> dict:
    """Attach the legacy report representation only when creating a result."""
    def serialize(source: CFP) -> dict:
        source_row = dict(source.metadata)
        if source_row.get("alternatives"):
            source_row["alternatives"] = [
                serialize(alternative)
                for alternative in source_row["alternatives"]
            ]
        source_row.update({
            "name": source.name,
            "event_date": source.event_date_value,
            "location": source.location or "",
            "country": source.country or "",
            "cfp_close": source.cfp_close_value,
            "topics": list(source.topics),
            "event_url": source.event_url or "",
            "cfp_url": source.cfp_url or "",
            "source": source.source,
        })
        if source.benefits:
            source_row["benefits"] = list(source.benefits)
        if source.languages:
            source_row["languages"] = list(source.languages)
        if source.event_type:
            source_row["event_type"] = source.event_type
        return source_row

    return {"source_row": serialize(cfp), **fields}


def existing_recording_for_cfp(
    cfp: CFP, agenda_events, store: MetadataStore
):
    """Return an existing series association before any network research."""
    compact_series = name_key(cfp.name, include_year=False).replace(" ", "")
    if not compact_series:
        return None
    source_location = set(name_key(cfp.location).split())
    associated = []
    for event in agenda_events:
        if name_key(event.name, include_year=False).replace(" ", "") != compact_series:
            continue
        recording = store.recording_for(event.event_id)
        if not recording:
            continue
        same_year_count = sum(
            candidate.start_date[:4] == event.start_date[:4]
            and name_key(candidate.name, include_year=False).replace(" ", "") == compact_series
            for candidate in agenda_events
        )
        if same_year_count > 1:
            event_location = set(name_key(event.location).split())
            if not source_location & event_location:
                continue
        associated.append((event, recording))
    if not associated:
        return None
    return sorted(associated, key=lambda item: item[0].start_date, reverse=True)[0]


def discover_one(
    cfp: CFP,
    discovery: Discovery,
    verifier: YouTubeVerifier,
    agenda_events,
    store: MetadataStore,
    approvals: dict[str, dict],
    max_editions: int,
) -> dict:
    associated = existing_recording_for_cfp(cfp, agenda_events, store)
    if associated:
        event, existing = associated
        return _recording_result(
            cfp,
            event_id=event.event_id,
            status="already_recorded",
            recording=existing,
        )
    requested_id = event_id_for_cfp(cfp, agenda_events)
    website_candidates, website_status = discovery.website(cfp.event_url or "")
    issues = [] if website_status in {"live", "cache"} else [f"website: {website_status}"]
    all_candidates = list(website_candidates)
    # An official-site playlist has the strongest provenance and avoids an extra search.
    if not any(item.get("kind") == "youtube-playlist" for item in website_candidates):
        requested_year_match = cfp.event_date_value[:4]
        current_year = discovery.today.year
        if requested_year_match.isdigit():
            search_year = min(int(requested_year_match), current_year)
            youtube_candidates, youtube_issues = discovery.youtube(
                cfp.name, search_year, max_editions
            )
            all_candidates.extend(youtube_candidates)
            issues.extend(f"YouTube: {issue}" for issue in youtube_issues)
    accepted = []
    rejected = []
    for candidate in all_candidates:
        manually_approved = candidate["url"] in approvals
        if manually_approved:
            candidate = {**candidate, "evidence": candidate.get("evidence", "") + " Human review approved official ownership."}
        verified, reason = verifier.verify(
            candidate, cfp, agenda_events, manually_approved=manually_approved, store=store
        )
        if verified:
            accepted.append(verified)
        else:
            rejected.append({**candidate, "review_reason": reason})
    chosen = choose_recording(accepted)
    if chosen:
        if store.recording_for(chosen["event_id"]):
            return _recording_result(
                cfp,
                event_id=requested_id,
                status="already_recorded",
                recording=store.recording_for(chosen["event_id"]),
            )
        return _recording_result(
            cfp,
            event_id=requested_id,
            status="verified",
            recording=chosen,
            rejected_candidates=rejected,
            issues=issues,
        )
    status = "needs_review" if all_candidates or issues else "not_found"
    return _recording_result(
        cfp,
        event_id=requested_id,
        status=status,
        candidates=rejected,
        issues=issues,
    )


def render_report(
    path: Path, results: list[dict], collection: CFPCollection,
    apply_changes: bool, *, sweep_complete: bool = True,
) -> None:
    additions = [item for item in results if item["status"] in {"added", "verified"}]
    existing = [item for item in results if item["status"] in {"already_recorded", "existing"}]
    counts = Counter(item["status"] for item in results)
    source_counts = {name: len(cfps) for name, cfps in collection.by_source.items()}
    collection_errors = collection.error_messages
    lines = [
        "# New conference recordings",
        "",
        f"Generated {datetime.date.today().isoformat()}.",
        "",
        "## Summary",
        "",
        f"- New verified recording discoveries: {len(additions)}.",
        f"- Sweep status: {'complete' if sweep_complete else 'in progress'}.",
        f"- Collection status: {'complete' if not collection.errors else 'partial; some sources failed'}.",
        f"- Metadata changes applied: {'yes' if apply_changes else 'no'}.",
        f"- Conferences compared: {len(results)}.",
        f"- Conferences with recordings already present: {len(existing)}.",
        f"- Conferences needing review: {counts['needs_review']}.",
        f"- Completed searches without a candidate: {counts['not_found']}.",
        "",
        "## New discoveries",
        "",
    ]
    if not additions:
        lines.extend(["No new recording passed every verification gate.", ""])
    else:
        lines.extend([
            "| Requested conference | Recording edition | Recording | Verification evidence |",
            "| --- | --- | --- | --- |",
        ])
        for item in additions:
            recording = item["recording"]
            name = str(item["source_row"].get("name", "")).replace("|", "\\|")
            edition = f"{recording['recording_event_name']} ({recording['recording_event_date']})"
            evidence = recording["evidence"].replace("|", "\\|")
            lines.append(f"| {name} | {edition} | [Open recording]({recording['url']}) | {evidence} |")
        lines.append("")
    lines.extend([
        "## Conferences with recordings already present",
        "",
    ])
    if not existing:
        lines.extend(["No conference in these results had an existing recording association.", ""])
    else:
        lines.extend([
            "| Conference | Recording edition | Existing recording |",
            "| --- | --- | --- |",
        ])
        for item in existing:
            recording = item["recording"]
            name = str(item["source_row"].get("name", "")).replace("|", "\\|")
            if isinstance(recording, str):
                edition = item.get("event_id", "recorded edition")
                url = recording
            else:
                edition = f"{recording['recording_event_name']} ({recording['recording_event_date']})"
                url = recording["url"]
            lines.append(f"| {name} | {edition} | [Open recording]({url}) |")
        lines.append("")
    lines.extend([
        "## Source collection",
        "",
        "| Source | CFP rows | Collection error |",
        "| --- | ---: | --- |",
    ])
    for source in SOURCE_NAMES:
        if source not in source_counts:
            continue
        lines.append(f"| {source} | {source_counts[source]} | {collection_errors.get(source, '')} |")
    lines.extend([
        "",
        "## Review status",
        "",
        "The new-discoveries table contains only verified additions. The existing table lists prior metadata associations. Candidate links and blocked searches are retained in the JSON report for evidence-based review.",
        "",
    ])
    write_text_atomic(path, "\n".join(lines))


def write_reports(
    output: Path, results: list[dict], collection: CFPCollection, *, today: datetime.date,
    agenda_repo: Path, apply_changes: bool, sweep_complete: bool,
) -> None:
    """Publish complete or interim reports using one output contract."""
    output = Path(output)
    render_report(
        output.with_suffix(".md"), results, collection, apply_changes,
        sweep_complete=sweep_complete,
    )
    write_text_atomic(
        output.with_suffix(".json"),
        json.dumps(
            {
                "generated": today.isoformat(),
                "agenda_repo": str(agenda_repo),
                "sweep_complete": sweep_complete,
                "collection_errors": collection.error_messages,
                "results": results,
            },
            ensure_ascii=False,
            indent=2,
            default=_json_default,
        ),
    )


def run(args) -> int:
    today = datetime.date.fromisoformat(args.today)
    cache = Path(args.cache).resolve()
    context = SourceContext(
        cache=cache / "sources",
        input_dir=Path(args.input).resolve(),
        offline=args.offline,
    )
    names = args.source or list(SOURCE_NAMES)
    print(f"Collecting CFPs from {len(names)} registered sources", flush=True)
    collection = get_cfps(
        registered_sources(context, names), CFPFilters.all(today), strict=False
    )
    collected_cfps_text = json.dumps(
        collection.by_source, ensure_ascii=False, indent=2, default=_json_default
    )
    write_text_atomic(cache / "collected-cfps.json", collected_cfps_text)
    for source, error in collection.errors.items():
        print(f"warning: {source}: {error}", file=sys.stderr)

    agenda_repo = Path(args.agenda_repo).resolve()
    agenda = parse_agenda([agenda_repo / "README.md", *sorted((agenda_repo / "archives").glob("*.md"))])
    store = MetadataStore(agenda_repo / "METADATA.csv")
    cfps = unique_conferences(collection)
    output = Path(args.output).resolve()
    write_reports(
        output, [], collection, today=today, agenda_repo=agenda_repo,
        apply_changes=not args.dry_run, sweep_complete=False,
    )
    if args.max_events:
        cfps = cfps[: args.max_events]
    approvals = load_approvals(Path(args.approvals).resolve() if args.approvals else None)
    discovery = Discovery(
        cache, offline=args.offline, delay=args.delay, yt_dlp=args.yt_dlp, today=today
    )
    verifier = YouTubeVerifier(cache, yt_dlp=args.yt_dlp, offline=args.offline)
    results = []
    checkpoint_dir = cache / "results"

    def process(index, cfp):
        print(f"[{index}/{len(cfps)}] {cfp.event_date_value} {cfp.name}", flush=True)
        try:
            result = discover_one(
                cfp, discovery, verifier, agenda, store, approvals, args.max_editions
            )
        except Exception as exc:
            result = _recording_result(
                cfp, status="needs_review", issues=[f"pipeline: {exc}"]
            )
        return index, result

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = [pool.submit(process, index, cfp) for index, cfp in enumerate(cfps, 1)]
        for future in as_completed(futures):
            index, result = future.result()
            if result["status"] == "verified" and not args.dry_run:
                recording = result["recording"]
                change = store.add_recording(recording["event_id"], recording["url"])
                if change != "existing":
                    store.save()
                result["status"] = "existing" if change == "existing" else "added"
                result["metadata_change"] = change
            results.append(result)
            write_text_atomic(
                checkpoint_dir / f"{index:05d}.json",
                json.dumps(result, ensure_ascii=False, indent=2, default=_json_default),
            )
            if result["status"] in {"added", "existing"}:
                print(f"  added: {result['recording']['url']}", flush=True)
            if len(results) % 25 == 0:
                write_reports(
                    output, results, collection, today=today, agenda_repo=agenda_repo,
                    apply_changes=not args.dry_run, sweep_complete=False,
                )
    results.sort(key=lambda item: (
        str(item.get("source_row", {}).get("event_date") or ""),
        str(item.get("source_row", {}).get("name") or "").casefold(),
    ))
    write_reports(
        output, results, collection, today=today, agenda_repo=agenda_repo,
        apply_changes=not args.dry_run, sweep_complete=True,
    )
    counts = Counter(item["status"] for item in results)
    print(f"Done: {dict(counts)}", flush=True)
    print(f"Report: {output.with_suffix('.md')}", flush=True)
    return 0 if not collection.errors else 1
