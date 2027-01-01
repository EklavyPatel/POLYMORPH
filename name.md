# PolyMorph test progress

## Session
- Cloned https://github.com/EklavyPatel/POLYMORPH at commit 0dd698b.
- Read README and repository instructions.
- Created an isolated Python 3.12 virtual environment and installed editable project dependencies with dev and analysis extras. Dependencies were not pinned to the repository lock.
- Ran pip check, pytest, Ruff lint and formatting checks, mypy, and the local demo.
- pip check passed.
- pytest: 84 passed, 13 failed, 1 skipped on Windows.
- Ruff lint passed; 31 files already formatted.
- mypy reported two Windows platform attribute errors in ai.py.
- Demo completed with simulated evidence and reported export and rollback complete.
- The comparison flow expected 3 initial calls and returned 2. Other failures included platform-dependent behavior and symlink privileges. No source fixes were made.
- No changes were pushed to GitHub. Results on the documented Ubuntu environment remain unverified.

## Test yourself
The README documents Ubuntu with Python 3.14, venv, pip and make. From the repository root:

```sh
make setup
make doctor
make test
make demo
make lint
make typecheck
```

For the local API:

```sh
cp -n .env.example .env
make migrate
make dev
```

Open http://127.0.0.1:8000/docs or http://127.0.0.1:8000/api/v1/health .
The demo uses simulated results and cannot certify a migration.

## Next agent
Reproduce the test suite on the documented Ubuntu setup using the lock file through make setup. Compare the comparison-flow expectation with the intended behavior. Record results and any changes here.

## Follow-up live browser test
- Reran the local demo successfully. Its migration evidence was simulated.
- Ran the schema and decision tests separately: 9 passed in 2.35 seconds.
- Started the local FastAPI server on 127.0.0.1:8000 with mock AI and verification providers.
- Opened Swagger in the side browser and executed GET /api/v1/health.
- The live response was HTTP 200 with {"status":"ok"}.
- The server was left running in the host execution session. The sandboxed server was unreachable from the browser, so the host server was used.
- No GitHub changes were pushed.

## Follow-up: pinned dependencies and Ubuntu
- Confirmed GitHub HEAD still matches 0dd698be5e88e261c3fcaa786fa2735733875cf7.
- Installed requirements.lock in the Windows environment and repeated functional checks. 60 passed, 1 failed, 1 skipped across schemas, decisions, analysis, contracts and flow.
- Created an isolated Ubuntu 24.04 WSL Python 3.12 environment with pinned dependencies. The same functional checks produced 60 passed, 1 failed, 1 skipped.
- On both systems test_comparison_and_retry expected estimated_initial_calls=3 and received 2.
- Ubuntu pip check, Ruff lint, formatting, mypy (20 files), and simulated demo passed. Windows mypy reported two platform attribute errors.
- Original full Windows run (before pin alignment) was 84 passed, 13 failed, 1 skipped. It used Python 3.12 and initially unpinned dependencies.
- Limits: Python 3.14 and the documented make workflow were not available here. Live AI generation, external verification, compilation and real migration correctness were not established. No source fixes or pushes were made.

## Publication
- This file is the test progress report prepared for the repository. Earlier no-push statements describe the preceding test sessions.
