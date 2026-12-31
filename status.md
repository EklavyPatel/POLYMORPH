# Project status

See [phase log and verification results](docs/DEVELOPMENT_STATUS.md).
The local demonstration uses simulated AI and evidence. External compilation, proof checking and whole-project validation remain team integration milestones.

## Local checks

On 2026-12-30, make verify passed with 97 tests passed, one external test skipped and 94% coverage. Ruff, mypy and database checks passed. API smoke tests used ASGI because the sandbox blocks socket binding.

* [Frontend teammate guide](docs/FRONTEND_INTEGRATION.md)
* [Testing teammate guide](docs/TESTING_INTEGRATION.md)
* [Offline demo](docs/DEMO.md)
