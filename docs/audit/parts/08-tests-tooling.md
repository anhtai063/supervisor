# 08 — Kiểm thử, công cụ và quy ước

## Tóm tắt

- Collection local trên Python 3.12.14 thành công và thu 714 ca cùng cảnh báo Starlette. Một unittest của tools nằm ngoài testpaths.
- Có test ràng buộc authority, xác thực, workflow, Git/worker và isolation. Một số test tích hợp được tham số hóa theo capability.
- Nghiệm thu trước trên cùng SHA lưu năm ca đỏ. Audit chỉ chạy collection theo ràng buộc đọc, không chạy lại suite hoặc đo coverage.

## Phát hiện

| ID | Loại | Mô tả | Bằng chứng file:dòng | Tự tin |
|---|---|---|---|---|
| TOOL-001 | [SỰ THẬT] | Pytest cấu hình testpaths là tests và tự nhận asyncio. Collection từ src thu 714 node. Một unittest tại tools có entry riêng. | src/pytest.ini:1, src/requirements-dev.txt:1, tools/test_managed_verifier.py:19 và output dưới đây | cao |
| TOOL-002 | [SỰ THẬT] | Các kịch bản ứng viên bao phủ setup wizard HTTPS, hai workflow qua reviewer, pilot R6 và mode R7. Ca đa workflow tham số hóa nhánh dừng và mức isolation. | src/tests/test_setup_https_e2e.py:61, src/tests/test_managed_workflow_e2e.py:26, src/tests/test_r6_acceptance.py:111, src/tests/test_r7_acceptance.py:16 | cao |
| TOOL-003 | [SỰ THẬT] | Cleanup abort có test timeout, race, command tree và đăng ký worktree. Luồng verifier còn có test isolation, test SQLite và test storage managed. | src/tests/test_verifier_abort.py:79,95,182,203,272, src/tests/test_isolated_executor.py:1, src/tests/test_storage.py:1, src/tests/test_managed_report_storage.py:1 | cao |
| TOOL-004 | [SỰ THẬT] | Thống kê lần chạy trước ghi cùng SHA và 714 ID, Linux 704 pass, 1 fail, 9 skip ban đầu và Windows 661 pass, 3 fail, 50 skip. Linux bổ sung loopback, HTTPS và R6 pass. Sau các lượt có MP-70, ba Windows cleanup và một cgroup PID còn đỏ. | Supervisor-tong-hop-phat-hien.md:120,122,124–132, tệp bằng chứng local ngoài repo ở đường dẫn dưới đây | cao |
| TOOL-005 | [SỰ THẬT] | Package web có dev và build. Không tìm thấy script test/lint ở hai package manifest, cấu hình CI/lint Python/type checker/pre-commit/coverage hay file kiểm thử TS/TSX tracked theo truy vấn lưu bên dưới. Có type hint và Protocol trong Python. | package.json:4, web-admin/package.json:4, src/project_routing.py:14,20, src/task_manifest.py:20, kiểm kê git ls-files | cao |
| TOOL-006 | [SỰ THẬT] | AGENTS.md tracked chỉ ở gốc. README gốc chỉ có tiêu đề. Vận hành và quyết định phân bổ giữa runbook và ADR. ADR sử dụng tên modular monolith đồng thời yêu cầu SQLite và PostgreSQL có authority riêng. | AGENTS.md:1, README.md:1, src/DECISIONS.md:150,159, ARCHITECTURE_BASELINE.md:63, src/deploy/README.md:1 | cao |
| TOOL-007 | [SỰ THẬT] | Baseline kiến trúc có bảng dán nhãn R7.8 ghi worker chưa hiện diện tại mốc đó. Cây hiện tại có reviewer worker, và quyết định pilot nằm ở ADR. | ARCHITECTURE_BASELINE.md:52,60, src/DECISIONS.md:161, src/reviewer/reviewer_worker.py:300 | cao |
| TOOL-008 | [NHẬN ĐỊNH] | Độ phủ hành vi quan trọng đã có đại diện, nhưng thiếu tín hiệu tự động hóa về chiều import và chất lượng frontend. Chuỗi test backend quản trị qua API và setup wizard chưa chứng minh render, điều hướng và trạng thái lỗi của trình duyệt. | src/tests/test_setup_https_e2e.py:61, src/tests/test_management_api.py:1, src/pytest.ini:1, web-admin/package.json:4 | vừa |
| TOOL-009 | [NHẬN ĐỊNH] | Con số test theo tầng chính xác KHÔNG XÁC ĐỊNH. Các file trộn kiểm tra hàm, storage, network, subprocess và tham số theo môi trường. Nhóm quan sát theo file dưới đây phù hợp để so sánh cùng quy tắc. | src/tests/test_credential_vault.py:1, src/tests/test_isolated_executor.py:1, src/tests/test_managed_workflow_e2e.py:26 | cao |

## Số liệu

| Hạng mục | Số | Cách đếm |
|---|---:|---|
| Node pytest | 714 | ID thuộc tests/, tính cả tham số |
| E2E theo file được chọn | 8 | test_setup_https_e2e, test_managed_workflow_e2e, test_r6_acceptance, test_r7_acceptance |
| Integration hoặc hỗn hợp có tín hiệu | 303 | Các file còn lại có tín hiệu PostgreSQL trong mã hoặc hậu tố _integration |
| Unit ứng viên | 103 | test_auth, test_command_args, test_config, test_llm, test_rules, test_signature, test_task_manifest, test_environment_profiles. Có thể có mock/client hoặc I/O |
| Hỗn hợp chưa xếp lớp | 300 | Phần còn lại, gồm storage, Git, subprocess, MCP và test thuần |
| Unittest riêng | 1 | tools/test_managed_verifier.py:20, đọc tĩnh |
| Chú thích kiểu trong mã production khảo sát | 336/531 khai báo hàm có return annotation. 697/1145 vị trí tham số có annotation | AST Python, 46 file src/ và tools/ tracked, loại test và self/cls |
| Coverage thực thi | KHÔNG XÁC ĐỊNH | Audit chỉ đọc. Bằng chứng managed coverage là nghiệp vụ khác |

## Lệnh đã chạy

```powershell
$p=(Get-ChildItem $env:TEMP -Directory -Filter supervisor-source-venv-* | Select-Object -First 1).FullName + '/Scripts/python.exe'
Set-Location src
& $p -B -m pytest --collect-only -q -p no:cacheprovider
# Exit=0
# tests/test_managed_mcp.py:8: StarletteDeprecationWarning khi thu thập (xem ghi chú)
# 714 tests collected in 0.89s
rg -l 'TEST_PROJECT_REGISTRY_POSTGRES_DSN|import psycopg|postgres_(dsn|db|url)|tmp_pg' tests
# Nhóm Integration/mixed sau khi loại E2E và cộng hai file *_integration
```

- Collection cho một cảnh báo import Starlette TestClient. Tóm lược cảnh báo ở đây, dữ liệu đo là số node và exit code.
- `git ls-files | Select-String 'AGENTS|pytest|coverage|ruff|mypy|eslint|pre-commit|\.github|\.gitlab|package\.json'` và `rg --files --hidden -g AGENTS.md -g '!**/.git/**' -g '!**/node_modules/**'`. Kết quả AGENTS.md ở gốc, pytest.ini dưới src và hai manifest web.
- Đếm annotation bằng `ast.parse` và `ast.walk` trên 46 file production của Vai 6. Đếm `FunctionDef`/`AsyncFunctionDef`, kiểm trường returns và annotation của tham số positional, keyword, vararg và kwarg. Output `46 531 336 1145 697`.
- Đọc `Supervisor-tong-hop-phat-hien.md:120` để lấy kết quả chạy trước. Báo cáo ấy dẫn log raw và lệnh thực thi, đồng thời ghi topology thử nghiệm disposable. Không khai thác dữ liệu Production.

## Điều KHÔNG XÁC ĐỊNH / câu hỏi cần con người

- Coverage dòng/nhánh, CI bên ngoài repo, bộ test UI thực chạy ở nơi khác.
- Nguyên nhân MP-70 và cgroup PID chưa xác định. Windows quan sát Git còn đăng ký worktree sau cleanup. Mã nguồn và test được giữ nguyên.
