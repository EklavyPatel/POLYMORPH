# Private AI integration

## Opt in locally

Use one private Ubuntu worker under your own login. Never expose the subscription through a proxy, public listener, shared workstation service or port forward. The application requires development mode, loopback binding, an explicit switch and a project authorized for AI. Keep Codex disabled elsewhere. Treat source excerpts and diagnostics sent to Codex as disclosure to a remote service. Check your organization’s data policy first.

From the repository root after `make setup`, check authentication without generating anything.

```bash
codex --version
codex login status
export APP_ENV=development APP_HOST=127.0.0.1 ENABLE_CODEX_PROVIDER=true
export PYTHONPATH=backend/src
backend/.venv/bin/python -m polymorph.ai --health
```

The health probe accepts ChatGPT login only. It uses the CLI's own status command, never reads its credential files, and reports availability without raw output. A missing executable, authentication problem or timeout means unavailable. Check `CODEX_BINARY` and your existing CLI login. No automatic login or API key fallback occurs. Health alone cannot establish generation access or available quota.

Optional real smoke test, only after explicit operator approval, outside another Codex run. This sends one fixed C identity function to the account’s provider and can consume subscription usage. It prints validation status and available usage metadata, then discards the candidate. It performs no compilation.

```bash
PYTHONPATH=backend/src ENABLE_CODEX_PROVIDER=true APP_ENV=development APP_HOST=127.0.0.1 \
  backend/.venv/bin/python -m polymorph.ai --generate
```

To run the backend privately with the real providers, configure the trusted testing service first as described in [Testing integration](TESTING_INTEGRATION.md). From a shell with the same exported settings run

```bash
export AI_PROVIDER=codex DEMO_MODE=false VERIFICATION_PROVIDER=http
export VERIFICATION_BASE_URL=http://127.0.0.1:9000
make dev
```

Use a trusted HTTPS endpoint and a securely supplied verification token across machines. Never send subscription credentials to the verifier. Leave `CODEX_MODEL` unset for the CLI's default, or choose an available model explicitly. Pin model identity before sharing results across revisions. Disable the provider again by unsetting the switches and restarting with your usual development configuration.

## Execution boundary

Tested CLI discovery on 0.180.0. Check `codex exec --help` and `codex features list` when upgrading. The adapter launches the executable directly with fixed arguments, an allowlisted environment and a fresh private temporary working directory containing the target schema. The prompt arrives over stdin. Uploaded repositories supply no hooks, config, executable arguments, agent rules or files in that directory. The command requests read-only sandboxing, ephemeral storage, no user config, no web search, no memory reads and no subagents. It disables shell, unified execution, apps, hooks, plugins and several other integrations. Read-only controls do not guarantee complete host isolation. Use a dedicated private OS account with minimal access for sensitive projects.

Only the selected function, its identifier, name, declarations and interface go into generation. Correction additionally includes the prior candidate and at most 4,096 diagnostic characters. JSON context above 128 KiB is refused. The CLI has a bounded timeout and a separate process group for cancellation. Each log stream is capped at 1 MiB. Only numeric token usage from a completed turn is retained by the adapter. Empty metadata means unknown usage. Errors expose fixed codes. A rate-limit response does not switch providers.

The application validates structured output against [the candidate schema](../contracts/migration-candidate.schema.json), module identity and the exact target path set. Files have a 64 KiB limit each. Real generation rejects interface metadata changes, additional named functions, declared dependencies and several unsafe constructs. This is a conservative lexical screen. It can reject comments and cannot prove implementation safety or semantic equivalence. Always isolate generated code in the external verifier. Never run it on the backend.

## Adapter references for prompt 1.0.0

Reviewed on 2026-12-30. The prompts and metadata live together in `ai_targets.py`. Bump PROMPT_VERSION for changes that affect generation or acceptance.

- **Rust** uses edition 2024 and a single safe library function in `src/lib.rs`. Edition is separate from the verifier’s actual compiler release. Ownership, bounded arithmetic and explicit error handling should respect the C contract. See [The Rust Programming Language](https://doc.rust-lang.org/book/) and [Rust releases](https://doc.rust-lang.org/releases.html).
- **Blood, experimental** targets Anomaly’s [v0.0.27 release](https://github.com/anomalyco/blood/releases/tag/v0.0.27) and [documented examples](https://github.com/anomalyco/blood#examples). Use only a pure numeric function in `main.blood`. Services and effects such as file access through a declared service requirement are outside this subset. The testing service must supply compatible packaging and toolchain. No speed or safety advantage is assumed.
- **Rattle, experimental** follows Anthropic’s [research preview](https://github.com/anthropics/rattle) and [guide](https://github.com/anthropics/rattle/blob/main/rattle/docs/GUIDE.md). There was no [published release](https://github.com/anthropics/rattle/releases) at review. The verifier should identify its exact revision. Upstream warns about known holes and untrusted input. Restrict demonstrations to trusted examples and obtain independent review of generated material before any toolchain use. Separate the implementation and inline contracts in `src/lib.rt`, specification in `specs/Lib.antt`, proposed proof in `proofs/Lib.antt`, assumptions in `assumptions.txt` and coverage in `scope.txt`. Repair freezes all files except the proposed proof. Changes to protected material require separate review. The verifier must bind any result to the externally approved specification and check for skipped proof obligations. Generating a proof establishes nothing by itself. Any later result applies only within its stated assumptions and scope.

Mock generation can render a narrow two-argument integer Rust expression. Other artifacts may contain only simulation text. Never compile mock artifacts or treat them as evidence. Run `backend/.venv/bin/python -m pytest backend/tests/test_ai.py` for validation, cancellation and fake CLI tests. No automated test invokes real generation.

## Use the backend with a real verifier

First read the data transfer rules in SECURITY.md. Start your teammate's trusted private verifier separately. From the repository root run the following in a private terminal.

```sh
make codex-health
APP_ENV=development APP_HOST=127.0.0.1 AI_PROVIDER=codex ENABLE_CODEX_PROVIDER=true DEMO_MODE=false VERIFICATION_PROVIDER=http VERIFICATION_BASE_URL=http://127.0.0.1:9000 make dev
```

Use a trusted HTTPS origin instead of the loopback example for another machine. Set VERIFICATION_TOKEN privately if needed. Optionally set CODEX_MODEL to a supported model identifier for generation caching. Create a consented project and approve the current plan for this provider configuration. Changing providers requires a fresh approval. A failed baseline stops generation for that module. The separate `make codex-smoke` target intentionally consumes a real generation and should only run manually outside an active Codex implementation session.
