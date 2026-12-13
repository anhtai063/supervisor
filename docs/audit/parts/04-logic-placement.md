# 04 — Vị trí logic nghiệp vụ

## Tóm tắt

- [SỰ THẬT] Baseline `agent/supervisor` tại `27052d34e58e79810eab335702d20475538f46ad`. Khảo sát tĩnh trên Windows PowerShell.
- [SỰ THẬT] Một cổng Admin HTTP đăng ký 20 route cùng callback, bên dưới có cả ghi STOP, chuyển bước setup và khởi tạo project.
- [SỰ THẬT] Managed và legacy đều gọi `rules.decide`, sau đó tự áp điều kiện coverage của từng luồng.
- [SỰ THẬT] Worker setup và portal activation import chéo. Cả hai cùng tham gia chuyển trạng thái setup.
- [NHẬN ĐỊNH] Ưu tiên làm rõ quyền sở hữu STOP, setup và điểm vào project. Các bất biến cần tính nguyên tử vẫn phải được thực thi trong giao dịch thích hợp.
- [NHẬN ĐỊNH] Việc backend và UI cùng biểu diễn một quy tắc hoặc hai luồng cùng có một đoạn xử lý cần được đánh giá theo hợp đồng của từng caller.

## Phát hiện

### Kiểm kê theo nơi thực thi

| ID | Loại | Mô tả | Bằng chứng | Tự tin |
|---|---|---|---|---|
| LOG-001 | [SỰ THẬT] | Controller Admin xử lý HTTP origin/body và auth, sau đó đồng thời thực hiện login throttle, ghi audit và nhiều thay đổi nghiệp vụ. 20 khai báo Route dùng callback `api`. | `src/management.py:190-244`, `:246-252`, `:463-482` | Cao |
| LOG-002 | [SỰ THẬT] | Tầng điều phối có managed workflow và legacy engine. Quyết định căn bản nằm ở `rules.decide`, nơi kiểm STOP, tự báo blocked, giới hạn round và lỗi lặp trước khi xét tiến độ. | `src/managed_workflow.py:190-275`, `src/engine.py:153-211`, `src/rules.py:152-214` | Cao |
| LOG-003 | [SỰ THẬT] | Lát cắt persistence dùng PostgreSQL/psycopg và SQLite/sqlite3, với record Python và query viết tay. Managed storage giữ claim/fencing, reviewer submissions và finalize theo giao dịch. Legacy storage giữ phê duyệt manifest và finalize. | `src/project_registry.py:51-72`, `src/managed_report_storage.py:121-156`, `:229-250`, `:272-342`, `src/storage.py:389-425`, `:736-817` | Cao |
| LOG-004 | [SỰ THẬT] | SQL còn giữ bất biến dữ liệu. Setup có ràng buộc miền bước 1–8 và unique index giới hạn job active theo project. Trigger cập nhật review-branch revision. Upsert budget kiểm ceiling trong cùng giao dịch. | `src/postgres_migrations/009_setup.sql:1-5`, `src/postgres_migrations/011_setup_jobs.sql:2-9`, `src/postgres_migrations/021_review_branch_revision.sql:2-15`, `src/project_budget.py:17-25` | Cao |
| LOG-005 | [SỰ THẬT] | Các module hỗ trợ gồm parser manifest/marker và projection lịch sử. Những hàm này xử lý định dạng đầu vào/đầu ra gần hợp đồng miền. Điểm vào CLI tạo admin ủy quyền ghi cho accounts. Công cụ vận hành giữ quy tắc retention backup và kiểm tra cutover lịch sử. | `src/task_manifest.py:58-88`, `src/history.py:21-59`, `tools/create_first_admin.py:28-45`, `src/accounts.py:114-133`, `src/storage_admin.py:218-245`, `src/legacy_migration.py:37-57`, `:126-142` | Cao |
| LOG-006 | [SỰ THẬT] | Tiến trình setup worker giữ vòng lặp và advisory lock, rồi gọi `process_next`. Job vừa thực thi Git/installer/onboarding vừa quyết định chuyển trạng thái. Preflight queue lưu claim, lease và status riêng. Reviewer worker lọc action trước khi gửi submission. | `src/setup_worker.py:50-85`, `src/setup_jobs.py:316-370`, `:381-482`, `src/preflight_queue.py:94-142`, `src/reviewer/reviewer_worker.py:185-240` | Cao |
| LOG-007 | [SỰ THẬT] | Lớp hiển thị khảo sát dùng React JSX. Setup hiển thị thao tác theo bước và trạng thái. Activation dùng proof trả từ API để bật nút. Portal vẫn đối chiếu proof, STOP generation và credentials trong backend. | `web-admin/app/setup-wizard.jsx:72-89`, `web-admin/app/project-activation.jsx:97-104`, `src/portal_activation.py:266-366` | Cao |

### Top 10 vị trí cần xem xét

Xếp theo hậu quả khi chính sách hoặc trạng thái lệch giữa caller và theo độ chắc chắn của bằng chứng. Cột mô tả nêu ảnh hưởng có thể xảy ra và hướng xem xét, không quy kết lỗi đang tái hiện.

| ID | Loại | Mô tả và tác động | Bằng chứng | Tự tin |
|---|---|---|---|---|
| LOG-008 | [NHẬN ĐỊNH] | **1. STOP/update generation nằm cả ở route và managed storage.** Hai câu lệnh có cùng điều kiện tăng generation khi chuyển sang STOP. Nếu chỉ sửa một nơi, hàng rào mất ownership và hành vi resume có thể lệch theo điểm vào. Nên có một thao tác cập nhật dùng được trong giao dịch Admin để audit cùng lần ghi. | `src/management.py:421-434`, `src/managed_report_storage.py:100-109` | Cao |
| LOG-009 | [NHẬN ĐỊNH] | **2. Điều kiện lưu environment profile nằm trong HTTP handler.** Route kiểm bước 3, khóa các hàng setup, invalidate từ bước 4, hủy job queued, upsert profile và ghi audit. Điểm vào thứ hai sẽ cần tái tạo trọn bộ chuyển trạng thái. Nên giữ quy tắc này trong một thao tác setup dưới cùng giao dịch. | `src/management.py:320-353`, `src/setup_jobs.py:123-128` | Cao |
| LOG-010 | [NHẬN ĐỊNH] | **3. Worker và activation phụ thuộc hai chiều.** Portal trực tiếp gọi hủy job, job trực tiếp gọi xác minh onboarding. Local import tránh import vòng ở lúc nạp module, còn thay đổi chính sách phải lần theo hai chiều. Xem xét giữ một chiều điều phối và tập trung các thao tác setup được cả hai caller dùng. | `src/portal_activation.py:162-202`, `src/setup_jobs.py:423-433` | Cao |
| LOG-011 | [NHẬN ĐỊNH] | **4. Quy tắc chuyển bước setup phân tán giữa queue, worker, portal và admin.** Các bước được đánh dấu/ràng buộc bởi điều kiện ở nhiều nơi. Sửa thứ tự bước cần rà các writer và giữ lock order hiện hành. Tập trung transition nếu tách được phần trạng thái dùng chung mà vẫn giữ được kết quả job và fencing. | `src/setup_jobs.py:68-98`, `:444-482`, `src/portal_activation.py:155-160`, `:193-202`, `:232-235`, `:366`, `src/setup_state.py:16-27`, `src/management.py:320-353` | Cao |
| LOG-012 | [NHẬN ĐỊNH] | **5. Đăng ký project trực tiếp ở route dù cùng bảng có registry.** Route viết project/workflow, khởi tạo setup và audit. `ProjectRegistry.register` viết project/workflow theo contract riêng và được test dùng tạo fixture. Nên gom nghiệp vụ đăng ký quản trị vào một thao tác có chủ sở hữu, chỉ tái sử dụng phần ghi chung khi hợp đồng giống nhau. | `src/management.py:39-54`, `:445-456`, `src/project_registry.py:51-63`, `src/tests/test_project_registry.py:23-47`, `src/tests/test_management_api.py:295` | Cao |
| LOG-013 | [NHẬN ĐỊNH] | **6. Coverage có thể đổi quyết định ở hai tầng điều phối.** Managed và legacy đều chuyển verdict sau `rules.decide`, thêm `coverage_gap` hoặc `coverage_invalid` theo hợp đồng riêng. Thay đổi điều kiện coverage hoặc thêm hard rule cần rà cả hai luồng. Nên có một đơn vị quyết định coverage chung chỉ với ngữ nghĩa đã chứng minh trùng. | `src/managed_workflow.py:215-254`, `src/engine.py:180-211`, `:304-315` | Cao |
| LOG-014 | [NHẬN ĐỊNH] | **7. Reviewer worker giữ tập action theo hard-rule song song với bộ áp dụng chính ở backend.** Khi danh sách đổi, worker có thể lọc action mà backend cho phép, hoặc gửi action backend sẽ bác bỏ. Lọc sớm có giá trị, nên xác định hợp đồng đồng bộ và giữ backend kiểm `phase_ready`. | `src/reviewer/reviewer_worker.py:40-70`, `:230-240`, `src/rules.py:68-89` | Cao |
| LOG-015 | [NHẬN ĐỊNH] | **8. Repository legacy sở hữu cả phê duyệt nội dung manifest.** `approve_manifest` tự quyết revision đơn điệu và thời điểm đổi revision khi tiêu chí thay đổi/tái xuất hiện. Caller khác khó tìm thấy quy tắc nếu chỉ đọc parser. Có thể đưa phép so sánh manifest về module nghiệp vụ, gọi trong giao dịch đang khóa revision cũ. | `src/storage.py:389-425`, `src/task_manifest.py:51-80` | Cao |
| LOG-016 | [NHẬN ĐỊNH] | **9. Login throttle và lựa chọn loại credential cùng đứng trong callback quản trị.** Các token/cookie và HTTP status có lý do ở adapter. Đếm thất bại, tính thời gian retry, xóa thất bại cũ và chọn account/secret là chính sách thay đổi độc lập với HTTP. Việc gom các thao tác thành một ca sử dụng sẽ giúp thay đổi chính sách mà vẫn giữ transaction/audit. | `src/management.py:30-37`, `:98-117`, `:207-244` | Vừa |
| LOG-017 | [NHẬN ĐỊNH] | **10. UI diễn giải số bước và trạng thái để suy ra thao tác khả dụng.** Bước 4 có thêm điều kiện profile đã lưu, nút activate chỉ bật cho hai action proof. Backend cũng kiểm điều kiện riêng. Lệch chính sách có thể ẩn thao tác hợp lệ hoặc hiện nút chắc chắn bị từ chối. Chỉ xem xét trả capability từ API khi có quyết định hợp đồng tương ứng. | `web-admin/app/setup-wizard.jsx:72-89`, `web-admin/app/project-activation.jsx:97-104`, `src/setup_jobs.py:68-92`, `src/portal_activation.py:317-366` | Vừa |

## Số liệu

| Phép đo trên phạm vi đã đọc | Kết quả | Phương pháp |
|---|---|---|
| Route của Management | 20, đều trỏ `api` | Đếm dòng có `Route(`, đối chiếu đối số callback |
| Hàm `handle` của Management | Khoảng 250 dòng vật lý | Từ khai báo dòng 207 tới danh sách routes bắt đầu dòng 462, gồm dòng trống giữa các nhánh |
| File SQL migration PostgreSQL | 21 | Đếm `.sql` có nội dung dưới `src/postgres_migrations`. Đây là quy mô tệp, không đo số quy tắc SQL |
| Số bước setup theo schema | 8 | `CHECK (step BETWEEN 1 AND 8)` |
| Vị trí thực thi trong kiểm kê | 7 nhóm | Controller, service, persistence, SQL, util/script, job, UI. Parser, projection và CLI được đọc riêng, gộp dòng vì cùng nhóm hỗ trợ |
| Vị trí trong Top 10, theo nơi biểu hiện chính | 4 controller, 2 background/portal, 1 orchestration service, 1 reviewer worker, 1 repository, 1 UI | Gán mỗi phát hiện một nhóm dựa trên nơi xuất hiện trách nhiệm cần xem xét. Controller gồm LOG-008, 009, 012, 016. Background/portal gồm LOG-010, 011 |

Một đoạn được ghi nhận là logic nghiệp vụ khi nó đổi verdict, quyền thao tác, điều kiện chuyển trạng thái, ngân sách, bằng chứng đủ chuẩn hoặc giá trị nghiệp vụ được lưu. Định dạng JSON, boilerplate framework, syscall/subprocess và việc ánh xạ hàng sang object thuần được đọc để lần caller. Lấy mẫu theo luồng có ảnh hưởng cao ở report, setup, registration và reviewer, đối chiếu caller bằng tìm kiếm tên hàm/câu SQL rồi đọc thân hàm. Các số liệu trên đếm dấu hiệu cấu trúc và ví dụ đã chọn. Chưa có tổng số quy tắc nghiệp vụ hay tỷ lệ theo lớp cho toàn repo.

## Lệnh đã chạy

Chạy bằng PowerShell tại gốc checkout. Các lệnh dưới đây là nhóm chính của khảo sát chỉ đọc.

```powershell
Get-Content -LiteralPath docs/audit/parts/00-recon.md -TotalCount 25
git status --short --branch
git rev-parse HEAD
rg -n 'def |Route\(|INSERT INTO project|audit_event|UPDATE workflow' src/management.py src/project_registry.py src/task_manifest.py
(rg -n 'Route\(' src/management.py | Measure-Object -Line).Lines
(rg -n --files-with-matches '^' src/postgres_migrations -g '*.sql' | Measure-Object -Line).Lines
rg -n 'set_stop|claim\(|def finish|def finalize|def approve_manifest|def advance|cancel_queued|from portal_activation|reserve_in_transaction|missing_required' src/managed_report_storage.py src/setup_jobs.py src/portal_activation.py src/storage.py src/managed_workflow.py src/engine.py
rg -n 'missing|coverage|decide\(' src/engine.py src/managed_workflow.py
rg -n --glob '!src/tests/**' 'ProjectRegistry\b|\.register\(' src tools
rg -n -i 'CHECK|unique|CREATE (TRIGGER|FUNCTION)' src/postgres_migrations/009_setup.sql src/postgres_migrations/011_setup_jobs.sql src/postgres_migrations/018_portal_activation.sql src/postgres_migrations/021_review_branch_revision.sql
rg -n 'stepLabels|stepTitles|jobSteps|step\.step|states' web-admin/app/setup-wizard.jsx
Get-Content -LiteralPath src/management.py | Select-Object -Skip 418 -First 38
Get-Content -LiteralPath src/rules.py | Select-Object -Skip 67 -First 25
Get-Content -LiteralPath src/reviewer/reviewer_worker.py | Select-Object -Skip 59 -First 13
```

Trích output thô quan trọng theo từng phép đo và cặp điểm vào.

```text
## agent/supervisor...origin/agent/supervisor [ahead 38]
?? SOURCE_REVIEW_REPORT.md
?? docs/
27052d34e58e79810eab335702d20475538f46ad

20
21

src/management.py:469:        Route('/api/admin/projects', api, methods=['GET', 'POST']),
src/management.py:473:        Route('/api/admin/projects/{project_id}/workflows/{workflow_id}/stop', api, methods=['POST']),
src/management.py:480:        Route('/api/admin/projects/{project_id}/environment-profile', api, methods=['GET', 'POST']),
src/managed_report_storage.py:100:    def set_stop(self, project_id: UUID, workflow_id: UUID, active: bool) -> bool:
src/setup_jobs.py:429:            from portal_activation import ActivationError, verify_onboarding
src/portal_activation.py:194:        from setup_jobs import cancel_queued
src/managed_workflow.py:215:        decision = rules.decide(
src/engine.py:180:        d = rules.decide(
src/postgres_migrations/011_setup_jobs.sql:9:CREATE UNIQUE INDEX setup_jobs_active ON setup_jobs(project_id) WHERE state IN ('queued','running');
src/postgres_migrations/009_setup.sql:3:    step integer NOT NULL CHECK (step BETWEEN 1 AND 8),
```

## Điều KHÔNG XÁC ĐỊNH / câu hỏi cần con người

- KHÔNG XÁC ĐỊNH các tiện ích ngoài repo có gọi `ProjectRegistry.register` để tạo project hay không. Đọc thấy production runtime khởi tạo registry cho routing, test gọi `register` để chuẩn bị dữ liệu.
- KHÔNG XÁC ĐỊNH tần suất Admin, MCP, CLI được dùng trong môi trường thật, bao gồm các thao tác STOP và đổi profile.
- KHÔNG XÁC ĐỊNH mức lệch thực tế giữa UI, worker và hai runtime report trong các tình huống chuyển tiếp. Lượt này đọc source, cấu hình và điểm gọi. Cần bài kiểm thử hành vi riêng để xác minh.
- KHÔNG XÁC ĐỊNH nơi sở hữu mục tiêu đã được PO chấp thuận cho các chuyển trạng thái giao nhau. Top 10 là thứ tự thẩm định, chưa phải thiết kế đã duyệt.

### Phụ lục

- Thời lượng khảo sát ước lượng khoảng 5 phút. Windows PowerShell, đọc source và Git metadata local.
- Git báo không đọc được `~/.config/git/ignore`. Trạng thái in được ở mức thư mục đối với `docs/`. Một lần tìm test dùng `tests/` trả lỗi đường dẫn và đã đọc lại ở `src/tests/`. Một truy vấn thư mục UI cần quote đường dẫn PowerShell và được thay bằng truy vấn hai file JSX đích.
- Không chạy test, build hoặc runtime. Tài liệu này không sửa source, test hay config.
