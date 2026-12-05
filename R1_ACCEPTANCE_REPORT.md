# R1 — Báo cáo nghiệm thu kỹ thuật

## 1. Phê duyệt PO

PO phê duyệt DEC-R1-005, DEC-R1-006, DEC-ROADMAP-001 và DEC-ROADMAP-002 trong R1.7. Phạm vi local commit bao gồm R1 và hồ sơ nghiệm thu. PO-01–PO-08, ARCH-001–ARCH-004 và DEC-R1-001–004 tiếp tục có hiệu lực. [Decision register](src/DECISIONS.md)

## 2. Phạm vi và kiến trúc

SQLite schema v2 là nguồn dữ liệu chính cho một repository và một workflow MCP v1. Round, verdict và session được chốt trong cùng transaction. Verifier, LLM và webhook chạy ngoài write transaction. Storage kiểm version, checksum và provenance. Import legacy dùng staging có validation và UTC cutover guard. Công cụ vận hành hỗ trợ export JSONL, backup xác nhận bằng receipt và restore có kiểm chứng. MCP v1, Safety Validation và ranh giới approval giữ theo các quyết định hiện hành. [Architecture Baseline](ARCHITECTURE_BASELINE.md) · [Runbook](src/deploy/R1_STORAGE_RUNBOOK.md)

## 3. Timeline

| Lượt | Kết quả |
|---|---|
| R1 | Transactional authority, migration và công cụ vận hành. |
| R1 review | Independent review ghi FAIL và xác định sáu findings. |
| R1.1 | Remediate quota, repeat validation, initialization, backup, diagnostics và runbook. |
| R1.2 | Independent re-review ghi FAIL, mở bốn findings bổ sung. |
| R1.3 | Structured diagnostics, positive backup receipt, legacy semantics và authority preflight. |
| R1.4 | Reviewer phát hiện hai MEDIUM còn lại về non-hot journal và resolve signatures. |
| R1.5 | Sửa hai regression; Windows 305/305 PASS. |
| R1.6 | Chạy lại fixture gốc từ reviewer thread; findings được đóng và Windows 305/305 PASS. |

## 4. Closure matrix

| Finding | Trạng thái cuối | Bằng chứng đóng |
|---|---|---|
| R1-H01 | CLOSED | Quota guard chặn reservation trong bucket chưa đối soát. |
| R1-M01 | CLOSED | Tái dựng repeat state và kiểm semantic transitions. |
| R1-M02 | CLOSED | Staging schema được kiểm trước publication; crash checkpoints giữ authority. |
| R1-M03 | CLOSED | Publication sync và positive backup receipt; durability filesystem đích thuộc deployment gate. |
| R1-M04 | CLOSED | Structured diagnostics giữ dữ liệu nhạy cảm ngoài đích log/persistence. |
| R1-L01 | CLOSED | Runbook có cutoff, digest, status, recovery và rollback. |
| R12-H01 | CLOSED | Kiểm credential boundary qua MCP HTTP thật, fallback và persistence. |
| R12-M01 | CLOSED | Snapshot thiếu receipt hợp lệ không đủ điều kiện restore/prune. |
| R12-M02 | CLOSED | Reject legacy status/rule/verdict/source không tương thích. |
| R12-M03 | CLOSED | V1/unknown authority và journal được bảo toàn khi startup từ chối. |
| R14-M01 | CLOSED | Non-hot journal idle khởi động lại hai lần; hot v2 recovery và active writer rejection đạt. |
| R14-M02 | CLOSED | Cùng SHA giữ chữ ký; SHA khác reset chuỗi lỗi; diagnostic giữ mẫu an toàn. |

## 5. Xác minh độc lập

R1.6 trên Windows đạt **305/305**, exit code 0 trong 181,28 giây. Kết quả gồm hai deprecation warnings đã biết, zero skip và zero xfail. Fixture gốc R1.4 được đối chiếu từ reviewer thread. PO xác nhận toàn bộ findings đã đóng và không còn defect CRITICAL/HIGH/MEDIUM đã xác nhận. [R1.6 Independent Verification](R1_TARGETED_INDEPENDENT_VERIFICATION.md)

Final regression R1.7 qua approval chính thức trên Windows, từ thư mục src, với PYTHONDONTWRITEBYTECODE=1, python -B -m pytest, cache provider tắt và basetemp riêng ngoài repository. Kết quả **305/305 PASS** trong 196,39 giây, exit code 0, hai deprecation warnings đã biết, zero skip và zero xfail.

## 6. Invariants

| Invariant | R1.6 | Kiểm chứng |
|---|---|---|
| INV-001 | PASS | Credential isolation. |
| INV-002 | PASS | Positive receipt và binding snapshot. |
| INV-003 | PASS | Retention giữ bản tốt cuối. |
| INV-004 | PASS | Legacy semantics, repeat và watermark. |
| INV-005 | PASS | Authority provenance và preservation. |
| INV-006 | PASS | Atomic UTC guard và quota. |
| INV-007 | PASS | Atomic finalize, commit ambiguity và journal recovery. |
| INV-008 | PASS | MCP v1, auth, STOP, hard rules và LLM safety. |

## 7. Audit inventory

SHA-256 tính trên bytes trong workspace. Sáu hash lịch sử và hash R1.5 khớp hồ sơ R1.6. Hash của tài liệu R1.6 là fingerprint ghi nhận tại preflight R1.7.

| File | SHA-256 |
|---|---|
| ARCHITECTURE_BASELINE.md | `c4b5e39781d70ca2e806e757b8e646ca2b493cbd78cb69b3490105309b7b5f22` |
| R1_IMPLEMENTATION_REPORT.md | `8641f46edd4772f884a777944f5f998fd8f6e07986405c5d083994bc0c6e5739` |
| R1_INDEPENDENT_REVIEW.md | `8f88f89d2ee4cd77cefdbeb8adbedf0d577928f732c291a8618632ed4d6204c9` |
| R1_INDEPENDENT_RE_REVIEW.md | `9324ce9204bf500ebc0ef05808f1b2af689bbe0d0466bf26938751c8a992e331` |
| R1_REMEDIATION_REPORT.md | `6eff7fdc392f87251df048ff15ee463da0725ff3fba9a58767a7d5a466c74dd7` |
| R1_SECOND_REMEDIATION_REPORT.md | `2c23af2cb12daeb0f9425697fd20905b757e8e8a2a558a2bb52309c262465f59` |
| R1_TARGETED_INDEPENDENT_VERIFICATION.md | `1b4ae07290605dc65566a2bf0f2780d38e833518b26e3523b42faaf2e9993c21` |
| R1_TARGETED_REMEDIATION_REPORT.md | `40ca695fb92cc0c6ba6735306ab3149e6aeca8ec1bbcd27852a33b82bde4ae65` |
| RELIABILITY_REMEDIATION_DESIGN.md | `67c1923b10a1936e3177e29cd3b1fd852fd4fe33ca909098e72700446cf6b448` |
| R0_1_COMPATIBILITY_REPORT.md | `d846d533f54546c6c184de45cc6a95e34abfdeab625ad925e9897955e9b60085` |

`R1_FINAL_INDEPENDENT_REVIEW.md` không có trong workspace. R1.6 đã đối chiếu fixture gốc từ reviewer thread. Bằng chứng lịch sử được giữ nguyên.

Kiểm tra whitespace của file audit mới đưa vào Git phát hiện dấu cách cuối dòng tại R1_INDEPENDENT_REVIEW.md:11. Fingerprint vẫn khớp R1.6. PO phê duyệt DEC-R1-007 để tiếp tục local commit với đúng một ngoại lệ tại dòng 11. Git vẫn kiểm toàn bộ staged diff. Exit code khác 0 chỉ được chấp nhận nếu chẩn đoán duy nhất khớp file, dòng và loại lỗi đã duyệt. SHA-256 của blob audit phải trùng với bytes gốc.

## 8. Giới hạn vận hành đã chấp nhận

Một service owner và private DATA_DIR là điều kiện vận hành. Probe SQLite xác nhận khả năng lấy khóa tại thời điểm kiểm. Một resolve failure sau nâng cấp có thể bắt đầu chuỗi đếm mới; prefix và full SHA chưa resolve có thể cho hai chữ ký. Windows descendant cleanup thuộc R2; deprecation warnings theo dõi trong maintenance. Crash-fixture evidence bao phủ hồi phục tiến trình.

## 9. Deployment gates còn mở

Linux full regression; no-overwrite publication và durability trên filesystem đích; singleton service owner và private DATA_DIR; cutoff/clock evidence nếu migrate legacy; backup ngoài failure domain và restore drill với RPO ≤ 24 giờ và RTO ≤ 30 phút. PO phải cấp deployment authorization trước khi thay đổi production.

## 10. Dogfooding roadmap

Sau khi đáp ứng deployment gates và có deployment authorization, xác minh MCP smoke trên Supervisor repository: ping, một report với SHA đã kiểm, SQLite verdict/watermark, JSONL export và backup có receipt. Mở Dogfooding Pilot sau khi smoke đạt. R2 implementation chờ Dogfooding gate; Supervisor-assisted development R2–R6 tuân theo approval từng Wave.

## 11. Verdict

| Hạng mục | Trạng thái |
|---|---|
| R1 technical acceptance | **ACCEPTED** |
| R1 production readiness | **PENDING** |
| R1 deployment | **NOT AUTHORIZED** |
| Dogfooding Pilot | **APPROVED AFTER DEPLOYMENT GATES** |
| R2 implementation | **BLOCKED UNTIL DOGFOODING GATE** |
