# R1.5 — Targeted Remediation Report

**05/12/2026 · Chờ nghiệm thu PO**

Phạm vi là R14-M01 và R14-M02. HEAD trước và sau là `22412a9ce94ba53752bab913985efe8134f919c9`. Git index trống. Working tree đã có R1 đến R1.3, báo cáo audit và thư mục fixture cũ. Các thay đổi mới là hai file implementation, một file regression, runbook và báo cáo này. Schema, backup confirmation protocol, MCP v1 và các quyết định PO/kiến trúc giữ nguyên.

Đã đối chiếu [R1.3 report](R1_SECOND_REMEDIATION_REPORT.md), [Architecture Baseline](ARCHITECTURE_BASELINE.md), [ADR](src/DECISIONS.md) và [runbook](src/deploy/R1_STORAGE_RUNBOOK.md). Không thấy `AGENTS.md` ở các vị trí áp dụng đã kiểm. `R1_FINAL_INDEPENDENT_REVIEW.md` không có trong workspace hay thư mục đính kèm đã tìm, nên mục đó chưa được đọc hoặc băm. Hai test đỏ tái dựng fixture theo mô tả R1.5. Bản reviewer gốc vẫn cần đối chiếu ở R1.6.

## Root cause và red/green evidence

| Finding | Trước sửa | Sau sửa |
|---|---|---|
| R14-M01 · Non-hot journal | Subprocess SQLite ghi trong transaction, tắt cache spill rồi thoát đột ngột. Kết nối read-only đọc được quota đã commit là 1, nhưng startup báo lỗi chỉ vì journal còn tồn tại. Một writer chỉ giữ RESERVED mà chưa tạo journal cũng được startup cũ chấp nhận. | Sau khi xác minh provenance v2 trên read transaction, startup dùng kết nối thứ hai thử `BEGIN IMMEDIATE`. Nếu SQLite cấp RESERVED và file identities khớp, rollback probe và startup tiếp. Writer có hoặc chưa có journal bị từ chối. Hai lần restart giữ verdict, quota, SHA-256 DB và journal. |
| R14-M02 · Resolve signature collision | Hai SHA khác nhau có cùng chữ ký từ `git_resolve_failed`. Với MAX_SAME_ERROR=2, lượt thứ hai trả `blocked` dù đầu vào đã đổi. | Chữ ký của resolve failure lấy từ mã cố định và chuỗi hex đã qua kiểm tra định dạng. A→B trả `continue/continue` và counter giữ 1 cho từng SHA. A→A trả `continue/blocked`. A→pass→A trả ba lượt `continue` với counter 1→0→1. |

Lượt đỏ riêng có **4 fail, 6 pass**. Hai ca chính tái hiện đúng finding; hai ca bổ sung bắt startup chấp nhận writer chưa có journal và thiếu kiểm tra thay journal ở đường non-hot. Lượt xanh trên `test_r15.py`, `test_r13.py` và `test_storage.py` đạt **140/140 PASS trong 34,10 giây**. Crash fixture dùng SQLite thật và subprocess thật. Resolve fixture dùng Verifier, Engine, Rules và SQLite thật, inject Git output tổng hợp tại `Verifier._run`.

## Thay đổi source

- [storage.py](src/storage.py) giữ read transaction đã kiểm schema/checksums/integrity/FK xuyên suốt probe khóa. Kiểm identity DB/journal trước và sau mở writable handle và khi đã lấy khóa. Probe chỉ xin khóa và rollback. Khi SQLite read-only báo hot rollback, startup đóng probe rồi dùng quy trình recovery qua private clone hiện hành. V1/unknown bị chặn trước khi mutation authority. Điều kiện một service owner và ACL thư mục tiếp tục áp dụng. [SQLite locking](https://sqlite.org/lockingv3.html) · [SQLite transaction semantics](https://sqlite.org/lang_transaction.html)
- [verifier.py](src/verifier.py) chỉ cấp SHA đầu vào cho chữ ký resolve sau khi format đã được kiểm; nhánh tạo chữ ký cũng kiểm lại format. Chuỗi hex chưa resolve chỉ là identity đầu vào. Diagnostic code và mẫu xử lý giữ nguyên. Ngưỡng và thứ tự hard rules giữ nguyên.
- [test_r15.py](src/tests/test_r15.py) có 10 ca mới. Ngoài hai repro, ca khóa thật kiểm writer có/không có journal. Ca TOCTOU thay journal bằng file khác có cùng bytes. Các ca v1/unknown non-hot so SHA-256 trước/sau; suite R1.3 giữ hai repro hot cùng kiểm tra hash. Invalid SHA vẫn bị chặn trước Git và dùng signature của mã lỗi định dạng.
- [R1 Storage Runbook](src/deploy/R1_STORAGE_RUNBOOK.md) ghi cách startup phân biệt writer với journal non-hot và cách phân nhóm resolve failure.

## Invariant verification

| Invariant | Bằng chứng |
|---|---|
| INV-001 | Fixture resolve đưa credential tổng hợp vào raw Git output; live response và DB sạch. Suite diagnostic R1.3 tiếp tục kiểm MCP, LLM, webhook, log và JSONL. |
| INV-002, INV-003 | Các regression receipt, restore, prune và giữ backup tốt cuối chạy lại. Không có sửa đổi backup protocol. |
| INV-004 | Suite đối soát trạng thái legacy và semantic matrix chạy lại. |
| INV-005 | V1/unknown non-hot và hot giữ DB/journal. File identity đổi bị từ chối, kể cả khi SHA-256 không đổi. |
| INV-006 | UTC budget guard, cutoff và fixture UTC+7 chạy lại. Startup non-hot giữ quota đã commit bằng 1. |
| INV-007 | Hai lần restart non-hot giữ verdict đã commit, hot recovery giữ quota/verdict. Regression atomic finalize và commit ambiguity chạy lại. |
| INV-008 | Giữ auth, STOP, MCP v1 shape và semantics. Kiểm counters A→B, A→A, A→pass→A và invalid input. |

## Full-suite results

Windows, qua approval chính thức. Mỗi lượt dùng temp riêng ngoài repo, `PYTHONDONTWRITEBYTECODE=1`, `python -B -m pytest` và `-p no:cacheprovider`.

| Lượt | Kết quả |
|---|---|
| Baseline trước sửa | **295/295 PASS**, 229,42 giây, exit 0, hai warnings deprecation websockets/Uvicorn. |
| Final | **305/305 PASS**, gồm 295 test baseline và 10 regression mới, trong 209,03 giây, exit 0. Hai warnings deprecation như baseline. Không skip hoặc xfail. |

## Audit hashes

| Báo cáo có ở preflight | SHA-256 |
|---|---|
| R0_1_COMPATIBILITY_REPORT.md | `d846d533f54546c6c184de45cc6a95e34abfdeab625ad925e9897955e9b60085` |
| R1_IMPLEMENTATION_REPORT.md | `8641f46edd4772f884a777944f5f998fd8f6e07986405c5d083994bc0c6e5739` |
| R1_INDEPENDENT_REVIEW.md | `8f88f89d2ee4cd77cefdbeb8adbedf0d577928f732c291a8618632ed4d6204c9` |
| R1_INDEPENDENT_RE_REVIEW.md | `9324ce9204bf500ebc0ef05808f1b2af689bbe0d0466bf26938751c8a992e331` |
| R1_REMEDIATION_REPORT.md | `6eff7fdc392f87251df048ff15ee463da0725ff3fba9a58767a7d5a466c74dd7` |
| R1_SECOND_REMEDIATION_REPORT.md | `2c23af2cb12daeb0f9425697fd20905b757e8e8a2a558a2bb52309c262465f59` |

Cả sáu hash khớp sau remediation. `git diff --check HEAD` và kiểm whitespace riêng cho file mới/untracked thuộc R1.5 đều đạt. Không có DB fixture mới trong repository.

## Remaining risks và deployment gates

- Probe SQLite xác nhận không có writer tại thời điểm lấy khóa. Singleton service owner và quyền thư mục vẫn là điều kiện vận hành. Kiểm trên Windows bằng crash subprocess và SQLite thật, chưa mô phỏng mất điện hay lỗi phần cứng.
- Resolve failure đầu tiên sau nâng cấp có thể tạo chữ ký mới so với chữ ký chỉ gồm mã lỗi đã lưu. Với SHA chưa resolve, prefix hex và SHA dài là hai đầu vào khác nhau nếu caller đổi cách viết giữa các lượt.
- Linux full regression, durability trên filesystem đích và diễn tập RPO/RTO production còn là điều kiện trước deployment. R1.6 targeted independent verification và full regression thuộc reviewer thread riêng.

Đề xuất chuyển hai finding sang R1.6 để xác minh độc lập. R1.5 dừng tại PO acceptance gate. Chưa stage, commit, push, deploy, restart, thay runtime Linux hoặc chuyển sang R2.
