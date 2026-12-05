# R1.6 — Targeted Independent Verification

## 1. Executive verdict

**PASS — Sẵn sàng để PO nghiệm thu R1.** Hai finding R1.4 đã được xác minh CLOSED trên Windows và full regression đạt 305/305. Phạm vi review giới hạn ở hai thay đổi R1.5, các điểm giao với INV-001–INV-008 và kết quả full suite. Deployment và Dogfooding Pilot vẫn phụ thuộc các gate ở mục 9 và 11.

## 2. Original fixture verification

Không có `R1_FINAL_INDEPENDENT_REVIEW.md` trong workspace. Bằng chứng gốc là kết luận, lệnh fixture và kết quả tool trong lượt reviewer R1.4 của chính cuộc trò chuyện này. Đã dùng lại setup, thao tác và đầu vào từ các fixture đó, đổi expectation theo hành vi phải đạt sau remediation. Không sử dụng fixture R1.5 thay cho bản gốc và không tạo báo cáo lịch sử thay thế.

| Finding | Fixture gốc từ R1.4 | Kết quả chạy lại |
|---|---|---|
| R14-M01 | SQLite DELETE journal, cache mặc định. Child chạy `BEGIN IMMEDIATE`, tăng số lượt trong `llm_budget_days`, rồi thoát đột ngột với mã 63. Journal còn lại có tám byte đầu bằng zero. | Read-only đọc quota đã commit là 1. Hai lần dựng lại `Storage` đều thành công. Bản mở rộng giữ verdict `done` và đối chiếu SHA-256 của DB/journal sau mỗi lần. |
| R14-M02 | Engine và Verifier thật, stub `_git` tại ranh giới Git. Cả hai SHA dài 40 ký tự khác nhau đều resolve lỗi với exit code 1 và output trống. `MAX_SAME_ERROR=2`. | Hai chữ ký nội bộ khác nhau. Ledger session ghi counter 1 → 1 và MCP verdict `continue → continue`, đúng kỳ vọng thay cho kết quả `continue → blocked` ở R1.4. |

## 3. Closure matrix

| Finding | Trạng thái | Căn cứ |
|---|---|---|
| R14-M01 — Non-hot journal recovery | **CLOSED** | Fixture gốc chạy lại thành công. Active writer bị từ chối dù có hay chưa có journal. Hot v2 hồi phục; v1/unknown và replacement có cùng bytes đều fail closed. |
| R14-M02 — Resolve signature collision | **CLOSED** | Fixture gốc, lỗi cùng SHA, reset sau pass, prefix/full, invalid SHA và sentinel qua MCP đều đạt. |

## 4. Independent test evidence

### R14-M01 — Authority startup

- Subprocess crash dùng SQLite thật và cache mặc định. Lần mở lại mất khoảng 7 ms và 6 ms trong fixture. Quota vẫn là 1, round cuối vẫn `done` và hash DB/journal trùng trước/sau. Probe chỉ lấy khóa và rollback. Journal chưa hot vẫn được giữ đến khi SQLite xử lý trong đường ghi bình thường.
- Writer ở **tiến trình riêng** giữ `BEGIN IMMEDIATE`. Cả hai trường hợp chỉ giữ khóa RESERVED và đã tạo rollback journal bị từ chối trong khoảng 1,17–1,20 giây. Hash của các artifact đang tồn tại được giữ. Sau khi writer rollback, startup thành công.
- Hot v2 được xác nhận bằng `SQLITE_READONLY_ROLLBACK` từ SQLite read-only, sau đó recovery giữ quota và verdict đã commit, đồng thời SQLite xử lý journal. V1 và version chưa hỗ trợ bị từ chối với cả journal hot và non-hot. SHA-256 của DB/journal giữ nguyên.
- Thay journal bằng file khác có cùng bytes đúng lúc mở writable handle bị phát hiện qua file identity. Thao tác thay file là failure injection chỉ trên fixture tạm.
- Đường non-hot giữ read transaction đã kiểm provenance và mở kết nối thứ hai để xin RESERVED bằng `BEGIN IMMEDIATE`. RESERVED tương thích với reader SHARED và probe không ghi dữ liệu hay yêu cầu EXCLUSIVE. Probe kiểm identity trước/sau mở handle và sau khi lấy khóa, rồi rollback. Đường hot đóng reader trước recovery cần EXCLUSIVE. Ca writer thật xác nhận bounded busy, còn hai ca restart idle xác nhận không tự chặn. [src/storage.py](src/storage.py#L191)

### R14-M02 — Resolve signature

| Chuỗi đầu vào | Verdict | Counter đã lưu trên session vừa ghi |
|---|---|---|
| SHA-A → SHA-B | continue → continue | 1 → 1 |
| SHA-A → SHA-A | continue → blocked | 1 → 2 |
| SHA-A → pass → SHA-A | continue → continue → continue | 1 → 0 → 1 |
| Prefix của SHA-A → SHA-A đầy đủ, đều chưa resolve | continue → continue | 1 → 1 |

- Counter terminal bằng 2 được đọc trực tiếp từ session đã đóng. Context của session tiếp theo reset riêng về 0. SHA sai format không gọi Git. Có STOP cùng self-report thì STOP thắng và không gọi Git. Ba trường của JSON MCP v1 vẫn là `verdict`, `assessment` và `next_instruction` cho case resolve thông thường.
- Stub output với credential tổng hợp, chạy Verifier thật và MCP HTTP loopback qua Bearer. Hai report nhận `continue` cùng diagnostic code đã duyệt. Credential vắng trong response, SQLite và export JSONL. Không dùng Git remote hay gateway thật. Chữ ký được tính từ mã lỗi và đầu vào hex đã kiểm; raw Git output không tham gia. [src/verifier.py](src/verifier.py#L147) · [src/verifier.py](src/verifier.py#L221)

## 5. Full regression

Windows, qua cơ chế approval chính thức, chạy từ `src` với `PYTHONDONTWRITEBYTECODE=1` và `python -B -m pytest -q --tb=short -p no:cacheprovider --basetemp $reviewTemp`. Temp riêng ngoài repository là `C:\Users\anhta\AppData\Local\Temp\supervisor-r16-review-b6941840621449719e378538823abc78`.

**305/305 PASS trong 181,28 giây, exit code 0.** Không có skip hoặc xfail trong kết quả. Hai warnings là deprecation websockets/Uvicorn đã biết.

## 6. INV-001–INV-008

| Invariant | Status | Bằng chứng R1.6 |
|---|---|---|
| INV-001 — Diagnostic boundary | PASS | Sentinel qua MCP thật, DB và JSONL sạch. Full suite chạy lại regression các destination khác. |
| INV-002 — Positive backup receipt | PASS | Full suite kiểm checkpoint, receipt thiếu và binding với snapshot. |
| INV-003 — Retention | PASS | Full suite kiểm giữ bản tốt cuối và archive đủ điều kiện. |
| INV-004 — Legacy semantics | PASS | Full suite chạy lại semantic matrix, repeat và watermark. |
| INV-005 — Authority preservation | PASS | V1/unknown hot và non-hot giữ nguyên bytes, replacement cùng bytes bị phát hiện và v2 kiểm provenance trước probe. |
| INV-006 — UTC budget guard | PASS | Full suite giữ ca UTC+7 và atomic guard. Fixture startup đọc lại quota đã commit và không cho reserve lần nữa ở limit 1. |
| INV-007 — Commit và recovery | PASS | Hai lần restart non-hot và hot recovery qua SQLite thật. Full suite giữ atomic finalize, commit ambiguity và stale writer. |
| INV-008 — MCP v1 và hard rules | PASS | MCP loopback, STOP precedence, invalid SHA và counter chính xác. Full suite bao phủ auth và LLM safety. |

## 7. Git status và audit integrity

- HEAD khớp `22412a9ce94ba53752bab913985efe8134f919c9`. Index trống. Working tree chứa các thay đổi R1–R1.5, các báo cáo và fixture cũ `.pytest-tmp-20261204-221508/`. Không tìm thấy `AGENTS.md` ở các vị trí áp dụng đã kiểm.
- `git diff --check HEAD` đạt. Kiểm whitespace riêng cho file nguồn untracked thuộc R1 cũng đạt. Cả sáu hash audit trong báo cáo R1.5 được kiểm lại và khớp, gồm R0.1 Compatibility, R1 Implementation, hai Independent Review trước, R1 Remediation và R1 Second Remediation. SHA-256 `R1_TARGETED_REMEDIATION_REPORT.md` tại preflight là `40ca695fb92cc0c6ba6735306ab3149e6aeca8ec1bbcd27852a33b82bde4ae65`.
- Reviewer chỉ tạo báo cáo này và dùng fixture tạm ngoài repo. Không sửa source/test, index, audit trước đó, runtime Linux hoặc deployment.

## 8. Operational limitations

- Probe khẳng định SQLite cấp được khóa tại thời điểm kiểm. Singleton service owner, private DATA_DIR và không có external concurrent mutation vẫn là ranh giới vận hành đã duyệt.
- Chữ ký hạ tầng cũ chỉ chứa diagnostic code. Lần lỗi resolve đầu tiên sau nâng cấp có thể bắt đầu một chuỗi đếm mới. Prefix và SHA đầy đủ khi chưa resolve là hai chuỗi đầu vào hợp lệ khác nhau. Giữ cùng cách biểu diễn sẽ giữ quy tắc đếm hiện hành. Chuẩn hóa hai alias chưa resolve là cải tiến tùy chọn ngoài đợt này.
- Crash subprocess không chứng minh độ bền khi mất điện hoặc thiết bị lưu trữ lỗi. Không phát hiện CRITICAL/HIGH/MEDIUM mới trong kiểm tra mục tiêu.

## 9. Deferred deployment gates

Linux full regression, no-overwrite publication và durability trên filesystem đích, xác minh một service owner và private DATA_DIR, chứng cứ cutoff/đồng hồ nếu migration legacy, backup ngoài failure domain và restore drill. RPO ≤ 24 giờ, RTO ≤ 30 phút vẫn chưa được xác minh trên production. Windows descendant cleanup giữ ở R2.

## 10. PO acceptance recommendation

Đề nghị PO nghiệm thu R1 dựa trên kết quả xác minh mục tiêu và full regression. Dừng tại PO acceptance gate. Không thực hiện deployment, restart, stage/commit/push hay chuyển R2 trong lượt xác minh này.

## 11. Dogfooding readiness sau deployment

Sau PO acceptance và hoàn tất deployment gates, chạy smoke MCP trên chính Supervisor repository bằng workflow đã được phép. Xác nhận `ping`, một report với SHA đã kiểm, verdict/watermark trong SQLite và export, cùng đường backup đã xác nhận. Khi các kiểm tra này đạt, có thể mở Dogfooding Pilot dưới topology một service owner. Windows review chưa xác nhận production đã sẵn sàng.
