# R1.1 Remediation Report

## 1. Baseline và Git status

- HEAD và baseline R0.1 tại preflight là `22412a9ce94ba53752bab913985efe8134f919c9`. Index trống. Working tree trước sửa khớp tập thay đổi của independent review. `.pytest-tmp-20261204-221508/` là artifact có sẵn. Test mới dùng temp ngoài repository.
- Sau remediation, HEAD và index vẫn như preflight. Chín file trong mục 4 và báo cáo này là thay đổi R1.1. `git diff --check HEAD` exit 0, kiểm whitespace riêng cho các file mới không báo lỗi.
- Đối chiếu Architecture Baseline, thiết kế, hai báo cáo R0.1/R1, independent review, ADR và runbook. Không tìm thấy `AGENTS.md` ở workspace, các thư mục nguồn liên quan hoặc hai thư mục cha trực tiếp. Không tạo file thay thế.
- SHA-256 của `R1_INDEPENDENT_REVIEW.md` vẫn là `8f88f89d2ee4cd77cefdbeb8adbedf0d577928f732c291a8618632ed4d6204c9`. Hash của Architecture Baseline, thiết kế và hai báo cáo implementation/compatibility cũng khớp preflight. Independent review giữ nguyên verdict FAIL của lần review đó.

## 2. PO authorization

- **DEC-R1-001** phê duyệt Conservative Cutover Guard.
- **DEC-R1-002** phê duyệt khắc phục H01, M01–M04 và L01, yêu cầu regression và independent re-review.
- PO-01–PO-08 và ARCH-001–ARCH-004 tiếp tục áp dụng. R1.1 vẫn dùng SQLite rollback journal DELETE, synchronous FULL, foreign keys và transaction ngắn. Schema giữ bảy bảng R1, MCP v1 và precedence của hard rules. Biên approval của caller/host tiếp tục độc lập với storage và LLM.

## 3. Finding closure matrix

| Finding | Root cause và bằng chứng trước sửa | Remediation và bằng chứng sau sửa |
|---|---|---|
| **H01 — Budget** | Legacy rollover thay thế counter local trước đó. Import gán count còn nhìn thấy vào ba ngày UTC. Test đỏ thực hiện được **6** reservation ở limit 7 trong bucket UTC đã dùng hết quota. | Lưu cutoff và count quan sát riêng, chặn bucket có usage legacy không đối soát ngay trong transaction. Test cùng fixture cấp **0** lượt bổ sung. Kiểm UTC±offset, offset có phút, trước/đúng/sau midnight, count 0/bằng/vượt limit, trường thiếu/malformed, restart, retry, concurrent reserve, clock rollback, đổi limit và gateway fallback. [Importer](src/legacy_migration.py#L107) · [Reservation](src/storage.py#L247) |
| **M01 — Repeat counter** | Import chỉ so watermark. Fixture pass/continue có counter cũ đi qua apply. Test đỏ báo thiếu exception đối soát. | Tái dựng session cuối từ verifier status, chữ ký lỗi, pass reset và skipped terminal rules. Test xác minh counter lệch lên/xuống, signature sai, thiếu bằng chứng, lỗi lặp/đổi signature, STOP/self-report/max rounds và rollover. Dữ liệu lệch trả lỗi trước publish. [Repeat validation](src/legacy_migration.py#L91) |
| **M02 — Startup recovery** | File authority xuất hiện trước khi schema commit. Test process exit bắt gặp file authority ở điểm trước commit. Hai checkpoint publish chưa tồn tại trong đường chạy cũ. | Dựng staging, commit, kiểm schema/checksum/integrity/FK rồi publish no-overwrite. Ba test subprocess qua checkpoint trước commit, trước publish và sau publish. Cạnh tranh hai initializer, authority hỏng, DB v1 và legacy chưa import đều được kiểm. [Initialization](src/storage.py#L115) |
| **M03 — Backup durability** | Directory rename trả thành công dù thiếu bước đồng bộ metadata. Test đỏ inject lỗi sync parent mà backup vẫn trả thành công. | Flush và kiểm DB/manifest, quarantine qua rename no-overwrite, đồng bộ metadata theo platform rồi mới báo thành công. Test thứ tự, sync file/thư mục, rename/collision, parent sync, marker release, process exit trước/sau publish, retention, checksum/restore và writer trong Online Backup. [Backup publication](src/storage_admin.py#L104) · [Platform](src/publication.py#L10) |
| **M04 — Diagnostics** | Ba test đỏ qua Verifier thật ghi sentinel output, URL Git và exception chain vào WARNING hoặc ERROR. | Log theo code/phase/exit code/timeout, bỏ raw stdout/stderr, exception text và traceback khỏi operational log. Ba test xanh giữ live v1 diagnostic, đảm bảo sentinel vắng trong log, SQLite và JSONL. [Verifier diagnostics](src/verifier.py#L56) |
| **L01 — Runbook** | Test chạy lệnh trích từ runbook cũ, fail `cutover_boundary_unverified` vì thiếu cutoff. | Cập nhật nguồn audit, status/digest, guard, các nhánh STOP, recovery và verification. Test chạy nguyên lệnh docs với hai bản sao ngoài repo, kiểm `dry_run_ok`, `imported`, `already_imported` và checksum ổn định. [Runbook](src/deploy/R1_STORAGE_RUNBOOK.md) |

Các dòng trên là kết quả đóng finding ở lượt remediation. Independent re-review vẫn là acceptance gate riêng.

## 4. Files changed và implementation

| File | Vai trò R1.1 |
|---|---|
| [src/legacy_migration.py](src/legacy_migration.py) | Validate cặp budget, bằng chứng cutoff, repeat counter, ghi metadata guard từ snapshot và so cutoff khi retry. |
| [src/migrations/002_cutover_guard.sql](src/migrations/002_cutover_guard.sql) | Bốn cột có cấu trúc trên `legacy_imports`. |
| [src/storage.py](src/storage.py) | Schema v2/checksum chain, validate DB, staging initialization và atomic guard check. |
| [src/publication.py](src/publication.py), [src/storage_admin.py](src/storage_admin.py) | Giao thức filesystem cho backup, restore/retention nhận diện pending, thêm tham số cutoff cho migrate. |
| [src/verifier.py](src/verifier.py) | Diagnostic structured và giữ các trường v1 trả qua MCP. |
| [src/tests/test_storage.py](src/tests/test_storage.py) | Regression cho sáu finding, version cũ, failure injection và lệnh trong runbook. |
| [src/DECISIONS.md](src/DECISIONS.md), [src/deploy/R1_STORAGE_RUNBOOK.md](src/deploy/R1_STORAGE_RUNBOOK.md) | ADR version/compatibility và các bước vận hành. |

## 5. Regression và full-suite evidence

Môi trường Windows, Python 3.14.1, SQLite 3.50.4, pytest 9.0.3. Hai lượt full chạy từ `src` qua cơ chế approval chính thức. Dùng `PYTHONDONTWRITEBYTECODE=1`, `python -B -m pytest -q -p no:cacheprovider --basetemp $r11Temp`. Mỗi lượt có thư mục temp riêng.

| Lượt | Kết quả |
|---|---|
| Pre-remediation | **187/187 PASS**, 156,80 giây, exit 0, hai deprecation warnings websockets/Uvicorn đã biết. Temp `supervisor-r11-baseline-d18ff586637748d49a96364229676289`. |
| H01 targeted | 1 test đỏ tái hiện 6 lượt, sau sửa nhóm budget/guard/cutover/schema **37 PASS**. |
| M01 targeted | 1 test đỏ do import sai đi qua, sau sửa nhóm repeat/legacy/budget/guard/cutover **51 PASS**. |
| M02 targeted | 3 test đỏ ở ba checkpoint, sau sửa nhóm initialization/restart/authority/schema **11 PASS**. |
| M03 targeted | 1 test đỏ khi bỏ qua parent sync, sau sửa nhóm backup/restore/retention **12 PASS**. |
| M04 targeted | 3 test đỏ lộ sentinel, sau sửa nhóm Verifier diagnostics/secret sentinel **4 PASS**. |
| L01 targeted | 1 test đỏ dùng lệnh docs cũ, sau sửa **1 PASS**. |
| Storage suite sau tất cả sửa đổi | **94/94 PASS**, 8,93 giây. |
| Full sau remediation | **259/259 PASS**, gồm 72 ca mới, 159,31 giây, exit 0, hai deprecation warnings như baseline. Pytest không báo skip hoặc xfail ở hai lượt full. Temp `supervisor-r11-full-37ebc3b09f2c4174bb72531e7182e638`. |

## 6. Budget invariant và guard lifecycle

Cutoff do Ops xác nhận từ drain/service audit với đồng hồ đồng bộ và offset của legacy Linux service. Đó là upper bound loại trừ cho reservation legacy, ở sau mọi lần reserve có thể xảy ra. Import kiểm timezone offset hiện diện, cutoff không ở tương lai và cutoff phải sau toàn bộ timestamp history. Ngày local cuối của counter không được vượt ngày local của cutoff. CLI dừng nếu bằng chứng đầu vào thiếu hoặc mâu thuẫn. Tính đúng của chứng cứ drain là điều kiện vận hành và không thể suy ra từ state/history.

`first_safe_utc_day` bắt đầu tại UTC midnight ở hoặc sau cutoff đã xác minh. Nếu cutoff nằm trong ngày, ngày đó và mọi ngày trước đều bị guard. Nếu cutoff đúng midnight, bucket bắt đầu ngay tại mốc đó chỉ an toàn khi audit chứng minh không có reservation tại mốc hoặc sau mốc. Việc chặn cả ngày quá khứ giữ invariant nếu đồng hồ lùi. Ops phải xác minh đồng hồ runtime trước cutover và dừng intake khi nghi ngờ clock nhảy.

Actual legacy count chỉ được giữ như số quan sát cho một ngày local. Phần usage mất qua rollover vẫn unknown. Không chèn số lượt giả vào `llm_budget_days`. Guard độc lập với limit và được đọc trong cùng `BEGIN IMMEDIATE` với cập nhật counter. Dry-run diễn tập trong DB tạm, apply chốt cutoff/guard cùng import, retry cùng digest/cutoff trả metadata cũ, retry với cutoff khác bị từ chối. Guard tồn tại qua restart và cấu hình quota mới. Fallback v1 `daily_strong_budget` giữ verdict từ hard rule và bỏ qua gateway.

## 7. Initialization recovery evidence

Subprocess thoát bằng `os._exit` sau DDL trước commit, sau commit/validation trước publish, hoặc ngay sau publish. Hai điểm đầu giữ final path vắng. Điểm cuối giữ authority hợp lệ. Sau restart, cả ba DB đều validate được. Staging sót được giữ ngoài authority và không tự promote. Hai initializer tạo staging đồng thời, chỉ một publish thắng, sau đó cả hai mở cùng authority. Round và reservation đã chốt tồn tại qua lần mở lại. File authority rỗng, file corrupt, schema v1 hoặc DB không đúng checksum bị dừng và giữ nguyên.

## 8. Backup durability theo platform

- **Linux** dùng file fsync, directory fsync trên staging, `renameat2(RENAME_NOREPLACE)` và đồng bộ cả source parent lẫn destination parent. Marker pending đã có trong staged directory trước publish. Công cụ release marker sau khi parent entry đã đồng bộ, rồi đồng bộ thư mục snapshot. Lỗi sau rename được báo chưa xác nhận, snapshot pending bị loại khỏi restore/prune. [Linux rename(2)](https://man7.org/linux/man-pages/man2/rename.2.html) · [Linux fsync(2)](https://www.man7.org/linux/man-pages/man2/fsync.2.html)
- **Windows** đồng bộ file và dùng native `MoveFileExW(MOVEFILE_WRITE_THROUGH)` cùng volume, không bật overwrite. Windows không dùng POSIX directory fsync. Test Windows đã chạy native rename, kiểm collision, process exit và failure injection. Các test đồng bộ giả lập chứng minh thứ tự và phản ứng lỗi. [Microsoft MoveFileExW](https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-movefileexw)
- Retention giữ bản xác minh tốt gần nhất ngay cả khi quá 30 ngày nếu chưa có bản thay thế hợp lệ. Restore kiểm version, checksum trên đúng bytes sắp publish, integrity, FK và từ chối overwrite. Nhật ký job chỉ được đánh dấu thành công trên exit 0 cùng stdout hợp lệ. Chưa thử mất điện vật lý hoặc Linux filesystem mục tiêu.

## 9. Security sentinel results

Test chạy Verifier thật, inject ở ranh giới gọi Git để tạo fetch fail chứa raw output/remote URL và lỗi internal/cleanup có chained exception. Sau sửa, WARNING/ERROR còn mã và pha, fetch warning còn exit code và timeout. Không có sentinel trong operational log, SQLite hay JSONL. MCP v1 vẫn giữ nội dung chẩn đoán live mà authorized caller nhận. Safety Validation, authentication, hard-rule priority và approval policy tiếp tục theo baseline.

## 10. Schema, ADR và runbook

Schema SQLite v2 áp dụng `001_r1.sql` nguyên bản và `002_cutover_guard.sql` trên staging mới, rồi kiểm từng checksum và `user_version`. Bảy bảng R1 vẫn là toàn bộ schema nghiệp vụ. Phiên bản pre-acceptance v1 thiếu cutoff đáng tin cậy nên bị từ chối fail-closed. Nếu có DB v1 đã ghi, cần giữ DB/journal để PO/Ops duyệt cách bảo toàn dữ liệu offline. Không chạy upgrade tự động hay ghi đè. Runbook ghi kiểm cutoff, đối soát hash/stdout, mismatch repeat state, staging vs authority, publication pending, platform capability và Linux checklist. [ADR](src/DECISIONS.md) · [Runbook](src/deploy/R1_STORAGE_RUNBOOK.md)

## 11. Performance observations

Đo một lượt fixture Windows với 50 round, DB 90.112 bytes. Khởi tạo mới **38,44 ms**, mở lại kèm validation **6,18 ms**, đọc context và finalize tuần tự **15,33 ms median / 18,99 ms p95**, backup **48,42 ms**, restore **16,96 ms**. DB phục hồi khớp cả 50 round. Phép đo chỉ bao gồm đường xử lý storage. Startup/backup có integrity scan nên cần đo lại theo dung lượng thực.

## 12. Remaining risks và recommendation

- Linux full regression, singleton service ownership, synchronized clock, local filesystem support, backup ngoài failure domain và restore drill production còn là deployment gates. RPO ≤ 24 giờ và RTO ≤ 30 phút chưa được kiểm chứng.
- Review độc lập nên tập trung vào chứng cứ cutoff, ranh giới midnight, fail-closed schema v1, trạng thái backup pending và parity của live MCP v1. Fallback cleanup descendant Windows vẫn thuộc gate chuyển tiếp trong Architecture Baseline.
- Dừng tại acceptance gate để independent re-review và PO quyết định. Không stage, commit, push, deploy, restart Supervisor, đổi Linux runtime, migration production, chỉnh sample-pilot hoặc chuyển sang R2.
