# Pilot review mã nguồn trên GitHub

PO chọn GitHub trên repository Supervisor cho giai đoạn này. Phạm vi kết
thúc tại review mã nguồn. Reviewer gửi **Approve** hoặc **Request changes**
trên GitHub và người dùng thực hiện merge. [So sánh các phương án](pr-mr-integration.md)
ghi lại những lựa chọn đã đánh giá cho các bước sau review.

Từ D1–D7 có thể bật [luồng tự động](#tự-động-hóa-d1d7) theo project. Các bước
của pilot vẫn dùng được khi chưa bật tính năng.

## Cấu hình candidate

Dùng một workflow managed đã có manifest được duyệt, verifier profile cô lập
và preflight được bật theo [hướng dẫn](preflight.md). Đăng ký đúng Git remote
HTTPS có đuôi `.git`, nhánh xác minh và quy ước nhánh nguồn trong workflow.

Trong Web Admin, mở cấu hình nhánh phát hành của project và lưu **Nhánh đích để
review**. GitHub review dùng giá trị này để kiểm tra nhánh đích của PR. Verifier
tiếp tục dùng nhánh xác minh đã đăng ký. Project chưa lưu cấu hình nhánh phát
hành dùng nhánh xác minh làm đích PR như trước.

Tạo GitHub App riêng cho pilot, cài đặt trên repository Supervisor và cấp
**Pull requests: Read-only** cùng quyền metadata mặc định. Có thể tắt webhook.
Lưu PEM và JSON cấu hình ở thư mục bí mật dành cho service, bên ngoài mọi
checkout, worktree và các đường dẫn mount cho lệnh build/test. Cấp quyền đọc
tối thiểu cho tiến trình Supervisor và trỏ `SUPERVISOR_GITHUB_REVIEW_CONFIG`
đến đường dẫn tuyệt đối của JSON. Mỗi cấu hình ràng buộc một workflow với ID
repository bất biến, installation ID và danh sách ID reviewer GitHub đã được
project giao quyền.

~~~json
{
  "00000000-0000-0000-0000-000000000001": {
    "repository_id": 1483094886,
    "installation_id": 12345678,
    "client_id": "Iv1.example",
    "private_key_file": "/srv/supervisor/credentials/github-review.pem",
    "reviewer_ids": [123456],
    "allow_author_self_review": false
  }
}
~~~

Mỗi token cài đặt được cấp cho đúng repository với quyền đọc PR. API gọi qua
HTTPS tới `api.github.com`. Tích hợp đọc PR mở, sẵn sàng review, với source và
target thuộc repository đã cấu hình. Pilot dùng PR cùng repository.

## Developer và Reviewer

1. Developer push nhánh theo quy ước của project, gọi `start_preflight` và
   chờ PASS trên đúng SHA. Sau đó mở PR vào nhánh đích của workflow.
2. Agent hoặc reviewer dùng MCP token của chính project gọi
   `get_github_review_context` với `workflow_id`, `pull_number`,
   `request_id` preflight, `task_id` và `manifest_revision` đã duyệt.
   Kết quả gồm URL diff cố định theo base/head, tiêu chí task và marker
   gắn với repo, PR, workflow, task, manifest, preflight và verifier profile.
3. Reviewer kiểm tra diff và tiêu chí. Khi gửi review GitHub, đặt
   `review_marker` do MCP trả về trên một dòng riêng trong nội dung review.
   Marker cho phép Supervisor gắn dấu xác nhận của reviewer có quyền với
   đúng base, head và tiêu chí mà reviewer vừa kiểm tra. Trong **Files changed**,
   bấm **Review changes**, chọn **Approve** hoặc **Request changes**, dán marker
   vào nội dung review rồi bấm **Submit review**.
4. Gọi lại MCP để đọc kết quả. `changes_requested` trả PR về developer sửa.
   `approved` cho biết đã có review hợp lệ. Review bị dismiss, review của
   tác giả PR và review thiếu marker hiện hành không được tính vào phê duyệt
   độc lập. Giữ PR mở cho đến khi MCP trả về verdict cho review này. Sau khi
   verdict được xác nhận, người có quyền thực hiện merge thủ công.

### Workflow solo

Mỗi workflow có thể bật `allow_author_self_review: true` và thêm ID GitHub
của tác giả vào `reviewer_ids`. Tác giả mở tab **Files changed**, chọn
**Review changes**, dán marker trên dòng riêng rồi gửi review dạng
**Comment**. Supervisor hiển thị `self_reviewed` khi PR, head, base, task và
preflight vẫn khớp. GitHub giữ nguyên quy tắc phê duyệt và quyền merge của
repository. Tùy chọn này mặc định tắt.

Khi head đổi, chạy preflight cho SHA mới. Khi base hoặc task/manifest đổi,
lấy lại diff và gửi review cho marker mới. Khi workflow STOP, cấu hình
verifier đổi hoặc token nộp preflight bị thu hồi, lấy PASS mới trước review.
Đổi nhánh đích để review cũng làm marker cũ hết hiệu lực. Nếu nhánh đích đổi
trong khi Supervisor đang đọc GitHub, lấy lại review context sau khi cấu hình
đã được lưu.

Verdict R7 vẫn do workflow Supervisor xử lý theo hợp đồng hiện tại.

### Nghiệm thu trước khi bật

Thử trên listener cô lập với một GitHub App dành riêng cho pilot. Dùng hai tài
khoản GitHub khác nhau cho developer và reviewer, cùng hai project MCP để
kiểm tra từ chối truy cập chéo. Bao gồm các lượt approve, request changes,
dismiss, đổi head, đổi base, STOP và review của người ngoài danh sách. Xác
nhận API đọc đúng PR và diff thuộc SHA đã preflight.

[GitHub App và installation token](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/generating-an-installation-access-token-for-a-github-app) · [GitHub Pull Request Reviews API](https://docs.github.com/en/rest/pulls/reviews).

## Gửi một lần để mở PR

Chỉ bật `"allow_pr_submission": true` trong cấu hình GitHub review của workflow
pilot đã được cấp quyền. Workflow phải có preflight và nhánh review lưu trong
Web Admin. GitHub App cần quyền `Pull requests: Read and write` và
`Contents: Read-only` trên repo pilot. Adapter dùng token riêng theo hành động.
Đọc review tiếp tục dùng token chỉ đọc PR.

Trong checkout đã được Codex tin cậy, cấu hình MCP Streamable HTTP bằng URL
`/mcp` đã được cấp cho môi trường và token Agent riêng của project. Ví dụ
dưới đây dùng hostname minh họa. Thay hostname trước khi lưu vào
`~/.codex/config.toml` hoặc cấu hình project cục bộ `.codex/config.toml`.

```toml
[mcp_servers.supervisor]
url = "https://supervisor.example.internal/mcp"
bearer_token_env_var = "SUPERVISOR_PROJECT_AGENT_TOKEN"
```

Cung cấp biến môi trường từ kho credential cục bộ và mở lại phiên Codex.
`codex mcp list` kiểm tra khai báo. Danh sách tool sau khi khởi tạo MCP xác
nhận kết nối đã thực sự hoạt động. Dùng URL MCP được cấp riêng nếu ingress
Staging chỉ phục vụ Web Admin.

Sau khi push, gọi `submit_for_review` với `workflow_id`, `request_id`,
`branch`, SHA đầy đủ trong `commit`, `task_id` và `manifest_revision`.
Supervisor tự chạy preflight và xử lý PR ngay cả khi client ngắt kết nối.
Đọc tiến độ bằng `get_review_submission_status(workflow_id, request_id)`.
Khi `status=finished` và `review.status=ready`, `review.context` chứa số PR,
URL và `review_marker`. Build/test fail hoặc cấu hình thay đổi trả
`review.status=blocked`. Sau khi khắc phục có thể dùng request ID mới.

PR đã mở đúng source và target sẽ theo commit mới của source branch. Gửi
SHA mới để lấy preflight và marker tương ứng. Lưu trạng thái theo request ID
để đối soát. Trước khi dùng approval làm bằng chứng, đọc trạng thái hiện tại
qua `get_github_review_context`. Thay đổi head hoặc base làm marker cũ hết
hiệu lực. Các tool này kết thúc ở bước PR và marker.

## Tự động hóa D1–D7

Migrations 028 và 029 giữ project hiện có ở Manual. Cập nhật API, worker và
bản xuất tĩnh Web Admin cùng phiên bản. Cài CLI và Connector cùng phiên bản
1.1.0 theo [hướng dẫn CLI](../src/cli/README.md). Sau khi ghép nối, dùng
`supervisor submit` và `supervisor review`. MCP `get_review_settings` yêu cầu
Agent của workflow, trả prefix nhánh, manifest, danh sách task, STOP và chính sách.
Giữ credential gốc trong thời gian review. Nếu bị thu hồi, ghép nối lại và
nộp yêu cầu mới sau khi đối soát yêu cầu cũ.

### Review bằng danh tính GitHub

- Bật `SUPERVISOR_CHANGE_REVIEW=on` cho API. Đặt
  `SUPERVISOR_CHANGE_REVIEW_SECRET_FILE` thành đường dẫn tuyệt đối đến file
  client secret OAuth, tách khỏi PEM, checkout, log và vùng chạy code được kiểm thử.
- Dùng một GitHub App client cho các workflow có `allow_pr_submission`.
  Đăng ký callback `https://<admin-host>/api/admin/change-review/callback`.
  Cho phép HTTPS tới github.com và api.github.com. Giữ request OAuth và
  callback trên cùng tiến trình API, vì grant nằm trong bộ nhớ trong 5 phút.
- Mở Projects, xem workflow và chọn **Duyệt thay đổi**. Mở diff theo SHA trước
  khi xác minh GitHub. Phiên Admin và tài khoản GitHub của reviewer được phép
  đều cần thiết. Reviewer phải có quyền đọc Contents và ghi Pull requests,
  khác tác giả PR. Mỗi quyết định sử dụng một grant. Nếu mất phản hồi, đọc lại
  trạng thái trước khi thử tiếp. Không ghi query string của callback vào access log.

### Tích hợp thay đổi đã duyệt

Tại cấu hình nhánh của project, chọn Manual, Direct hoặc Integration. Cờ tự động
mặc định tắt. Chỉ bật khi các bước dưới đây đã được xác minh trên repo thử riêng.

1. Với Direct, nhánh review trùng main. Với Integration, tạo nhánh review sạch
   từ đúng SHA của main sau khi xử lý các PR cũ. Không force-push. Main phải
   là nhánh verifier đã đăng ký. Chuẩn bị một commit duy nhất trên SHA chung,
   chứa manifest khớp baseline và lịch sử tuyến tính. Phải có Git objects tương
   ứng trong repository xác minh mà worker đọc được.
2. Cấu hình branch protection, áp dụng cả cho admin, cấm xóa và force-push.
   Đích PR cần strict required status checks, tối thiểu một approval độc lập,
   bỏ approval cũ khi push và không có ngoại lệ bypass duyệt. Bật squash merge.
3. Tạo App merge riêng với Contents write, Administration read, Pull requests
   read, giới hạn ở repository thử. Với Integration, dùng App thứ hai chỉ để
   tiến main. Mỗi App cần một repository ruleset branch đang active, rule
   update, include `~ALL` và exclude duy nhất `refs/heads/<đích của App>`.
   Worker kiểm tra ID App và từ chối nếu không đọc được danh sách bypass hoặc
   App có thể tự bypass. Các ruleset phải cho phép App đối ứng thực hiện
   bước riêng. Nếu cần cho phép team developer cập nhật nhánh task, liệt kê
   chính xác ID team trong `developer_team_ids` của từng App và giữ nguyên các
   quy tắc bảo vệ nhánh đích. Cấu hình này có thể cản cập nhật nhánh khác. Thử trên
   repo riêng trước. Nếu không bảo đảm được quyền push bình thường, giữ Manual.
4. Dùng [service mẫu](supervisor-merge-worker.service) với tài khoản riêng và
   đường dẫn đúng môi trường. Chỉ tiến trình này nhận `SUPERVISOR_MERGE_ENABLED=on`
   và `SUPERVISOR_MERGE_CONFIG` trỏ tới file JSON ngoài checkout. Dùng cùng DSN,
   profile, prefix, cấu hình đọc GitHub và đường dẫn repo với API. Worker không
   mở listener. Khóa riêng trong PostgreSQL ngăn hai worker ghi đồng thời.

Ví dụ cho Direct, với ID minh họa cần thay theo installation thực tế.

```json
{
  "00000000-0000-0000-0000-000000000001": {
    "repository_id": 101, "installation_id": 102, "client_id": "Iv1.example",
    "app_id": 103, "ref_ruleset_id": 104,
    "private_key_file": "/etc/supervisor-merge/merge.pem",
    "main_branch": "main", "review_branch": "main"
  }
}
```

Với Integration, thay `review_branch` và thêm object `promotion` chứa sáu trường
nhận dạng và khóa ở trên cho App tiến main. Mỗi lần ghi được ràng buộc với
repo, policy revision, STOP generation, quyền Agent và preflight. Worker lưu
ý định trước khi gọi GitHub, kiểm tra commit kết quả có đúng một cha là base
và đúng tree của head. Bước tiến main dùng fast-forward, không ép ghi đè.

Nếu có sự cố, tắt auto-merge của project và kiểm tra SHA của PR, nhánh review
và main. STOP chặn lượt phát lệnh mới. GitHub vẫn có thể hoàn tất lệnh đã phát.
Trạng thái `dispatching`, `reconciling` hoặc `promoting` cần được đối soát,
không phát lại thao tác ghi. Sau năm lần chưa thấy merge, worker chuyển sang
`blocked`. Nếu nhánh review đã tiến nhưng main chưa tiến, cần kiểm tra thủ công
trước khi khôi phục. `completed` chỉ xác nhận tích hợp Git. Không tự động deploy.
