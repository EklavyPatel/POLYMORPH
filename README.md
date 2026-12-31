# PolyMorph

PolyMorph helps a developer decide which C functions to keep and which to migrate. It analyzes an uploaded copy, proposes alternatives and ranks compatible verification results. The original repository stays untouched.

**Development preview.** The local demo compares simulated results. It cannot certify a migration.

## Start here

Use Ubuntu with Python 3.14, venv, pip and make. Run from this directory. Python 3.11+ is the code baseline. The lock was tested with 3.14.

```sh
make setup
make demo
cp -n .env.example .env
make migrate
make dev
```

The demo uses temporary storage and skips the network. The copy step enables the paired mock providers without overwriting an existing configuration. Without configuration the backend permits analysis and disables both providers.

Open [Swagger](http://127.0.0.1:8000/docs) or [health](http://127.0.0.1:8000/api/v1/health). Keep this server private. No Rust, Blood, Rattle or Docker setup is needed.

## Pick your role

| Owner | First task | Where to look |
| --- | --- | --- |
| Core developer | Run the demo, then trace one job | [Architecture](docs/ARCHITECTURE.md), [analysis](docs/ANALYSIS.md), [policy](docs/DECISION_ENGINE.md) |
| Frontend | Upload the arithmetic example and render the graph | [Integration steps](docs/FRONTEND_INTEGRATION.md), [example responses](contracts/examples), [OpenAPI](contracts/openapi.json) |
| Testing service | Accept a portable verification request and echo its identity | [Protocol](docs/TESTING_INTEGRATION.md), [complete upload](contracts/examples/verification-upload.json), [contract tests](backend/tests/test_contracts.py) |

## Repository map

| Path | Purpose |
| --- | --- |
| backend/src/polymorph | FastAPI app, worker, analysis and migration logic |
| backend/alembic | Database revisions |
| backend/tests | Backend and service contract tests |
| backend/data | Private generated SQLite database and content-addressed objects, ignored by Git |
| contracts | Machine-readable schemas and simulated examples |
| examples/trusted-c-projects | Original arithmetic, CSV and inventory C fixtures |
| scripts | Bootstrap, schema export and offline coverage tools |
| docs | Integration guides and [development status](docs/DEVELOPMENT_STATUS.md) |

## Everyday commands

`make doctor` checks dependencies. `make test` runs pytest. `make test-contracts` isolates verifier tests. `make contracts` refreshes schemas and creates fresh simulated API examples with new IDs. `make lint`, `make format`, `make typecheck` and `make coverage` run individual checks. `make verify` combines diagnostics, migrations, lint, coverage tests, demo and mypy. `make clean` removes only named tool caches.

The pinned setup includes the analysis libraries, pytest-cov and mypy. See [environment](docs/ENVIRONMENT.md) for offline limits. [Codex opt-in](docs/CODEX_INTEGRATION.md) is separate. Read [security](docs/SECURITY.md) and [limitations](docs/LIMITATIONS.md) before using private code.
