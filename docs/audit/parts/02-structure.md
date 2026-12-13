# 02 — Cấu trúc và vị trí mã nguồn

## Tóm tắt

- Cây Python production có 41 file trực tiếp dưới `src/`. Các chức năng nghiệp vụ được phân biệt chủ yếu bằng tên file và kiểu dữ liệu. Chưa thấy một hệ phân cấp package Python theo bounded context.
- Tách vật lý rõ nhất hiện có là hai dòng migration, frontend Next.js, reviewer client và thư mục kiểm thử. Hai unit systemd dùng cùng checkout và virtualenv.
- `management.py`, `setup_jobs.py` và `verifier.py` là các điểm giao nhau giữa nhiều trách nhiệm. Các vị trí và caller hiện tại cần được giữ trong bản đồ thay đổi trước khi đánh giá ranh giới đích.
- Bằng chứng cấu trúc cho thấy lõi chia sẻ tiến trình và có worker chạy riêng. Kiểm kê tĩnh này chưa đo được khả năng triển khai độc lập hoặc tính kín của từng ranh giới khi vận hành.

## Phát hiện

| ID | Loại | Mô tả | Bằng chứng file:dòng | Tự tin |
|---|---|---|---|---|
| STR-001 | [SỰ THẬT] | Lệnh kiểm kê SHA baseline trả 47 file trực tiếp trong `src`, trong đó 41 Python. HTTP/MCP, rule, storage, Git, worker, CLI và các adapter persistence đứng cùng tầng vật lý. | `src/server.py:107`, `src/rules.py:152`, `src/storage.py:28`, `src/setup_worker.py:116`, `src/storage_admin.py:253`; lệnh S1 | Cao |
| STR-002 | [SỰ THẬT] | `src/tests` có 64 file và 61 file `test_*.py` cùng cấp, với `conftest.py`, `gitrepo.py`, `__init__.py`. Cấu hình pytest chỉ định thư mục này. | `src/pytest.ini:2`, `src/tests/conftest.py:1`, `src/tests/gitrepo.py:1`; S1 | Cao |
| STR-003 | [SỰ THẬT] | 21 migration PostgreSQL cùng cấp. Runner tìm thư mục theo tên cạnh module registry. 10 migration SQLite dùng thư mục khác, cạnh module storage. | `src/project_registry.py:36`, `src/storage.py:28`, `src/postgres_migrations/021_review_branch_revision.sql:1`; S1 và S4 | Cao |
| STR-004 | [NHẬN ĐỊNH] | Backend hiện chia theo file chuyên trách và vai trò kỹ thuật. Có cụm tên nghiệp vụ `project_*`, `setup_*`, `managed_*`, nhưng bố cục chưa thể hiện package boundary riêng cho từng cụm. | `src/project_routing.py:10`, `src/managed_runtime.py:12`, `src/management.py:8`, `src/setup_worker.py:19`; S1 và S2 | Cao |
| STR-005 | [SỰ THẬT] | Listener dùng Starlette mount legacy và v2, đồng thời định tuyến Management API và static Admin nếu bật cấu hình admin. Hai unit chạy `server.py` và `setup_worker.py` dưới cùng WorkingDirectory và virtualenv. | `src/server.py:257`, `src/server.py:263`, `src/server.py:278`, `src/deploy/supervisor.service:9`, `src/deploy/supervisor-setup-worker.service:9`; S2 và S5 | Cao |
| STR-006 | [SỰ THẬT] | Có seam nội bộ để chuyển tiếp theo scope. `ProjectRouter` định nghĩa `WorkflowOperations` Protocol. Composition root managed import các lớp cụ thể và trả `ProjectRouter`. | `src/project_routing.py:15`, `src/project_routing.py:20`, `src/managed_runtime.py:12`, `src/managed_runtime.py:111`; S2 | Cao |
| STR-007 | [SỰ THẬT] | `src/reviewer` gom client worker, schema và hướng dẫn reviewer. Tiến trình nhận MCP URL, gọi `list_pending_decisions`, tự chuẩn bị Git snapshot và chạy inference qua CLI. | `src/reviewer/reviewer_worker.py:21`, `src/reviewer/reviewer_worker.py:113`, `src/reviewer/reviewer_worker.py:145`, `src/reviewer/reviewer_worker.py:278`, `src/reviewer/reviewer_worker.py:336`; S3 | Cao |
| STR-008 | [NHẬN ĐỊNH] | `setup_jobs.py` là ứng viên phân vùng trách nhiệm theo queue/state, orchestration và process/Git adapter. Hiện management import API queue và kiểm URL từ cùng module mà setup worker gọi để chạy job. Ranh giới đặt riêng cần khảo sát giao dịch và cancellation trước. | `src/management.py:10`, `src/setup_jobs.py:68`, `src/setup_jobs.py:247`, `src/setup_jobs.py:306`, `src/setup_jobs.py:381`, `src/setup_worker.py:19`; S2 | Cao |
| STR-009 | [NHẬN ĐỊNH] | `management.py` kiêm adapter HTTP và điểm đặt nhiều quy tắc đầu vào hoặc quyền, gồm login throttling, project/release branch validation và role/method/path. Các helper này nằm cùng file với composition Starlette và static mount. | `src/management.py:18`, `src/management.py:30`, `src/management.py:39`, `src/management.py:55`, `src/management.py:81`, `src/management.py:85`, `src/management.py:485`; S2 | Cao |
| STR-010 | [NHẬN ĐỊNH] | Bootstrap, điều phối legacy và managed có seam tốt để làm rõ. `server.py` gọi `Engine` và `build_managed_router`; `managed_runtime.py` cấu hình adapter và bộ thực thi. Phần nghiệp vụ trong hai đường chạy cần được phân tích riêng trước đổi cấu trúc. | `src/server.py:23`, `src/server.py:107`, `src/server.py:298`, `src/managed_runtime.py:22`, `src/managed_runtime.py:70`; S2 | Cao |
| STR-011 | [NHẬN ĐỊNH] | Test runner adapter nằm ngay trong code production phẳng: `verifier.py` import helper tên `pytest_diagnostics` và helper chuẩn bị plugin. Giữ tương thích giao thức report khi đưa integration pytest vào ranh giới thực thi. | `src/verifier.py:26`, `src/pytest_diagnostics.py:35`, `src/pytest_report_plugin.py:8`; S4 | Cao |
| STR-012 | [NHẬN ĐỊNH] | CLI vận hành phân tán ở hai vùng. `storage_admin.py` nằm cạnh core và tự chứa argparse, backup/restore/prune; `tools` gom các script bảo trì, bootstrap admin, smoke và một unittest. Vị trí tool/test dựa vào cách gọi hiện tại thay vì một quy ước thống nhất tại cấp thư mục. | `src/storage_admin.py:174`, `src/storage_admin.py:201`, `src/storage_admin.py:218`, `src/storage_admin.py:253`, `tools/create_first_admin.py:28`, `tools/test_managed_verifier.py:20`, `src/pytest.ini:3`; S1, S3 và S4 | Cao |
| STR-013 | [SỰ THẬT] | Không có path tracked khớp tên chung `utils/helpers/common/core/services/adapters/ports/domain` trong sàng lọc. Tên `history.py` thực hiện chuẩn hóa/an toàn cho bản ghi, được dùng trong storage và legacy import. `publication.py` là helper xuất snapshot ở mức filesystem và được storage admin import. `config.py` bao gồm đọc env/parse config, còn `runtime_owner.py` cung cấp context quản lý quyền sở hữu runtime. | `src/history.py:21`, `src/history.py:37`, `src/storage.py:19`, `src/legacy_migration.py:13`, `src/publication.py:10`, `src/publication.py:22`, `src/storage_admin.py:20`, `src/config.py:9`, `src/runtime_owner.py:11`; S1 và S4 | Cao |
| STR-014 | [SỰ THẬT] | Rehearsal copy/restore SQLite sang PostgreSQL nằm ở gốc Python production. Runbook MP-60 cùng tên mô tả việc rehearsal; helper có hàm import/restore độc lập. Đây là vị trí giao giữa vận hành migration và module pipeline thông thường. | `src/sqlite_pg_rehearsal.py:7`, `src/sqlite_pg_rehearsal.py:66`, `src/sqlite_pg_rehearsal.py:115`, `src/deploy/MP-60-rehearsal.md:1`; S4 | Cao |
| STR-015 | [SỰ THẬT] | Frontend có route group `(admin)` theo bốn màn con, nhưng hầu hết panel nằm ở `app/` và import lên/xuống giữa route group và file panel. Tất cả request của shell đi qua HTTP cùng origin. | `web-admin/app/(admin)/layout.jsx:1`, `web-admin/app/(admin)/projects/page.jsx:1`, `web-admin/app/projects.jsx:4`, `web-admin/app/projects.jsx:5`, `web-admin/app/(admin)/admin-shell.jsx:16`; S3 | Cao |
| STR-016 | [SỰ THẬT] | Frontend có pipeline build riêng ở npm workspace, được cấu hình static export `/admin`. Backend mount artifact vào Management API cùng listener. | `package.json:4`, `web-admin/package.json:4`, `web-admin/next.config.mjs:1`, `src/management.py:485`; S4 | Cao |
| STR-017 | [NHẬN ĐỊNH] | `src/deploy/` gom unit, tài liệu integration, demo bootstrap, rehearsal và đoạn rollback lịch sử. Tách phạm vi current runbook, historical record và script vận hành khi thiết kế cây mới sẽ làm rõ nguồn hướng dẫn đang có hiệu lực. | `src/deploy/README.md:15`, `src/deploy/README.md:287`, `src/deploy/README.md:396`, `src/deploy/make_sample_repo.sh:1`, `src/deploy/MP-60-rehearsal.md:1`; S1 và S5 | Vừa |
| STR-018 | [NHẬN ĐỊNH] | `rules.py` là điểm ứng viên có thể tách thành lõi policy. Bố cục hiện đặt rule cạnh adapter và rule import trực tiếp kiểu kết quả `VerifyResult` từ `verifier.py`. Đây là phụ thuộc cụ thể cần xét trước khi gọi lớp này là domain thuần. | `src/rules.py:20`, `src/rules.py:131`, `src/rules.py:152`, `src/verifier.py:55`; S2 | Cao |

## Số liệu

| Vùng trực tiếp của cây tracked | File trực tiếp | Ghi chú |
|---|---:|---|
| Repository root | 11 | Tài liệu, script dọn, workspace và ignore |
| `src/` | 47 | 41 Python, còn lại docs/config |
| `src/tests/` | 64 | 61 file đặt tên `test_*.py`, 3 file hỗ trợ |
| `src/postgres_migrations/` | 21 | SQL PostgreSQL |
| `src/migrations/` | 10 | SQL SQLite |
| `src/deploy/` | 11 | 2 systemd unit, tài liệu và script |
| `src/reviewer/` | 3 | Worker, schema, hướng dẫn |
| `src/prompts/` | 1 | Prompt |
| `tools/` | 6 | 5 Python, 1 PowerShell |
| `web-admin/app/` | 11 | Components, root layout và CSS |
| `web-admin/app/(admin)/` | 3 | Shell, layout, index và bốn thư mục route con |
| `web-admin/app/fonts/` | 2 | Font và giấy phép |
| `web-admin/` | 3 | Package, Next, PostCSS |

```text
repo/
├── AGENTS.md, README.md, ARCHITECTURE_BASELINE.md, TASKS.md   quy ước và kiến trúc khai báo
├── src/
│   ├── server.py, auth.py, management.py                      listener và HTTP/MCP adapters
│   ├── managed_runtime.py, managed_workflow.py, engine.py     bootstrap và điều phối hai đường chạy
│   ├── project_routing.py, project_registry.py, rules.py      định tuyến/phân quyền và quy tắc
│   ├── preflight.py, verifier.py, isolated_executor.py         kiểm chứng Git và thực thi
│   ├── setup_jobs.py, setup_worker.py, setup_state.py           setup queue và worker
│   ├── migrations/*.sql                                      SQLite
│   ├── postgres_migrations/*.sql                             PostgreSQL
│   ├── reviewer/{reviewer_worker.py,schema,instructions}     worker review qua MCP
│   ├── deploy/{unit files, runbooks, sample script}           vận hành
│   ├── prompts/supervisor_system.txt                         prompt LLM
│   └── tests/{conftest.py,gitrepo.py,test_*.py,...}            fixtures, unit/integration/E2E cùng cấp
├── tools/{bootstrap,clean,show-history,smoke,unittest}        CLI và hỗ trợ
└── web-admin/
    ├── package.json, next.config.mjs, postcss.config.mjs      cấu hình build
    └── app/
        ├── projects.jsx, accounts.jsx, setup-wizard.jsx, ...  panel chức năng dùng từ route
        ├── fonts/{font,license}                              tài sản tĩnh
        └── (admin)/{admin-shell.jsx,layout.jsx,page.jsx,...} route con accounts, audit, projects, security
```

Cây minh họa các vị trí liên quan, không lặp toàn bộ 197 đường dẫn tracked. Chỉ `src/`, `src/tests/` và `src/postgres_migrations/` vượt ngưỡng 15 file trực tiếp. Dùng S1 để tái tạo số liệu.

## Lệnh đã chạy

| Lệnh hoặc nhóm lệnh | Output thô quan trọng |
|---|---|
| S0. `Get-Content -LiteralPath docs/audit/parts/00-recon.md`; `git status --short --branch` | Baseline `27052d34e58e79810eab335702d20475538f46ad`. Trạng thái có `?? SOURCE_REVIEW_REPORT.md` và `?? docs/`. |
| S1. `$tracked=git ls-files`; `$tracked \| ForEach-Object { if($_.Contains('/')) {$_ -replace '/[^/]+$',''} else {'.'} } \| Group-Object \| Sort-Object Count -Descending`; `$tracked \| Where-Object { $_ -match '^src/[^/]+\.py$' } \| Measure-Object`; tương tự với `^src/tests/test_[^/]+\.py$`; `git ls-files '*.yml' '*.yaml' '**/__init__.py' '*pyproject.toml' '*setup.py'`; `$tracked \| Where-Object { $_ -match '(?i)(utils\|helpers\|common\|core\|services\|adapters\|ports\|domain)' }` | `src/tests 64`, `src 47`, `src/postgres_migrations 21`, `. 11`, `src/deploy 11`, `web-admin/app 11`, `src/migrations 10`, `tools 6`; hai bộ lọc trả `41`, `61`. Query tên chung không có kết quả. Query marker trả `pnpm-lock.yaml`, `pnpm-workspace.yaml`, `src/tests/__init__.py`. |
| S2. `rg -n '^(from\|import\|class\|def\|async def) \|Mount\(' src/server.py src/managed_runtime.py src/management.py src/project_routing.py src/engine.py src/setup_state.py src/setup_worker.py src/setup_jobs.py src/publication.py src/history.py src/rules.py src/config.py src/auth.py` | `src/server.py:257: app = Starlette(routes=[Mount("/v2", app=v2), Mount("", app=legacy)], ...)`; `src/management.py:13:from setup_jobs import enqueue, jobs, cancel, cancel_queued, https_git_host, QueueFull`; `src/setup_jobs.py:381:def process_next(...)`. |
| S3. `rg -n '^\s*(import \|export \|async function \|function )\|fetch\(' web-admin/app -g '*.jsx'`; `rg -n '^(from\|import\|class\|def\|async def) \|__main__' src/reviewer/reviewer_worker.py src/legacy_migration.py src/sqlite_pg_rehearsal.py src/storage_admin.py tools -g '*.py'` | `web-admin/app/(admin)/admin-shell.jsx:17: const response = await fetch('/api/admin/' + path, {`; `web-admin/app/(admin)/projects/page.jsx:1:import Projects from '../../projects';`; `src/reviewer/reviewer_worker.py:329:def main() -> int:`. |
| S4. `rg -n 'migrations\|import_copy\|restore_copy' src/storage.py src/project_registry.py src/sqlite_pg_rehearsal.py src/deploy/MP-60-rehearsal.md`; `rg -n 'output\|basePath\|scripts\|dev\|build' web-admin/next.config.mjs web-admin/package.json package.json`; `rg -n 'from (history\|publication\|runtime_owner\|setup_jobs\|setup_state\|windows_job\|sqlite_pg_rehearsal\|legacy_migration\|storage_admin\|pytest_diagnostics\|pytest_report_plugin) import\|import (setup_jobs\|runtime_owner)\|from reviewer import' src tools -g '*.py'` | `src/storage.py:28:_MIGRATION_DIR = Path(__file__).with_name("migrations")`; `src/project_registry.py:36: migrations = sorted(Path(__file__).with_name("postgres_migrations").glob(...))`; `web-admin/next.config.mjs:1:export default {output:'export',basePath:'/admin',trailingSlash:true};`; `src/verifier.py:26:from pytest_diagnostics import failure_details, prepare as prepare_pytest_report`. |
| S5. `rg -n '^(\[\|Type=\|User=\|WorkingDirectory=\|EnvironmentFile=\|ExecStart=)' src/deploy -g '*.service'`; `rg -n '^(#\|.*\.service\|.*\.venv)' src/deploy/README.md` | Cả hai `WorkingDirectory=/home/agent/supervisor/src`; `ExecStart` khác nhau ở `server.py` và `setup_worker.py`; `src/deploy/README.md:287:## Rollback runtime từ ...`. |

## Điều KHÔNG XÁC ĐỊNH / câu hỏi cần con người

- KHÔNG XÁC ĐỊNH mức độ triển khai hay giám sát độc lập của Reviewer Worker trên hệ thống thật. Source cho thấy giao thức MCP và entry point; kho ghi hai unit cho server và setup worker.
- KHÔNG XÁC ĐỊNH tên package đích và chính sách cho import giữa các package. Cây trên là cấu trúc hiện trạng, các mục placement là dữ liệu đầu vào, chưa phải chỉ định di chuyển.
- Xác nhận hai authority dữ liệu cần tồn tại lâu tới đâu và đâu là tiêu chí kết thúc transition để quyết định hợp nhất hay duy trì adapter riêng.
- Giới hạn và thời lượng: khảo sát tĩnh trong khoảng 3–5 phút, dựa trên Git index và mã tracked của baseline. Một lệnh dùng glob kiểu Bash bị PowerShell/Windows từ chối, đã đổi sang `rg ... tools -g '*.py'`. Không chạy test, build hoặc ứng dụng. Chỉ viết file vai này.
