# Git connection bằng GitHub App

Dùng App riêng cho setup worker khi cần clone repository GitHub private mà không
nhập PAT cho từng project. Tạo App private với **Contents: Read-only** và
metadata mặc định, tắt webhook và cài trên các repository đã chọn.

Lưu PEM và JSON trong thư mục chỉ worker và người vận hành được đọc, bên ngoài
workspace của project. Đặt biến `SUPERVISOR_SETUP_GITHUB_APP_FILE` của setup
worker trỏ đến JSON sau, rồi khởi động lại worker:

~~~json
{
  "client_id": "Iv1.example",
  "installation_id": 12345678,
  "private_key_file": "/srv/supervisor/credentials/github-git.pem"
}
~~~

`SUPERVISOR_SETUP_GIT_HOSTS` phải cho phép `github.com`. Worker cần HTTPS đến
`api.github.com` và `github.com`. Trong Web Admin, đăng ký Git remote HTTPS và
nhánh, chọn **Xem workflows**, rồi chạy **Run Git connection**. Nếu project có
Git credential riêng trong Vault, worker ưu tiên credential đó. Khi dùng App,
worker xác nhận installation cho repo đã đăng ký, lấy token chỉ đọc cho đúng
repo và chuyển token cho lệnh Git qua môi trường của tiến trình. Job thành công
hiển thị SHA và nhãn **GitHub App** trong **Lịch sử tác vụ**.

Cơ chế này áp dụng cho bước Git connection, kể cả khi chạy lại để fetch. Các
bước xác minh khác vẫn dùng cấu hình xác thực của chính chúng.

Nếu thấy `github_app_contents_permission_required`, kiểm tra quyền Contents
đã được chấp nhận ở installation. Nếu repo chưa thuộc installation đã cấu
hình, worker thử kết nối ẩn danh để giữ hỗ trợ repo công khai. Repo private
chưa được cấp quyền sẽ không clone được. Để rollback, gỡ biến cấu hình App và
khởi động lại setup worker. Các Git credential trong Vault vẫn dùng được.
