# Supervisor development

The PO approves the scope once. Supervisor MCP coordinates and verifies work within that scope. The agent implements tasks, fixes failures, runs tests, commits, pushes, and reports the pushed SHA to Supervisor. Follow valid in-scope follow-up instructions without asking the PO to approve each task or routine technical decision.

Consult the PO for work outside the approved scope, undecided product behavior, or blockers that cannot be resolved independently. Preserve hard rules, authentication and security boundaries, and execution permissions. If MCP times out, disconnects, or cancels a report, reconcile the report and its commit before retrying or starting another task.

The PO approved R2–R6 with the current Supervisor MCP. Continue across approved phases once each phase meets its acceptance criteria. Keep sample-pilot resume work in its own repository and use an isolated candidate runtime for MCP v2 acceptance. See [Decisions](src/backend/DECISIONS.md).

## Supervisor MCP connection

Check that the trusted Codex workspace can list the Supervisor v2 tools before starting the managed workflow. Use the project's agent credential and the approved endpoint for the intended environment. If the workspace cannot connect, record the endpoint or authentication failure in the task status. Use the existing [MCP setup and review submission instructions](deploy/github-review.md).

For a workflow that exposes `submit_for_review`, push the task branch and submit the full SHA once. Track the request with `get_review_submission_status` and use the returned PR and review marker. A new SHA or a changed task or release-branch revision needs a new request ID.

## Incremental delivery and acceptance

Split work into small parts with clear acceptance criteria, so each part can be verified and accepted independently wherever dependencies allow. Record the verification result and move each passing part through its required acceptance steps as soon as it is ready.

Track failed or blocked parts separately with the remaining check or blocker. Continue accepting independent parts that pass. Apply the existing review, QA, and deployment gates to each part as required.

## Decision review

Treat a proposed change or workflow as a decision to evaluate. Before endorsing it, check the intended outcome, the assumptions it depends on, and how it fits the current implementation, approved decisions, and team responsibilities. Distinguish verified facts from assumptions. Check the relevant code, configuration, tests, or operational evidence when the recommendation depends on them.

For decisions that materially affect workflow, architecture, security, deployment, or acceptance, examine the strongest case against the proposal. Identify plausible failure modes, how they could affect downstream steps, and what evidence or safeguards would address them. Raise disagreements plainly and explain their consequences. If the proposal is sound, explain which evidence and trade-offs support it.

Compare viable options against the same criteria, including keeping the current approach when it meets the goal. Recommend one option, explain why it is preferable, and state what uncertainty could change the recommendation. Keep the analysis proportionate to the decision. Routine, reversible work can proceed within the approved scope. If a material concern remains after the PO has decided, record it and proceed within the approved scope unless it conflicts with a hard rule or leaves a concrete blocker.

## Architecture: modular monolith (in migration)

Status: `src/backend` is the Python import root for backend modules. Some modules still use flat top-level imports. It is migrated incrementally, never big-bang. Plan and baselines live in `docs/refactor/`. `docs/refactor/module-map.toml` is the single source of truth for which file belongs to which module. Treat it as the working target until the PO confirms it in [Decisions](src/backend/DECISIONS.md).

Layers, lowest first: `platform`, `policy`, `access`, `project`, `verification`, `workflow`, `onboarding`, `bootstrap`. A module may import only modules below it. Exceptions:

- MCP v1 is retired. The API and worker use PostgreSQL. Keep SQLite support confined to offline migration and historical recovery per [Managed-only runtime](src/backend/DECISIONS.md#managed-only-runtime-2026-12-12).
- `ops` may import only `platform` and `policy` from other backend modules.
- `reviewer` is a separate process. It imports nothing from the backend; the contract is the JSON schema.

Rules:

- `policy` is pure: stdlib only, no file, process, DB or network access. Types that policy needs (for example `VerifyResult`) live in `policy`; `verification` returns them, never the reverse.
- Cross-module access goes through the other module's public names only. No private names (for example `rules._HALT`) and no reading or writing another module's tables.
- Six existing atomic statements use [Project-owned SQL](src/backend/DECISIONS.md#project-sql-ownership) to read or lock Project rows. The calling module owns the statement and transaction. Review additions with the PO.
- Only `bootstrap` reads environment, wires dependencies and builds adapters. Optional capabilities are assembled there.
- Inside a migrated module use `domain / application / infrastructure / interface`. Move existing SQL as is into `infrastructure`; do not introduce repository ports or a Unit of Work unless the task says so.
- One term per concept. "Review" has three meanings: use `onboarding proof`, `runtime advisory`, `change review`. `register` exists on `ManagedReportStorage`, `PreflightQueue` and `ProjectRegistry` and means three different things.

Do not unify (each pair or group looks like a duplicate but behaves differently; a test proving the difference and a PO decision come first):

- Project registration: Admin route in `management.py` vs `ProjectRegistry.register`. The route adds setup and audit.
- STOP/resume: Admin route vs `ManagedReportStorage.set_stop`.
- Coverage after a hard verdict: legacy vs managed.
- Subprocess environment builders: `isolated_executor.explicit_environment` (allowlist), `reviewer_worker.sanitized_codex_env` (denylist), `credential_vault.git_env`, `isolated_executor.fetch_environment`.
- Secret filters: `llm.mask`, `credential_vault.redact`, `history.safe_history`.
- Task models: `rules.Task` vs `task_manifest.WorkflowTask`.
- Verifier construction sites (`Engine`, `build_managed_router`, `portal_verifier`, `Verifier.for_preflight`) until a parameter-equivalence test exists.
- Review quota: callers of `ProjectBudget.reserve_in_transaction` pass their own limit.

Safe-edit rules:

- Never delete code as "unused" based on text search. Methods are passed by reference (for example `asyncio.to_thread(self._store.register)`). Use AST-based reference search and tests.
- Files located relative to the module (`Path(__file__)`): SQLite and PostgreSQL migrations, `prompts/`, `reviewer/`, `windows_job.py`, `pytest_report_plugin.py`. Never move a module without its resources, and add a test that the resolved path exists.
- Local (in-function) imports count. The architecture gate must scan every scope.

## Refactor workflow

- One slice per task (one module or one coupling knot). State the plan in the report before editing.
- Keep move commits separate from behavior-change commits. A move commit changes no logic. If code lacks tests, add characterization tests in their own commit first.
- Preserve transaction boundaries, lock order, owner/fence checks, STOP generation, revision checks, replay and evidence invalidation. If a task seems to require changing any of them, stop, record the reason, and consult the PO.
- Never weaken a guardrail to get a task passing: do not loosen layers or move files between modules in `module-map.toml` to hide a violation (adding a file you create or relocating one as the task states is fine), and do not add entries to the architecture baseline; do not edit import-linter contracts, ruff or mypy config, and do not add `skip`, `xfail`, `noqa`, `type: ignore` or ignore rules. Tightening is fine. Loosening is a PO decision.
- Known failing tests are listed in `docs/refactor/baseline.md`. Done means no new failures against that baseline. Never hide or edit those tests to make them pass.
- Every temporary compatibility shim gets an entry in `docs/refactor/shims.md` with its removal condition.
- Module-specific rules go in `modules/<name>/AGENTS.md`. Keep this file short.

## Orchestration

The main agent is always the orchestrator. It plans the slice, delegates, integrates, runs the gates itself, commits, pushes and reports the SHA to Supervisor. Subagents never commit, push or report to Supervisor.

Delegate by default for refactor slices. Roles:

- **Explorer** (read-only): maps files, symbols, callers and resources; reports facts with file:line.
- **Test-writer**: adds characterization tests only, in its own commit, before any move.
- **Implementer**: performs one slice and owns an explicit list of files. Move commits contain no logic change.
- **Reviewer** (independent): receives the diff and this file, not the implementer's reasoning. Checks that move commits changed no logic, no invariant listed above was touched, no guardrail or baseline was loosened, nothing was deleted on text-search evidence, and the do-not-unify list was respected. Reports PASS or FAIL with file:line.

Rules:

- One writer per file at any time. Run subagents in parallel only when their file sets are disjoint and none depends on another's output. Explorers and the Reviewer can always run in parallel with each other.
- Give each subagent the task, its role, its file ownership, the constraints in this file and the required output format. Do not hand over conclusions from other subagents to the Reviewer.
- The orchestrator does not trust reports. It runs the architecture gate and the test suite itself and inspects the diff before committing.
- A slice that needs no more than one small file edit may be done directly. Record that in the report.
- If subagents cannot be started, state it at the top of the report and run the roles one after another, with the Reviewer pass starting from a fresh read of the diff.
- Every report ends with a delegation log: role, files owned, result, and what the orchestrator verified itself. A report without it is incomplete.

## Definition of done for a refactor slice

1. The architecture gate (`tests/architecture/test_architecture.py`; later `make check`) reports no new violation, and the full test suite shows no new failure against `docs/refactor/baseline.md`.
2. The Reviewer returned PASS and the orchestrator verified the gates itself. The report lists files moved, commands run with results, invariants touched (none, or which), and open uncertainties.
3. Then commit, push, and report the pushed SHA to Supervisor as usual.
