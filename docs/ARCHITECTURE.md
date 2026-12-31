# Following one migration

```mermaid
flowchart LR
    UI[Local client] --> API[FastAPI]
    API --> DB[(SQLite)]
    API --> Objects[Private object directory]
    Worker --> DB
    Worker --> Objects
    Worker --> Analysis[Tree-sitter and optional clang]
    Worker --> AI[Codex CLI or simulator]
    Worker --> Verifier[HTTP verifier or simulator]
    Worker --> Policy[Deterministic selector]
    Policy --> DB
    DB --> Reports[Reports and assembly references]
```

Start with [demo.py](../backend/src/polymorph/demo.py). It drives the same routes as the UI through HTTPX's ASGI transport. All backend paths below are relative to `backend/src/polymorph`.

1. **Intake.** `main.py` validates the HTTP envelope. `ingestion.py` filters files, inventories UTF-8 source and hashes a canonical path-to-text map. Only validated source is retained. Content objects use atomic rename and SHA-256 checked on reads. Filenames from uploads never become local disk paths.
2. **Discovery.** `syntax.py`, `semantics.py` and `analysis.py` produce a graph and function-level migration units. `planning.py` compares function revisions and transitive dependencies, blocks ambiguous units and creates a snapshot-bound ordered plan. Automatic mode uses Rust. Comparison and manual mode can request experimental targets.
3. **Execution.** A single async consumer in `jobs.py` claims persisted work in creation order. Synchronous SQLAlchemy Core transactions are short and never held across external awaits. Parsing uses a worker thread. SQLite polling runs at 150 ms while idle. Run exactly one process. Increasing the semaphore limit alone cannot add parallel workers.
4. **Evidence.** `pipeline.py` submits an original baseline and prepares alternatives. `ai.py` implements the provider protocol. `ai_targets.py` owns prompts, revisions, path allowlists and structured validation. `verification.py` owns wire types, mocks and the bounded HTTP client. Corrections consume the same job budget. Repeated hashes, repeated failure diagnostics, unsupported features and infrastructure failures stop repair. A real Rattle proposal stops for specification review.
5. **Choice.** `decision.py` evaluates mandatory gates before scoring shared measurements. Re-evaluation reads existing results. Results are rechecked against their stored request, attempt and artifact. Cache hits avoid generation only. A pinned model or a simulation is required for reuse. Each new job requests fresh evidence. Old candidates and results remain tied to historical jobs.
6. **Handoff.** `reports.py` stores JSON reports, builds Markdown and materializes separate original and candidate directories in a ZIP. The assembly is a versioned manifest of existing content objects. Rollback switches the active reference. The project is never relinked or executed on this machine.

## Storage map

Revision 001 defines 17 application tables plus Alembic's version table in SQLite. `db.py` wraps SQLAlchemy Core and optimistic record versions. Keep `schema_v1.py` frozen when adding revisions. Use separate current metadata for the next migration.

| Parent | Children or payload |
| --- | --- |
| projects | snapshots, plans, jobs and active assembly reference |
| snapshots | files, analyses and content digest |
| analyses | modules, dependencies and graph facts |
| plans | approved tasks and policy, referenced by job body |
| jobs | candidates, decisions, assemblies, rollbacks, reports, events |
| candidates | attempts with usage, correction status and artifact hash |
| attempts | requests with immutable contract |
| requests | results including environment and benchmark evidence |

Indexed relational ownership keys use the parent table name. JSON bodies hold versioned domain details. Record IDs are UUIDs. The event sequence is an integer for replay. UTC timestamps use ISO 8601. Some logical references live in JSON and are checked in the application. PostgreSQL would need a driver, migration and concurrency testing.

## Failure recovery

Running stages become INTERRUPTED on startup. Queued jobs resume automatically. Explicit resume reuses completed candidates and reissues interrupted verification with the stored request identity. A lost generation still consumes its reserved call. An explicit candidate retry creates a separate, deduplicated job for that candidate and baseline. New snapshots reject old plan execution. Historical reports stay accessible. Back up the database and object directory together with the server stopped.
