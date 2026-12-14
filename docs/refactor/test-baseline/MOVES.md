# Di chuyển test theo phạm vi kiểm thử

**Giới hạn Bước 4** — Công cụ báo tên review4 đã tồn tại nhưng danh sách không hiện agent này. Bộ duyệt tự động từ chối tạo reviewer khác vì nguy cơ trùng lượt review. Agent chính tự rà lại diff và bản chụp. Chưa có kết luận độc lập cho Bước 4.

## Bước 3 — Đưa test về module sở hữu

Kế hoạch trước khi sửa là chụp trạng thái sau Bước 2, chuyển theo [bảng phân loại](CLASSIFICATION.md), chỉnh đường dẫn và discovery, đối chiếu assertion và fixture rồi chạy riêng nhóm bị ảnh hưởng. Giữ test hệ thống và E2E cho Bước 4.

Mọi file dưới đây chuyển từ `tests/test_<tên>.py`, giữ nguyên tên. Các dòng backend tính từ `src/backend/modules/`.

| Đích | Tên | Ca |
|---|---|---:|
| platform/tests | command_args | 7 |
| policy/tests/domain | rules | 28 |
| access/tests/infrastructure | accounts | 23 |
| project/tests/infrastructure | project_registry | 2 |
| verification/tests/application và infrastructure | signature ở application, actions_oidc, github_review, managed_verifier, merge_github, pat_review, verifier, verifier_abort ở infrastructure | 135 |
| ops/tests/infrastructure | legacy_resources, llm_attempts, notification_outbox, sqlite_pg_rehearsal | 9 |
| src/cli/tests | cli_device_pairing, cli_review | 16 |
| src/mcp_tool/tests | desktop_connector, reviewer_worker | 12 |
| tests/bootstrap | config, host, managed_mcp, management_headers, ping | 25 |

Đưa `tests/conftest.py` lên gốc nguyên nội dung để fixture áp dụng cho cả hai cây. Cập nhật pytest.ini, tests/isolated.py, README.md và deploy/MP-60-rehearsal.md. Chỉ điều chỉnh cách tìm thư mục ở hai file CLI và managed_verifier. Không sửa production, SQL, phân quyền, STOP hay baseline.

## Kết quả Windows và PostgreSQL riêng

- Kiểm tra tĩnh đường dẫn của 81 file. So với bản chụp trước khi di chuyển, 366 câu lệnh assert giữ nguyên AST. So sánh cả nội dung sau khi chuẩn hóa bốn dòng đường dẫn.
- `python -m pytest --collect-only` giới hạn ở 25 file vừa chuyển. Khớp 257/257 khóa ca và tập fixture với win-pg-collection.json.
- `python -m pytest -q -p no:randomly -p no:cacheprovider --tb=line -rs` với 25 file và tests/test_architecture.py, xuất JUnit XML. 258 đạt, 2 bỏ qua do process groups trên Windows, khớp từng kết quả với runs/win-pg-1.json. Một cảnh báo Starlette về httpx.
- `python -m tests.isolated <module>` chạy riêng platform 7, policy 53, access 44, project 13, ops 15 đều đạt. Verification đạt 71, bỏ qua 2, lỗi 1 tại test_verifier_abort.py:200 khi Git không dọn được worktree. Chạy lại riêng `test_abort_during_a_run_returns_aborted_cleans_the_worktree_and_stops_the_command` đạt 1/1. Chưa xác định nguyên nhân lỗi gián đoạn. Các nhóm có giao nhau, không cộng dồn.
- `git diff --check` và `git diff --cached --check` đều đạt. Đã dừng sup0b-pg. Chưa chạy Linux hoặc full suite. Chưa xác minh đóng gói loại trừ test trong src. Phiên này không có công cụ Supervisor MCP.

Git ghi nhận 26 rename qua git mv. Index riêng chưa chứa đầy đủ thay đổi Bước 1–3 đã kiểm thử. Chưa commit hay push.

## Nhật ký phân công

| Vai trò | Phạm vi | Kết quả |
|---|---|---|
| refs_step3, khảo sát | Tham chiếu tài liệu và CI | Xác định đường dẫn cần cập nhật |
| move_tools, triển khai | CLI và MCP tool | Chuyển 4 file và chỉnh đường dẫn CLI |
| move_verification, triển khai | Verification | Chuẩn bị thư mục, agent chính thực hiện git mv do quyền ghi Git |
| review3, review độc lập | Diff và bản chụp 25 file | PASS |
| Agent chính | Các file còn lại, tích hợp, cấu hình và tài liệu | Tự kiểm tra diff, AST, collection, fixture, cổng kiến trúc, test chọn lọc và đối chiếu baseline |

## Bước 4 — Tách System và E2E

Kế hoạch trước khi sửa là chụp trạng thái sau Bước 3, chuyển đúng hai nhóm trong [bảng phân loại](CLASSIFICATION.md), cập nhật đường dẫn rồi kiểm tra riêng các ca liên quan.

Giữ nguyên tên từng file từ tests/ theo cột đích của bảng phân loại. Test kiến trúc và Bootstrap giữ nguyên vị trí. Chạy từng nhóm bằng lệnh trong bảng.

| Lệnh | File | Ca | Đạt | Bỏ qua | Lỗi |
|---|---:|---:|---:|---:|---:|
| `python -m pytest tests/system` | 52 | 596 | 552 | 44 | 0 |
| `python -m pytest tests/e2e` | 3 | 7 | 3 | 4 | 0 |

- Chạy chung hai thư mục bằng `python -m pytest -q -p no:randomly -p no:cacheprovider --tb=line -rs --junitxml=moved4.xml tests/system tests/e2e` với XML ngoài repo. Windows và PostgreSQL riêng, 1.189,39 giây. Khớp từng kết quả với runs/win-pg-1.json. Một cảnh báo Starlette về httpx. Đã dừng sup0b-pg.
- Bốn ca E2E bị bỏ qua cần Linux namespaces, hai checkout MP-70, checkout sample-pilot R6 hoặc tín hiệu POSIX. Chưa chạy Linux hoặc full suite.
- Collection giới hạn 55 file, khớp toàn bộ 603 khóa và tập fixture với runs/win-pg-collection.json. AST giữ nguyên 1.598 lệnh assert. So sánh nội dung với bản chụp chỉ khác 12 chỉ số parents ở 9 file để tìm lại gốc repo. Không đổi logic, SQL, phân quyền, STOP hoặc baseline.
- Cập nhật tests/isolated.py, README.md và deploy/README.md. Chạy tests.isolated.main với bộ chọn giới hạn trong bộ nhớ ở các file vừa chuyển. Access 28, Policy 25, Project 13, Ops 7, Verification 16 đều đạt. Đây là 89 ca đã tính trong System.
- Git xác nhận 55 rename R100 trong index. Kiểm tra diff và cached diff bằng --check đạt. Các chỉnh sửa ngoài index vẫn cần đi cùng các bước trước. Chưa commit hoặc push.

### Nhật ký phân công Bước 4

| Vai trò | Phạm vi | Kết quả |
|---|---|---|
| refs4, khảo sát | Tham chiếu và CI | Xác định bộ chọn và lệnh trong runbook |
| sys4, triển khai | tests/system | Chỉnh 10 đường dẫn trong 7 file |
| end4, triển khai | tests/e2e | Chỉnh 2 đường dẫn trong 2 file |
| Reviewer độc lập | Bước 4 | Chưa thực hiện được do giới hạn nêu đầu báo cáo |
| Agent chính | git mv, tích hợp, tài liệu và rà soát | Tự đối chiếu diff, bản chụp, AST, fixture, bộ chọn, JUnit và baseline |

## Bước 5 — Hoàn tất di chuyển và kiểm tra đóng gói

Kế hoạch trước khi sửa là đối chiếu 81 đích, chuyển cổng kiến trúc còn lại, cập nhật lệnh chạy và kiểm tra gói phát hành riêng. Không chỉnh cấu hình build.

- Chuyển tests/test_architecture.py vào tests/architecture/test_architecture.py. Git ghi R100 trong index. So với HEAD, bản làm việc chỉ đổi parents[1] thành parents[2] để trỏ đúng src. Giữ nguyên 12 assert, luật quét và baseline. README.md và AGENTS.md đã trỏ đúng đích. pytest.ini đã quét tests đệ quy.
- Đủ 81/81 file theo CLASSIFICATION.md. Đây là kiểm tra đường dẫn tĩnh. Các liên kết của báo cáo 0A ghi nhận vị trí cũ.
- Chạy pytest qua Python với `tests/architecture -q -p no:cacheprovider -p no:randomly`. Windows đạt 3/3, khớp khóa và fixture trong win-pg-collection.json. Git diff --check đạt. Không chạy full suite hay Linux.
- `python tools/check_test_artifact.py <đường-dẫn>` nhận thư mục, wheel, ZIP hoặc tar. Đạt 9/9 tình huống kiểm tra và hai wheel 1.1.0 thực tế của supervisor_developer_cli và supervisor_connector dựng từ bản sao tạm bằng setuptools 84.2.1. Không quét kho nén lồng nhau hay theo symlink thư mục.
- Backend triển khai trực tiếp từ checkout nên vẫn có test trong cây nguồn. Chưa có artifact backend để xác minh. Đề xuất loại tests/ và testing/ khi tạo gói backend và chạy công cụ trên gói trước phát hành. Chưa thay đổi build hoặc CI. Chưa commit hay push. Phiên này không có công cụ Supervisor MCP.

### Nhật ký phân công Bước 5

| Vai trò | Phạm vi | Kết quả |
|---|---|---|
| gate_refs5, khảo sát | Bảng phân loại và tham chiếu | Xác nhận một file còn lại |
| artifact5, triển khai | tools/check_test_artifact.py | Thêm kiểm tra độc lập bằng stdlib |
| independent_step5, reviewer | Diff Bước 5 | PASS |
| Agent chính | Di chuyển cổng, README.md, AGENTS.md, báo cáo | Tự kiểm tra diff, 81 đích, fixture, cổng và hai wheel |
