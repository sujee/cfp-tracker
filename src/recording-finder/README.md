# Recording Finder

Recording Finder reuses the CFP source parsers to discover conference recordings.
It compares discoveries with `developers-conferences-agenda/METADATA.csv`.
It skips each conference series that already has a recording.
Existing associations appear in the report without new website or YouTube searches.
It writes only new, verified recording fields.

## Requirements

- Python 3.10 or later.
- The project dependencies from `pyproject.toml`.
- `yt-dlp` for YouTube discovery and verification.
- A local `developers-conferences-agenda` checkout.

## Run

From the CFP Tracker root, run:

```bash
uv run python src/recording-finder/find_recordings.py \
  --agenda-repo /path/to/developers-conferences-agenda
```

The command reads all 11 registered CFP sources.
It disables consumer filters and broad source-scope filters.
It does not read `INPUT_SOURCES`.
It does not create, update, or archive CFP notes.

Use `--dry-run` to generate reports without metadata changes.
Use `--offline` to require cached source and discovery responses.
Use `--source NAME` to select one source.
Repeat `--source NAME` to select several sources.
Use `--workers N` to select one through eight discovery workers.
The default is two workers.
Use `--delay SECONDS` to delay each worker's YouTube searches.
The finder stops YouTube searches after three provider access errors.

## Verification

The finder looks for an edition-specific YouTube playlist or recording page.
It rejects bare channels, individual search videos, promotional videos, and unclear editions.
It records the actual playlist edition separately from the requested CFP edition.
It rejects recordings later than the requested conference edition.
It rejects explicit regional mismatches between the event and playlist.
It updates the actual recording edition in the agenda.

An event-site playlist link supplies official ownership evidence.
A prior-edition recording can supply matching channel evidence for the same conference series.
Other YouTube search results need separate ownership approval.
Every automatic YouTube addition also requires:

1. A conference and year match in the playlist title.
2. Non-promotional recording titles.
3. One unambiguous conference edition in the agenda.
4. A visible publication date on or after the event date.
5. No prior recording for that exact event ID.

Non-YouTube pages and ambiguous candidates stay in the review queue.
`needs_review` does not mean that recordings are unavailable.
Blocked sources make the report partial and produce a nonzero exit status.

## Reports and caches

The default Markdown report is `reports/New conference recordings.md`.
It lists new discoveries separately from conferences with existing recordings.
The JSON report contains every result, rejected candidate, and source error.
Search and verification caches default to `cache/recording-finder/`.
These caches support resumable runs.

Use `--output PATH` to select another report basename.
Do not add a filename extension to the basename.
The tool writes `.md` and `.json` files.

## Reviewed YouTube ownership

Create an approvals JSON object after inspecting official ownership evidence:

```json
{
  "https://www.youtube.com/playlist?list=PLAYLIST_ID": {
    "verified": true,
    "evidence": "The official conference site names this playlist in its video archive."
  }
}
```

Run again with `--approvals PATH`.
The verifier still checks the conference, edition, content, dates, and agenda identity.
An approval never bypasses those checks.

## Shared source API

Both consumers use the source classes registered in `src/sources.py`.
They do not invoke source adapter CLIs.
Recording Finder currently uses the compatibility wrapper:

```python
from sources import RunContext, collect_cfps

collection = collect_cfps(
    context,
    apply_filters=False,
    strict=False,
)
```

`collection.by_source` contains typed `CFP` objects.
`collection.cfps` flattens those objects in source iteration order.
`collection.rows_by_source` converts them for the existing reconciler and reports.
`collection.errors` contains source exceptions in non-strict mode.
`collection.error_messages` provides serializable error text.
CFP Tracker uses strict mode with its normal filters.
New consumers should use the class API described in `INSTRUCTIONS.md` › **Reuse the CFP source API**.
