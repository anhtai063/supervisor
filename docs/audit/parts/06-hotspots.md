# 06 — Hotspot và chất lượng

## Tóm tắt

- [SỰ THẬT] Các file Python production lớn nhất là `storage.py`, `verifier.py`, `engine.py`, `setup_jobs.py` và `management.py`. Kích thước là dòng vật lý.
- [SỰ THẬT] Phép đo AST có 46 file production, 531 hàm/phương thức, 17 hàm >50 dòng, 31 hàm >6 tham số và 13 hàm có độ sâu khối >4 theo định nghĩa bên dưới.
- [NHẬN ĐỊNH] Xếp hạng AST và đồng thay đổi là tín hiệu để ưu tiên đọc code, chưa xác lập chất lượng hay ranh giới đích.

## Phát hiện

| ID | Loại | Mô tả | Bằng chứng file:dòng | Tự tin |
|---|---|---|---|---|
| HOT-001 | [SỰ THẬT] | `handle` có 255 dòng, 81 điểm AST và nesting 7. Xử lý login, lỗi, route project và persistence trong cùng callback. | `src/management.py:207–461` | Cao |
| HOT-002 | [NHẬN ĐỊNH] | `Engine` là hotspot vòng đời legacy. `_round` 150 dòng và `_refine` 108 dòng nối verifier, state, policy và provider. | `src/engine.py:153`, `src/engine.py:374` | Cao |
| HOT-003 | [SỰ THẬT] | `Storage` gom SQLite migration/use-case persistence, claim, quyết định, outbox và finalize. `finalize` 82 dòng/12 tham số tính cả self. | `src/storage.py:335`, `src/storage.py:523`, `src/storage.py:599`, `src/storage.py:697`, `src/storage.py:736` | Cao |
| HOT-004 | [NHẬN ĐỊNH] | Verifier là hotspot giao thoa Git, fingerprint, chạy lệnh, abort và cleanup. Đổi lifecycle cần kiểm cả POSIX lẫn Windows. | `src/verifier.py:143`, `src/verifier.py:240`, `src/verifier.py:379`, `src/verifier.py:511`, `src/verifier.py:598` | Cao |
| HOT-005 | [SỰ THẬT] | `_process` managed 112 dòng/48 điểm AST. Lớp nối verification, review, coverage và kết quả. | `src/managed_workflow.py:190–301` | Cao |
| HOT-006 | [SỰ THẬT] | UPDATE tăng STOP generation khi chuyển từ false sang true có hai biểu thức cùng ý nghĩa, ở admin route và managed report storage. Exact-AST check tìm thân hàm giống nguyên văn có 0 nhóm theo bộ lọc. | `src/management.py:428`, `src/managed_report_storage.py:100` | Cao |
| HOT-007 | [SỰ THẬT] | Setup Jobs khai báo `_ctx = threading.local()` ở cấp module rồi `process_next` gán callback cancel, limits và fetch environment. | `src/setup_jobs.py:164`, `src/setup_jobs.py:413` | Cao |
| HOT-008 | [NHẬN ĐỊNH] | Không coi CLI, các rollback/rehearsal hoặc adapter được gọi qua entrypoint là dead code chỉ vì ít import. Reachability toàn bộ chưa xác định. | `src/storage_admin.py:253`, `src/sqlite_pg_rehearsal.py:66`, `src/setup_jobs.py:495` | Cao |
| HOT-009 | [SỰ THẬT] | Trong 79 commit không merge có đường dẫn thuộc scope, Engine/Storage đổi cùng 13 lần, Engine/Server 11, Config/Engine 10, Managed Workflow/Verifier 6. | `src/engine.py:36`, `src/storage.py:335`, `src/server.py:107`, `src/config.py:13`, `src/managed_workflow.py:35`; H2 | Cao |
| HOT-010 | [NHẬN ĐỊNH] | Co-change hỗ trợ ưu tiên nhóm legacy runtime/storage và seam managed/verifier. Commit refactor hoặc commit lớn có thể làm méo tín hiệu. | `src/engine.py:36`, `src/storage.py:335`, `src/managed_workflow.py:190`; H2 | Vừa |

## Số liệu

| Hạng | File Python production | LOC | Hàm/phương thức | Điểm AST | LOC/params/nesting |
|---:|---|---:|---|---:|---|
| 1 | storage.py | 898 | management.py:207 handle | 81 | 255/2/7 |
| 2 | verifier.py | 630 | engine.py:153 _round | 76 | 150/7/4 |
| 3 | engine.py | 519 | isolated_executor.py:53 __post_init__ | 49 | 41/1/2 |
| 4 | setup_jobs.py | 497 | managed_workflow.py:190 _process | 48 | 112/7/4 |
| 5 | management.py | 493 | engine.py:374 _refine | 47 | 108/10/5 |
| 6 | isolated_executor.py | 429 | managed_runtime.py:22 build_managed_router | 44 | 90/6/3 |
| 7 | portal_activation.py | 393 | legacy_migration.py:142 plan_import | 39 | 82/2/4 |
| 8 | managed_report_storage.py | 361 | pytest_diagnostics.py:87 failure_details | 36 | 43/4/2 |
| 9 | server.py | 356 | storage.py:736 finalize | 31 | 82/12/4 |
| 10 | reviewer/reviewer_worker.py | 352 | llm_metrics.py:10 metrics | 31 | 49/1/1 |
| 11 | managed_workflow.py | 326 | tools/clean_python.py:9 main | 29 | 41/0/4 |
| 12 | storage_admin.py | 296 | verifier.py:379 _run_in_worktree | 26 | 66/3/3 |
| 13 | legacy_migration.py | 278 | verifier.py:301 _verify_unlocked | 24 | 52/2/3 |
| 14 | rules.py | 268 | environment_catalog.py:62 load | 24 | 27/2/3 |
| 15 | environment_catalog.py | 268 | history.py:37 safe_history | 23 | 49/1/4 |

| Hạng | Đường dẫn churn | Commit | Hạng | Đường dẫn churn | Commit |
|---:|---|---:|---:|---|---:|
| 1 | src/engine.py | 24 | 11 | src/history.py | 8 |
| 2 | src/server.py | 19 | 12 | src/tests/test_preflight.py | 7 |
| 3 | src/deploy/README.md | 17 | 13 | src/tests/test_isolated_executor.py | 7 |
| 4 | src/verifier.py | 17 | 14 | src/project_routing.py | 7 |
| 5 | src/storage.py | 17 | 15 | src/tests/test_verifier.py | 7 |
| 6 | src/DECISIONS.md | 14 | 16 | src/rules.py | 7 |
| 7 | src/.env.example | 14 | 17 | src/management.py | 6 |
| 8 | src/config.py | 11 | 18 | src/tests/test_management_api.py | 6 |
| 9 | src/managed_workflow.py | 9 | 19 | src/managed_runtime.py | 6 |
| 10 | src/llm.py | 9 | 20 | src/managed_report_storage.py | 6 |

## Lệnh đã chạy

- H1. `Get-Command radon,uvx,pipx,cloc -ErrorAction SilentlyContinue` không thấy các binary. Trên venv Python 3.12, `importlib.util.find_spec('radon')` và `find_spec('pipx')` đều không có. Không cài vào repo.
- H1. `python -B -` qua venv, `git ls-files -z` chọn `.py`, bỏ `src/tests/` và `tools/test_*`. Dùng `tokenize.open`, `ast.walk`, mỗi hàm/phương thức tính riêng, bỏ thân function/class/lambda con khỏi điểm của hàm mẹ. Điểm từ 1 + `if/ifexp/for/while/except/assert` + số toán hạng bool trừ 1 + comprehension/filters + các case sau case đầu. Nesting đếm khối if/for/while/try/with/match. Độ dài `end_lineno-lineno+1`. Tham số gồm positional, keyword-only, biến tham số và self. Tìm trùng với `ast.dump` của thân hàm dài từ 6 dòng. Raw `COUNTS production 46 531 17 31 13`, `(81, 255, 2, 7, 'src/management.py', 207, 'handle')`, `DUP` rỗng. Đây là độ phức tạp proxy, không phải Radon CC/MI.
- H2. `git log --no-merges --no-renames --format=@@%H --name-only HEAD` qua Python stdin, nhóm mỗi commit trên `src/`, `tools/`, `web-admin/`, khử trùng path rồi đếm `Counter` và `itertools.combinations(paths,2)`. Raw code pairs `(engine,storage)=13, (engine,server)=11, (config,engine)=10, (engine,verifier)=9, (engine,llm)=9, (managed_workflow,verifier)=6`. Đồng hạng giữ thứ tự ổn định theo lệnh.
- H3. `rg -n '_ctx\s*=|def set_stop|stop_generation\s*=|def _cleanup' src/setup_jobs.py src/management.py src/managed_report_storage.py src/verifier.py` → `setup_jobs.py:164`, `management.py:429`, `managed_report_storage.py:105`, `verifier.py:598`.

## Điều KHÔNG XÁC ĐỊNH / câu hỏi cần con người

- Radon CC và MI, dead code có điều kiện và độ phức tạp runtime KHÔNG XÁC ĐỊNH. Số liệu static chưa dùng để áp ngưỡng bắt buộc.
- Churn theo lịch sử Git khả dụng, có thể bị ảnh hưởng merge/squash và không đo dòng sửa. Thời lượng vai khoảng 3 phút. Không chạy runtime/test.
