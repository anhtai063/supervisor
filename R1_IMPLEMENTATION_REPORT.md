# Supervisor — R1 Implementation Report

**Gate: PO acceptance · 04/12/2026**

R1 chuyển state và history của MCP v1 sang SQLite. Verdict trực tiếp giữ nội dung và shape MCP v1. Mỗi round lưu verdict nghiệp vụ, mã quyết định và chỉ thị mẫu được chốt cùng session trước khi có thể trả verdict hoặc gửi webhook.

## Baseline và kết quả chạy

| Lần chạy | Kết quả |
|---|---|
| Commit R0.1 cục bộ | `22412a9ce94ba53752bab913985efe8134f919c9`, cha là `344506ea42c10f9265c3448ca45a4f67e2e974cc`. Commit chỉ gồm 9 file được duyệt. |
| Baseline sau commit | **164/164 PASS** trong 148,10 giây, trước khi sửa R1. Python 3.14.1 và SQLite 3.50.4 trên Windows. 2 deprecation warnings hiện có. |
| Kiểm tra storage và LLM riêng | **50 PASS** trong 5,34 giây, gồm test abrupt exit, rollback và migration. |
| Suite R1 cuối | **187/187 PASS** trong 221,25 giây, gồm 164 test baseline và 23 regression R1. Exit code 0, 2 deprecation warnings hiện có. |

Hai lượt toàn suite dùng approval chính thức và thư mục `--basetemp` ngẫu nhiên ngoài repo.

## Thay đổi và schema

| Nhóm | File và trách nhiệm |
|---|---|
| Baseline và ADR | [ARCHITECTURE_BASELINE.md](ARCHITECTURE_BASELINE.md), [src/DECISIONS.md](src/DECISIONS.md). |
| Runtime | [src/storage.py](src/storage.py), [src/history.py](src/history.py), [src/engine.py](src/engine.py), [src/server.py](src/server.py), [src/config.py](src/config.py). Gỡ `src/state.py`; Engine dùng abstraction SQLite cho context, recent, budget và finalize. HTTPX INFO mặc định của service được tắt để tránh log gateway URL. |
| Storage admin | [src/legacy_migration.py](src/legacy_migration.py), [src/storage_admin.py](src/storage_admin.py), [src/migrations/001_r1.sql](src/migrations/001_r1.sql). |
| Vận hành | [runbook](src/deploy/R1_STORAGE_RUNBOOK.md), [tài liệu deploy](src/deploy/README.md), `src/.env.example`, `src/.gitignore`. |
| Regression | [src/tests/test_storage.py](src/tests/test_storage.py), [src/tests/test_report_tool.py](src/tests/test_report_tool.py), `src/tests/conftest.py`, `src/tests/gitrepo.py`, `src/tests/test_engine.py`, `src/tests/test_host.py`, `src/tests/test_llm.py`. |

Schema v1 gồm **schema_migrations, repositories, workflows, sessions, rounds, legacy_imports, llm_budget_days**. Kết nối dùng rollback journal DELETE, foreign keys, synchronous FULL và busy timeout 1.000 ms. Mỗi session/round có khóa duy nhất. Finalize so revision trong `BEGIN IMMEDIATE`, insert round rồi cập nhật session trong cùng transaction. Khi commit báo lỗi, kết nối mới kiểm token nội bộ, lịch sử và watermark của round. Storage chưa xác nhận được trả lỗi MCP. Storage không giữ transaction trong khi verifier, LLM hoặc webhook thực thi.

Budget UTC giữ cơ chế trừ mỗi lượt trước HTTP. Với legacy local day, migration bảo toàn toàn bộ số lượt dùng trên ngày UTC trùng nhãn và hai ngày kề, là phép chuyển bảo thủ để tránh cấp lại quota khi thiếu offset. Quota có thể bị siết tạm thời trong cửa sổ chồng lấn. Runbook mô tả đối soát và rollback. Schema theo đúng Wave R1.

## Failure injection và acceptance matrix

| Tiêu chí | Bằng chứng |
|---|---|
| Atomic finalize, disk failure | Sau insert round, ghi session được ép lỗi `database or disk is full`; cả round và revision đều giữ nguyên. |
| Commit ambiguity | Mô phỏng lỗi trước và sau commit. Chỉ nhánh tìm được token/thông tin round đã commit trả thành công. Probe lỗi trả StorageError. |
| Crash và restart | Sau khi chốt verdict, child process mở write transaction khác rồi thoát đột ngột trong lúc rollback journal còn tồn tại. Khởi động lại SQLite giữ verdict đã commit và loại write chưa commit. |
| SQLite busy và concurrent writer | Writer khóa cạnh tranh phải thoát trong giới hạn test. Hai writer cùng context chốt một round; writer còn lại bị stale context. |
| Budget | Concurrent reservation giữ quota, count sống qua restart và bucket chuyển ở UTC. Legacy count giữ trên cửa sổ chuyển đổi. |
| Migrator | Malformed JSONL, duplicate, ordering gap, watermark sai, budget thiếu ngày và nguồn thiếu đều chặn cutover. Dry-run staging, apply và repeated import đã kiểm. |
| Monitoring | Snapshot JSONL vẫn đúng khi có commit ngay trước lúc công bố file. `show_history.py` đọc được export. |
| Backup và restore | Online Backup, SHA-256/version, integrity/FK, restore refuses overwrite, checksum tamper bị từ chối, prune archive quá hạn. |
| External I/O | Test lấy EXCLUSIVE SQLite lock lần lượt trong Verifier, LLM và webhook. Webhook quan sát round đã chốt. |
| MCP v1 | Suite kiểm verdict shape, STOP và self-report, lỗi build/test, ping lúc verify. Regression storage failure trả MCP `isError` và không có round. |
| Security | Sentinel chuỗi tự do được đưa vào report, commit, log Verifier, LLM payload và model field. Scan DB, log và export xác nhận sentinel không xuất hiện. Approval, rule priority, auth và Safety Validation giữ nguyên. |

Các test baseline quan sát JSON legacy được chuyển sang SQLite. Các assertions preview LLM được chuyển sang kiểm trường bị loại và chỉ thị mẫu theo PO-07, trong khi vẫn kiểm nội dung MCP trực tiếp. Test legacy hỏng chuyển sang kiểm fail-closed theo PO-02. Không dùng skip hay xfail để vượt gate.

## Diễn tập CLI và hiệu năng

Fixture một round, một session và count 7. CLI trả `dry_run_ok` 0,669 giây, `imported` 0,659 giây, `already_imported` 0,616 giây. Digest cả hai file là `c36d62fc7914ef57c5fdf5decb1899289ca5442304eab671832b81aac06b6ef5`. Export cho đúng một round. Backup 0,694 giây, restore 0,734 giây gồm startup Python và validation. Đọc DB phục hồi cho history khớp DB gốc. Fixture test riêng kiểm quota đã giữ nguyên.

50 lần finalize tuần tự trên DB tạm đạt khoảng 13,87 ms ở giữa mẫu và 17,90 ms p95, không tính Git, Verifier, LLM hay network. Đây là số đo công cụ trên Windows với dữ liệu nhỏ. RPO ≤ 24 giờ đối với mất đĩa và RTO ≤ 30 phút cần diễn tập trên Linux với backup ngoài failure domain, lịch và giám sát vận hành. Chi tiết nằm trong [runbook](src/deploy/R1_STORAGE_RUNBOOK.md).

## Blockers, deviations và remaining risks

- Linux full regression là deployment gate bắt buộc. RISK-001 đến RISK-003 được ghi trong Architecture Baseline. Windows fallback timeout toàn bộ descendant thuộc acceptance của R2.
- Review đã thực hiện bằng rà soát diff và failure injection trong cùng phiên. Chưa có reviewer độc lập xác nhận. Chưa thấy finding HIGH/MEDIUM trong phạm vi R1 từ kiểm tra này.
- Fixture transport ban đầu dùng default `DATA_DIR` và tạo DB fixture trống trong `src`. Đã xác minh DB không có rounds, sessions, budget hoặc legacy import, xóa đúng file fixture và chuyển các fixture transport sang thư mục tạm. Thư mục tạm có từ trước được giữ nguyên.
- JSONL export giữ shape nghiệp vụ và thay file atomically. Collector giữ file descriptor dài hạn cần mở lại theo runbook. Backup và export được thử trên đĩa tạm; lịch backup, off-domain copy và downgrade sau ghi được xử lý lúc vận hành.

## Git status và đề xuất nghiệm thu

HEAD là R0.1. R1 gồm các file thay đổi/chưa theo dõi trong bảng, chưa stage hoặc commit. `RELIABILITY_REMEDIATION_DESIGN.md` và thư mục `.pytest-tmp-20261204-221508/` là các mục có từ trước. Không push, deploy, restart, sửa sample-pilot hoặc migration production.

**Đề xuất PO nghiệm thu R1.** Baseline, suite Windows, failure injection, dry-run và restore rehearsal đều đạt. Linux full regression vẫn là deployment gate. Giữ R1 tại acceptance gate và chưa chuyển sang R2.
