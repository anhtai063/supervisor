# Cấu trúc file của Supervisor trước refactor

> Hồ sơ trước refactor tại `27052d3`. Đường dẫn và nhận định áp dụng cho phiên bản này.

Phạm vi là toàn bộ cây tracked từ thư mục gốc repository, lấy bằng git ls-files. LOC là số dòng vật lý tính cả dòng trắng và chú thích. Số test đếm theo định nghĩa AST trước khi tham số hóa. Không thực thi test, chương trình, script hoặc build.

## 1. Cây tracked đến ba cấp

~~~text
./  11 trực tiếp, 197 toàn nhánh · Tài liệu, cấu hình workspace và script dọn ở gốc
  src/  47 trực tiếp, 157 toàn nhánh · Backend Python phẳng, config và các thư mục hỗ trợ
    deploy/  11 file trực tiếp · Runbook, hai unit systemd và script tạo repo mẫu
    migrations/  10 file trực tiếp · Migration SQL SQLite
    postgres_migrations/  21 file trực tiếp · Migration SQL PostgreSQL
    prompts/  1 file trực tiếp · Prompt hệ thống cho LLM
    reviewer/  3 file trực tiếp · Worker MCP, schema JSON và hướng dẫn reviewer
    tests/  64 file trực tiếp · 61 file test Python và 3 file hỗ trợ/fixture
  tools/  6 file trực tiếp · CLI, smoke script, tiện ích Python/PowerShell và unittest
  web-admin/  3 trực tiếp, 23 toàn nhánh · Cấu hình Next.js/PostCSS và manifest workspace
    app/  11 trực tiếp, 20 toàn nhánh · Layout, CSS, component React và cây route
      (admin)/  3 trực tiếp, 7 toàn nhánh · Shell, layout, trang gốc và bốn route con gộp ở cấp này
      fonts/  2 file trực tiếp · Font và giấy phép font
~~~

## 2. Entry point và lệnh khởi chạy

Lệnh tính từ root trừ khi ghi cwd khác. Với mỗi entry Python, cột import gồm module nội bộ tại mọi scope AST và thư viện ngoài. Các thư viện được ghi theo tên import cấp gốc. Hai unit dùng cwd /home/agent/supervisor/src.

| File | Lệnh | Import hoặc chương trình được gọi | Dấu vết |
|---|---|---|---|
| `src/server.py` | `python src/server.py` | Nội bộ `auth`, `config`, `credential_vault`, `engine`, `managed_runtime`, `management`, `rules`, `runtime_owner` · Ngoài `mcp`, `starlette`, `uvicorn` · Chuẩn `__future__`, `asyncio`, `contextlib`, `json`, `logging`, `os`, `sys`, `threading`, `typing`, `urllib`, `uuid` | CLI tại :284,355. |
| `src/setup_worker.py` | `python src/setup_worker.py` | Nội bộ `credential_vault`, `environment_catalog`, `setup_jobs` · Ngoài `psycopg` · Chuẩn `logging`, `os`, `signal`, `sys`, `threading` | CLI tại :116,179. |
| `src/setup_jobs.py` | `python src/setup_jobs.py` | Nội bộ `credential_vault`, `environment_catalog`, `portal_activation`, `setup_worker` · Ngoài `psycopg` · Chuẩn `dataclasses`, `os`, `pathlib`, `re`, `resource`, `shutil`, `signal`, `stat`, `subprocess`, `tempfile`, `threading`, `time`, `urllib`, `uuid` | Nhánh :495 gọi setup_worker.main. |
| `src/storage_admin.py` | `python src/storage_admin.py <subcommand> ...` | Nội bộ `legacy_migration`, `llm_metrics`, `publication`, `storage`, `task_manifest` · Chuẩn `__future__`, `argparse`, `contextlib`, `datetime`, `hashlib`, `json`, `os`, `pathlib`, `re`, `shutil`, `sqlite3`, `tempfile`, `time`, `uuid` | argparse tại :253–269. |
| `src/reviewer/reviewer_worker.py` | `python src/reviewer/reviewer_worker.py --mcp-url URL --bindings FILE` | Ngoài `httpx`, `mcp` · Chuẩn `__future__`, `argparse`, `asyncio`, `hashlib`, `io`, `json`, `logging`, `os`, `pathlib`, `re`, `shutil`, `sys`, `tarfile`, `tempfile`, `time`, `uuid` | argparse tại :329–351. |
| `src/windows_job.py` | `<python> -I -S src/windows_job.py <argv...>` | Chuẩn `contextlib`, `ctypes`, `pathlib`, `subprocess`, `sys`, `time` | Tiến trình con do launch gọi, nhận tín hiệu qua stdin. :95,146. |
| `tools/create_first_admin.py` | `python tools/create_first_admin.py USERNAME [--password-stdin]` | Nội bộ `accounts` · Ngoài `psycopg` · Chuẩn `argparse`, `getpass`, `os`, `pathlib`, `sys` | CLI tại :28–48. |
| `tools/show_history.py` | `python tools/show_history.py [PATH] [--last N]` | Chuẩn `argparse`, `collections`, `json`, `pathlib` | CLI tại :42–73. |
| `tools/clean_python.py` | `python tools/clean_python.py [--include-venv]` | Chuẩn `argparse`, `os`, `pathlib`, `shutil`, `subprocess` | CLI tại :9–15,52. Có tùy chọn ghi thay đổi. |
| `tools/staging_review_pilot_smoke.py` | `python tools/staging_review_pilot_smoke.py` | pathlib (stdlib) | Thân module kiểm bốn file và compile hai file Python trong bộ nhớ. |
| `tools/test_managed_verifier.py` | `python tools/test_managed_verifier.py` | Nội bộ `verifier` · Chuẩn `os`, `pathlib`, `subprocess`, `sys`, `tempfile`, `unittest` | unittest tại :47–48, ngoài testpaths của src. |
| `clean-python.ps1` | `powershell -File ./clean-python.ps1 -DryRun` | PowerShell, Git | PowerShell và Git. Tham số ở :1–5. |
| `tools/remove_deleted_files.ps1` | `powershell -File ./tools/remove_deleted_files.ps1` | PowerShell | PowerShell. In thông báo tại :1–3. |
| `src/deploy/make_sample_repo.sh` | `bash src/deploy/make_sample_repo.sh [THU_MUC_GOC]` | Bash, Git. unittest trong fixture | Bash/Git. Heredoc Python import unittest cho repo mẫu. |
| `src/deploy/supervisor.service` | `systemctl start supervisor` | server.py, xem import ở dòng server | ExecStart chạy server.py bằng /home/agent/supervisor/.venv/bin/python. |
| `src/deploy/supervisor-setup-worker.service` | `systemctl start supervisor-setup-worker` | setup_worker.py, xem import ở dòng worker | ExecStart chạy setup_worker.py bằng /home/agent/supervisor/.venv/bin/python. |
| `package.json / web-admin/package.json` | `pnpm run dev hoặc pnpm run build` | pnpm, Next.js | pnpm chuyển lệnh sang web-admin, workspace gọi next dev hoặc next build. |
| `src/pytest.ini` | `python -m pytest (từ src/)` | pytest, pytest-asyncio | pytest, pytest-asyncio. testpaths trỏ tới tests. |

## 3. File Python dưới src, trừ src/tests

42 file tracked. Symbol lấy từ class và hàm định nghĩa trực tiếp cấp module, bỏ tên bắt đầu bằng dấu gạch dưới. Cột import nội bộ top-level chỉ xét câu lệnh trong Module.body. Cột thư viện ngoài xét cả import trong hàm và điều kiện.

| File | LOC | Vai trò | Class/hàm công khai chính | Module nội bộ import (top-level) | Lib ngoài |
|---|---:|---|---|---|---|
| [accounts.py](../../src/accounts.py) | 212 | Băm và kiểm mật khẩu, quản lý tài khoản và thu hồi phiên khi quyền thay đổi. | `AccountError`, `hash_password`, `verify_password`, `normalize_username`, `validate_password`, `revoke_sessions`, `create_account`, `authenticate`, `change_password`, `reset_password`, `set_role`, `set_disabled`, `list_accounts` | — | `psycopg` |
| [auth.py](../../src/auth.py) | 91 | Đọc bearer, phân loại principal và từ chối yêu cầu ASGI thiếu xác thực. | `ManagedPrincipal`, `BearerAuthMiddleware` | — | — |
| [command_args.py](../../src/command_args.py) | 49 | Chuyển chuỗi lệnh thành argv theo quy tắc Windows hoặc POSIX. | `split_command` | — | — |
| [config.py](../../src/config.py) | 126 | Nạp cấu hình môi trường và kiểm các điều kiện cho verifier hoặc decision provider. | `Config` | `command_args` | `dotenv` |
| [credential_vault.py](../../src/credential_vault.py) | 250 | Mã hóa, lưu và xoay Git credential theo project, dựng môi trường Git và lọc secret. | `VaultError`, `Secret`, `GitAuth`, `Keyring`, `new_key_entry`, `normalize_host`, `host_of_remote`, `store`, `rotate`, `revoke`, `list_credentials`, `resolve`, `reencrypt_all`, `git_env`, `redact` | — | `cryptography`, `psycopg` |
| [decision_context.py](../../src/decision_context.py) | 26 | Đóng gói dữ kiện ra quyết định và tính digest từ biểu diễn chuẩn hóa. | `DecisionContext` | — | — |
| [decision_provider.py](../../src/decision_provider.py) | 59 | Chọn provider và gửi đề xuất tới LLM nội bộ hoặc API ngoài theo cấu hình. | `DecisionProvider`, `InternalLLMProvider`, `ExternalAPIProvider`, `select_provider` | `config`, `llm` | `httpx` |
| [engine.py](../../src/engine.py) | 519 | Điều phối report legacy, kiểm STOP, chạy verifier, xử lý advisory, ghi round và gửi thông báo. | `Engine` | `config`, `decision_context`, `decision_provider`, `llm`, `rules`, `storage`, `task_manifest`, `verifier` | — |
| [environment_catalog.py](../../src/environment_catalog.py) | 268 | Đọc catalog và inventory công cụ, cài phiên bản đã khai báo và kiểm dịch vụ. | `EnvironmentError`, `version_tuple`, `compatible`, `Release`, `Service`, `Catalog`, `probe_env`, `observed_version`, `inventory`, `EnvironmentInstaller` | — | — |
| [git_branch.py](../../src/git_branch.py) | 12 | Kiểm điều kiện cú pháp và độ dài của tên Git branch. | `valid_branch` | — | — |
| [github_review.py](../../src/github_review.py) | 186 | Đọc revision và review của pull request qua GitHub App, kiểm revision khớp evidence. | `PullRevision`, `GitHubReview`, `load_github_reviews` | `project_registry`, `task_manifest` | `cryptography`, `httpx` |
| [history.py](../../src/history.py) | 85 | Chiếu lịch sử về tập trường an toàn và chuẩn hóa các giá trị được lưu hoặc xuất. | `code`, `oid`, `signature`, `count`, `safe_history` | — | — |
| [isolated_executor.py](../../src/isolated_executor.py) | 429 | Tạo môi trường thực thi, bao lệnh bằng namespace và áp giới hạn tiến trình hoặc cgroup. | `ExecutionPolicy`, `FetchIdentity`, `fetch_environment`, `explicit_environment`, `namespaces_available`, `network_isolation_available`, `Scope`, `scoping_available`, `wrap_command`, `cgroup_available`, `CgroupRun`, `posix_limits` | — | — |
| [legacy_migration.py](../../src/legacy_migration.py) | 278 | Đọc lịch sử và trạng thái legacy, lập kế hoạch và ghi dữ liệu vào SQLite theo cutoff. | `sha`, `ImportPlan`, `plan_import`, `import_legacy` | `history`, `storage` | — |
| [llm.py](../../src/llm.py) | 161 | Lọc nội dung, dựng prompt, gọi LLM và kiểm hình dạng phản hồi hoặc đề xuất. | `mask`, `project_text`, `messages`, `delegate_messages`, `LLMError`, `Reply`, `complete`, `parse_reply`, `decode_object`, `validate_proposal` | `config`, `decision_context`, `rules`, `verifier` | `httpx` |
| [llm_metrics.py](../../src/llm_metrics.py) | 58 | Đọc ledger SQLite và tổng hợp số liệu kết quả và chi phí LLM. | `metrics` | `storage` | — |
| [managed_report_storage.py](../../src/managed_report_storage.py) | 361 | Ghi request và claim PostgreSQL, giữ fence, cập nhật review, round và verdict theo workflow. | `ManagedReportConflict`, `ManagedReportRecord`, `ManagedReportClaim`, `ManagedReportStorage` | `project_budget`, `rules` | `psycopg` |
| [managed_runtime.py](../../src/managed_runtime.py) | 111 | Đọc profile rồi lắp registry, storage, verifier, portal, preflight và router managed. | `build_managed_router` | `command_args`, `isolated_executor`, `managed_report_storage`, `managed_workflow`, `project_registry`, `project_routing`, `task_manifest`, `verifier` | — |
| [managed_workflow.py](../../src/managed_workflow.py) | 326 | Quản lý vòng đời report managed, tách waiter khỏi task, đánh giá evidence và chốt verdict. | `WorkflowExecution`, `ManagedWorkflowOperations` | `decision_context`, `managed_report_storage`, `project_routing`, `rules`, `task_manifest`, `verifier` | — |
| [management.py](../../src/management.py) | 493 | Dựng HTTP API và mount Web Admin, xử lý phiên, project, credential và setup. | `login_retry_after`, `validate_project`, `validate_release_branches`, `login_role`, `role_allows`, `build_management` | `accounts`, `credential_vault`, `environment_catalog`, `git_branch`, `setup_jobs`, `setup_state` | `psycopg`, `starlette` |
| [portal_activation.py](../../src/portal_activation.py) | 393 | Lưu cấu hình agent/reviewer, xác minh onboarding và kích hoạt profile khi proof hợp lệ. | `ActivationError`, `digest`, `uuid_value`, `scoped_repo`, `portal_verifier`, `verify_onboarding`, `completed_job`, `PortalActivation` | `command_args`, `decision_context`, `environment_catalog`, `isolated_executor`, `project_budget`, `rules`, `setup_state`, `task_manifest`, `verifier` | `psycopg` |
| [preflight.py](../../src/preflight.py) | 144 | Nhận yêu cầu branch/SHA, chạy verifier qua queue và cấp evidence còn hiệu lực. | `Preflight` | `git_branch`, `project_routing`, `task_manifest` | `psycopg` |
| [preflight_queue.py](../../src/preflight_queue.py) | 158 | Lưu và claim preflight trong PostgreSQL, quản lý lease, fence và kết quả. | `PreflightClaim`, `PreflightQueue` | — | `psycopg` |
| [project_budget.py](../../src/project_budget.py) | 27 | Giữ và cập nhật quota review theo project và ngày UTC trong PostgreSQL. | `ProjectBudget` | — | `psycopg` |
| [project_registry.py](../../src/project_registry.py) | 135 | Chạy migration PostgreSQL, đọc project/workflow và đối chiếu token theo scope. | `ProjectRegistration`, `ReviewBranch`, `ProjectRegistry` | `auth` | `psycopg` |
| [project_routing.py](../../src/project_routing.py) | 137 | Giải principal thành workflow đúng project rồi chuyển tiếp report, preflight, review và activation. | `ProjectWorkflow`, `WorkflowOperations`, `ProjectRouter` | `auth`, `project_registry` | — |
| [publication.py](../../src/publication.py) | 47 | Đồng bộ thư mục và công bố snapshot đã staging bằng thao tác rename. | `sync_directory`, `rename_snapshot` | — | — |
| [pytest_diagnostics.py](../../src/pytest_diagnostics.py) | 129 | Chuẩn bị plugin pytest cho command test và lọc báo cáo lỗi thành chẩn đoán. | `prepare`, `failure_details` | — | — |
| [pytest_report_plugin.py](../../src/pytest_report_plugin.py) | 53 | Đăng ký hook pytest để thu lỗi và ghi dữ kiện JSON cho verifier. | `pytest_configure`, `FailureReport` | — | — |
| [reviewer/reviewer_worker.py](../../src/reviewer/reviewer_worker.py) | 352 | Poll MCP, chuẩn bị Git snapshot, gọi CLI Codex và gửi advisory theo workflow. | `is_action_valid_for_rule`, `stable_submission_id`, `compute_inference_timeout`, `sanitized_codex_env`, `prepare_git_snapshot`, `build_prompt`, `run_codex_inference`, `process_one_decision`, `poll_workflow`, `run_worker`, `main` | — | `httpx`, `mcp` |
| [rules.py](../../src/rules.py) | 268 | Đọc checklist, áp hard rules và kiểm advisory trước khi điều chỉnh quyết định. | `llm_instruction_is_safe`, `llm_rejection_category`, `apply_delegation`, `addresses_failure`, `Task`, `parse_tasks`, `next_task`, `Decision`, `needs_verification`, `decide` | `verifier` | — |
| [runtime_owner.py](../../src/runtime_owner.py) | 26 | Giữ khóa filesystem trên POSIX hoặc Windows để giới hạn một runtime dùng storage legacy. | `runtime_owner` | `storage` | — |
| [server.py](../../src/server.py) | 356 | Lắp listener Uvicorn, mount MCP v1/v2, định tuyến Admin và điều phối startup/drain. | `ManagedRouter`, `mcp_transport_security`, `build_mcp`, `build_app`, `main`, `serve` | `auth`, `config`, `engine`, `rules`, `runtime_owner` | `mcp`, `starlette`, `uvicorn` |
| [setup_jobs.py](../../src/setup_jobs.py) | 497 | Xếp và hủy job setup, chạy Git/installer/verifier rồi ghi trạng thái job và bước. | `JobLimits`, `QueueFull`, `queue_limit`, `enqueue`, `cancel`, `cancel_queued`, `jobs`, `discover`, `JobCancelled`, `JobLimitExceeded`, `cancel_requested`, `raise_if_cancelled`, `https_git_host`, `execute`, `reconcile_interrupted`, `process_next`, `run_one` | `environment_catalog` | `psycopg` |
| [setup_state.py](../../src/setup_state.py) | 27 | Khởi tạo, đọc và khóa các bước setup, tăng revision khi vô hiệu hóa bước sau. | `initialize`, `snapshot`, `invalidate` | — | — |
| [setup_worker.py](../../src/setup_worker.py) | 180 | Giữ advisory lock, poll setup jobs và dừng hoặc báo mất ownership. | `WorkerAlreadyRunning`, `WorkerLost`, `SetupWorker`, `install_signal_handlers`, `poll_interval`, `main` | `setup_jobs` | `psycopg` |
| [sqlite_pg_rehearsal.py](../../src/sqlite_pg_rehearsal.py) | 146 | Sao snapshot SQLite sang schema PostgreSQL riêng và dựng lại bản SQLite từ bản sao. | `import_copy`, `restore_copy` | `storage` | `psycopg` |
| [storage.py](../../src/storage.py) | 898 | Quản lý authority SQLite, migration, request/round, coverage, review queue và outbox legacy. | `StorageError`, `RequestConflict`, `utc_now`, `utc_day`, `publish_new`, `connect`, `user_tables`, `validate_schema`, `validate_contents`, `validate_database`, `initialize`, `RoundContext`, `RequestRecord`, `ExecutionClaim`, `Storage` | `decision_context`, `history`, `task_manifest` | — |
| [storage_admin.py](../../src/storage_admin.py) | 296 | Cung cấp CLI import lịch sử, duyệt manifest, xuất dữ liệu, backup, restore và prune SQLite. | `export_history`, `backup`, `restore`, `prune`, `main` | `legacy_migration`, `llm_metrics`, `publication`, `storage`, `task_manifest` | — |
| [task_manifest.py](../../src/task_manifest.py) | 94 | Parse manifest và marker hoàn thành, định nghĩa dữ kiện lựa chọn task và evidence. | `ManifestError`, `WorkflowTask`, `TaskSelection`, `TaskEvidence`, `TaskManifest`, `parse_manifest`, `parse_markers` | — | — |
| [verifier.py](../../src/verifier.py) | 630 | Xác minh SHA và lineage, chuẩn bị source, chạy build/test, trả chẩn đoán và dọn tiến trình. | `VerifyResult`, `normalize_line`, `error_signature`, `Verifier` | `command_args`, `isolated_executor`, `pytest_diagnostics`, `task_manifest` | — |
| [windows_job.py](../../src/windows_job.py) | 152 | Khởi chạy tiến trình Windows trong Job Object và quản lý cây tiến trình khi cleanup. | `launch` | — | — |

Python ngoài src có năm file, đều ở tools/. Bốn CLI/script và một unittest đã được liệt kê ở mục 2.

## 4. Test và source qua import

62 file test tracked toàn repo, 461 định nghĩa test. Riêng src/tests có 61 file và 460 định nghĩa. Bảng liệt kê source import trực tiếp ở mọi scope, gồm import dùng để tạo fixture. Một module duy nhất là ứng viên trực tiếp. Khi có nhiều module, bảng giữ đủ các ứng viên vì source chính KHÔNG XÁC ĐỊNH chỉ từ cạnh import. Đường dẫn cột source tính từ src khi có.

| File test | Số test tĩnh | Source được import |
|---|---:|---|
| `src/tests/test_accounts.py` | 10 | `accounts.py`, `project_registry.py` |
| `src/tests/test_auth.py` | 7 | `auth.py` |
| `src/tests/test_cancellation_recovery.py` | 3 | `config.py`, `engine.py`, `runtime_owner.py`, `storage.py`, `verifier.py` |
| `src/tests/test_command_args.py` | 5 | `command_args.py` |
| `src/tests/test_completion_coverage.py` | 3 | `config.py`, `engine.py` |
| `src/tests/test_config.py` | 7 | `config.py` |
| `src/tests/test_credential_vault.py` | 14 | `credential_vault.py`, `project_registry.py` |
| `src/tests/test_decision_provider.py` | 6 | `config.py`, `engine.py`, `llm.py`, `llm_metrics.py`, `verifier.py` |
| `src/tests/test_decision_queue.py` | 3 | `decision_context.py`, `storage.py` |
| `src/tests/test_engine.py` | 23 | `config.py`, `engine.py`, `storage.py`, `verifier.py` |
| `src/tests/test_environment_profiles.py` | 4 | `environment_catalog.py`, `setup_jobs.py` |
| `src/tests/test_external_review.py` | 1 | `config.py`, `storage.py`, `verifier.py` |
| `src/tests/test_github_review.py` | 1 | `github_review.py`, `project_registry.py` |
| `src/tests/test_host.py` | 2 | `config.py` |
| `src/tests/test_isolated_executor.py` | 48 | `isolated_executor.py`, `managed_runtime.py`, `project_registry.py`, `verifier.py` |
| `src/tests/test_llm.py` | 15 | `config.py`, `engine.py`, `llm.py`, `rules.py`, `storage.py`, `verifier.py` |
| `src/tests/test_llm_attempts.py` | 2 | `storage.py` |
| `src/tests/test_llm_canary.py` | 1 | `config.py`, `engine.py`, `llm.py`, `llm_metrics.py`, `storage.py`, `storage_admin.py`, `verifier.py` |
| `src/tests/test_managed_mcp.py` | 1 | `config.py`, `project_registry.py`, `project_routing.py`, `server.py` |
| `src/tests/test_managed_report_storage.py` | 1 | `managed_report_storage.py`, `project_budget.py`, `project_registry.py` |
| `src/tests/test_managed_workflow_e2e.py` | 1 | `config.py`, `isolated_executor.py`, `managed_report_storage.py`, `managed_runtime.py`, `project_registry.py` |
| `src/tests/test_management_accounts_api.py` | 8 | `accounts.py`, `management.py`, `project_registry.py` |
| `src/tests/test_management_api.py` | 10 | `git_branch.py`, `management.py`, `project_registry.py`, `project_routing.py` |
| `src/tests/test_management_git_credentials_api.py` | 8 | `accounts.py`, `credential_vault.py`, `management.py`, `project_registry.py` |
| `src/tests/test_management_headers.py` | 2 | `management.py` |
| `src/tests/test_management_login_throttle.py` | 3 | `management.py`, `project_registry.py` |
| `src/tests/test_mcp_pytest_diagnostics.py` | 2 | `managed_runtime.py`, `project_registry.py` |
| `src/tests/test_mcp_v2.py` | 4 | `config.py`, `engine.py`, `server.py`, `storage.py` |
| `src/tests/test_mp12_acceptance.py` | 19 | `auth.py`, `config.py`, `engine.py`, `managed_report_storage.py`, `managed_runtime.py`, `project_budget.py`, `project_registry.py`, `verifier.py` |
| `src/tests/test_mp12_limits.py` | 17 | `managed_report_storage.py`, `project_registry.py`, `verifier.py` |
| `src/tests/test_mp12_shutdown.py` | 8 | `config.py`, `project_registry.py`, `server.py`, `verifier.py` |
| `src/tests/test_notification_outbox.py` | 3 | `config.py`, `engine.py`, `storage.py` |
| `src/tests/test_portal_activation.py` | 1 | `management.py`, `portal_activation.py`, `project_registry.py`, `project_routing.py` |
| `src/tests/test_preflight.py` | 4 | `config.py`, `isolated_executor.py`, `managed_report_storage.py`, `managed_runtime.py`, `preflight_queue.py`, `project_registry.py`, `verifier.py` |
| `src/tests/test_project_registry.py` | 1 | `project_registry.py` |
| `src/tests/test_r13.py` | 17 | `config.py`, `engine.py`, `legacy_migration.py`, `llm.py`, `storage.py`, `storage_admin.py`, `verifier.py` |
| `src/tests/test_r15.py` | 6 | `config.py`, `engine.py`, `storage.py`, `verifier.py` |
| `src/tests/test_r2_integration.py` | 2 | `config.py`, `storage.py`, `verifier.py` |
| `src/tests/test_r3_integration.py` | 2 | `engine.py`, `storage.py` |
| `src/tests/test_r6_acceptance.py` | 1 | `llm_metrics.py`, `storage.py`, `storage_admin.py` |
| `src/tests/test_r7_acceptance.py` | 1 | `storage.py` |
| `src/tests/test_report_status.py` | 1 | `config.py`, `storage.py` |
| `src/tests/test_report_tool.py` | 5 | `config.py`, `storage.py` |
| `src/tests/test_request_registry.py` | 7 | `storage.py` |
| `src/tests/test_reviewer_worker.py` | 1 | `reviewer/reviewer_worker.py` |
| `src/tests/test_rules.py` | 16 | `rules.py`, `verifier.py` |
| `src/tests/test_setup_cancel_invalidate.py` | 7 | `setup_jobs.py` |
| `src/tests/test_setup_https_e2e.py` | 1 | `credential_vault.py`, `project_registry.py` |
| `src/tests/test_setup_job_cancel_running.py` | 12 | `setup_jobs.py`, `setup_state.py` |
| `src/tests/test_setup_job_limits.py` | 18 | `setup_jobs.py`, `setup_worker.py` |
| `src/tests/test_setup_jobs.py` | 12 | `project_registry.py`, `setup_jobs.py`, `setup_state.py` |
| `src/tests/test_setup_worker.py` | 10 | `setup_jobs.py`, `setup_worker.py` |
| `src/tests/test_signature.py` | 5 | `verifier.py` |
| `src/tests/test_sqlite_pg_rehearsal.py` | 1 | `sqlite_pg_rehearsal.py`, `storage.py` |
| `src/tests/test_storage.py` | 38 | `config.py`, `engine.py`, `legacy_migration.py`, `llm.py`, `storage.py`, `storage_admin.py`, `verifier.py` |
| `src/tests/test_task_commit.py` | 4 | `engine.py`, `storage.py`, `task_manifest.py`, `verifier.py` |
| `src/tests/test_task_manifest.py` | 4 | `storage.py`, `storage_admin.py`, `task_manifest.py` |
| `src/tests/test_verifier.py` | 21 | `verifier.py` |
| `src/tests/test_verifier_abort.py` | 13 | `verifier.py`, `windows_job.py` |
| `tools/test_managed_verifier.py` | 1 | `verifier.py` |

**File không có import trực tiếp tới source Python tracked**

| File test | Số test tĩnh | Đường kiểm quan sát được |
|---|---:|---|
| `src/tests/test_ping.py` | 6 | Gọi MCP qua fixture server_url. src/tests/test_ping.py:11,22 và src/tests/conftest.py. |
| `src/tests/test_show_history.py` | 1 | Chạy tools/show_history.py qua subprocess. src/tests/test_show_history.py:11,22. |

## 5. File ngoài Python

- **Migration.** src/migrations có 10 SQL SQLite, src/postgres_migrations có 21 SQL PostgreSQL. Hai runner ở storage.py và project_registry.py.
- **Config.** src/.env.example, hai requirements và pytest.ini thuộc backend/test. Manifest pnpm và lockfile ở root. Next/PostCSS/manifest nằm dưới web-admin.
- **Web Admin.** JSX, CSS, font và route group ở web-admin/app. next.config.mjs khai báo export, basePath /admin và trailingSlash.
- **Deploy.** src/deploy có tám Markdown runbook/hướng dẫn, hai unit systemd và một Bash tạo repo mẫu.
- **Tài liệu và hợp đồng.** Root có AGENTS.md, ARCHITECTURE_BASELINE.md, README.md, RELIABILITY_REMEDIATION_DESIGN.md, TASKS.md và UPDATE_REPORT.md. src có DECISIONS.md, prompt hệ thống, hướng dẫn và JSON schema reviewer.

## 6. [NHẬN ĐỊNH] Nhóm quan sát, bản nháp

| Tên tạm | File src | Lý do theo import/cách gọi |
|---|---|---|
| Điểm vào và định tuyến managed | `server.py`, `project_routing.py`, `project_registry.py`, `auth.py`, `managed_runtime.py`, `preflight.py`, `preflight_queue.py`, `github_review.py` | 12 cạnh import giữa thành viên. Server dùng auth và managed runtime. Runtime lắp registry, router, preflight queue và GitHub reader. Router đối chiếu evidence preflight khi đọc PR. |
| Workflow managed và hard rules | `managed_workflow.py`, `managed_report_storage.py`, `rules.py`, `decision_context.py`, `project_budget.py` | 5 cạnh import giữa thành viên. Workflow dùng storage/rules/context, storage dùng rules/budget. Cùng tham gia claim, verdict và advisory. |
| Admin và onboarding | `management.py`, `accounts.py`, `credential_vault.py`, `environment_catalog.py`, `setup_jobs.py`, `setup_state.py`, `setup_worker.py`, `portal_activation.py` | 16 cạnh import giữa thành viên. Admin dùng accounts/vault/catalog/setup. Worker dùng jobs. Jobs và activation gọi hai chiều. |
| Xác minh SHA và evidence | `verifier.py`, `isolated_executor.py`, `task_manifest.py`, `pytest_diagnostics.py`, `pytest_report_plugin.py`, `windows_job.py` | 4 cạnh import giữa thành viên. Verifier dùng executor/manifest/diagnostics và nạp Windows Job theo nền tảng. Diagnostics chép plugin để pytest nạp. |
| Runtime và dữ liệu legacy | `engine.py`, `config.py`, `decision_provider.py`, `llm.py`, `storage.py`, `history.py`, `llm_metrics.py`, `runtime_owner.py` | 10 cạnh import giữa thành viên. Engine dùng config/provider/llm/storage. Storage dùng history. Metrics và khóa runtime dùng storage. |
| Công cụ vận hành dữ liệu | `storage_admin.py`, `legacy_migration.py`, `publication.py`, `sqlite_pg_rehearsal.py` | 2 cạnh import giữa thành viên. Storage admin gọi migration/publication. Migration và rehearsal dùng storage cho thao tác bảo trì, snapshot và chuyển dữ liệu. |

**Chưa phân loại**

| File | Quan sát |
|---|---|
| `src/command_args.py` | Dùng từ config, managed runtime, portal activation và verifier. |
| `src/git_branch.py` | Dùng từ Admin và preflight. |
| `src/reviewer/reviewer_worker.py` | Worker giao tiếp qua MCP. Không thấy cạnh import production trực tiếp nối worker với module backend. |

## 7. Các điểm nổi bật theo kiểm kê tĩnh

- **Trên 400 LOC trong src ngoài tests.** `src/storage.py` (898), `src/verifier.py` (630), `src/engine.py` (519), `src/setup_jobs.py` (497), `src/management.py` (493), `src/isolated_executor.py` (429).
- **File Python trên 400 LOC ngoài bảng mục 3.** `src/tests/test_storage.py` (875), `src/tests/test_isolated_executor.py` (862), `src/tests/test_mp12_acceptance.py` (671), `src/tests/test_r13.py` (448).
- **Fan-out import nội bộ.** Lớn nhất ở mọi scope là 12/41 đích khả dĩ, tại `src/managed_runtime.py`, `src/portal_activation.py`. Top-level trực tiếp lớn nhất là 9, tại `src/portal_activation.py`. Không có file import quá nửa các module trong tập này.
- **Vòng import.** Top-level trực tiếp không có SCC nhiều file. Tính import trong hàm và nhánh thì có SCC gồm `src/portal_activation.py`, `src/setup_jobs.py`, `src/setup_worker.py`. portal_activation gọi cancel_queued và setup_jobs gọi verify_onboarding. Cạnh setup_jobs → setup_worker nằm trong nhánh __main__, worker import setup_jobs ở top-level.
- **Không có cạnh import Python tĩnh đi vào từ cây tracked.** `src/pytest_report_plugin.py`. src/pytest_report_plugin.py được sao chép và nạp gián tiếp bằng tên plugin. Xem src/pytest_diagnostics.py:52–57.
- **Thiếu cả import đi vào và entry/nạp gián tiếp đã nhận diện.** Không có file dưới src ngoài tests theo phép đo này. Caller ngoài repo và các đường nạp động khác KHÔNG XÁC ĐỊNH.

**Cách đo.** git ls-files -z từ root. Python đọc file bằng tokenize.open, đếm splitlines và lấy symbol/cạnh bằng ast.parse. Import cấp module dùng Module.body. Import mọi scope dùng ast.walk và so tên module với file tracked. Nhánh __main__, thân script, manifest và ExecStart dùng để đối chiếu entry point.
