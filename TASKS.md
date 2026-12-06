# Tasks

- [x] Verify the R1 baseline by running `python -m pytest -q` from `src`. Completion requires a passing test suite.
- [x] Clean the Supervisor repository, archive historical evidence, and ignore generated artifacts.

## R2 — Idempotency & Cancellation Recovery

The PO approved R2.1–R2.6 on `agent/supervisor` under the exception recorded in `src/DECISIONS.md`.

- [x] R2.1 — Add the persistent request registry and SQLite migration. Upgrade a valid R1 database without changing existing rounds. Enforce unique request identity, legal state transitions, and atomic linkage to at most one finalized round. Test fresh initialization, migration, and rollback on interruption.
- [x] R2.2 — Add the authenticated MCP v2 endpoint while preserving the MCP v1 contract. Matching request IDs and payload fingerprints replay the stored verdict. Reusing an ID with a different fingerprint returns a conflict. Retain replay results for at least 90 days and tombstones for the workflow lifetime.
- [x] R2.3 — Add the persistent execution queue. Concurrent workers must claim work atomically. A stale owner must be unable to mutate execution state or finalize after its fencing token is superseded.
- [ ] R2.4 — Separate the MCP waiter from execution and reconcile outstanding requests at startup. A disconnect must leave durable state available for replay or reconciliation. Recover automatically at most once, only when execution state and current authorization are verified. Preserve STOP priority and test ambiguous outcomes, including Windows descendant cleanup.
- [ ] R2.5 — Add a durable notification outbox. Commit the notification intent atomically with the verdict and use a stable delivery ID. For receivers without deduplication, dispatch at most once and retain ambiguous outcomes for reconciliation.
- [ ] R2.6 — Test v1 compatibility and the v2 lifecycle end to end. Inject failures around claim, finalization, cancellation, restart, and delivery. Assert that replay returns the committed verdict and each request finalizes at most one round.
