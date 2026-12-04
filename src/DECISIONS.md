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
- **V4. Host header:** thêm `tests/test_host.py`. Kết quả đo được: bind `0.0.0.0` chấp nhận cả Host tên miền tailnet và IP `100.x`; bind `127.0.0.1` thì SDK trả 421 với Host lạ. Cách xử lý ghi trong `deploy/README.md`. Mã chưa có tùy chọn allowed hosts nên không thêm; nếu cần bind loopback thì đó là việc cho giai đoạn sau.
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
