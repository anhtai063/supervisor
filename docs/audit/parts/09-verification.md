# 09 — Kiểm chứng độc lập

Baseline `27052d34e58e79810eab335702d20475538f46ad`. Tôi lấy hai ID đầu theo thứ tự trong mỗi phần 01–08 rồi bổ sung 17 ID cố định để kiểm các ranh giới có hậu quả lớn và các nhận định dễ bị suy rộng. Danh sách 33 ID nằm trong bảng theo thứ tự phần. Mẫu có chủ đích, vì vậy tỷ lệ bên dưới chỉ mô tả mẫu.

**Kết quả toàn bộ** gồm 43 ĐÚNG, 2 SAI và 8 KHÔNG KIỂM CHỨNG ĐƯỢC trên 53 phát hiện. Mẫu ưu tiên có 26 ĐÚNG, 1 SAI và 6 KHÔNG KIỂM CHỨNG ĐƯỢC. Mẫu ngẫu nhiên bổ sung có 17 ĐÚNG, 1 SAI và 2 KHÔNG KIỂM CHỨNG ĐƯỢC. Một hàng có nhiều mệnh đề chỉ được đánh ĐÚNG khi các mệnh đề chính đều được xác nhận. Hàng SAI ghi rõ mệnh đề cần sửa. Hàng KHÔNG KIỂM CHỨNG ĐƯỢC ghi phần đã xác nhận và phần còn thiếu. Mức tin cậy áp dụng cho kết luận của lượt kiểm. Thời lượng kiểm tĩnh ước tính 5–10 phút. Lượt này đọc source, schema, cấu hình, test source và lịch sử Git. Không chạy ứng dụng, pytest hoặc job.

## Đối chiếu phát hiện

| ID | Kết luận | Tin cậy | Đối chiếu độc lập |
|---|---|---|---|
| DOM-001 | ĐÚNG | Cao | Legacy gọi Engine. V2 chọn router khi có principal. Status, preflight, GitHub review và activation là các tool riêng, trong đó tool theo feature chỉ được đăng ký khi cấu hình tương ứng có mặt. `src/server.py:92–104,133–196` |
| DOM-002 | ĐÚNG | Cao | Principal có role, project ID và digest. Router từ chối role sai, registry truy vấn lại token theo scope, đồng thời lọc trạng thái grant. `src/auth.py:13–17`, `src/project_routing.py:63–81`, `src/project_registry.py:81–98` |
| DOM-005 | ĐÚNG | Cao | Có tám bước. Invalidation khóa hàng và tăng revision. Enqueue nhận 2, 3, 4, 6, kiểm prerequisite. Unique index áp dụng cho queued/running trên mỗi project. `src/setup_state.py:2–27`, `src/setup_jobs.py:68–91`, `src/postgres_migrations/011_setup_jobs.sql:3–9` |
| DOM-006 | ĐÚNG | Cao | Activation kiểm bảy bước, hai role credential, STOP và digest cấu hình agent ở proof bước 6. Bước cuối còn kiểm action, generation và expiry của proof. Project là khóa chính, workflow có khóa ngoại ghép. `src/portal_activation.py:266–282,360–366`, `src/postgres_migrations/018_portal_activation.sql:1–9` |
| DOM-010 | ĐÚNG | Cao | Claim khóa workflow, kiểm hàng running/STOP và cấp round. Policy kiểm giới hạn sau claim, trước verifier. Khi chốt, owner/fence là điều kiện UPDATE, generation cũ đổi response thành STOP và bỏ evidence. `src/managed_report_storage.py:121–155,303–325`, `src/managed_workflow.py:193–220,303–308` |
| DOM-015 | SAI | Cao | Mệnh đề “envelope thêm … thời hạn” gộp hai cấu trúc. `envelope` chỉ thêm project/workflow vào facts và được hash trước khi `expires_ms` được gắn vào bản ghi review bên ngoài. Advisory giới hạn theo hard verdict và quota UTC trong giao dịch vẫn có căn cứ. `src/managed_workflow.py:257–285`, `src/rules.py:68–89`, `src/managed_report_storage.py:228–250`, `src/project_budget.py:17–25` |
| STR-001 | ĐÚNG | Cao | Git tree tại SHA đã nêu có 47 file trực tiếp dưới `src`, gồm 41 Python. Rule, persistence, server, worker và CLI đều hiện diện ở cấp đó. V1. |
| STR-002 | ĐÚNG | Cao | 64 file trực tiếp, 61 tên `test_*.py` và ba file đã nêu. Pytest đọc `testpaths = tests` ở dòng 4. V1, `src/pytest.ini:1–4`. |
| STR-003 | ĐÚNG | Cao | Git tree có 21 migration PostgreSQL và 10 SQLite. Module xác định hai thư mục cạnh file Python tương ứng. V1, `src/project_registry.py:35–46`, `src/storage.py:28`. |
| STR-005 | ĐÚNG | Cao | Hai mount MCP, nhánh dispatch Admin có điều kiện, static mount cần thư mục artifact. Hai unit dùng cùng thư mục làm việc và interpreter trong virtualenv. `src/server.py:257–280`, `src/management.py:484–485`, `src/deploy/supervisor.service:9–11`, `src/deploy/supervisor-setup-worker.service:9–12` |
| DEP-001 | KHÔNG KIỂM CHỨNG ĐƯỢC | Cao | Đếm độc lập được 41 file gốc và xác nhận các import cụ thể. Tổng 95 cạnh cần chạy lại thuật toán AST với đúng phạm vi của phần 03. V1, `src/server.py:20–23`, `src/managed_runtime.py:13–19`, `src/project_routing.py:10–12`. |
| DEP-002 | ĐÚNG | Cao | Config agent import và gọi `cancel_queued` trong hàm. Worker bước 6 import và gọi `verify_onboarding` trong hàm. `src/portal_activation.py:193–195`, `src/setup_jobs.py:428–445` |
| DEP-003 | KHÔNG KIỂM CHỨNG ĐƯỢC | Cao | Các cạnh chứng minh ba module thuộc cùng một thành phần liên thông mạnh trong đồ thị bao gồm nhánh CLI. Tính tối đại của thành phần và mệnh đề không có SCC top-level nhiều module cần tái lập trên toàn đồ thị. `src/setup_jobs.py:428–429,495–497`, `src/setup_worker.py:19`, `src/portal_activation.py:193–195` |
| DEP-005 | ĐÚNG | Cao | Import kiểu cụ thể là import cấp module. Verifier chứa cả subprocess, isolated executor và kết nối Windows Job có điều kiện nền tảng. `src/rules.py:20,152–160`, `src/verifier.py:15,24,29–30,55,511–565` |
| DEP-015 | KHÔNG KIỂM CHỨNG ĐƯỢC | Cao | Đường nạp runtime được xác nhận qua copy file và thiết lập `PYTHONPATH`/plugin. Lượt này chưa tái lập số degree của toàn đồ thị AST. `src/pytest_diagnostics.py:35–59`, `src/verifier.py:26,394–409` |
| LOG-001 | ĐÚNG | Cao | Đếm đúng 20 khai báo Route trỏ `api`. Callback kiểm origin/body rồi gọi `handle`, nơi cùng xử lý throttle, xác thực, ghi audit và đăng ký project. V2, `src/management.py:190–251,449–482`. |
| LOG-002 | ĐÚNG | Cao | Hai luồng tới cùng `rules.decide`. STOP, blocker, giới hạn round và lỗi lặp đi trước xét tiến độ. `src/managed_workflow.py:193–220`, `src/engine.py:153–211`, `src/rules.py:152–225` |
| LOG-008 | ĐÚNG | Cao | Cả hai UPDATE cùng tăng generation khi false chuyển sang true. Admin ghi audit trong giao dịch hiện hành. V3 chỉ tìm thấy caller của `ManagedReportStorage.set_stop` trong test, vì vậy nguy cơ hai đường vận hành là giả định cho caller mới. `src/management.py:421–434`, `src/managed_report_storage.py:100–109` |
| LOG-012 | ĐÚNG | Cao | Route tự tạo setup và audit sau hai INSERT. Registry ghi project/workflow với contract riêng, gồm mô tả project. Caller registry quan sát được nằm trong test, bao gồm fixture trên API. `src/management.py:449–456`, `src/project_registry.py:51–62`, `src/tests/test_management_api.py:295` |
| DAT-001 | ĐÚNG | Cao | SQLite dùng URI, autocommit cấp driver và BEGIN tường minh theo thao tác. Registry đọc SQL theo version và cập nhật ledger dưới advisory transaction lock. `src/storage.py:28,90–93,296–308`, `src/project_registry.py:35–49` |
| DAT-002 | ĐÚNG | Cao | Claim, reconcile và finalize mở `BEGIN IMMEDIATE`. Finalize cập nhật request khi có request ID, ghi round/session và chỉ commit sau các ghi kèm. `src/storage.py:523–540,570–591,736–817` |
| DAT-005 | ĐÚNG | Cao | Hai vị trí SQL STOP cùng chạm `project_workflows`. Managed store tăng round trên bảng này. Bằng chứng cho vị trí thực thi có cùng giới hạn caller nêu ở LOG-008. `src/management.py:428–434`, `src/managed_report_storage.py:100–109,146–155` |
| DAT-007 | ĐÚNG | Cao | Worker khóa job bằng SKIP LOCKED, commit trạng thái running trước lệnh, commit khi đọc cancel và khóa theo thứ tự steps → job trước khi chốt. Điều kiện revision ở UPDATE step. UPDATE hàng job dùng ID. `src/setup_jobs.py:381–405,471–480` |
| HOT-001 | KHÔNG KIỂM CHỨNG ĐƯỢC | Cao | Khoảng 207–461 cho 255 dòng, nội dung handler đúng mô tả. Điểm AST 81 và nesting 7 phụ thuộc bộ đếm tùy chỉnh, chưa tính lại trong lượt này. `src/management.py:207–461` |
| HOT-002 | ĐÚNG | Vừa | Khoảng thân hàm cho 150 và 108 dòng. Caller nối verifier, state, policy và provider. “Hotspot” là nhận định có cơ sở về mật độ trách nhiệm, chưa có số liệu chi phí thay đổi. `src/engine.py:153–302,374–481` |
| HOT-007 | ĐÚNG | Cao | `threading.local()` ở cấp module. Worker gán callback cancel, limits và fetch environment, rồi xóa cả ba trong `finally`. `src/setup_jobs.py:164,402–417,467–470` |
| HOT-009 | ĐÚNG | Cao | Đếm lại 79 commit không merge có path thuộc scope. Bốn cặp theo thứ tự nêu trong phát hiện lần lượt là 13, 11, 10 và 6. V4. |
| XCT-001 | ĐÚNG | Cao | Config legacy nạp env, listener thêm biến riêng, setup worker sử dụng bộ đọc poll interval, limits và queue cap. `src/config.py:56,80–114`, `src/server.py:284–318`, `src/setup_worker.py:109–154`, `src/setup_jobs.py:31–65` |
| XCT-002 | ĐÚNG | Cao | AES-GCM nhận AAD gồm project, credential, host và version. Vault có xây dựng env Git và helper redaction. Hai đường subprocess định nghĩa env riêng. Phát hiện xác nhận các điểm kiểm trong code, chưa đánh giá khả năng bao phủ của mọi log. `src/credential_vault.py:93–115,156–187,206–218,233–247`, `src/verifier.py:43–48`, `src/reviewer/reviewer_worker.py:87–101` |
| TOOL-001 | KHÔNG KIỂM CHỨNG ĐƯỢC | Cao | Xác nhận `asyncio_mode=auto`, `testpaths=tests` và entry point unittest riêng. 714 node là kết quả collection được báo ở phần 08, lượt này không chạy collection. `src/pytest.ini:1–4`, `tools/test_managed_verifier.py:19–20` và nhánh `__main__`. |
| TOOL-002 | ĐÚNG | Cao | Đọc được định nghĩa của cả bốn kịch bản và tham số STOP/isolation của ca đa workflow. Kết luận về hiện diện và nội dung của test source. `src/tests/test_setup_https_e2e.py:61`, `src/tests/test_managed_workflow_e2e.py:19–26`, `src/tests/test_r6_acceptance.py:111`, `src/tests/test_r7_acceptance.py:16` |
| TOOL-004 | KHÔNG KIỂM CHỨNG ĐƯỢC | Cao | Hai tổng số trong phần 08 cộng thành 714. Raw log và lần chạy trước nằm ngoài tập đầu vào 01–08 và source, nên chưa xác minh độc lập kết quả hoặc năm ca còn đỏ. [Phần 08](08-tests-tooling.md). |
| TOOL-007 | ĐÚNG | Cao | Bảng được gắn mốc R7.8. Cây hiện tại có worker cùng entry point, ADR ghi quyết định pilot. Đây là khác biệt theo mốc. `ARCHITECTURE_BASELINE.md:52–60`, `src/DECISIONS.md:161–166`, `src/reviewer/reviewer_worker.py:300–352` |

## Mẫu ngẫu nhiên bổ sung

Từ 84 ID còn lại sau mẫu ưu tiên, xếp hạng theo SHA-256 của chuỗi `<commit>/<ID>`, sau đó lấy 20 ID đầu. Dùng commit baseline làm seed cố định để tái lập. Mỗi ID xuất hiện một lần và các ID trong mẫu ưu tiên được loại trước khi xếp hạng. V5.

| ID | Kết luận | Tin cậy | Đối chiếu độc lập |
|---|---|---|---|
| STR-009 | ĐÚNG | Cao | Cùng file có helper throttle, hai kiểu kiểm đầu vào, quyết định role theo method/path, auth của request và dựng Starlette/static. `src/management.py:18–85,207–251,462–492` |
| XCT-010 | ĐÚNG | Cao | Log mất ownership dùng chuỗi cố định. Worker đổi nhóm lỗi OS, dữ liệu và subprocess thành `execution_failed`. Legacy dùng hai cảnh báo tách biệt cho gửi và xác nhận trạng thái. `src/managed_workflow.py:80–98`, `src/setup_jobs.py:448–466`, `src/engine.py:144–151,483–495` |
| DEP-016 | SAI | Cao | Đếm module nội bộ duy nhất theo các import có đích trong cây root và tính cả import trong hàm. `managed_runtime` có 12 đích, gồm tám import cấp module và bốn import theo nhánh. Phụ lục của phần 03 cũng liệt kê 12. `server` có 8 đích, trong đó `credential_vault` xuất hiện hai lần nhưng được đếm một. `src/managed_runtime.py:12–19,77,86–87,106`, `src/server.py:21–25,265–268,298,309`, [phần 03](03-dependencies.md). |
| LOG-004 | ĐÚNG | Cao | CHECK giới hạn step 1–8, partial unique index áp dụng queued/running. Trigger tăng revision khi review branch thực sự thay đổi. Budget từ chối limit không dương trước ghi, chặn increment tại ceiling bằng điều kiện trong upsert. `src/postgres_migrations/009_setup.sql:1–5`, `src/postgres_migrations/011_setup_jobs.sql:2–9`, `src/postgres_migrations/021_review_branch_revision.sql:2–17`, `src/project_budget.py:17–27` |
| DEP-013 | ĐÚNG | Cao | `build_app` nhận router qua tham số. Cả WorkflowOperations và DecisionProvider là Protocol. Adapter provider được chọn theo mode. `src/server.py:35–55,107–109`, `src/project_routing.py:20–34`, `src/decision_provider.py:15–27,54–64` |
| XCT-011 | KHÔNG KIỂM CHỨNG ĐƯỢC | Cao | Xác nhận các seam có thật và các điều kiện hủy, lọc secret, deadline, polling nằm ở các adapter được nêu. Chưa có thay đổi cụ thể để biết log hay retry sẽ lệch, cũng chưa đo mức quan sát trên production. `src/project_routing.py:34–56`, `src/managed_workflow.py:70–105,267–285`, `src/credential_vault.py:233–247`, `src/setup_jobs.py:247–291`, `src/reviewer/reviewer_worker.py:77–85` |
| DAT-004 | ĐÚNG | Cao | Route ghi riêng project/workflow, setup và audit. Registry ghi hai hàng trong một connection context và nhận thêm description. `src/management.py:449–456`, `src/project_registry.py:51–62` |
| DOM-004 | ĐÚNG | Cao | Record có ID, key, tên, mô tả và Git binding. Portal kiểm role phiên ở management, router kiểm role principal theo workflow. Vault ràng bí mật theo project và version ở AAD. `src/project_registry.py:16–22`, `src/management.py:81,98–113`, `src/project_routing.py:66–81`, `src/credential_vault.py:114,156–187,206–218` |
| DEP-008 | ĐÚNG | Cao | Constructor managed có kiểu ManagedReportStorage, execution record giữ Verifier. Router có tham số ProjectRegistry và một Protocol cho thao tác workflow. `src/managed_workflow.py:16–36`, `src/project_routing.py:20–34` |
| LOG-011 | ĐÚNG | Cao | Enqueue, chốt job, cập nhật portal, invalidate và lưu profile đều tham gia chuyển trạng thái. Worker khóa steps trước job ở lúc chốt. Tập trung các transition vẫn là đề xuất có điều kiện. `src/setup_jobs.py:68–98,471–480`, `src/setup_state.py:16–27`, `src/portal_activation.py:155–160,360–366`, `src/management.py:320–353` |
| HOT-004 | ĐÚNG | Cao | Verifier sở hữu fingerprint, Git, chạy lệnh, abort và cleanup. Nhánh POSIX và Windows có cơ chế chạy/dọn cây tiến trình khác nhau, nên cả hai có liên quan khi đổi vòng đời. `src/verifier.py:232–248,269–275,489–565,598–630` |
| XCT-006 | ĐÚNG | Cao | Hai điều phối gọi UUID và đồng hồ trực tiếp. Admin gọi `token_urlsafe`, vault gọi `os.urandom`. Hàm timeout reviewer nhận `now_sec` tùy chọn. `src/managed_workflow.py:40,271–279`, `src/engine.py:46,227,407`, `src/management.py:239,364`, `src/credential_vault.py:94`, `src/reviewer/reviewer_worker.py:77–85` |
| STR-012 | ĐÚNG | Cao | `storage_admin.py` tự công bố CLI và backup/restore/prune, còn các script bootstrap, smoke, bảo trì và unittest nằm dưới `tools`. Cấu hình pytest mặc định chọn `tests`. `src/storage_admin.py:174,201,218,253–296`, `tools/create_first_admin.py:28`, `tools/staging_review_pilot_smoke.py`, `tools/test_managed_verifier.py:48`, `src/pytest.ini:4` |
| STR-018 | ĐÚNG | Vừa | Rule nhận `VerifyResult` qua import cấp module từ verifier. Đây là phụ thuộc cụ thể cần xem xét nếu đặt policy vào một tầng riêng. Tính phù hợp của cách tách vẫn là nhận định. `src/rules.py:20,131–160`, `src/verifier.py:55–88` |
| STR-014 | ĐÚNG | Cao | Module ở gốc `src`, có `import_copy` cần schema rehearsal chuyên biệt và `restore_copy` về SQLite. Runbook MP-60 gọi riêng đường diễn tập. `src/sqlite_pg_rehearsal.py:66–78,115–143`, `src/deploy/MP-60-rehearsal.md:1–5` |
| DOM-007 | ĐÚNG | Cao | Catalog có kiểu Release và Service riêng. Bước 4 gọi `installer.apply`; bước 6 truyền cấu hình agent vào `verify_onboarding` để tạo verifier và chạy commit. Citation phần 01 cần kéo tới dòng 447 để thấy lời gọi bước 6. `src/environment_catalog.py:41–59`, `src/setup_jobs.py:419–447`, `src/portal_activation.py:47–87` |
| STR-006 | ĐÚNG | Cao | Protocol WorkflowOperations nằm cấp module cạnh ProjectRouter. Composition root import adapter cụ thể, lắp và trả ProjectRouter. `src/project_routing.py:15–34`, `src/managed_runtime.py:12–22,111` |
| DOM-013 | ĐÚNG | Cao | VerifyResult chứa các trường nêu. Fingerprint kết hợp coverage profile, policy và tool paths. Key managed thêm prefix phiên bản, còn preflight đăng ký và so fingerprint từ queue. `src/verifier.py:55–88,232–247`, `src/preflight.py:62,87,126–134` |
| DEP-014 | ĐÚNG | Cao | Danh sách import của reviewer là stdlib, HTTP và MCP. Worker trao đổi qua MCP, còn React Admin đi qua fetch cùng origin. `src/reviewer/reviewer_worker.py:3–23,239–243,273–278`, `web-admin/app/(admin)/admin-shell.jsx:17` |
| HOT-006 | KHÔNG KIỂM CHỨNG ĐƯỢC | Cao | Hai biểu thức STOP đã xác nhận độc lập, kể cả điều kiện false → true. Chưa tái lập kết quả toàn cây “0 nhóm” của phép so thân AST theo bộ lọc H1. `src/management.py:428–434`, `src/managed_report_storage.py:100–109`, [phần 06](06-hotspots.md). |

## Mâu thuẫn biểu kiến và điểm mù

- **Bản đồ hai tuyến và tính duy nhất của authority.** DOM-008, DAT-001 và TOOL-006 mô tả cùng một hợp đồng. Hai kho hiện diện nhưng `ARCHITECTURE_BASELINE.md:63–67` giao authority theo tuyến. Rehearsal có đọc/copy giữa hai loại DB trong đường vận hành riêng. Cây tĩnh chưa cho biết topology, schema revision hoặc tuyến đang sử dụng trong production. `src/sqlite_pg_rehearsal.py:66–115`.
- **Cycle trên đồ thị và startup.** DEP-002/003 và LOG-010 cùng chỉ hai local import chạy theo use case. Cạnh thứ ba từ `setup_jobs` thuộc nhánh chạy như script. Không dùng SCC của đồ thị gộp để kết luận startup lỗi hoặc ba module tạo thành một đơn vị triển khai. `src/setup_jobs.py:428–445,495–497`, `src/portal_activation.py:193–195`.
- **STOP và đăng ký trùng vị trí ghi.** LOG-008, DAT-005 và HOT-006 thống nhất về hai biểu thức STOP. LOG-012, DAT-004 và DOM-003 thống nhất về hai thân hàm đăng ký. Hai cặp đều cần ghi rõ caller quan sát được và các khác biệt về audit/setup trước khi suy ra hai entry point vận hành. V3.
- **Generation được so ở nhiều vị trí với mục đích khác nhau.** DOM-010/DAT-003 cần giữ khác biệt giữa từ chối claim không còn active và chốt canonical STOP để replay. Có thể làm mất nghĩa nếu gom mọi so sánh generation thành một kiểm tra boolean. `src/managed_report_storage.py:215–224,303–343`.
- **Thời hạn review.** DOM-015 cần chỉnh từ “envelope thêm thời hạn” thành “bản ghi review kèm thời hạn”. Scope được đưa vào digest, deadline được kiểm tra ở đường submit bằng dữ liệu đã lưu. Hợp đồng này khác proof activation, nơi generation và expiry được kiểm tra ở bước activate. `src/managed_workflow.py:267–275`, `src/managed_report_storage.py:272–300`, `src/portal_activation.py:360–366`.
- **Reviewer và bằng chứng nghiệm thu.** TOOL-007 giải thích chỗ baseline còn ghi chưa có reviewer worker. Sự hiện diện của worker hoặc test ở HEAD chưa xác nhận topology triển khai, kết quả nghiệm thu lịch sử hoặc yêu cầu test trên cả hai nền tảng. Hai danh mục “managed coverage” và “test coverage” đo các đối tượng khác nhau. [Phần 08](08-tests-tooling.md).
- **Bằng chứng ưu tiên thiết kế.** Số import, co-change và độ dài hỗ trợ chọn điểm khảo sát. Ưu tiên thay đổi còn phụ thuộc vào ownership vận hành, lịch sử lỗi, cách deploy, hợp đồng của caller ngoài repo và tiêu chí nghiệm thu. Các đề xuất tách module chưa được kiểm chứng bằng chạy đầy đủ giao dịch, lỗi giữa chừng, retry, Windows/POSIX hoặc trình duyệt.
- **Prompt và schema reviewer.** Lượt đọc xác nhận prompt legacy và lớp đánh dấu dữ liệu được khai báo là untrusted. Worker còn có tệp instructions theo binding, ghép context, truyền đường dẫn schema cho CLI và lọc action sau inference. Schema có tập action/reason, trong khi backend còn quyết định action theo hard rule. Chưa xác minh bản instructions/schema đang được truyền ở deployment nào hoặc sự đồng bộ của mọi phiên bản worker/backend. `src/llm.py:18,50–91`, `src/reviewer/reviewer_worker.py:130–169,218–240,258–266`, `src/reviewer/reviewer_schema.json:1–27`, `src/rules.py:68–89`.
- **Schema và dữ liệu đã triển khai.** Kiểm migration xác nhận các ràng buộc được khai báo. Lượt đọc tĩnh chưa cho biết ledger thực, kết quả nâng cấp từ các version cũ hoặc mức tương thích với ứng dụng phiên bản trước khi rollback. Runbook có đoạn nhắm riêng schema 019, trong khi nguồn đang có migration 021. `src/project_registry.py:35–49`, `src/postgres_migrations/021_review_branch_revision.sql:1–17`, `src/deploy/README.md:287–298`.
- **Giao diện và deployment.** Mã JSX và cấu hình static export cho thấy route, request cùng origin và xử lý lỗi phiên. Chưa quan sát artifact build được listener phục vụ, điều hướng hoặc hành vi trên trình duyệt. Hai systemd unit cho biết user, env file và entry point dự kiến. Trạng thái unit, env hiệu lực, artifact đang phục vụ và tuyến rollback cần bằng chứng từ môi trường cụ thể. `web-admin/next.config.mjs:1`, `web-admin/app/(admin)/admin-shell.jsx:16–35,114–141`, `src/management.py:484–492`, `src/deploy/supervisor.service:6–11`, `src/deploy/supervisor-setup-worker.service:6–12`.

## Lệnh tái lập

**V1 — HEAD và số file trực tiếp**

```powershell
git rev-parse HEAD
$paths = git ls-tree -r --name-only HEAD
@('^src/[^/]+$', '^src/[^/]+\.py$', '^src/tests/[^/]+$',
  '^src/tests/test_[^/]+\.py$', '^src/migrations/[^/]+\.sql$',
  '^src/postgres_migrations/[^/]+\.sql$') | ForEach-Object {
  "$_ $(@($paths -match $_).Count)"
}
# 47, 41, 64, 61, 10, 21
```

**V2 — Đọc dòng có số và đếm route**

```powershell
$lines = Get-Content -LiteralPath src/management.py
419..485 | ForEach-Object { '{0}: {1}' -f $_, $lines[$_-1] }
(Select-String -LiteralPath src/management.py -Pattern '^\s+Route\(.+, api,').Count
# 20. Cách đọc dòng tương tự áp dụng cho phạm vi trong bảng.
```

**V3 — Lần theo writer, claim và local import**

```powershell
rg -n 'set_stop\(' src
rg -n 'registry\.register\(' src
rg -n 'stop_generation|BEGIN IMMEDIATE|def finalize|verify_onboarding|cancel_queued' src
rg -n 'ManagedPrincipal|def .*report|def .*preflight|def .*review|managed_router' src/server.py src/auth.py src/project_routing.py src/project_registry.py
# Ngoài định nghĩa, kết quả set_stop và registry.register quan sát được nằm trong src/tests.
```

**V4 — Churn và các cặp theo file của phần 06**

```powershell
$commitPaths = @{}
git log --no-merges --no-renames --format=@@%H --name-only HEAD | ForEach-Object {
  if ($_ -like '@@*') { $revision = $_.Substring(2) }
  elseif ($_ -match '^(src|tools|web-admin)/') {
    if (!$commitPaths.ContainsKey($revision)) { $commitPaths[$revision] = @{} }
    $commitPaths[$revision][$_] = 1
  }
}
$commitPaths.Count
@(@('src/engine.py','src/storage.py'), @('src/engine.py','src/server.py'),
  @('src/config.py','src/engine.py'), @('src/managed_workflow.py','src/verifier.py')) |
  ForEach-Object {
    $left,$right = $_
    @($commitPaths.Values | Where-Object {
      $_.ContainsKey($left) -and $_.ContainsKey($right)
    }).Count
  }
# 79, 13, 11, 10, 6
```

**V5 — Mẫu ngẫu nhiên có seed và loại mẫu ưu tiên**

```powershell
$pattern = '^\| ([A-Z]+-\d{3}) \|'
$part09 = Get-Content -Encoding UTF8 docs/audit/parts/09-verification.md
$priority = ($part09 -join "`n") -split '(?m)^## Mẫu ngẫu nhiên bổ sung$', 2
$selected = $priority[0] -split "`n" | ForEach-Object {
  if ($_ -match $pattern) { $Matches[1] }
}
$pool = Get-ChildItem docs/audit/parts/0[1-8]-*.md | Sort-Object Name |
  Get-Content -Encoding UTF8 | ForEach-Object {
    if ($_ -match $pattern -and $Matches[1] -notin $selected) { $Matches[1] }
  }
$seed = '27052d34e58e79810eab335702d20475538f46ad'
$sha256 = [Security.Cryptography.SHA256]::Create()
$ranked = foreach ($id in $pool) {
  $bytes = [Text.Encoding]::UTF8.GetBytes("$seed/$id")
  $digest = [BitConverter]::ToString($sha256.ComputeHash($bytes)).Replace('-','')
  [pscustomobject]@{ ID = $id; Digest = $digest }
}
$sha256.Dispose()
$pool.Count
$ranked | Sort-Object Digest, ID | Select-Object -First 20 -ExpandProperty ID
# 84
# STR-009, XCT-010, DEP-016, LOG-004, DEP-013, XCT-011, DAT-004, DOM-004,
# DEP-008, LOG-011, HOT-004, XCT-006, STR-012, STR-018, STR-014, DOM-007,
# STR-006, DOM-013, DEP-014, HOT-006
```
