# Supervisor CLI

Cài một lần trên Windows từ thư mục gốc repository bằng Python 3.11 trở lên và pipx.

```cmd
pipx install --include-deps ./src/cli --pip-args="--find-links=./src/mcp_tool/connector/dist"
```

Trước khi cài, tạo wheel nội bộ bằng `python -m pip wheel --no-deps ./src/mcp_tool/connector -w ./src/mcp_tool/connector/dist`.

Sau khi cài, chạy `supervisor connect` từ bất kỳ thư mục nào. Nhập URL HTTPS của Supervisor. CLI kiểm tra Web Admin rồi lưu địa chỉ tại `%LOCALAPPDATA%\Supervisor\connection.json`.

Tại thư mục gốc Git của project, chạy `supervisor init`. Nhấn Enter để dùng Git origin mà CLI đọc được hoặc nhập URL Git để đối chiếu. CLI hiển thị mã thiết bị 6 ký tự và mở Web Admin. Giữ terminal mở. Trong Web Admin, chọn project và workflow, nhập mã đang hiển thị trên thiết bị rồi duyệt. CLI tự nhận kết quả và hoàn tất kết nối. Khi yêu cầu hết hạn, chạy lại init để lấy mã mới. CLI ghi Git remote, project, workflow và endpoint vào `.codex/supervisor.json`, cấu hình MCP trong `.codex/config.toml` và lưu token trong Windows Credential Manager. Kết nối global mới áp dụng cho lần khởi tạo tiếp theo. Các checkout đã ghép nối giữ endpoint riêng.

`supervisor doctor` gọi MCP để kiểm tra quyền truy cập workflow hiện tại. Mỗi checkout dùng credential riêng trong Windows Credential Manager.

## Gửi thay đổi để review

Từ thư mục gốc của checkout đã ghép nối, commit các thay đổi cần review rồi chạy

```cmd
supervisor submit
supervisor status
supervisor review
```

`submit` đọc workflow đã ghép nối và hỏi Supervisor về STOP, các task trong manifest được duyệt và quy ước nhánh. Khi có nhiều task, chọn bằng `supervisor submit --task TASK_ID`. CLI chỉ gửi nội dung đã commit tại HEAD. Nó dùng Git của người dùng để đẩy SHA đầy đủ lên nhánh riêng cho task và SHA đó tại origin, không đổi nhánh đang làm việc. Sau khi đối chiếu SHA trên remote và kiểm tra lại cấu hình, CLI nộp yêu cầu preflight và tạo PR qua MCP.

Khi bật tự động merge, chuẩn bị đúng một commit có cha là SHA hiện tại của nhánh đích trên origin. Với chế độ Integration, nhánh review và main phải cùng trỏ đến SHA đó. Nếu điều kiện này chưa đạt, CLI dừng trước khi push và không tự viết lại lịch sử. Chế độ duyệt thủ công vẫn cho phép gửi nhiều commit.

`submit` theo dõi tiến độ trong khoảng 20 giây để hiển thị URL nếu PR đã sẵn sàng. Dùng `supervisor submit --no-wait` để nhận mã yêu cầu ngay. Supervisor tiếp tục xử lý sau khi CLI thoát.

`status` hiển thị liên kết và yêu cầu gần nhất nếu có. `review` đọc trạng thái yêu cầu một lần, bao gồm kết quả preflight, URL của PR khi sẵn sàng và trạng thái merge nếu đã bật. Dùng `supervisor review REQUEST_ID` để tra một yêu cầu cụ thể. Khi chờ duyệt, CLI đọc quyết định hiện hành từ GitHub qua MCP và đối chiếu marker, head và base với yêu cầu ban đầu.

CLI lưu mã yêu cầu và thông tin commit tại `%LOCALAPPDATA%\Supervisor\reviews` theo checkout, project, workflow và máy chủ. File này không chứa credential. Nếu mất kết nối, chạy `supervisor review` trước khi thử lại. Lệnh `submit` với cùng thông tin sẽ tra yêu cầu cũ trước. Chỉ dùng `supervisor submit --new` khi một yêu cầu đã kết thúc cần bằng chứng mới, chẳng hạn sau khi ghép nối lại thiết bị. Không thu hồi credential đang dùng trong lúc chờ review nếu muốn giữ hiệu lực của preflight.
