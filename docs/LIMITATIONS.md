# MVP boundaries

* Single-user and single-worker. Synchronous SQLite access, ZIP processing and report materialization can delay the event loop on large projects. Analysis runs off-thread. Cancelling analysis discards its result but a parser thread may finish its bounded work. No distributed queue or multi-process leases.
* Default limits are 20 MiB uploads, 100 MiB extracted, 1,000 entries, 16 path components, 2 MiB per source and 200-fold compression. The verifier's complete JSON upload is limited to 24 MiB, including a second copy of baseline files. Use small trusted examples.
* See [analysis constraints](ANALYSIS.md). Calls and global usage are approximations. Pointer-heavy code, shared state, cycles, ambiguous symbols, C++ and effects require review. Incremental comparisons are as reliable as the extracted graph. Generation can be reused, evidence is always requested again for a different job.
* Mock results have no predictive value. Real Codex generation and independent external verification require separate controlled runs. Blood and Rattle are experimental. Rattle proposals stop before real verification pending specification review.
* Assembly produces source and interface bundles. External linking, executable wrappers and whole-project testing are outstanding. No code path assigns INTEGRATION_VERIFIED. No formal result has been demonstrated.
* No multi-user security, deployment, compilation or automated cloud integrations. TCP serving could not be checked in the build sandbox. See [status](DEVELOPMENT_STATUS.md).
