# R0.1 — Báo cáo tương thích Windows

Baseline `344506ea42c10f9265c3448ca45a4f67e2e974cc`, branch `main`. R0.1 xử lý đường chạy Verifier và fixture trên Windows để khôi phục baseline trước R1. Hướng dẫn triển khai service hiện hành áp dụng cho Linux. Windows có hướng dẫn dùng MCP client và nay có đường chạy Verifier cục bộ để kiểm thử. Xem [runbook](src/deploy/README.md).

## Root cause và phân loại

| Phân loại | Xác nhận từ source và kết quả chạy |
|---|---|
| Production · BUG-001 | Cả startup validation và Verifier dùng `shlex.split` theo POSIX. Backslash trong đường dẫn Windows không quote bị tiêu thụ như escape. Child launcher nhận executable sai, Windows trả lỗi không tìm thấy chương trình và Verifier ghi 127. Engine và MCP nhận cùng kết quả từ Verifier. |
| Fixture · Quoting | Fixture nối trực tiếp executable, script và marker bằng dấu cách, nên đường dẫn chứa khoảng trắng bị tách thành nhiều argv ngay cả khi dùng parser đúng hệ điều hành. |
| Fixture · BUG-002 | `write_text` trong test symlink dùng encoding mặc định của host. cp1252 không biểu diễn được chuỗi tiếng Việt dùng trong fixture. Child Python dùng encoding mặc định cho input/output cũng có thể làm mất thông báo lỗi tiếng Việt, trong khi Verifier đọc output bằng UTF-8. |
| Production · Timeout | Luồng timeout gọi `os.killpg`, chỉ có trên POSIX. Timeout Windows cần đường hủy tiến trình riêng để giữ phân loại verifier fail và dọn worktree. |
| Environment · Symlink | Windows có thể yêu cầu quyền hoặc Developer Mode cho `os.symlink`. Git với checkout symlink tắt có thể ghi target dưới dạng file văn bản. Đây là hai hành vi khác nhau. Test tạo entry Git mode `120000` trực tiếp để tránh phụ thuộc quyền tạo link. Verifier Windows bác file thay thế cho Git symlink để tránh đọc nhầm nó như manifest hợp lệ. |
| Environment · Git và temp | Lượt sandbox trước R0.1 thu 96 pass và 60 lỗi setup do MSYS Access Denied. Lượt Windows bên ngoài Codex do người dùng cung cấp, với `--basetemp`, thu 131 pass, 25 fail, 2 warnings trong 117,47 giây. Lượt nghiệm thu dùng cơ chế approval chính thức và thư mục tạm riêng. |

## Files changed và implementation

| File | Thay đổi |
|---|---|
| [command_args.py](src/command_args.py) | Parser dùng chung. POSIX tiếp tục dùng `shlex.split`. Windows tách theo khoảng trắng, giữ backslash thường và xử lý nháy kép, escape và đối số rỗng. Từ chối nháy không đóng, executable rỗng và script batch Windows. |
| [config.py](src/config.py) | Startup validation dùng parser giống Verifier. |
| [verifier.py](src/verifier.py) | Dùng argv và `shell=False`. Windows dùng `taskkill.exe /T /F` từ thư mục hệ thống với timeout, có fallback hủy process trực tiếp. POSIX giữ process group. Trên Windows đọc mode Git của `TASKS.md` nếu checkout không tạo symlink thực. Symlink thực vẫn qua kiểm tra containment hiện có. |
| [gitrepo.py](src/tests/gitrepo.py) | Tạo lệnh fixture theo platform và cấu hình Python con đọc/xuất UTF-8. |
| [test_config.py](src/tests/test_config.py) | Dùng nháy kép thiếu dấu đóng để giữ kiểm tra malformed command trên cả hai platform. Giữ assertion về lỗi startup. |
| [test_verifier.py](src/tests/test_verifier.py) | Fixture symlink ghi UTF-8 và tạo entry Git thật. Giữ assertions từ chối liên kết ngoài worktree. Thêm test round-trip argv qua subprocess và đọc task tiếng Việt. |
| [test_command_args.py](src/tests/test_command_args.py) | Kiểm tra đường dẫn Windows thường, khoảng trắng, nháy, UNC, backslash cuối, argv rỗng, lệnh malformed/batch và cú pháp POSIX. |
| [README triển khai](src/deploy/README.md) | Ghi cú pháp cấu hình Windows và phạm vi hướng dẫn Linux. |
| Báo cáo này | Bằng chứng và đề xuất nghiệm thu. |

## Test evidence

PowerShell, Python 3.14.1, chạy từ `src`.

```powershell
$r01Temp = Join-Path ([System.IO.Path]::GetTempPath()) ('supervisor-r01-final-' + [guid]::NewGuid().ToString('N'))
python -m pytest -q --tb=short --basetemp $r01Temp
```

- Kiểm tra parser và startup validation riêng: 16 pass trong 0,31 giây.
- Lượt tích hợp đầu tiên sau khi sửa parser, trước sửa encoding của Python con: 161 pass, 2 fail, 2 warnings trong 175,22 giây. Hai lỗi ở Engine và MCP đều là `UnicodeDecodeError` khi fixture con đọc file lỗi UTF-8 bằng code page mặc định. Kết quả này xác nhận cần sửa fixture, đồng thời các assertions kiểm tiếng Việt vẫn bắt được lỗi.
- Lượt cuối qua approval chính thức: **164 pass trong 170,00 giây**, gồm **156/156 baseline** và **8/8 regression mới**. Exit code 0, không có skip hoặc xfail. Hai warnings là deprecation hiện có của websockets/Uvicorn.
- Kiểm tra bổ sung ngoài pytest: 10.000 trường hợp argv xác định trước theo seed được chuyển qua `subprocess.list2cmdline` và khôi phục đúng, gồm quote, khoảng trắng, tab, backslash và metacharacter.

## Security review

- Git và build/test nhận argv với `shell=False`. Commit tiếp tục qua allowlist hex hiện hành. Report và test output của client tiếp tục là dữ liệu; chúng không được dùng để dựng command argv. Kiểm tra hồi quy xác nhận metacharacter trong đối số được Python con nhận nguyên văn. Batch Windows bị từ chối vì hệ điều hành có thể chạy qua shell. [Python subprocess](https://docs.python.org/3/library/subprocess.html)
- Scope môi trường của subprocess, các kiểm tra Safety Validation, Bearer middleware và approval policy giữ theo mã hiện hành. Nhánh Windows kiểm mode Git để xử lý symlink placeholder và tiếp tục kiểm realpath đối với symlink thực.
- Quoting Windows dựa trên quy tắc argv kiểu Microsoft C runtime, đồng thời từ chối nháy không đóng tại bước validate cấu hình. [Microsoft C command-line arguments](https://learn.microsoft.com/en-us/cpp/c-language/parsing-c-command-line-arguments)

## Linux compatibility và remaining risks

- Test parser POSIX gọi trực tiếp đường `shlex.split` trên Windows và kiểm executable tuyệt đối, quoting, escaped space và biến được giữ nguyên văn. Linux giữ cơ chế `start_new_session` và `killpg`. Chưa chạy suite trên Linux. Lệnh kiểm tra WSL trong sandbox trả `Wsl/E_ACCESSDENIED`. Runtime Linux không được dùng cho đợt này.
- Windows timeout diệt cây tiến trình qua công cụ hệ thống. Nếu công cụ không khả dụng hoặc thất bại, code ghi cảnh báo và hủy process gốc. Đợt này kiểm chứng timeout thông thường; chưa xác nhận cleanup mọi descendant trong các trường hợp quyền hạn hoặc tiến trình tự tách cây. Kiểm thử trên Windows cũng chưa bao gồm triển khai service.
- Test symlink giữ nguyên điều kiện từ chối. Windows không có symlink thật kiểm đường Git placeholder, còn checkout có symlink kiểm containment. Đợt này không thay đổi quyền hệ thống.

## Đề xuất nghiệm thu

Đề xuất PO nghiệm thu R0.1. Toàn bộ baseline và regression Windows đạt. Rà soát diff và kiểm tra bảo mật trong phạm vi thay đổi chưa phát hiện lỗi HIGH/MEDIUM. Bằng chứng Linux giới hạn ở parser POSIX và rà soát source như trên. R1 vẫn tạm dừng. Báo cáo thiết kế được bảo toàn. Thư mục `.pytest-tmp-20261204-221508/` đã có trước khi bắt đầu và được giữ nguyên.
