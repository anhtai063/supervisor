# Chuẩn hóa ranh giới kiểm thử sau Bước 8

Kế hoạch trước khi sửa là giữ nguyên CSV 353 dòng, phân loại import, helper và lời gọi khởi tạo. Tách wiring Bootstrap theo chức năng, cung cấp API có tên rõ ràng cho dữ liệu chia sẻ và điểm tích hợp thuộc từng module, đưa hạ tầng thuần vào testkit. Đối chiếu AST, quét lại, kiểm tra các nhóm bị ảnh hưởng và chạy review độc lập. Không sửa logic production, baseline hay nới các luật hiện có.

## Kết quả sau Bước 8

Quét 75 file có phát hiện trong [bản gốc](dependencies-step8.csv) và đối chiếu với [kết quả quét toàn bộ phạm vi tĩnh](dependencies-final.csv) bằng `python -m tools.testdeps.report --output docs/refactor/test-baseline/dependencies-final.csv`.

| Quy tắc | Trước | Sau |
|---|---:|---:|
| cross-internal | 240 | 0 |
| bootstrap-import | 76 | 0 |
| shared-helper | 20 | 0 |
| foreign-constructor-candidate | 14 | 0 |
| contract-api | 3 | 0 |
| **Tổng** | **353** | **0** |

Số 0 chỉ áp dụng cho các quy tắc tĩnh. Test tích hợp vẫn dùng nhiều module thông qua API, helper của chủ sở hữu và Bootstrap. Chế độ báo cáo được giữ nguyên.

## Thay đổi

- Công khai tên cần dùng qua API của module. Đưa factory và điểm thay thế đối tượng khi test vào `testing` của chủ sở hữu. Bổ sung đường dẫn vào module-map, giữ nguyên luật phân tầng. Project cung cấp `registry_with_projects` và `register_context`.
- Chuyển `tests/gitrepo.py` và `tests/support/schema.py` sang `testkit/` ở gốc repo. Điều chỉnh đường dẫn gốc của schema và kiểm tra bằng test Bootstrap. Mở rộng bộ quét tĩnh, theo dõi runtime và phạm vi CI cho testkit. Thêm hai test kiến trúc.
- Chuyển `tests/support/{github,verification}.py` sang `src/backend/modules/verification/testing/{github,execution}.py`. Tách runtime và SHA từ `tests/support/workflow.py` sang `src/backend/modules/workflow/testing/runtime.py`. Fixture PostgreSQL chỉ import khi cần.
- Tách phần lắp ghép trong `tests/bootstrap/` theo actions, administration, listener, migrations, portal, review, routing, runtime và worker. Chuyển 9 ca POSIX từ `tests/system/test_setup_job_limits.py` về `src/backend/modules/onboarding/tests/infrastructure/test_setup_job_limits.py` vì cần truy cập nội bộ.
- Đối chiếu AST với ảnh chụp trước lượt xử lý. 498 hàm test cũ giữ nguyên 1.992 assertion và decorator khi so theo tên hàm, có tính số lần xuất hiện. Không đổi nghiệp vụ production, SQL, transaction, thứ tự khóa, STOP hay phân quyền.

## Kiểm chứng có chọn lọc

Dùng `python -m pytest -q -p no:cacheprovider -p no:randomly --tb=line -rs --junitxml=...` với danh sách file hoặc node ID cụ thể. Các nhóm dưới đây có giao nhau, không cộng dồn.

| Nhóm | Lần đầu | Sau khi chạy lại đúng ca lỗi |
|---|---|---|
| Windows, 68 file bị ảnh hưởng, 3 nhóm PostgreSQL riêng | 675 đạt, 9 lỗi, 50 bỏ qua | 684 đạt, 50 bỏ qua |
| Linux Python 3.12, PostgreSQL 16 | 376 đạt, 4 lỗi, 13 bỏ qua | 380 đạt, 13 bỏ qua |
| Windows kiểm tra cuối, gồm 38 ca kiến trúc | 131 đạt | Không cần chạy lại |

- Windows chạy lại tuần tự 9 ca sau khi gỡ cấu hình Git thiếu giá trị khỏi tiến trình test. Chưa phân lập nguyên nhân từng lỗi. So với `runs/win-pg-1.json`, 666 ca tiếp tục đạt, 50 ca vẫn bỏ qua và 18 ca mới đạt. Linux xác nhận 31 ca bị bỏ qua trên Windows.
- Linux phát hiện helper backup thay nhầm đối tượng. Sửa `ops/testing/rehearsal.py` và cách gọi trong `tests/system/test_storage.py` để thay đúng connect, initialize, validate_contents và publish_new tại nơi sử dụng. Cả 4 biến thể đã đạt. Đối chiếu node ID các lần chạy lại qua XML.
- `python -m tests.isolated <module>` đạt 53 ca Policy, 44 Access, 15 Ops và 13 Project. Nhóm chọn lọc Verification đạt 16 ca.
- Lệnh xác nhận cuối trên Windows dùng `python -m pytest -q -p no:cacheprovider -p no:randomly --tb=short tests/architecture tests/system/test_storage.py::test_backup_failure_preserves_previous_snapshot tests/system/test_credential_vault.py tests/system/test_management_git_credentials_api.py tests/system/test_management_accounts_api.py tests/system/test_reviewer_provider.py tests/system/test_change_review.py`.
- Các nhóm chạy ở những thời điểm khác nhau. Sau chỉnh sửa cuối chỉ chạy lại phạm vi liên quan. Không chạy full suite theo yêu cầu. Đã dừng PostgreSQL thử nghiệm và xóa bản sao pgpass-stage9. Chưa commit hoặc push do index còn trộn các bước trước. Phiên này không có công cụ Supervisor MCP để nộp SHA.

## Chặn vi phạm trên CI

Kế hoạch trước khi sửa là thêm `--check` vào bộ quét, giữ CSV mặc định, chặn lỗi quét và cô lập module trên CI, kiểm tra mã thoát và chạy review độc lập. Chỉ chạy test liên quan.

Trong workflow `module-isolation.yml`, bước chọn module chạy `python -m tools.testdeps.report --check` trước khi lập ma trận. Bộ quét vẫn xuất CSV và trả mã 1 nếu có phát hiện. Chế độ mặc định giữ nguyên giá trị trả về của `main()` sau khi test tương thích phát hiện sai khác. Đã bỏ `continue-on-error` ở bước cô lập. Job `dependency-gate` chỉ đạt khi cả select và isolate thành công. Plugin quan sát runtime tùy chọn vẫn chỉ báo cáo.

- Quét tĩnh đạt, 0 phát hiện. Cả 11 module có đích test. Lệnh `python -m tools.testdeps.isolate platform` đạt 7/7 sau khi dùng thư mục tạm riêng vì sandbox chặn thư mục pytest mặc định.
- `python -m pytest -p no:cacheprovider -p no:randomly -q --tb=line tests/architecture` đạt 42/42 sau sửa, gồm 4 ca CLI mới. Giữ nguyên assertion cũ và luật dependency. Không chạy full suite.
- Chạy đoạn Bash tổng hợp thực tế với 16 tổ hợp trạng thái giả lập, chỉ cặp success/success đạt. Chưa chạy GitHub Actions từ xa, chưa thay đổi branch protection. Workflow vẫn lọc đường dẫn PR nên cần xử lý PR ngoài phạm vi trước khi đặt check bắt buộc toàn nhánh. Không có Supervisor MCP trong phiên này. Chưa commit hay push các thay đổi đang trộn với các bước trước.

## Review trước khi phát hành cổng

Kế hoạch là review toàn bộ diff, kiểm tra khả năng đặt check bắt buộc, tách commit di chuyển thuần và tích hợp, xác minh trên Actions trước khi bật bảo vệ main. Reviewer phát hiện bộ lọc đường dẫn khiến PR ngoài phạm vi không nhận check và CI thiếu xác minh đồ thị dependency. Đã bỏ bộ lọc, chạy test kiến trúc trước khi chọn module và thêm trigger push. Check cho push là `dependency-gate-push`, check cho pull request là `dependency-gate`. Kết quả kiểm tra lại tại máy là 0 vi phạm, 42 test kiến trúc đạt. Không chạy full suite.

## Nhật ký phân công

| Vai trò | Phạm vi | Kết quả |
|---|---|---|
| Implementer boot_boundary | Bootstrap, Onboarding, setup job limits | Tách lắp ghép và chuyển 9 ca về module |
| Implementer testkit_boundary | Git, schema, fixture sandbox, Access và Project | Tách helper dùng chung và chuẩn hóa cách gọi |
| Implementer verify_boundary | Verification, executor, điểm thay thế Access cho Bootstrap | Tách helper theo chủ sở hữu |
| Reviewer review_boundaries | Đọc diff độc lập | Ban đầu FAIL do lộ nội bộ và bỏ qua API Project. PASS sau sửa, xác nhận lại cả backup và testkit |
| Agent chính | API, module-map, Project, Ops, vault, bộ quét và CI | Tích hợp, kiểm tra diff, tự quét dependency, so AST, chạy cổng kiến trúc và test chọn lọc, đối chiếu XML |
| Implementer gate_cli | tools/testdeps/report.py | Thêm tùy chọn kiểm tra |
| Test-writer gate_tests | tests/architecture/test_dependency_gate.py | 4 ca kiểm chứng CLI và CSV |
| Reviewer ci_review | Workflow, CLI và test | PASS, kiểm tra lại tương thích sau sửa |
| Agent chính | Workflow, sửa giá trị trả về mặc định, README và báo cáo | Xác minh bộ quét, 42 test kiến trúc, 7 test Platform và 16 tổ hợp Bash |
| Reviewer full_review | Toàn bộ diff, gồm file chưa theo dõi | FAIL rồi PASS sau hai sửa đổi CI. Review tĩnh, không kiểm từng bản ghi baseline |
| Agent chính | Workflow và báo cáo | Đối chiếu 82 R100, kiểm tra Git diff, chạy lại cổng và test kiến trúc |
