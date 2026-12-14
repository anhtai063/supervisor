# Bước 8 — Thử nghiệm cô lập hai port

Kế hoạch trước khi sửa là tách khởi tạo dữ liệu khỏi Bootstrap ở nhóm test Access và Project, giữ nguyên SQL và thứ tự khóa. Thử fake và contract dùng chung cho ProjectDirectory và một phần ReportStore. Đo trước và sau cho ca được chọn, chuyển các ca Onboarding thuần, giữ ca tích hợp thật. Chạy riêng nhóm bị ảnh hưởng và cổng kiến trúc, dừng sau báo cáo.

## Kết quả

Chạy `python -m tools.testdeps.isolate <module>` trên Windows với PostgreSQL 16 riêng. Bốn nhóm bị ảnh hưởng đều trả mã 0. Bảy nhóm khác giữ bằng chứng [Bước 7](MATRIX.md), chưa chạy lại trong đợt này.

| Nhóm | Bước 7 | Bước 8 | Giây |
|---|---|---|---:|
| Access | 16 đạt, 7 lỗi | 23 đạt | 3,87 |
| Project | 2 lỗi | 9 đạt | 6,54 |
| Workflow | Chưa có nhóm | 11 đạt | 2,01 |
| Onboarding | Chưa có nhóm | 4 đạt | 0,30 |

- Với `python -m pytest -q -p no:cacheprovider -p no:randomly --tb=short`, chọn test_invalid_commit_never_claims_work và test_stop_precedes_client_blocker_and_verification trong tests/system/test_engine.py trước khi chuyển. 5/5 đạt với PostgreSQL trong 2,32 giây. Sau khi chuyển sang src/backend/modules/workflow/tests/application/test_report_guards.py và bỏ DSN, 5/5 đạt trong 0,32 giây, lượt cuối sau khi chuyển fixture vào conftest đạt trong 0,09 giây. Đo từng lượt, không suy rộng thành mức tăng tốc toàn hệ thống.
- Bốn ca đầu tests/system/test_environment_profiles.py chuyển sang src/backend/modules/onboarding/tests/infrastructure/test_environment_profiles.py. Đạt 4/4 trong 0,34 giây trước khi chuyển. Chạy cả hai vị trí sau khi chuyển đạt 4 và bỏ qua 1 trên Windows do cần POSIX. Linux Python 3.12 đạt 5/5 trong 3,21 giây, có cảnh báo Starlette. Đã dừng container và PostgreSQL thử nghiệm.
- Chọn tests/architecture và tests/bootstrap/test_schema_runner.py đạt 37/37. Chọn tests/system/test_engine.py, cả hai thư mục contract và test_schema_runner.py đạt 19/19. `python -m tests.isolated access` đạt 44/44. Các lượt có giao nhau. Không chạy full suite.
- Đối chiếu AST 4 file gốc test_accounts, test_project_registry, test_engine và test_environment_profiles với các đích. Giữ đủ 23 hàm test, decorator và 80 câu lệnh assert. Không sửa production, SQL, quyền, transaction, khóa, STOP hay baseline. Không commit, push. Phiên không có công cụ Supervisor MCP.

## Phạm vi và chi phí

Hai fake đặt trong thư mục tests của module để giữ nguyên cổng production đang quét testing/. Mỗi port có 3 ca chung chạy trên cả fake và PostgreSQL, tổng cộng 12 ca đạt. Marker postgres chỉ đánh dấu hai lớp contract thật. Không dùng riêng marker này để suy ra toàn bộ test cần DB.

- ProjectDirectory kiểm tra phạm vi workflow, thu hồi quyền và revision nhánh. Thêm một ca ProjectScope dùng memory. Không mô phỏng cấp token hay transaction.
- ReportStore chỉ mô phỏng workflow mới, tuần tự, trước khi kiểm chứng. Contract kiểm tra đăng ký, replay, STOP và claim. Chưa bao phủ dữ liệu nhập cũ, hoàn tất kết quả, writer đồng thời hoặc hết hạn lease. Giữ kiểm thử thật cho các nhánh đó.
- Access ghép các hàm Application với truy vấn và hàm mật khẩu thật ngay trong test. tests/support/schema.py dùng cùng SQL và quy trình migration nhưng phải duy trì thêm một bản thân hàm. tests/bootstrap/test_schema_runner.py so sánh AST và vị trí tài nguyên với production. Test System vẫn dùng migration production. Có thể loại bỏ bản sao khi được phép tách runner kỹ thuật chung khỏi Bootstrap.
- `python -m tools.testdeps.report --output docs/refactor/test-baseline/dependencies-step8.csv` ghi [353 dòng](dependencies-step8.csv), so với 346 ở Bước 6. Access giảm 8 xuống 1, Project tăng 2 lên 5, Workflow thêm 11. Các điểm mới liên quan kiểu dữ liệu Access và Project, ghép adapter, helper và kiểu Domain trong contract. Cô lập import khi chạy chưa đảm bảo mọi truy cập đều qua API công khai.

Đề xuất giữ thử nghiệm ở hai port và giải quyết các phụ thuộc tĩnh này trước khi mở rộng. Chưa bật chặn CI.

## Nhật ký phân công

| Vai trò | Phạm vi | Kết quả |
|---|---|---|
| directory8 | project/tests, trừ test_project_registry | Fake, contract và ProjectScope |
| report8 | workflow/tests và tests/system/test_engine.py | Fake, contract và 5 ca chuyển đổi |
| onboard8 | Hai file test_environment_profiles.py | Tách 4 ca độc lập |
| independent8 | Review chỉ đọc | PASS, lưu ý giới hạn marker postgres |
| Agent chính | Access, test_project_registry, pytest.ini, conftest, schema, test_schema_runner, tích hợp fixture Workflow, báo cáo | Tự chạy 4 nhóm, contract, đối chứng Windows và Linux, cổng kiến trúc, kiểm tra AST, diff và CSV |
