# Deploy Supervisor MCP (GĐ A, B và C)

## Chạy thử cục bộ
Từ gốc checkout trên Linux:

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r src/backend/requirements-dev.txt
python -m pytest -q
cd src
cp backend/.env.example .env && sed -i "s/^SUPERVISOR_TOKEN=.*/SUPERVISOR_TOKEN=$(openssl rand -hex 32)/" .env
python backend/server.py          # nghe 0.0.0.0:8765, endpoint /mcp
```

## Cài candidate trên Linux từ checkout sạch

Chạy trên máy thử nghiệm riêng có systemd, Git, Python 3.12, Node.js và pnpm
theo phiên bản trong `src/frontend/package.json`. Hai unit mẫu chạy với user
`agent`, checkout tại `/home/agent/supervisor`. Dùng PostgreSQL riêng và repo
fixture. Chọn SHA đầy đủ của candidate trước khi cài.

```bash
# user agent, từ checkout mới
git clone "$REPO_URL" /home/agent/supervisor
cd /home/agent/supervisor
git checkout --detach "$CANDIDATE_SHA"
test "$(git rev-parse HEAD)" = "$CANDIDATE_SHA"
test -z "$(git status --porcelain)"
python3 -m venv .venv
.venv/bin/python -m pip install -r src/backend/requirements.txt
pnpm install --frozen-lockfile
pnpm run build
test -s src/frontend/out/index.html
test -d src/frontend/out/_next/static
install -m 600 src/backend/.env.example src/.env
```

Hai unit giữ thư mục làm việc `src/` và đọc cấu hình từ `src/.env`.
Trong `src/.env`, đặt token và mật khẩu thử nghiệm. Đặt `REPO_PATH`,
`TEST_CMD` và `DATA_DIR` cho repo mẫu và dữ liệu riêng. Đặt
`SUPERVISOR_POSTGRES_DSN` cho database fixture, `SUPERVISOR_SETUP_ROOT` cho
thư mục hiện hữu mà user `agent` có quyền ghi, và
`SUPERVISOR_SETUP_GIT_HOSTS` cho host Git fixture. Để bật Web Admin, đặt
`SUPERVISOR_ADMIN_SECRET`, `SUPERVISOR_ADMIN_ORIGIN` theo origin HTTPS
nếu kiểm đăng nhập, và
`SUPERVISOR_ADMIN_STATIC_DIR=/home/agent/supervisor/src/frontend/out`.
Đặt `SUPERVISOR_MANAGED_PROFILES` trỏ tới JSON chứa profile của workflow
fixture đã đăng ký. Trước lần khởi động đầu tiên, chạy
`ProjectRegistry(dsn).migrate()` và chuẩn bị workflow cùng token agent bằng
registry của candidate. Dùng đường dẫn tuyệt đối trong profile và file môi
trường.

Để chạy listener bằng tmux:

```bash
tmux new -s supervisor
cd /home/agent/supervisor/src && ../.venv/bin/python backend/server.py
# thoát tmux: Ctrl+b rồi d
```

Để kiểm bằng systemd trên máy candidate, chạy từ gốc checkout. Khởi động
listener trước và chờ nó sẵn sàng để migration PostgreSQL hoàn tất.

```bash
sudo install -m 644 deploy/supervisor{,-setup-worker}.service /etc/systemd/system/
sudo systemd-analyze verify /etc/systemd/system/supervisor{,-setup-worker}.service
sudo systemctl daemon-reload
sudo systemctl start supervisor
# Sau khi MCP ping trả pong:
sudo systemctl start supervisor-setup-worker
systemctl show supervisor supervisor-setup-worker -p User -p WorkingDirectory -p ExecStart -p MainPID -p ActiveState
systemctl show supervisor supervisor-setup-worker -p ControlGroup -p CPUWeight -p IOWeight -p MemoryHigh
sudo journalctl -u supervisor -u supervisor-setup-worker -b
```

### Phân bổ tài nguyên giữa API và setup worker

Chạy hai unit trên máy dùng cgroup v2 với các controller `cpu`, `io` và
`memory`. Kiểm tra hai giá trị `ControlGroup` khác nhau. API ghi job vào
PostgreSQL và setup worker lấy job từ hàng đợi. Các tiến trình Git do
worker khởi chạy dùng chung cgroup với worker.

Khi hai unit cạnh tranh tài nguyên, trọng số CPU và I/O của API là 100,
của worker là 25. Mức chia I/O thực tế phụ thuộc thiết bị và bộ lập lịch.
Worker vẫn có thể dùng CPU nhàn rỗi. `MemoryHigh=30%` là ngưỡng mềm của
worker tính theo RAM máy. Vượt ngưỡng này có thể làm chậm clone và cài đặt.
Dùng `systemd-cgtop` để theo dõi khi có tải. Điều chỉnh ngưỡng theo kích thước
repo và RAM bằng `sudo systemctl edit supervisor-setup-worker.service`,
rồi khởi động lại riêng worker sau khi job hiện tại hoàn tất.

Chờ log `setup worker started` và xác nhận worker xử lý một setup job fixture.
Gọi `ping` trên `/mcp` bằng token fixture và gọi `get_report_status` trên
`/v2/mcp` bằng token agent của workflow fixture cho request ID chưa tồn tại.
Chờ `pong` và `unknown_request`. Kiểm `/admin/` trả 200 và tải một URL
`/admin/_next/static/…` lấy từ HTML vừa trả về. Ghi SHA, unit, đường dẫn
artifact và kết quả. Sau smoke test, chạy
`sudo systemctl stop supervisor-setup-worker supervisor` và kiểm cả hai
unit trở về `inactive`. Nghiệm thu namespace và cgroup cần capability Linux
tương ứng.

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
Biến mới (xem [cấu hình mẫu](../src/backend/.env.example)) gồm `REPO_PATH`, `BUILD_CMD`, `TEST_CMD`, `TEST_TIMEOUT_SEC`,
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
ở thư mục chạy server. Xem [cấu hình mẫu](../src/backend/.env.example). Để trống cả URL lẫn key để dùng luật cứng.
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
python backend/storage_admin.py export "$DATA_DIR" "$DATA_DIR/history.export.jsonl"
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

The source imported from the R7 Linux handoff lives under `src/mcp_tool/reviewer`.
Run `python src/mcp_tool/reviewer/reviewer_worker.py --mcp-url URL --bindings FILE`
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

## Rollback runtime từ `33f9dea` về `5fa66d9`

Thực hiện trên host production bằng tài khoản `ubuntu` sau khi được phê
duyệt rollback. Hai commit có cùng cây Git, dùng chung cấu hình production
và schema PostgreSQL `019`. Giữ nguyên PostgreSQL, SQLite, listener HTTPS
và cấu hình workflow. Giữ sẵn bản sao lưu đã kiểm tra khôi phục trước khi
chuyển tiến trình.

### Chuẩn bị và chuyển runtime

1. Đợi báo cáo legacy đang `registered` hoặc `running` và báo cáo managed
   đang `running` hoàn tất. Kiểm tra schema vẫn ở `019`, dịch vụ đang chạy
   đúng `33f9dea` và launcher của hai bản đọc cùng cấu hình production.
   So sánh cấu hình trong bộ nhớ, tránh ghi giá trị bí mật vào log.
2. Chuẩn bị một workflow thử nghiệm riêng với profile có filesystem scope,
   namespace bắt buộc và `network=loopback`. Dùng fixture lỗi ở mục nghiệm
   thu hoặc fixture tương đương. Nếu dùng profile tạm do launcher nạp lúc
   khởi động, chuẩn bị profile trước khi chuyển runtime và dành một request
   ID mới cho lần kiểm tra này.
3. Chạy khối lệnh dưới đây trong một phiên Bash. Các launcher của cả hai
   bản dùng chế độ `candidate` với systemd user unit hiện tại.

```bash
set -euo pipefail
umask 077
base=/home/ubuntu/supervisor-canary-a
current="$base/releases/33f9dea8b6ea2bbc8692378d7860c7ff19a49b38"
target="$base/releases/5fa66d955accb3355f8104f81557d59de3f64a33"
python="$base/venv-379bca9/bin/python"
unit=supervisor-companion-review-timeout-a.service

check_runtime() {
    local release="$1" pid
    systemctl --user is-active --quiet "$unit"
    pid="$(systemctl --user show "$unit" -p MainPID --value)"
    test "$pid" -gt 0
    tr '\0' '\n' <"/proc/$pid/cmdline" | grep -Fx "$release/source/src/server.py" >/dev/null
    test "$(cat "/proc/$pid/attr/current")" = 'supervisor-umbraco-canary-runtime (enforce)'
}

switch_runtime() {
    local release="$1" state
    test -r "$release/launch.py" && test -r "$release/source/src/server.py" || return 1
    systemctl --user stop "$unit" || return 1
    for attempt in $(seq 1 25); do
        state="$(systemctl --user show "$unit" -p LoadState --value 2>/dev/null || true)"
        if [ -z "$state" ] || [ "$state" = not-found ]; then
            systemd-run --user --quiet --unit="$unit" --collect -p TimeoutStopSec=45s \
                -p "StandardOutput=append:$release/private/runtime-manual-switch.log" \
                -p StandardError=inherit -- "$python" -B "$release/launch.py" candidate
            return $?
        fi
        sleep .2
    done
    return 1
}

check_runtime "$current"
switch_runtime "$target"
```

### Xác minh và quyết định kết thúc

1. Khi listener sẵn sàng, chạy `check_runtime "$target"` trong cùng phiên
   Bash. Xác nhận `ping` trả `pong` trên `/mcp` và kết nối MCP managed qua
   HTTPS trên `/v2/mcp`.
2. Đọc cấu hình workflow từ PostgreSQL và xác nhận mọi workflow đang
   hoạt động vẫn có `private_loopback=true` (baseline **2/2**). Chạy
   `src/tests/test_isolated_executor.py::test_private_loopback_is_usable_without_reaching_the_host`
   từ checkout của SHA đích trong môi trường kiểm thử cô lập có namespace
   thật. Test phải chạy và đạt. Nó kiểm tra kết nối loopback nội bộ thành
   công và listener bên ngoài namespace không thể truy cập.
3. Với SHA đích và request ID mới, gọi `report_and_wait` trên workflow
   kiểm thử của repo Supervisor. Xác nhận `done` và verifier thoát mã
   `0`. Gọi `get_report_status` với cùng request ID để xác nhận
   `finalized` và `canonical_sha=5fa66d955accb3355f8104f81557d59de3f64a33`.
4. Trên workflow managed thử nghiệm, dùng request ID mới và gọi
   `report_and_wait` với SHA của fixture lỗi. Xác nhận `tests_failed` và
   đúng SHA fixture, ID từng test lỗi, giai đoạn và lệnh chạy lại trong
   `verification`. Gọi `get_report_status` với cùng workflow và request
   ID. Kết quả phải là `finalized` với chẩn đoán trùng trong
   `result.verification`. Chạy lại `rerun_argv` từ checkout đúng SHA
   trong môi trường của profile để xác nhận đúng test lỗi. Dùng dấu kiểm
   tra riêng cho đầu ra test và cho `test_output`, rồi xác nhận cả hai
   phản hồi đều không chứa các dấu này hoặc traceback thô.
5. Thu hồi token thử nghiệm và gỡ profile tạm. Ghi SHA runtime, request ID,
   SHA fixture, ID test lỗi, lệnh chạy lại và kết quả xác minh. Chỉ ghi
   metadata đã lọc. Nếu bước khởi động hoặc nghiệm thu thất bại, thu dọn
   fixture, chạy `switch_runtime "$current"`, rồi xác nhận lại SHA
   `33f9dea`, `ping` và trạng thái dịch vụ. Nếu không phục hồi được,
   báo ngay cho người vận hành.



## Cấu hình nhánh phát hành theo project

Trong Web Admin, mở project và chọn **Nhánh phát hành**. Admin lưu nhánh
nhận PR/MR để review và nhánh chính. Viewer xem được cấu hình đã lưu. PostgreSQL
lưu một cặp nhánh cho mỗi project trong migration 020. Project hiện có bắt đầu
với trạng thái chưa cấu hình. Mỗi lần thay đổi tạo một mục audit. Cấu hình
này dành cho luồng phát hành. Managed verifier tiếp tục đọc nhánh đã đăng ký
với project. Web Admin kiểm tra cú pháp tên nhánh và yêu cầu hai tên khác nhau.

Staging và Production dùng database riêng. Chạy migration trên Staging rồi
xác nhận lưu, đọc lại sau restart và kiểm tra cách ly hai project trước khi
chuyển bản phát hành sang Production. Migration chỉ thêm bảng. Nếu quay về
bản ứng dụng trước, giữ bảng 020 và cấu hình đã lưu để bản mới đọc lại khi
chạy tiếp.

## Vận hành Management Portal

- Để tạo tài khoản quản trị đầu tiên trên host có cấu hình `SUPERVISOR_POSTGRES_DSN`, chạy `python tools/create_first_admin.py USERNAME` và nhập mật khẩu khi được nhắc. Chế độ `--password-stdin` đọc một dòng từ stdin. Lệnh chỉ hoạt động khi cơ sở dữ liệu chưa có tài khoản. Sau khi xác minh đăng nhập bằng tài khoản cá nhân, đặt `SUPERVISOR_MANAGEMENT_SECRET_LOGIN=off` nếu muốn tắt đăng nhập bằng shared secret.
- Cấu hình `SUPERVISOR_VAULT_KEYS` theo [cấu hình mẫu](../src/backend/.env.example) để dùng kho thông tin xác thực Git. Web Admin quản lý token theo repository đã đăng ký. Khi luân chuyển khóa, giữ khóa cũ trong danh sách đến khi mã hóa lại xong dữ liệu hiện có.
- [Setup worker](supervisor-setup-worker.service) chạy dưới systemd và không mở cổng riêng. Khi nhận SIGTERM, worker hoàn tất job đang chạy trước khi dừng. Giữ thời gian dừng của systemd phù hợp với giới hạn Git trong [cấu hình mẫu](../src/backend/.env.example).

## Phục hồi managed runtime

Runtime ghi `managed_runtime_ownership_lost` khi mất PostgreSQL advisory lock. Các công việc đang chạy bị hủy và MCP cùng Web Admin sẽ đóng listener. Sau khi service chạy lại, tra cứu báo cáo bằng request ID và commit gốc. Chỉ tạo request ID mới để thử lại sau khi xác nhận yêu cầu cũ đã kết thúc ở trạng thái `interrupted`.

Xem [quyết định MP-12](../src/backend/DECISIONS.md#mp-12--po-decisions-d1-and-d2-2026-12-08) về giới hạn số vòng, lỗi lặp và cơ chế dừng.

## Coverage khi nâng cấp managed runtime

Verdict managed mới chỉ tính bằng chứng PASS có khóa `managed-coverage-v2`
khớp với profile hiện hành. Sau nâng cấp, bằng chứng mang khóa cũ cần chạy
lại. Khi đổi chính sách thực thi hoặc đường dẫn công cụ, các bằng chứng của
profile trước cũng cần chạy lại. Dùng request ID mới để báo cáo lại từng
commit hoàn thành gốc còn thiếu coverage, rồi chạy lại báo cáo hoàn tất.
Exact replay theo ID cũ vẫn trả verdict đã lưu. Dự trù thời gian build/test,
số vòng và ngân sách reviewer nếu workflow có bật review.
