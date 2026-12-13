# 07 — Cấu hình, biên kỹ thuật và tích hợp

## Tóm tắt

- Có các biên auth khác nhau cho MCP legacy, token project và phiên quản trị. Kiểm quyền ghi nằm ở server.
- Quá trình tạo app có một điểm lắp managed runtime và một số điểm tiêm đối tượng. Cấu hình, đồng hồ, sinh ID, subprocess và storage có mức tách khác nhau.
- Hàng đợi setup và reviewer có polling. Các phương thức phục hồi và xử lý lỗi cũng thuộc biên vận hành cần giữ khi chuyển code.

## Phát hiện

| ID | Loại | Mô tả | Bằng chứng file:dòng | Tự tin |
|---|---|---|---|---|
| XCT-001 | [SỰ THẬT] | Config legacy đọc và kiểm tra biến môi trường, bootstrap listener và setup worker đọc thêm cấu hình vận hành. Limits của worker dùng bộ đọc riêng. | src/config.py:56,80,114, src/server.py:284, src/setup_worker.py:109,116, src/setup_jobs.py:31,60 | cao |
| XCT-002 | [SỰ THẬT] | Keyring Git mã hóa với AAD gắn project/credential/host/version. Có dựng môi trường Git và lọc dữ liệu mật. Verifier và reviewer có quy tắc môi trường subprocess riêng. | src/credential_vault.py:74,92,114,206,233,242, src/verifier.py:43,46, src/reviewer/reviewer_worker.py:87,94 | cao |
| XCT-003 | [SỰ THẬT] | Middleware MCP đọc bearer và phân vai. Router managed xác thực principal và đối chiếu role với workflow trước khi gọi nghiệp vụ. Admin có phiên và kiểm quyền ghi server-side. | src/auth.py:30,55,67, src/server.py:121, src/project_routing.py:63,66,74, src/management.py:81,98,207 | cao |
| XCT-004 | [SỰ THẬT] | Validate form đăng ký gọi quy tắc branch và HTTPS. Worker kiểm host trong allowlist khi thực thi. Quản trị, preflight và setup áp quy tắc ở các điểm khác nhau. | src/management.py:39,55, src/git_branch.py:7, src/preflight.py:1, src/setup_jobs.py:306,316, src/setup_worker.py:116 | cao |
| XCT-005 | [SỰ THẬT] | Managed runtime là nơi lắp đối tượng cho router. Server cho truyền router và engine. Router phụ thuộc Protocol cho các thao tác chính nhưng cũng nhận những đối tượng tích hợp khác. | src/managed_runtime.py:22,70,95, src/server.py:72,107, src/project_routing.py:21,34 | cao |
| XCT-006 | [SỰ THẬT] | Luồng managed và legacy trực tiếp lấy UUID và đồng hồ. Admin tạo token trực tiếp. Vault lấy CSPRNG từ OS. Một số hàm đơn như tính timeout có đầu vào thời gian thay thế được. | src/managed_workflow.py:40,271,278, src/engine.py:46,227,407, src/management.py:364,451, src/credential_vault.py:94, src/reviewer/reviewer_worker.py:77 | cao |
| XCT-007 | [SỰ THẬT] | Provider managed có Protocol và adapter HTTP. Legacy có client hàm riêng, dùng mask trước khi đưa dữ liệu vào prompt. GitHub review reader và thông báo legacy gọi HTTP ở các biên khác nhau. | src/decision_provider.py:16,27,32,54, src/llm.py:27,50,101, src/github_review.py:65,98, src/engine.py:477,493 | cao |
| XCT-008 | [SỰ THẬT] | Setup đóng gói Git/subprocess trong setup_jobs. Verifier gọi Git, export snapshot, chạy lệnh và chọn cơ chế theo nền tảng. Reviewer Worker lấy snapshot qua Git và gọi CLI, trao đổi qua client HTTP MCP. | src/setup_jobs.py:247,316,327, src/verifier.py:354,489,511,558, src/reviewer/reviewer_worker.py:94,113,145,258,269 | cao |
| XCT-009 | [SỰ THẬT] | Setup dùng queue trong DB và worker polling. Reviewer có vòng polling riêng. Managed workflow có watcher ownership và polling phiên review. | src/setup_jobs.py:68,381, src/setup_worker.py:66,109, src/reviewer/reviewer_worker.py:258,300, src/managed_workflow.py:70,278 | cao |
| XCT-010 | [SỰ THẬT] | Có lỗi kiểu nghiệp vụ, ánh xạ mã lỗi và chốt trạng thái. Mất ownership log mã cố định. Setup khi gặp một số lỗi subprocess, OS hay dữ liệu chuyển thành mã thất bại chung. Legacy log cảnh báo khi không xác nhận hoặc gửi được thông báo. | src/management.py:155,183, src/setup_jobs.py:158,448,454,464, src/managed_workflow.py:76,85,98,176, src/engine.py:150,493 | cao |
| XCT-011 | [NHẬN ĐỊNH] | Điểm tiêm có giá trị cho orchestration. Chuyển code dễ làm thay đổi dữ liệu log hoặc thời điểm retry vì điều kiện redaction, poll, deadline và hủy rải ở nhiều adapter. Mức quan sát production chưa xác định. | src/server.py:235,320, src/project_routing.py:34,42,49, src/managed_workflow.py:70,92,278, src/credential_vault.py:242, src/setup_jobs.py:258,274, src/reviewer/reviewer_worker.py:77 | vừa |

## Số liệu

| Hạng mục | Quan sát |
|---|---|
| Auth | 3 nhóm đường vào khảo sát gồm MCP legacy, MCP managed project, quản trị web |
| Định thời | 3 đường lặp được đọc gồm setup, reviewer, managed. Managed còn watcher ownership |
| Tích hợp kỹ thuật | HTTP cho LLM, GitHub, thông báo, MCP reviewer. Git/filesystem, subprocess, PostgreSQL và SQLite |
| Scheduler/email độc lập | Không thấy entry point tracked rõ ràng trong cây kiểm kê. Hệ ngoài repo KHÔNG XÁC ĐỊNH |

## Lệnh đã chạy

- `rg -n 'class Config|def from_env|def .*auth|def .*role|def .*credential' src/config.py src/auth.py src/project_routing.py src/management.py src/credential_vault.py`
- `rg -n 'def |Logger|time\.monotonic|uuid4|urlopen|AsyncClient|subprocess|create_task' src/managed_runtime.py src/decision_provider.py src/llm.py src/github_review.py src/runtime_owner.py src/setup_worker.py src/reviewer/reviewer_worker.py`
- `rg -n 'def |except |log\.|uuid4\(|time\.|secrets\.' src/server.py src/managed_workflow.py src/setup_jobs.py` và kiểm tra tương tự ở vault, engine, verifier.
- Output chọn lọc

```text
src/config.py:80:    def from_env(cls) -> "Config":
src/project_routing.py:66:    async def _resolve(self, principal: ManagedPrincipal, workflow_id: UUID, role: str) -> ProjectWorkflow:
src/decision_provider.py:32:            async with httpx.AsyncClient(timeout=llm.TIMEOUT, follow_redirects=False, trust_env=False) as client:
src/managed_workflow.py:85:        log.error("managed_runtime_ownership_lost")  # fixed words: no DSN, path or exception text
src/setup_worker.py:66:    def run(self):
```

## Điều KHÔNG XÁC ĐỊNH / câu hỏi cần con người

- Hạ tầng thực cấp secret, lưu log, lập lịch hoặc giám sát ngoài repo. Chỉ đọc tên cấu hình và đường đi trong code.
- SLA của queue, điều kiện phân loại lỗi cho operator và điểm nào phải có khả năng đổi thời gian trong test. Không thực hiện tích hợp ngoài.
