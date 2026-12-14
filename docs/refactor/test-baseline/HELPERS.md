# Tách fixture và helper dùng chung

Ngày 14/12/2026. Bước 1 theo thứ tự điều chỉnh sau 0B. Kế hoạch là bỏ phụ thuộc giữa file test, cô lập khởi tạo ứng dụng khỏi test nhẹ và kiểm tra các nhóm chịu ảnh hưởng. Dùng tests/support hiện có cho bước này. Chưa chuyển file test, chưa thêm API vào src.

## Kết quả

- 43 file hiện có được cập nhật và 10 file hỗ trợ mới. Từ 27 file nhập test khác xuống 0. Không còn import từ tests.conftest hoặc import tên private từ helper giữa file. Các alias cục bộ như login as _login giữ nguyên cách gọi ở assertion.
- tests/conftest.py cung cấp schema_dsn từ tests/support/postgres.py. start_server và free_port thuộc tests/support/server.py. Chỉ import build_app khi thực sự dựng server.
- VerifyResult chuyển về policy.domain.verify_result, ManagedReportRecord và ManagedReportConflict về workflow.domain.report, ManagedPrincipal về access.domain.identity và QueueFull về onboarding.application.setup_jobs. Xem [đường dẫn ban đầu](reexports.csv). Không sửa shim production.
- Không thay đổi logic Git, điều kiện DSN hoặc cách chọn cổng HTTP trong bước này. Vẫn chỉ dùng DB thử nghiệm riêng vì fixture chưa chặn tên DB sai. Vẫn có khoảng tranh chấp khi chọn cổng. Migration còn dùng chung.

## Kiểm chứng

Windows, Python 3.12.16, pytest 9.2.0 của 0B. Đối chiếu [collection Windows PG](runs/win-pg-collection.json) bằng pytest --collect-only và hook đọc item. Đủ 863/863 khóa, nodeid và tập fixturenames, không có sai khác. AST kiểm tra mọi scope, assertion trong hàm test giữ nguyên. git diff --check đạt.

Chạy riêng nhóm nhẹ bằng `python -m pytest -q tests/test_command_args.py tests/test_rules.py`. Khi xác minh, agent chính còn bỏ DSN, tắt autoload plugin, nạp pytest_asyncio.plugin và dùng bộ chặn import tạm ngoài repo cho psycopg, httpx, uvicorn, mcp và modules ngoài platform/policy. 35 pass trong 0,33 giây với thư mục tạm mới. Lượt dùng chung thư mục tạm của baseline khi có suite khác chạy đồng thời mất 84,37 giây. Hai phép đo không đủ để quy nguyên nhân cho riêng việc tách helper.

Nhóm kiểm tra tích hợp chạy trên DB win_test của sup0b-pg. Đã dừng container sau khi chạy.

```text
python -m pytest -p no:cacheprovider -p no:randomly -q --tb=line tests/test_architecture.py tests/test_rules.py tests/test_actions_gateway.py tests/test_merge_github.py tests/test_host.py tests/test_auth.py tests/test_management_api.py tests/test_management_git_credentials_api.py tests/test_setup_jobs.py tests/test_task_manifest.py tests/test_task_commit.py tests/test_mp12_limits.py tests/test_r2_integration.py
```

159 pass trong 397,60 giây, gồm cổng kiến trúc. Một cảnh báo StarletteDeprecationWarning ở tests/test_actions_gateway.py:9. Có ca trùng giữa hai lệnh. Không chạy full suite, Linux hoặc Tier B trong bước này. Chưa có kết luận tương đương toàn bộ outcome. Chưa commit hay push.

## Nhật ký điều phối

| Vai trò | Phạm vi | Kết quả |
|---|---|---|
| admin_helpers | management, vault, setup_jobs, postgres và consumer | Tách helper và fixture |
| mp_helpers | auth, github, mp12 và consumer | Tách fixture registry và helper |
| task_helpers | manifest, restart và consumer | Tách dữ liệu và khởi động lại MCP |
| review_helpers | Đọc diff và helper mới | Phát hiện thay đổi hành vi ngoài bước. PASS sau khi tách chúng khỏi diff. Đã đối chiếu 13 assertion di chuyển. |
| Agent chính | conftest, server, import trực tiếp, tích hợp, báo cáo | Tự kiểm AST, 863 khóa, cổng kiến trúc, nhóm tích hợp và nhóm cô lập |
