# DECISIONS

## GĐ A
1. **Ghim `mcp<2`.** mcp 2.x đổi tên FastMCP thành MCPServer và đổi nhiều API. Yêu cầu nêu FastMCP, nên ghim 1.x (đã test với 1.30.0). Nâng cấp lên 2.x là việc riêng, làm sau.
2. **Xác thực bằng middleware ASGI tự viết**, bọc `streamable_http_app()`. Đơn giản hơn cơ chế OAuth/TokenVerifier của SDK, chặn mọi request trước khi vào MCP. So sánh token bằng `hmac.compare_digest`.
3. **Thiếu `SUPERVISOR_TOKEN` thì server từ chối khởi động** (fail closed); middleware cũng từ chối token rỗng.
4. **Chỉ đọc 3 biến ở GĐ A** (`SUPERVISOR_TOKEN`, `SUPERVISOR_HOST`, `SUPERVISOR_PORT`). Các biến khác đã có trong `.env.example`, sẽ đọc ở GĐ B/C. `SUPERVISOR_HOST/PORT` là tên mình đặt vì yêu cầu chỉ nêu giá trị mặc định.
5. ~~Chặn `sleep_seconds` trong [0, 900]~~ (đã thay bằng mục V2 bên dưới).
6. **`timeout_keep_alive=650` cho uvicorn** để kết nối không bị cắt giữa tool chạy lâu.
7. **Không bật DNS-rebinding protection**: với host 0.0.0.0 SDK không bật mặc định, truy cập qua IP Tailscale vẫn chạy (smoke test với header Host `100.64.0.5`). Bảo vệ bằng token + Tailscale. (Đã bổ sung kiểm chứng ở mục V4.)
8. **Dùng venv** khi phát triển vì pip hệ thống xung đột gói Debian.

## Vá GĐ A (không thêm tính năng)
- **V1. So sánh token:** `auth.py` đã dùng `hmac.compare_digest` từ đầu nên không đổi mã. Thêm test xác nhận hàm này thật sự được gọi cho mỗi lần so sánh.
- **V2. `ping`:** `sleep_seconds` giới hạn trong [0, 300] (trước là [0, 900] và tự cắt giá trị). Ngoài khoảng thì `raise ValueError` với thông điệp rõ ràng, SDK trả kết quả `isError`. Không còn âm thầm cắt giá trị. Test: -1 và 301 bị từ chối, 0 hợp lệ. Mốc 300 vẫn nhỏ hơn `tool_timeout_sec = 600`.
- **V3. Phụ thuộc:** `mcp[cli]>=1.30,<2` (cận dưới = bản đã test 1.30.0; trước là >=1.12 chưa từng test).
- **V4. Host header:** thêm `tests/test_host.py`. Kết quả đo được: bind `0.0.0.0` chấp nhận cả Host tên miền tailnet và IP `100.x`; bind `127.0.0.1` thì SDK trả 421 với Host lạ. Cách xử lý ghi trong [runbook triển khai](../../deploy/README.md). Mã chưa có tùy chọn allowed hosts nên không thêm; nếu cần bind loopback thì đó là việc cho giai đoạn sau.
- **V5. systemd:** `RestartSec=5` (trước là 3). `User=agent`, `EnvironmentFile`, `Restart=on-failure` đã đúng từ trước.
- **V6. Secret:** xác nhận `.env` không được git theo dõi và `.gitignore` chặn (`git check-ignore -v .env` khớp dòng 1). Chỉ `.env.example` nằm trong repo.
- Refactor nhỏ trong test: `conftest.py` có thêm hàm `start_server` dùng chung (không đổi hành vi server).

## GĐ B
1. **Cấu trúc:** `rules.py` (luật cứng thuần hàm, không I/O), `verifier.py`, `history.py`, `state.py` (state.json), `engine.py` (điều phối một vòng), `server.py` chỉ gắn tool. Thêm `state.py` và `engine.py` ngoài cấu trúc đề xuất để luật cứng test được mà không cần MCP.
2. **Đếm vòng:** vòng thứ N được tính khi nhận báo cáo, kể cả vòng bị từ chối vì commit sai. "Vượt MAX_ROUNDS" nghĩa là `round > MAX_ROUNDS`: với MAX_ROUNDS=10, vòng 1 đến 10 được kiểm chứng, báo cáo thứ 11 bị `blocked` **mà không chạy test** (nên công việc của task thứ 11 sẽ chưa được kiểm chứng).
3. **Lỗi lặp:** `MAX_SAME_ERROR` là số vòng thất bại liên tiếp có cùng chữ ký; vòng thứ N đó trả `blocked` (MAX=3: vòng fail thứ 3 liên tiếp). Chữ ký khác hoặc một vòng pass thì đếm lại từ đầu. Phiên đóng cũng đặt lại bộ đếm.
4. **Chữ ký lỗi:** sha1 của 15 dòng cuối không rỗng sau khi bỏ mã màu ANSI, timestamp, **thời lượng** (`0.12s`, `3 seconds`), đường dẫn tuyệt đối (Unix và Windows), số sau dấu hai chấm và `line N`, địa chỉ hex. Mình thêm thời lượng vào nhóm "timestamp" vì dòng tổng kết của pytest ("... in 0.12s") nằm trong 15 dòng cuối và khác nhau mỗi lần chạy, làm chữ ký không bao giờ lặp. Đường dẫn tương đối và URL giữ nguyên.
5. **Lỗi hạ tầng của Verifier** (commit sai định dạng, không tìm thấy commit, `git worktree add` lỗi, thiếu TASKS.md, lỗi nội bộ) có `status="error"` và đi qua luật 3 như lỗi test: `continue` kèm chỉ dẫn, lặp đủ MAX_SAME_ERROR vòng thì `blocked`. Không thêm luật mới ngoài danh sách. Hết task thì `done` chỉ xảy ra khi Verifier pass, nên test fail không bao giờ ra `done`.
6. **Commit không hợp lệ** (regex `fullmatch` `[0-9a-f]{7,40}`; không dùng `^...$` vì `$` khớp trước `\n` cuối) bị từ chối trước khi chạy bất kỳ tiến trình nào. Không `strip`, không chấp nhận chữ hoa hay tên nhánh như `HEAD`/`main`.
7. **TASKS.md** đọc từ worktree tại đúng commit được kiểm chứng (Codex tick `[x]` trong commit). Thiếu file, quá 1 MB, hoặc symlink trỏ ra ngoài worktree thì coi là lỗi (mục 5), tránh trả `done` oan khi mất file. Dòng task: `^\s*-\s+\[( |x|X)\]`, cho phép thụt lề; chỉ dòng task được lấy làm chỉ thị, Codex được dặn đọc tiêu chí trong TASKS.md.
8. **STOP** kiểm tra tại `REPO_PATH/STOP` (bản clone trên Linux) trước khi verify, nên dừng được ngay bằng `touch` qua SSH. Không đọc STOP từ commit của Codex, vì phải fetch trước và mâu thuẫn với "blocked ngay".
9. **Chạy tiến trình:** `shlex.split`, không shell, `start_new_session` và `killpg` khi timeout để diệt cả tiến trình con. Output ghi vào file tạm, chỉ đọc 256 KB cuối (log khổng lồ không làm tràn RAM). Đuôi log tối đa 40 dòng, mỗi dòng cắt 400 ký tự. Lệnh git có timeout 120s và `GIT_TERMINAL_PROMPT=0` để không treo vì hỏi mật khẩu.
10. **`git fetch` lỗi không chặn** nếu commit đã có sẵn trong repo (chỉ cảnh báo log). Commit không tìm thấy thì lỗi kèm gợi ý "đã push lên remote chưa".
11. **Môi trường của build/test** bỏ `SUPERVISOR_TOKEN`, `LLM_KEY`, `NOTIFY_URL` để mã do agent viết không đọc được bí mật của Supervisor. Mình thêm vì chạy mã không tin cậy; PATH và các biến còn lại giữ nguyên.
12. **Timeout áp dụng cho từng lệnh** (build và test riêng). Mặc định `TEST_TIMEOUT_SEC` hạ từ 600 xuống 300 và khuyến nghị `tool_timeout_sec = 900` trong Codex (>= 2×300+180), để một vòng không vượt timeout của tool.
13. **Khóa:** `threading.Lock` trong Verifier (một lượt verify mỗi lúc, kể cả khi coroutine bị hủy mà thread còn chạy) và `asyncio.Lock` bao cả vòng trong Engine (state tuần tự). Verifier chạy qua `asyncio.to_thread` nên không chặn event loop (ping vẫn phản hồi khi đang verify).
14. **`summary` và `test_output` không được ghi vào history.** GĐ B.1 dùng tiền tố `BLOCKED:` trong `summary` để nhận báo cáo bị kẹt. `test_output` vẫn chỉ để tham khảo.
15. **state.json** ghi nguyên tử (`os.replace`); hỏng hoặc sai định dạng thì bắt đầu lại từ trạng thái trống (session=1). Mỗi dòng history có thêm trường `rule` (luật đã kích hoạt) ngoài các trường được yêu cầu. Server tắt rồi bật lại thì phiên đang mở được tiếp tục.
16. **Dọn dẹp:** `worktree remove --force`, `rmtree` (có chmod lại nếu build tạo file chỉ đọc), `worktree prune`, luôn chạy trong `finally`. Mỗi vòng dùng thư mục tạm riêng `supervisor-wt-*`.
17. **Test:** kiểm tra đột biến thủ công 6 chỗ (đổi `>=`/`>`, `fullmatch`/`match`, bỏ lọc secret, phiên không đóng, bỏ dọn worktree...), tất cả đều làm test đỏ.

## Vá GĐ B.1

- Thứ tự luật là `STOP`, `self_reported`, rồi các luật GĐ B theo thứ tự cũ. Sau khi strip summary, chỉ chuỗi bắt đầu bằng đúng `BLOCKED:` mới kích hoạt `self_reported`.
- Luật trả `blocked` với `rule="self_reported"`, `source="hard_rule"` và lý do đã strip, cắt tối đa 500 ký tự trong `assessment`. Phiên đóng và history ghi Verifier là `skipped`.
- Khi có `NOTIFY_URL`, Supervisor POST kết quả dạng JSON sau khi đóng phiên và ghi history. Lỗi gửi thông báo được ghi log và kết quả vẫn là `blocked`.

## GĐ C

- `Config.from_env()` đọc `.env` ở thư mục chạy. Fixture autouse bỏ các biến cấu
  hình và chuyển mỗi test sang thư mục tạm. Deploy bằng systemd dùng
  `WorkingDirectory` đã khai báo để tìm `.env`.
- Cấu hình bỏ trống cả URL lẫn key tiếp tục dùng luật cứng. Thiếu một trong hai
  ghi `hard_rule_fallback` khi vòng đủ điều kiện gọi LLM. Mỗi HTTP POST giữ một
  lượt ngân sách trước khi gửi, kể cả retry và lỗi. Ngày tính theo timezone máy
  chủ. Usage trong một dòng history cộng số token gateway báo từ cả hai lần nếu
  có retry. Trường model giữ tên thực tế gần nhất gateway cung cấp.
- Prompt dùng `TASKS.md` từ commit Verifier đọc được, hoặc bản trong `REPO_PATH`
  khi Verifier không có nội dung task. `GOAL.md` được đọc từ `REPO_PATH`. Các khối
  dữ liệu có thẻ riêng và che chuỗi giống secret trước khi gửi.
- Chỉ thị LLM qua bộ lọc từ khóa, đường dẫn và lệnh phổ biến. Khi build/test lỗi,
  chỉ thị cần nhắc đến pha lỗi hoặc chi tiết nhận diện từ log. Bộ lọc dựa trên
  mẫu văn bản và có thể bỏ sót cách diễn đạt gián tiếp. Với chỉ thị rỗng hoặc lạc
  đề, quyết định LLM hợp lệ vẫn dùng chỉ thị của luật cứng. Verdict `blocked`
  dùng chỉ thị dừng chuẩn. Verdict `done` và chỉ thị bị nhận diện là leo thang
  quyền bị bác toàn bộ.
- Webhook chỉ gửi thông tin ngắn cho verdict cuối `blocked` và `done`.

## Vá GĐ C.1

- Mỗi vòng ghi `final_instruction` từ chỉ thị thực tế trả cho Codex. Khi gọi LLM,
  history ghi thêm `assessment` và `next_instruction` từ phản hồi, kể cả khi bị
  bác hoặc fallback. Qua các lần thử, giữ giá trị chuỗi đọc được gần nhất cho
  từng trường, hoặc `null` nếu chưa có. Cả ba trường được che secret trước khi cắt
  tối đa 600 ký tự. Giới hạn này chỉ áp dụng cho history.
- Đề xuất LLM bị bác toàn bộ ghi `llm_verdict` gốc và `overruled_by` bằng tên
  luật cứng đã quyết định vòng đó. `fallback_reason` giữ lý do đã có của GĐ C.
- `tools/show_history.py` dùng thư viện chuẩn và đọc được các bản ghi cũ có
  thiếu trường. `--last` mặc định là 5.

## Reliability ADR — Approved

| ADR | Quyết định đã duyệt | Wave |
|---|---|---|
| 01 | SQLite làm nguồn chính. Ghi state, round và history trong một transaction. Rollback journal DELETE, synchronous FULL, foreign_keys ON và một service owner. Kiểm schema version/checksum khi mở. | R1 |
| 02 | Request lifecycle bền vững với request ID, replay, fencing và recovery theo approval. R1 dùng marker nội bộ chỉ để xác minh một transaction ghi. | R2 |
| 03 | Durable outbox với ID bền vững. Single dispatch khi receiver chưa hỗ trợ dedup. | R2 |
| 04 | Coverage theo workflow manifest ổn định và bằng chứng trực tiếp ở immutable Git snapshot. | R3 |
| 05 | Attempt ledger và prompt alignment theo Safety Validation hiện tại. Chỉ lưu dữ liệu allowlist. R1 giữ budget counter UTC và dùng mẫu cố định trong history. | R1 và R4 |

Chi tiết phê duyệt, điều kiện theo Wave và rủi ro chuyển tiếp nằm trong
[Architecture Baseline](../../ARCHITECTURE_BASELINE.md).

### R1.1 — DEC-R1-001 và DEC-R1-002

- Schema SQLite phiên bản 2 giữ bảy bảng R1. Migration `002_cutover_guard.sql` bổ sung cutoff có offset, ngày UTC an toàn đầu tiên, ngày local và count legacy vào `legacy_imports`. Binary kiểm version và checksum theo thứ tự migration. Schema v1 trước nghiệm thu thiếu cutoff đáng tin cậy và bị từ chối tại startup/import/backup/restore. Hai migration chạy trong một transaction trên staging mới. DB v1 đã có write cần đối soát offline có phê duyệt để bảo toàn dữ liệu.
- `llm_budget_days` chỉ đếm reservation mới. Guard dùng cutoff loại trừ được Ops xác minh sau drain và giữ đến UTC midnight đầu tiên tại hoặc sau cutoff. Kiểm guard trong cùng write transaction với reservation, giữ fallback v1 khi guard từ chối.
- Authority mới được công bố sau commit và kiểm schema/integrity/FK. Backup chỉ trả thành công sau giao thức công bố và đồng bộ được platform hỗ trợ. Log Verifier dùng mã, pha, exit code và timeout. MCP v1 giữ diagnostic trả trực tiếp theo hợp đồng hiện hành.

Chi tiết cutover, tương thích và recovery nằm trong [runbook R1](../../deploy/R1_STORAGE_RUNBOOK.md).
## R1.3 — Approved

- **DEC-R1-003 · Structured Diagnostic Boundary.** Subprocess và exception là nguồn chưa tin cậy. Chỉ dùng mã cố định, pha, mã thoát, timeout và mẫu hướng xử lý. Raw subprocess output chỉ dùng nội bộ để nhận dạng lỗi lặp. MCP Bearer không cấp quyền đọc credential hạ tầng. Kho task được đọc trước build/test để tránh biến output của process thành chỉ thị.
- **DEC-R1-004 · Positive Backup Confirmation.** Archive format 2 bổ sung manifest có snapshot identity và ledger receipt độc lập trong mỗi snapshot. Ledger được dựng rỗng trong staging, đồng bộ và publish cùng snapshot. Chỉ chốt receipt sau tất cả checkpoint đồng bộ publication. Dùng SQLite rollback DELETE với synchronous EXTRA cho riêng receipt. Restore/prune kiểm metadata, positive row và snapshot bytes. Không suy ra eligibility từ sự vắng mặt của marker hay sự tồn tại của ledger file. Giữ nguyên schema v2 của authority.
- **Legacy và recovery.** Kiểm mọi legacy record theo hard-rule và đường LLM thực tế của commit `344506ea42c10f9265c3448ca45a4f67e2e974cc`, gồm repeat transitions. Authority khởi động bằng probe read-only. Với journal hot, xác minh clone có cùng DB/journal và provenance v2, rồi kiểm lại identity/digest trước khi cho SQLite recover source trong ranh giới một active owner và ACL thư mục.

[Runbook R1](../../deploy/R1_STORAGE_RUNBOOK.md) · [R1.3 report](https://github.com/anhtai063/supervisor/blob/f838648cc1ae5eba37294b58aad0e8512e023fd2/R1_SECOND_REMEDIATION_REPORT.md)

## R1.7 — Technical acceptance và roadmap

| Quyết định | Phạm vi đã duyệt |
|---|---|
| DEC-R1-005 | R1 technical acceptance **ACCEPTED** dựa trên R1.6. R1 production readiness **PENDING**. R1 deployment **NOT AUTHORIZED**. |
| DEC-R1-006 | Phê duyệt một local commit R1 sau final regression và kiểm tra staged inventory. Push và deployment cần phê duyệt riêng. |
| DEC-R1-007 | Audit Evidence Preservation Exception. Giữ nguyên bytes [R1_INDEPENDENT_REVIEW.md](https://github.com/anhtai063/supervisor/blob/f838648cc1ae5eba37294b58aad0e8512e023fd2/R1_INDEPENDENT_REVIEW.md) (SHA-256 8f88f89d2ee4cd77cefdbeb8adbedf0d577928f732c291a8618632ed4d6204c9). Chỉ chấp thuận trailing whitespace tại dòng 11 trong staged whitespace check. |
| DEC-ROADMAP-001 | Supervisor Dogfooding Pilot **APPROVED AFTER DEPLOYMENT GATES**. Chạy sau deployment được phê duyệt và MCP smoke đạt. |
| DEC-ROADMAP-002 | Phê duyệt định hướng Supervisor-assisted development cho R2–R6, theo approval và acceptance của từng Wave. R2 implementation **BLOCKED UNTIL DOGFOODING GATE**. |

[Xem hồ sơ nghiệm thu R1](https://github.com/anhtai063/supervisor/blob/f838648cc1ae5eba37294b58aad0e8512e023fd2/R1_ACCEPTANCE_REPORT.md).

### Ngoại lệ DEC-ROADMAP-002 cho R2

PO phê duyệt một lần toàn bộ R2.1–R2.6 trên `agent/supervisor` với Supervisor MCP hiện tại, trước Dogfooding Gate chính thức. Supervisor MCP điều phối và kiểm chứng từng task. Agent tự triển khai, sửa lỗi, chạy test, commit, push và gửi SHA cho Supervisor. Chỉ thị hợp lệ trong phạm vi được thực hiện ngay, không cần PO phê duyệt lại từng task hay quyết định kỹ thuật thông thường.

Chỉ hỏi PO khi cần mở rộng phạm vi, quyết định hành vi sản phẩm chưa được duyệt, hoặc gặp blocker không thể tự xử lý. Giữ nguyên hard rules, security boundaries và quyền thực thi của môi trường. Đối soát trạng thái report khi MCP bị gián đoạn trước khi thử lại hoặc chuyển task.

### Phê duyệt R3

PO phê duyệt toàn bộ R3.1–R3.6 trên `agent/supervisor` từ baseline `8bfb2f931572818a5cd7414f3468e1cebfa17972`. Supervisor MCP hiện tại điều phối và kiểm chứng trong phạm vi này. Không cần phê duyệt lại từng task hoặc chờ Dogfooding Gate. Triển khai source và test trong repository, giữ nguyên runtime đang phục vụ.

ADR 04 và PO-03/PO-06 áp dụng cho coverage. Chỉ dùng bằng chứng trực tiếp từ Git snapshot bất biến trong đúng workflow, manifest revision và verification profile. MCP v1 giữ contract hiện tại. Legacy coverage là unknown. Enforce dành cho workflow v2 với manifest đã duyệt sau khi đối chiếu ở chế độ observe.

Operator đăng ký manifest đã duyệt qua `storage_admin.py approve-manifest DATA_DIR MANIFEST`. `SUPERVISOR_COVERAGE_MODE` mặc định là `observe`, ghi kết quả so sánh khi v2 đề xuất hoàn tất. `enforce` áp dụng cổng coverage cho verdict v2 mới. Replay trả verdict đã lưu và các round lịch sử không được bổ sung evidence.

### Phê duyệt R4–R6

PO phê duyệt một lần toàn bộ R4–R6 từ baseline `20bbc4519f02151f169c1a28fa1a43201d735c98`. Supervisor MCP tiếp tục điều phối từng task. Chuyển phase khi đạt tiêu chí nghiệm thu của phase hiện tại, với Agent Resume ở repository sample-pilot theo PO-08. R6 kiểm chứng candidate MCP v2 và các workflow tích hợp trong môi trường riêng. Verdict của runtime điều phối chỉ xác nhận lượt kiểm chứng commit tương ứng.

### R7 — Các quyết định đã được PO phê duyệt

| Quyết định | Nội dung |
|---|---|
| DEC-R7-001 | Ba mode `internal_llm`, `external_api` và `external_mcp` lần lượt dùng engine hiện tại, LLM qua API, và quyết định từ MCP client bên ngoài. |
| DEC-R7-002 | AI PO Delegate được phân tích báo cáo và evidence, đánh giá kiến trúc, yêu cầu sửa lỗi, phân rã và điều phối task, quyết định kỹ thuật và chuyển phase trong roadmap đã duyệt. |
| DEC-R7-003 | Supervisor giữ quyền Git/build/test verification, hard rules, task coverage, request registry, persistence, idempotency, cancellation recovery và budget. Delegate không ghi đè hard rules hoặc kết quả verifier. |
| DEC-R7-004 | Human PO duyệt phạm vi một lần và giữ quyền đổi yêu cầu sản phẩm, mở rộng phạm vi, tăng ngân sách, đổi quyền và duyệt ngoại lệ bảo mật. Delegate không tự mở rộng quyền. |
| DEC-R7-005 | Một Supervisor MCP làm cầu nối giữa Codex và ChatGPT, tái sử dụng R1–R6. |
| DEC-R7-006 | Chọn provider tường minh. Chỉ chuyển provider khi được cấu hình cho phép, không gọi đồng thời và giữ hard rules khi provider lỗi, quá hạn hoặc trả dữ liệu sai. |
| DEC-R7-007 | R7 bắt đầu sau nghiệm thu R6 tại baseline `f05bbb4ea97310f547c84f52525211715ab129cd`. |
| DEC-R7-008 | R7.0 PASS cho MCP bridge cục bộ. Secure MCP Tunnel, MCP Events, Workspace Agent API Trigger và luồng ChatGPT thật → quyết định → Codex thực thi còn chưa xác minh. Dùng tích hợp chính thức và không dùng cookie hoặc ChatGPT session token. |
## Multi-project platform

| PO decision | Approved scope |
| --- | --- |
| DEC-001–003 | Multiple projects share one Supervisor runtime and one MCP endpoint. |
| DEC-004–007 | The portal ships with Supervisor and uses its Python backend, React/Next.js and Tailwind CSS v4 with CLI v4 support. |
| DEC-008–009 | PostgreSQL is the target database. Existing SQLite data moves in a later phase. |
| DEC-010–012 | Register projects through the portal, enforce sequential setup and support shared environment installation and reuse. |

The implementation uses a modular monolith. The SQLite R7 workflow remains its own authority during the transition. PostgreSQL owns managed projects and their execution state. Starlette serves the Next.js static export from the same release and listener. See [Architecture Baseline](../../ARCHITECTURE_BASELINE.md).

## Pilot review mã nguồn PR

PO chọn GitHub trên repository Supervisor cho pilot. Phạm vi triển khai kết
thúc tại review mã nguồn. Reviewer quyết định trên GitHub, người dùng thực hiện
merge. Kết quả review gắn với preflight, task, head SHA và base SHA theo
[hướng dẫn pilot](../../deploy/github-review.md). Quyền phán quyết R7 vẫn theo
DEC-R7-003 và DEC-R7-004.

## GitHub Review automation D1–D7 (2026-12-13)

PO approved extending the pilot to optional automated merge. Existing installations
continue in Manual mode. The pilot's review and SHA checks still apply.

- D1. CLI and MCP use the project Agent credential paired to this checkout. Revocation
  invalidates its evidence. A replacement credential cannot inherit an old request.
- D2. A human reviewer may authorize a GitHub review from Web Admin. Bind the
  review to the exact head, base, workflow, task, policy and request. Keep the
  GitHub marker path available. A self-review never authorizes automatic merge.
- D3. Manual keeps the separate review target. Direct targets main. Integration
  merges to a separate review branch before fast-forwarding main. Never rewrite
  existing branch history. Change of release policy invalidates prior automatic work.
- D4. Automatic merge requires both explicit project opt-in and a configured,
  independently elected worker. No production activation before staging acceptance.
- D5. Dedicated installation credentials perform the authorized branch writes.
  No Agent, reviewer or API credential receives additional GitHub merge rights.
- D6. STOP, generation, role and credential checks apply to every dispatch.
  The committed dispatch intent is the point of no cancellation. A second write
  needs its own authorization. Reconcile uncertain responses before retrying.
- D7. Deployment is independent. Merge completion does not record task completion,
  release acceptance or deployment.

See [operating instructions](../../deploy/github-review.md#tự-động-hóa-d1d7).

## MP-12 — PO decisions D1 and D2 (2026-12-08)

Status: **Implemented and accepted for the MP-12 scope.**
Implementation and acceptance are recorded in `f2a1045` and `d630bbb`.
The later shared-runtime regression is recorded in `379bca9`.

### D1 — D1-c: Full legacy parity

- Persist session round and consecutive failure-signature counters per workflow in PostgreSQL. Use atomic claim/finalize transactions and existing hard-rule precedence.
- Configurable per profile: `max_rounds` defaults to 10 and `max_same_error` defaults to 3. Report 11 is blocked before verification; the third consecutive identical failure is blocked. Reuse existing signature and legacy rule semantics.
- A pass clears the repeated-error counter; a different failure signature starts a new streak. `done` or `blocked` closes the session and resets both counters for the next session.
- Count a claimed interrupted request once; replay and status polling never increment counters. Clearing STOP alone does not reset counters.
- A round-limit block produces no verification evidence or LLM spend. Preserve restart durability, concurrency safety and fencing. Use the next available migration number after inspecting current migrations.

### D2 — D2-c: Fail-closed cancellation and process exit

- Extend existing D2-b: on confirmed ownership loss, stop accepting and dispatching work, cancel in-flight verification and reviewer work, perform bounded cleanup, then terminate the shared runtime with a non-zero exit code.
- Preserve STOP and fencing independently; stale results must not publish. No in-process ownership reacquisition. Account for already dispatched external calls honestly; do not erase incurred usage.
- Shared listener shutdown also interrupts legacy MCP and Web Admin; verify bounded shutdown and recovery on an isolated candidate. Service-manager restart policy belongs to deployment configuration; no production restart is authorized by this decision.
- The original D2-b and FIX-001 runs provided partial evidence. The later MP-12 acceptance covers D2-c.

Phase A: implement approved gaps and focused mandatory verification. Phase B: final concurrency, restart, replay, limit-boundary, ownership-loss and shared-listener shutdown acceptance. Phase C: host deployment only after explicit PO authorization.

## Managed-only runtime (2026-12-12)

The PO approved retiring MCP v1 and using PostgreSQL for the entire running
service. This supersedes the transition-period requirement to keep two listeners
or use SQLite as a live authority. The only MCP route is `/mcp`. It uses project
credentials, workflow UUIDs and the managed request, review and STOP contracts.
The API and setup worker remain separate services.

The source change does not authorize a production deployment or data transfer.
SQLite format support is retained for offline migration and historical recovery.
See [managed cutover](../../deploy/managed-cutover.md) for the import mapping,
archive, explicit STOP hold and rollback boundary.

## Project SQL ownership

Workflow, Verification and Onboarding own the complete statements below, their parameters, transaction boundaries and result handling. Project owns the public SQL expressions that select Project fields, join Project rows, check STOP generation and token authorization, or lock Project rows. These expressions execute within the caller's original statement. The exception permits only the accesses listed here. Adding a statement or widening its Project data access requires review with the PO.

| Caller and statement | Project data and lock scope |
| --- | --- |
| Workflow `ManagedReportStorage.claim_is_active`, report claim lookup | Reads `project_workflows` alongside `managed_report_requests` to check STOP and generation. No explicit row lock. |
| Workflow `ManagedReportStorage.pending_reviews`, pending advisory lookup | Reads the same Project workflow state alongside the report. No explicit row lock. |
| Verification `PreflightQueue.review_status`, finished evidence lookup | Reads `project_workflows` and `project_tokens` alongside `preflight_runs`. No explicit row lock. |
| Verification `PreflightQueue.claim`, expiry update | Reads workflow and token authorization while updating `preflight_runs` under the existing scheduler advisory lock. The update locks affected preflight rows. |
| Verification `PreflightQueue._update`, authorization check for renew and finish | Reads `preflight_runs` and takes `FOR SHARE OF w, t` on workflow and token rows before the fenced preflight update. |
| Onboarding `process_next.lock_next`, queued job selection | Reads `projects.git_remote` and `projects.git_branch` alongside the job, environment profile and activation data. `FOR UPDATE OF j SKIP LOCKED` locks only the selected setup job. |
