# Giai đoạn 0 · Supervisor SaaS, Mediate và Local

**Đề xuất ngày 16/12/2026: chưa sang Giai đoạn 1.** Hồ sơ này chỉ khảo sát hệ thống cũ và thử scaffold. Các cơ chế bảo đảm trong bảng invariant là đầu vào để thiết kế, chưa phải contract đã được duyệt.

| Hạng mục | Kết quả và phần còn mở |
|---|---|
| [Danh mục dữ liệu](data-inventory.md) | Biên bản vận hành ghi 2 bare clone ở production, 10 bare clone và 3 checkout ở staging. Cần bảng ánh xạ clone → instance và repository ID để chốt số repo duy nhất. Đã xác định vị trí một dump production. Phạm vi backup ngoài máy, cache, log forwarding và dữ liệu thực gửi tới LLM vẫn cần đối chiếu. |
| [Invariant](data-invariants.md) | Đã ghi 99 dòng quy tắc, trong đó có 13 dòng cần xử lý riêng. Kiểm tra tĩnh xác nhận 198 tham chiếu file và dòng. Working tree có đủ 001–032. Base commit `01283c583ac5ca6631c3284cd9b9433db2feca27` chỉ chứa 001–029. Ba migration cuối cùng và một phần code/test được dẫn thuộc thay đổi cục bộ có trước. Người review cần cùng snapshot để tái kiểm các dẫn chứng đó. |
| [Scaffold ABP](abp-scaffold-report.md) | Studio CLI 3.0.0 sinh 14 project, package ABP thực tế 10.3.0. Restore qua NuGet.org thành công. Build dừng ở CS2012 do DLL bị khóa. Chưa kiểm chứng đầy đủ package thương mại, test, migration PostgreSQL, PKCE, private_key_jwt và OwnerId. |

**Cần chủ dự án hoặc vận hành cung cấp** bảng định danh repo đã loại thông tin xác thực, danh mục backup/retention và thống kê egress chỉ gồm đích nhận theo môi trường. Cần xác định bản Git nào sẽ lưu các bằng chứng cục bộ 030–032 để chúng còn đối chiếu được sau này. Đề nghị PO cho chạy lại build sau khi Studio CLI hoàn tất Initialize Solution, giữ nguyên D8. D9 yêu cầu duyệt riêng danh sách xóa khi cắt chuyển.

Hai đường dẫn tài liệu đầu vào được yêu cầu chưa có trong checkout. Bản dùng để đối chiếu là hai tệp đính kèm `supervisor-decision-log.md` và `supervisor-architecture.md`, ưu tiên decision log. Không thực hiện Giai đoạn 1.

**Phân công.** Người lập danh mục phụ trách inventory, người khảo sát SQL/code phụ trách invariants, người chạy CLI phụ trách scaffold. Reviewer rà tài liệu và dẫn chứng theo mẫu, kết luận PASS cho báo cáo. Gate D8 còn bị chặn. Agent chính đối chiếu số migration, tình trạng Git, bằng chứng vận hành và tham chiếu trong báo cáo.
