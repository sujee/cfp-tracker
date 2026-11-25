"""Shared-CFP recording discovery pipeline."""
from __future__ import annotations

import datetime
import json
import re
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from agenda import MetadataStore, name_key, parse_agenda, event_id_for_row
from discovery import Discovery, choose_recording
from http_cache import write_text_atomic
from reconcile import select_current_groups
from sources import RunContext, SOURCE_NAMES, collect_cfps
from verify import YouTubeVerifier


ACADEMIC_ROUND = re.compile(
    r"\s+\((abstract|submission|rebuttal|decision)(?::[^)]*)?\)\s*$",
    re.IGNORECASE,
)


def unique_conferences(collection) -> list[dict]:
    """Share current-CFP selection, then search once per academic event edition."""
    usable = {}
    for source, rows in collection.rows_by_source.items():
        usable[source] = [row for row in rows if str(row.get("name") or "").strip()]
    groups = select_current_groups(usable)
    rows = [group[0].row for group in groups]
    editions: dict[tuple[str, str, str], dict] = {}
    for row in rows:
        original_name = str(row.get("name") or "")
        event_name = (
            ACADEMIC_ROUND.sub("", original_name).strip()
            if row.get("source") == "ccf-deadlines" else original_name
        )
        key = (
            str(row.get("event_date") or ""),
            event_name.casefold(),
            str(row.get("location") or "").casefold(),
        )
        existing = editions.get(key)
        if existing is None:
            editions[key] = {
                **row,
                "name": event_name,
                "cfp_round_names": [original_name] if event_name != original_name else [],
                "alternatives": [],
            }
        else:
            existing["cfp_round_names"].append(original_name)
            existing["alternatives"].append(row)
    return sorted(
        editions.values(),
        key=lambda row: (str(row.get("event_date") or ""), str(row.get("name") or "").casefold()),
    )


def load_approvals(path: Path | None) -> dict[str, dict]:
    if path is None:
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, list):
        return {item["url"]: item for item in data if item.get("verified") is True}
    return {url: value for url, value in data.items() if value.get("verified") is True}


def existing_recording_for_row(
    row: dict, agenda_events, store: MetadataStore
):
    """Return an existing series association before any network research."""
    series = str(row.get("name") or "")
    compact_series = name_key(series, include_year=False).replace(" ", "")
    if not compact_series:
        return None
    source_location = set(name_key(row.get("location")).split())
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
    row: dict,
    discovery: Discovery,
    verifier: YouTubeVerifier,
    agenda_events,
    store: MetadataStore,
    approvals: dict[str, dict],
    max_editions: int,
) -> dict:
    associated = existing_recording_for_row(row, agenda_events, store)
    if associated:
        event, existing = associated
        return {"event_id": event.event_id, "source_row": row, "status": "already_recorded", "recording": existing}
    requested_id = event_id_for_row(row, agenda_events)
    website_candidates, website_status = discovery.website(str(row.get("event_url") or ""))
    issues = [] if website_status in {"live", "cache"} else [f"website: {website_status}"]
    all_candidates = list(website_candidates)
    # An official-site playlist has the strongest provenance and avoids an extra search.
    if not any(item.get("kind") == "youtube-playlist" for item in website_candidates):
        requested_year_match = str(row.get("event_date") or "")[:4]
        current_year = discovery.today.year
        if requested_year_match.isdigit():
            search_year = min(int(requested_year_match), current_year)
            youtube_candidates, youtube_issues = discovery.youtube(
                str(row.get("name") or ""), search_year, max_editions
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
            candidate, row, agenda_events, manually_approved=manually_approved, store=store
        )
        if verified:
            accepted.append(verified)
        else:
            rejected.append({**candidate, "review_reason": reason})
    chosen = choose_recording(accepted)
    if chosen:
        if store.recording_for(chosen["event_id"]):
            return {"event_id": requested_id, "source_row": row, "status": "already_recorded", "recording": store.recording_for(chosen["event_id"])}
        return {
            "event_id": requested_id,
            "source_row": row,
            "status": "verified",
            "recording": chosen,
            "rejected_candidates": rejected,
            "issues": issues,
        }
    status = "needs_review" if all_candidates or issues else "not_found"
    return {
        "event_id": requested_id,
        "source_row": row,
        "status": status,
        "candidates": rejected,
        "issues": issues,
    }


def render_report(
    path: Path, results: list[dict], collection, apply_changes: bool, *, sweep_complete: bool = True
) -> None:
    additions = [item for item in results if item["status"] in {"added", "verified"}]
    existing = [item for item in results if item["status"] in {"already_recorded", "existing"}]
    counts = Counter(item["status"] for item in results)
    source_counts = {name: len(rows) for name, rows in collection.rows_by_source.items()}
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
        lines.append(f"| {source} | {source_counts[source]} | {collection.errors.get(source, '')} |")
    lines.extend([
        "",
        "## Review status",
        "",
        "The new-discoveries table contains only verified additions. The existing table lists prior metadata associations. Candidate links and blocked searches are retained in the JSON report for evidence-based review.",
        "",
    ])
    write_text_atomic(path, "\n".join(lines))


def write_reports(
    output: Path, results: list[dict], collection, *, today: datetime.date,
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
        ),
    )


def run(args) -> int:
    today = datetime.date.fromisoformat(args.today)
    cache = Path(args.cache).resolve()
    context = RunContext(
        today=today,
        cutoff=datetime.date(args.first_year, 1, 1),
        cache=cache / "sources",
        input_dir=Path(args.input).resolve(),
        offline=args.offline,
    )
    names = args.source or list(SOURCE_NAMES)
    print(f"Collecting CFPs from {len(names)} registered sources", flush=True)
    collection = collect_cfps(
        context, names, apply_filters=False, strict=False
    )
    rows_by_source_text = json.dumps(collection.rows_by_source, ensure_ascii=False, indent=2, default=str)
    write_text_atomic(cache / "collected-cfps.json", rows_by_source_text)
    for source, error in collection.errors.items():
        print(f"warning: {source}: {error}", file=sys.stderr)

    agenda_repo = Path(args.agenda_repo).resolve()
    agenda = parse_agenda([agenda_repo / "README.md", *sorted((agenda_repo / "archives").glob("*.md"))])
    store = MetadataStore(agenda_repo / "METADATA.csv")
    rows = unique_conferences(collection)
    output = Path(args.output).resolve()
    write_reports(
        output, [], collection, today=today, agenda_repo=agenda_repo,
        apply_changes=not args.dry_run, sweep_complete=False,
    )
    if args.max_events:
        rows = rows[: args.max_events]
    approvals = load_approvals(Path(args.approvals).resolve() if args.approvals else None)
    discovery = Discovery(
        cache, offline=args.offline, delay=args.delay, yt_dlp=args.yt_dlp, today=today
    )
    verifier = YouTubeVerifier(cache, yt_dlp=args.yt_dlp, offline=args.offline)
    results = []
    checkpoint_dir = cache / "results"

    def process(index, row):
        print(f"[{index}/{len(rows)}] {row.get('event_date')} {row.get('name')}", flush=True)
        try:
            result = discover_one(
                row, discovery, verifier, agenda, store, approvals, args.max_editions
            )
        except Exception as exc:
            result = {"source_row": row, "status": "needs_review", "issues": [f"pipeline: {exc}"]}
        return index, result

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = [pool.submit(process, index, row) for index, row in enumerate(rows, 1)]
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
                checkpoint_dir / f"{index:05d}.json", json.dumps(result, ensure_ascii=False, indent=2)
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
