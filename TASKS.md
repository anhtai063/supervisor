# Tasks

## Multi-project platform roadmap

Owners below are implementation roles. The Main Agent coordinates delivery and QA and Security review acceptance evidence independently.

- [x] MP-00 — Audit source, decide transition boundaries, document requirements, ADRs and delivery dependencies. Owner: Architect. Dependencies: R7.8. Audit complete. See Architecture Baseline and Decisions.
- [x] MP-11 — PostgreSQL project and workflow registry. Repeat the migration safely and prove project ownership in a real database. Owner: Database. Dependencies: MP-00. PASS on disposable PostgreSQL 16. Integration test covers repeated migration, scoped tokens, revocation, duplicate keys and registration rollback.
- [x] MP-12 — Project-scoped principals and managed v2 reporting on the shared endpoint. Prove two concurrent projects, foreign access rejection, independent replay, fencing, STOP, manifests, budgets and legacy parity. Owner: Backend. Dependencies: MP-11.
  Accepted on isolated Linux with PostgreSQL 16. Real MCP, Git verifier and one Reviewer Worker prove concurrent routing, per-project environment, snapshots, verdict persistence, cross-project denial, independent replay and workflow-local STOP during verification and review. PostgreSQL and R7 regression tests cover fencing, restart, manifest coverage, budget accounting, and legacy parity. POSIX shutdown and real cgroup v2 memory and pids checks also passed.
- [x] MP-13 — Bind verifier and reviewer to approved project context. Prove branch and profile identity, isolated execution and advisory-only review. Owner: DevOps and Backend. Dependencies: MP-12.
  Accepted on isolated Linux with PostgreSQL 16. Real Git rejects mismatched origins and commits outside the approved branch before executing commands. Strict verifier profiles enforce scoped read-only inputs, a private network, exported source, and separate project environments. Linux namespace and cgroup v2 checks proved cleanup and resource limits. A single Reviewer Worker reviewed both project snapshots over MCP, and MCP rejected a reviewer request to set the final verdict.
- [x] MP-20 — Authenticated Management API, project UI and audit. Create and manage a project in-browser through one Starlette listener. Owner: Backend and Frontend. Dependencies: MP-12.
  Accepted in Chrome over HTTPS through one Supervisor Starlette listener with disposable PostgreSQL 16. The portal and API share the listener with MCP. Verified sign-in and sign-out, administrator and viewer roles, account lifecycle and session revocation, project registration, workflow STOP and resume, credential issue and revocation, encrypted Git credential rotation, cross-project denial, and attributed audit. API and R7 regression passed.
- [x] MP-30 — Persistent sequential wizard, clone and discovery jobs. Prove API gating, retry, restart resume, duplicate prevention, invalidation and logs. Owner: Backend and Frontend. Dependencies: MP-20.
  Accepted on isolated PostgreSQL 16 with Chrome, a real setup worker and an authenticated HTTPS Git fixture. Verified sequential API and browser gating, scoped vault access, clone, discovery, retry, queued work after restart, duplicate prevention, revision fencing, invalidation, cancellation, bounded execution and redacted job history.
- [x] MP-40 — Environment profiles, catalog installs and dependent services. Prove website installation and reuse of a compatible installed tool. Owner: DevOps. Dependencies: MP-30.
  Accepted in Chrome through the real setup worker and isolated PostgreSQL 16. Verified per-project profiles, discovery gating, checksum-pinned Node.js installation, compatible Git host and Node.js cache reuse, PostgreSQL protocol verification, persisted evidence, and downstream invalidation.
- [x] MP-50 — Agent configuration, manifest, verification, reviewer and activation. Activate a real project securely through the portal with the shared MCP endpoint. Owner: Backend and Frontend. Dependencies: MP-13, MP-40.
  Accepted in Chrome with isolated PostgreSQL, a private HTTPS Git fixture, actual scoped verification, and a Reviewer Worker on the shared MCP listener. Verified agent credential binding, manifest approval, failed-test gating, passed build and test on the approved commit, advisory proof, denied foreign access, portal activation, and a subsequent manifest-bound MCP report without operator workflow JSON.
- [x] MP-60 — Rehearse mapping, integrity, idempotency and concurrency on isolated copies. Production cutover and SQLite removal require PO authorization. Owner: Database. Dependencies: MP-50.
  Rehearsed all 15 R7 tables on isolated PostgreSQL 16. Verified row parity, concurrent replay, conflict rejection, transactional rollback, corruption detection and a validated SQLite restore.
- [x] MP-70 — Real Supervisor and AI Learning Companion repositories run concurrently on one runtime/listener with correct verification and review, scoped auth, wizard gating and environment reuse. Validate legacy continuity and migration integrity. Owner: QA and Security. Dependencies: MP-50, isolated MP-60 rehearsal.
  Accepted pinned Supervisor and AI Learning Companion snapshots through one PostgreSQL-backed MCP listener and one Reviewer Worker. Verified legacy SQLite continuity, scoped credentials, replay, environment reuse and migration restore. Chrome verified wizard gating and project-scoped STOP against PostgreSQL. Linux regression passed; all five Windows Git fixture failures passed on rerun.

- [x] Verify the R1 baseline by running `python -m pytest -q` from `src`. Completion requires a passing test suite.
- [x] Clean the Supervisor repository, archive historical evidence, and ignore generated artifacts.

## R2 — Idempotency & Cancellation Recovery

The PO approved R2.1–R2.6 on `agent/supervisor` under the exception recorded in `src/backend/DECISIONS.md`.

- [x] R2.1 — Add the persistent request registry and SQLite migration. Upgrade a valid R1 database without changing existing rounds. Enforce unique request identity, legal state transitions, and atomic linkage to at most one finalized round. Test fresh initialization, migration, and rollback on interruption.
- [x] R2.2 — Add the authenticated MCP v2 endpoint while preserving the MCP v1 contract. Matching request IDs and payload fingerprints replay the stored verdict. Reusing an ID with a different fingerprint returns a conflict. Retain replay results for at least 90 days and tombstones for the workflow lifetime.
- [x] R2.3 — Add the persistent execution queue. Concurrent workers must claim work atomically. A stale owner must be unable to mutate execution state or finalize after its fencing token is superseded.
- [x] R2.4 — Separate the MCP waiter from execution and reconcile outstanding requests at startup. A disconnect must leave durable state available for replay or reconciliation. Recover automatically at most once, only when execution state and current authorization are verified. Preserve STOP priority and test ambiguous outcomes, including Windows descendant cleanup.
- [x] R2.5 — Add a durable notification outbox. Commit the notification intent atomically with the verdict and use a stable delivery ID. For receivers without deduplication, dispatch at most once and retain ambiguous outcomes for reconciliation.
- [x] R2.6 — Test v1 compatibility and the v2 lifecycle end to end. Inject failures around claim, finalization, cancellation, restart, and delivery. Assert that replay returns the committed verdict and each request finalizes at most one round.

## R3 — Task Coverage & Completion

- [x] R3.1 — Persist approved manifest revisions within their workflow. Validate stable task IDs, individual task revisions, required scope, and immutable baseline identity. Reject duplicate IDs and conflicting revision reuse.
- [x] R3.2 — Bind an MCP v2 task report to a full commit SHA, an approved manifest revision, and one direct completion marker. Verify immutable Git blobs and linear ancestry before accepting the link.
- [x] R3.3 — Persist direct PASS evidence scoped to workflow, manifest and task revision, commit, and verification profile in the same transaction as the round and replay verdict. Never accept client test output as evidence.
- [x] R3.4 — Gate completion before LLM refinement. Return done only when each required task has applicable evidence on the candidate lineage, including evidence finalized in the current round. Report missing task IDs and preserve STOP and round limits.
- [x] R3.5 — Keep the MCP v1 contract and legacy coverage unknown. Compare outcomes in observe mode and apply enforcement only to v2 on an explicitly configured, approved workflow.
- [x] R3.6 — Exercise MCP and Git end to end with skipped tasks, inherited markers, missing evidence, wrong revision/SHA/profile, duplicate requests, and premature completion. Verify that a direct report fills the correct coverage gap.

## R4 — LLM Observability & Prompt Optimization

- [x] R4.1 — Persist an attempt before each LLM POST and atomically enforce the UTC budget. Track dispatch, outcomes, retry linkage, usage and late/unknown results without storing prompt or response text. Reconcile interrupted attempts without blind retries.
- [x] R4.2 — Align prompt and Safety Validation. Preserve every existing rejection and hard-rule priority. Keep retry limited to invalid format/schema and record allowlisted rejection categories and versions.
- [x] R4.3 — Verify budget and attempt reconciliation, sentinel redaction and safety parity. Measure eligible and attempted fallback rates, retry yield, and unknown charges on an isolated canary.

## R5 — Agent Resume & Request Reconciliation

- [x] R5.1 — Expose authenticated, read-only MCP v2 report status with durable state, historical result, and current STOP state. Verify request scope and that polling cannot create a round.
- [x] R5.2 — In sample-pilot, persist request identity and report payload before sending. Reconcile on resume, reuse the original ID only for an authorized exact submit, and honor STOP before acting on any verdict. Implemented on `agent/work` at `b0ed5bb0a96d9e3a9de2031524f83afb816781e3`.

## R6 — End-to-End Acceptance

- [x] R6.1 — Run a dedicated acceptance environment with the candidate Supervisor and sample-pilot. Verify R1 persistence/restore, R2 v2 replay and cancellation, R3 coverage, R4 accounting, and R5 interruption/resume. Use real candidate MCP v2 calls and actual test results independently of the coordinating runtime.

## R7 — Hybrid Decision Engine & AI PO Delegation

- [x] R7.0 — Verify the local MCP communication bridge with isolated synthetic data. Live ChatGPT tunnel, event subscriptions, workspace triggers, and ChatGPT-to-Codex execution remain unverified.
- [x] R7.1 — Define and integrate the provider contract. Keep the existing internal LLM behavior and Supervisor-owned verification, policy and accounting.
- [x] R7.2 — Validate mode selection and route to one configured provider at a time. Preserve hard-rule behavior if that provider cannot decide.
- [x] R7.3 — Persist pending decisions, result correlation, idempotency and restart reconciliation. Expired or ambiguous work must not trigger a new provider call.
- [x] R7.4 — Connect the explicitly configured API provider with bounded requests, allowlisted response data, and existing budget accounting.
- [x] R7.5 — Expose scoped pending-decision and submission tools on the existing Supervisor MCP. Verify authentication, status, conflicting submissions and Codex-side receipt.
- [x] R7.6 — Bind each request to immutable verified context and the approved project scope. Disclose only allowlisted fields to delegates.
- [x] R7.7 — Apply the approved delegation policy and escalate reserved Human PO decisions without letting providers change permissions, hard rules or scope.
- [x] R7.8 — Isolated end-to-end acceptance passed for all three modes and the existing workflow. The acceptance used an HTTP provider fixture and an independent MCP test client. Live ChatGPT integration remains unverified under DEC-R7-008.
