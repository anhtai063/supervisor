# Supervisor R1 — Migration, monitoring, backup và rollback

> **Tài liệu lịch sử dành cho R1.** CLI `storage_admin.py` đã ngừng hỗ trợ.
> Với bản hiện tại, dùng [hướng dẫn chuyển SQLite sang PostgreSQL](managed-cutover.md).
> Các lệnh bên dưới chỉ áp dụng cho bản R1 cũ.

Áp dụng khi PO nghiệm thu và **Linux full regression đã PASS**. Các lệnh dưới đây chạy từ thư mục `src/backend` bằng Python của service owner. Diễn tập dùng bản sao hoặc fixture. Thư mục dữ liệu và backup cần ACL riêng cho service owner. Dùng filesystem cục bộ hỗ trợ khóa SQLite và atomic publication cùng filesystem.

## Cutover

1. Xác nhận repo và `DATA_DIR` của cùng một service owner. Dừng intake, drain công việc đã nhận và webhook cũ, rồi dừng service theo lịch đã duyệt. Xác minh không còn tiến trình legacy có thể reserve quota. Sao lưu nguyên cặp legacy ra ngoài failure domain, ghi SHA-256 từng file và giữ audit nguồn. Với cài mới đã xác nhận, để cả hai file legacy vắng mặt và cho R1 khởi tạo DB.
2. Ops ghi `LEGACY_CUTOFF` ở định dạng RFC 3339 với giây và offset `±HH:MM` hoặc `Z`. Đây là **mốc loại trừ** được chứng minh nằm sau mọi reservation có thể có của legacy. Lấy bằng chứng từ audit dừng intake/drain, journal của service, đồng hồ host đã xác minh đồng bộ và cấu hình timezone thực tế của process Linux, gồm override `TZ` nếu có. Dùng offset có hiệu lực tại thời điểm đó. Nếu độ phân giải log khiến thời điểm cuối có thể bằng cutoff, chọn mốc sau khoảng bất định đã được ghi nhận. Không dùng timezone máy development, `mtime` của snapshot hoặc giờ nhập lệnh thay bằng chứng. Nếu thiếu bằng chứng, timezone không rõ, đồng hồ sai lệch hoặc không chứng minh được legacy đã ngừng ghi, dừng cutover và đối soát với PO/Ops.
3. Chạy dry-run trên bản sao. Công cụ kiểm dữ liệu, dựng transaction staging và kiểm integrity/FK. Đối chiếu `source_checksums` với SHA-256 từng file từ bước 1. `digest` là SHA-256 của chuỗi ghép hai digest hex theo thứ tự `state.json`, `history.jsonl`. Đọc `status` trực tiếp từ JSON stdout. Mong đợi `dry_run_ok`, watermark, count, cutoff và `first_safe_utc_day` đúng hồ sơ, cùng source checksums và digest đã ghi. Dry-run không tạo authority, không kích hoạt hay thay mốc guard.

   ```bash
   python storage_admin.py migrate "$STAGING_DATA_DIR" --legacy-cutoff "$LEGACY_CUTOFF"
   ```

4. Khi đã đối soát và service vẫn dừng, chạy dry-run với nguồn cutover rồi apply. Mong đợi `imported`. Nếu callback hoặc stdout mất sau apply, giữ nguyên nguồn và cutoff rồi lặp đúng lệnh apply. Cùng digest và cutoff trả `already_imported` và giữ guard đã chốt. So lại các trường JSON với biên bản dry-run. Trường hợp DB khác, cutoff khác, checksum khác hoặc lỗi schema/integrity cần dừng và đối soát. Công cụ giữ nguyên nguồn và công bố DB đã kiểm dưới cơ chế từ chối ghi đè.

   ```bash
   python storage_admin.py migrate "$DATA_DIR" --legacy-cutoff "$LEGACY_CUTOFF"
   python storage_admin.py migrate "$DATA_DIR" --legacy-cutoff "$LEGACY_CUTOFF" --apply
   python storage_admin.py export "$DATA_DIR" "$DATA_DIR/history.export.jsonl"
   python ../../tools/show_history.py "$DATA_DIR/history.export.jsonl"
   ```

5. Tạo backup sau cutover và xác minh restore trước khi mở intake. Khởi động đúng một service owner khi deployment được duyệt. Smoke test qua MCP `ping`, sau đó chỉ gửi report từ workflow đã được phép. Kiểm round trong export và trạng thái lỗi qua MCP nếu storage không sẵn sàng.

### Conservative Cutover Guard

Legacy chỉ còn count của một ngày local. Count quan sát được lưu cùng ngày local trong metadata import, hoặc `null` nếu cả hai trường vắng mặt trong state hợp lệ. Usage của các local day trước có thể đã bị ghi đè, kể cả khi count hiện tại là 0. Công cụ không cố phân bổ count legacy vào bucket UTC.

Transaction reservation từ chối mọi ngày UTC trước `first_safe_utc_day` và Engine dùng fallback `daily_strong_budget` mà không gọi gateway. Ngày an toàn đầu tiên bắt đầu tại UTC midnight ở hoặc sau cutoff đã xác minh. Cutoff đúng UTC midnight mở bucket bắt đầu tại chính mốc đó vì cutoff loại trừ mọi lượt tại mốc hoặc sau mốc. Cutoff nằm trong một bucket khiến toàn bộ bucket đó bị khóa. Restart, retry import, đổi limit và rollback đồng hồ về ngày bị chặn đều giữ guard. Xác minh đồng hồ UTC trước mở intake. Nếu nghi ngờ legacy còn nhận công việc hoặc đồng hồ nhảy sai, dừng intake và đối soát, giữ nguyên guard.

### Điều kiện dừng và phục hồi initialization

- Dừng với lỗi malformed, duplicate, gap, nguồn thiếu, sai watermark, budget field chỉ có một nửa hoặc ngày/count không hợp lệ. `legacy_semantic_mismatch` chỉ dòng có tổ hợp rule, verdict, verifier status hoặc nguồn quyết định bất khả thi. `legacy_repeat_counter_mismatch` và `legacy_repeat_evidence_invalid` yêu cầu đối chiếu state, signature và chuyển tiếp session. Giữ cả hai file gốc, kiểm với PO/Ops bằng chứng Verifier và terminal rules. Không sửa verdict hoặc counter để chạy qua cutover.
- Tên authority là `supervisor.sqlite3`. `.supervisor-init-*` và `.supervisor-import-*` là staging. Nếu chỉ có staging sót, giữ lại để audit. Với cài mới đã xác nhận và cả hai nguồn legacy vắng, startup mới sẽ dựng staging mới. Nếu có legacy, giữ service offline và chạy lại quy trình import với nguồn/biên thời gian đã xác minh. Không đưa staging sót vào authority bằng cách tự đổi tên.
- Trước startup, xác nhận một service owner, không có writer khác hoặc file replacement, và thư mục dữ liệu có ACL riêng. Startup thử read-only. Với rollback journal hot được SQLite nhận diện, startup sao cặp DB/journal sang scratch và thử recovery trên bản sao. Chỉ khi image sau recovery khớp schema v2, checksums migration, integrity và FK, startup mới mở recovery source và kiểm lại file identity/digest trước lần đọc có thể recovery. Nếu có thay đổi, lỗi read-only chưa giải thích được, sidecar không hỗ trợ hoặc thiếu artifact, dừng. [SQLite result codes](https://www.sqlite.org/rescode.html#readonly_rollback) · [SQLite rollback journal](https://www.sqlite.org/atomiccommit.html#hot_rollback_journals)
- Sau khi đọc và xác minh được v2, startup giữ read transaction và thử SQLite `BEGIN IMMEDIATE` trên kết nối riêng. Nếu lấy được RESERVED lock và identity của DB/journal giữ nguyên, startup chấp nhận cả trường hợp journal non-hot còn sót. Probe rollback mà không ghi dữ liệu hoặc xóa journal. Nếu writer giữ lock, startup dừng. Kiểm tra này không thay thế điều kiện một service owner. [SQLite rollback-mode locking](https://sqlite.org/lockingv3.html)
- Nếu authority là v1, unknown hoặc corrupt, giữ nguyên DB, journal và staging. Chụp hash và bằng chứng filesystem cùng thời điểm khi đã offline. PO/Ops duyệt phương án phục hồi trên bản sao ở môi trường cô lập. Không tự xóa journal, rollback source, upgrade hay thay thế authority. Nếu là cài mới đã xác nhận, có thể dựng v2 ở thư mục khác.

## Monitoring

Chạy export theo nhu cầu hoặc lịch monitoring riêng. Export đọc từ một snapshot và thay file atomically. Collector mở lại file theo path sau mỗi lần export. Một tiến trình `tail -f` giữ inode cũ có thể bỏ qua file thay thế. Dùng tên `history.export.jsonl` để giữ nguyên snapshot legacy. Tool vẫn đọc các trường session, round, verifier, verdict, source, rule, usage và chỉ thị mẫu. Preview LLM, model tự do và log thô nằm ngoài export.

Diagnostic từ Git, build/test và exception chỉ xuất mã cố định, phase, exit code và timeout qua các biên được phép. Dùng mã này để tái hiện lỗi ở môi trường được cấp quyền. Bearer MCP không cấp quyền đọc log hoặc credential của hệ thống khác.

Khi Git không resolve được commit, bộ đếm lỗi lặp dùng chữ ký nội bộ từ mã lỗi và SHA đầu vào đã qua kiểm tra định dạng. Lỗi resolve của hai đầu vào khác nhau được đếm riêng. SHA chưa resolve không trở thành resolved commit và Git output không đi vào diagnostic hoặc chữ ký.

## Backup và restore

- Lịch vận hành dự kiến là mỗi ngày. Backup dùng SQLite Online Backup API rồi kiểm integrity, FK và schema. Format 2 gồm DB, manifest và `confirmation.sqlite3`. Giữ nguyên tên snapshot khi sao sang failure domain khác. Chỉ cập nhật thời điểm backup thành công khi CLI exit 0 và trả JSON có `snapshot`. Prune xét các snapshot xác nhận đủ 30 ngày và giữ bản đủ điều kiện mới nhất.

  ```bash
  python storage_admin.py backup "$DATA_DIR" "$LOCAL_BACKUP_DIR"
  python storage_admin.py prune "$LOCAL_BACKUP_DIR"
  ```

- Trên Linux, công cụ đồng bộ file, staging, rename no-replace cùng filesystem và đồng bộ source parent, backup root và snapshot trước khi ghi receipt. Windows flush file và dùng `MoveFileExW(MOVEFILE_WRITE_THROUGH)` cùng volume, không bật overwrite. SQLite receipt dùng rollback journal DELETE, synchronous EXTRA. Mức đảm bảo tuân theo VFS, filesystem và thiết bị. [Linux rename(2)](https://man7.org/linux/man-pages/man2/rename.2.html) · [Microsoft MoveFileExW](https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-movefileexw) · [SQLite synchronous pragma](https://www.sqlite.org/pragma.html#pragma_synchronous)
- File ledger có thể xuất hiện khi snapshot còn chờ đồng bộ. Trước checkpoint cuối của snapshot, ledger rỗng. Khi ghi confirmation, chỉ receipt được đọc như SQLite transaction đã commit và gắn đúng identity, digest, checksum và version mới có giá trị. Journal hoặc file lạ, receipt thiếu/sai, schema lạ hoặc checksum sai không đủ điều kiện. Crash sau receipt commit nhưng trước stdout có thể để lại snapshot đủ điều kiện. Job đó vẫn chưa ghi nhận success.
- Với `backup_publication_uncertain`, `backup_confirmation_uncertain` hoặc không có stdout xác nhận, không cập nhật mốc success. Bảo toàn bản tốt trước đó. Nếu ledger có journal, lỗi hoặc không xác minh được receipt, giữ nguyên candidate để đối soát và dừng retention liên quan. Tạo backup mới từ authority đã kiểm là đường ưu tiên. Nếu candidate là nguồn cuối, xác minh offline trên bản sao theo PO/Ops, gồm nguồn/time, snapshot identifier, SHA-256, manifest, integrity/FK/schema và watermark. Sau duyệt có thể tạo archive mới bằng công cụ từ bản sao đã đối soát. Không sửa ledger, bỏ journal hoặc coi format cũ là confirmed.
- Bản local phục vụ phục hồi thao tác và xác minh nhanh. RPO mất đĩa ≤ 24 giờ yêu cầu bản đã kiểm tra được sao sang failure domain khác, giám sát thời điểm backup thành công cuối và xử lý khi vượt 24 giờ. Xác minh checksum sau sao chép. Retention 30 ngày cũng áp dụng cho kho ngoài failure domain.
- RTO ≤ 30 phút đo từ lúc tuyên bố sự cố đến khi dữ liệu, quyền, cấu hình và MCP sẵn sàng. Diễn tập theo dung lượng thực tế, gồm truy xuất bản ngoài failure domain, kiểm toàn vẹn, restore, smoke và xác minh verdict. Thời gian restore DB nhỏ chỉ chứng minh đường công cụ. Với crash thông thường, mở DB gốc để SQLite tự rollback journal và giữ các transaction đã commit.
- Restore vào `RESTORE_DIR` mới, đang offline. Lệnh từ chối ghi đè DB. Sau restore, export và đối chiếu watermark trước khi chuyển cấu hình. Giữ lại bản DB cũ phục vụ điều tra.

  ```bash
  python storage_admin.py restore "$RESTORE_DIR" "$SNAPSHOT_DIR"
  python storage_admin.py export "$RESTORE_DIR" "$RESTORE_DIR/history.export.jsonl"
  ```

## Rollback

1. Trước lần ghi R1 đầu tiên, có thể chuyển lại binary và nguồn legacy đã chụp trong cùng cửa sổ dừng service. Bảo toàn SQLite và journal để audit.
2. Sau lần ghi R1 đầu tiên, freeze intake và chụp SQLite trước. Ưu tiên binary tương thích schema và tiếp tục dùng DB authority. Snapshot legacy ban đầu thiếu round và budget mới. Nếu bắt buộc downgrade sang file, đối soát các verdict đã trả, tạo bộ state/history từ cùng một snapshot và đối chiếu mức quota theo local-day trước khi PO/ops duyệt. Rollback sang file là thao tác offline được kiểm tra riêng, nằm ngoài công cụ restore SQLite.
3. Nếu mất đĩa và khôi phục từ backup cũ, đối soát các verdict/webhook có thể đã phát sau thời điểm snapshot. R1 không có request replay hay outbox. Chỉ mở intake khi xác định được watermark và phạm vi có thể mất dữ liệu.

## Linux deployment verification

- Chạy full regression trên Linux mục tiêu, kiểm SQLite rollback journal DELETE, synchronous FULL, foreign keys và quyền của một active owner. Xác minh no-replace, directory fsync, file permissions và publish/restore trên filesystem thật.
- Diễn tập dry-run/apply/retry, guard UTC, reject khi cutoff hoặc counter không xác minh được, staging sót, crash/restart, restore và rollback với fixture offline.
- Kiểm SQLite Online Backup khi có writer, lỗi đồng bộ và snapshot công bố nhưng chưa có receipt. Kiểm retention, khả năng phục hồi từ bản ngoài failure domain và alert khi backup trễ.
- Đo end-to-end RPO/RTO và smoke MCP với dữ liệu đại diện, xác minh export/monitoring và đối chiếu watermark. Chỉ ghi nhận production đạt mục tiêu sau diễn tập và PO/Ops nghiệm thu.
