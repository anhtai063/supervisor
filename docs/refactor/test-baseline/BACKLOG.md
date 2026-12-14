# Các việc để sau 0A

Danh sách đề xuất, chưa thay đổi test. P1 là nguy cơ bỏ lọt quyền hoặc sai tính toàn vẹn dữ liệu, P2 là khả năng cô lập và bảo trì, P3 là mở rộng phương pháp kiểm thử. Đường dẫn nguồn rút gọn tính từ `src/backend/modules`.

## Kiểm chứng cần thêm ở nhiệm vụ riêng

| Ưu tiên | Đề xuất | Lý do và nơi đối chiếu |
|---|---|---|
| P1 | Ma trận Admin, Viewer, Agent, Reviewer theo project, workflow, token thu hồi, claims (12) | Quyền được áp dụng qua nhiều đường vào, kể cả `bootstrap/interface/project_router.py` và `access/interface/auth.py`. Không suy quyền qua một ca happy path. |
| P1 | Kiểm tra che bí mật xuyên log, lỗi HTTP, command, artifact | Các filter có ngữ cảnh khác nhau. Mở rộng từ `test_credential_vault` và `test_mcp_pytest_diagnostics`, không hợp nhất filter. |
| P1 | Lỗi provider, timeout, delivery lặp hoặc đảo thứ tự, idempotency (5, 6) | Bổ sung tại ranh giới Project và Workflow. Các ca mất phản hồi của Merge không chứng minh mọi consumer có recovery. |
| P1 | Kiểm toán transaction đa chủ, lỗi giữa các lần ghi và khôi phục (8) | Xem bảy nhóm ở [kiến trúc](ARCHITECTURE.md). Phải giữ nguyên khóa, STOP generation, fencing và điều kiện replay. |
| P1 | Frontend kiểm tra đăng nhập, phân quyền, ghép nối, duyệt, STOP | Chưa thấy suite UI riêng. Đặt tại src/frontend khi duyệt, không đưa vào Python tests. |
| P2 | Round-trip DTO/sự kiện có phiên bản, tương thích ngược (4) | Có kiểu Python và digest nhưng chưa có bằng chứng tương thích JSON toàn biên. |
| P2 | Cô lập theo tiến trình và composition, biến môi trường, trạng thái toàn cục (1, 9–11) | Đo độc lập từng module, kể cả cache và fixture autouse. Thiếu import không chứng minh không chia sẻ trạng thái. |
| P2 | Thử contract cho ProjectDirectory và ReportStore sau Bước 7 | Registry và store đang dùng PostgreSQL thật. Chỉ chọn khi có số liệu cô lập và PO duyệt Bước 8. |
| P3 | Property-based và mutation | Tập trung biên manifest, SHA và quy tắc Policy. Cần đánh giá chi phí và duyệt phụ thuộc riêng. |

## Chỉ cân nhắc tách hoặc đổi tên sau Bước 5

| File / hàm | Lý do và ranh giới đề xuất |
|---|---|
| test_isolated_executor.py | 867 dòng. Tách policy, process tree, filesystem, network và cgroup thực. |
| test_storage.py | 760 dòng. Tách SQLite, khôi phục snapshot, nhập PostgreSQL và transaction workflow. |
| test_preflight.py | Tách fingerprint, nâng cấp migration, fencing hàng đợi và MCP đồng thời. |
| test_mp12_acceptance.py | 662 dòng. Đặt tên theo ownership, replay, quota, quyền và coverage. Duy trì truy vết MP12. |
| test_setup_job_limits.py | Tách kiểm tra cấu hình, process POSIX, quota và concurrency DB. |
| test_r13.py | Dòng 26 kiểm đích diagnostic, dòng 78 kiểm snapshot không hợp lệ. |
| test_merge_worker.py · test_durable_merge | 14 kịch bản. Tách theo dispatch, phục hồi, quyền Actions và App nếu setup khác nhau. |
| test_cli_review.py · test_submit_fails_closed | Bảy tình huống ở dòng 160. Tách theo workflow, Git và evidence khi khác điều kiện chuẩn bị. |
| test_engine, test_r15, test_r2/3_integration, test_r6/7_acceptance, test_mp12_limits/shutdown | Đổi theo hành vi và giữ ánh xạ từ ID cũ. Chưa xác minh Tier B thì giữ nguyên vị trí. |

## Danh sách rà soát sunset, chưa có căn cứ xóa

Chưa chạy `--cov-context=test`. Khi được phép khảo sát riêng, đối chiếu context mỗi case với adapter thực, caller trong src và tools, các đường lỗi chỉ một test bao phủ và tài nguyên triển khai. Tách thay tên khỏi loại bỏ. Không dùng kết quả tìm kiếm tên để kết luận mã chết.

| Nhóm | Bằng chứng còn liên quan | Kết luận tạm |
|---|---|---|
| test_sqlite_pg_rehearsal, test_legacy_resources | `ops/infrastructure/sqlite_pg_rehearsal.py:75,142` gọi validate_contents, `sqlite_schema.py` tải schema ngoại tuyến. | Giữ trong khi hỗ trợ chuyển đổi, phục hồi. |
| test_managed_cutover | `tools/import_legacy.py:20–30,45` nối snapshot và cutover của Project, Workflow. | Giữ cho đến khi đường nhập được chính thức ngừng. |
| test_mp12_acceptance, test_mp12_limits, test_mp12_shutdown | `workflow/application/managed_workflow.py:74` giám sát khóa, `workflow/infrastructure/managed_report_storage.py:28,200` khóa và quota, `bootstrap/interface/server.py` quản lý shutdown. | Dù tên cũ, các giao thức được kiểm vẫn hoạt động. |
| test_r2_integration, test_r3_integration, test_r6_acceptance, test_r7_acceptance | Replay, manifest, pilot ngoài repo và phân quyền advisory vẫn đi qua `workflow/application/managed_workflow.py`, `workflow/infrastructure/managed_report_storage.py`. | R6 phụ thuộc bundle, chưa thể xác minh. Giữ cả nhóm. |
| test_llm, test_llm_canary, test_decision_provider | `workflow/application/managed_workflow.py:304,334` gọi apply_delegation và pending_reviews. `workflow/domain/report.py:49` kiểm hành động. | Kiểm tra tên lịch sử và logic managed riêng. |
| test_llm_attempts, test_notification_outbox | `ops/infrastructure/sqlite_snapshot.py` kiểm dữ liệu lịch sử trước khi nhập. | Giữ cùng công cụ ngoại tuyến. |

Các chỉnh sửa hạ tầng như chặn DSN sai, giữ socket, cô lập Git và gỡ import chéo thuộc các bước sau. Không thay đổi trong 0A.
