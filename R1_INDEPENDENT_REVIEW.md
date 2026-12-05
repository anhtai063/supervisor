# R1 Independent Code Review

## 1. Executive verdict — FAIL

R1 chốt round, verdict và session trong cùng giao dịch SQLite. Kiểm tra độc lập phát hiện một lỗi HIGH có thể cấp lại quota tại cutover và các lỗi MEDIUM về kiểm tra legacy, khôi phục khi khởi tạo lần đầu, độ bền của backup và đường log. Kết quả suite Windows được ghi tại mục 6. Các lỗi có bằng chứng riêng ngoài các ca kiểm thử hiện có.

## 2. Scope và baseline

- Baseline và HEAD quan sát được cùng là `22412a9ce94ba53752bab913985efe8134f919c9`. Mốc 164/164 là kết quả baseline đã báo cáo. Index không có thay đổi staged.
- Đối chiếu toàn bộ 15 file tracked thay đổi với baseline, gồm cả `src/state.py` bị xóa. Đọc toàn bộ nguồn mới `src/storage.py`, `src/history.py` qua diff, `src/legacy_migration.py`, `src/migrations/001_r1.sql`, `src/storage_admin.py`, `src/tests/test_storage.py` và các test thay đổi. Đọc các luồng liên quan trong Engine, Verifier, rules, LLM, auth, MCP và unit service.
- Đọc Architecture Baseline, thiết kế khắc phục, hai báo cáo R0.1/R1, ADR và runbook. Không tìm thấy `AGENTS.md` tại root, các thư mục nguồn liên quan hoặc hai thư mục cha trực tiếp. Thư mục `.pytest-tmp-20261204-221508/` đã tồn tại là dữ liệu pytest cũ, ngoài tập mã nguồn R1. 

## 3. Findings

### CRITICAL

Không có finding mức CRITICAL.

### HIGH

#### R1-H01 — Cutover có thể cấp lại quota của ngày UTC đang mở

- **File và dòng** [legacy_migration.py:75](src/legacy_migration.py#L75), [legacy_migration.py:87](src/legacy_migration.py#L87), [legacy_migration.py:174](src/legacy_migration.py#L174), [storage.py:208](src/storage.py#L208), baseline `src/state.py:78–84`.
- **Evidence** Legacy chỉ giữ bộ đếm của local day gần nhất. Ví dụ UTC+7, limit 7. Bảy lượt trước 17:00 UTC ngày 03/12 có thể đã dùng hết ngày local 03/12. Lượt đầu sau 17:00 thuộc local 04/12 và thay thế bộ đếm cũ bằng 1. Sau cutover trong ngày UTC 03/12, importer chỉ charge 1 cho bucket này. Fixture Python độc lập với snapshot `strong_day=2026-12-04, strong_calls=1` xác nhận công cụ cho phép thêm 6 reservation vào ngày UTC 03/12 tại limit 7. Ba bucket bảo toàn bộ đếm còn nhìn thấy. Chúng vẫn thiếu số lượt mất khỏi legacy khi ngày local rollover. Ngoài ra, `setdefault` chuyển snapshot có `strong_day` và thiếu `strong_calls` thành count 0.
- **Impact** Gateway có thể nhận thêm request tính phí trong một ngày UTC đã hết quota. Dry-run hiện báo thành công với snapshot hợp lệ nhưng thiếu lịch sử cần thiết để tính quota.
- **Remediation** Chặn bộ đếm chỉ có một nửa cặp ngày/count. Với ngày UTC có khả năng chứa lượt legacy đã bị ghi đè, dùng log đối soát đáng tin cậy hoặc chặn cấp quota cho bucket chuyển tiếp đến khi qua ranh giới UTC đã xác minh. Nếu chọn cửa sổ cutover, xác định timezone legacy và thời điểm dừng intake để chứng minh trạng thái bảo thủ. Thêm regression qua local rollover và trường hợp cặp budget thiếu một trường.

### MEDIUM

#### R1-M01 — Migrator chấp nhận repeat counter trái với history

- **File và dòng** [legacy_migration.py:65](src/legacy_migration.py#L65), [legacy_migration.py:128](src/legacy_migration.py#L128), [legacy_migration.py:170](src/legacy_migration.py#L170), [rules.py:138](src/rules.py#L138).
- **Evidence** Công cụ kiểm kiểu, giới hạn và cặp signature/count, rồi chỉ so `session/round/open` với dòng cuối. Fixture độc lập có round `pass/next_task/continue` và state cùng watermark với signature 40 ký tự cùng `same_count=1`. Apply trả `imported`; context tiếp theo giữ cả signature lẫn count. Luật baseline reset cả hai sau một round pass.
- **Impact** Cutover chấp nhận dữ liệu legacy trái PO-02. Session mở có thể `blocked` quá sớm hoặc bỏ qua ngưỡng lỗi lặp nếu counter sai theo hướng ngược lại.
- **Remediation** Đối chiếu suffix của session hiện tại theo trạng thái Verifier và signature trong history, áp semantics giữ counter của các luật terminal bỏ qua verify. Chặn discrepancy hoặc chuyển trường hợp thiếu bằng chứng sang đối soát. Thêm fixture watermark khớp nhưng signature/count mâu thuẫn.

#### R1-M02 — Crash trước commit khởi tạo cài mới có thể khiến restart liên tục thất bại

- **File và dòng** [storage.py:101](src/storage.py#L101), [storage.py:111](src/storage.py#L111), [storage.py:117](src/storage.py#L117).
- **Evidence** DB được tạo theo tên authority trước transaction schema. Sau rollback, đường dẫn vẫn tồn tại. Lần startup kế tiếp chỉ validate schema qua nhánh DB đã có. Fixture độc lập tạo DB mới, chạy `initialize` trong transaction rồi đóng trước commit. Mở lại bằng `Storage` trả `incompatible SQLite schema`. Đây là fixture mô phỏng trạng thái sau rollback, còn ca abrupt exit trong suite bắt đầu khi schema và round đã commit.
- **Impact** Restart tự động lặp lỗi trong lần cài mới nếu tạo file thành công rồi mất tiến trình trước commit. Service cần can thiệp thủ công dù chưa có round cần phục hồi.
- **Remediation** Khởi tạo và validate schema trong staging, công bố bằng thao tác từ chối overwrite, sau đó mở authority. Giữ fail-closed cho DB đã tồn tại nhưng không xác định được nguồn gốc. Kiểm crash trước và sau publish.

#### R1-M03 — Backup báo thành công trước khi metadata thư mục được đồng bộ

- **File và dòng** [storage_admin.py:70](src/storage_admin.py#L70), [storage_admin.py:81](src/storage_admin.py#L81), [storage_admin.py:90](src/storage_admin.py#L90), [R1_STORAGE_RUNBOOK.md:32](src/deploy/R1_STORAGE_RUNBOOK.md#L32).
- **Evidence** DB và manifest có flush/fsync. Công bố bằng directory rename rồi trả thành công, thiếu đồng bộ entry bên trong thư mục snapshot và parent đích trên đường triển khai Linux. Atomic visibility của rename và độ bền sau mất điện là hai thuộc tính riêng. Ca backup/restore hiện chỉ kiểm thao tác khi host đang hoạt động.
- **Impact** Sau sự cố nguồn điện, snapshot vừa được báo thành công có thể biến mất hoặc mất entry file. Job theo dõi RPO có thể tính nhầm snapshot cuối có thể restore.
- **Remediation** Đồng bộ thư mục staging và các parent cần thiết theo giao thức rename trên filesystem triển khai. Chỉ báo thành công sau khi công bố bền vững. Thêm kiểm tra thứ tự và lỗi sync, rồi xác thực trên filesystem Linux mục tiêu.

#### R1-M04 — Đường log Verifier vẫn ghi diagnostic ngoài allowlist

- **File và dòng** [verifier.py:117](src/verifier.py#L117), [verifier.py:144](src/verifier.py#L144), [server.py:60](src/server.py#L60), [test_storage.py:278](src/tests/test_storage.py#L278).
- **Evidence** Nhánh fetch lỗi ghi đuôi output Git chưa lọc vào WARNING. Nhánh lỗi nội bộ gọi `log.exception` và đưa message/traceback bên dưới vào log. Các nhánh có từ R0.1 và nằm trong tiêu chí REV-005 về log/exception. Test sentinel thay Verifier thật bằng Mock, nên chỉ kiểm đường lưu/truyền metadata sau Verifier. Bộ lọc INFO của HTTPX trong R1 giải quyết một nguồn log khác.
- **Impact** Diagnostic lỗi có thể lưu URL remote riêng hoặc giá trị nhạy cảm nếu Git hay ngoại lệ phát ra chúng. Kết quả scan sentinel hiện tại không chứng minh an toàn cho các nhánh lỗi này.
- **Remediation** Dùng mã lỗi, pha và exit code cố định trong log vận hành. Thêm sentinel cho fetch fail và exception bằng diagnostic giả lập qua nhánh Verifier thật. Xác nhận test giữ nội dung MCP v1 theo PO-03.

### LOW

#### R1-L01 — Runbook thiếu bước sau khi cài mới bị gián đoạn và nguồn đối soát status

- **File và dòng** [R1_STORAGE_RUNBOOK.md:7](src/deploy/R1_STORAGE_RUNBOOK.md#L7), [R1_STORAGE_RUNBOOK.md:15](src/deploy/R1_STORAGE_RUNBOOK.md#L15), [storage_admin.py:139](src/storage_admin.py#L139).
- **Evidence** Runbook có xử lý staging import sót nhưng chưa có nhánh dừng/đối soát authority trống khi startup bị ngắt. Cụm “Kiểm lại digest và `status`” chỉ rõ trường cần kiểm, nhưng chưa chỉ rõ operator phải đối chiếu `status` trong JSON stdout của lần chạy nào, cùng digest nguồn đã ghi ở bước nào.
- **Impact** Ops có thể quyết định sai giữa retry, giữ file để điều tra và tiếp tục mở intake.
- **Remediation** Ghi rõ output kỳ vọng của dry-run, apply và retry cùng digest. Bổ sung nhánh xử lý authority chưa có schema theo phương án đã sửa cho R1-M02.

## 4. Acceptance criteria matrix

| Check | Kết quả | Bằng chứng và giới hạn |
|---|---|---|
| REV-001 — Transactional integrity | **FAIL một phần** | `BEGIN IMMEDIATE`, re-read toàn bộ context, insert round trước upsert session, FK deferred và commit chung. Khi commit báo lỗi, read mới kiểm write marker, payload, verdict và watermark. Lỗi chưa xác nhận trả MCP error. Verifier, LLM và webhook ngoài giao dịch, webhook chạy sau finalize. Crash sau khi đã có schema giữ verdict. Crash lúc khởi tạo lần đầu còn R1-M02. |
| REV-002 — Concurrency | **PASS có điều kiện vận hành** | Lock Engine tuần tự hóa một instance. SQLite khóa writer, giới hạn busy 1.000 ms mỗi chờ SQLite và bác stale context. Hai owner có thể cùng thực thi Verifier/LLM trước khi một writer bị bác. Service unit và runbook đặt topology một owner, cổng khác hay manual start không có runtime guard. Cần kiểm soát singleton ở deployment. Request idempotency thuộc R2. |
| REV-003 — Migration | **FAIL** | Kiểm duplicate JSON key, round trùng, thứ tự và terminal continuity, UTC timestamp, watermark, cặp file và digest. Staging transaction/validation rồi mới publish không overwrite. Apply so lại digest nguồn, cùng digest trả `already_imported`. Version/checksum lưu trong schema được kiểm lại. Repeat state và budget chưa fail-closed theo R1-M01/R1-H01. Crash lúc apply và competing publication được rà source, chưa có ca process kill trong suite. |
| REV-004 — Budget | **FAIL** | Atomic reserve trước mỗi HTTP/retry, bucket UTC chốt trong lock writer, và count giữ khi restart. Đếm vào ba bucket có thể siết quota hợp lệ, đã được mô tả và có test với count bằng limit. R1-H01 chứng minh phép chuyển vẫn có thể cấp lại quota đã dùng. |
| REV-005 — Compatibility và security | **FAIL một phần** | Tool/signature/JSON string, auth Bearer, precedence STOP và safety decision giữ đường chạy v1. Trường tự do bỏ khỏi persisted history, commit chỉ còn khi khớp resolved OID, output legacy preview đổi theo PO-07. Log/error path còn R1-M04. Schema chỉ có bảng của Wave R1. |
| REV-006 — Operations | **FAIL một phần** | Dùng SQLite Online Backup, validate integrity/FK/schema, restore checksum trên đúng bytes được publish và từ chối overwrite. Retention chỉ xét tên/shape do tool quản lý, export dùng snapshot đổi file atomically và `show_history.py` đọc được. Backup còn R1-M03. Runbook phân biệt rollback trước và sau lần ghi đầu. RPO/RTO production chưa được xác minh. |

## 5. Architecture compliance

- **PO-01 / ARCH-001** — Schema đúng bảy bảng `schema_migrations`, `repositories`, `workflows`, `sessions`, `rounds`, `legacy_imports`, `llm_budget_days`. Từng connection bật foreign keys, synchronous FULL, rollback journal DELETE và có busy timeout. Một repo/workflow có ID cố định theo scope. Singleton là ràng buộc vận hành của service.
- **PO-02 / PO-07** — Đường finalize và view history đã chuyển sang authority SQLite, giữ dữ liệu có cấu trúc và chỉ thị mẫu. Cutover và backup vẫn có các lỗi ở mục 3.
- **PO-03 / PO-04 / ARCH-002** — MCP v1, authentication và hard rules qua các entry point hiện hành. File STOP được đọc trước verify theo semantics v1. Approval vẫn ở boundary của caller/host, ngoài SQLite và LLM. Không có thay đổi dùng kết quả storage để cấp quyền.
- **PO-05 / PO-06 / ARCH-003 / ARCH-004** — Webhook v1 gửi sau commit, một lượt gọi tại application cho round terminal. Chưa có cam kết giao đúng một lần. Không đưa request lifecycle, outbox, coverage hoặc attempt ledger vào R1.

## 6. Test execution evidence

**Kết quả độc lập — 187/187 PASS trong 168,18 giây, exit code 0.** Pytest báo 2 deprecation warnings từ `websockets.legacy` và interface `WebSocketServerProtocol` mà Uvicorn dùng. Kết quả không ghi nhận skip hoặc xfail.

- Windows, Python 3.14.1, SQLite 3.50.4, pytest 9.0.3. Chạy từ `src` qua `exec_command` với `sandbox_permissions=require_escalated` và approval chính thức. `PYTHONDONTWRITEBYTECODE=1` áp dụng cả process con. Tắt cache provider và dùng `--basetemp` riêng ngoài repo.
- Lệnh `python -B -m pytest -q -p no:cacheprovider --basetemp $reviewTemp`; `$reviewTemp` là `C:\Users\anhta\AppData\Local\Temp\supervisor-r1-independent-c11574fbdd7142e2a7ec27ce9cc4c38d`.
- `git diff --check` đối với tracked diff exit 0. Dùng `git -c safe.directory=C:/Users/anhta/source/supervisor` theo từng lệnh do ownership khác trên Windows.

| Failure injection / kiểm tra | Bằng chứng thực tế |
|---|---|
| Round insert → session update | Monkeypatch ném `OperationalError` sau khi thấy round trong transaction. Sau rollback, history rỗng, revision 0. MCP integration kiểm `isError`. Đây là lỗi SQLite mô phỏng ở điểm gọi, với rollback SQLite thật. |
| Commit mơ hồ | Test ném trước commit thật hoặc ngay sau commit thật. Probe fail được mô phỏng bằng Mock trong case khác, với commit chưa thực hiện. Chưa phối hợp commit thực sự bền cùng probe mất kết nối hoặc I/O error vật lý. |
| Process crash và busy | Child `os._exit(53)` để lại rollback journal của update chưa commit. Restart kiểm verdict đã chốt. Test busy giữ writer lock thật. Stale context dùng hai thread cạnh tranh cùng revision. |
| External I/O | Verifier, LLM và webhook mock thử mở `BEGIN EXCLUSIVE` trên DB thật. Webhook quan sát round committed. Đây xác nhận biên giao dịch ở orchestration. |
| Import và quota | Suite phủ malformed, duplicate, gap, sai watermark, budget thiếu ngày, nguồn thiếu, dry-run/apply/repeat và count giữ trên ba ngày. Fixture độc lập ngoài repo xác nhận count mâu thuẫn vẫn import, case rollover vẫn reserve thêm và schema trống sau rollback chặn startup. |
| Backup/export và corruption | Test export chèn commit tại điểm publish, sau khi snapshot đọc xong. Test backup/restore dùng DB nhỏ, đổi checksum và thử overwrite. Chưa có writer hoạt động khi copy nhiều page, crash trước/sau publish, chạy retention giữa chừng hoặc kiểm RPO/RTO ở production. |
| Secret | Sentinel suite bao phủ free-text ở report, mock Verifier/LLM, DB và export. Nhánh diagnostic của Verifier thật nằm ngoài test đó. |

## 7. Baseline assertion changes audit

| Test hoặc fixture | Đối chiếu với baseline và phê duyệt |
|---|---|
| `conftest.server_url`, `test_host` | Chuyển DATA_DIR vào tmp. Các HTTP status mong đợi của loopback, wildcard/tailnet giữ nguyên. |
| `gitrepo.Sandbox.history` | Reader đổi từ JSONL sang `Storage.recent(limit=-1)`, giữ toàn bộ record và thứ tự. Direct file monitoring được kiểm qua export ở test mới. |
| `test_self_reported_block_closes_session` | Record được đọc từ SQLite, `open=false` đổi sang quan sát session kế tiếp. Sau continue kiểm context kế tiếp (2,2) tương đương session 2 đã chốt round 1. Verdict, rule/source, verifier skipped và assessment vẫn được assert. |
| `test_stop_beats_self_report` | Rule persisted đọc từ SQLite. STOP verdict/assessment, webhook và Verifier không được gọi giữ nguyên. |
| `test_state_survives_restart` | Vẫn assert (1,1), (1,2). `open=true` đổi sang context (1,3). |
| `test_corrupt_state_file_starts_fresh` → `test_corrupt_legacy_state_blocks_startup` | Đảo expectation có PO-02 phê duyệt. Kiểm startup error và history rỗng, không còn chạy report trên state hỏng. Malformed parser có test import độc lập trong suite. |
| `test_llm_cannot_finish` | Preview assessment/instruction và model đổi sang absence, raw instruction đổi sang mẫu theo PO-07. Verdict/rule fallback, reason, overruled_by và usage còn. Assertion mẫu chấp nhận một trong hai template nên độ phân biệt theo status giảm. Các test template theo rule cung cấp kiểm tra bổ sung. |
| `test_terminal_hard_rule_skips_llm` | Seed qua SQLite, dùng hai round thật với SHA1 signature hợp lệ cho repeat counter. Final text đổi sang mẫu terminal cụ thể. Giữ terminal verdict, rule/source, absence và gateway không được gọi. |
| `test_empty_or_irrelevant_instruction_uses_hard_rule` | Bỏ raw preview và assert fixed failure template theo PO-07. Live instruction vẫn phải chứa lỗi, giữ fallback reason. |
| `test_rejects_unsafe_instruction` | Đổi raw preview equality thành chuỗi unsafe không xuất hiện trong JSON persisted. Live instruction chỉ đến TASKS.md, fallback reason/verdict/overrule giữ nguyên. |
| `test_llm_can_block`, `test_done_notification_includes_commit_and_ignores_webhook_error` | Quan sát session rollover từ SQLite. Verdict, nguồn, webhook commit và việc bỏ qua lỗi gửi giữ nguyên. |
| `test_prompt_payload_masks_secrets_and_uses_verified_data` | Seed đổi từ round 0–5 sang 1–6 hợp lệ. Assertion vẫn đòi round cũ nhất vắng và round mới nhất có mặt. Assertions prompt masking, tag và dữ liệu Verifier giữ nguyên. |
| `test_valid_response_and_instruction_limit` | Bỏ truncate 600 cho preview đã bị loại. Assert absence và mẫu mới, giới hạn live 1500 và call count giữ nguyên. |
| `test_json_retry_once` | Giá trị null/redacted preview đổi thành absence. Assert retry, usage và source/reason giữ nguyên. |
| `test_transport_failure_uses_hard_rule` | Preview null đổi thành absence và instruction mẫu. Giữ verdict, source/reason, không lộ KEY trong live/row, một HTTP call. |
| `test_budget_counts_attempts_and_survives_restart` | Đồng hồ `date.today` đổi sang `storage.utc_day` với hai ngày cố định. Những assertions về retry, restart, thiếu quota và mở bucket kế giữ nguyên. Fixture này kiểm bucket switch, không kiểm rollover legacy trong R1-H01. |
| `test_history_masks_before_truncation_for_both_llm_fields` → `test_history_excludes_both_llm_fields` | Kiểm redaction/truncation preview được thay có chủ đích bằng absence, không có KEY/prefix trong DB view và exact template. PO-07 áp dụng. |
| `test_history_masks_final_hard_rule_instruction` → `test_history_uses_template_for_hard_rule_instruction` | Bỏ kiểm 600 ký tự và marker redaction do history dùng mẫu. Live response vẫn kiểm giữ `private-value` từ log fixture. |
| `test_report_tool` | Thêm test storage error qua MCP thật, giữ assertion cũ. |

Các assertion giảm do bỏ dữ liệu preview hoặc đổi representation phù hợp quyết định PO nêu trên. Các nhánh thiếu bằng chứng hoặc lỗi đã xác nhận được ghi riêng ở mục 3 và 6.

## 8. Remaining risks và deferred gates

- PO cho phép hoãn Linux full regression đến trước deployment. Gate còn mở, bao gồm nhánh POSIX của publish/restore và thử nghiệm độ bền trên filesystem mục tiêu. Windows fallback cleanup descendant và hai deprecation warnings theo baseline.
- Cần xác minh một active owner cho repo và DATA_DIR tại deployment, daily backup/retention 30 ngày, bản ngoài failure domain và restore drill end-to-end theo RPO ≤ 24 giờ, RTO ≤ 30 phút. Rollback sau ghi cần đối soát round, quota và webhook đã phát. Runbook yêu cầu giữ authority và dữ liệu legacy để phục vụ đối soát.
- R1 dùng MCP v1, không có request ID/replay/outbox. Lặp lệnh từ caller hoặc owner chạy ngoài topology có thể lặp external execution. SQLite bảo vệ consistency khi chốt. Đây là giới hạn đã biết ở boundary R1/R2.

## 9. Recommendation cho PO

Giữ R1 ở acceptance gate. Yêu cầu quyết định remediation cho R1-H01 và các mục MEDIUM trước khi nghiệm thu. Sau khi sửa, chạy lại regression Windows với fixture cho từng lỗi, rồi hoàn thành Linux/operations gates theo lịch đã duyệt. Review này chỉ tạo báo cáo và dữ liệu thử nghiệm tạm ngoài repository.
