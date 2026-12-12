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
| `tests/` | Pytest cho backend, các bài tích hợp và helper kiểm thử dùng chung. |
| `src/frontend/` | Giao diện Next.js. |
| `tools/` | Các lệnh vận hành và smoke check chạy riêng. |
| `docs/refactor/` | Bản đồ module, baseline kiểm thử và điều kiện gỡ shim. |

Backend đang chuyển dần vào `src/backend/modules/`. Bản đồ module ghi rõ chủ sở hữu của cả file đã di chuyển và file còn ở cấu trúc phẳng. [Bản đồ module](docs/refactor/module-map.toml) · [Shim tương thích](docs/refactor/shims.md)

## Kiểm thử từ gốc repo

```sh
python -m pip install -r src/backend/requirements-dev.txt
python -m pytest
```

Các ca PostgreSQL dùng `TEST_PROJECT_REGISTRY_POSTGRES_DSN` trỏ tới cơ sở dữ liệu kiểm thử riêng. Các entry point đang phục vụ được ghi trong runbook triển khai. [Baseline kiểm thử](docs/refactor/baseline.md) · [Runbook](deploy/README.md)
