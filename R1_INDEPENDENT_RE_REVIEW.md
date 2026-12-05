# R1.2 Independent Re-review

## 1. Executive verdict — FAIL

R1.1 đã đóng lỗi cấp lại quota của fixture UTC+7, lỗi repeat counter được báo ban đầu và lỗi công bố DB khởi tạo dở. Backup vẫn có cửa sổ cho phép restore hoặc prune một snapshot mà lệnh backup báo chưa xác nhận. Re-review cũng xác nhận credential có thể đi vào phản hồi MCP live, importer chấp nhận một tổ hợp verdict bất khả thi, và startup có thể thay đổi DB v1 cùng journal trước khi từ chối version.

**1 HIGH, 3 MEDIUM, 0 CRITICAL, 0 LOW.** Đề nghị giữ R1 tại PO acceptance gate.

## 2. Scope, HEAD và Git status

- Baseline và HEAD đều là `22412a9ce94ba53752bab913985efe8134f919c9`. Index trống. Rà toàn bộ tracked diff từ R0.1, gồm Verifier và state legacy bị xóa, cùng tám file nguồn/test/runbook untracked thuộc R1/R1.1. Các fixture Git dưới `.pytest-tmp-20261204-221508/` có từ trước và ngoài mã nguồn review.
- Đọc lại Architecture Baseline, Reliability Remediation Design, R1 Implementation Report, Independent Review, Remediation Report, ADR và runbook. Không tìm thấy `AGENTS.md` ở các vị trí workspace và thư mục cha đã kiểm tra.
- SHA-256 của [R1_INDEPENDENT_REVIEW.md](R1_INDEPENDENT_REVIEW.md) là `8f88f89d2ee4cd77cefdbeb8adbedf0d577928f732c291a8618632ed4d6204c9`, khớp fingerprint trước remediation. `git diff --check HEAD` exit 0. Kiểm whitespace cho file untracked thuộc scope cũng sạch.
- Chỉ tạo báo cáo này và fixture tạm ngoài repository. Fixture MCP chạy loopback dưới test harness và chỉ dùng credential tổng hợp. Không truy cập remote Git, gateway hay service production.

## 3. Closure matrix

| Finding gốc | Kết luận | Bằng chứng |
|---|---|---|
| **R1-H01 — Budget** | **CLOSED** với điều kiện cutoff và đồng hồ đáng tin cậy | Fixture UTC+7, count 1 và limit 7 cấp 0 reservation bổ sung. Guard và quota được đọc trong cùng write transaction. Không tạo usage giả hay gọi gateway. Restart, retry, concurrent reserve và đổi limit giữ guard. |
| **R1-M01 — Repeat counter** | **CLOSED** đối với repeat counter | Fixture pass/continue giữ signature và count 1 bị từ chối với `legacy_repeat_counter_mismatch`. Suite phủ sai counter hai hướng, chữ ký lệch, pass reset, lỗi lặp/đổi signature, STOP/self-report/max rounds, rollover và thiếu bằng chứng. Có lỗi migration độc lập về tổ hợp verdict, ghi tại R12-M02. |
| **R1-M02 — Initialization** | **CLOSED** đối với publication cài mới | Subprocess trước commit, trước publish và sau publish, cùng cạnh tranh hai initializer, đã được chạy lại. File tập trung có schema hoàn chỉnh khi publish; staging sót không tự promote, legacy buộc import. Round/budget đã chốt giữ nguyên. Xử lý authority v1 có hot journal ghi riêng tại R12-M03. |
| **R1-M03 — Backup** | **OPEN** | Kiểm tra trước rename, parent sync và collision đã cải thiện. Cửa sổ sau unlink marker vẫn có thể khiến restore/prune sử dụng snapshot chưa nhận xác nhận. Xem R12-M01. |
| **R1-M04 — Diagnostic log** | **CLOSED** đối với operational log và persistence | Fetch, internal và cleanup qua Verifier thật chỉ log mã/pha/exit code/timeout. Sentinel không xuất hiện trong operational log, SQLite hoặc JSONL. Credential qua live MCP là finding riêng R12-H01. |
| **R1-L01 — Runbook** | **CLOSED** | Có nguồn cutoff và điều kiện dừng, guard, dry-run/apply/retry, checksum/status, xử lý trạng thái bất nhất, staging, pending, v1, rollback và Linux checklist. Suite chạy lệnh trích từ docs với fixture thật. Các nhánh liên quan findings mới cần cập nhật cùng remediation. |

## 4. Independent reproduction evidence

| Fixture bổ sung | Kết quả quan sát |
|---|---|
| Legacy UTC+7, một lượt còn quan sát được, limit 7 | 0/7 reservation ở ngày UTC bị guard, limit 999 vẫn bị từ chối sau restart. Không có row `llm_budget_days` trước khi mở bucket. Gateway bị thay bằng hàm fail nếu được gọi và call count bằng 0. Dry-run/apply/retry giữ digest, ngày an toàn và cutoff. |
| Boundary và clock | Ngay trước midnight mở ngày 05/12. Đúng midnight với +05:45 cũng mở ngày 05/12. Sau midnight 1 µs với −03:30 mở ngày 06/12. Cutoff thiếu, thiếu offset, bằng timestamp round cuối hoặc nằm tương lai bị từ chối. Giả lập clock nhảy tới ngày 09/12 làm reservation được phép, lùi về ngày guard thì bị chặn lại. |
| Legacy snapshot bất nhất | Pass/continue với counter cũ bị từ chối. Pass/`all_done`/`continue` với watermark khớp lại được import và tạo context round 2 của session cũ. |
| MCP live có credential giả trong fetch diagnostic | HTTP không có Bearer trả 401. Client có Bearer hợp lệ gọi tool qua MCP thật, nhận `isError=false`, verdict `continue` và credential giả trong `next_instruction`. Log Verifier, SQLite và JSONL không chứa marker credential. |
| Backup sau marker unlink | Child `os._exit(57)` ngay trước final directory sync, stdout không có success. Restore chấp nhận candidate. Trong fixture khác, inject lỗi final sync và lỗi tạo lại marker. Backup trả `backup_publication_uncertain`, restore vẫn thành công và prune xóa 1 snapshot tốt cũ. |
| Schema v1 sạch và có hot journal | v1 sạch bị từ chối, bytes giữ nguyên. Subprocess để lại hot rollback journal của một write chưa commit trên v1. Khởi tạo Storage từ chối version nhưng đã đổi DB về committed image và xóa journal. |

## 5. Findings theo severity

### CRITICAL

Không ghi nhận.

### HIGH

#### R12-H01 — Credential trong Git diagnostic đi thẳng vào phản hồi MCP live

- **File và dòng** [src/verifier.py:155](src/verifier.py#L155), [src/rules.py:188](src/rules.py#L188), [src/engine.py:77](src/engine.py#L77), [src/tests/test_storage.py:755](src/tests/test_storage.py#L755).
- **Evidence** Khi resolve commit thất bại sau lỗi fetch, Verifier chèn raw Git diagnostic vào `log_tail`. Rules đưa tail vào `next_instruction`; Engine chỉ che `llm_key` ở bước trả live. Fixture MCP dùng Verifier thật và inject tại subprocess boundary với URL chứa credential giả. Credential xuất hiện nguyên văn ở client có MCP Bearer. Auth từ chối client thiếu token. Test hiện tại chủ động kỳ vọng raw output trong live response và sentinel vắng ở log lưu trữ, nên suite xanh vẫn có cửa sổ này. Đường truyền raw tail có từ baseline.
- **Impact** Quyền dùng MCP tool có thể làm lộ credential thuộc trust domain Git hoặc infrastructure nếu subprocess đưa chúng vào diagnostic. Phạm vi tác động phụ thuộc quyền của credential và nơi client lưu phản hồi. Fixture dùng credential tổng hợp, chưa ghi nhận bí mật production.
- **Remediation** Với lỗi Git/infrastructure, dựng diagnostic live từ mã lỗi, pha, exit code và hướng dẫn xử lý cố định. Áp dụng chính sách loại credential ở nơi còn cho phép test/build tail đi tới caller. Giữ chữ ký tool, JSON shape và verdict v1. Đổi regression để kiểm cả nội dung live qua MCP với credential giả, đồng thời giữ assertions về nội dung lỗi an toàn.

### MEDIUM

#### R12-M01 — Marker biến mất trước khi backup được xác nhận

- **File và dòng** [src/storage_admin.py:87](src/storage_admin.py#L87), [src/storage_admin.py:118](src/storage_admin.py#L118), [src/storage_admin.py:152](src/storage_admin.py#L152), [src/storage_admin.py:187](src/storage_admin.py#L187).
- **Evidence** Sau sync source/destination parent, backup unlink marker rồi mới sync thư mục cuối. Restore/prune xem marker vắng là đủ để tiếp tục. Nhánh lỗi chỉ thử tạo lại marker, rồi bỏ qua lỗi nếu không làm được. Fixture process exit trong cửa sổ này được restore dù backup chưa báo success. Fixture final sync và marker recreation cùng lỗi khiến CLI path trả unavailable/uncertain, nhưng restore vẫn nhận. Prune sau đó giữ snapshot chưa xác nhận và xóa snapshot tốt đã quá retention. Test marker release sẵn có chỉ inject lỗi sync, nên việc tạo lại marker vẫn thành công.
- **Impact** Có thể loại bản phục hồi được xác nhận cuối cùng dựa trên một snapshot mà job backup vừa báo lỗi. Bằng chứng chứng minh sai trạng thái eligibility trong công cụ. DB và manifest của fixture vẫn qua checksum; chưa có bằng chứng mất bytes sau mất điện.
- **Remediation** Dùng xác nhận dương bền vững làm điều kiện restore/prune, ghi sau các sync bắt buộc. Khi thiếu record xác nhận hoặc trạng thái không rõ, giữ bản tốt trước đó và chỉ cho phục hồi sau đối soát độc lập. Test process exit sau unlink, sync/recreate cùng thất bại, và prune với một bản tốt cũ.

#### R12-M02 — Import kiểm watermark nhưng chấp nhận verdict bất khả thi

- **File và dòng** [src/legacy_migration.py:91](src/legacy_migration.py#L91), [src/legacy_migration.py:164](src/legacy_migration.py#L164), [src/legacy_migration.py:176](src/legacy_migration.py#L176), [src/rules.py:171](src/rules.py#L171).
- **Evidence** Tổ hợp `pass/all_done/continue/hard_rule` với state `open=true`, signature rỗng, count 0 và watermark hợp lệ đi qua import. Context tiếp theo vẫn là session 1, round 2. Baseline `all_done` trả `done` và nhánh terminal này không gọi LLM. Repeat reconstruction kiểm pass/rule rồi reset; ordering và watermark tin verdict legacy như đã ghi, nên không phát hiện mâu thuẫn.
- **Impact** Cutover có thể xác nhận history bị lỗi và tiếp tục session mà luật baseline phải đóng, trái yêu cầu legacy inconsistency fail-closed.
- **Remediation** Kiểm tổ hợp status/rule/verdict/source theo semantics v1 cho mọi dòng, giữ riêng các chuyển đổi LLM thật sự hợp lệ. Đưa discrepancy vào lỗi đối soát và giữ nguyên nguồn. Thêm fixture terminal rule với verdict không tương thích, watermark khớp và trường hợp hợp lệ tương ứng.

#### R12-M03 — Startup thay đổi authority v1 có hot journal trước khi reject

- **File và dòng** [src/storage.py:56](src/storage.py#L56), [src/storage.py:77](src/storage.py#L77), [src/storage.py:155](src/storage.py#L155), [src/tests/test_storage.py:703](src/tests/test_storage.py#L703), [src/deploy/R1_STORAGE_RUNBOOK.md:36](src/deploy/R1_STORAGE_RUNBOOK.md#L36).
- **Evidence** Startup mở authority `rw` trước khi kiểm schema. Fixture v1 có hot journal từ abrupt exit bị từ chối `incompatible SQLite schema`, nhưng SQLite đã rollback lên authority và xóa journal trước khi trả lỗi. Committed image giữ nguyên. Fixture v1 sạch trong suite kiểm bytes trước/sau và vẫn đúng trong trường hợp sạch.
- **Impact** Việc thử startup trên v1 có thể làm mất journal cần cho đối soát offline, trong khi runbook yêu cầu giữ nguyên DB và journal. Đây là rollback tự động của SQLite, không phải destructive schema upgrade hay mất transaction đã commit.
- **Remediation** Xác định authority hỗ trợ recovery trước khi mở ghi. Với DB v1/không xác định và journal, giữ nguyên cặp file và yêu cầu kiểm trên bản sao hoặc bằng cơ chế provenance đã duyệt. Thêm regression cho v1 hot journal đồng thời giữ recovery của authority v2.

### LOW

Không ghi nhận.

## 6. Full regression results

Windows, Python 3.14.1, SQLite 3.50.4, pytest 9.0.3. Chạy từ `src` qua approval chính thức với `PYTHONDONTWRITEBYTECODE=1` và `python -B -m pytest -q -p no:cacheprovider --basetemp $reviewTemp`. Temp riêng là `C:\Users\anhta\AppData\Local\Temp\supervisor-r12-review-d916c02cc0db465fba1bde5b52dd17b9`.

**259/259 PASS trong 199,00 giây, exit code 0.** Không có skip hoặc xfail trong kết quả. Hai warnings là deprecation đã biết của websockets/Uvicorn.

Suite có failure injection sau insert/before session update, ambiguous commit trước và sau commit thật, probe fail, writer contention, stale revision, abrupt exit và MCP storage error. Crash và contention dùng SQLite thật. Các lỗi disk/full và sync backup được inject ở điểm gọi; đây là kiểm orchestration, không phải thử mất điện hoặc lỗi thiết bị vật lý. Backup có ca writer commit giữa Online Backup API trên DB nhiều page. Test docs thực thi migrate dry-run hai lần, apply và retry theo các lệnh được hướng dẫn.

## 7. Budget invariant verification

`reserve_strong_call` dùng `BEGIN IMMEDIATE`, đọc UTC day và guard trước khi đọc/ghi `llm_budget_days`. Limit và concurrent reservation không bỏ qua guard. Usage legacy quan sát giữ theo local day trong `legacy_imports`; cả hai field vắng được biểu diễn bằng NULL khi snapshot hợp lệ, còn thiếu một field hoặc ngày/count sai bị từ chối. Bất kể count bằng 0, bằng hoặc vượt limit, bucket guard vẫn khoá. LLM dùng fallback hiện hành khi reserve trả false. Repeat apply cùng digest và cutoff giữ metadata, cutoff khác bị từ chối.

Code xác minh cutoff có offset, phù hợp thời gian hiện tại và sau history quan sát được. File legacy không chứng minh thời điểm job cuối reserve hoặc service đã dừng. Ops phải chứng minh drain/halt và đồng hồ đồng bộ. Cutoff đúng midnight chỉ an toàn nếu không có reserve ở chính thời điểm đó. Khi clock runtime nhảy về tương lai, guard chỉ nhìn ngày đồng hồ báo và có thể mở sớm so với thời gian thật. Đây là trust boundary vận hành đã ghi ở runbook, cần kiểm trước deployment. Backward jump quay về bucket guard vẫn bị từ chối.

## 8. Schema v2 compatibility review

- `PRAGMA user_version=2`; fingerprint SHA-256 của nội dung SQL đã chuẩn hoá newline ở runtime là `fe982f080bf31ee24b3823ae39dcb59cec822d22d38906c48bcf1cb13f69e717` cho 001 và `f3ba282955f802cfd09e532733cbd5c579e70de59fd64c5948de176d0119de3f` cho 002. Fixture tự băm và so từng row trong `schema_migrations`. 001 khớp nội dung từ review R1 trước; file untracked ở cả hai đợt nên thiếu Git blob baseline để chứng thực hash lịch sử trực tiếp.
- 002 chỉ bổ sung bốn cột cho cutoff, ngày UTC an toàn và cặp local day/count ở `legacy_imports`. Fresh install và legacy import áp dụng cả hai migration trong transaction, so version và migration chain/checksum. Bảy bảng đúng scope, không có request ledger, coverage, outbox hay attempt ledger.
- Backup/restore schema v2 chạy đúng theo manifest/version/checksum, ngoài trạng thái eligibility ở R12-M01. DB v1 sạch bị từ chối và bytes giữ nguyên. Case v1 hot journal là R12-M03.
- Chính sách reject v1 phù hợp các báo cáo cho thấy R1/R1.1 còn trước acceptance, HEAD là R0.1 và không có production migration trong các lượt này. Không kiểm môi trường production và không xác nhận thay Ops rằng chưa có DB v1 đã nhận ghi.

## 9. Backup durability review

Python gọi SQLite Online Backup rồi kiểm schema, integrity, FK và fsync DB. Manifest ghi/flush/fsync và được đọc lại. Marker pending được tạo trước publication. Linux code dùng fsync thư mục staging, `renameat2(RENAME_NOREPLACE)`, sync cả source/destination parent, sau đó release marker và sync thư mục cuối. Windows code gọi `MoveFileExW(MOVEFILE_WRITE_THROUGH)` cùng volume, không bật overwrite, không mô phỏng POSIX directory fsync trong đường native. Suite Windows kiểm collision kể cả đích rỗng, failure trước/sau rename, checksum và giữ snapshot tốt khi marker còn. POSIX được rà source, deployment cần kiểm syscall/filesystem thật. Cửa sổ release marker tồn tại độc lập với việc Linux đã diễn tập hay chưa. [Linux rename(2)](https://man7.org/linux/man-pages/man2/rename.2.html) · [Microsoft MoveFileExW](https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-movefileexw)

## 10. Security review

Operational Verifier dùng error code, phase, exit code và timeout. Test thật inject Git/subprocess cho fetch WARNING, internal ERROR và worktree cleanup ERROR, gồm URL, message, chained exception và traceback. History bền vững dùng allowlist, không có raw proposal hoặc raw diagnostic; export đọc lại persisted metadata. Auth Bearer và compare-digest, Safety Validation của LLM, chữ ký và JSON envelope MCP v1 đều qua luồng cũ. Auth thành công ở MCP không cấp quyền nhận credential Git/infrastructure. Live response vi phạm boundary đó tại R12-H01.

## 11. Baseline assertion audit

| Thay đổi | Kết luận |
|---|---|
| Transport fixtures và host tests | Chuyển data dir sang temp, giữ HTTP status/hostname assertions. |
| Sandbox reader, self-report, STOP, restart, rollover | JSON legacy → SQLite context/history. Assertions giữ rule, verdict, skip và session semantics. Test corrupt legacy đổi kỳ vọng sang startup fail-closed theo PO-02. |
| LLM preview, model, final instruction, masking/truncation | Thay bằng absence và template theo PO-07. MCP live length, verdict, safety rejections, fallback reason, usage và gateway call count giữ. Test `test_llm_cannot_finish` vẫn chấp nhận hai mẫu trong một assertion, các test theo rule kiểm mẫu cụ thể. |
| Prompt recent và repeat seed | Dùng round hợp lệ dãy 1–6 và SHA-1 signature hợp lệ. Giữ kiểm phạm vi năm record, secret masking, hard rules trước LLM. |
| Budget test và legacy fixture | Chuyển thời gian sang UTC theo PO-07; cập nhật từ ba bucket nhân count sang guard theo DEC-R1-001. Test quota v1, retry, restart và ngày mới giữ logic tương đương ngoài cutover. |
| Backup retention và logs trong R1.1 | Retention test thêm backup tốt mới để chứng minh còn xóa bản hết hạn. Lỗi sync marker được kiểm nhưng thiếu đối soát double failure; test log kiểm persistence tốt nhưng assertion raw live có gap credential. |
| MCP failure integration | Thêm lỗi storage trả `isError`, history rỗng. Các assertion MCP v1 gốc còn. |

Kết quả audit là các nhóm assertion đã đổi theo quyết định được duyệt, cùng các khoảng trống đã tái hiện ở mục 5.

## 12. Architecture compliance

- **REV-001/002, PO-01:** Ghi round/verdict/session nguyên tử, context/revision check trong writer transaction. Commit ambiguity chỉ xác nhận marker/write ID và payload hợp lệ qua kết nối mới; fail-closed khi chưa xác nhận. Lock Engine theo process, SQLite giới hạn chờ writer. Verifier/LLM/webhook chạy ngoài write transaction.
- **REV-003/004, PO-02/07:** Digest, duplicate, gap, watermark, cấp quota UTC và atomic publication bảo vệ các đường đã kiểm. R12-M02/R12-M03 giới hạn validation khi import/startup.
- **REV-005, PO-03/04, ARCH-002:** MCP v1 shape, STOP priority, caller approval boundary và LLM safety giữ nguyên. Security của live diagnostic chưa đạt.
- **REV-006, PO-02/05, ARCH-003:** Snapshot export giữ shape đọc được và thứ tự. Runbook phân biệt rollback trước/sau live write và đối soát webhook. Backup chưa đạt eligibility sau release marker. Singleton là deployment gate, SQLite lock bảo vệ ghi dữ liệu trong khi hai owner vẫn có thể cùng chạy external I/O.
- **ARCH-001/004, PO-06/08:** Không triển khai sớm schema/chức năng R2–R6. Không yêu cầu request idempotency, durable outbox, coverage hoặc attempt ledger trong R1.

## 13. Remaining risks và deferred gates

- Linux full regression, filesystem no-replace/directory sync trên host đích, và diễn tập mất điện/restore production còn mở. Mocked fsync và process exit không đo độ bền vật lý.
- Kiểm một active owner, nguồn cutoff/drain, đồng hồ runtime, lịch backup/retention và bản ngoài failure domain trước deployment. RPO ≤ 24 giờ và RTO ≤ 30 phút chưa được xác minh.
- Windows descendant cleanup thuộc R2. Hai deprecation warnings websockets/Uvicorn là rủi ro baseline đã ghi.

## 14. Recommendation cho PO

Giữ verdict **FAIL** và dừng ở acceptance gate. Ưu tiên đóng credential disclosure qua MCP, sửa điều kiện restore/prune và bổ sung validation legacy/v1. Sau remediation, tái chạy các fixture độc lập và full regression. Linux và production operations giữ lịch gate trước deployment đã được PO duyệt.
