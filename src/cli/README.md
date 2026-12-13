# Supervisor CLI

Cài một lần trên Windows từ thư mục gốc repository bằng Python 3.11 trở lên và pipx.

```cmd
pipx install --include-deps ./src/cli --pip-args="--find-links=./src/mcp_tool/connector/dist"
```

Trước khi cài, tạo wheel nội bộ bằng `python -m pip wheel --no-deps ./src/mcp_tool/connector -w ./src/mcp_tool/connector/dist`.

Sau khi cài, chạy `supervisor connect` từ bất kỳ thư mục nào. Nhập URL HTTPS của Supervisor. CLI kiểm tra Web Admin rồi lưu địa chỉ tại `%LOCALAPPDATA%\Supervisor\connection.json`.

Tại thư mục gốc Git của project, chạy `supervisor init`. Nhấn Enter để dùng Git origin mà CLI đọc được hoặc nhập URL Git để đối chiếu. CLI hiển thị mã thiết bị 6 ký tự và mở Web Admin. Giữ terminal mở. Trong Web Admin, chọn project và workflow, nhập mã đang hiển thị trên thiết bị rồi duyệt. CLI tự nhận kết quả và hoàn tất kết nối. Khi yêu cầu hết hạn, chạy lại init để lấy mã mới. CLI ghi Git remote, project, workflow và endpoint vào `.codex/supervisor.json`, cấu hình MCP trong `.codex/config.toml` và lưu token trong Windows Credential Manager. Kết nối global mới áp dụng cho lần khởi tạo tiếp theo. Các checkout đã ghép nối giữ endpoint riêng.

`supervisor status` hiển thị liên kết cục bộ. `supervisor doctor` gọi MCP để kiểm tra quyền truy cập workflow hiện tại. Mỗi checkout dùng credential riêng trong Windows Credential Manager.
