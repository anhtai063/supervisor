# Deploy Supervisor MCP (GĐ A, B và C)

## Chạy thử cục bộ
```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
pytest -q
cp .env.example .env && sed -i "s/^SUPERVISOR_TOKEN=.*/SUPERVISOR_TOKEN=$(openssl rand -hex 32)/" .env
python server.py          # nghe 0.0.0.0:8765, endpoint /mcp
```

## Deploy lên Linux
```bash
# trên Linux, user `agent`
git clone <repo> ~/supervisor && cd ~/supervisor
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env && chmod 600 .env   # rồi sửa SUPERVISOR_TOKEN
```

**Cách 1 - tmux (đúng kế hoạch GĐ 2):**
```bash
tmux new -s supervisor
cd ~/supervisor && .venv/bin/python server.py   # server tự đọc .env
# thoát tmux: Ctrl+b rồi d
```

**Cách 2 - systemd (bền hơn):**
```bash
sudo cp deploy/supervisor.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now supervisor
journalctl -u supervisor -f
```

Khuyến nghị: đặt `SUPERVISOR_HOST` = IP Tailscale của Linux (`tailscale ip -4`)
thay vì 0.0.0.0, để cổng không lộ ra mạng khác (đừng đặt loopback, xem mục Host header).

## Host header và allowed hosts
SDK MCP chỉ bật chặn Host lạ (chống DNS rebinding) khi `SUPERVISOR_HOST` là
`127.0.0.1`, `localhost` hoặc `::1`; khi đó chỉ Host loopback được nhận, còn
tên miền tailnet (vd `linux.tailnet.ts.net`) và IP `100.x` bị trả **421**.
Đã có test cho cả hai trường hợp (`tests/test_host.py`).

- Cấu hình khuyến nghị: `SUPERVISOR_HOST=0.0.0.0` hoặc IP Tailscale (`tailscale ip -4`).
  Với hai cách này cả `http://linux.tailnet.ts.net:8765/mcp` lẫn `http://100.x.x.x:8765/mcp` đều chạy.
- Nếu bắt buộc bind loopback (vd đặt sau `tailscale serve`/reverse proxy) thì phải nới
  allowed hosts: truyền `TransportSecuritySettings(enable_dns_rebinding_protection=True,
  allowed_hosts=["linux.tailnet.ts.net:*", "100.*:*"...])` vào `FastMCP(...,
  transport_security=...)` trong `build_mcp()`. Mã hiện **chưa** có tùy chọn này
  (không thêm tính năng ở bản vá), nên chưa hỗ trợ cấu hình đó.
- Dù chặn Host hay không, mọi request vẫn phải có bearer token đúng.

## Kiểm tra từ Windows
```powershell
curl.exe -i -X POST http://100.x.x.x:8765/mcp   # phải ra 401
```

## Khai báo trong Codex Desktop (`%USERPROFILE%\.codex\config.toml`)
```toml
[mcp_servers.supervisor]
url = "http://100.x.x.x:8765/mcp"
bearer_token_env_var = "SUPERVISOR_TOKEN"   # đặt biến môi trường ở Windows
tool_timeout_sec = 900   # >= 2*TEST_TIMEOUT_SEC + 180 (xem GĐ B)
```
Nếu phiên bản Codex chưa hỗ trợ `url` hoặc `bearer_token_env_var`, dùng cầu nối:
```toml
[mcp_servers.supervisor]
command = "npx"
args = ["-y", "mcp-remote", "http://100.x.x.x:8765/mcp",
        "--header", "Authorization: Bearer ${SUPERVISOR_TOKEN}",
        "--allow-http"]
env = { SUPERVISOR_TOKEN = "<token>" }
tool_timeout_sec = 900   # >= 2*TEST_TIMEOUT_SEC + 180 (xem GĐ B)
```
Tên khóa có thể khác theo phiên bản; đối chiếu tài liệu Codex đang dùng (chưa kiểm chứng ở đây).

## GĐ B: `report_and_wait`
Biến mới (xem `.env.example`): `REPO_PATH`, `BUILD_CMD`, `TEST_CMD`, `TEST_TIMEOUT_SEC`,
`MAX_ROUNDS`, `MAX_SAME_ERROR`, `DATA_DIR`. Server từ chối khởi động nếu thiếu `REPO_PATH`/`TEST_CMD`.

- Verifier lấy commit bằng `git fetch` trong `REPO_PATH`, nên **Codex phải push commit lên remote** trước khi báo cáo.
- `BUILD_CMD`/`TEST_CMD` chạy không qua shell, trong worktree sạch, với môi trường đã bỏ `SUPERVISOR_TOKEN`,
  `LLM_KEY`, `NOTIFY_URL`. Dùng đường dẫn tuyệt đối tới công cụ trong venv của dự án.
- Linux dùng cú pháp trích dẫn POSIX. Khi chạy Verifier cục bộ trên Windows, dùng dấu nháy kép
  cho đường dẫn hoặc đối số có khoảng trắng, ví dụ `"C:\Program Files\Python\python.exe" -X utf8 -m pytest -q`.
  Dùng executable trực tiếp; cấu hình Windows từ chối `.bat` và `.cmd`. Log build/test được đọc theo UTF-8.
  Hướng dẫn triển khai service ở trên áp dụng cho Linux.
- `TEST_TIMEOUT_SEC` áp dụng riêng cho build và test; hãy đặt `tool_timeout_sec` của Codex >= `2 * TEST_TIMEOUT_SEC + 180`.
- **Dừng khẩn cấp:** `touch $REPO_PATH/STOP` trên Linux; lần báo cáo kế tiếp trả `blocked` (không chạy test). Xóa file để chạy lại.
- Dữ liệu R1 nằm trong `$DATA_DIR/supervisor.sqlite3`. Đọc hướng dẫn
  [migration, export, backup và rollback](R1_STORAGE_RUNBOOK.md) trước cutover.

Trên `/v2/mcp`, khi `TEST_CMD` gọi trực tiếp `pytest` hoặc `python -m pytest`, báo cáo lỗi kèm
`verification` với SHA đầy đủ, fingerprint của profile và tối đa 10 mục lỗi.
Mỗi mục có ID pytest, giai đoạn và lệnh tái hiện. Chạy `rerun_argv` từ thư mục
gốc của checkout đúng SHA, trong môi trường của profile. `rerun_command` dùng
cú pháp POSIX. Các tùy chọn hoặc biến môi trường riêng của profile vẫn cần
thiết lập theo cấu hình đã duyệt.

`get_report_status` trả cùng chẩn đoán trong `result` sau khi báo cáo hoàn tất.
Đầu ra thô và traceback không đi vào chẩn đoán. Báo cáo vẫn giữ mã thoát và
trạng thái khi pytest kết thúc trước khi xuất báo cáo, khi dùng runner khác
hoặc khi ID bị loại qua kiểm tra dữ liệu. Báo cáo đã lưu trước lần nâng cấp
giữ nguyên nội dung.

### GĐ B.1 — Codex tự báo bị kẹt

Gọi `report_and_wait` với `summary` dạng `BLOCKED: lý do`. Sau khi bỏ khoảng trắng
ở hai đầu, summary phải bắt đầu đúng bằng `BLOCKED:` và khớp chữ hoa. Thứ tự ưu tiên
là file `STOP`, báo cáo tự khai bị kẹt, rồi các luật GĐ B.

Báo cáo tự khai trả `verdict="blocked"`, `rule="self_reported"` và
`source="hard_rule"`. Trường `assessment` chứa tối đa 500 ký tự của lý do.
Supervisor bỏ qua Verifier, chốt một round trong SQLite và đóng phiên.

### GĐ C — Supervisor LLM

Đặt `LLM_URL`, `LLM_KEY` và `LLM_MODEL_STRONG` trong môi trường hoặc trong `.env`
ở thư mục chạy server. Xem `.env.example`. Để trống cả URL lẫn key để dùng luật cứng.
LLM chỉ tham gia khi luật cứng trả `continue`. Đề xuất `done` bị bác và chỉ thị
không phù hợp có thể được thay bằng chỉ thị của luật cứng.

Mỗi lần gọi gateway có timeout 120 giây. Nếu JSON không hợp lệ, Supervisor thử
lại một lần khi còn ngân sách. Với LLM bật, đặt `tool_timeout_sec` tối thiểu
`2 * TEST_TIMEOUT_SEC + 180 + 240` giây (1020 giây với timeout test mặc định).
`DAILY_STRONG_BUDGET` mặc định 100 lượt gọi mỗi ngày UTC, tính cả
retry và lần gọi lỗi. Bộ đếm nằm trong SQLite. History ghi nguồn quyết định,
lý do fallback và số token thực tế khi gateway có báo usage.

Khi đề xuất bị bác, xem `llm_verdict` và `overruled_by`. R1 ghi chỉ thị mẫu
trong `final_instruction` và bỏ preview tự do của gateway khỏi history.

Từ thư mục `src`, xem 5 vòng gần nhất hoặc chọn số vòng bằng `--last`.

```bash
python storage_admin.py export "$DATA_DIR" "$DATA_DIR/history.export.jsonl"
python ../tools/show_history.py "$DATA_DIR/history.export.jsonl"
python ../tools/show_history.py "$DATA_DIR/history.export.jsonl" --last 10
```

Nếu đặt `NOTIFY_URL`, Supervisor gửi POST JSON khi kết quả cuối là `blocked` hoặc
`done`. Payload có verdict, lý do, task đang mở nếu tìm được và hash commit nếu
hợp lệ. Kết quả `self_reported` có thêm rule và source. Lỗi webhook được ghi log.

### Thử từ Codex bằng repo mẫu
```bash
# 1) Trên Linux (user agent): tạo repo mẫu
bash deploy/make_sample_repo.sh ~/sample
#    -> ~/sample/origin.git (remote cho Codex), ~/sample/repo (REPO_PATH của Verifier)

# 2) Trong .env: REPO_PATH=/home/agent/sample/repo
#                TEST_CMD=python3 -m unittest discover -v
#                DATA_DIR=/home/agent/supervisor-data ; rồi khởi động lại server
```
```powershell
# 3) Trên Windows: clone qua SSH trên Tailscale, mở thư mục này trong Codex Desktop
git clone agent@100.x.x.x:/home/agent/sample/origin.git sample
```
4) Dán vào Codex (chưa có `AGENTS.md` ở GĐ B nên phải nhắc rõ):

> Làm việc theo TASKS.md. Sau mỗi task: chạy test, đổi `- [ ]` thành `- [x]`, commit, `git push origin HEAD:main`,
> rồi gọi tool `report_and_wait` (summary ngắn, commit là hash đầy đủ). Làm đúng `next_instruction` trả về.
> Nếu bị kẹt, gọi tool với summary dạng `BLOCKED: lý do`.
> Không kết thúc lượt và không hỏi tôi cho đến khi nhận `done` hoặc `blocked`. Bắt đầu bằng task đầu tiên.

5) Kỳ vọng: vòng thứ 3 (task cuối đã tick) trả `done`. Kiểm tra JSONL đã export.
Thử thêm: cố ý làm hỏng test để thấy `continue` kèm đuôi log; lặp lỗi y hệt 3 lần để thấy `blocked`;
`touch ~/sample/repo/STOP` để thử dừng khẩn cấp.

**Qua cửa GĐ 3:** Codex tự làm liên tiếp ít nhất 3 task mà bạn không can thiệp.

## Qua cửa GĐ 2
Trong Codex: "gọi tool ping" -> `pong`; rồi "gọi ping với sleep_seconds=90" -> vẫn `pong`.
`sleep_seconds` hợp lệ trong [0, 300]; ngoài khoảng tool trả lỗi.
# Reviewer Worker

The source imported from the R7 Linux handoff lives under `src/reviewer`.
Run `python src/reviewer/reviewer_worker.py --mcp-url URL --bindings FILE`
from the repository root. The endpoint is shared by every binding. Supply a
JSON list with `project_id`, `workflow_id`, `repo_path`, `model`, `schema`,
`instructions` and `token_env` in each entry. The IDs are UUIDs. Use
operator-provisioned repository paths and a distinct project-scoped
environment credential named `SUPERVISOR_REVIEWER_TOKEN_…` per project.
Use absolute paths for repositories, schema files and instructions.

The worker checks the server's context digest, project ID, workflow ID and
full commit before opening the configured repository. Managed review requires
a Supervisor runtime that publishes those context fields. For legacy R7,
use `--repo-path`, `--schema` and `--instructions` with
`SUPERVISOR_DECISION_REVIEW_TOKEN` instead of a bindings file.

## Nghiệm thu production ngày 2026-12-10

Đã nghiệm thu bản triển khai từ `main` tại SHA
`33f9dea8b6ea2bbc8692378d7860c7ff19a49b38`. Tiến trình MCP trên host
được đối chiếu với đúng SHA. Schema PostgreSQL ở phiên bản `019`; lượt
triển khai này không chạy migration.

Tag production `production-2026-12-10-33f9dea` trỏ tới SHA đã nghiệm thu.
[GitHub Release production](https://github.com/anhtai063/supervisor/releases/tag/production-2026-12-10-33f9dea).

### Kiểm thử sau triển khai

- Request ID `supervisor-reverify-33f9dea-20261210T082857758Z`.
  `report_and_wait` trả `verdict=done`. `get_report_status` trả
  `status=finalized` và `canonical_sha` trùng SHA triển khai. Verifier
  hoàn tất bước `test` với mã thoát `0`.
- Lượt chạy đích danh trên bản sao cô lập của cùng SHA xác nhận **17/17 test
  từng lỗi đạt**, gồm 15 lỗi setup và 2 lỗi isolated executor trước đây.
  Không có test nào bị bỏ qua.
- Cả **2/2 workflow managed đang hoạt động** giữ `private_loopback=true`.
  Kiểm thử cô lập xác nhận tiến trình dùng được loopback trong namespace
  riêng và không truy cập được listener trên host. AppArmor ở chế độ
  `enforce` trên tiến trình phục vụ MCP.

### Chẩn đoán managed qua HTTPS

Request ID `postdeploy-8920477aba474ddb85c6e6194d75ec96` chạy một test
cố ý thất bại trong workflow thử nghiệm. SHA của commit mẫu là
`a8ca081b2c3e67807e5f64706eecf8a9b7d7c95c`.

- `report_and_wait` trả `verification.commit` đúng SHA mẫu và
  `verification.state=tests_failed`. Mục lỗi có ID
  `test_release_probe.py::test_release_diagnostic`, giai đoạn `call`
  và lệnh chạy lại bên dưới.
- `get_report_status` trả `status=finalized` và cùng chẩn đoán trong
  `result.verification`. Đã đối chiếu SHA, ID và lệnh với báo cáo lưu
  trên host.
- Chạy lệnh từ thư mục gốc của checkout mẫu trong môi trường thử nghiệm
  tái hiện đúng một lỗi. Cả hai phản hồi đều không chứa dấu kiểm tra từ
  đầu ra pytest hoặc nội dung `test_output` đã gửi. Token thử nghiệm
  đã được thu hồi và profile tạm đã được gỡ.

```bash
python -m pytest -q --rootdir . -- test_release_probe.py::test_release_diagnostic
```
