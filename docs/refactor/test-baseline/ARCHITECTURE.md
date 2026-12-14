# 0.5 — Kiến trúc nguồn và ranh giới dữ liệu

Đọc tĩnh tại `c279f5cd023ec5d01800b42ec8391f633cc78a1e`. Đường dẫn bắt đầu bằng tên module được tính từ `src/backend/modules/`. Số sau tên file là dòng tại commit này. Bảng mô tả ai đang sở hữu hành vi qua vị trí câu lệnh ghi và adapter hiện hữu. Chưa kiểm tra quyền PostgreSQL thực tế, chưa build artifact, chưa chạy test.

## Module và bề mặt công bố

[module-map.toml](../module-map.toml) có `order`, `ops_may_import` và `[modules]`. Các phần tử là đường dẫn file Python tính từ `src` bỏ đuôi. Thứ tự thấp đến cao là platform, policy, access, project, verification, workflow, onboarding, bootstrap. Mỗi tầng được phép dùng mọi tầng thấp hơn theo `tests/test_architecture.py:82–89`. Ops chỉ được dùng Platform và Policy. Reviewer và Connector có tập module ngoài được phép rỗng. Bản đồ có **quy tắc phụ thuộc theo tầng**, chưa có danh sách cạnh `depends_on` tối thiểu, `public`, `kind` hay `owns_schema`. Ví dụ `mcp_tool/tools` được gán cho Bootstrap, hai file CLI cho Connector, `backend/modules/__init__` và ba launcher backend cho Bootstrap. Không thể suy chủ chỉ từ thư mục.

Trong `git ls-files`, chín module backend đều không có gói `api` hay `__init__.py` riêng xuất khẩu symbol. `src/backend/modules/__init__.py:1` chỉ có docstring. Tên công khai hiện dựa trên quy ước. Có lớp `interface` không có nghĩa mọi consumer đi qua lớp đó. Không thấy import Python tĩnh `backend.modules.*` trong file được Git quản lý (`git grep -n 'backend\.modules\.' -- '*.py'`). Có `modules.*` cả ở import trong hàm, ví dụ `onboarding/infrastructure/portal_activation.py:79`. Hai gốc trong `pytest.ini:3` cho phép phát sinh alias về sau. Cổng kiến trúc chuẩn hóa alias tại `tests/test_architecture.py:162–186`, nên chưa chứng minh được không nạp trùng lúc chạy.

| Module | Lớp có file Python | Lớp chưa có trong bốn lớp chuẩn | Ví dụ điểm vào hoặc kiểu được dùng trực tiếp |
|---|---|---|---|
| Platform | File phẳng | domain, application, infrastructure, interface | `git_branch.py:7 valid_branch`, `command_args.py:10 split_command` |
| Policy | domain | application, infrastructure, interface | `domain/task_manifest.py:45–58 TaskManifest, parse_manifest` |
| Access | domain, application, infrastructure, interface | Không thiếu | `domain/identity.py:11–17 ManagedPrincipal, credential_digest`. Onboarding còn gọi thẳng vault |
| Project | domain, application, infrastructure, interface | Không thiếu | `application/project_routing.py:14–27 ProjectWorkflow, ProjectDirectory, ProjectScope`. Workflow nhập trực tiếp SQL của Project tại `workflow/infrastructure/managed_report_storage.py:9–11` |
| Verification | domain, application, infrastructure | interface | `application/preflight.py:18–28 PreflightExecution, Preflight`. Bootstrap lắp trực tiếp PreflightQueue trong `bootstrap/infrastructure/managed_runtime.py:121–138` |
| Workflow | domain, application, infrastructure | interface | `application/managed_workflow.py:29–38 WorkflowExecution, ManagedWorkflowOperations` |
| Onboarding | domain, application, infrastructure, interface | Không thiếu | `application/portal_activation.py:30 PortalActivationService`, `interface/management.py` được dùng từ `bootstrap/interface/management_router.py:7` |
| Ops | infrastructure | domain, application, interface | `infrastructure/sqlite_schema.py:10–30`, snapshot và rehearsal chỉ phục vụ ngoại tuyến |
| Bootstrap | infrastructure, interface | domain, application | `interface/server.py:98 build_app`, `interface/project_router.py:26 ProjectRouter` |

Thiếu một lớp trong bảng không tự động là lỗi. Platform cung cấp hàm dùng chung, Bootstrap lắp ráp hệ thống. Đồ thị import thực và đối chiếu cạnh theo tầng được ghi ở báo cáo 0A chung. Phép quét nguồn trong `tests/test_architecture.py:101–108` đã bỏ qua thư mục tên `tests` nhưng chưa bỏ qua `testing` hoặc `testkit`.

## Port và khả năng thay thế khi kiểm thử

Đã dò các khai báo `Protocol`, `ABC`, `abstractmethod`, các lớp và hàm giả lập trong tests. Python có thể thỏa giao diện bằng cấu trúc. Không thấy fake dùng chung không đồng nghĩa không thể thay thế bằng dependency injection.

| Port / ranh giới | Adapter hiện tại | Bằng chứng thay thế trong test |
|---|---|---|
| Project `application/project_routing.py:19 ProjectDirectory` | `infrastructure/project_registry.py:15,49,58,71` truy vấn PostgreSQL | `tests/test_isolated_executor.py:801–807 FakeRegistry` chỉ có get_workflow. Chưa thấy fake đầy đủ cho authenticate, resolve_workflow và get_review_branch |
| Workflow `application/report_store.py:8,12 RuntimeOwner, ReportStore` | `infrastructure/managed_report_storage.py:20–37` dùng kết nối psycopg giữ advisory lock và store PostgreSQL | `tests/support/workflow.py:48–57` chỉ mock verifier, dùng store và registry thật. Chưa thấy store in-memory hoặc fake owner dùng chung |
| Verification `application/execution.py:20 VerificationExecution` | `infrastructure/verifier_execution.py:41 ProcessExecution` được dựng bởi `bootstrap/infrastructure/process_execution.py:7` | `tests/test_verifier_abort.py:52 FakeProc` mô phỏng tiến trình, không triển khai cả port |
| Verification `application/preflight.py:18 PreflightExecution` | `WorkflowExecution` do `bootstrap/infrastructure/managed_runtime.py:83,131–138` cung cấp, có đường resolve qua portal | `tests/test_merge_worker.py:100–108` dùng SimpleNamespace cung cấp verifier và manifest cục bộ |
| Bootstrap `interface/project_router.py:13 WorkflowOperations` | `workflow/application/managed_workflow.py:38` | `tests/test_managed_mcp.py:37–50 TestOperations` cung cấp bốn phương thức trong test, dùng dict lưu báo cáo. Chưa có bộ contract chung |
| Bootstrap `interface/server.py:55 ManagedRouter` | `interface/project_router.py:26 ProjectRouter` | Test MCP ở trên lắp router thật trên các đối tượng thay thế. Chưa thấy adapter in-memory đầy đủ công bố riêng |
| Verification `infrastructure/github_review.py:40–55 _PullRequests` | `GitHubReview` và `PatReview` tại dòng 245, 301. Đây là ABC nội bộ adapter | `tests/test_merge_worker.py:25–74 Provider` giả lập một phần hành vi GitHub và `tests/test_merge_github.py` dùng HTTP giả lập. Chưa có contract đồng nhất cho ABC |

Các dependency khác nhận qua tham số, ví dụ `bootstrap/interface/management_router.py:33–38` truyền hàm audit, register, kết nối, SQL và adapter. Chưa thấy gói `testing/` công bố test double. Nếu bước 8 được duyệt, cần phân biệt fake định tuyến ProjectDirectory với fake ProjectRegistry có khả năng ghi và với câu SQL chạy trong transaction của module khác.

## Sở hữu dữ liệu

PostgreSQL dùng chung một chuỗi **29 migration** tại `project/infrastructure/postgres_migrations/`. `bootstrap/infrastructure/postgres_migrations.py:4–23` duyệt mọi file `NNN_*.sql` theo thứ tự, khóa advisory 1733795846, cập nhật chung `supervisor_schema_migrations`. Các tên bảng không định danh schema riêng. Trong test, `tests/test_management_api.py:25–40` tạo schema theo từng test bằng search_path. Việc tách đó không phải phân vùng theo module.

| Chủ theo code | Bảng PostgreSQL (số migration tạo hoặc đổi tên) | Bằng chứng ghi |
|---|---|---|
| Project | `projects`, `project_workflows`, `project_agent_tokens` (001, đổi thành `project_tokens` ở 003), `project_budget_days` (005), `project_release_branches` (020), `sqlite_cutovers` (025), `project_connector_codes` (026), `connector_device_requests` (027) | `project/infrastructure/project_registry.py:23–28,107–115`, `project_budget.py:21–23`, `management_queries.py:44`, `cutover.py:44`, `connectors.py:14,78` |
| Access | `management_sessions`, `management_audit` (008), `management_login_failures` (012), `management_accounts` (013), `git_credentials` (014), `reviewer_provider` (023) | `access/infrastructure/management_queries.py:15,35,51`, `account_queries.py:64`, `credential_vault.py:163`, `reviewer_provider.py:171` |
| Onboarding | `project_setup_steps` (009), `setup_jobs` (011), `project_environment_profiles` (017), `portal_workflow_activation` (018), `portal_automatic_activation` (022) | `onboarding/infrastructure/setup_state.py:6`, `setup_jobs.py:98`, `management_queries.py:18`, `portal_activation.py:123`, `automatic_activation.py:38` |
| Workflow | `managed_report_requests` (002) | `workflow/infrastructure/managed_report_storage.py:49,110,202,265` |
| Verification | `preflight_runs` (019), gồm trạng thái merge (029) | `verification/infrastructure/preflight_queue.py:42,84`, `merge_queue.py:58` |
| Bootstrap | `supervisor_schema_migrations`, hạ tầng chung | `bootstrap/infrastructure/postgres_migrations.py:14–23` |
| Platform, Policy | Không thấy bảng riêng hoặc adapter ghi PostgreSQL | Các file phẳng và domain theo module map |
| Ops | Không sở hữu bảng PostgreSQL runtime. Phụ trách nguồn SQLite ngoại tuyến và bản sao rehearsal riêng | `ops/infrastructure/sqlite_schema.py:10–30`, `sqlite_pg_rehearsal.py:81–111` |

Ops có mười migration nguồn SQLite, gồm `schema_migrations`, `repositories`, `workflows`, `sessions`, `rounds`, `legacy_imports`, `llm_budget_days`, `requests`, `request_queue`, `notification_outbox`, `task_manifests`, `manifest_tasks`, `coverage_evidence`, `llm_attempts`, `decision_queue`. Rehearsal tạo schema đích theo tham số. Không dùng schema đó để suy ra các module runtime đã có migration riêng.

### Khóa ngoại và câu lệnh chéo

- Access → Project qua `management_audit.project_id` và `git_credentials.project_id` (008:9, 014:6). Các FK actor, subject và account trong 013, 014 nằm trong Access.
- Onboarding → Project qua `project_setup_steps`, `project_environment_profiles`, `portal_automatic_activation` tới projects (009:2, 017:2, 022:2) và `portal_workflow_activation` tới project_workflows (018:8). FK của setup_jobs tới project_setup_steps là nội bộ (011:7).
- Workflow và Verification → Project qua cặp `(project_id, workflow_id)` tới project_workflows (002:13, 019:16).
- Sáu câu lệnh nguyên tử dùng SQL do Project công bố tại `project/infrastructure/sql_fragments.py:8–25`. Workflow kiểm tra claim và pending review qua REPORT_JOIN (`managed_report_storage.py:175,212`). Verification lấy evidence, xử lý hết hạn và kiểm quyền khi cập nhật bằng EVIDENCE_JOIN, EXPIRY_SCOPE và AUTHORIZATION_JOIN (`preflight_queue.py:96,129,166–168`). Onboarding chọn job, đọc remote và branch qua SETUP_JOIN (`setup_jobs.py:396–399`). Đây là phụ thuộc dữ liệu thật ngay cả khi không nhắc tên bảng Project trong file gọi.
- Ngoài sáu câu trên, các lời gọi sang hàm SQL của Project còn dùng chung kết nối. Ví dụ `verification/infrastructure/merge_queue.py:51–59` gọi `project/infrastructure/workflow_queries.py:94–104` khóa quyền trước khi cập nhật preflight. Phần này đọc/khóa Project, không đủ để tính là ghi hai module. Tương tự PreflightQueue.register ở dòng 20–49.

### Các giao dịch ghi nhiều module xác định được

| Use case | Các bên cùng ghi qua một đối tượng db | Dấu vết |
|---|---|---|
| Admin đăng ký project | Project thêm project và workflow, Onboarding khởi tạo setup, Access ghi audit | `bootstrap/interface/management_router.py:115–132`, `bootstrap/infrastructure/management_runtime.py:35–44`, `project/application/management.py:33–38` |
| Đổi branch, STOP/resume, credential, cấp hoặc thu hồi connector | Project cập nhật dữ liệu và Access ghi audit | `project/application/management.py:20–30,49–56`, `project/application/connectors.py:27–30,68–72`, `access/infrastructure/management_queries.py:15` |
| Đổi profile, setup hoặc portal | Onboarding đổi setup, job hoặc activation. Access ghi audit cùng db | `onboarding/application/management.py:39–64,87–135` |
| Automatic activation lần đầu | Project phát token, Onboarding ghi activation và có thể enqueue setup. Đường Admin còn ghi audit | `onboarding/application/automatic_activation.py:68–90`, `onboarding/infrastructure/automatic_activation.py:6,19–20` |
| Cấp proof mới còn ngân sách | Project ghi bộ đếm budget, Onboarding lưu proof | `onboarding/application/portal_activation.py:129–147`, `onboarding/infrastructure/portal_activation.py:59,146` |
| Claim, reject for STOP, finalize, publish verification có dùng quota | Workflow ghi request, Project cập nhật lượt, chuỗi lỗi, đóng phiên hoặc budget tùy nhánh | `workflow/infrastructure/managed_report_storage.py:98–125,136–154,187–206,256–287`, `project/infrastructure/workflow_queries.py:30,52,81` |
| Import SQLite ngoại tuyến | Workflow nhập request, Project ghi receipt, bộ đếm và budget | `tools/import_legacy.py:20–30`, `workflow/infrastructure/cutover.py:7–21`, `project/infrastructure/cutover.py:30–47` |

Đây là các đường gọi có bằng chứng trong mã, không phải kết luận tất cả nhánh luôn ghi. Việc chuyển adapter sang HTTP mà không thiết kế lại ranh giới atomicity làm mất bảo đảm khi lỗi giữa hai lệnh. Chưa đề xuất thay transaction trong Bước 0.

## Phương thức giao tiếp và phân phối

- Trong tiến trình, các module chủ yếu gọi hàm, truyền object, callback và kết nối db. Ví dụ `bootstrap/infrastructure/managed_runtime.py:108–138` nối portal, operations, resolve execution và preflight. `bootstrap/interface/project_router.py:66–100` chuyển scope và yêu cầu tới các đối tượng này.
- Giao tiếp ngoài tiến trình có HTTP/MCP và hàng đợi bền vững qua PostgreSQL. Setup chọn job với SKIP LOCKED, Verification dùng trạng thái trong preflight_runs để điều phối và đối soát lệnh gửi GitHub (`verification/infrastructure/merge_queue.py:1–59`). Chưa thấy bus sự kiện liên module hoặc outbox sự kiện nghiệp vụ chung trên PostgreSQL. `notification_outbox` trong SQLite là dữ liệu lịch sử, `ops/infrastructure/sqlite_snapshot.py:39` kiểm tra bản ghi dở dang.
- `git ls-files` không cho thấy workflow CI dưới `.github/workflows/`, pipeline YAML CI khác, Dockerfile, Compose hay .dockerignore. `deploy/supervisor-merge.yml:1–16` là mẫu merge cài thủ công, không phải job pytest đang hoạt động. Không kết luận về CI cài ngoài repo.
- Backend dùng venv từ `src/backend/requirements.txt` và chạy trực tiếp source theo `deploy/README.md:22–37,65`. Không thấy danh sách loại `tests/` hay `testing/` khi chuyển source backend. Các tài nguyên test mới dưới src có nguy cơ đi kèm khi sao chép nguyên cây. Chưa xác minh archive thực tế.
- CLI dùng setuptools liệt kê hai py-modules, Connector chỉ liệt kê package supervisor_connector (`src/cli/pyproject.toml:8,15`, `src/mcp_tool/connector/pyproject.toml:8,20`). Thư mục tests ngang cấp dự kiến ngoài danh sách import vào wheel. Chưa có bằng chứng loại mọi dữ liệu test trong sdist hoặc bản copy tạm `deploy/README.md:141–147`.
- Cả hai pyproject yêu cầu Python ≥3.11. Tài liệu staging nêu 3.12, backend requirements-dev không khóa interpreter. Không có pin Python chung trong CI được quản lý ở đây. Ưu tiên 3.12 cho cả hai nền tảng ở 0B nếu sẵn có, ghi riêng phiên bản pytest và dependency thực.
- Frontend dùng pnpm, Next static export (`package.json:5–6`, `src/frontend/package.json:4–6`, `src/frontend/next.config.mjs:1`). Không thấy script test, cấu hình hay suite Vitest/Jest/Playwright/Cypress được quản lý. Có chuỗi `@playwright/test` tại `pnpm-lock.yaml:814,822–823` nhưng chỉ là **peer tùy chọn của Next**, chưa đủ chứng minh đã cài hoặc chạy Playwright. Không dùng build thành công làm bằng chứng test UI.

## Cách kiểm tra lại

Các phép đọc chính gồm `git ls-files`, `git grep -n 'backend\.modules\.' -- '*.py'`, `rg -n 'Protocol|ABC|abstractmethod' src/backend/modules`, `rg -n 'CREATE TABLE|REFERENCES|RENAME TO' src/backend/modules/project/infrastructure/postgres_migrations`, `rg -n 'INSERT INTO|DELETE FROM|UPDATE |JOIN |sql_fragments' src/backend/modules`, `rg -in 'vitest|jest|playwright|cypress' pnpm-lock.yaml` và lần theo caller bằng cách đọc hàm. Chỉ khảo sát tĩnh, chưa phân giải được mọi lời gọi động.

**Nhật ký điều phối.** Explorer arch0a phụ trách riêng ARCHITECTURE.md, rà nguồn và tài liệu. Agent chính phụ trách ma trận import AST và đối chiếu tổng thể ở REPORT.md.
