# 05 — Tầng dữ liệu

## Tóm tắt

- [SỰ THẬT] Có hai authority đang được code hỗ trợ, SQLite legacy và PostgreSQL managed. Rehearsal copy có đường đi riêng.
- [SỰ THẬT] Inventory khai báo 15 bảng SQLite, 16 bảng PostgreSQL nghiệp vụ và 1 ledger migration PostgreSQL tạo bằng Python.
- [NHẬN ĐỊNH] Quyền ghi dàn qua route, registry, runtime stores và setup. Cần lập bản đồ invariant và transaction trước khi dời SQL hoặc chia ownership.

## Phát hiện

| ID | Loại | Mô tả | Bằng chứng file:dòng | Tự tin |
|---|---|---|---|---|
| DAT-001 | [SỰ THẬT] | Hai bộ migration riêng. SQLite mở DB URI và dùng transaction thủ công. PostgreSQL tải SQL theo phiên bản, cập nhật ledger dưới advisory transaction lock. | `src/storage.py:28`, `src/storage.py:92`, `src/storage.py:296`, `src/project_registry.py:35` | Cao |
| DAT-002 | [SỰ THẬT] | SQLite finalize nhóm session, round và cập nhật request trong transaction. Request queue claim/reconcile dùng `BEGIN IMMEDIATE`. | `src/storage.py:523`, `src/storage.py:570`, `src/storage.py:736` | Cao |
| DAT-003 | [SỰ THẬT] | PostgreSQL runtime giữ advisory lock trên connection autocommit. Claim khóa workflow và tăng round, còn ghi kết quả kiểm lại owner/fence/STOP generation theo transaction. | `src/managed_report_storage.py:53`, `src/managed_report_storage.py:121`, `src/managed_report_storage.py:201`, `src/managed_report_storage.py:305` | Cao |
| DAT-004 | [SỰ THẬT] | Route đăng ký project tự insert project/workflow và setup. `ProjectRegistry.register` cũng insert project/workflow trong một transaction. Hai caller dùng hợp đồng khác nhau về setup. | `src/management.py:447`, `src/project_registry.py:51` | Cao |
| DAT-005 | [SỰ THẬT] | Admin route và managed report store đều UPDATE `project_workflows` cho STOP. Store còn ghi session counters trên cùng bảng. | `src/management.py:428`, `src/managed_report_storage.py:104`, `src/managed_report_storage.py:147` | Cao |
| DAT-006 | [SỰ THẬT] | Setup state có nhiều writer. Setup Jobs cập nhật queue và bước sau fence theo revision. Portal đánh dấu bước proof, Setup State invalidate tăng revision. | `src/setup_jobs.py:91`, `src/setup_jobs.py:472`, `src/portal_activation.py:156`, `src/setup_state.py:25` | Cao |
| DAT-007 | [SỰ THẬT] | Worker claim `FOR UPDATE SKIP LOCKED`, commit trước command, poll cancellation với commit ngắn và lấy kết quả bằng điều kiện revision. | `src/setup_jobs.py:390`, `src/setup_jobs.py:400`, `src/setup_jobs.py:404`, `src/setup_jobs.py:478` | Cao |
| DAT-008 | [SỰ THẬT] | Setup claim join projects, environment profile và activation; preflight FK theo cặp project/workflow, managed report lookup join workflow để kiểm STOP. | `src/setup_jobs.py:390`, `src/postgres_migrations/019_preflight_runs.sql:16`, `src/managed_report_storage.py:219` | Cao |
| DAT-009 | [SỰ THẬT] | Audit admin được ghi từ management, accounts và credential vault. Accounts thu hồi management sessions khi đổi trạng thái/quyền; route còn tự quản lý vòng đời session. | `src/management.py:117`, `src/management.py:240`, `src/accounts.py:83`, `src/accounts.py:95`, `src/credential_vault.py:146` | Cao |
| DAT-010 | [SỰ THẬT] | Registry trả DTO từ tuple SQL (`ProjectRegistration(*row)`). Không thấy khai báo ORM trong dependencies hoặc mapping của các đường xem xét. SQL và chuyển trạng thái dùng trực tiếp driver. | `src/requirements.txt:1`, `src/project_registry.py:66`, `src/managed_report_storage.py:121`, `src/setup_jobs.py:478` | Cao |
| DAT-011 | [SỰ THẬT] | Rehearsal mở snapshot SQLite, copy sang schema PG riêng, restore về SQLite. Báo cáo không dùng đường này để suy ra ownership runtime. | `src/sqlite_pg_rehearsal.py:66`, `src/sqlite_pg_rehearsal.py:115`, `src/deploy/MP-60-rehearsal.md:1` | Cao |
| DAT-012 | [NHẬN ĐỊNH] | Rủi ro chính là tách module theo bảng trước khi xác định invariant và transaction. `project_workflows` chứa STOP/round counter và `project_setup_steps` nối worker với activation. Một writer mới dễ bỏ sót fencing/revision. | `src/management.py:428`, `src/managed_report_storage.py:121`, `src/setup_jobs.py:472`, `src/portal_activation.py:156` | Cao |
| DAT-013 | [SỰ THẬT] | Migration `003` đổi tên `project_agent_tokens` thành `project_tokens` rồi gắn role, nên inventory schema đích ghi một bảng. | `src/postgres_migrations/003_project_principals.sql:1` | Cao |

## Số liệu và mapping

R/W là từ khóa literal trong AST, bổ sung seed và ledger bằng đọc SQL. Các reader/writer là module trực tiếp trong `src/*.py`. Không dùng kết quả grep để kết luận trigger, view, trạng thái production hoặc thao tác SQL tạo động.

| Authority | Bảng | Migration hoặc model | Module truy cập trực tiếp đã thấy |
|---|---|---|---|
| SQLite | schema_migrations, repositories, workflows | `001_r1.sql:1,6,10,51` | storage R/W ledger; repository/workflow seed trong migration |
| SQLite | sessions, rounds | `001_r1.sql:16,27` | storage R/W; legacy_migration W khi import; llm_metrics và storage_admin R rounds |
| SQLite | legacy_imports | `001_r1.sql:40` | legacy_migration R/W; storage R |
| SQLite | llm_budget_days, llm_attempts | `001_r1.sql:47`, `008_llm_attempt_ledger.sql:1` | storage R/W; llm_metrics R |
| SQLite | requests, request_queue | `003_request_registry.sql:1`, `004_execution_queue.sql:1` | storage R/W |
| SQLite | notification_outbox | `005_notification_outbox.sql:1` | storage R/W |
| SQLite | task_manifests, manifest_tasks, coverage_evidence | `006_task_manifest.sql:1,10`, `007_coverage_evidence.sql:3` | storage R/W |
| SQLite | decision_queue | `009_decision_queue.sql:1`, `010_decision_context.sql:1` | storage R/W |
| PostgreSQL | supervisor_schema_migrations | `src/project_registry.py:35` | project_registry R/W |
| PostgreSQL | projects | `001_project_registry.sql:1` | project_registry, management R/W; vault, portal_activation, setup_jobs R |
| PostgreSQL | project_workflows, project_tokens | `001_project_registry.sql:10,16`, `003_project_principals.sql:1` | project_registry, management R/W; managed_report_storage R/W workflow; portal_activation/preflight_queue R |
| PostgreSQL | managed_report_requests, project_budget_days | `002_managed_report_requests.sql:1`, `005_project_budget.sql:1` | managed_report_storage R/W; project_budget UPSERT budget |
| PostgreSQL | management_sessions, management_audit | `008_management.sql:1,5` | management R/W; accounts W hai bảng; credential_vault W audit |
| PostgreSQL | project_setup_steps, setup_jobs | `009_setup.sql:1`, `011_setup_jobs.sql:3` | setup_jobs R/W hai bảng; setup_state và portal_activation R/W steps; portal_activation R jobs; management R steps |
| PostgreSQL | management_login_failures, management_accounts | `012_login_throttle.sql:2`, `013_accounts.sql:2` | management R/W failures, R accounts; accounts R/W accounts |
| PostgreSQL | git_credentials | `014_git_credentials.sql:4` | credential_vault R/W |
| PostgreSQL | project_environment_profiles | `017_environment_profiles.sql:1` | management R/W; setup_jobs R |
| PostgreSQL | portal_workflow_activation | `018_portal_activation.sql:1` | portal_activation R/W; setup_state và setup_jobs R |
| PostgreSQL | preflight_runs | `019_preflight_runs.sql:1` | preflight_queue R/W |
| PostgreSQL | project_release_branches | `020_project_release_branches.sql:1` | management R/W; project_registry R |

## Lệnh đã chạy

- `rg -n -i '^create (table|view)|^alter table' src/migrations src/postgres_migrations` → 15 CREATE SQLite, 16 CREATE PostgreSQL, đổi tên project_tokens ở 003. Hai bộ có 10 và 21 migration.
- `python -B -` qua venv → với từng `src/*.py`, `ast.walk(ast.parse(...))`, lọc `ast.Constant` dạng str, regex `\b(INSERT\s+(?:OR\s+\w+\s+)?INTO|UPDATE|DELETE\s+FROM|FROM|JOIN)\s+(\w+)`, lọc bảng đã tạo từ migrations. Raw mẫu `P project_setup_steps management:R portal_activation:RW setup_jobs:RW setup_state:RW`, `P management_audit accounts:W credential_vault:W management:RW`, `S rounds legacy_migration:W llm_metrics:R storage:RW storage_admin:R`.
- `rg -n 'BEGIN|\.commit\(|FOR UPDATE|ON CONFLICT|supervisor_schema_migrations' <storage và queue modules>`. Đọc context `Get-Content src/project_registry.py`, `src/setup_jobs.py` và `rg -n 'UPDATE project_workflows|UPDATE project_setup_steps|INSERT INTO management_audit' src -g '*.py'`. Raw mẫu `src/setup_jobs.py:400: db.commit()`, `src/project_registry.py:40: CREATE TABLE IF NOT EXISTS supervisor_schema_migrations`. Câu lệnh đầu dùng brace expansion không chạy trong PowerShell, sau đó dùng danh sách đường dẫn rõ ràng.

## Điều KHÔNG XÁC ĐỊNH / câu hỏi cần con người

- KHÔNG XÁC ĐỊNH bảng/cột thực tế trên Production, extension, migration drift, mức lock contention và lịch cutover.
- Cần chốt owner thay đổi STOP/counters, owner của transition setup/activation và chính sách triển khai migration. Giữ nguyên giao dịch và type hiện hành khi chưa chốt.
- Thời lượng vai khoảng 3 phút đọc tĩnh và biên soạn. Không mở DB, chạy runtime/test hoặc truy cập Production.
