# Tổng hợp rà soát phụ thuộc và caller của Supervisor

> Hồ sơ trước refactor tại `27052d3`. Đường dẫn và nhận định áp dụng cho phiên bản này.

**Baseline** · `27052d34e58e79810eab335702d20475538f46ad`

Tài liệu tổng hợp tám mục rà soát từ thư mục gốc repository. Các nhận định về caller production giới hạn trong source tracked hiện tại. Caller ngoài repository và giá trị cấu hình lúc triển khai là **KHÔNG XÁC ĐỊNH**. Lượt rà soát dùng tìm kiếm source và Python AST, không chạy ứng dụng hoặc test. Xem thêm [kiểm kê cấu trúc file](structure-summary.md).

## 1. Kiểu Verifier mà rules và LLM sử dụng

Cả hai dùng `from verifier import VerifyResult`. Vì vậy tìm chuỗi `verifier\.` sẽ không thấy hai import này. Rules đọc `status`, `signature`, `tasks_md` và gọi `diagnostic()` để áp rule hoặc mô tả lỗi. LLM gọi `diagnostic()` khi dựng nội dung prompt. [Rules](https://github.com/anhtai063/supervisor/blob/27052d34e58e79810eab335702d20475538f46ad/src/rules.py#L20) · [LLM](https://github.com/anhtai063/supervisor/blob/27052d34e58e79810eab335702d20475538f46ad/src/llm.py#L50) · [VerifyResult](https://github.com/anhtai063/supervisor/blob/27052d34e58e79810eab335702d20475538f46ad/src/verifier.py#L55)

## 2. WorkflowOperations và ProjectWorkflow

- `ProjectWorkflow` giữ bản đăng ký project và workflow ID. `ProjectRouter._resolve` kiểm role, tra lại workflow theo principal rồi tạo đối tượng này. [Project routing](https://github.com/anhtai063/supervisor/blob/27052d34e58e79810eab335702d20475538f46ad/src/project_routing.py#L15) · [Giải scope](https://github.com/anhtai063/supervisor/blob/27052d34e58e79810eab335702d20475538f46ad/src/project_routing.py#L66)
- `WorkflowOperations` khai báo bốn thao tác gồm báo report, đọc trạng thái, liệt kê pending decisions và gửi review. Managed runtime lắp `ManagedWorkflowOperations` để truyền vào router. Preflight cũng dùng `ProjectWorkflow` khi phân giải verifier cho claim. [Protocol](https://github.com/anhtai063/supervisor/blob/27052d34e58e79810eab335702d20475538f46ad/src/project_routing.py#L20) · [Managed runtime](https://github.com/anhtai063/supervisor/blob/27052d34e58e79810eab335702d20475538f46ad/src/managed_runtime.py#L74) · [Preflight](https://github.com/anhtai063/supervisor/blob/27052d34e58e79810eab335702d20475538f46ad/src/preflight.py#L132)

## 3. Nơi khởi tạo Verifier

| Caller | Tham số quan sát được | Source |
|---|---|---|
| Legacy `Engine` | Repo, build command, test command và timeout. Constructor cho phép truyền verifier sẵn | [engine.py](https://github.com/anhtai063/supervisor/blob/27052d34e58e79810eab335702d20475538f46ad/src/engine.py#L37) |
| `build_managed_router` | Bốn tham số trên cùng remote, branch, policy từ cấu hình và fetch identity tùy chọn | [managed_runtime.py](https://github.com/anhtai063/supervisor/blob/27052d34e58e79810eab335702d20475538f46ad/src/managed_runtime.py#L70) |
| `portal_verifier` | Repo theo project, command/timeout theo agent, remote/branch, policy namespace/export, Git fetch env, tool paths, digest profile và callback hủy | [portal_activation.py](https://github.com/anhtai063/supervisor/blob/27052d34e58e79810eab335702d20475538f46ad/src/portal_activation.py#L47) |
| `Verifier.for_preflight` | Tạo verifier từ cấu hình hiện hành, chuyển sang branch yêu cầu, truyền callback hủy và đặt `preflight=True` | [verifier.py](https://github.com/anhtai063/supervisor/blob/27052d34e58e79810eab335702d20475538f46ad/src/verifier.py#L276) |
| Unittest trong `tools` | Repo, command, timeout cùng remote và branch fixture | [test_managed_verifier.py](https://github.com/anhtai063/supervisor/blob/27052d34e58e79810eab335702d20475538f46ad/tools/test_managed_verifier.py#L31) |

## 4. Thao tác ghi quota managed

`ProjectBudget.reserve_in_transaction` upsert `project_budget_days` theo **project và ngày UTC**, với giới hạn do caller truyền. Hai đường gọi production cùng dùng bộ đếm này. [project_budget.py](https://github.com/anhtai063/supervisor/blob/27052d34e58e79810eab335702d20475538f46ad/src/project_budget.py#L17)

| Caller | Mục đích | Phạm vi giao dịch |
|---|---|---|
| `ManagedReportStorage.publish_verification` | Giữ một lượt quota cho runtime review nếu có yêu cầu review | Ghi verification và gắn review khi giữ quota thành công. [Source](https://github.com/anhtai063/supervisor/blob/27052d34e58e79810eab335702d20475538f46ad/src/managed_report_storage.py#L228) |
| `PortalActivation.prove` | Giữ một lượt quota khi tạo proof onboarding mới. Proof còn hạn và cùng generation được dùng lại trước bước giữ quota | Cập nhật proof activation trong cùng giao dịch. [Source](https://github.com/anhtai063/supervisor/blob/27052d34e58e79810eab335702d20475538f46ad/src/portal_activation.py#L284) |

## 5. Caller production của register và set_stop

| Thao tác | Đường thực thi quan sát được |
|---|---|
| Đăng ký project | HTTP Admin insert project/workflow, khởi tạo setup và ghi audit. Caller tracked của `ProjectRegistry.register` nằm trong test. [Admin](https://github.com/anhtai063/supervisor/blob/27052d34e58e79810eab335702d20475538f46ad/src/management.py#L449) · [Registry](https://github.com/anhtai063/supervisor/blob/27052d34e58e79810eab335702d20475538f46ad/src/project_registry.py#L51) |
| STOP/resume | HTTP Admin cập nhật `project_workflows` và ghi audit. Caller tracked của `ManagedReportStorage.set_stop` nằm trong test. [Admin](https://github.com/anhtai063/supervisor/blob/27052d34e58e79810eab335702d20475538f46ad/src/management.py#L421) · [Storage](https://github.com/anhtai063/supervisor/blob/27052d34e58e79810eab335702d20475538f46ad/src/managed_report_storage.py#L100) |
| Đăng ký report managed | Truyền `self._store.register` vào `asyncio.to_thread`. [Managed workflow](https://github.com/anhtai063/supervisor/blob/27052d34e58e79810eab335702d20475538f46ad/src/managed_workflow.py#L150) |
| Đăng ký preflight | Truyền `self.queue.register` vào `asyncio.to_thread`. [Preflight](https://github.com/anhtai063/supervisor/blob/27052d34e58e79810eab335702d20475538f46ad/src/preflight.py#L75) |

Mẫu `\.register\(` chỉ khớp lời gọi trực tiếp và bỏ qua hai method được truyền vào `asyncio.to_thread`. `pluginmanager.register(...)` trong plugin pytest là đăng ký hook. [Plugin](https://github.com/anhtai063/supervisor/blob/27052d34e58e79810eab335702d20475538f46ad/src/pytest_report_plugin.py#L8)

## 6. Vị trí file và tài nguyên được nạp

| Tài nguyên | Cách xác định vị trí |
|---|---|
| SQL SQLite và PostgreSQL | Storage và registry lần theo thư mục cạnh file Python bằng `Path(__file__).with_name(...)`. [SQLite](https://github.com/anhtai063/supervisor/blob/27052d34e58e79810eab335702d20475538f46ad/src/storage.py#L28) · [PostgreSQL](https://github.com/anhtai063/supervisor/blob/27052d34e58e79810eab335702d20475538f46ad/src/project_registry.py#L35) |
| Prompt hệ thống | LLM đọc `prompts/supervisor_system.txt` cạnh module. [LLM](https://github.com/anhtai063/supervisor/blob/27052d34e58e79810eab335702d20475538f46ad/src/llm.py#L18) |
| Schema và hướng dẫn reviewer | Portal lấy thư mục `reviewer/` cạnh module để dựng đường dẫn cấu hình. Reviewer Worker nhận đường dẫn qua tham số hoặc biến môi trường. [Portal](https://github.com/anhtai063/supervisor/blob/27052d34e58e79810eab335702d20475538f46ad/src/portal_activation.py#L250) · [Reviewer Worker](https://github.com/anhtai063/supervisor/blob/27052d34e58e79810eab335702d20475538f46ad/src/reviewer/reviewer_worker.py#L336) |
| Web Admin | Server truyền `SUPERVISOR_ADMIN_STATIC_DIR` cho Management API. StaticFiles mount `/admin` khi thư mục tồn tại. Runbook candidate dùng `web-admin/out`. [Server](https://github.com/anhtai063/supervisor/blob/27052d34e58e79810eab335702d20475538f46ad/src/server.py#L270) · [Mount](https://github.com/anhtai063/supervisor/blob/27052d34e58e79810eab335702d20475538f46ad/src/management.py#L484) · [Runbook](https://github.com/anhtai063/supervisor/blob/27052d34e58e79810eab335702d20475538f46ad/src/deploy/README.md#L45) |
| Launcher Windows | Verifier import `windows_job.launch` theo nền tảng. Launcher dùng đường dẫn chính file của nó để khởi chạy process con. [Verifier](https://github.com/anhtai063/supervisor/blob/27052d34e58e79810eab335702d20475538f46ad/src/verifier.py#L29) · [Windows Job](https://github.com/anhtai063/supervisor/blob/27052d34e58e79810eab335702d20475538f46ad/src/windows_job.py#L95) |
| Plugin pytest | Adapter sao chép `pytest_report_plugin.py` cạnh module sang tên plugin sinh khi chạy, rồi yêu cầu pytest nạp. [Pytest diagnostics](https://github.com/anhtai063/supervisor/blob/27052d34e58e79810eab335702d20475538f46ad/src/pytest_diagnostics.py#L35) |

## 7. Dựng môi trường tiến trình và lọc dữ liệu

| Định nghĩa | Hành vi |
|---|---|
| `credential_vault.git_env` | Dựng cấu hình môi trường xác thực HTTPS cho Git theo host của credential. [Source](https://github.com/anhtai063/supervisor/blob/27052d34e58e79810eab335702d20475538f46ad/src/credential_vault.py#L233) |
| `credential_vault.redact` | Lọc secret và các biểu diễn xác thực khỏi chẩn đoán Git. [Source](https://github.com/anhtai063/supervisor/blob/27052d34e58e79810eab335702d20475538f46ad/src/credential_vault.py#L242) |
| `isolated_executor.fetch_environment` | Dựng biến môi trường riêng cho Git qua mạng từ `FetchIdentity`. [Source](https://github.com/anhtai063/supervisor/blob/27052d34e58e79810eab335702d20475538f46ad/src/isolated_executor.py#L126) |
| `isolated_executor.explicit_environment` | Dựng môi trường subprocess theo danh sách tên cho phép, thiết lập scratch và PATH mặc định. [Source](https://github.com/anhtai063/supervisor/blob/27052d34e58e79810eab335702d20475538f46ad/src/isolated_executor.py#L140) |
| `setup_jobs.process_next.fetch_environment` | Callback cục bộ lấy Git credential theo project/remote từ vault, commit kết nối rồi trả môi trường Git. [Source](https://github.com/anhtai063/supervisor/blob/27052d34e58e79810eab335702d20475538f46ad/src/setup_jobs.py#L407) |
| `reviewer_worker.sanitized_codex_env` | Tạo bản môi trường cho Codex CLI, bỏ các tên nhạy cảm đã khai báo và biến theo tiền tố reviewer token. [Source](https://github.com/anhtai063/supervisor/blob/27052d34e58e79810eab335702d20475538f46ad/src/reviewer/reviewer_worker.py#L87) |
| `llm.mask` | Thay thế các giá trị nhạy cảm theo cấu hình và mẫu nhận dạng trước khi dùng nội dung cho LLM. [Source](https://github.com/anhtai063/supervisor/blob/27052d34e58e79810eab335702d20475538f46ad/src/llm.py#L27) |

## 8. Tệp cạnh import

| Chỉ tiêu | Kết quả |
|---|---:|
| File Python tracked được quét, gồm source/test/tools | 111 |
| Câu lệnh import Python theo AST | 1.209 |
| Dòng cạnh Python theo vị trí nguồn | 1.211 |
| Cặp file Python nội bộ duy nhất | 352 |
| Dòng cạnh ESM/CSS của Web Admin | 36 |

Mỗi dòng xuất ghi file nguồn, dòng, cột, scope, dạng import và đích. Cạnh trong hàm và các nhánh điều kiện được giữ. Ví dụ `portal_activation` import `setup_jobs` trong `save_agent`, còn `setup_jobs` import `portal_activation` trong `process_next`. Tệp cũng ghi riêng đường nạp động đã quan sát, trong đó có plugin pytest và fixture sample-pilot. Target được tính hoàn toàn lúc chạy hoặc import bên trong chuỗi chưa được suy ra từ AST. [Toàn bộ cạnh import](import-edges.txt)
