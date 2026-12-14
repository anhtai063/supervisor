# Bước 7 — Ma trận cô lập

Kế hoạch trước khi sửa là kiểm chứng các cạnh production, khai báo depends_on, chạy từng thư mục test module trong tiến trình riêng với giới hạn import, phân biệt thiếu test với lỗi cô lập và lỗi môi trường. Ma trận CI chỉ báo cáo. Kiểm tra bộ chọn theo thay đổi mà không kích hoạt full suite.

## Kết quả trên Windows, Python 3.12 và PostgreSQL 16 thử nghiệm

Chạy từng dòng bằng `python -m tools.testdeps.isolate <module>` trong tiến trình riêng. So với 257 ca Bước 3 (255 đạt, 2 bỏ qua), ma trận có 246 đạt, 2 bỏ qua và 9 bị chặn. Không cộng lượt chạy đối chứng vào tổng này.

| Module | Đạt | Kết quả khác | Giây |
|---|---:|---|---:|
| platform | 7 | | 2,87 |
| policy | 28 | | 1,14 |
| access | 16 | 7 lỗi khởi tạo fixture | 0,91 |
| project | 0 | 2 lỗi trong thân test | 0,45 |
| verification | 133 | 2 bỏ qua như baseline, process groups trên Windows | 118,94 |
| workflow | — | NO_TESTS | — |
| onboarding | — | NO_TESTS | — |
| bootstrap | 25 | 1 cảnh báo Starlette | 40,79 |
| ops | 9 | | 6,11 |
| reviewer | 2 | | 4,63 |
| connector | 26 | CLI và Desktop Connector | 10,90 |

Access gọi migrate_postgres trong test_accounts.py:46. Project lấy đường dẫn migration ở test_project_registry.py:11 và chạy migration ở dòng 27. Cả hai đi qua [tests/support/migrations.py](../../../tests/support/migrations.py#L6), nơi dòng 6 và 12 nhập modules.bootstrap.infrastructure.postgres_migrations. Giới hạn import chặn tại modules.bootstrap. Không thêm Bootstrap vào depends_on để né lỗi. Chạy đối chứng `python -m pytest -q -p no:cacheprovider -p no:randomly --tb=short src/backend/modules/access/tests src/backend/modules/project/tests` đạt 25/25 trong 1,55 giây trên cùng DB. Đã dừng sup0b-pg.

Ưu tiên tách phần chuẩn bị schema khỏi hai nhóm test, sau đó kiểm tra lại các import Bootstrap khác trong Access. Workflow và Onboarding hiện được kiểm tra trong các luồng liên module. Chưa có bằng chứng hai module này tự chạy được.

## CI và chọn phạm vi

- [Workflow](../../../.github/workflows/module-isolation.yml) chạy thủ công đủ 11 nhóm hoặc chọn theo diff PR. Mỗi nhóm có runner và PostgreSQL riêng. Job không dừng các nhóm khác khi một nhóm lỗi. Bước chạy thử chỉ báo cáo, lỗi thiết lập hoặc chọn ma trận vẫn hiện là lỗi CI. Chưa kích hoạt lịch full suite.
- `python -m tools.testdeps.affected src/backend/modules/project/domain/registration.py` trả về bootstrap, onboarding, project, verification, workflow. File test riêng chọn chủ sở hữu. Đầu vào rỗng, tài nguyên chung hoặc chưa rõ chọn cả ma trận module. Không tự chạy System hay E2E. Dùng cả đường dẫn cũ và mới khi đổi tên.
- 20 cạnh import production trực tiếp trong module-map, không thay đổi chủ sở hữu hoặc luật tầng. Chiều ngược dùng chọn nhóm. Chiều xuôi bắc cầu dùng cho phép import. Phụ thuộc SQL, giao thức và subprocess không thể suy ra đầy đủ từ đồ thị này.
- Chặn import trong tiến trình pytest của lệnh isolate. Shared helper vẫn khả dụng và mọi import production qua helper chịu cùng giới hạn. Không phải cách ly vật lý. Không kiểm soát subprocess, file nạp trực tiếp hoặc module có sẵn trong sys.modules. Bảy nhóm chạy được dưới giới hạn này vẫn có thể còn các phát hiện tĩnh của Bước 6.
- `python -m pytest -q -p no:cacheprovider -p no:randomly --tb=short tests/architecture` đạt 36/36 trong 7,92 giây. `python -m tools.testdeps.report` khớp CSV 346 dòng Bước 6. Đã phân tích YAML bằng PyYAML tạm và chạy đoạn chọn thủ công trả đủ 11 nhóm. Chưa kiểm chứng trên GitHub Actions hoặc Linux.
- Không di chuyển file, sửa test cũ, logic production, SQL, STOP, quyền hay baseline. Không chạy full suite. Chưa commit, push hoặc gửi SHA. Phiên không có công cụ Supervisor MCP.

## Nhật ký phân công

| Vai trò | File | Kết quả |
|---|---|---|
| graph7 | module-map.toml, test_dependency_map.py | Đồ thị import và đối chiếu AST |
| runner7 | tools/testdeps/isolate.py | Chạy riêng, ghi nhận import bị chặn và thiếu test |
| selector7 | affected.py, test_affected.py | Chọn theo chiều ngược, 17 ca |
| review_step7 | Review độc lập | PASS cho yêu cầu lỗi test chỉ báo cáo. Workflow hiển thị cả nhóm đạt và nhóm lỗi |
| Agent chính | Workflow, test_module_isolation.py, tài liệu | Kiểm tra diff, 11 tiến trình, đối chứng PostgreSQL, cổng kiến trúc, báo cáo tĩnh và YAML |
