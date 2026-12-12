# Supervisor

Supervisor cung cấp MCP cho luồng xác minh và Web Admin cho quản trị dự án.

## Cấu trúc repo

| Thư mục | Nội dung |
| --- | --- |
| `src/backend/` | Backend Python, cấu hình triển khai và các entry point đang phục vụ. |
| `src/mcp_tool/` | Công cụ MCP, bao gồm reviewer chạy độc lập. |
| `tests/` | Pytest cho backend, các bài tích hợp và helper kiểm thử dùng chung. |
| `src/frontend/` | Giao diện Next.js. |
| `tools/` | Các lệnh vận hành và smoke check chạy riêng. |
| `docs/refactor/` | Bản đồ module, baseline kiểm thử và điều kiện gỡ shim. |

Backend đang chuyển dần vào `src/backend/supervisor_backend/`. Bản đồ module ghi rõ chủ sở hữu của cả file đã di chuyển và file còn ở cấu trúc phẳng. [Bản đồ module](docs/refactor/module-map.toml) · [Shim tương thích](docs/refactor/shims.md)

## Kiểm thử từ gốc repo

```sh
python -m pip install -r src/backend/requirements-dev.txt
python -m pytest
```

Các ca PostgreSQL dùng `TEST_PROJECT_REGISTRY_POSTGRES_DSN` trỏ tới cơ sở dữ liệu kiểm thử riêng. Các entry point đang phục vụ được ghi trong runbook triển khai. [Baseline kiểm thử](docs/refactor/baseline.md) · [Runbook](src/backend/deploy/README.md)
