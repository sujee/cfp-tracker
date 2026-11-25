# CFP source API design

- **Status:** Current implementation
- **Audience:** Source authors and consumer developers
- **Usage guide:** [`../INSTRUCTIONS.md`](../INSTRUCTIONS.md) › **Reuse the CFP source API**
- **Example:** [`../src/dummy_source.py`](../src/dummy_source.py)

This document describes the typed source API and its consumers.
It replaces the earlier row-based design.
The historical [`spec.md`](spec.md) does not describe this implementation.

## 1. Goals

The API provides these guarantees:

- Every source exposes the same construction and collection contract.
- Every source returns typed `CFP` objects.
- A source never writes notes or consumer results.
- A source error cannot produce a partial source result.
- Consumers choose strict or non-strict multi-source collection.
- Source reconciliation remains separate from source collection.
- Adding a source requires no source-specific coordinator branch.

The API does not handle note curation, Obsidian state, recording verification, or archive rules.

## 2. Components

| Component | File | Responsibility |
|---|---|---|
| `CFP` | `src/cfp.py` | One normalized CFP or deadline round from one source. |
| `CFPFilters` | `src/cfp.py` | Consumer date, closed-state, topic, and native-scope options. |
| `CFPSource` | `src/source_api.py` | Protocol implemented by every source class. |
| `SourceContext` | `src/source_api.py` | Cache, input directory, and offline dependencies. |
| `CFPCollection` | `src/source_api.py` | Typed results and source errors from one collection run. |
| `get_cfps` | `src/source_api.py` | Strict or non-strict multi-source coordination. |
| `SourceSpec` | `src/sources.py` | Source name, adapter file, priority, and class name. |
| `create_source` | `src/sources.py` | Construct one registered source. |
| `registered_sources` | `src/sources.py` | Construct lazy source objects for the coordinator. |
| `reconcile_cfps` | `src/reconcile.py` | Select current CFPs and resolve note ownership. |
| `emit_cfps` | `src/cfp_writer.py` | Reconcile and write typed CFPs for standalone commands. |

Network sources require a cache path.
Manual input may use `cache=None` when the watchlist does not use a cache.

## 3. Architecture

```mermaid
flowchart LR
    Consumer[CFP consumer]
    Registry[Source registry]
    Coordinator[get_cfps coordinator]
    Sources[Source classes]
    Model[CFP objects]
    Collection[CFPCollection]
    Reconcile[reconcile_cfps]
    Writer[cfp_writer]
    Notes[Obsidian notes]
    Recording[Recording Finder]

    Consumer -->|construct sources| Registry
    Consumer -->|supply sources and filters| Coordinator
    Registry -->|source objects| Coordinator
    Coordinator -->|get_cfps filters| Sources
    Sources -->|normalize and validate| Model
    Model -->|list of CFPs| Coordinator
    Coordinator --> Collection
    Collection -->|by_source| Reconcile
    Collection -->|by_source| Recording
    Reconcile --> Writer
    Writer --> Notes
```

Source classes depend on the domain model.
Consumers depend on the common coordinator, not individual source parsers.
The writer and reconciler do not influence source parsing.

## 4. Domain model

A `CFP` uses `datetime.date` for parsed dates.
Unknown dates use `None`.
Optional source text preserves values such as `TBA`, `Unstated`, and timezone-qualified deadlines.

| Member | Meaning |
|---|---|
| `name` | Event or deadline-round name. |
| `source` | Registry name of the producing source. |
| `event_date`, `cfp_close` | Parsed dates, or `None`. |
| `event_date_text`, `cfp_close_text` | Optional original date text. |
| `event_date_value`, `cfp_close_value` | Stable text for note paths, rendering, and reports. |
| `topics`, `languages`, `benefits` | Immutable tuples. |
| `event_type` | Optional source-supplied type. The writer still applies sticky note rules. |
| `metadata` | Read-only source-specific values, such as `closed` or `_legacy_event_year`. |

Note-owned state does not belong in `CFP`.
Examples include `shortlist`, `dismissed`, `submissions`, `tier`, and note timestamps.

### Class relationships

```mermaid
classDiagram
    class CFP {
        +str name
        +str source
        +event_date
        +cfp_close
        +event_date_text
        +cfp_close_text
        +tuple topics
        +Mapping metadata
        +event_date_value() str
        +cfp_close_value() str
    }
    class CFPFilters {
        +date as_of
        +close_on_or_after
        +bool include_closed
        +frozenset excluded_topics
        +bool apply_source_filters
        +current() CFPFilters
        +all() CFPFilters
    }
    class SourceContext {
        +Path cache
        +Path input_dir
        +bool offline
    }
    class CFPSource {
        <<Protocol>>
        +str name
        +get_cfps(filters) list~CFP~
    }
    class DevelopersEventsSource
    class ManualInputSource
    class DummySource
    class SourceSpec {
        +str name
        +str script
        +int priority
        +str source_class
    }
    class CFPCollection {
        +dict by_source
        +dict errors
        +cfps() list~CFP~
        +error_messages() dict
        +raise_for_errors()
    }

    CFPSource <|.. DevelopersEventsSource
    CFPSource <|.. ManualInputSource
    CFPSource <|.. DummySource
    CFPSource ..> CFP : returns
    CFPSource ..> CFPFilters : accepts
    SourceSpec ..> CFPSource : constructs
    CFPCollection o-- CFP : contains
```

`DummySource` is an unregistered example.
It cannot affect a refresh or a recording search.

## 5. Collection behavior

Each source performs these operations:

1. Read its runtime dependencies from `SourceContext`.
2. Fetch or read source data.
3. Validate the response.
4. Parse and normalize typed CFPs.
5. Apply native source filters when requested.
6. Apply common consumer filters.
7. Deduplicate and sort its results.
8. Return the complete source result or raise an exception.

The source returns no partial result after an error.

### Multi-source sequence

```mermaid
sequenceDiagram
    participant Consumer
    participant Registry
    participant Coordinator
    participant SourceA
    participant SourceB

    Consumer->>Registry: registered_sources(context, names)
    Registry-->>Consumer: lazy source objects
    Consumer->>Coordinator: get_cfps(sources, filters, strict=False)
    Coordinator->>SourceA: get_cfps(filters)
    SourceA-->>Coordinator: list[CFP]
    Coordinator->>SourceB: get_cfps(filters)
    SourceB--xCoordinator: exception
    Note over Coordinator,SourceB: Record an empty result and the exception
    Coordinator-->>Consumer: CFPCollection
```

With `strict=True`, the coordinator raises the first source exception.
With `strict=False`, it records the exception and continues with later sources.
Consumers report `errors` or `error_messages` when they use non-strict mode.

## 6. Filter behavior

`CFPFilters.current` enables native source filters.
`CFPFilters.all` disables native currentness and domain restrictions.
Both modes retain parser validation and source deduplication.

```mermaid
flowchart TD
    Start[CFPFilters]
    Native{Native source filters enabled}
    NativeRows[Parser applies native scope and cutoff]
    BroadRows[Parser returns broad validated CFPs]
    Cutoff{Native filters enabled}
    CommonCutoff[Apply common cutoff]
    PreserveCutoff[Preserve native cutoff behavior]
    Closed[Apply explicit closed-marker filter]
    Topics[Apply name and topic exclusions]
    Result[Filtered CFP list]

    Start --> Native
    Native -->|Yes| NativeRows
    Native -->|No| BroadRows
    NativeRows --> Cutoff
    BroadRows --> Cutoff
    Cutoff -->|No| CommonCutoff
    Cutoff -->|Yes| PreserveCutoff
    CommonCutoff --> Closed
    PreserveCutoff --> Closed
    Closed --> Topics
    Topics --> Result
```

Native current filters own source cutoff behavior.
This preserves the manual table exception, which has no rolling close-date cutoff.
Common custom filters apply a cutoff only when native source filters are off.

## 7. Reconciliation and writing

Collection and reconciliation have separate contracts:

- Collection resolves source parsing and source-internal deduplication.
- Reconciliation resolves source priority, compatible CFP URLs, names, and note paths.
- The writer resolves sticky types, curation, timestamps, and note rendering.

`Candidate` contains a typed `CFP`, its source, its target path, and its input ordinal.
`reconcile_cfps` accepts `dict[str, list[CFP]]`.
`emit_cfps` accepts an iterable of typed CFPs for standalone adapter commands.

No source-facing writer API accepts a normalized source-row dictionary.

## 8. Adding a source

```mermaid
flowchart TD
    Adapter[Create the source adapter]
    Class[Implement one source class]
    Context[Accept SourceContext at construction]
    Typed[Return list of CFP from get_cfps]
    Register[Add one SourceSpec entry]
    Tests[Add fixtures and contract tests]
    Docs[Add source documentation]
    Enable[Enable the source in INPUT_SOURCES when needed]

    Adapter --> Class
    Class --> Context
    Context --> Typed
    Typed --> Register
    Register --> Tests
    Tests --> Docs
    Docs --> Enable
```

A new source class needs only `name` and `get_cfps(filters)`.
It does not need to inherit from a base class.
Structural typing through `CFPSource` is sufficient.

Registration adds no conditional branch to `sources.py`.
Standalone CLIs call the same source class and `emit_cfps`.
Consumer code never invokes a source CLI.

## 9. Testing contract

Every source needs tests for these behaviors:

- Construction through `create_source`.
- Correct source identity on every CFP.
- Typed results and dates.
- Native and broad filtering.
- Inclusive cutoff boundaries where applicable.
- Source validation and deterministic deduplication.
- No partial source result after an error.
- No note writes from `get_cfps`.
- Offline behavior without unexpected network access.

Coordinator tests cover strict failures, non-strict failures, ordering, and duplicate source objects.
Writer and reconciler tests cover typed inputs and preserve the existing note rules.
The dummy source exercises registration, filtering, and multi-source integration without network access.
