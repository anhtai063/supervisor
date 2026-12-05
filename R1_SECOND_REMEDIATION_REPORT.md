# R1.3 — Second Remediation Report

PO phê duyệt DEC-R1-003/004 và R12-H01, M01, M02, M03. PO-01–08, ARCH-001–004 và DEC-R1-001/002 tiếp tục áp dụng. R1.4 diễn ra ở thread riêng.

## Preflight

HEAD `22412a9ce94ba53752bab913985efe8134f919c9`, index trống, working tree gồm R1/R1.1, các báo cáo và thư mục fixture có trước. Không tìm thấy AGENTS.md tại các vị trí liên quan. Baseline Windows chạy qua approval với `PYTHONDONTWRITEBYTECODE=1`, `python -B -m pytest -q --tb=short -p no:cacheprovider --basetemp` và đường dẫn temp riêng. **259/259 PASS, 158,33 giây, 2 deprecation warnings đã biết.**

| Audit evidence | SHA-256 trước sửa |
|---|---|
| R1_INDEPENDENT_REVIEW.md | `8f88f89d2ee4cd77cefdbeb8adbedf0d577928f732c291a8618632ed4d6204c9` |
| R1_INDEPENDENT_RE_REVIEW.md | `9324ce9204bf500ebc0ef05808f1b2af689bbe0d0466bf26938751c8a992e331` |
| R1_REMEDIATION_REPORT.md | `6eff7fdc392f87251df048ff15ee463da0725ff3fba9a58767a7d5a466c74dd7` |

## Kế hoạch kiểm chứng trước sửa implementation

| Invariant | Trust boundary và failure checkpoint | Regression |
|---|---|---|
| INV-001 | Subprocess/exception → Verifier → Rules/Engine, MCP, LLM, logs, webhook và storage. Build/test output cũng thuộc nguồn chưa tin cậy. | Inject dữ liệu tổng hợp ở subprocess, kiểm cả output và exception, scan mọi destination và giữ pha/hướng xử lý. |
| INV-002 | Bytes hợp lệ → publish → sync snapshot → positive receipt đã commit → CLI success. | Crash và lỗi ở mỗi checkpoint, receipt thiếu/sai/thuộc snap khác, restore fail closed. |
| INV-003 | Retention chỉ tính replacement đủ điều kiện và hợp lệ. Receipt/quota thuộc Ops domain. | Giữ bản tốt cuối với candidate chưa xác nhận, hỏng hoặc race; kiểm Online Backup có writer. |
| INV-004 | JSON legacy → semantic matrix baseline → repeat/watermark → authority staging. | Tổ hợp terminal, override, fallback, kết hợp enum, dòng giữa sai và state khớp. |
| INV-005 | Authority artifact → SQLite read-only → private clone recovery nếu cần → writable open có binding. | V1/unknown/corrupt, journal thiếu, thay path, read-only fail; so hash và sự tồn tại. |
| INV-006 | Cutoff do Ops chứng minh → SQLite UTC guard → gateway. | UTC+7, limit 7, count 1, zero reserve/usage/gateway. |
| INV-007 | SQLite commit, rollback và recovery → published verdict. | Hot journal v2, initialization/crash, commit ambiguity, concurrent writer, budget và committed verdict. |
| INV-008 | MCP Bearer → API v1 → hard rules/LLM policy. | Tool signature, response shape, lỗi quyết định, STOP, authentication và safety. |

## Closure matrix và red/green

| Finding | Root cause và lượt đỏ độc lập | Thay đổi và bằng chứng xanh |
|---|---|---|
| R12-H01 · HIGH | Verifier ghép stderr fetch vào lỗi resolve. Rules và prompt tiêu thụ raw tail. Regression trước sửa thấy sentinel synthetic trong response. | Subprocess bị giới hạn ở diagnostic code/phase/exit code/timeout, cộng template nội bộ. Nhóm diagnostic/rules/LLM đạt **69 PASS**. Dùng Verifier thật với lỗi inject ở `_run`; transport MCP HTTP loopback thật. Thử auth 401 và Bearer hợp lệ, fallback và LLM response mô phỏng, webhook capture, log, SQLite thật và JSONL. |
| R12-M01 · MEDIUM | Restore cho qua vì marker vắng. Child process thoát ở checkpoint sau publish và trước final directory sync, không stdout, nhưng restore nhận backup. | Format 2 dùng positive receipt transaction sau toàn bộ publication sync. Nhóm backup/restore ban đầu **14 PASS**, cùng ca mở rộng receipt, double failure và concurrent ops trong suite R1.3. Subprocess thật cho các checkpoint tại receipt, SQLite thật cho Online Backup và transaction. Lỗi sync/commit ở ranh giới Python được inject. |
| R12-M02 · MEDIUM | Watermark và signature phù hợp che `pass/all_done/continue/hard_rule`. Lượt đỏ không raise và import đi qua. | Validate từng record theo matrix baseline và đối soát repeat trước staging. Nhóm legacy/cutoff/repeat/guard **56 PASS**. Test trên fixtures JSON và SQLite thật, cùng 252 tổ hợp status/rule/verdict/source và metadata override riêng. |
| R12-M03 · MEDIUM | SQLite `rw` chạy hot recovery lên nguồn trước khi kiểm version. Lượt đỏ v1 mất journal trong lúc vẫn báo schema incompatible. | Probe read-only, recover private clone chỉ khi SQLite báo hot rollback, kiểm provenance, binding lại artifacts tại writable open. Nhóm journal/init/restart/schema/authority **14 PASS**, với fixture process exit và SHA-256 thật. Bổ sung case race, unknown authority, incomplete pair, read-only failure và budget. |

## Diagnostic trust-boundary review

| Nguồn | MCP và webhook | LLM | Logs, SQLite và JSONL |
|---|---|---|---|
| Git subprocess, config/process error, exception chain | Code, phase, exit code, timeout và template. Bearer không cho phép truy cập raw diagnostic. Webhook không lấy raw tail. | Chỉ metadata cấu trúc cùng mã cố định. | Log mã/pha/outcome, bỏ exception text và traceback của Verifier. History giữ trường allowlist. |
| Build/test standard streams | Bỏ raw output. Hướng dẫn tái hiện pha cụ thể trong môi trường được phép. | Đánh giá mức liên quan từ pha đã biết, không trích token hoặc đường dẫn từ output. | Raw text chỉ dùng tính signature cho lỗi lặp. Chỉ signature băm và metadata nghiệp vụ được lưu. |
| Task data và report caller | Tiếp tục contract hiện có. Task được đọc từ worktree trước khi build/test chạy. | Data block untrusted và masking cũ; diagnostic là block riêng. | Không thêm summary, test output, prompt hay response text vào storage. |

MCP v1 giữ chữ ký, các fields và verdict semantics. STOP, self-report, max rounds, verifier failure và terminal hard rules giữ precedence. Rà các thay đổi assertions theo DEC-R1-003. Assertions về raw subprocess output được thay bằng điều kiện không tiết lộ cộng code/phase, hoặc được kiểm ở child process để giữ bằng chứng quoting và secret env. Chữ ký lỗi build/test giữ phép tính baseline để phiên đang mở tiếp tục đếm lỗi lặp. Infrastructure dùng mã lỗi cố định cho chữ ký mới.

## Backup confirmation state machine và failure checkpoints

| State | Checkpoint và hành vi |
|---|---|
| STAGING | Online Backup, schema/FK/integrity, checksum, manifest và ledger SQLite rỗng được tạo trước publish. Write, sync hoặc rename fail giữ bản tốt. Đích collision không bị ghi đè. |
| PUBLISHED_UNCONFIRMED | Native no-overwrite publication có thể đã hoàn thành và ledger file có thể nhìn thấy. Chốt hết sync của snapshot và thư mục theo platform trước khi có thể ghi receipt. Final snapshot sync fail hoặc process exit ở cửa sổ này để lại ledger thiếu row, restore/prune bỏ qua. |
| CONFIRMED | Một SQLite transaction DELETE/EXTRA chốt receipt gắn protocol 1, snapshot ID, DB SHA-256, raw manifest digest và schema version. Kiểm positive row và archive identity trên kết nối read-only, từ chối journal hoặc metadata bất thường. Prune còn kiểm checksum/schema/integrity và giữ bản mới nhất đủ điều kiện. |
| RECONCILIATION_REQUIRED | Receipt thiếu, bất nhất, chưa đọc được như committed transaction, hoặc snapshot sai checksum/schema. Không tự sửa hay promote. Giữ bản tốt và đối soát offline, hoặc tạo snapshot mới từ nguồn hợp lệ. |

Ledger đã được fsync và publish khi còn rỗng. Final sync của **snapshot** không thể xảy ra sau khi positive receipt đã nhìn thấy. Receipt có biên durability riêng là SQLite commit. Journal còn, row thiếu hoặc read probe lỗi đều từ chối. Nếu process chết sau receipt commit đã hoàn thành nhưng trước stdout, archive vẫn có thể đủ điều kiện restore, còn job không có success và không được cập nhật last-success timestamp. Không có filesystem unlink/recreate dùng như tín hiệu chốt receipt. Failure injection ở API Python và process exit không tái hiện lỗi VFS/fsync mức thiết bị. [SQLite Atomic Commit](https://www.sqlite.org/atomiccommit.html) · [SQLite synchronous](https://www.sqlite.org/pragma.html#pragma_synchronous)

Archive format cũ thiếu positive receipt và không còn eligible tự động. DB nghiệp vụ giữ schema v2 và hai migration/checksums cũ. Ledger receipt chỉ thuộc archive format 2, không thêm bảng nghiệp vụ/wave vào authority.

## Legacy semantic compatibility matrix

Đối chiếu `state.py`, `rules.py`, `engine.py` và test baseline từ commit `344506ea42c10f9265c3448ca45a4f67e2e974cc`. Không gọi LLM để đối soát.

| Verifier status | Rule | Hard verdict và source được phép | Repeat/session effect |
|---|---|---|---|
| skipped | stop, self_reported, max_rounds | blocked · hard_rule | Giữ counter/signature, đóng session. |
| fail/error | repeat_error | blocked · hard_rule | Tăng nếu signature lặp, đặt lại 1 nếu khác. Đóng session. |
| fail/error | fix_failure | continue · hard_rule hoặc nhánh LLM dưới đây | Cùng chuyển tiếp failure; mở/đóng theo verdict thực. |
| pass | next_task | continue · hard_rule hoặc nhánh LLM dưới đây | Xóa counter, mở/đóng theo verdict thực. |
| pass | all_done | done · hard_rule | Xóa counter và đóng session. |

Chỉ hard verdict continue mới tới LLM. Source `llm` nhận continue/blocked. Instruction fallback chỉ xuất hiện với continue. Source `hard_rule_fallback` giữ continue, với mã early fallback hoặc rejection có LLM verdict và `overruled_by` phù hợp. Metadata đề xuất done thuộc rejection, không thuộc source LLM thành công. Terminal verdict buộc rollover ở record kế, còn continue buộc round kế trong cùng session. Ngưỡng MAX_SAME_ERROR lịch sử không ghi trong file. Validator giữ phép đếm và không giả định một ngưỡng xuyên suốt các phiên.

## Authority preflight và preservation

| Artifact | Hành vi |
|---|---|
| Clean v2 | Read-only probe kiểm schema/checksums/integrity/FK. |
| Hot v2 | Probe nhận `SQLITE_READONLY_ROLLBACK`. Sao cặp ổn định sang scratch, recover clone, kiểm schema đã commit. Đối chiếu file identity và digest trước khi thực hiện SQL trên writable handle source. |
| Clean/hot v1, unknown, corrupt, read-only failure | Dừng. Với hot v1/unknown, regression so SHA-256 cả hai file và file existence. |
| Staging sót, journal thiếu DB, WAL/SHM, path đổi | Staging không tự promote. Artifact không hợp lệ bị chặn. Regression thay DB giữa preflight và writable open bằng file khác cùng bytes, giữ nguyên journal. |

Probe read-only là quan sát SQLite lock tại thời điểm kiểm. Recheck trước và sau mở handle bảo vệ cửa sổ compatibility/open, dựa trên trust boundary đã duyệt gồm một active owner, thư mục riêng và không chỉnh sửa đồng thời từ công cụ ngoài. Không dùng `immutable=1` hay chỉ đọc `user_version` của image hot. Chụp cặp unsupported khi offline và phục hồi trên bản sao có PO/Ops duyệt. [SQLite READONLY_ROLLBACK](https://www.sqlite.org/rescode.html#readonly_rollback)

## Files và phạm vi

- Diagnostic: [Verifier](src/verifier.py), [Rules](src/rules.py), [Engine](src/engine.py), [LLM prompt construction](src/llm.py).
- Storage: [backup/restore/prune](src/storage_admin.py), [legacy importer](src/legacy_migration.py), [authority preflight](src/storage.py).
- Regression: [R1.3 tests](src/tests/test_r13.py), `test_engine.py`, `test_llm.py`, `test_report_tool.py`, `test_rules.py`, `test_storage.py`, `test_verifier.py`.
- ADR và vận hành: [Architecture Baseline](ARCHITECTURE_BASELINE.md), [ADR](src/DECISIONS.md), [runbook](src/deploy/R1_STORAGE_RUNBOOK.md).

## Full suite, adversarial review và gates

Lượt đầy đủ đầu tiên sau remediation đạt **295/295 PASS trong 198,15 giây**. Rà soát sau test bổ sung assertion giữ chữ ký lỗi build/test theo baseline. Lượt full cuối qua approval chính thức đạt **295/295 PASS trong 210,81 giây** gồm 259 test hiện có và 36 test mới. Exit 0, không skip hoặc xfail, hai deprecation warnings từ websockets/Uvicorn như baseline. Chạy Windows với `PYTHONDONTWRITEBYTECODE=1`, `python -B -m pytest`, `-p no:cacheprovider` và `--basetemp` riêng ngoài repo.

Rà soát adversarial kết hợp credential tổng hợp với lỗi fetch/cleanup và exception chain; checkpoint sync fail với marker recreation fail và bản cũ quá hạn; receipt từ snapshot khác hoặc manifest đổi một byte; history sai ở session trước với watermark cuối hợp lệ; v1/unknown hot journal; thay authority bằng inode mới cùng bytes. Guard UTC+7 vẫn chặn theo policy của R1.1. Phạm vi durability kiểm chứng gồm hành vi SQLite thật và failure injection ở biên Python. Không có mô phỏng lỗi VFS tại thời điểm thiết bị flush.

`git diff --check HEAD` và whitespace trên file mới thuộc R1.3 sạch. SHA-256 của ba báo cáo audit khớp trước/sau. HEAD giữ nguyên, index trống; working tree chứa R1/R1.1 và thay đổi R1.3 ở mục Files. Repo không có DB fixture mới. Thư mục fixture và các tài liệu có từ trước được giữ lại.

Không stage/commit hay thay đổi Linux runtime, production data, deployment hoặc Wave sau. Linux full regression, Linux filesystem durability, mô phỏng mất điện và RPO/RTO production còn là deployment gates. R1.4 Independent Re-review thuộc thread riêng.

**Đề xuất:** chuyển báo cáo và fixtures sang R1.4 Independent Re-review. Cả bốn finding có bằng chứng đỏ/xanh và kiểm thử nội bộ chưa ghi nhận HIGH/MEDIUM còn mở trong phạm vi đã sửa. Ưu tiên kiểm lại checkpoint visibility/sync của receipt, binding khi mở writable authority, và luồng credential MCP/LLM. Giữ R1 tại PO acceptance gate trong khi chờ review.
