# Bước 2 — Cô lập dependency của test

Ngày 14/12/2026, tiếp sau [tách helper](HELPERS.md). Kế hoạch là tách khởi tạo adapter khỏi collection, giữ kiểm tra giao dịch trên DB thật và chạy riêng các nhóm bị ảnh hưởng. Không đổi src, pytest.ini, assertion, SQL hay thứ tự khóa. Không di chuyển file test. Chưa commit.

## Chạy từ gốc repo

| Lệnh | Pass | Skip | Giây |
|---|---:|---:|---:|
| `python -m tests.isolated access` | 44 | 0 | 0,56 |
| `python -m tests.isolated policy` | 25 | 0 | 0,27 |
| `python -m tests.isolated project` | 13 | 0 | 0,16 |
| `python -m tests.isolated ops` | 7 | 0 | 2,13 |
| `python -m tests.isolated verification` (chạy lại) | 67 | 2 | 126,00 |

[Trình chạy](../../../tests/isolated.py) chọn các ca đã cô lập của bước này. Đây là tập con của mỗi module. Khi tách file cần cập nhật các đích tường minh. Mỗi tiến trình bỏ DSN, chỉ cho phép import backend của module đang kiểm tra cùng Platform và Policy. Chặn psycopg, MCP, HTTPX, Uvicorn và ghi nhận cả lần import bị bắt ngoại lệ. Đã kiểm tra 6 trường hợp từ chối gồm cả hai dạng tên backend. Cơ chế này áp dụng cho import mới trong tiến trình pytest, không phải sandbox mạng hoặc bộ chặn trong tiến trình con. Verification vẫn chạy Git thật, Ops dùng SQLite cục bộ.

Windows Python 3.12.16, pytest 9.2.0, môi trường Git cô lập như 0B. Lượt đầu Verification có 66 pass, 2 skip, 1 fail trong 167,59 giây. [Dòng 200](../../../tests/test_verifier_abort.py#L200) còn đăng ký worktree sau abort. [0B](changes.csv) có cùng lỗi ở win-pg-2 và win-pg-4. Chạy riêng ca lỗi pass trong 4,19 giây, chạy lại cả nhóm đạt như bảng. Hai skip ở dòng 137 và 162 cần POSIX. Không thay assertion hoặc thêm retry vào runner.

## Tích hợp và hồi quy

PostgreSQL 16 trong sup0b-pg, xác minh DB win_test trước khi chạy, đã dừng sau khi chạy. 177 pass trong 212,79 giây, khớp 177 kết quả [win-pg-1](runs/win-pg-1.json). Một cảnh báo Starlette về httpx TestClient. Có ca trùng với bảng trên, không cộng hai tổng. Không chạy full suite hoặc collection toàn repo.

```text
python -m pytest -q -p no:randomly -p no:cacheprovider --tb=line -rs tests/test_accounts.py tests/test_credential_vault.py tests/test_project_registry.py tests/test_release_policy.py tests/test_task_manifest.py tests/test_task_commit.py tests/test_engine.py tests/test_completion_coverage.py tests/test_decision_queue.py tests/test_request_registry.py tests/test_llm.py tests/test_llm_canary.py tests/test_decision_provider.py tests/test_cancellation_recovery.py tests/test_r13.py tests/test_r15.py tests/test_preflight.py tests/test_storage.py::test_verifier_diagnostics_exclude_git_output_and_chained_exceptions tests/test_isolated_executor.py::test_managed_profiles_accept_only_known_isolation_settings tests/test_isolated_executor.py::test_managed_profile_accepts_cgroup_settings_and_rejects_bad_ones
```

Workflow chỉ dựng Project, migration và storage khi fixture runtime được dùng. Các ca kiểm tra STOP, replay, claim và quota vẫn cần DB thật. Test Authorization và Project kiểm tra khóa vẫn dùng adapter thật. Nhóm Verification dùng cùng loại ProcessExecution với Bootstrap, đối chiếu AST của hàm factory trùng khớp. Việc giữ hai nơi khởi tạo cần được rà lại khi factory production thay đổi.

## Nhật ký điều phối

| Vai trò | Phạm vi | Kết quả |
|---|---|---|
| access2 | accounts, credential_vault, project_registry, support/migrations | Tách migration và callback Project khỏi collection |
| workflow2 | support/workflow và support/project | Tách dựng Project thật khỏi import fixture |
| verification2 | verifier, verifier_abort, managed_verifier, r13, r15, support/verification | Dựng adapter trực tiếp và tách import ca SQLite |
| review2 | Đọc diff của bước 2 | PASS, kiểm tra fixture, thứ tự đăng ký và factory |
| Agent chính | isolated.py, release_policy, task_manifest, task_commit, cancellation_recovery, isolated_executor, preflight, storage và tích hợp helper | Chạy năm nhóm cô lập, kiểm tra lại lỗi, chạy 177 ca liên quan, so AST assertion 15 file, kiểm tra factory và git diff --check |
