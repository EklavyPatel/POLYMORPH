# Offline demonstration

Run `make setup` and `make demo` from the root. No login, verifier, network listener, compiler or API key is needed. The command makes a temporary SQLite database and drives HTTP endpoints in process.

The demo uploads [arithmetic](../examples/trusted-c-projects/arithmetic), finds add, square and sum_of_squares, then selects add for Rust. It requests a simulated improvement, checks that the original stays selected, validates the preview ZIP, replays progress and rolls back. See [the generated report](../contracts/examples/report.json). The demo discards its workspace when it exits.

For interactive exploration use the root README commands. Upload a ZIP with the example files at the archive root. CSV demonstrates a cycle, reporting and multiple translation units. Inventory contains small business rules. A project must explicitly permit AI processing even in demo mode.

Choose one MOCK_SCENARIO in .env and restart. Options are success, compilation_failure, behavior_mismatch, missing_compiler, timeout, regression, improved, proof_failed, proof_passed, missing_measurements, stale, unsupported and unavailable. Both providers must be mock and DEMO_MODE true. Mock generation translates only a narrow binary integer expression. Other files can be non-code simulation text. No program runs.
