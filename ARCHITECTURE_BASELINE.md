# Supervisor — Architecture Baseline

**Approved · PO-01 đến PO-08 và Architecture Review**

R1 bắt đầu từ commit R0.1 `22412a9ce94ba53752bab913985efe8134f919c9`. Suite Windows sau commit đạt 164/164 test trong 148,10 giây. Tài liệu [thiết kế](RELIABILITY_REMEDIATION_DESIGN.md) giữ dấu vết đề xuất ban đầu. Các quyết định dưới đây áp dụng cho triển khai.

| Quyết định | Baseline đã duyệt |
|---|---|
| PO-01 | SQLite trên đĩa cục bộ, rollback journal, synchronous FULL, khóa ngoại bật, bounded busy timeout, một service owner. R1 có một workflow MCP v1 và một repo theo cấu hình. |
| PO-02 | Chặn cutover nếu legacy không nhất quán. Backup hằng ngày, retention 30 ngày, RPO ≤ 24 giờ khi mất đĩa, RTO ≤ 30 phút. Crash thông thường phải giữ verdict đã commit. |
| PO-03 | Giữ MCP v1 trong giai đoạn chuyển tiếp. Coverage enforcement yêu cầu v2. Replay retention tối thiểu 90 ngày và tombstone trong vòng đời workflow áp dụng khi R2 cung cấp replay. |
| PO-04 | Tối đa một lần automatic recovery khi xác minh quyền còn hiệu lực. Re-verify/reopen tuân thủ approval. STOP giữ ưu tiên. |
| PO-05 | Durable outbox. Với endpoint thiếu deduplication, dùng single dispatch. |
| PO-06 | Một task/commit, lịch sử tuyến tính, task ID ổn định và manifest đã duyệt. Coverage legacy để unknown. |
| PO-07 | Budget UTC, metadata theo allowlist, verdict nghiệp vụ lưu với chỉ thị mẫu, giữ Safety Validation. Raw prompt và raw response nằm ngoài dữ liệu lưu. Benchmark trước khi chốt KPI fallback. |
| PO-08 | Supervisor phụ trách R1–R4. sample-pilot phụ trách R5. PO nghiệm thu trước khi chuyển Wave. |

| Quyết định bổ sung | Baseline đã duyệt |
|---|---|
| DEC-R1-001/002 | Conservative Cutover Guard và remediation R1.1. Giữ schema v2, UTC guard và đối soát repeat counter. |
| DEC-R1-003 | Structured Diagnostic Boundary. MCP v1 giữ contract. Diagnostic từ Git, infrastructure và build/test chỉ xuất metadata và chỉ dẫn theo mẫu cố định. |
| DEC-R1-004 | Positive Backup Confirmation. Restore/retention yêu cầu receipt giao dịch gắn đúng identity, checksum, manifest digest, schema version và protocol. Backup cũ cần đối soát offline. |

| Điều kiện Architecture Review | Ràng buộc |
|---|---|
| ARCH-001 | Schema migration theo Wave. Schema R1 giới hạn ở repositories, workflows, sessions, rounds, legacy_imports, llm_budget_days và schema_migrations. |
| ARCH-002 | Approval là trust boundary độc lập với storage, MCP verdict và LLM. |
| ARCH-003 | External side effects có semantics phụ thuộc receiver. Hệ thống không cam kết exactly-once cho webhook. |
| ARCH-004 | Coverage chỉ đến từ bằng chứng trực tiếp gắn với immutable Git snapshot. |

## Rủi ro được PO chấp nhận chuyển tiếp

| ID | Điều kiện theo dõi |
|---|---|
| RISK-001 | Linux full regression chưa được kiểm chứng. Bắt buộc PASS trên Linux trước deployment. |
| RISK-002 | Fallback timeout Windows chưa chứng minh dọn toàn bộ descendant process. Đưa vào acceptance criteria của R2 Recovery. |
| RISK-003 | Hai deprecation warnings từ websockets/Uvicorn. Theo dõi ở maintenance backlog. |

## Roadmap R7

Sau R6, triển khai theo thứ tự abstraction → routing → queue → API provider → MCP provider → project context → delegation policy → acceptance. DEC-R7-001–008 xác định quyền của Supervisor và Human PO. Kiểm chứng trong môi trường cô lập, giữ runtime điều phối hiện tại.

[ADR](src/backend/DECISIONS.md) · [Runbook R1](src/backend/deploy/R1_STORAGE_RUNBOOK.md)
# Multi-project platform

## Product requirements

One Supervisor release and listener serve project-scoped MCP and an integrated administrative website. The minimum operator journey is sign in, register and clone a repository, review discovery, select or install tools, configure agents, execute required verification, configure the workflow and reviewer, then activate. The portal also covers Git connections, credentials, environments, policies, usage, audit and system settings. The administrator completes onboarding in the browser.

Projects own their Git repository and branch, workspace, environment, commands, timeout, workflow, manifest, agent and reviewer settings, credentials and budgets. Shared tool versions and caches are reused. Existing projects continue operating during registration. PostgreSQL is the final persistence target.

## Audit at R7.8

| Component | Existing contract and required change |
| --- | --- |
| `src/server.py`, `src/auth.py`, `src/config.py` | Starlette mounts two FastMCP applications with one Engine. Bearer authentication assigns a role, while repo and test command come from the process. Managed v2 calls need an authenticated project principal and a workflow resolved within that project. Preserve legacy credentials and wire shapes. |
| `src/engine.py`, `src/storage.py` | The Engine owns one verifier, lock, SQLite store and repo STOP path. Several reads and writes assume workflow 1. Reuse rule evaluation and state transitions through explicit scoped dependencies. Preserve atomic round, session, request result, fence, coverage, outbox and attempt updates and ambiguous-write reconciliation. |
| `src/task_manifest.py`, `src/rules.py` | Reuse approved manifest revisions, hard rules and coverage gates. Repository content remains untrusted. Bind evidence to project, workflow, immutable commit and verification profile revision. |
| `src/verifier.py`, `src/windows_job.py` | Reuse Git and process lifecycle logic where appropriate. A worktree and environment denylist cannot enforce project isolation. Require an isolated executor with scoped mounts, explicit environment, resource limits and descendant cleanup. Keep trusted credentialed fetching separate. Pin approved branch lineage and require executed tests. |
| `src/decision_provider.py`, `src/decision_context.py` | Reuse bounded provider modes and advisory authority. Authorize each review grant, bind its digest to workflow and immutable repository context, preserve submission idempotency and STOP. The external MCP contract is present. The worker implementation and live integration are absent from this checkout. |
| `src/tests`, `src/deploy` | R7 tests cover provider modes and legacy R2–R6 invariants. The service already uses one non-root systemd process. Service hardening alone does not isolate untrusted repository execution. |

## Persistence and application boundaries

SQLite owns the existing R7 workflow and all of its state until an authorized cutover. PostgreSQL owns managed project registration and the complete execution aggregates for managed workflows as they ship. Each operation commits to one authority. Avoid cross-store joins and duplicate writes. Use explicit legacy and managed adapters behind shared domain contracts. In PostgreSQL, include project ownership in foreign keys, fence workflow claims transactionally and key budget reservations by project and UTC day. Preserve raw-secret exclusions and retention semantics.

Resolve the server-side principal before selecting a project. Resolve the workflow within that project and pass immutable context into routing, verification and review. Isolate legacy bearer access. Use stateless managed MCP transport or principal-bound sessions, with denial tests for foreign project IDs, review grants, and replay lookups.

## Integrated web and setup

Mount the same-origin Management API and portal before the legacy root mount. Starlette serves Next.js static export at a dedicated prefix. Use fixed exported pages and client navigation with backend project lookup. Keep session cookies, authorization, CSRF controls and audit records in Python. Keep API responses and credentials out of build output. The release builds CSS through Next.js with Tailwind v4 PostCSS. CLI v4 can use the same Tailwind input for standalone work without a second release CSS pipeline. See [Next.js Static Export](https://nextjs.org/docs/app/guides/static-exports) and [Tailwind CSS with Next.js](https://tailwindcss.com/docs/installation/framework-guides/nextjs).

PostgreSQL owns setup state and jobs. Advance only from persisted acceptance evidence. Enforce one runnable attempt per step and configuration revision, fence retried work, invalidate dependent evidence after changes, and reconcile interrupted jobs on startup. Distinguish observed discovery from suggestions. Use a versioned installer catalog, prefer existing compatible versions, limit privilege and resources, and keep per-project service configuration separate. Return structured diagnostics and redact sensitive output before persisting it.

See [TASKS.md](TASKS.md) for delivery dependencies and [Decisions](src/backend/DECISIONS.md) for approved constraints.
