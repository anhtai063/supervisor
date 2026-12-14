# 0A · 0.8 — Mức sẵn sàng tách dịch vụ

Ảnh chụp tĩnh của `c279f5cd023ec5d01800b42ec8391f633cc78a1e`, ngày 14/12/2026. Phạm vi gồm chín module backend. Chưa chạy cô lập, đo độ phủ hay thử lỗi mạng. Không có kết luận nào ở đây xác nhận kết quả chạy test.

## Cách đọc

- **Đ** là đạt theo bằng chứng tĩnh trong phạm vi xét. **K** là không đạt vì có phản ví dụ cụ thể. **?** là chưa biết, gồm cả trường hợp chưa thấy nhu cầu áp dụng. Không cộng dấu hỏi vào số đạt.
- Mỗi ô bên dưới có giải thích theo số ở từng mục. Đường dẫn dạng `module/lớp/file.py:dòng` tính từ `src/backend/modules/`. Đường dẫn bắt đầu bằng `tests/` hoặc `docs/` tính từ gốc repo. `PG/` chỉ `project/infrastructure/postgres_migrations/`.
- Ở cột 1, chỉ cần một test của hành vi tương ứng đang dựng module khác thật là có phản ví dụ. Việc chuyển case đó sang kiểm thử hệ thống có thể thay đổi đánh giá sau này. Không xem một import thuần kiểu là đã dựng dịch vụ thật.
- Ở cột 2–3, xét bề mặt liên module có khai báo. Import tên công khai trong một file nội bộ vẫn chưa tạo ra hợp đồng cấp module. Kết quả này nghiêm hơn luật phân tầng hiện tại. Không đồng nhất các điểm K với vi phạm cổng kiến trúc.
- Cột 7 xét tách schema **và** migration. Cột 8 chỉ xét ghi trên cùng giao dịch. Đọc JOIN, FK hoặc khóa hàng bên ngoài tự nó chưa đủ để kết luận có ghi chéo. Một giao dịch nhiều chủ được ghi nhận ở cả bên điều phối lẫn các module tham gia.

| Module | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 | 12 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Platform | ? | Đ | K | ? | ? | ? | ? | Đ | Đ | ? | Đ | ? |
| Policy | ? | K | K | ? | ? | ? | ? | Đ | Đ | ? | Đ | ? |
| Access | K | K | K | ? | ? | ? | K | K | K | ? | ? | K |
| Project | K | K | K | ? | ? | ? | K | K | K | K | ? | K |
| Verification | K | K | K | ? | ? | ? | K | ? | K | K | ? | K |
| Workflow | K | K | K | ? | ? | ? | K | K | K | K | ? | K |
| Onboarding | K | K | K | ? | ? | ? | K | K | K | K | ? | K |
| Ops | ? | K | K | ? | ? | ? | Đ | Đ | Đ | ? | ? | ? |
| Bootstrap | K | K | K | ? | ? | ? | K | K | K | K | ? | K |

| Số | Tiêu chí |
|---|---|
| 1 | Chạy riêng test module, chỉ dùng fake cho module phụ thuộc |
| 2 | Source và test đều không import nội bộ module khác |
| 3 | Có API công bố, mọi consumer chỉ dùng API ấy |
| 4 | DTO hoặc sự kiện công bố có phiên bản và round-trip JSON |
| 5 | Consumer xử lý timeout, provider không sẵn sàng và phản hồi trùng |
| 6 | Handler sự kiện idempotent, chịu giao lặp và sai thứ tự |
| 7 | Có schema và migration riêng, không truy cập bảng ngoài module |
| 8 | Không có giao dịch ghi nhiều module |
| 9 | Dựng riêng được từ composition của module |
| 10 | Cấu hình có không gian tên riêng |
| 11 | Không có trạng thái toàn cục dùng chung giữa module |
| 12 | Truyền danh tính và quyền qua token hoặc claims công bố, không gọi nội bộ Access |

## Chứng cứ dùng chung

- **1.** Tất cả file hiện đều chịu `tests/conftest.py:12–13`, nơi nhập server của Bootstrap và fixture từ test quản trị. Chỉ xét phụ thuộc cụ thể của test và fixture nghiệp vụ khi đánh K. Khả năng chạy cô lập thực tế còn phải đo.
- **3.** [module-map.toml](../module-map.toml#L1) có thứ tự, ngoại lệ và danh sách file. Không có danh sách API xuất khẩu. `rg --files src/backend/modules` chỉ tìm thấy một `__init__.py` ở gốc modules, không có gói `api` của từng module. Các đường import cụ thể bên dưới minh họa consumer dùng thẳng file. Endpoint cho client không thay thế hợp đồng giữa hai module Python.
- **7, 9, 10.** `bootstrap/infrastructure/postgres_migrations.py:4–23` dùng một thư mục, khóa và sổ phiên bản chung. `bootstrap/infrastructure/managed_runtime.py:31–36,84–113,135–153` dùng cùng DSN cho Project, Workflow, Onboarding và Verification. Tên biến riêng lẻ theo tính năng chưa đủ tách cấu hình phụ thuộc bắt buộc.
- **8.** `bootstrap/infrastructure/management_runtime.py:35–43` gọi tạo Project, khởi tạo setup và audit bằng cùng biến `db`. Đối chiếu `project/application/management.py:34–40`, `project/infrastructure/management_queries.py:72–77`, `access/infrastructure/management_queries.py:14–15` và `bootstrap/interface/management_router.py:115`. Đây là một giao dịch phối hợp có chủ đích trong monolith. Không đề xuất tách transaction ở 0A.

## Platform

| Số | Chứng cứ và giới hạn |
|---|---|
| 1, 2 | `tests/test_command_args.py:5–31` chỉ dùng Platform trong các import backend riêng của file. Ba file nguồn dùng thư viện chuẩn. Chưa tách conftest gốc để chứng minh chạy độc lập. |
| 3, 9 | `onboarding/domain/activation.py:6` nhập thẳng `platform.command_args`. Có thể dùng các hàm mà không dựng runtime khác tại `platform/command_args.py:10`, `platform/git_branch.py:7`, `platform/git_remote.py:5`. Đánh giá 9 ở mức thư viện. |
| 4–6, 12 | Ba điểm vào trên nhận chuỗi hoặc tham số cục bộ. Không thấy DTO công bố, consumer từ xa, handler sự kiện hay ranh giới danh tính để đánh giá. |
| 7, 8 | Không thấy lưu trữ hoặc giao dịch ghi trong ba file. Chưa có schema để chấm 7. |
| 10, 11 | `platform/command_args.py:7–13` đọc loại hệ điều hành và cho phép truyền tùy chọn. Không thấy cấu hình dịch vụ. Hằng regex dùng để đọc, không có bộ nhớ thay đổi chia sẻ giữa module trong ba file. |

## Policy

| Số | Chứng cứ và giới hạn |
|---|---|
| 1, 2, 3 | `tests/test_rules.py:3–4` lấy VerifyResult qua Verification dù `policy/domain/rules.py:20` lấy trực tiếp trong Policy. `workflow/domain/report.py:8` dùng thẳng domain này. Chưa có bằng chứng chạy test độc lập. |
| 4 | `policy/domain/decision_context.py:8–26` có mã hóa và digest. `policy/domain/task_manifest.py:44–58` có revision và parser Markdown. Chưa thấy cặp serialize/deserialize có phiên bản ở biên công bố. |
| 5, 6, 12 | `policy/domain/rules.py:1–11` xử lý verdict cục bộ. Không thấy consumer gọi dịch vụ, handler nhận sự kiện hay xác thực liên module trong bốn file Policy. |
| 7–9 | Bốn file domain không có ghi DB. Hàm parse và quy tắc thuần có thể dùng trực tiếp, không yêu cầu composition bên ngoài. Chưa có schema riêng để đánh giá. |
| 10, 11 | `policy/domain/rules.py:22–33` có hằng và tập luật. Không thấy biến cấu hình dịch vụ hoặc thao tác thay đổi trạng thái chung. Đánh giá 11 giới hạn ở các luồng sử dụng đã đọc. |

## Access

| Số | Chứng cứ và giới hạn |
|---|---|
| 1–3 | `tests/test_credential_vault.py:12–15,112–135` dùng Project thật, `tests/test_accounts.py:7–9,65` dùng bootstrap. `project/infrastructure/project_registry.py:10` nhập thẳng domain Access. |
| 4, 12 | `access/domain/identity.py:10–18` dùng dataclass gồm UUID và bytes. `access/interface/auth.py:12–25` nhận bearer và gọi callback nội bộ. `project/application/project_routing.py:9,20–22` dùng chính kiểu nội bộ này. Chưa có bằng chứng round-trip JSON. |
| 5, 6 | `access/application/management.py:32–59` có khóa đăng nhập và throttling. Chưa đủ bằng chứng cho provider mất kết nối, giao lặp hoặc thứ tự sự kiện. |
| 7, 8 | `PG/008_management.sql:1–9` và `PG/014_git_credentials.sql:6` gắn dữ liệu với Project. Audit ghi cùng giao dịch đăng ký đã dẫn ở trên. |
| 9, 10 | `bootstrap/infrastructure/accounts.py:9–20` lắp ráp password và SQL. `bootstrap/infrastructure/vault_config.py:4–10` nạp khóa. Chưa có composition Access độc lập. Chưa rõ ranh giới cấu hình toàn bộ Access chỉ từ biến vault. |
| 11 | `access/domain/management.py:8–12` có hằng giới hạn. Chưa có bằng chứng toàn bộ callback, vault và session không dùng chung trạng thái ở mức tiến trình. |

## Project

| Số | Chứng cứ và giới hạn |
|---|---|
| 1–3 | `tests/test_project_registry.py:7–15` cần migration Bootstrap. `project/application/project_routing.py:9` phụ thuộc Access. `workflow/infrastructure/managed_report_storage.py:9–11` truy cập thẳng infrastructure Project. |
| 4–6 | `project/domain/registration.py:8–24` có model Python. `project/application/project_routing.py:20–42` có Protocol và gọi registry qua thread. Chưa có round-trip versioned, ma trận lỗi provider hoặc hợp đồng giao sự kiện. |
| 7, 8 | Thư mục migration Project chứa cả `PG/002_managed_report_requests.sql:1`, `PG/009_setup.sql:1–2`, `PG/019_preflight_runs.sql:1`. Ngoài giao dịch đăng ký, `project/infrastructure/project_budget.py:17–23` ghi trong giao dịch Workflow. |
| 9, 10 | `bootstrap/infrastructure/managed_runtime.py:31–36` dựng registry và chạy migration chung. `bootstrap/interface/server.py:155–157` dùng DSN chung. |
| 11, 12 | `project/application/project_routing.py:28–37` giữ registry theo instance, chưa chứng minh toàn module. `project/infrastructure/project_registry.py:10` nhập ManagedPrincipal và credential_digest từ Access. |

## Verification

| Số | Chứng cứ và giới hạn |
|---|---|
| 1–3 | `tests/test_merge_worker.py:10–20,82–95` dùng registry và API thật. `verification/infrastructure/preflight_queue.py:7` nhập SQL Project. `workflow/application/managed_workflow.py:22` dùng trực tiếp Verifier. |
| 4–6 | `verification/domain/preflight.py:20–44` kiểm replay. `tests/test_merge_worker.py:78–82` có timeout, crash và mất phản hồi. Chưa thấy hợp đồng JSON versioned, đầy đủ lỗi của mọi provider hoặc xử lý sự kiện đảo thứ tự. |
| 7, 8 | `PG/019_preflight_runs.sql:16` có FK tới project_workflows. `verification/infrastructure/preflight_queue.py:91–98,162–168` dùng SQL Project. `verification/infrastructure/merge_queue.py:49–60` kiểm quyền Project và ghi preflight. Chưa có bằng chứng ghi bảng Project trong giao dịch này, cũng chưa đủ kết luận phủ định trên mọi đường ghi. |
| 9, 10 | `bootstrap/infrastructure/managed_runtime.py:115–153` dựng preflight với registry và quyền sở hữu runtime của Workflow. Có biến PREFLIGHT riêng nhưng dùng DSN và cấu hình profile chung. |
| 11, 12 | `verification/infrastructure/actions_oidc.py:35–48` lưu cache theo instance. Chưa xác minh mọi adapter. `bootstrap/interface/project_router.py:80–95` chuyển digest nội bộ, `verification/infrastructure/merge_queue.py:49–60` dựa vào trạng thái Project trong DB. OIDC của Actions chỉ bao phủ một đường vào. |

## Workflow

| Số | Chứng cứ và giới hạn |
|---|---|
| 1–3 | `tests/test_request_registry.py:7–11` dùng `tests/support/workflow.py:48–57` với registry thật và verifier mock. `workflow/application/managed_workflow.py:14–22` dùng Policy, Project và Verification. `bootstrap/infrastructure/managed_runtime.py:15–17` nhập thẳng implementation. |
| 4–6 | `workflow/domain/report.py:34–53,59–65` xử lý replay và review. `tests/test_mp12_acceptance.py:179,212` nhắm restart và disconnect. Chưa có contract JSON có phiên bản, bằng chứng đầy đủ cho lỗi provider và sự kiện đảo thứ tự. |
| 7, 8 | `PG/002_managed_report_requests.sql:13` có FK tới project_workflows. `workflow/infrastructure/managed_report_storage.py:200–202` dùng cùng db để giữ ngân sách Project và ghi managed_report_requests. |
| 9, 10 | `bootstrap/infrastructure/managed_runtime.py:84–95,113` ghép store, execution và portal cùng DSN. `workflow/application/managed_workflow.py:39` cho inject store nhưng chưa là composition riêng. |
| 11, 12 | `tests/test_mp12_acceptance.py:283` kiểm runtime lock, không chứng minh vắng trạng thái global. `bootstrap/interface/project_router.py:63–76` và `workflow/application/managed_workflow.py:18` dùng principal chuyển thành ProjectWorkflow nội bộ. |

## Onboarding

| Số | Chứng cứ và giới hạn |
|---|---|
| 1–3 | `tests/test_portal_activation.py:2–10,28,81` dùng quản trị và credential thật. `onboarding/infrastructure/setup_jobs.py:16,416` phụ thuộc Project và Access. `bootstrap/interface/setup_worker.py:20–22` gọi thẳng application và infrastructure. |
| 4–6 | `onboarding/domain/activation.py:14–18` dùng digest JSON. `onboarding/application/setup_jobs.py:24,43,94` điều phối enqueue, hủy và hoàn tất. Chưa có chứng cứ round-trip versioned, đủ ba dạng lỗi provider hoặc đảo thứ tự giao sự kiện. |
| 7, 8 | `PG/009_setup.sql:1–2` có FK Project. `onboarding/application/automatic_activation.py:69–84` dùng `onboarding/infrastructure/automatic_activation.py:6,20,38` và `project/infrastructure/management_queries.py:24–26` để ghi cả token và hồ sơ kích hoạt. Xem thêm giao dịch đăng ký chung. |
| 9, 10 | `bootstrap/infrastructure/managed_runtime.py:86–113` ghép portal, vault, profiles, queue và DSN. Có worker riêng, chưa có composition module độc lập. |
| 11, 12 | `onboarding/application/portal_activation.py:31` cho truyền storage và factory, chưa xác minh trạng thái chia sẻ toàn tiến trình. `onboarding/infrastructure/portal_activation.py:79` gọi thẳng credential_vault của Access. |

## Ops

| Số | Chứng cứ và giới hạn |
|---|---|
| 1–3 | `tests/test_sqlite_pg_rehearsal.py:12–16` dùng adapter Ops. `tests/test_r13.py:12–17,78` kiểm snapshot Ops nhưng nhập cả Verification. Chưa chạy cô lập. `tests/test_legacy_resources.py:3–6` truy cập trực tiếp infrastructure. |
| 4–6 | `ops/infrastructure/sqlite_snapshot.py:17–41` đọc snapshot đã dừng. `ops/infrastructure/sqlite_pg_rehearsal.py:81–92` có kiểm phiên bản và digest. Chưa thấy contract API JSON, consumer từ xa và handler sự kiện đủ điều kiện để đánh giá. |
| 7, 8 | Chỉ xét công cụ offline. `ops/infrastructure/sqlite_schema.py:10–29` có bộ migration riêng. `ops/infrastructure/sqlite_pg_rehearsal.py:66–111,115–139` tạo schema mirror riêng và phục hồi qua giao dịch riêng. Không thấy Ops ghi bảng runtime. |
| 9, 10 | `ops/infrastructure/sqlite_pg_rehearsal.py:66,115` nhận trực tiếp source, destination, DSN, schema và chạy độc lập ở mức công cụ. Chưa thấy nhu cầu namespace cấu hình dịch vụ. |
| 11, 12 | `ops/infrastructure/sqlite_schema.py:20–29` có danh mục bảng được khởi tạo ở import. Chưa chứng minh không chia sẻ thay đổi. Công cụ offline không có biên principal công bố để đánh giá. |

## Bootstrap

| Số | Chứng cứ và giới hạn |
|---|---|
| 1–3 | `tests/test_config.py:39` cần schema thực. `bootstrap/interface/management_router.py:5–10` nhập Access, Onboarding, Project. `tests/conftest.py:12` nhập trực tiếp server. Mức ghép nối này phù hợp vai trò lắp ráp hiện tại nhưng không đáp ứng chuẩn tách dịch vụ. |
| 4–6 | `bootstrap/interface/project_router.py:14–23,36–45` khai báo Protocol và reconcile, `bootstrap/interface/activation_worker.py:61–84` gọi subprocess. Chưa có chứng cứ cho round-trip JSON versioned, đủ các lỗi consumer hoặc giao sự kiện sai thứ tự. |
| 7, 8 | `bootstrap/infrastructure/postgres_migrations.py:4–23` ghi sổ chung và áp migration mọi chủ. `bootstrap/infrastructure/management_runtime.py:35–43` ghi Project, Onboarding, Access trong cùng giao dịch. |
| 9, 10 | `bootstrap/infrastructure/managed_runtime.py:31–36,84–113` và `bootstrap/interface/server.py:153–171` dựng toàn hệ thống và đọc cấu hình chung. |
| 11, 12 | `bootstrap/interface/server.py:47–52` gọi load_dotenv có thể tác động môi trường toàn tiến trình, chưa xác định có xung đột trạng thái xuyên module. `bootstrap/interface/server.py:23–24` và `bootstrap/interface/project_router.py:9–10` dùng trực tiếp Access. |

## Điều cần xác minh sau 0A

Ưu tiên làm rõ giao dịch đăng ký, ngân sách và cấp token trước khi đề xuất tách dịch vụ. Cần kiểm tra cô lập thật ở Bước 7. Các mục 4–6 và 8–12 cần bằng chứng bổ sung theo backlog. Không suy từ số dấu K để kết luận module nào phải thành dịch vụ, nhất là thư viện, công cụ offline và composition root. Chưa quyết định `kind` cho bất kỳ module nào.
