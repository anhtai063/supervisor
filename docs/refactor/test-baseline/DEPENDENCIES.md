# Bước 6 — Báo cáo phụ thuộc của test

Kế hoạch trước khi sửa là đọc chủ sở hữu từ module-map, phân tích AST mọi scope, quan sát import động khi chủ động bật, ghi nhận marker và truy cập dữ liệu, xuất vị trí theo nhóm sở hữu. Kiểm tra bằng các ca riêng cho công cụ và cổng kiến trúc. Không thay đổi CI, test hiện có hoặc trạng thái pass/fail theo số vi phạm.

## Cách chạy từ gốc repo

```sh
python -m tools.testdeps.report --output docs/refactor/test-baseline/dependencies.csv
python -m pytest -p tools.testdeps.runtime tests/architecture
```

Lệnh đầu phân tích mã nguồn, không import hoặc chạy test. Bỏ `--output` để đọc CSV trên stdout. Có phát hiện vẫn trả mã 0. Lỗi đọc file, phân tích cú pháp hoặc ghi báo cáo vẫn là lỗi công cụ. Lệnh sau chỉ bật quan sát cho phiên pytest được chọn. Có thể thay đường dẫn bằng một file test. Không tự bật trong conftest hoặc CI.

## Kết quả tĩnh

[CSV chi tiết](dependencies.csv) có 346 dòng theo chủ sở hữu, file, dòng, luật và đích. Mỗi tên import tính riêng. Một lời gọi có thể liên quan đến một import đã ghi nhận.

| Nhóm | Dòng |
|---|---:|
| System | 262 |
| Support | 30 |
| Verification | 27 |
| E2E | 12 |
| Access | 8 |
| Bootstrap | 4 |
| Project | 2 |
| MCP tool | 1 |

336 dòng về import gồm 235 truy cập nội bộ module khác, 83 import Bootstrap và 18 phụ thuộc helper chung. 10 lời gọi khởi tạo cần xem xét riêng vì kiểu dữ liệu như VerifyResult không chứng minh có dựng dịch vụ thật. Không tự thêm ngoại lệ.

## Cách hiểu kết quả

- Phân tích cả nhánh điều kiện, import cục bộ, tương đối và import động có tên cố định. Domain chỉ dùng Domain của chính nó. Application thêm Application, api và testing. Infrastructure thêm Infrastructure và testkit. Interface thêm Interface trên Application. Contract chỉ dùng api. System và E2E dùng api và testing liên module. Chỉ tests/bootstrap/ được miễn luật import Bootstrap. Chưa có danh sách helper được miễn.
- module-map.toml hiện chưa khai báo depends_on. Tạm dùng các tầng thấp hơn và ops_may_import làm giới hạn trên. api và testing nhận diện theo tên đường dẫn. Test chưa chia lớp không được suy đoán lớp. Cần xác nhận bề mặt API và quan hệ thực trước khi cân nhắc chặn.
- Quét ngược import từ production vào test, testkit vào nghiệp vụ, import giữa file test, marker tài nguyên trực tiếp ở Domain và Application. Chủ bảng tạm theo [khảo sát writer](ARCHITECTURE.md). SQL ghép động, tên bị gán lại, factory, marker gián tiếp và fixture bắc cầu có thể bị bỏ sót.
- Plugin chỉ quan sát import thành công do file trong cây tests trực tiếp gọi. Không bao phủ tiến trình con, alias đã lưu trước khi bật hoặc mọi import bắc cầu. Kết quả runtime hiển thị riêng, không cộng vào CSV.

## Kiểm chứng Windows

Chạy lệnh quét trên và `python -m pytest -p no:cacheprovider -p no:randomly -p tools.testdeps.runtime -q --tb=short tests/architecture`. Ba ca cũ vẫn đạt như Bước 5, sáu ca mới đạt. Tổng 9 đạt, 0 lỗi, 0 bỏ qua trong 11,56 giây. Một import động cố ý trong test công cụ được báo nhưng pytest trả 0. Không chạy full suite hoặc Linux. Không di chuyển file, sửa logic, assertion cũ, baseline, module map hoặc production. Chưa commit, push. Phiên không có công cụ Supervisor MCP.

## Nhật ký phân công

| Vai trò | Phạm vi | Kết quả |
|---|---|---|
| imports6 | tools/testdeps/imports.py | AST và luật import |
| signals6 | tools/testdeps/signals.py | Marker, SQL và lời gọi khởi tạo |
| runtime6 | tools/testdeps/runtime.py | Plugin pytest tùy chọn |
| check_step6 | Review độc lập | Phát hiện miễn trừ Bootstrap quá rộng, PASS sau khi sửa và kiểm tra lại |
| Agent chính | report.py, test_test_dependencies.py, tích hợp và báo cáo | Thu hẹp ngoại lệ Bootstrap trong imports.py và signals.py, kiểm tra diff, chạy cổng, tái tạo và đối chiếu CSV |
