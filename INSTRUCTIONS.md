# How to update the CFPs

Agent-facing instructions for this code folder. Everything needed is here: no other skill or
outside docs. The CFP notes stay in the Obsidian vault. This folder's `cfps/` entry is a
relative symlink to the vault's CFP folder. That folder contains `data/` for the live notes
and `archived/` for the archive. On a fresh clone the symlink does not exist yet —
run the `ln -s` command in README › Quick start first.

**Trigger:** when the user says **“update cfps”** (launched in this folder), run this procedure.

Everything below is relative to this folder (the repo root); assume the agent is
launched here.

## Refresh the per-CFP notes

```
uv run python src/process-all.py      # every source → cfps/data/   (uses the project venv)
# or, with your own python + requirements installed:  python3 src/process-all.py
```

`src/process-all.py` runs all **enabled** sources (`INPUT_SOURCES` in `src/config_local.py`,
which overrides the defaults in `src/config.py`; copy `src/config_local.example.py` to create it).
Remove a source from the local list to skip it. Unmodified notes from that source stay in `cfps/data/`.
A successful current CFP can take ownership from a lower-priority paused note after curation migration.
Unknown or empty source lists fail the run. Sources: developers.events, cfp.ninja,
PythonDeadlin.es, AgentConfs, confs.tech, adato-tracker, Open Tech CFPs, and every hand-curated
file under `input/`, except `input/archived/`. Three academic listings are available separately.

- `src/process-developer-events.py` and the other Python sources are real files under `src/`
  in this code folder. Edit them here.
- `--out` is the **directory** for the per-CFP notes (default `cfps/data/`). The path resolves
  through the `cfps` symlink into the vault, whose notes are what `0-dashboard/bases/cfps.base` reads.
- Omit `--today` for a normal refresh. Use `--today YYYY-MM-DD` to reproduce a past run.
  This date controls source filters and the note timestamps.
- The default lookback is 90 days. Use `--months-back N` for a 30×N-day lookback.
  Use `--past-days N` for an exact day count.
- Live fetches update the shared cache. Use `--offline` to require cached responses.
  A failed live fetch uses a valid cached response and reports the fallback.
  Run `uv run python src/process-all.py --help` for every option.
- The pipeline collects every enabled source before it writes notes. A collection error stops the run.
  The reconciler then selects current CFPs. It renames revised notes and migrates state from duplicates.
- The archiver moves eligible archive candidates through the `cfps/archived/` path.
  It removes only identical live-and-archived duplicates. Conflicting copies receive numbered
`-collision-N.md` filenames instead of causing a refresh failure. `--no-archive` disables archiving.
  Canonical revision renames still occur.
  Use `--archive DIR` to change the destination.
- Last, `src/apply-prestige.py` stamps the curated `tier` (1/2/3) from `prestige.md` onto the
  matching notes. It runs inside `process-all.py` (`--no-prestige` skips it, `--prestige FILE`
  points at another table). A note matching no row keeps whatever `tier` it has, so a hand-set
  ranking survives.
- After a schema change, run `python3 src/normalize-data.py` to re-emit existing notes to the
  current shape. The command moves frontmatter `notes` into the body and re-quotes values.
  It canonicalises `country` and back-fills missing stamps. It processes only existing `type: cfp`
  notes and leaves other Markdown files unchanged. The command is idempotent.

## Synchronize submissions (optional)

Run this command before the normal refresh after submission notes change. It reads `cfps/data/` and `submissions/` by default. Pass `--data` or `--submissions` to use other directories.

1. Set each submission note's `cfp` property to its CFP wikilink.
2. Preview the additions:

   ```
   uv run python src/sync-submission-links.py --check
   ```

3. Apply the additions:

   ```
   uv run python src/sync-submission-links.py
   ```

The command accepts `submission` and `talk-submission` notes. It preserves existing links and appends only missing links. It does not delete stale links. Submission notes stay unchanged. CFP timestamps stay unchanged.

The command reports unresolved, ambiguous, missing, and malformed references. It returns 1 when a reference needs attention. It returns 2 for missing directories or write failures.

## Checklist

1. Be in this code folder. The scripts (`src/`), docs, and manual input live here. The
   `cfps/` entry is a symlink into the vault.
2. Run the command above.
3. Missing python3, network access, or a dependency (PyYAML, pycountry): install what is needed
   (`pip install -r requirements.txt`), re-run, and report
   what you installed.
4. Verify before reporting back:
   - every note under `cfps/data/` parses as valid YAML frontmatter;
   - `event_date` is a clean `YYYY-MM-DD` (start date only, or `TBA`);
   - `event_type` is nonempty (inferred or manually curated), existing overrides survive, and every live type is allowed by `EVENT_TYPES`;
   - per-note edits are preserved: `priority`, `status`, `submissions`, and the `## Notes` body;
   - the note count is plausible for the sources — it drifts as upstream revises deadlines, so
     report what you actually got, do not force old numbers.
5. Report the new note count, the path, and anything suspicious. The summary's source × event-type
   matrix counts live notes after deduplication and archiving; ★ marks enabled `EVENT_TYPES`.
6. `python3 src/apply-prestige.py --check` — every tier-1/2 row should match at least one note,
   except the ones deliberately listed as flagships no feed carries. A row with an unexpected
   count means its `keywords` are too broad (or too narrow); fix `prestige.md`, then re-run.

## Testing (any code change)

Data refreshes need no tests, but **any edit to `src/` must leave the suite green and add
tests for the new behaviour**:

1. Run `python3 -m unittest discover -s tests -v`.
2. If your change alters behaviour, update the tests that encode the old behaviour so they
   match — do not weaken or delete them to force a pass.
3. Add tests covering the new/changed behaviour, using the real fixtures in `tests/fixtures/`
   (regenerate with `python3 tests/fixtures/extract_fixtures.py`).
4. A change is not done until the full suite passes.

## Archived notes

A refresh writes only the notes that the sources still carry. The archiver moves an untouched
note into `cfps/archived/` when no source produced it during the run, unless retention protects it.
The move preserves the same `<year>/` layout and every byte. Each live view in `cfps.base` excludes
that folder. The **Archived** view includes it. The folder exclusion is per-view because the base's
top-level filter ANDs with every view.

The archiver checks user-curation fields before each move. It keeps the note in `cfps/data/` when it
finds any of these values:

- `status: shortlisted` or `status: submitted`.
- A nonempty `submissions` list.
- Text in the `## Notes` body.
- A custom frontmatter property.

The `status: dismissed` value does not affect archiving. The registry-managed `tier` property alone does
not prevent archiving. An untouched note moves with its fields and body unchanged.

The full pipeline supplies its shared cutoff for rolling-window retention. An eligible note stays
live when its ISO `cfp_close` is on or after that cutoff. The note must pass the configured name,
type, and topic filters. A current note with the same CFP identity prevents retention. A merged
duplicate still archives. A free-text close receives no rolling-window protection.

An ordinary revision updates the existing note and moves it to its canonical path. It leaves no
predecessor in `cfps/archived/` and adds no `replaces` entry.

A duplicate merge is different. The reconciler first migrates curated state from each duplicate
to the surviving note. The survivor's `replaces` list records every merged duplicate. A later
refresh does not merge that duplicate again, even when `--no-archive` leaves it in `cfps/data/`.
The archiver then moves the duplicate even when it contains curated fields.
The archiver validates every destination before the first move. An existing destination stops the
operation without overwriting the archived note.

- The full pipeline passes produced and superseded paths directly to the archiver.
- Standalone adapters support `--manifest FILE` and `--superseded-manifest FILE` for external
  archive runs. Pass both outputs to `archive-orphans.py` as `--manifest FILE` and
  `--superseded FILE`. A curated duplicate stays live if the superseded manifest is omitted.
  Standalone commands do not archive notes by themselves. Supply other source manifests or
  `--skip-source NAME` before archiving, so unproduced notes from absent sources stay protected.
  Use `--retain-after YYYY-MM-DD` to enable rolling-window retention for an external archive run.
- Expected manifest files must exist. Manifest entries must use relative paths without `..`.
- Only notes with `type: cfp` belong in `cfps/data/`. The archiver leaves other files untouched.
- Use `python3 src/archive-orphans.py --dry-run --manifest FILE` to inspect planned moves.

## Rules

- Notes are generated. Do not hand-edit the source-owned fields (`event_name`, `event_date`,
  `location`, `country`, `cfp_close`, `benefits`, `languages`, `event_url`, `cfp_url`,
  `source`) — they are regenerated. To keep a field you own, list it in `curated_fields`
  (for example `curated_fields: [location]`). The writer checks `location`, `country`,
  `cfp_close`, `event_url`, and `cfp_url`. When the source disagrees, it keeps your value, sets
  `conflict: true`, adds a writer-owned `## Conflict` body section, and prints a warning.
  A feed is often wrong about a deadline, so `cfp_close` accepts curation. The note path still
  follows the source CFP, so a curated close does not rename the note. The writer reports a
  `curated_fields` entry it cannot honour (`event_name`, `event_date`, or a typo) on stderr.
  A blank location is also a conflict when the note has a real one. The conflict clears when
  the source matches your value or the field leaves `curated_fields`. Everything else survives a
  refresh: `priority`, `status`, `submissions`, the `## Notes` body, and any extra
  frontmatter property you add. `topics` is cumulative:
  existing values are kept and new source values are appended (case-insensitive match — `English`
  and `english` are one value), so hand-added topics and topics removed/reordered upstream remain
  unchanged. Only a genuinely new topic or another source-property change rewrites the note; a
  no-op refresh touches nothing. `languages` values are case-folded, so notes always store them
  lowercase.
- `event_type` is inferred for new/missing values as `conference`, `meetup`, `summit`, `workshop`,
  `hackathon`, or `webinar` (default `conference`; `other` is available for manual curation).
  `EVENT_TYPE_KEYWORDS` in `src/config_local.py` can override the ordered singular aliases in
  `src/config.py`. Matching ignores
  case, accepts spaces or hyphens between words, and permits a plural `s`. Existing non-empty values
  are sticky, including manual overrides. Alias changes therefore do not reclassify existing notes.
  A missing value back-fills during refresh or `normalize-data.py` without advancing a valid
  `updated` stamp. Invalid mappings or aliases raise `ValueError`.
- `EVENT_TYPES` in `src/config_local.py` overrides the nonempty allow-list in `src/config.py`,
  applied after type resolution. The default and local example lists enable
  `conference`, `summit`, and `workshop`; the writer's
  missing-config fallback excludes only `meetup`. Excluded rows are skipped and existing notes
  archived; an allowed explicit override survives. Unknown values or an empty list raise
  `ValueError` before source or archive steps run.
- `IGNORE_NAMES` in `src/config_local.py` overrides the default list and drops any event whose name contains a configured string. Matching
  ignores case and applies anywhere in the name, not only at the start. The writer enforces this for
  every source before creating or rewriting a note. Skipped rows enter no manifest. Untouched notes archive normally.
  Invalid settings raise `ValueError`. `IGNORE_TOPICS` separately filters adapter-level name/topic terms.
- `created` and `updated` are pipeline timestamps (`YYYY-MM-DDT00:00:00`). The refresh stamps
  the run date at midnight, so `process-all.py` and `normalize-data.py` emit the same shape.
  `created` is the note's first-seen timestamp and is preserved. `updated` advances to the run
  timestamp whenever a source or conflict change rewrites the note; a no-op refresh leaves both
  untouched. A date-only legacy stamp upgrades to midnight (`YYYY-MM-DDT00:00:00`) on the next
  rewrite. A missing or invalid stamp back-fills on the next refresh without counting as an
  update (the note's two stamps are copied from each other, so existing notes start with
  `updated` equal to `created`), and `src/normalize-data.py` applies the same back-fill and
  timestamp upgrade to the whole tree in one pass.
- **Every code change must keep the tests green — and come with tests.** Run
  `python3 -m unittest discover -s tests -v` (stdlib only — no pytest) after any change to
  `src/`. Existing tests must pass: if a change legitimately alters behaviour, update the
  affected tests to match, and **add new tests** that cover the new behaviour. Never leave the
  suite failing and never delete a test just to make the run pass. Build new tests on the real
  sample fixtures under `tests/fixtures/` (refresh them with
  `python3 tests/fixtures/extract_fixtures.py`).
- Never scrape the developers.events website: it is a stale build-time snapshot carrying older
  deadline strings. The scripts fetch the JSON live.
- Rows are copied from the sources, not curated by hand. If a value looks wrong, check the
  source before "fixing" it in a note.
- `tier` is the exception, and it is not a source field: it is curated in `prestige.md` and
  applied by `src/apply-prestige.py`. Change a ranking there, not in a note — on a matched note
  the registry wins. A hand-set `tier` on a note that matches **no** row is kept, so a one-off
  can be ranked directly. `tier` is never compared against source data, so stamping it does not
  advance `updated`.
- Manual input processes every file below `input/` recursively. It ignores `input/archived/`.
  Move inactive files into that folder. Remove `manual` from `INPUT_SOURCES` to disable manual input.
  Every file must contain UTF-8 text. Unreadable files or directories abort collection before note writes.
  The adapter follows directory symlinks and reads each directory once to avoid cycles.
  Only recognized tables and website checklists produce rows. Other content is ignored.

  Remove the obsolete `MANUAL_INPUT_FILES` setting from `src/config_local.py`.
- Do not commit or push anything to git unless asked. Always ask permission first — never
  commit or push automatically.

## Sources

Merged into `cfps/data/`:

- **developers.events** — `all-cfps.json` + `all-events.json`, fetched live.
- **cfp.ninja** — `cfp.ninja/api/v0/events` (public, no auth). Real `cfp_open_at`/`cfp_close_at`
  dates and speaker benefits (`travel`/`hotel`/`honorarium` → the note's `benefits`). The
  submission page is `cfp.ninja/e/<slug>`; filter on `cfp_close_at`, never `cfp_status`.
- **PythonDeadlin.es** — public `conferences.yml` with event links and actionable CFP links.
  Filter on the CFP deadline. Rank below cfp.ninja and above confs.tech.
- **AgentConfs** — keyless structured event JSON (`data/events.json`), filtered to current robotics
  speaking calls. Exclude academic types, academic provenance, Robot Framework, and RoboCon.
  Rank below PythonDeadlin.es and above confs.tech.
- **confs.tech** — `github.com/tech-conferences/conference-data` JSON (`cfpUrl` + `cfpEndDate`).
- **adato-tracker** — the `tablesorter` table on `adatosystems.com/cfp-tracker/` (Leon Adato).
  Clean ISO dates, event + CFP URLs, city/state; no topics or benefits. It aggregates the same
  feeds and only fills gaps. Scrape the table, not the RSS.
- **Open Tech CFPs** — public `open.json` + `closed.json`, CC BY 4.0, Sessionize-derived.
  Filter `cfp_close_utc`, not `status`; map only explicit travel/accommodation coverage to benefits.
  It ranks lowest and fills gaps.
- **Manual input** — rows from every file below `input/`, except `input/archived/`.
  `- [Conference](url)` checklist bullets resolve CFP pages via `src/watchlist.py`.
  Explicitly closed submission pages and closes before `--today` are skipped.

Three academic listing adapters are registered but disabled by default:
`realtime-embedded-conferences`, `ieee-ras`, and `ccf-deadlines`. Enable them explicitly
in `INPUT_SOURCES` when academic rounds belong in the product. automaticDai drops predicted dates.
IEEE RAS preserves deadline URLs. CCFDDL keeps abstract, submission, rebuttal, and decision
rounds separate instead of merging them into one speaker deadline. Every listing adapter adds
`robotics` and `physical.ai` topics and normalizes equivalent spellings without duplicate variants.

### Reuse the CFP source API

Each source implements the `CFPSource` protocol from `src/source_api.py`.
A source class accepts `SourceContext` at construction.
Its `get_cfps(filters)` method returns `list[CFP]` directly.
The method never accepts or returns normalized source-row dictionaries.
The method does not write notes or consumer results.

See [`docs/source-api-design.md`](docs/source-api-design.md) for architecture and Mermaid diagrams.

#### Collect one source

```python
import datetime
from pathlib import Path

from cfp import CFPFilters
from source_api import SourceContext
from source_filters import ignored_topics
from sources import create_source

today = datetime.date.today()
cutoff = today - datetime.timedelta(days=90)
context = SourceContext(cache=Path("cache"), input_dir=Path("input"))
source = create_source("developers.events", context)
filters = CFPFilters.current(today, cutoff, ignored_topics())
cfps = source.get_cfps(filters)
```

Pass `offline=True` to `SourceContext` to require cached responses.
Network sources require a cache path.
Manual input also accepts `cache=None` when no watchlist cache is needed.

#### Collect multiple sources

```python
from cfp import CFPFilters
from source_api import get_cfps
from sources import SOURCE_NAMES, registered_sources

selected = registered_sources(context, SOURCE_NAMES)
collection = get_cfps(selected, CFPFilters.all(today), strict=False)
cfps = collection.cfps
errors = collection.error_messages
```

- `CFPFilters.current(today, cutoff)` preserves the normal source scope and cutoff.
- `CFPFilters.all(today)` requests every structurally valid CFP available to each parser.
- Broad mode disables cutoffs, configured topics, categories, and hard-coded source-scope exclusions.
- Broad mode retains validation, CFP evidence, required identifiers, and source deduplication.
- `strict=True` raises the first source error.
- `strict=False` records exceptions in `CFPCollection.errors` and continues.
- `CFPCollection.error_messages` supplies serializable error text.
- `CFPCollection.by_source` groups typed CFPs by source name.
- `CFPCollection.cfps` flattens typed CFPs in source iteration order.
- `select_current_groups` and `reconcile_cfps` accept typed CFP collections.
- Standalone source commands pass typed CFPs to `emit_cfps` for note writes.
- Apply conference types, names, and Obsidian filters outside the source API.

`src/cfp.py` defines the immutable `CFP` model.
Use `datetime.date` values for parsed dates.
Use `None` for unknown dates.
Use `event_date_text` or `cfp_close_text` to preserve original source text.
Read the rendered text through `event_date_value` and `cfp_close_value`.
Native current filters own each source's cutoff behavior.
Manual table rows therefore remain eligible without a rolling cutoff.
Keep priority, status, submissions, prestige, and note timestamps outside `CFP`.

#### Add a source

1. Implement one source class with `name` and `get_cfps(filters)`.
2. Accept `SourceContext` in the constructor.
3. Construct and return `CFP` objects directly.
4. Register the class and priority in `SOURCE_SPECS`.
5. Add source fixtures and the common contract tests.
6. Add the source to `INPUT_SOURCES` when the refresh needs it.
7. Add a page under `docs/sources/` and update its index.
8. Do not add source-specific dispatch or a row-conversion layer.

`src/dummy_source.py` provides a minimal static example.
It is deliberately unregistered and cannot affect a refresh.

See `src/recording-finder/README.md` for the recording consumer and its verification rules.

The reconciler compares source priority only among rows collected for the current run.
Priority: `manual` > `developers.events` > `cfp.ninja` > `python-deadlines` > `agentconfs` >
`confs.tech` > `adato-tracker` > `open-tech-cfps` > `realtime-embedded-conferences` >
`ieee-ras` > `ccf-deadlines`. A stale higher-priority note does not block an active source.
A deliberately skipped richer source protects its existing notes.
Normalized submission URLs combine with compatible event names to match different paths.
Compatible current CFPs with later deadlines win a same-source revision tie.
A revision updates and renames its existing note without an archived predecessor.
The writer migrates curated fields from duplicate notes before the archiver moves those duplicates.

More may be added — see `docs/sources/README.md` for scriptable/browsable-only status and
`docs/sources/` for detailed notes. Follow the source-class procedure above when adding one.
Keep any standalone CLI as a thin wrapper around the source parser.
`src/cfp_writer.py` builds internal note fields directly from typed CFPs.
Update this file and the README in the same change.

## Files in this folder

- `cfps/` — symlink to the vault's CFP folder; its `data/<year>/` and `archived/<year>/` hold the notes.
- `tmp/cfps.md` — an earlier generated report; legacy/scratch in the excluded `tmp/`.
- `README.md` — what this folder is, and the source list.
- `INSTRUCTIONS.md` — this file: the procedure.
- `AGENTS.md` — the "why": data shapes, note shape, pitfalls, verification.
- `src/process-all.py` — collects enabled sources, reconciles notes, then archives orphans.
  A failed source stops the run before note writes. Skipped sources' notes stay in `cfps/data/`.
- `src/paths.py` — repo-relative note folders (`cfps/data`, `cfps/archived`), shared by the CLI defaults.
- `src/cfp.py` — typed CFP model, explicit filters, date handling, and common filtering.
- `src/source_api.py` — source protocol, runtime context, typed collection, and multi-source coordinator.
- `src/sources.py` — source registry and eager or lazy source construction.
- `src/dummy_source.py` — unregistered static example of the source class contract.
- `src/reconcile.py` — selects current CFPs through a pure shared helper, then renames notes and merges duplicate state.
- `src/source_filters.py` — supplies configured topic and category filters to source classes.
- `src/recording-finder/` — records verified conference recordings through the shared CFP-list API.
- `src/http_cache.py` — shared online-first HTTP cache with an offline mode.
- `src/process-developer-events.py`, `src/process-cfp-ninja.py`, `src/process-python-deadlines.py`, `src/process-confs-tech.py`, `src/process-adato-tracker.py`, `src/process-open-tech-cfps.py`, `src/process-manual-input.py` — existing per-source fetchers.
- `src/process-agentconfs.py`, `src/process-realtime-embedded-conferences.py`, `src/process-ieee-ras.py`, `src/process-ccf-deadlines.py` — independent event-listing adapters.
- `src/listing_source.py` — shared standalone invocation and date parsing for listing adapters.
- `src/cfp_writer.py` — writes/refreshes one note per CFP (safe YAML, preserved fields).
- `src/country.py` — canonical country labels (`United Kingdom` → `UK`), used by the writer.
- `src/archive-orphans.py` — archives orphans while retaining eligible notes inside the rolling window.
- `src/watchlist.py` — parses explicit checklist bullets and discovers a conference site's own CFP link; extracts only stated dates/metadata.
- `src/normalize-data.py` — one-off pass to re-emit existing notes to the current shape.
- `src/check-links.py` — checks event and CFP URLs under `cfps/data/`.
  It accepts a legacy Markdown report too. Only 404 and 410 responses count as dead links.
  Dead links return 1. Unreadable notes return 2 because verification is incomplete.
- `src/sync-submission-links.py` — appends missing submission wikilinks from submission notes' `cfp`
  references. `--check` previews the additions without writing.
- `prestige.md` — the curated conference ranking (tier 1/2/3), edited by hand.
- `src/prestige.py` — loads and matches `prestige.md`; `src/apply-prestige.py` stamps `tier`.
- `docs/sources/README.md` — source index; `docs/sources/` holds one detail page per source.
- `pyproject.toml` / `uv.lock` / `requirements.txt` — the uv project (PyYAML + pycountry); `uv sync`, then
  `uv run python src/…`.
- `tests/` — stdlib `unittest` suite (`python3 -m unittest discover -s tests -v`).
