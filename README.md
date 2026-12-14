# Supervisor

Supervisor cung cấp MCP tại `/mcp` cho luồng xác minh dùng PostgreSQL và Web
Admin cho quản trị dự án. Client MCP dùng token agent hoặc reviewer của dự án
và UUID của workflow. Báo cáo cần thêm `request_id` để tra cứu và gửi lại an toàn.

Runtime yêu cầu `SUPERVISOR_POSTGRES_DSN` và ít nhất một trong hai cấu hình
`SUPERVISOR_MANAGED_PROFILES` hoặc `SUPERVISOR_PORTAL_ACTIVATION=on`.
Nếu đang chuyển từ MCP v1 hoặc từ `/v2/mcp`, làm theo hướng dẫn cutover.
[Runbook triển khai](deploy/README.md) · [Cutover](deploy/managed-cutover.md)

## Cấu trúc repo

| Thư mục | Nội dung |
| --- | --- |
| `src/backend/` | Backend Python, cấu hình triển khai và các entry point đang phục vụ. |
| `src/mcp_tool/` | Công cụ MCP, bao gồm reviewer chạy độc lập. |
| `src/backend/modules/<module>/tests/` | Test thuộc từng module backend, phân theo lớp khi có nhiều lớp. |
| `src/cli/tests/`, `src/mcp_tool/tests/` | Test của CLI, Connector và reviewer. |
| `tests/` | Kiểm thử liên module, E2E, kiến trúc, Bootstrap và helper dùng chung. |
| `testkit/` | Tiện ích Git và schema dùng chung khi kiểm thử. |
| `src/frontend/` | Giao diện Next.js. |
| `tools/` | Các lệnh vận hành và smoke check chạy riêng. |
| `docs/refactor/` | Bản đồ module, baseline kiểm thử và điều kiện gỡ shim. |

Backend đang chuyển dần vào `src/backend/modules/`. Bản đồ module ghi rõ chủ sở hữu của cả file đã di chuyển và file còn ở cấu trúc phẳng. [Bản đồ module](docs/refactor/module-map.toml) · [Shim tương thích](docs/refactor/shims.md)

## Kiểm thử từ gốc repo

```sh
python -m pip install -r src/backend/requirements-dev.txt
python -m pytest src/backend/modules/policy/tests
python -m pytest src/cli/tests
python -m pytest tests/bootstrap
python -m pytest tests/architecture
python -m pytest tests/system
python -m pytest tests/e2e
python -m tests.isolated access
python -m tools.testdeps.isolate policy
python -m tools.testdeps.affected src/backend/modules/project/domain/registration.py
python -m tools.testdeps.report
python -m tools.testdeps.report --check
```

Khi test cần dùng module khác, dùng tên công khai trong `modules/<module>/api` và helper của chủ sở hữu trong `testing`. Đặt phần lắp ghép nhiều module tại `tests/bootstrap/`. Xem [kết quả kiểm tra dependency sau Bước 8](docs/refactor/test-baseline/BOUNDARIES.md).

Chọn lệnh theo phần đang sửa. Lệnh `python -m tests.isolated` nhận một trong các tên
`platform`, `policy`, `access`, `project`, `verification`, `ops` để chạy nhóm đã cô lập.

`tools.testdeps.report` xuất CSV. Với `--check`, lệnh trả mã 1 khi có vi phạm. CI chạy bước này trước khi chọn module bằng `tools.testdeps.affected`. Mỗi module được chọn chạy riêng qua `tools.testdeps.isolate`. Import bị chặn, test lỗi hoặc thiếu test (mã 5) đều khiến `dependency-gate` thất bại. Xem [báo cáo kiểm chứng](docs/refactor/test-baseline/BOUNDARIES.md).
Khi cần chạy toàn bộ, dùng `python -m pytest`. Chỉ định `tests/` sẽ bỏ qua test nằm trong `src/`.

Các ca PostgreSQL dùng `TEST_PROJECT_REGISTRY_POSTGRES_DSN` trỏ tới cơ sở dữ liệu kiểm thử riêng. Các entry point đang phục vụ được ghi trong runbook triển khai. [Baseline kiểm thử](docs/refactor/baseline.md) · [Runbook](deploy/README.md)
