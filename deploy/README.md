# Triển khai Supervisor MCP dùng PostgreSQL

Listener phục vụ MCP tại `/mcp`. Cấu hình `SUPERVISOR_POSTGRES_DSN` và
`SUPERVISOR_MANAGED_PROFILES` hoặc bật `SUPERVISOR_PORTAL_ACTIVATION=on`.
Mỗi client MCP dùng token agent hoặc reviewer của dự án. Nếu chuyển từ
listener hoặc cấu hình cũ, dùng [runbook cutover](managed-cutover.md).

## Chạy thử cục bộ
Từ gốc checkout trên Linux, chuẩn bị môi trường và file cấu hình:

```bash
python3 -m venv .venv && . .venv/bin/activate
python -m pip install -r src/backend/requirements.txt
install -m 600 src/backend/.env.example src/.env
```

Điền DSN của PostgreSQL thử nghiệm và cấu hình workflow theo mục candidate,
rồi chạy `cd src && python backend/server.py`.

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
Đặt `SUPERVISOR_POSTGRES_DSN` cho database fixture, rồi chọn cách cấu hình
workflow:

- **Profile do người vận hành quản lý.** Chạy `migrate_postgres(dsn)` từ `modules.bootstrap.infrastructure.postgres_migrations`
  và chuẩn bị project, workflow và token agent trong registry của candidate.
  Đặt `SUPERVISOR_MANAGED_PROFILES` trỏ tới file JSON chứa danh sách profile
  của workflow đã đăng ký. Dùng đường dẫn tuyệt đối trong profile và file
  môi trường.
- **Onboarding qua Web Admin.** Đặt `SUPERVISOR_PORTAL_ACTIVATION=on` và
  `SUPERVISOR_SETUP_ROOT` trỏ tới thư mục hiện hữu mà user `agent` có quyền
  ghi. Đặt `SUPERVISOR_SETUP_GIT_HOSTS` cho host Git fixture. Bật Web Admin
  và chuẩn bị workflow theo [hướng dẫn portal](portal-activation.md).

Để bật Web Admin, đặt `SUPERVISOR_ADMIN_SECRET`,
`SUPERVISOR_ADMIN_ORIGIN` theo origin HTTPS và
`SUPERVISOR_ADMIN_STATIC_DIR=/home/agent/supervisor/src/frontend/out`.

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
# Sau khi get_report_status với token fixture trả unknown_request:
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
Gọi `get_report_status` trên `/mcp` bằng token agent của dự án fixture, UUID
workflow và request ID chưa tồn tại. Chờ `unknown_request`. Kiểm `/admin/`
trả 200 và tải một URL
`/admin/_next/static/…` lấy từ HTML vừa trả về. Ghi SHA, unit, đường dẫn
artifact và kết quả. Sau smoke test, chạy
`sudo systemctl stop supervisor-setup-worker supervisor` và kiểm cả hai
unit trở về `inactive`. Nghiệm thu namespace và cgroup cần capability Linux
tương ứng.

Khuyến nghị: đặt `SUPERVISOR_HOST` = IP Tailscale của Linux (`tailscale ip -4`)
thay vì 0.0.0.0, để cổng không lộ ra mạng khác (đừng đặt loopback, xem mục Host header).

## Host header và origin HTTPS

Khi đi qua reverse proxy HTTPS, đặt `SUPERVISOR_MCP_HTTPS_ORIGIN` thành
origin công khai chính xác, ví dụ `https://mcp.example.org`. Origin chỉ gồm
scheme và host, có thể kèm cổng 443. Proxy chuyển request tới đúng `/mcp`,
giữ Host và header Authorization. Với origin này, listener cấu hình
allowlist cho host công khai và địa chỉ bind trực tiếp.

Nếu để trống origin và bind loopback, SDK MCP áp dụng kiểm tra DNS rebinding
cho địa chỉ loopback. Host tailnet hoặc IP khác có thể bị trả `421`. Với kết
nối trực tiếp qua tailnet, đặt `SUPERVISOR_HOST` là IP Tailscale của host.
Mỗi request MCP phải có bearer token hợp lệ cho project.

## Kiểm tra từ Windows

Gửi POST thiếu bearer token tới listener đã chạy. Kỳ vọng HTTP `401`.

```powershell
curl.exe -i -X POST https://mcp.example.org/mcp
```

## Kết nối Codex Desktop theo từng project trên Windows

Triển khai đồng bộ API và worker có migration `026_agent_connectors.sql` trước khi
cấp mã. Dùng một HTTPS origin cho Web Admin, `/api/connector/exchange` và `/mcp`.
Đặt `SUPERVISOR_ADMIN_ORIGIN` và `SUPERVISOR_MCP_HTTPS_ORIGIN` theo origin đó.
Proxy cần giữ Host, chuyển Authorization và chỉ nhận scheme chuyển tiếp từ proxy
tin cậy. Tắt ghi log nội dung request và response cho các route cấp, đổi mã.

1. Từ checkout Supervisor đã duyệt, cài một lần bằng Python 3.11 trở lên.
   Để tránh tạo build artifacts trong source, dùng bản sao tạm.

   ```powershell
   $package = Join-Path $env:TEMP ([guid]::NewGuid().ToString())
   Copy-Item -Recurse src/mcp_tool/connector $package
   pipx install $package
   ```

2. Trong Web Admin, Admin chọn project, **Kết nối Codex Desktop**, tên thiết bị
   và workflow đang chạy. Mã một lần có hiệu lực năm phút. STOP làm mất hiệu lực mã.
3. Mở terminal tại thư mục gốc Git của project có `origin` HTTPS khớp đăng ký.
   Chạy `supervisor-connector link --server https://supervisor.example.org` với
   origin tin cậy của Web Admin, nhập mã khi được hỏi. Mỗi checkout có một liên kết.
   Dùng hai checkout riêng nếu cần đồng thời hai môi trường của cùng repo.
4. Mở project đã tin cậy trong Codex Desktop và bắt đầu thread mới.
   Connector tạo mục STDIO `supervisor_connector` trong `.codex/config.toml`
   và vô hiệu hóa cấu hình HTTP `supervisor` trong project. Giữ file này cục bộ
   vì đường dẫn Python phụ thuộc máy. Các project dùng chung tên MCP.

Agent chỉ gọi được workflow đã liên kết. Windows Credential Manager lưu thông tin
theo thư mục thực của checkout. Người dùng Windows có quyền chạy mã tùy ý dưới
cùng tài khoản có thể đọc kho này. Dùng tài khoản Windows riêng cho các miền
tin cậy khác nhau. Khi di chuyển hoặc xóa checkout, thu hồi thiết bị cũ.

**Đổi khóa và thu hồi.** Chọn thiết bị trong Web Admin và tạo mã đổi khóa.
Chạy lại lệnh link tại cùng checkout. Server thu hồi khóa cũ trong transaction
cấp khóa mới. Mở thread mới để nạp khóa. Nếu mất phản hồi hoặc lưu khóa thất bại,
làm mới danh sách, thu hồi thiết bị mới phát sinh rồi ghép lại. Thu hồi chặn
request tiếp theo. Nhật ký audit ghi hoạt động quản trị thiết bị.

**Rollback.** Chặn trao đổi mã và dừng tất cả tiến trình API trước khi hạ phiên bản.
Thu hồi toàn bộ token có `connector_workflow_id IS NOT NULL` trong `project_tokens`,
xóa mã chưa dùng trong `project_connector_codes`, kiểm tra không còn token connector
đang hoạt động. API cũ có thể coi token này là quyền Agent trên toàn project.
Kiểm tra tương thích ledger migration trước khi khởi động bản cũ.

## Khai báo HTTP thủ công trong Codex Desktop (`%USERPROFILE%\.codex\config.toml`)

```toml
[mcp_servers.supervisor]
url = "https://mcp.example.org/mcp"
bearer_token_env_var = "SUPERVISOR_PROJECT_AGENT_TOKEN"
tool_timeout_sec = 900
```

Đặt `SUPERVISOR_PROJECT_AGENT_TOKEN` trong môi trường của **client** bằng
token agent đã cấp cho dự án. Dùng giá trị `tool_timeout_sec` đủ cho build,
test và thời gian chờ reviewer của profile. Đối chiếu tên khóa với phiên
bản Codex đang dùng.

## Gửi báo cáo và xem trạng thái

1. Push commit lên remote của dự án rồi gọi `report_and_wait` tại `/mcp`
   với `workflow_id` là UUID, `request_id` mới, `summary` và `commit` là SHA
   đầy đủ. Nếu workflow dùng manifest, gửi `task_id` và `manifest_revision`
   đã duyệt tương ứng. `test_output` là tùy chọn để tham khảo.
2. Nếu kết nối hết hạn, gọi `get_report_status` với cùng UUID và request ID.
   Khi gửi lại, giữ nguyên mọi tham số của báo cáo cũ. Dùng request ID mới
   cho payload khác hoặc lần chạy lại đã được xác nhận.
3. Xem `verdict`, `assessment` và `next_instruction` trong phản hồi. Để
   báo bị kẹt, đặt `summary` bắt đầu bằng `BLOCKED:` kèm lý do.

Khai báo lệnh build tùy chọn, lệnh test bắt buộc và thời hạn trong profile
của workflow hoặc qua onboarding. Verifier dùng Git và chạy lệnh trực tiếp
dưới chính sách cô lập của workflow. Dùng đường dẫn tuyệt đối cho công cụ
đã duyệt. Với profile do người vận hành quản lý, `test_timeout_sec` áp dụng
riêng cho build và test. Trên Windows, đặt dấu nháy kép quanh đường dẫn có
khoảng trắng và dùng executable trực tiếp. Verifier từ chối `.bat` và `.cmd`.

Dùng nút **STOP** của workflow trong Web Admin để dừng, rồi **Gỡ STOP**
khi được phép tiếp tục. STOP dùng trạng thái và generation trong
PostgreSQL để chặn công bố kết quả đã mất hiệu lực.

Khi lệnh test gọi trực tiếp `pytest` hoặc `python -m pytest`, báo cáo lỗi
có thể trả `verification` với SHA đầy đủ, fingerprint của profile và tối đa
10 mục lỗi. Mỗi mục có ID pytest, giai đoạn và lệnh tái hiện. Chạy
`rerun_argv` từ thư mục gốc của checkout đúng SHA, trong môi trường của
profile. `rerun_command` dùng cú pháp POSIX.

`get_report_status` trả cùng chẩn đoán trong `result` sau khi báo cáo hoàn
tất. Đầu ra thô và traceback không đi vào chẩn đoán. Kết quả đã lưu giữ
nguyên khi gửi lại cùng payload.

## Reviewer worker

Run `python src/mcp_tool/reviewer/reviewer_worker.py --mcp-url https://mcp.example.org/mcp --bindings FILE`
from the repository root. The endpoint is shared by every binding. Supply a
JSON list with `project_id`, `workflow_id`, `repo_path`, `model`, `schema`,
`instructions` and `token_env` in each entry. The IDs are UUIDs. Use
operator-provisioned repository paths and a distinct project-scoped
environment credential named `SUPERVISOR_REVIEWER_TOKEN_…` per project.
Use absolute paths for repositories, schema files and instructions.

The worker checks the server's context digest, project ID, workflow ID and
full commit before opening the configured repository.

## Lịch sử nghiệm thu production ngày 2026-12-10

Mục này ghi lại kết quả của release cũ khi hệ thống còn phục vụ hai endpoint.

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

## Rollback lịch sử từ `33f9dea` về `5fa66d9`

Quy trình dưới đây chỉ dành cho hai release cũ được ghi đích danh. Rollback
sau khi chuyển sang managed PostgreSQL dùng [runbook cutover](managed-cutover.md).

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
   `tests/system/test_isolated_executor.py::test_private_loopback_is_usable_without_reaching_the_host`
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
