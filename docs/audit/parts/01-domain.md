# 01 — Bản đồ miền nghiệp vụ Supervisor

Baseline `agent/supervisor` tại `27052d34e58e79810eab335702d20475538f46ad`, theo [00-recon.md](00-recon.md). Phạm vi gồm các capability có caller trong Python Supervisor và schema/config liên quan. UI được xem thông qua HTTP entry point. Các kết luận dưới đây dựa trên đọc tĩnh.

## Tóm tắt

- Hai đường xử lý cùng tồn tại. Legacy MCP v1/v2 ghi SQLite theo phạm vi cấu hình. Managed MCP định tuyến theo principal, project/workflow và ghi PostgreSQL.
- Portal quản lý project, workflow, account và credential, điều phối tám bước onboarding với bằng chứng theo revision.
- Managed report quản lý request, claim, round, verdict và replay. Legacy và managed dùng chung hàm quyết định nhưng có cơ chế STOP và task evidence khác nhau.
- Cùng Verifier phục vụ onboarding, report và preflight với điều kiện chứng minh khác nhau. Managed coverage thêm manifest, lineage và profile.
- Runtime reviewer, proof trong onboarding và GitHub PR review là ba khái niệm có ngữ cảnh và quyền khác nhau.
- Các ranh giới đề xuất bên dưới là giả thuyết về nghiệp vụ. Hai tuyến lưu trữ và entry point hiện có là quan sát, còn topology và phân quyền sở hữu vận hành cần xác minh riêng.

## Phát hiện

| ID | Loại | Mô tả | File:dòng | Tự tin |
|---|---|---|---|---|
| DOM-001 | [SỰ THẬT] | MCP v1 có lối vào legacy. Tool report v2 chọn tuyến managed theo principal, tuyến còn lại dùng legacy engine. Status, preflight, GitHub review và onboarding proof có tool riêng. | `src/server.py:93,133,150,159,176,191,200` | Cao |
| DOM-002 | [SỰ THẬT] | Managed principal mang role, project ID và token digest. Project router xác minh role và tìm lại grant theo token còn hiệu lực, project và workflow tại thời điểm gọi. | `src/auth.py:14`, `src/project_routing.py:63–81`, `src/project_registry.py:81–98` | Cao |
| DOM-003 | [SỰ THẬT] | Management HTTP có route riêng cho quản trị. POST project ghi project, workflow và khởi tạo setup trong giao dịch. Registry có một phương thức ghi project/workflow riêng. Đây là hai vị trí triển khai thao tác ghi, chưa có bằng chứng chúng được sử dụng giống nhau. | `src/management.py:81,450–482`, `src/project_registry.py:51–62` | Cao |
| DOM-004 | [SỰ THẬT] | Project có key, ID, tên, mô tả và Git binding. Role của phiên quản trị portal và role agent/reviewer của managed token có các entry point kiểm tra riêng. Git credential vault quản lý bí mật theo project và phiên bản. | `src/project_registry.py:16–29`, `src/management.py:81,463–482`, `src/auth.py:14`, `src/credential_vault.py:65,114,156,173,189,206` | Cao |
| DOM-005 | [SỰ THẬT] | Setup khởi tạo tám bước theo thứ tự. Thay đổi cấu hình làm mất hiệu lực bằng chứng phụ thuộc theo revision. Job queue chỉ nhận 2, 3, 4 và 6, kiểm prerequisite và giới hạn một job active trên project. | `src/setup_state.py:2–27`, `src/setup_jobs.py:68–91`, `src/postgres_migrations/011_setup_jobs.sql:3–9` | Cao |
| DOM-006 | [SỰ THẬT] | Activation yêu cầu bảy bước đầu đã đạt, credential agent/reviewer hợp lệ, workflow không STOP và bằng chứng bước 6 khớp cấu hình agent. Schema portal activation lưu một hàng theo project, gắn workflow bằng khoá ngoại ghép. | `src/portal_activation.py:266–282,360–380`, `src/postgres_migrations/018_portal_activation.sql:1–9` | Cao |
| DOM-007 | [SỰ THẬT] | Catalog phân biệt phiên bản công cụ và cấu hình service. Setup worker dùng installer ở bước 4, còn bước 6 dùng verifier trên cấu hình agent đã chọn. | `src/environment_catalog.py:41–59,171`, `src/setup_jobs.py:419–440`, `src/portal_activation.py:47–87` | Cao |
| DOM-008 | [SỰ THẬT] | Legacy engine sở hữu đường dẫn STOP theo tệp, xử lý round theo SQLite và có workflow mặc định. Managed giữ counter phiên và round trên PostgreSQL trong phạm vi workflow. Baseline kiến trúc quy định mỗi thao tác ghi vào một authority. | `src/engine.py:50–60,153`, `src/migrations/001_r1.sql:6–38,51–52`, `src/postgres_migrations/016_managed_limits.sql:4–8`, `ARCHITECTURE_BASELINE.md:65` | Cao |
| DOM-009 | [SỰ THẬT] | Managed report nhận SHA đầy đủ và cặp task ID/revision hoặc không có cả hai. Task chạy đã được theo dõi và dùng shield trước register/claim. Request dùng project/workflow/request ID và fingerprint để phân biệt replay với xung đột. | `src/managed_workflow.py:124–168`, `src/managed_report_storage.py:67–87` | Cao |
| DOM-010 | [SỰ THẬT] | Managed claim khóa workflow, kiểm STOP và request đang chạy trước khi cấp round. Policy chung đánh giá giới hạn round sau claim. Khi ghi tiếp, fence và STOP generation là một phần kiểm tra quyền sở hữu. Report status đọc request và STOP trong phạm vi project/workflow. | `src/managed_report_storage.py:121–155,228–248,303`, `src/managed_workflow.py:193–220,303–308`, `src/rules.py:146–225` | Cao |
| DOM-011 | [SỰ THẬT] | Rule engine dùng thứ tự ưu tiên gồm STOP, blocker do agent báo, giới hạn round, build/test lỗi hoặc lặp chữ ký lỗi, task kế tiếp, rồi hoàn tất. STOP legacy lấy từ tệp, STOP managed lấy từ workflow PostgreSQL. Câu hướng dẫn STOP trong policy chung nhắc tệp. | `src/rules.py:146–225`, `src/engine.py:50–51`, `src/management.py:428–431` | Cao |
| DOM-012 | [SỰ THẬT] | Checklist Markdown cung cấp task kế tiếp theo dòng văn bản. Managed task manifest bổ sung task ID ổn định, revision, tiêu chí và digest. Nhánh hoàn tất managed so bằng chứng theo manifest, SHA, lineage và profile. | `src/rules.py:107–127`, `src/task_manifest.py:21–58`, `src/managed_workflow.py:224–254` | Cao |
| DOM-013 | [SỰ THẬT] | Verifier trả kết quả có status, phase, SHA đã resolve, exit/timeout và chẩn đoán. Fingerprint dùng cấu hình coverage, policy và tool path. Managed coverage dùng phiên bản key riêng, còn preflight dùng định dạng fingerprint lưu sẵn. | `src/verifier.py:55–88,232–248`, `src/preflight.py:62,126–134`, `src/managed_workflow.py:224–237` | Cao |
| DOM-014 | [SỰ THẬT] | Preflight dùng profile của workflow để chạy SHA với branch/prefix được chấp nhận. Để dùng cho GitHub review, bằng chứng phải còn phù hợp với task/manifest, profile, branch và SHA đã resolve, đồng thời có test pass. Queue mang project/workflow/request/branch/SHA/profile/fence. | `src/preflight.py:34–88`, `src/preflight_queue.py:13` | Cao |
| DOM-015 | [SỰ THẬT] | Runtime review đưa advisory vào hard verdict trong tập action được phép. Context trói canonical SHA cùng dữ kiện verifier và manifest, envelope thêm project/workflow và thời hạn. Facts review và quota được ghi trong giao dịch, ngân sách tính theo project và ngày UTC. | `src/managed_workflow.py:257–285`, `src/decision_context.py:9–22`, `src/rules.py:68–89`, `src/managed_report_storage.py:228–249,272–300`, `src/project_budget.py:17–23` | Cao |
| DOM-016 | [SỰ THẬT] | Các tool pending/submit dành cho reviewer có thể phục vụ hai đường. Portal xử lý proof của onboarding qua activation, workflow xử lý review runtime. Proof, submission và advisory vì thế cần xem theo quyết định nguồn. | `src/project_routing.py:114–137`, `src/portal_activation.py:284–357`, `src/managed_workflow.py:310–316` | Cao |
| DOM-017 | [SỰ THẬT] | GitHub review đọc head/base và branch từ provider, ghép với preflight hiện hành, rồi kiểm lại revision trước kết quả. Router kiểm lại scope và evidence/profile/config sau lời gọi. Đây là luồng đánh giá một revision PR dựa trên bằng chứng immutable. | `src/github_review.py:31,98–144`, `src/project_routing.py:95–111` | Cao |
| DOM-018 | [SỰ THẬT] | Capability vận hành xuất hiện qua CLI quản trị storage, lối lập/import plan legacy và công cụ rehearsal SQLite/PostgreSQL. Quyết định baseline vẫn dành cutover cho phê duyệt riêng. | `src/storage_admin.py:253`, `src/legacy_migration.py:142,226`, `src/sqlite_pg_rehearsal.py:66,115`, `ARCHITECTURE_BASELINE.md:65` | Cao |
| DOM-019 | [NHẬN ĐỊNH] | Onboarding và runtime workflow có hai vòng đời độc lập về mục tiêu và bằng chứng. Activation là điểm nối rõ nhất vì runtime lấy execution profile sau khi onboarding đã tạo cấu hình và proof. | `src/setup_state.py:2–27`, `src/portal_activation.py:266–282,360–380`, `src/managed_workflow.py:150–168` | Cao |
| DOM-020 | [NHẬN ĐỊNH] | Ranh giới đề xuất cho kiểm chứng source là giao diện nhận cấu hình và revision rồi trả bằng chứng. Lý do giữ ba nghĩa của bằng chứng bên caller là điều kiện để dùng kết quả khác nhau giữa setup, report và preflight. | `src/portal_activation.py:73–87`, `src/managed_workflow.py:224–254`, `src/preflight.py:52–70` | Cao |
| DOM-021 | [NHẬN ĐỊNH] | Việc legacy và managed dùng chung policy có thể giữ hội tụ về ưu tiên verdict. Quyền lưu, hình thức STOP và coverage vẫn cần được mô tả theo từng tuyến để tránh hiểu nhầm tính tương đương của hai mô hình. | `src/engine.py:50–60,304`, `src/managed_workflow.py:193–254`, `src/rules.py:146–225`, `ARCHITECTURE_BASELINE.md:65` | Cao |

### Capability và caller

| Capability | Caller trực tiếp quan sát được | Kết quả/đối tượng nghiệp vụ | Tuyến |
|---|---|---|---|
| Quản trị account và grant | Management HTTP, first-admin CLI | Account, phiên quản trị, role, credential | Portal/managed |
| Đăng ký project và Git binding | POST management project, phương thức registry | Project, workflow, branch và remote | Managed |
| Git connection và discovery | Setup worker bước 2 và 3 | Quan sát repo và kết quả setup | Managed |
| Provisioning environment | Setup worker bước 4, catalog installer | Tool release, service, bằng chứng cấu hình | Managed |
| Onboarding và kích hoạt | Management HTTP, setup bước 6, agent/reviewer proof | Cấu hình, proof và trạng thái activation | Managed |
| Report và điều phối round | MCP v1/v2, đường report managed theo principal | Request, round, verdict, replay, STOP | Legacy và managed |
| Xác minh source và coverage | Legacy engine, managed report, setup và preflight | Verifier result, task evidence, lineage, profile | Legacy và managed |
| Preflight branch | MCP managed preflight | Request theo branch, SHA và profile | Managed |
| Reviewer advisory | Provider legacy, runtime MCP review và queue managed | Context, decision ID, submission ID, advisory, budget | Legacy và managed |
| Đánh giá GitHub PR | MCP managed và GitHub provider | Review gắn head/base và bằng chứng preflight | Managed |
| Quản trị storage và rehearsal | CLI storage/import/rehearsal | Backup/restore và kế hoạch chuyển trạng thái | Vận hành |

### Entity, value object và tập giá trị hữu hạn

| Khái niệm | Phân loại đề xuất | Ràng buộc quan sát được | File:dòng |
|---|---|---|---|
| Project | Entity | ID và key ổn định, giữ repo và branch đăng ký | `src/project_registry.py:16–23` |
| Workflow | Entity | Phạm vi managed là project ID + workflow ID, quản lý STOP, giới hạn và round | `src/project_registry.py:69,94`, `src/managed_report_storage.py:121–155` |
| Setup step và setup job | Entity | Bước thuộc project, job có danh tính riêng và revision/evidence | `src/setup_state.py:5–27`, `src/setup_jobs.py:68–91` |
| Report request và round | Entity | Request dùng phạm vi workflow và request ID, round được cấp tại claim | `src/managed_report_storage.py:67–87,121–155` |
| Một lần review được yêu cầu | Entity | Quyết định có danh tính, thời hạn và context digest, submission có danh tính để replay | `src/managed_report_storage.py:228–249,272–300` |
| Git binding và Git revision | Value object ứng viên | Repo/branch đăng ký và head/base khi đọc PR mang nghĩa riêng | `src/project_registry.py:16–29`, `src/github_review.py:31` |
| Task selection và task evidence | Value object | Selection có task ID và manifest revision, evidence thêm task revision, commit, profile và digest | `src/task_manifest.py:29–45` |
| Kết quả verifier | Value object | Kết quả một lần chạy gồm trạng thái, phase, chẩn đoán và commit đã resolve | `src/verifier.py:55–88` |
| Decision context | Value object | Tập dữ kiện được gắn digest cho reviewer, chứa canonical SHA và nguồn hard rule | `src/decision_context.py:9–22`, `src/managed_workflow.py:257–269` |
| Managed principal | Giá trị xác thực | Role, project và token digest, grant xác minh lại qua registry | `src/auth.py:14`, `src/project_routing.py:63–81` |
| Setup step state | Enum ứng viên | `locked`, `pending`, `running`, `passed`, `failed` | `src/postgres_migrations/011_setup_jobs.sql:2` |
| Setup job state | Enum ứng viên | `queued`, `running`, `passed`, `failed` | `src/postgres_migrations/011_setup_jobs.sql:5` |
| Managed report state | Enum ứng viên | `queued`, `running`, `finalized`, `interrupted` | `src/postgres_migrations/002_managed_report_requests.sql:6,14–15` |
| Principal role | Tập kiểu Literal đang dùng | `agent`, `reviewer` | `src/auth.py:15` |

### Ngôn ngữ cần phân biệt

| Thuật ngữ hiện thấy | Nghĩa cần gọi rõ khi đặc tả |
|---|---|
| Task | Mục checklist trong `TASKS.md`, task được duyệt trong manifest, lựa chọn task trong request, bằng chứng task hoàn thành |
| Workflow | Workflow legacy từ cấu hình/SQLite, workflow managed được cấp quyền theo project, cấu hình workflow ở bước onboarding |
| Verification | Xác minh profile agent khi onboarding, verify revision để quyết định round, preflight revision một branch trước khi review |
| Review | Proof do reviewer gửi khi onboarding, advisory cho hard verdict của runtime, đánh giá revision PR |
| STOP | Quy tắc dừng chung, nguồn cụ thể là tệp legacy hoặc trạng thái workflow managed |
| Profile | Cấu hình runtime, key coverage legacy, fingerprint preflight, key coverage managed có phiên bản |
| Branch | Branch đã đăng ký, branch được preflight theo prefix, branch hiện tại của PR |

### Bounded contexts ứng viên

| Ngữ cảnh đề xuất | Trách nhiệm và đầu mối hiện có | Ranh giới cần giữ hoặc xác minh | Tự tin |
|---|---|---|
| Danh tính, quyền và secret | `accounts`, `auth`, `credential_vault`, bước kiểm grant registry | Chủ thể portal và principal tích hợp là hai kiểu. Cấp quyền gắn project/workflow, lưu mật khẩu và secret dùng đường riêng. | Cao |
| Đăng ký và onboarding project | `management` handlers, `project_registry`, `setup_state`, `setup_jobs`, `portal_activation`, catalog | Duy trì Git binding, cấu hình và tiến độ qua các bước. Công bố execution profile khi đạt activation. | Cao |
| Điều phối thực thi workflow | `managed_workflow`, `managed_report_storage`, `rules`, budget và runtime review liên quan | Chủ quản request, claim, round, STOP, verdict, replay. Advisory dùng context bất biến và quyền đã cấp. | Cao |
| Xác minh source và evidence | `verifier`, `task_manifest`, `preflight`, `preflight_queue` | Cấp dữ kiện cho caller. Điều kiện công nhận evidence và sử dụng cho verdict tùy vòng đời; cần chốt riêng owner nghiệp vụ của manifest. | Trung bình |
| Tích hợp review thay đổi Git | `github_review` và route tương ứng | Chuyển PR hiện hành thành định danh immutable và yêu cầu evidence khớp trước khi trả kết quả. Chưa xác định đây là miền độc lập hay adapter của kiểm chứng. | Trung bình |
| Tương thích workflow legacy | `engine`, `storage`, migration SQLite, legacy provider | Ranh giới tương thích theo authority và hợp đồng MCP; có thể áp dụng chung các rule không phụ thuộc adapter. | Cao cho ranh giới authority |
| Vận hành dữ liệu | `storage_admin`, `legacy_migration`, `sqlite_pg_rehearsal` | Capability hỗ trợ, phép diễn tập riêng với thay đổi authority sản xuất. | Cao |

Các tên trên mô tả trách nhiệm nghiệp vụ. Chưa có dữ liệu về ownership giữa các đội, nhịp thay đổi, SLA hay nhu cầu scale độc lập để suy ra cách triển khai.

## Số liệu

| Chỉ tiêu đọc tĩnh | Số lượng | Cách đếm |
|---|---:|---|
| Tuyến ghi workflow hiện diện | 2 | SQLite legacy, PostgreSQL managed. `ARCHITECTURE_BASELINE.md:65` |
| Bước onboarding | 8 | Danh sách bước trong `src/setup_state.py:2–3` |
| Bước do setup job queue nhận | 4 | Các nhánh 2, 3, 4 và 6 trong `src/setup_jobs.py:68–91,419–440` |
| Mục đích xác minh có caller được đối chiếu | 3 | Onboarding, report/coverage, preflight. DOM-012–014, DOM-020 |
| Nghĩa review ở đường managed đã đối chiếu | 3 | Onboarding proof, runtime advisory, đánh giá GitHub PR. DOM-015–017 |
| Phát hiện | 21 | 18 sự thật quan sát tĩnh và 3 nhận định |

## Lệnh đã chạy + output quan trọng

| Lệnh đọc | Output hoặc ý nghĩa |
|---|---|
| `Get-Content -LiteralPath docs/audit/parts/00-recon.md` và `Get-Content -LiteralPath AGENTS.md` | Lấy baseline và quy định phạm vi. |
| `rg -n 'def |class |route' src/server.py src/project_routing.py src/management.py src/project_registry.py` và đọc đoạn có số dòng bằng `Get-Content` | Lần từ MCP/HTTP entry point đến routing, role và thao tác quản lý project. |
| `rg -n 'def |phase|profile|stop_active' src/managed_workflow.py src/managed_report_storage.py src/rules.py src/verifier.py src/preflight.py src/task_manifest.py` và đọc đoạn tương ứng | Định vị task shield, claim, fencing, thứ tự hard rules, fingerprint và callers của evidence. |
| `rg -n 'def |class |step' src/setup_state.py src/setup_jobs.py src/portal_activation.py src/environment_catalog.py` và đọc migrations liên quan | Xác định tám bước, bốn bước được queue nhận, activation constraints và scope. |
| `rg -n 'SQLite|PostgreSQL|authority' ARCHITECTURE_BASELINE.md` | Dòng 65 xác nhận phân chia authority và yêu cầu cutover riêng. |
| `rg -n 'def |utc|UTC' src/project_budget.py` | Dòng 21–23 ghi khóa ngân sách theo project và ngày UTC. |

## Điều KHÔNG XÁC ĐỊNH

- Trạng thái chạy thực tế của từng tuyến, tỷ lệ sử dụng public tool và caller ngoài checkout.
- Ý định sản phẩm về nhiều activated workflow trên cùng project. Schema hiện phản ánh một cấu hình portal activation trên mỗi project.
- Ai sở hữu ngôn ngữ, chính sách và SLA giữa các context, đặc biệt manifest, STOP và GitHub PR review.
- Hành vi trong cạnh tranh, khi mất kết nối hoặc khi đổi verifier profile. Báo cáo trỏ đến cơ chế source và các điều kiện đọc được.
- Kết quả vận hành của Git, systemd, PostgreSQL hoặc bất kỳ mục test/build nào trong lượt audit.

Thời lượng đọc và tổng hợp ước tính khoảng 5–10 phút. Giới hạn gồm snapshot cục bộ và xác minh theo lời gọi tĩnh.
