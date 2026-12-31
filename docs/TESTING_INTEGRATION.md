# Verifier integration, protocol 1.0

The backend is the HTTP client. Run your own compiler, test harness, benchmark runner, safety scanner and proof checker in isolated workers on the testing machine. The backend never executes submitted programs. No shared directory, callback to the backend or Codex credentials are needed. This contract has been tested with HTTP fixtures. An independent service still needs to implement and exercise it.

## Connect two machines

Configure the backend process with `VERIFICATION_PROVIDER=http`, `DEMO_MODE=false`, `VERIFICATION_BASE_URL=https://verifier.example.org` and a dedicated `VERIFICATION_TOKEN` provided privately. Set the AI provider independently to disabled or a locally authorized real provider. Use a private network and a trusted TLS certificate. Cleartext HTTP is accepted only for loopback. Base URLs exclude the trailing `/v1`. The backend trusts only its configured address, ignores ambient proxies, does not follow redirects and sends `Authorization: Bearer <token>` when configured. Reject invalid tokens before processing any upload. Treat candidate files as hostile data and deny outbound network access during execution.

## Routes on the testing machine

| Request | Response |
| --- | --- |
| GET /v1/health | 200 `{"status":"ok"}` |
| GET /v1/capabilities | 200 `{"targets":["original","rust"],"versions":{"rust":"2024"}}` listing available targets only |
| POST /v1/verification-jobs | 202 `{"job_id":"ticket_42"}` or 200 with a complete result |
| GET /v1/verification-jobs/{job_id} | 200 `{"status":"queued"}` or `{"status":"running"}` while active, then 200 with the full result |
| POST /v1/verification-jobs/{job_id}/cancel | Idempotent cancellation, respond 204 or 200 with a JSON object |

Tickets consist of 1–100 ASCII alphanumerics, underscores or hyphens. Return UTF-8 JSON objects without compression, maximum 1 MiB per response. All requests and responses use snake_case. Do not include absolute paths, raw logs, credentials or private source in diagnostics. Messages are untrusted, even if a compiler produced them.

The client polls every half second. `VERIFICATION_TIMEOUT_SECONDS` bounds upload and polling together (default 300 s). Cancellation and timeout trigger a best-effort remote cancel if a ticket has arrived, with a separate two-second limit. Enforce your own job expiry even if the client disconnects. Client transport failures produce a local `client` result with no passing checks. They never count as successful tests. The client does not blindly replay POST. Repeating an identical request with the same `Idempotency-Key` must return the same ticket or final result. Respond 409 if the same key arrives with changed content. A new generation attempt gets a new request ID. Use 401/403 for authentication errors, 413 for excess size, 422 for bad payloads and 503 for service downtime. Return valid result objects for program failures.

## Upload and identity

Send one bounded JSON object as shown in [the complete upload](../contracts/examples/verification-upload.json). Its serialized size must be at most 24 MiB. `original` and `files` map relative POSIX paths to UTF-8 text, preserving whitespace. Validate paths, formats, duplicate keys and file limits before materializing files in distinct clean workspaces. The `request` object follows [this schema](../contracts/verification-request.schema.json) and [example](../contracts/examples/verification-request.json).

| Required field | Meaning |
| --- | --- |
| schema_version | Literal string `1.0` |
| request_id | UUID string, repeated in the Idempotency-Key HTTP header |
| project_id, module_id, candidate_id | Lowercase UUID strings binding project, logical unit and candidate |
| attempt | Nonnegative integer generation revision. A repair gets a fresh identity |
| original_source_hash, artifact_hash | Lowercase SHA-256 of the canonical original and files maps respectively |
| contract_hash | Same digest of the two-item array `[interface,test_fixtures]` |
| target_language, target_version | original, rust, blood or rattle and requested source dialect or target release. Record actual compiler version separately |
| verification_scope | module for module/interface checks or whole_project for a complete assembled application |
| interface | Source interface description and input/output constraints from the analyzer |
| test_fixtures | Trusted suite references, e.g. `module:<module_id>`. Resolve inside the service against reviewed fixtures. Never run test commands supplied by generated code |
| requested_checks | compilation, behavior, performance, interface, integration, safety and additionally formal_verification for Rattle |
| resource_limits | Maximum timeout_seconds, memory_mb and cpus. Default request uses 120 seconds, 512 MiB and one CPU. Enforce stricter provider limits when needed |
| benchmark | samples, warmup and include_boundary. Default request uses 30 samples after three warmups. Include startup, serialization and process or language transitions in measured runtime |

Canonicalization uses the following Python expression. Hash parsed data, preserving line endings and Unicode exactly.

```python
hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")).hexdigest()
```

Always recompute all three hashes before testing. No fixtures available means unavailable evidence. Prepare the same independent inputs, expected results, tolerances and policies for baseline and candidates. The AI cannot supply these. Do not accept a candidate's proposed specification or assumptions as authoritative. Compare against independently approved properties and reject scope changes before proof checking.

## Result fields

See [response schema](../contracts/verification-response.schema.json) and [simulated response](../contracts/examples/verification-response.json). **SIMULATED EVIDENCE — NOT A VERIFIED MIGRATION**. The example numbers exercise the protocol only. Never relabel this fixture as real evidence.

Echo every field from schema_version through verification_scope in the identity table, including all three hashes. The client rejects mismatches, stale attempts, unexpected keys and invalid values. Only the trusted HTTP service can supply `evidence_source=real`. The development provider emits `simulated`, and `client` is reserved for local transport failure records.

| Result field | Contract |
| --- | --- |
| status | completed, unavailable, timeout, unsupported or error. A completed job may have failed tests |
| compilation | status, optional positive duration_ms, diagnostics array and optional error_code of SYNTAX_ERROR, TYPE_ERROR, INTERFACE_MISMATCH, UNSUPPORTED_FEATURE or COMPILATION_FAILED |
| behavior | status, total, passed, failed and skipped. Counts sum to total. Passing requires positive total and every test passed |
| interface_status, integration_status | Separate checks for contract compatibility and exercising module boundaries with the harness or caller |
| performance | Optional. Positive median_runtime_ms, p95_runtime_ms at least median, peak_memory_bytes as integer, sample_count as integer and uncertainty_fraction in [0,1] for the median. Report measured boundary_overhead_ms between 0 and median. Use the same uncertainty estimator and confidence level for all implementations |
| formal_verification | status, properties array of approved property IDs, assumptions array and optional coverage fraction of approved scope. Passed requires properties and positive coverage. No proof beyond those properties is implied |
| safety | status, findings array of unresolved issues and optional coverage fraction of the agreed safety checklist. No language-name bonuses |
| environment | Required to compare. Actual toolchain_version, stable hardware_id, configuration_hash of common harness and benchmark conditions, fixture_hash of the actual frozen suite. Both hashes are lowercase SHA-256. Record language-specific compiler versions separately from the common configuration hash |
| maintenance | Optional. Nonnegative extra_toolchains, extra_dependencies, extra_build_steps compared with the current build, plus reviewed_pass_fraction from a common maintenance rubric including these counts |

Check statuses use `passed`, `failed`, `partial`, `not_requested`, `not_evaluated`, `unsupported`, `unavailable`, `timeout` or `error`. Report missing infrastructure explicitly. Failed behavior or integration maps to BEHAVIOR_MISMATCH, failed compatibility to INTERFACE_MISMATCH and failed proof to PROOF_FAILED. Timeout, unavailable tools and environment errors do not justify asking the generator for a repair.

Whole-project acceptance requires a separate whole_project request tied to the exact assembled files and a whole-project test suite. Passing a module harness alone cannot establish integration of the application. The automatic MVP workflow sends module requests. Whole-project acceptance remains an integration milestone.

## Run the contracts

From the repository root, run `make setup` and `make test-contracts`. The live test is skipped by default. To exercise your HTTP service explicitly, run the following with its token in the process environment.

```sh
cd backend
POLYMORPH_CONTRACT_URL=http://127.0.0.1:9000 .venv/bin/pytest -q tests/test_contracts.py -k live_contract
```

The live probe checks health, Rust capability, a small synthetic addition function, matching identities and duplicate submission. It requires a completed response. Map the add interface to a trusted fixture for this test. Actual compiler, runtime isolation and benchmark quality require independent validation.

## Optional scalar boundary

An exported boundary.json describes independent named int arguments and one int result. For add the request is `{"version":"1.0","left":2,"right":3}` and response `{"version":"1.0","result":5}`. Use one UTF-8 JSON object per line. The pure helpers in backend/src/polymorph/boundary.py validate and order values without invoking code. Confirm signed 32-bit int representation on both sides and enforce the example's narrower input domain before evaluation. Your isolated harness supplies the language wrapper. No boundary is proposed for unsupported signatures.
