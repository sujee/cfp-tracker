# CFP watchlist — agent notes

Field notes for this code folder. The procedure an agent should follow is in
[`INSTRUCTIONS.md`](INSTRUCTIONS.md); this file is the "why" behind it — data shapes, traps,
and the shape each CFP note must take.

Code and support files live in this folder (the repo). The Obsidian
vault's `cfps/` folder contains only `data/` and `archived/`. This folder's `cfps`
entry is a relative symlink to that vault folder, so the existing
commands operate on the notes in place. On a fresh clone the symlink must be created
first (the `ln -s` command in README › Quick start).

This folder is a git repo with `origin` → `git@github.com:sujee/cfp-tracker.git`.

Keeps a set of **one note per conference** under `cfps/data/`, refreshed from public CFP feeds
(developers.events, cfp.ninja, confs.tech, adato-tracker, Open Tech CFPs, and hand-curated
files under `input/`, except `input/archived/`). The notes are the
data source for the `cfps` base in the dashboard (`0-dashboard/bases/cfps.base`).

## Documentation style

- Write `README.md` for human users. Keep it concise and focused on setup, configuration, and
  daily tasks. Put detailed implementation rules in `INSTRUCTIONS.md`, `AGENTS.md`, or current design documents under `docs/`.
- Load the `asd-ste100` skill before rewriting documentation.
- Use STE-flavored writing for explanatory prose. Use strict ASD-STE100 writing for procedures,
  warnings, and instructions where a misreading has a cost.
- Use active voice and simple tenses. Give one instruction per sentence. Keep instructions to 20
  words or fewer per sentence and descriptions to 25 words or fewer.
- Keep current implementation rules in `INSTRUCTIONS.md` or this file.
  Keep the source architecture in `docs/source-api-design.md`.
  `docs/spec.md` is a historical snapshot. Do not present it as current behavior.
- Do not use semicolons or phrasal verbs. Use lists for three or more steps or conditions. Use the
  same term for the same concept throughout a document.
- Preserve technical terms, conditions, scope, and uncertainty. Do not remove required details only
  to shorten a sentence.

## When to use

- The user points at developers.events (/#/<year>/cfp) and wants the open or recently-closed
  CFPs listed, filtered, or refreshed.
- A recurring speaking-CFP sweep.
- The user says **“update cfps”** — the standing trigger for the refresh in `INSTRUCTIONS.md`.
- Not for: scraping a specific conference's own CFP page (go there directly).

## Fetch the data, don't scrape the rendered page

The developers.events page bundle is a build-time snapshot and is *stale*. The live files are:

- `https://developers.events/all-cfps.json` — `link`, `until` string, `untilDate` (epoch ms),
  `conf.{name,date[],hyperlink,location,status}`, optional `durations` (`talk:20`)
- `https://developers.events/all-events.json` — `name, date[], hyperlink, location, city,
  country, misc, cfp, tags[{key,value}]`

confs.tech lives in `github.com/tech-conferences/conference-data`
(`conferences/<year>/<topic>.json`, with real `cfpUrl` + `cfpEndDate`).

Both are public; the scripts fetch the JSON live. Upstream developers.events data lives in
[scraly/developers-conferences-agenda](https://github.com/scraly/developers-conferences-agenda).

**Record fields:** the CFP URL is `link` (not `cfp`), the event site is `conf.hyperlink`.
Reading the wrong key returns zero matches and looks like the source stopped carrying that
platform.

Select rows with `untilDate >= <cutoff>`. Every `conf.status` is `"open"` even for 2019
entries, so ignore that field — filter on the date.

cfp.ninja (`cfp.ninja/api/v0/events?per_page=100&page=N`, public, no auth) has the same trap:
`cfp_status` says `"open"` for years-old rows, so filter on `cfp_close_at` (an ISO datetime).
Its `country` is a mix of codes and names (`USA`, `UK`, `NL`, `Germany`) and is empty for
online events (`is_online`); the submission page is `cfp.ninja/e/<slug>`. Its events skew
toward a few recurring series (Conf42, SREday/LLMday/PLATFORMday), which is expected.

Open Tech CFPs is a CC BY 4.0 Sessionize-derived dataset (`api/open.json` + `api/closed.json`).
Filter on the exact `cfp_close_utc`, never `status`. `url` is the submission page, `website` the
event page, and `country` is ISO alpha-2 (converted through `pycountry`). Only `travel` and
`accommodation` values of `"expenses covered"` become benefits; `fee: free for speakers` is not
an honorarium. Tags are inferred upstream. Dedupe by normalized name + UTC close date because
those values determine the note path; the newest source `updated` record wins duplicates.

## How to run

```
uv run python src/process-all.py      # every source → cfps/data/   (uv project: pyproject.toml + uv.lock)
# or:  python3 src/process-all.py
```

The default lookback is 90 days. Options include `--months-back N`, `--past-days N`,
`--today YYYY-MM-DD`, `--cache DIR`, and `--offline`. Every source receives the same dates and
cache context. The writer also receives the run date for note timestamps. The archiver receives the
same cutoff for rolling-window retention. Live fetches refresh the cache. Offline mode requires
cached files.

`process-all.py` validates configuration before source collection. It collects every enabled source
before note writes. `reconcile.py` selects current CFPs and preserves curated fields when it updates
or renames a note. The summary's source × event-type matrix counts live notes after reconciliation
and archiving. The row totals count all collected CFPs.

`src/normalize-data.py` re-emits existing CFP notes to the current shape. It moves frontmatter
`notes` into the body. It ignores non-CFP Markdown files and is idempotent.

## Layout of this folder

Everything an agent needs is here, deliberately:

- `INSTRUCTIONS.md` — the procedure (command, checklist, rules).
- `AGENTS.md` — this file: data shapes, pitfalls, note shape.
- `cfps/` — symlink to the vault's CFP folder. Its `data/<year>/` holds the per-CFP notes
  (what `cfps.base` reads). Its `archived/<year>/` holds the notes that no source produces any
  more, moved aside by `src/archive-orphans.py`; shown only in the base's Archived view.
- `src/config.py` — tracked defaults plus the validated `config_local.py` loader.
- `src/config_local.py` — personal overrides, gitignored; copy `src/config_local.example.py`
  to create it. Unset settings inherit the defaults.
- `src/discovered-topics.txt` — reference-only confs.tech topics. Write it explicitly with
  `--write-discovered-topics`. Normal refreshes leave it unchanged.
- `src/process-all.py` — collects enabled sources before note writes, reconciles notes, then archives.
- `src/paths.py` — repo-relative note folders (`cfps/data`, `cfps/archived`), shared by the CLI defaults.
- `src/cfp.py` — the immutable `CFP` model, explicit `CFPFilters`, date handling, and common filtering.
- `src/source_api.py` — the `CFPSource` protocol, `SourceContext`, typed `CFPCollection`, and common `get_cfps` coordinator.
- `src/sources.py` — the source registry and eager or lazy source construction.
- `src/dummy_source.py` — an unregistered static source that demonstrates the class contract.
- `src/reconcile.py` — resolves current ownership through pure `select_current_groups`, plus existing note paths and duplicate merges.
- `src/source_filters.py` — shares configured topic and confs.tech category filters with source classes.
- `src/recording-finder/` — reuses broad CFP collection and pure current-CFP selection to discover verified recordings.
- `src/http_cache.py` — the online-first HTTP cache, atomic writes, and offline behavior.
- `src/process-developer-events.py` — developers.events fetcher (was `src/build-open-cfps.py`; that name remains as a shim).
- `src/process-cfp-ninja.py` — cfp.ninja fetcher (public `api/v0/events`).
- `src/process-python-deadlines.py` — PythonDeadlin.es fetcher (public `_data/conferences.yml`).
- `src/process-confs-tech.py` — confs.tech fetcher.
- `src/process-adato-tracker.py` — adato-tracker fetcher (the `tablesorter` table on
  `adatosystems.com/cfp-tracker/`).
- `src/process-open-tech-cfps.py` — Open Tech CFPs fetcher (open + closed static JSON).
- `src/process-manual-input.py` — merges every hand-curated file below `input/`, except `input/archived/`.
- `src/process-agentconfs.py` — AgentConfs listing, filtered to current robotics speaking calls.
- `src/process-realtime-embedded-conferences.py` — automaticDai robotics listing, optional academic source.
- `src/process-ieee-ras.py` — official IEEE RAS deadline iCalendar, optional academic source.
- `src/process-ccf-deadlines.py` — CCFDDL robotics deadline rounds, optional academic source.
- `src/listing_source.py` — shared standalone CLI and date helpers for independent listing adapters, including normalized `robotics` and `physical.ai` topic assignment.
- `src/watchlist.py` — resolves `- [Conference](url)` checklists to CFP pages and event metadata.
- `src/cfp_writer.py` — writes/refreshes one note per CFP (safe YAML, preserved fields).
- `src/country.py` — canonicalises the `country` value (`United Kingdom` → `UK`, …).
- `src/archive-orphans.py` — archives orphans while retaining eligible notes inside the rolling window.
- `src/normalize-data.py` — one-off pass to re-emit existing notes to the current shape.
- `src/check-links.py` — HTTP checks over CFP and event URLs in a note directory.
  A single legacy Markdown report also works. Only 404/410 responses count as dead links.
  Dead links return 1. Unreadable notes return 2 because verification is incomplete.
- `src/sync-submission-links.py` — appends missing submission wikilinks from submission notes' `cfp`
  references. `--check` previews the additions without writing.
- `prestige.md` — the hand-curated conference ranking (`conf name | ranking | keywords`) that
  `src/apply-prestige.py` turns into each note's `tier`. Judgment, not data: no feed carries
  attendance, acceptance rate, or program pedigree.
- `src/prestige.py` — parses `prestige.md` and matches a note name to a tier.
- `src/apply-prestige.py` — stamps `tier`; `--check` reports per-row match counts and writes nothing.
- `docs/source-api-design.md` — current typed source architecture, responsibilities, and Mermaid diagrams.
- `docs/sources/README.md` — source index with HTTP-verified status; detailed notes in `docs/sources/`.
- `pyproject.toml` / `uv.lock` / `requirements.txt` — the uv project (PyYAML + pycountry); `uv sync` creates
  the `.venv`, then `uv run python src/…` uses it.
- `obsidian/dashboard/` — CFP, talk, and submission bases plus the CFP Dataview dashboard.
  Personal CFP country and local-area predicates live in the base's `formulas`.
- `obsidian/templates/` — CFP, talk, and submission templates.
- `obsidian/talks/`, `obsidian/submissions/` — example talk and submission notes.
- `obsidian/cfps/data/` — example CFP notes linked from the submissions.
- `README.md` — overview and the source list.
- `tests/` — stdlib `unittest` suite for the writer, the run summary, and all source parsers
  (`python3 -m unittest discover -s tests -v`); fixtures under `tests/fixtures/` are real
  slices of the downloaded data.
- `tmp/cfps.md` — an earlier generated report, now a legacy/scratch copy kept in the excluded `tmp/`.

Do not replace the `cfps` symlink with an ordinary directory: a refresh would
then write outside the vault. The Python sources and docs are real files in this code folder.

## Git

- Ask for explicit permission before each `git commit` or `git push`. Approval for one action does not approve a later action.
- Push to `origin` only from the `main` worktree.
- Before starting a feature, offer to commit existing changes.
- Before starting a feature, offer to create another worktree.
- Create each worktree beside the existing worktrees. Do not place it inside another worktree or OpenCode's internal worktree directory.
- `cfps` is a gitignored symlink into the vault (`README.md` › Quick start
  creates it). Never force-add its contents, and never replace it with a real directory.

## Note shape

One note per conference, written by `src/cfp_writer.py`. Frontmatter:

```yaml
type: cfp
event_name: <conference name>
event_date: 2027-04-01          # start date only, clean YYYY-MM-DD (or "TBA")
event_type: conference          # inferred: conference | meetup | summit | workshop | hackathon | webinar | other
location: Pasadena, CA (USA)
country: USA                   # canonical: USA | UK | Online | a country name | empty
cfp_close: 2026-11-01          # deadline; may be free text ("Early 2027 / Unstated")
topics: [ai, agents]
benefits: [travel, hotel]      # optional; source-stated only (cfp.ninja, Open Tech CFPs) → travel | hotel | honorarium
languages: [english]           # optional; from developers.events event tags; other sources carry none
event_url: https://…           # conference site
cfp_url: https://…             # CFP / submission URL
source: developers.events      # developers.events | cfp.ninja | confs.tech | adato-tracker | open-tech-cfps | manual
priority: Unassigned           # you: P0 | P1 | P2 | P3 | Unassigned; preserved across runs
status: new                    # you: new | shortlisted | dismissed | submitted; preserved across runs
priority_reason:               # optional; one line on why you chose the priority
evaluated_by:                  # optional; who set the priority and status
evaluated_date:                # optional; YYYY-MM-DD of the last evaluation
submissions: []                # wiki links (a list), preserved across runs
curated_fields: [location]      # optional; source fields the user owns
created: 2026-11-06T00:00:00  # pipeline stamp: first-seen timestamp, set once
updated: 2026-11-06T00:00:00  # pipeline stamp: last source-driven rewrite
conflict: true                 # optional; computed when a curated or blank-source conflict exists
replaces: [2026/2026-11-01_duplicate.md]  # optional; merged duplicate lineage, relative to cfps/data/
tier: 1                        # optional; curated from prestige.md (1 flagship, 2 major, 3 notable)
```

`created` and `updated` are ISO timestamps. A date-only legacy stamp is upgraded to midnight
(`YYYY-MM-DDT00:00:00`) on the next rewrite. `normalize-data.py` performs that upgrade for the
whole tree.

`priority` ranks an event: `P0` must consider, `P1` strong candidate, `P2` potentially
interesting, `P3` low relevance, and `Unassigned` not yet evaluated. `status` records the
decision: `new`, `shortlisted`, `dismissed`, or `submitted`. The writer preserves both values,
and back-fills a missing value with `Unassigned` or `new`. A legacy `shortlist`/`dismissed`
flag migrates to `status` on the first rewrite, then the legacy key is removed.
`priority_reason`, `evaluated_by`, and `evaluated_date` are optional user metadata.
`tests/test_cfp_writer.py` checks a generated note against the template's keys and order.

`curated_fields` lists the source-owned fields the user owns. The writer checks `location`,
`country`, `cfp_close`, `event_url`, and `cfp_url`. `cfp_close` is curatable because a feed is
often wrong about a deadline, but the note path still follows the source CFP, so a curated close
never renames the note. `event_name` and `event_date` still define identity and the year folder,
so they stay source-owned. A source value that differs from a curated field is a conflict.
The writer keeps the note's value, sets `conflict: true`, writes a writer-owned `## Conflict` body
section that names the field and both values, and prints a warning. A blank location is also a
conflict when the note has a real one, even without `curated_fields`. When the source matches the
note again, or the field leaves `curated_fields`, the conflict clears and the section is removed.
A `curated_fields` entry the writer cannot honour prints a stderr warning, so a typo or an
identity field is never ignored silently.

New `replaces` entries appear only when a note absorbs a separate duplicate note. They record
data-relative duplicate paths. Existing entries survive later renames. The reconciler uses them to
prevent a later refresh from merging the same duplicate again. User deletions and flag resets
survive when `--no-archive` leaves a duplicate in place. A later merge excludes notes named in
another note's `replaces` list. The live survivor supplies state instead. A one-to-one revision
updates and renames its existing note without adding this property. New notes and the vault
template omit it.

`tier` is written by `src/apply-prestige.py`, not by `src/cfp_writer.py`, and appears only on
notes a `prestige.md` row matches. It is a *number* (`tier: 1`, unquoted) so a Bases filter can
compare `tier == 1`; it is not in `KNOWN_FM_KEYS`, so the writer treats it as user metadata and
re-emits it verbatim on every rewrite.

Then a body with a `## Notes` heading and the free-form notes. **Notes live only in the body**
— there is no `notes` frontmatter field. A note with an unresolved conflict also has a
writer-owned `## Conflict` section before `## Notes`. That section lists each field, the kept
value, and the source value. Do not hand-edit it; the next refresh regenerates it.

A hand-created CFP note should start from `templates/cfp-template.md` at the vault root (the
core Templates plugin folder). It carries exactly the keys above — verified to match what
`src/cfp_writer.py` emits for a new note — so a manual note and a generated one are
interchangeable. Set `source: manual` there: `manual` outranks every feed, so the pipeline will
not overwrite a note you wrote by hand.

Quoting: every value is emitted through `cfp_writer._yaml_str` (and `_yaml_list` for `topics`,
`benefits` and `languages`), so names containing `": "`, quotes, leading indicators, or newlines
are double-quoted and stay valid YAML. A value YAML would otherwise retype is quoted too —
`365`, `2026`, `1.0`, `yes`, `null` resolve to int/float/bool/null, so a topic `365` is written
`"365"` and reads back as a string (`_yaml_reads_as_non_string`). ISO dates and timestamps are the
deliberate exception: `event_date` and `cfp_close` stay unquoted so PyYAML types them as dates,
and `created`/`updated` stay unquoted so PyYAML types them as datetimes. Obsidian maps them to
its date property, and `_as_str` turns them back into their ISO form. `priority` and `status`
are plain strings, written through `_yaml_str`, so a quoted value stays valid. C0/C1 controls use escaped Unicode in
JSON-quoted values, so an input field cannot split the YAML structure. The adato tracker also
repairs common Latin-1/UTF-8 double encoding before rendering fields such as `Århus`. A character
outside Latin-1 is never corruption, so it splits the value: each Latin-1 run around it repairs
alone. That is how `Global Power Platform Bootcamp 2027 – Castellón` keeps its en dash and its
accent.
`benefits` and `languages` are written only when a source states one, so notes from sources that
don't carry them are rendered exactly as before (no empty line).

## Output and reconciliation

The retired aggregate report no longer belongs to the refresh path. Every adapter produces typed
CFPs through its source class. The writer builds internal note fields directly from those CFPs.
`sources.py` supplies the registry and source construction. `source_api.py` supplies runtime dependencies and coordination.
`reconcile.py` selects current winners before any note writes. Standalone adapter commands use the
same reconciler through `cfp_writer.emit_cfps`.
They produce live and merged-duplicate manifests for external archive runs.
External callers must pass both manifest types and protect other paused sources explicitly.

## Pitfalls

- **Personal configuration belongs in gitignored `src/config_local.py`.** `src/config.py`
  contains defaults and loads local ALL_CAPS overrides at import. A setting in the local file
  replaces its default; unset names inherit. Unknown setting names and errors in the local file
  fail loudly rather than reverting silently. Copy `src/config_local.example.py` to create it.
  Adapter imports deliberately do not swallow configuration errors. Duplicate curation merges
  preserve extra-property values semantically and may reformat them with PyYAML.
- **Submission synchronization is explicit and additive.** `src/sync-submission-links.py` defaults
  to `--data data --submissions submissions`. It resolves `cfp` wikilinks in `submission` and
  `talk-submission` notes. It scans
  only the CFP data directory. Existing `submissions` entries stay in their original order. Missing
  links append in submission-path order. Aliased or path-equivalent existing links prevent duplicate
  entries. Unresolved and ambiguous references produce warnings, not guesses. `--check` writes
  nothing. Warnings return 1 after any valid additions. Missing directories and write failures
  return 2. Each actual update changes only `submissions`, renders it as a flow list atomically, and
  leaves submission notes and CFP timestamps unchanged. The command does not remove stale links.
  Run it before a refresh when archive retention or CFP renames matter. It is not an automatic
  pipeline stage.
- **The source-owned fields are regenerated; everything else survives a refresh.**
  `event_name`, `event_date`, `location`, `country`, `cfp_close`, `benefits`, `languages`,
  `event_url`, `cfp_url`, `source` are rebuilt from the CFP; `priority`, `status`,
  `submissions`, the `## Notes` body, and any *extra* frontmatter property you add (e.g.
  `priority_reason`, `tags`, a nested `contact:` map) are preserved. `type: cfp` is fixed.
  Legacy `name` is a fallback for `event_name`. A rewrite removes `name`. Renaming this key alone does not advance `updated`.
- **`event_type` is inferred once, then sticky.** New/unset notes use `infer_event_type(name)`,
  driven by the ordered `EVENT_TYPE_KEYWORDS` mapping, with defaults in `src/config.py` and
  optional overrides in `src/config_local.py`. It supports singular
  aliases for `meetup`, `summit`, `workshop`, `hackathon`, and `webinar`. Mapping order controls
  precedence; aliases match case-insensitively at word boundaries, allow spaces or hyphens between
  words, and accept an optional plural `s`. The default aliases cover meet-up variants and
  `user group`/`user-group`/`usergroup`. Everything else defaults to `conference`; `other` is for
  curation. Any existing non-empty value, including a manual override, is preserved and does not
  itself trigger a rewrite. A missing value back-fills during `upsert` and `normalize_file` with
  return status updated when a file changes, but valid `created`/`updated` stamps stay unchanged
  unless another source property changed. Invalid mappings and aliases raise `ValueError`.
- **Event types are controlled by an allow-list.** `src/config_local.py` can override the
  nonempty `EVENT_TYPES` default in `src/config.py`
  (currently `conference`, `summit`, `workshop`; the missing-config fallback enables every
  controlled type except `meetup`). After the sticky/inferred type is resolved, `upsert` returns
  `skipped` for a disallowed type before any URL dedupe or write. New excluded events create no
  note. Existing ones are omitted from manifests and archived byte-for-byte unless they contain
  user curation. An explicit
  allowed override remains sticky. The CFP-URL index ignores excluded notes so they cannot block
  replacements. Empty lists and unknown type names raise `ValueError` before any source or archive
  subprocess instead of silently archiving broadly.
- **`IGNORE_NAMES` filters literal event-name fragments, not only prefixes.** `cfp_writer.upsert`
  case-folds each configured string and skips any CFP whose name contains it anywhere. The `.NET`
  entry in the example/local configuration therefore rejects both `.NET Conf` and
  `Azure .NET Developer Days`. The check runs before
  note-path creation, event-type inference, and URL deduplication. Skipped CFPs enter no manifest, so
  untouched existing notes archive normally. Empty or non-string settings fail without writing a note.
  `IGNORE_TOPICS` remains a separate, adapter-level name/topic/tag filter.
- **`topics` and `languages` are cumulative, not replaced.** `_merge_list` keeps the existing list verbatim
  as a prefix and appends only incoming values not already present (case-insensitive
  match — `English` and `english` are one value, the existing spelling wins; incoming
  duplicates append once). Hand-added values and source values removed or
  reordered upstream therefore survive without forcing a rewrite. A genuinely new value
  does rewrite the note and advances `updated`; the next identical refresh is unchanged.
  The merged list is built before `_source_props_match`, so this no-op behavior falls out
  of the normal semantic list comparison. `languages` values are additionally
  case-folded before the merge, so a note always stores them lowercase (`English` becomes
  `english`) — a pre-existing capitalised note reads as one mismatch, is rewritten
  lowercase on the next refresh, and then settles. The one exception is `benefits`,
  which is replaced on update.
- **`created` and `updated` are pipeline timestamps, not source fields.** `created` is written
  when the note first appears and preserved afterwards; `updated` is advanced to the run
  timestamp only when a source or conflict change rewrites the note (a no-op refresh changes
  neither). They are deliberately **not** part of the source-property compare: comparing them
  with now would rewrite every note on every run. A missing or invalid stamp back-fills without
  counting as an update: a note that has one stamp copies it to the other, so existing notes
  start with `updated` equal to `created`, and a hand-typed valid timestamp is left alone.
  A legacy date-only stamp stays valid and is upgraded to midnight on the next rewrite.
  `normalize_file` applies the same back-fill and timestamp upgrade while preserving present
  stamps (a shape pass is not a data update), which is how the whole tree was populated. For
  notes that predate the stamps, `created`/`updated` were recovered from the note's first add
  commit in the vault's git history (following renames), so they carry the real first-seen
  date rather than the day the stamps were introduced.
- **`curated_fields` wins a conflict, and the conflict is visible.** `curated_fields` is a
  user-owned list of source field names. The writer checks `location`, `country`, `cfp_close`,
  `event_url`, and `cfp_url`. `cfp_close` is included because feeds get deadlines wrong. Its value
  is user-owned, but the note path stays source-driven: `note_path` builds the filename and year
  folder from the CFP, so a curated close never renames the note. `event_name` and `event_date`
  remain source-owned because they define identity. When the source value differs, the note
  value is kept, `conflict: true` is written, and a writer-owned `## Conflict` body section records
  the field and both values. A blank location is also a conflict when the note has a real one,
  without needing `curated_fields`. The conflict clears when the source matches the note or the
  field leaves `curated_fields`. An entry the writer cannot honour (an identity field or a typo)
  prints a stderr warning once per note, so it is never dropped silently.
  `curated_fields` is not in `KNOWN_FM_KEYS`, so the writer
  preserves it verbatim and the archiver treats it as user curation. `conflict` is in
  `KNOWN_FM_KEYS`, so it is recomputed on each write and does not keep a dropped note alive.
  The generated `## Conflict` body section is not user curation either, so a conflict alone
  does not keep a dropped note live.
  The `Conflicts` view in `cfps.base` filters on `conflict == true`.
- **A refresh only rewrites a note whose source properties actually changed.** Before
  writing, `upsert` compares each source-owned property in the existing note (semantic
  compare — quoting/formatting differences do not count) and skips the write when all
  match, so untouched notes keep their mtime and your edits are never clobbered. Ordinary rewrites
  preserve extra-property lines, including block lists and nested maps. A duplicate curation merge
  preserves their values semantically and may reformat them with PyYAML. The exceptions are
  missing `created`/`updated` stamps and a missing `priority`/`status`: those back-fill once
  without advancing valid stamps, then the note is unchanged again.
- **Changed note writes are atomic.** The writer writes a temporary sibling before replacing the
  destination. A failed write leaves the previous content intact. Existing permissions survive.
  Temporary files are removed after success or failure.
- **Tests are required for every code change.** `python3 -m unittest discover -s tests -v`
  (stdlib only) covers the change detection and preservation rules. Any `src/` edit must keep
  the suite passing — update tests whose expectations legitimately changed, and add tests for
  new behaviour. Fixtures are real slices of the downloaded data under `tests/fixtures/`.
- **The archiver has curation and rolling-window exceptions.** `process-all.py` passes the reconciled live
  paths to the archiver. The archiver retains an unproduced note with a tracked status
  (`shortlisted` or `submitted`), a submission, body notes, legacy frontmatter notes, or custom metadata. A registry-managed `tier` alone does
  not prevent archiving. An eligible unproduced note also stays live when its ISO `cfp_close` is
  on or after the shared cutoff. Configured name, type, and topic exclusions still apply. A current
  identity match prevents retention for an uncurated note. A free-text close receives no window
  protection. A merged duplicate moves only after the reconciler migrates its curated state to the
  surviving note. Every archive move preserves the file byte-for-byte.
  The archiver never overwrites an existing file. An identical live-and-archived duplicate
  collapses by deleting only the live duplicate. Conflicting copies receive a numbered
  `-collision-N.md` filename, so different versions remain available without aborting the run.
  Each paired `(-dismissed)` data view uses `formula.is_live` to exclude dismissed
  notes. Its `(+dismissed)` variant uses `formula.is_in_data` instead. **Shortlisted** and
  **Submitted** are single views without dismissal filtering or a Dismissed column; Submitted also
  shows `formula.submission_count`. **Dismissed** and **Archived** are single views that include
  dismissed notes. Folder filters are per-view because the base's top-level filter ANDs with every view, so a global
  data-folder restriction would blank Archived. Only `type: cfp` notes are touched. Other files in
  `cfps/data/` are left alone. `--no-archive` disables archiving.
- **`status` and `priority` are the user's research state.** New notes start at
  `status: new` and `priority: Unassigned`; `upsert` and `normalize_file` back-fill both when
  missing without advancing valid stamps. Both keys are in `KNOWN_FM_KEYS` and are preserved
  across refreshes; the note stays in `cfps/data/` (a manual move to `cfps/archived/` would instead be
  re-created by the next run). A legacy `shortlist: true` or `dismissed: true` flag migrates to
  `status` once (to `shortlisted` or `dismissed`), then the legacy key is dropped.
  `cfps.base` derives `formula.is_dismissed` / `formula.is_live` from
  `status`, so a view updates as soon as the property is set — no re-run. The two folder paths live once
  each as `formula.data_dir` / `formula.archived_dir` and match as path *suffixes*
  (`("/" + file.path).contains("/" + formula.data_dir)`), so the same base file works for a
  vault rooted at `cfps/` (the landing instructions) and for this vault
  (`30-speaking-talks/cfps/`, base at `0-dashboard/bases/cfps.base`, dashboard at
  `0-dashboard/cfps-dashboard.md`). The dashboard's Dataview `FROM "cfps/data"` is a literal
  vault-relative folder and does **not** suffix-match, so keep it in step with the vault's own
  copy. The `my_country` and `is_local_area` formulas centralize the personal location filters;
  Obsidian reads these base formulas, not the Python configuration.
- **Manual input processes every file except `input/archived/`.** The adapter scans `input/`
  recursively in relative-path order. Directory symlinks are followed, with each directory read
  once to avoid cycles. Filesystem scan errors abort collection. Filename extensions do not filter
  the scan. Every file must contain UTF-8 text. An unreadable file aborts collection before note writes. Move inactive
  files into `input/archived/`. Remove `manual` from `INPUT_SOURCES` to disable manual input.
  `MANUAL_INPUT_FILES` no longer exists. Remove it from an old local configuration. An old
  setting fails as unknown. Only recognized CFP tables and website checklists provide rows.
  Other content is ignored.
- **A manual file may instead be a website checklist.** Within these files,
  `- [Conference](https://event/)` bullets (also `*` / `+`) are
  watched, not searched: `src/watchlist.py` fetches that page and ranks explicit
  speaker-submission links. It checks at most three candidates and skips closed or broken ones.
  Generic speaker rosters and empty links are not CFPs. JSON-LD `Event` metadata wins;
  an absent event date stays `TBA`, no venue is invented unless structured metadata
  supplies it, and a close is read only near words like "deadline" or "closes" —
  otherwise `Unstated`, never the event date. Unresolved entries are reported, not
  fabricated. A fetch failure aborts the manual step *before* writing so the manifest
  cannot orphan existing notes. `--cache DIR` supplies the shared hashed HTML cache.
  Live HTML refreshes it unless a failed fetch needs a cached fallback. `--offline` requires
  cached pages. process-manual-input accepts `--out`, `--input`, and `--manifest` as before. A submission page explicitly saying applications/CFP/
  submissions are closed is **not** a discovered CFP; likewise a parsed close before
  today is skipped (`close >= today` remains eligible). `--today YYYY-MM-DD` gives the
  cutoff, or reproduces a past run. CFP pages are read as HTML only, with no browser/JS.
  Unstated close and unknown status stay conservative placeholders, not skipped.
- **Manual input rows are markdown tables.** The first column may be a link
  (`**[Name](url)**`): the parser takes the link *text* as `name`, the link as `event_url`
  (unwrapping Google `.../url?...&q=<real>` redirects), and strips emphasis. Without this the
  markdown — including a Google redirect URL — leaks into the name and slug. The CFP-Close
  cell keeps free text but drops a trailing `"/ Unstated"` (`Dec 2026 / Unstated` → `Dec 2026`).

- **Current CFPs decide source ownership.** `sources.SOURCE_PRIORITY` ranks `manual` first.
  The remaining order is developers.events, cfp.ninja, PythonDeadlin.es, AgentConfs, confs.tech,
  adato-tracker, Open Tech CFPs, automaticDai, IEEE RAS, and CCF Deadlines. AgentConfs filters its
  listing to robotics speaking calls and rejects academic records. The three academic listing
  adapters are registered but excluded from the default `INPUT_SOURCES`. CCF deadline rows retain
  abstract, submission, rebuttal, and decision stages in their names. The reconciler compares these
  priorities only among CFPs collected for the
  current run. A stale higher-priority
  note cannot suppress an active lower-priority source forever. A deliberately skipped richer source
  still protects its existing notes. Standalone adapters treat every other source as paused.
- **Identity is not the filename.** The reconciler first picks one current CFP per target path.
  It then matches normalized submission URLs with `_names_compatible` to resolve different names.
  Scheme and host comparison ignore case. Paths and query values preserve case because form IDs
  may be case-sensitive. Years do not affect name compatibility. A shared form alone cannot merge
  incompatible event names. Deadline and name changes update and rename the existing note at its
  canonical path. No archived predecessor remains. Current compatible CFPs are revisions on a
  priority tie. The later deadline wins.
- **A revision preserves state while duplicate merges archive losers.** The writer accepts an
  existing note path. It carries `priority`, `status`, submissions, body notes, custom
  properties, sticky event types, and `created` to the target. A field listed in `curated_fields`
  keeps the note's value instead of the current CFP's. `merge_curation` copies such a value from a
  duplicate loser when the survivor does not own that field. The surviving note preserves live
  source values from the current CFP. The archiver receives only merged duplicate paths separately.
- **Low-level writer APIs have narrower behavior.** `upsert_counted` records non-skipped paths for
  callers that use it directly. Adapter commands use `emit_cfps` instead. The full pipeline
  uses structured reconciliation results, not manifests or child-process summary parsing.
  Skipped results appear under `unchanged` in summaries, so `found` still counts collected CFPs.
- **Each source implements one class.** The class has a `name` and `get_cfps(filters) -> list[CFP]`.
  `SourceContext` supplies cache, input, and offline dependencies at construction.
- **The `CFP` model is immutable.** Dates use `datetime.date`, and list values use tuples.
  Unknown dates are `None`. Optional text fields retain unparseable or timezone-qualified source dates.
  `event_date_value` and `cfp_close_value` provide stable rendered text.
  Note-owned state does not belong in `CFP`.
- **The common coordinator accepts source objects.** `source_api.get_cfps(sources, filters)` supports strict and non-strict errors.
  `CFPCollection.by_source` and `.cfps` expose typed results.
  Errors retain exception objects. `.error_messages` provides report-safe strings.
- **Filters are explicit.** `CFPFilters.current` preserves the normal source scope and cutoff.
  Native current filters own cutoff behavior. Manual table rows retain their no-cutoff exception.
  `CFPFilters.all` bypasses cutoffs, configured exclusions, categories, and hard-coded source scopes.
  Broad mode retains parser validation, CFP evidence, required identifiers, and source deduplication.
- **Registration has no source-specific dispatch.** `sources.create_source` uses the class named in each `SOURCE_SPECS` entry.
  `registered_sources(context)` supplies lazy objects for all 11 sources by default.
  Add one class, one registry entry, fixtures, and common contract tests for each new source.
  Source APIs and writer inputs use CFP objects directly. No normalized source-row API remains.
- **Current-CFP selection is a pure shared operation.** `select_current_groups(cfps_by_source)` applies path priority and CFP URL/name compatibility.
  It does not read notes, apply event filters, or write files. Recording Finder and note reconciliation share it.
- **Recording additions describe their actual edition.** The finder skips a conference series with an existing recording before any website or YouTube research. A current CFP without a recording can discover an earlier playlist. The importer resolves that playlist to its actual agenda event and updates only that exact `METADATA.csv` event ID. It rejects later recording editions and explicit regional mismatches. It requires official ownership evidence, conference and edition agreement, non-promotional content, clear agenda identity, and a publication date on or after the event date. Search results need separate ownership approval. Automatic failures stay in the review queue. They do not prove that recordings are absent.
- **Never build frontmatter by hand-stringing values.** Use `cfp_writer`'s helpers; an
  unquoted name with `": "` (e.g. `Agentics Day: MCP + Agents Europe`) produces invalid YAML
  and the note exposes no properties.
- **Frontmatter is read with PyYAML** (`requirements.txt`), not by hand. `_read_frontmatter*`
  returns a parsed dict whose values keep their YAML types — a date is a `datetime.date`, a
  bool a `bool`, a list a `list` — so normalise with `_as_str` / `_as_list` / `_as_bool` before
  comparing or writing. `_source_props_match` compares only the fields the writer owns
  (`SOURCE_SCALAR_FIELDS` + `LIST_FIELDS`); everything else is preserved verbatim by
  `_extra_frontmatter_lines`. A note whose `---` block is not valid YAML raises
  `FrontmatterError`, and `upsert` / `normalize_file` **skip it** (leaving the file untouched)
  rather than clobbering it.
- **`country` is canonicalised on write.** `cfp_writer.upsert` runs the value through
  `src/country.py` before comparing or writing, so `United Kingdom` and `UK` from different
  feeds land on the same label and never fight over a note. The table folds the informal
  abbreviations the base filters on (`USA`, `UK`), the online spellings (`Virtual` → `Online`),
  and a handful of common variants (`Holland` → `Netherlands`, `Czech Republic` → `Czechia`).
  A value not in the table (`Germany`, `Peru`, …) is passed through stripped but unchanged — the
  normaliser never invents a country. Add spellings to `_ALIAS_GROUPS` and cover them in
  `tests/test_country.py`.
- **URLs are de-UTM'd on write.** `cfp_writer.upsert` runs `cfp_url` and `event_url` through
  `strip_utm`, which removes `utm_*` query parameters (case-insensitive) before comparing or
  writing — the upstream feeds tack per-share tracking tags onto the same page, and those must
  not force rewrites, leak into a note, or defeat the cross-source `cfp_url` match (`_url_key`
  strips them too). The edit is a raw-string one: other query params, their order, encoding and
  any `#fragment` survive verbatim. `normalize-data.py` cleans existing notes the same way.
- **CFP platforms die; verify links before calling a list actionable.** Whole platforms shut
  down and leave dead URLs in the source (papercall.io hosted many CFPs and is now offline).
  Sweep with `python3 src/check-links.py data --only sessionize.com`. Only 404/410 responses are
  dead. Blocked and failed checks remain unknown. Unreadable notes return exit 2.
  When a CFP link is dead, use the event link.
- **Page vs data mismatch is expected.** The developers.events site was built earlier, so its
  CFPs are a subset with older deadline strings (a rendered `Until 31-October-2026` can already
  be `01-November-2026` in the live JSON). Never reconcile the two; use the JSON and say the
  page is a stale snapshot.
- Some conferences appear in both files as a bare name across several editions (`DevFest 2026`
  exists for Faro *and* Ismailia). Match a CFP to its event by **location first, then nearest
  date on/after the deadline** — matching by name alone silently attaches a 2023 edition to a
  2026 CFP.
- `conf.country` in all-events.json can be plain wrong (`DevFest 2026` at `Faro (Portugal)` had
  `country: Lebanon`). Derive the country from the trailing `(...)` **in the location
  string**, falling back to `country`.
- Conference dates carry no year on the page; in the JSON they are epoch ms, which is what
  gives you the real year. `event_date_start` keeps only the start date for the note's `event_date`.
- `until` strings mix formats (`31-October-2026`, `March-15-2019`, French `10-Avr-2022`, ranges
  `21-Jan-2022->03-Mar-2022`) — use `untilDate`, not the string.
- The source publishes **no CFP opening date**, only the deadline, so there is no "CFP open"
  field; "still open" is simply `cfp_close >= today`.
- Many events are in the events file but *not* in the CFP file (no open CFP) — iterate the CFP
  file, never the events file.
- Each adapter collapses exact export duplicates before reconciliation. Do not deduplicate by name
  alone. Confs.tech includes deadline, event date, location, and CFP URL in its export key.
  `reconcile_cfps` then resolves current ownership, revision renames, and duplicate merges.
- **`tier` is curated, not derived — and it must never be inferred from feed data.** No source
  carries attendance, acceptance rate, or program pedigree, so any "prestige score" computed
  from what the feeds give you (deadline length, co-located events, benefits) would just measure
  which aggregator carried the row. `prestige.md` is the source of truth; `apply-prestige.py`
  only applies it. Two consequences: a tier-3 family series legitimately covers dozens of notes
  (`bsides` ≈ 24, `conf42` ≈ 28), and a *tier-1/2* keyword matching more than ~12 notes is a
  bug — the keyword is too broad.
- **Keyword matching is exact-per-word, plus a trailing year, and nothing else.**
  `srecon` must match `SREcon27 Americas` and `offensivecon` must match `OffensiveCon26`, so the
  matcher allows a name word to equal a keyword word *plus digits*. It deliberately does **not**
  allow any other suffix: `engineer` must not match `engineering` (or `AI Engineer` swallows
  `AI Engineering Summit`), and `scale` must not match `Build, Secure, Scale`. A name that glues
  a non-year suffix needs its own explicit keyword (`scale 24x`). This is precision over recall
  on purpose — `--check` surfaces the misses, and the fix is one more comma-separated keyword.
- **A row may legitimately match nothing.** Rows for flagships no feed carries (re:Invent,
  Google I/O, Cloud Next, Microsoft Build, WWDC, GitHub Universe, PyCon US, NeurIPS, ICML, ICLR,
  USENIX ATC, OSDI, GOTO, SIGMOD, VLDB, CVPR) sit in the same table on purpose: `--check` listing
  them as "matches nothing" *is* the coverage-gap report, and they start matching the day one
  appears under `input/`, excluding `input/archived/`. Never "clean up" a zero-match row without checking whether it is a
  gap row or a typo.
- **A zero-match row is not a failure, but a malformed row is.** `int(ranking)` and an empty
  `keywords` cell raise `ValueError` with the line number, so a typo fails the run instead of
  silently ranking a conference nowhere. Only tables whose header is `conf name | ranking |
  keywords` are parsed, which is why the rubric table in the same file is ignored.
- **The registry wins on a matched note; a hand-set tier survives on an unmatched one.**
  `apply-prestige.py` writes `tier` only when a row matches, so a note matching no row keeps its
  value (rank a one-off by editing the note). `--check` reports those as "tier set but no rule
  matches" so they do not rot. `tier` is never in `SOURCE_SCALAR_FIELDS`: it is not compared
  against source data, so stamping it does not advance `updated`, and the writer re-emits it
  verbatim as user metadata.
- **`INPUT_SOURCES` in `src/config_local.py` selects which sources run.** Remove a source to skip
  its fetch. `archive-orphans.py --skip-source NAME` protects its unmodified notes. A paused richer
  note also vetoes a URL/name-compatible active row. A successful higher-priority current
  row can take ownership from a lower-priority paused note after preserving its curated state.
  Unknown or empty values raise `ValueError` before any source runs.
- **`prestige.md` stays at the repo root** (and `apply-prestige.py` finds it there). The manual source reads only `input/`, so do not move the prestige list there either — it is a ranking table, not a CFP row.

## Verification

- Note count is in the ballpark of `untilDate >= cutoff` rows in the freshly fetched
  `all-cfps.json` (after dedupe) plus confs.tech and manual rows.
- Every note under `cfps/data/` parses as valid YAML frontmatter, `event_date` is `YYYY-MM-DD`
  (or `TBA`), and `event_type` is nonempty (inferred or manually curated).
- `python3 src/normalize-data.py` is idempotent — running it twice leaves the tree unchanged.
- `python3 src/apply-prestige.py` is idempotent too, and every `tier` value is `1`, `2`, or `3`.
  `--check` should show a non-zero count for every tier-1/2 row except the deliberate gap rows;
  a note in the "tier set but no rule matches" list is either a one-off you ranked by hand or a
  row you deleted from `prestige.md`.
- Counts legitimately move between runs: upstream revises deadlines and adds events daily, so a
  refresh gaining or losing a handful of notes is normal. Diff against the source data at run
  time, not against the previous state — a stale run is not the baseline.
