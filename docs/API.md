# REST reference

Base URL `http://127.0.0.1:8000/api/v1`. See [OpenAPI](../contracts/openapi.json) for field types and [the frontend walkthrough](FRONTEND_INTEGRATION.md) for runnable calls. Send JSON unless uploading a file. POST requires Content-Length. All returned resource IDs are strings. A migration ID is its job ID.

| Method and path | Input and result |
| --- | --- |
| GET /health | Database readiness |
| GET /capabilities | Target versions, experiments, checks and limits |
| GET /providers/status | Configured providers and simulated flag |
| POST /projects | name and optional ai_consent, returns 201 project |
| GET /projects | Paged projects |
| GET /projects/{id} | Project and snapshot, analysis and assembly references |
| POST /projects/{id}/upload | multipart file, ZIP or source, returns 201 snapshot |
| POST /projects/{id}/local | JSON path relative to configured WORKSPACE_ROOT, development only |
| GET /projects/{id}/files | Paged current source inventory |
| GET /projects/{id}/snapshots | Paged immutable versions and directory trees |
| POST /projects/{id}/analyze | 202 analysis job |
| GET /projects/{id}/analysis | Stats, order, declarations, diagnostics and invalidation |
| GET /projects/{id}/graph | Nodes and directed typed edges |
| GET /projects/{id}/modules | Paged migration units |
| GET /modules/{id} | Current unit including source excerpt |
| GET /modules/{id}/impact | Callers, downstream dependencies, affected units and blockers |
| POST /projects/{id}/plans | Selection and preferences, returns 201 plan |
| GET /plans/{id} | Tasks and cost estimate |
| POST /plans/{id}/approve | Approve current revision |
| POST /plans/{id}/migrate | 202 migration job, AI consent required |
| GET /migrations/{id} | Migration job state |
| GET /migrations/{id}/candidates | Bounded candidates including original |
| GET /migrations/{id}/attempts | Paged generation, cache and verification history |
| GET /candidates/{id} | Current artifact metadata and generated output |
| GET /candidates/{id}/diff | Unified diffs between attempts |
| POST /candidates/{id}/retry | 202 new migration job for one candidate |
| GET /jobs/{id} | Analysis or migration state |
| POST /jobs/{id}/cancel | Cancel active or queued work |
| POST /jobs/{id}/resume | 202 resume cancelled, interrupted or failed job |
| GET /jobs/{id}/events | text/event-stream, optional Last-Event-ID |
| GET /migrations/{id}/decisions | Bounded decisions with provenance and explanations |
| POST /migrations/{id}/reevaluate | Policy dry run without persistence or generation |
| POST /migrations/{id}/assemble | Activate an unverified preview |
| POST /migrations/{id}/rollback | Restore prior selection |
| GET /migrations/{id}/report | JSON or ?markdown=true |
| GET /migrations/{id}/export | Active preview ZIP with report and manifest |

Paged collections accept limit 1–200 (default 50) and offset starting at 0. Lists return items, total and offset. Successful reads and actions default to HTTP 200. Empty POST actions need no JSON payload. Duplicate identical uploads and job submissions return existing records. A completed job can have insufficient evidence. Always inspect decisions.
