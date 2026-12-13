# 00 — Khảo sát baseline Supervisor

## Baseline và ràng buộc

- Nhánh `agent/supervisor`, SHA `27052d34e58e79810eab335702d20475538f46ad`. `git status --short --branch` ghi ahead 38 và `SOURCE_REVIEW_REPORT.md` chưa được theo dõi. Để nguyên file này. Phạm vi audit là cây tracked tại SHA và tài liệu audit mới.
- Chỉ tạo tài liệu dưới `docs/audit/`. Mỗi vai chỉ ghi file của mình. Source, test, config ở chế độ đọc. Không build, không chạy ứng dụng, không dùng mạng Production/credentials, không push/PR. Với test audit dùng collection không ghi cache và bằng chứng nghiệm thu đã có. Không chạy các test có side effect trong lượt audit chỉ đọc.
- [SỰ THẬT] dùng cho quan sát trực tiếp. [NHẬN ĐỊNH] dùng cho đánh giá và đề xuất. Gắn ID theo vai, file:dòng, tự tin cao/vừa/thấp và lệnh ở phần riêng. Ghi KHÔNG XÁC ĐỊNH khi thiếu bằng chứng. Tài liệu kiến trúc là tuyên bố cần kiểm chứng bằng code và hướng phụ thuộc.

## Stack và quy mô

| Diện | Quan sát | Bằng chứng |
|---|---|---|
| Python | Python 3.12.14 ở virtualenv local. MCP SDK, Uvicorn, python-dotenv, httpx, psycopg, cryptography | `src/requirements.txt:1`, `src/requirements-dev.txt:1` |
| Kiểm thử | pytest, pytest-asyncio. Collection mặc định từ src/tests | `src/pytest.ini:1` |
| Web | Workspace pnpm, Next.js/React/Tailwind. Web Admin phát hành static export | `package.json:1`, `web-admin/package.json:1`, `src/DECISIONS.md:159` |
| Persistence | SQLite cho legacy, PostgreSQL cho managed theo quyết định hiện hành. Kiểm quyền sở hữu thực tế ở vai DAT | `ARCHITECTURE_BASELINE.md:65` |
| Quy mô Python tracked | 111 file, 20.852 dòng vật lý, 17.869 dòng không trắng gồm comment/docstring. Gốc src 41 file/8.893 dòng. reviewer 1/352, tests 64/11.368, tools 5/239 | Đếm tương đương kiểm kê LOC bên dưới, không đồng nhất với số SLOC của cloc |

## Cây tracked đến ba cấp

```text
repo/                                  AGENTS.md, TASKS.md, README, tài liệu gốc
├── src/                               47 file trực tiếp, 41 module Python phẳng
│   ├── deploy/                         11 file
│   ├── migrations/                     10 file
│   ├── postgres_migrations/            21 file
│   ├── prompts/                        1 file
│   ├── reviewer/                       3 file
│   └── tests/                          64 file
├── tools/                             6 file
└── web-admin/                         3 file trực tiếp
    └── app/                           11 file trực tiếp, có (admin)/ và fonts/
```

Các vùng audit Python là module phẳng tại src, cụm src/reviewer, src/tests, tools. Module phẳng được phân nhóm để tìm caller, chưa phải bounded context: HTTP/MCP và auth, project/onboarding, managed/legacy runtime, verifier/preflight/review, persistence/migrations. Kiểm web-admin, assets, deploy và tài liệu khi nơi tương ứng có tích hợp hoặc quy ước. Chưa thấy pyproject.toml tracked. `AGENTS.md` tracked ở gốc yêu cầu incremental delivery, bảo toàn hard rules/authority và đối soát MCP; kiểm file chỉ dẫn untracked ở vai TOOL.

## Entry point

| Entry point | Đường dẫn |
|---|---|
| MCP v1/v2 và Management API | `src/server.py:284`, unit `src/deploy/supervisor.service:11` |
| Setup worker | `src/setup_worker.py:116`, unit `src/deploy/supervisor-setup-worker.service:12` |
| Reviewer worker | `src/reviewer/reviewer_worker.py:329` |
| Công cụ quản trị và hỗ trợ | `src/storage_admin.py:253`, `tools/create_first_admin.py:28`, `tools/show_history.py:42`, `tools/clean_python.py:9` |

## Lệnh dùng chung

- Baseline và inventory dùng `git status --short --branch`, `git rev-parse HEAD`, `git ls-files`. Cây ba cấp lấy dirname rồi nhóm theo tối đa ba segment từ `git ls-files`. Bỏ qua filesystem cache khi tìm.
- `git ls-files '*AGENTS.md' '*pyproject.toml' '*requirements*.txt' '*pytest.ini' '*package.json'`. `Get-Content AGENTS.md,src/requirements.txt,src/requirements-dev.txt,src/pytest.ini`.
- `rg -n '^def main\(|^if __name__' src tools -g '*.py' -g '!src/tests/**'`. Dùng `rg -n` cho bắt nguồn file:dòng. Đọc lại context bằng `Get-Content`.
- `Get-Command cloc,uvx,radon,python,py` chỉ thấy Python và py, không thấy cloc/radon/uvx. Phase 0 dùng Python stdlib qua venv thật, `git ls-files -z` + `tokenize.open` + `splitlines()`, nhóm parent và đếm tất cả dòng, dòng không trắng. Không download tiện ích nếu AST đủ. Chỉ gọi công cụ tạm khi thực sự cần và không sinh file trong repo.
- Đồ thị import dùng `python -B -` nhận script qua stdin, `ast.walk(ast.parse(...))` trên file tracked, ánh xạ module phẳng, gộp cạnh và SCC, ghi cách xử lý import local/conditional. Không import application để dựng graph.
- Trong `src`, lệnh collection `python -B -m pytest --collect-only -q -p no:cacheprovider` bằng virtualenv local. Nếu collection tạo artifact hoặc tự chạy side effect thì dừng và dùng inventory AST, nêu phương pháp. Lệnh nghiệm thu thông thường `python -B -m pytest -ra -p no:cacheprovider` chỉ để tham chiếu, không chạy trong lượt này.
