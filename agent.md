# Core maintainer guide

Read [rules](rules.md), [status](status.md) and the relevant contract before editing.
Start with a failing backend test. Keep API handlers thin, isolate side effects and version schema changes.
Run make verify and regenerate contracts with make contracts after API changes.
Record real checks, gaps and external dependencies in docs/DEVELOPMENT_STATUS.md.
Never clean user data as part of development or change global configuration.
