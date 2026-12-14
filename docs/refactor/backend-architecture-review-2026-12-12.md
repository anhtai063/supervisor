# Rà soát kiến trúc backend ngày 12/12/2026

## Tổng hợp toàn bộ backend

| Phạm vi | Kết quả sau các lượt refactor |
| --- | --- |
| Platform và Policy | Platform giữ tiện ích Git và lệnh chung. Quy tắc Policy dùng các kiểu dữ liệu nội bộ và thư viện chuẩn. |
| Access và Project | Access quyết định quyền theo thao tác nghiệp vụ. Project sở hữu việc cấp và thu hồi token. Interface định dạng phản hồi audit. PostgreSQL được migrate tại Bootstrap, với đường dẫn tài nguyên và ledger hiện hành. |
| Verification và Workflow | Verification sở hữu hợp đồng thực thi và dữ liệu đầu vào Preflight. Workflow xây dựng kết quả nghiệp vụ, biên MCP mã hóa phản hồi. Fingerprint và digest giữ cách mã hóa theo hợp đồng hiện hành. |
| Onboarding và Bootstrap | Onboarding Application điều phối setup, hủy job, invalidation và audit. Bootstrap cung cấp Verifier, đường dẫn reviewer và ngữ cảnh dò công cụ. |
| SQL liên module | Quyết định trong [DECISIONS.md](../../src/backend/DECISIONS.md#project-sql-ownership) giới hạn sáu câu SQL nguyên tử. Caller chịu trách nhiệm câu lệnh và transaction. Project sở hữu các biểu thức truy cập bảng Project. |
| Legacy và launcher | Kiểm tra tĩnh chỉ thấy SQLite trong Ops phục vụ công cụ offline. Các đường tương thích còn duy trì và điều kiện gỡ được ghi tại [shims.md](shims.md). |

Các mục bên dưới lưu lịch sử phát hiện. Kết quả kiểm tra cuối lượt nằm ở cuối báo cáo.

Phạm vi gồm toàn bộ `src/backend`. Báo cáo ghi các phát hiện chưa có trong lần rà soát trước và đối chiếu ba phần vừa refactor. Kiểm tra bằng cách đọc mã, truy vết nơi gọi và đối chiếu với HEAD khi cần. Không chạy test.

## Phát hiện mới

1. **Shim `setup_jobs` không giữ chữ ký gọi một lượt.** [Launcher](../../src/backend/setup_jobs.py#L10) trỏ thẳng sang module Onboarding, trong khi [`run_one`](../../src/backend/modules/onboarding/infrastructure/setup_jobs.py#L498) đã thêm hai tham số bắt buộc `verifier_factory` và `process_env` so với HEAD. Cách gọi cũ nhận `TypeError`. [Tài liệu shim](shims.md#L8) vẫn liệt kê đường import tương thích. Nếu tiếp tục hỗ trợ cách gọi cũ, ghép hai dependency tại launcher hoặc Bootstrap.
2. **Các truy vấn nguyên khối vẫn vượt ranh giới sở hữu bảng.** [Setup Jobs](../../src/backend/modules/onboarding/infrastructure/setup_jobs.py#L393), [Workflow](../../src/backend/modules/workflow/infrastructure/managed_report_storage.py#L175) và [Preflight](../../src/backend/modules/verification/infrastructure/preflight_queue.py#L117) tự thực thi SQL đọc bảng Project qua các đoạn SQL dùng chung. Tập trung hằng SQL đã giảm lặp nhưng vẫn còn vi phạm quy tắc sở hữu dữ liệu trong [AGENTS.md](../../AGENTS.md#L36). Cần thống nhất nơi sở hữu toàn bộ câu truy vấn với các module liên quan. Giữ nguyên câu SQL nguyên khối, transaction và thứ tự khóa.
3. **Project Application điều phối nghiệp vụ của các tầng trên.** [ProjectRouter](../../src/backend/modules/project/application/project_routing.py#L42) quản lý vòng đời preflight, điều phối tra cứu GitHub và trộn runtime advisory với onboarding proof qua JSON. Bootstrap truyền các dependency vào nên chiều import vẫn hợp lệ. Nên giữ phân giải phạm vi project trong Project, đưa điều phối liên module lên use case phù hợp và mã hóa JSON về interface.
4. **ProjectRegistry chạy migration cho toàn hệ thống.** [`ProjectRegistry.migrate`](../../src/backend/modules/project/infrastructure/project_registry.py#L19) chạy cả migration của Access, Workflow, Onboarding và Verification. [Bootstrap](../../src/backend/modules/bootstrap/infrastructure/managed_runtime.py#L26) gọi phương thức này khi dựng runtime. Có thể tách bộ chạy migration cấp hệ thống khỏi registry. Giữ nguyên ledger, đường dẫn tài nguyên, thứ tự phiên bản và cơ chế khóa.
5. **Một số handler Management đi thẳng vào SQL.** [Access Interface](../../src/backend/modules/access/interface/account_management.py#L20) kiểm tra tài khoản đầu tiên qua SQL, bên cạnh kiểm tra trong [Access Application](../../src/backend/modules/access/application/account_management.py#L61). [Project Interface](../../src/backend/modules/project/interface/management.py#L9) cũng gọi trực tiếp truy vấn đọc. Đưa quyết định và use case đọc về Application, giữ nguyên mã HTTP, thứ tự kiểm tra và transaction hiện tại.
6. **Đường import tương thích chưa được ghi nhận đầy đủ.** Một số caller test vẫn lấy kiểu Domain qua [Project Registry](../../src/backend/modules/project/infrastructure/project_registry.py#L12) hoặc [Access Infrastructure](../../src/backend/modules/access/infrastructure/accounts.py#L9). Nếu đây là đường tương thích tạm thời, chuyển caller về đường chuẩn và ghi điều kiện gỡ trong [shims.md](shims.md).

Không phát hiện thêm route MCP v1 hoặc backend runtime mở SQLite. Các chỗ dùng `sqlite3` tìm thấy thuộc Ops phục vụ migration và khôi phục offline theo [quyết định Managed-only](../../src/backend/DECISIONS.md#L192). Chưa xác minh hành vi khi chạy ứng dụng. Chỉ tạo báo cáo, không sửa mã nguồn.

## Nhật ký điều phối

**Cập nhật sau rà soát.** Điểm 2 đã có quyết định sở hữu trong [DECISIONS.md](../../src/backend/DECISIONS.md). Với sáu câu SQL được liệt kê, module gọi sở hữu thao tác và transaction. Project sở hữu các đoạn SQL đọc hoặc khóa dữ liệu Project. Các vị trí nguồn phía trên ghi lại thời điểm phát hiện.

- Explorer lõi đọc Platform, Policy, Access và Project. Ghi nhận các điểm về điều phối, migration, handler và đường import.
- Explorer runtime đọc Workflow, Verification và Ops. Đối chiếu lịch sử SQLite và truy vấn runtime. Các vấn đề vận hành ngoài phạm vi kiến trúc không đưa vào danh sách.
- Explorer ngoài đọc Onboarding, Bootstrap và launcher. Ghi nhận chữ ký shim và ranh giới SQL.
- Agent chính đối chiếu các vị trí nguồn, xác nhận chữ ký `run_one` với HEAD và truy vết các đoạn SQL dùng chung trước khi ghi báo cáo.

## Rà soát bổ sung ngày 13/12/2026

1. **Workflow Application trả phản hồi MCP dưới dạng chuỗi JSON.** `list_pending_decisions` mã hóa danh sách advisory. Khi portal bật, router giải mã chuỗi này, nối thêm onboarding proof rồi mã hóa lại. Có thể trả danh sách từ Application và mã hóa tại biên MCP. Phần JSON dùng tính fingerprint hoặc digest có hợp đồng riêng và nằm ngoài phát hiện này. [Workflow](../../src/backend/modules/workflow/application/managed_workflow.py#L331) · [Router](../../src/backend/modules/bootstrap/interface/project_router.py#L99)
2. **Adapter lưu trữ Onboarding biết cấu trúc thư mục của reviewer.** `PortalStorage.reviewer_directory` lần ngược bốn cấp từ file nguồn để tìm gói `mcp_tool/reviewer`. Khi đổi bố cục đóng gói reviewer, adapter PostgreSQL cũng phải đổi dù nghiệp vụ lưu trữ vẫn như cũ. Bootstrap có thể cung cấp đường dẫn tài nguyên cho phần dựng phản hồi. [PortalStorage](../../src/backend/modules/onboarding/infrastructure/portal_activation.py#L85) · [Nơi dùng](../../src/backend/modules/onboarding/interface/portal_status.py#L13)

Quét tĩnh toàn bộ backend chưa phát hiện thêm đường chạy MCP v1 hoặc SQLite trực tuyến. Không chạy test.

**Nhật ký điều phối.** Ba Explorer được giao các nhóm module lõi, runtime và Bootstrap/Onboarding ở chế độ chỉ đọc. Explorer Bootstrap/Onboarding dừng do hạn mức. Hai Explorer còn lại chưa có kết quả xác nhận trong phiên tiếp tục. Agent chính trực tiếp rà soát các tham chiếu dưới `src/backend`, đối chiếu hai chuỗi gọi trên và cập nhật duy nhất file báo cáo.

## Rà soát ngày 13/12 sau khi sửa phản hồi advisory và đường dẫn reviewer

1. **Access Domain phụ thuộc vào địa chỉ và phương thức HTTP.** Router truyền trực tiếp `request.method` và tên route cho `role_allows`. Quyền viewer phụ thuộc vào các chuỗi như `git-credentials`, `logout` và `password`, nên khi đổi route phải đối chiếu cả chính sách Domain. Interface có thể ánh xạ yêu cầu sang thao tác nghiệp vụ để Domain quyết định quyền. Phát hiện này liên quan đến cách biểu diễn chính sách, chưa ghi nhận trường hợp cấp sai quyền. [Domain](../../src/backend/modules/access/domain/management.py#L31) · [Router](../../src/backend/modules/bootstrap/interface/management_router.py#L88)
2. **Hợp đồng thực thi của Verification dùng tên nội bộ của Application.** Phương thức `run` khai báo trả về `_Run`, còn adapter tiến trình import trực tiếp kiểu này cùng `_TAIL_BYTES` và `_diagnostic`. Hai tầng cùng dùng giới hạn byte khi đánh giá và cắt đầu ra. Nếu tách hợp đồng công khai, cần giữ cùng một ngưỡng cho cả hai nơi. Đây là phụ thuộc giữa hai tầng bên trong Verification. [Hợp đồng](../../src/backend/modules/verification/application/verifier.py#L55) · [Adapter](../../src/backend/modules/verification/infrastructure/verifier_execution.py#L13)
3. **Interface của Onboarding điều phối một phần thao tác vô hiệu hóa bước setup.** Handler gọi `setup_state.invalidate` trước khi chuyển sang Application để hủy job đang chờ và ghi audit. Thứ tự nghiệp vụ hiện phải đọc ở hai tầng. Có thể gom chuỗi thao tác vào Application với cùng kết nối và giữ phạm vi lỗi hiện được ánh xạ sang HTTP 409. [Handler](../../src/backend/modules/onboarding/interface/management.py#L58) · [Application](../../src/backend/modules/onboarding/application/management.py#L40)

Qua rà soát tĩnh chưa phát hiện thêm code legacy đang chạy. Các import `sqlite3` tìm được nằm trong Ops phục vụ công cụ offline. Không chạy test.

**Nhật ký điều phối.** Ba Explorer rà soát lần lượt Platform/Policy/Access/Project, Verification/Workflow/Ops và Bootstrap/Onboarding/các launcher. Mỗi nhóm ghi nhận một điểm. Agent chính đối chiếu từng định nghĩa với nơi gọi và cập nhật báo cáo.

## Trạng thái sau lượt refactor tổng thể

Cả ba điểm trên đã được xử lý trong mã nguồn. Bootstrap ánh xạ route sang thao tác phân quyền. Verification dùng hợp đồng thực thi công khai tại `verification/application/execution.py`. Onboarding Application điều phối invalidation, hủy job và audit trên cùng kết nối.

Các nơi gọi liên quan cũng đã được chuyển cùng lượt. Project quản lý thao tác cấp và thu hồi token Project. Router MCP mã hóa các phản hồi Workflow, còn Workflow giữ cách mã hóa dùng tính fingerprint và digest. Kết quả kiểm tra ở đây chỉ bao gồm đối chiếu mã nguồn, cú pháp và module map. Chưa chạy test.

**Nhật ký điều phối.** Ba implementer phụ trách Access/Project, Verification và Onboarding. Agent chính xử lý biên MCP của Workflow, tích hợp module map và đối chiếu các nơi gọi.

## Kết quả lượt rà soát và xử lý toàn bộ `src/backend`

- Chuyển quy tắc HTTPS Git remote dùng chung từ Onboarding sang Platform. Project và setup worker gọi cùng triển khai. Cập nhật module map và chuyển nơi gọi kiểm tra đăng ký về Project Domain.
- Tách việc tạo bản ghi Project khỏi điều phối đăng ký. Bootstrap gọi lần lượt tạo Project và workflow, khởi tạo setup, rồi ghi audit trên cùng kết nối. Đường đăng ký qua Registry giữ trách nhiệm riêng.
- Bootstrap cung cấp thư mục `src` cho quá trình dò công cụ. Adapter Onboarding nhận thư mục làm việc qua tham số.
- Verification khai báo hợp đồng `PreflightExecution` cho verifier và manifest. Bootstrap truyền loại lỗi cơ sở dữ liệu vào Preflight, giữ nguyên việc bắt `psycopg.Error` ở runtime.
- Application giữ UUID và timestamp ở kiểu gốc khi đọc tài khoản và Git credential. Interface định dạng các trường đó khi trả HTTP. Luồng đọc Git credential đi qua Access Application.

Đối chiếu tĩnh cho thấy 80 file Python backend khớp module map. Script phân tích cú pháp backend và tests thành công, đồng thời rà các import tuyệt đối dạng `from modules...` ở mọi scope. `git diff --check` đạt. Reviewer độc lập xác nhận đường đăng ký, kiểm tra STOP và token, transaction và thứ tự khóa trong phần sửa. Chưa chạy suite hoặc cổng kiến trúc nên kết luận giới hạn ở mã nguồn đã kiểm tra.

**Nhật ký điều phối.** Implementer lõi phụ trách Platform, Policy, Access và Project. Implementer runtime phụ trách Verification, Workflow và Ops. Implementer ngoài phụ trách Onboarding, Bootstrap và launcher. Reviewer độc lập chỉ đọc, xác nhận lại các thay đổi sau khi sửa import tại entry point. Agent chính tích hợp module map, kiểm tra cú pháp, chiều import và diff, đồng thời cập nhật báo cáo chung này.

## Kết quả chạy cổng kiến trúc và full suite

| Lệnh | Kết quả |
| --- | --- |
| `python -m pytest -q tests/test_architecture.py` | 3 passed. Full suite chạy lại cũng bao gồm cổng này. |
| `python -m pytest -q` trong sandbox | 241 passed, 360 skipped, 24 failed, 42 errors. Git for Windows bị chặn khi tạo tiến trình con. |
| `python -m pytest -q --tb=short` ngoài sandbox | 569 errors khi pytest chuẩn bị fixture. Thư mục tạm mặc định bị lỗi quyền. |
| Chạy ngoài sandbox với `--basetemp` riêng | 257 passed, 360 skipped, 8 failed, 42 errors. Phân loại được lỗi mock migration và nhóm lỗi cấu hình Git. |
| `python -m pytest -q --tb=short -p no:cacheprovider --basetemp <thư-mục-tạm-riêng>` ngoài sandbox, với các biến `GIT_CONFIG_COUNT/KEY_n/VALUE_n` được gỡ riêng cho tiến trình | **304 passed, 363 skipped, 0 failed, 0 errors** trong 203,13 giây. |

Đã sửa một regression của fixture tại [test_isolated_executor.py](../../tests/test_isolated_executor.py). Test cấu hình cgroup từng giả lập `ProjectRegistry.migrate()`. Sau khi tách bộ chạy migration, fixture giả lập đúng `managed_runtime.migrate_postgres()` để tiếp tục kiểm tra cấu hình mà không mở kết nối PostgreSQL. Không đổi assertion hoặc mã runtime.

Đối chiếu với [baseline Windows](baseline.md), cả bốn ca verifier được ghi nhận lỗi trước đây đều đã chạy và đạt trong lượt cuối. Không còn lỗi mới trong các ca đã chạy. Môi trường hiện dùng Python 3.14 và pytest 9.0.3, còn baseline dùng Python 3.12 và pytest 9.2. Chưa cấu hình DSN kiểm thử PostgreSQL. 363 ca skip không được tính là đã xác minh, và số ca thu thập khác baseline do suite hiện tại đã thay đổi.

**Nhật ký điều phối.** Agent chính trực tiếp chạy cổng, chẩn đoán các lỗi môi trường, sửa một fixture và chạy lại toàn bộ suite. Reviewer của lượt refactor đã đối chiếu mã runtime trước khi chạy kiểm thử.

## Kiểm thử lại với PostgreSQL riêng

Dùng PostgreSQL 16 trong container Docker cục bộ, chỉ công bố cổng trên `127.0.0.1`. Mỗi lượt chạy full suite dùng database riêng. Biến `TEST_PROJECT_REGISTRY_POSTGRES_DSN` chỉ được đặt cho tiến trình kiểm thử.

- [test_managed_mcp.py](../../tests/test_managed_mcp.py) đặt URL của `TestClient` theo host và port trong cấu hình để qua kiểm tra Host của MCP. Ca bị HTTP 421 ở lượt đầu và đạt khi chạy lại riêng.
- [test_preflight.py](../../tests/test_preflight.py) chuyển mock `wrap_command` sang adapter `ProcessExecution` sau khi tách Verification. Test nâng cấp cũng cập nhật kỳ vọng đến migration 022, vốn đã tồn tại ở HEAD. Cả hai ca Preflight đạt khi chạy lại riêng trên PostgreSQL trong 36,73 giây.

Lượt full suite đầu tiên với DSN chạy 617 trên 667 ca thu thập, so với 304 ca chạy được khi chưa có DSN. Kết quả là 614 passed, 3 failed và 50 skipped trong 27 phút 33 giây. Ba lỗi là các ca MCP và Preflight nêu trên. Cổng kiến trúc chạy lại riêng đạt 3 passed, và `git diff --check` đạt.

Lượt full suite bắt đầu sau khi sửa MCP và trước khi sửa hai ca Preflight có 615 passed, 2 failed và 50 skipped trong 30 phút 31 giây. Ca MCP đã đạt. Danh sách skip không còn lý do thiếu DSN. Những ca còn skip cần POSIX/Linux, namespace, cgroup v2 được ủy quyền hoặc các checkout fixture riêng.

Lượt xác nhận sau cả ba sửa đổi dùng `python -m pytest -q --tb=short -rs -p no:cacheprovider --basetemp <thư-mục-tạm-riêng>` trên database mới. Kết quả **617 passed, 50 skipped, 0 failed, 0 errors** trong 28 phút 29 giây, mã thoát 0. Không còn ca skip do thiếu DSN. Hai cảnh báo deprecation đến từ websockets và uvicorn. Cả bốn ca verifier từng lỗi trong [baseline Windows](baseline.md) đều đạt. Baseline dùng Python 3.12, pytest 9.2 và không có DSN, còn lượt này dùng Python 3.14, pytest 9.0.3 và PostgreSQL 16.

**Nhật ký điều phối.** Agent chính dựng PostgreSQL, chạy cổng và các lượt kiểm thử, phân loại lỗi, cập nhật hai file fixture và xác nhận kết quả. Phạm vi sửa trong lượt này chỉ gồm file test và báo cáo.

## Kiểm thử Linux cho 50 ca skip trên Windows

- Dùng Debian Bookworm, Python 3.12.16 và pytest 9.2.0 trong container riêng. Mã nguồn được sao chép từ workspace, mount gốc ở chế độ chỉ đọc. Các lượt xác nhận dùng database PostgreSQL kiểm thử riêng.
- Bổ sung `iproute2` để nâng interface loopback trong network namespace. Ca loopback ban đầu fail khi thiếu gói. Một lượt chạy song song cũng ghi nhận ca giới hạn CPU hết thời gian thực. Hai ca đạt khi chạy lại riêng (`2 passed` trong 3,51 giây). Một lượt khởi động song song trên cùng database gặp runtime owner lock. Lượt xác nhận dùng database mới, không có lượt khác chia sẻ.
- Fixture Git HTTPS chạy trên loopback trong container với CA và credential thử nghiệm. `tests/test_setup_https_e2e.py` đạt (`1 passed`), xác minh từ chối clone khi thiếu credential và retry thành công qua worker.
- Dùng lại bundle từ lượt nghiệm thu trước. R6 đọc sample-pilot tại `b0ed5bb0a96d9e3a9de2031524f83afb816781e3`. MP-70 dùng Supervisor `27052d34e58e79810eab335702d20475538f46ad` và AI Learning Companion `66963b233777aeddf44c93b5bf8fadb813f1b495`. Hai ca chạy chung đạt (`2 passed` trong 16,10 giây), gồm cả ca MP-70 từng timeout trong đối chiếu trước.

| Lượt xác nhận | Lệnh và kết quả |
| --- | --- |
| Container Linux, PostgreSQL mới và đầy đủ fixture | `python -m pytest -q --tb=short -rs -p no:cacheprovider` với 10 file `test_architecture`, `test_environment_profiles`, `test_isolated_executor`, `test_managed_workflow_e2e`, `test_mp12_shutdown`, `test_r6_acceptance`, `test_setup_https_e2e`, `test_setup_job_cancel_running`, `test_setup_job_limits` và `test_verifier_abort`. **147 passed, 4 skipped, 0 failed** trong 117,52 giây. Bốn ca skip trong lượt này gồm hai ca dành cho Windows và hai ca cgroup dành cho guest bên dưới. |
| Guest Debian QEMU, kernel 6.1.0-58-amd64, tắt NIC | `python -B -m pytest -vv -ra --tb=short -p no:cacheprovider tests/test_isolated_executor.py -k real_cgroup`. **2 passed** trong 2,99 giây, mã thoát pytest 0. Log kernel xác nhận giới hạn memory thực sự kích hoạt OOM trong cgroup. Ca PID xác nhận giới hạn số tiến trình của cả cây workload. |

Ca PID ban đầu trả mã 127 khi tiến trình pytest ở ngoài cây được ủy quyền. Đặt runner và nhóm chứa workload dưới cùng cây cgroup v2, cấp quyền trên `cgroup.procs` của tổ tiên chung và bật controller `memory`/`pids` cho workload đã giải quyết lỗi fixture. Giữ nguyên nội dung test trong lượt xác nhận.

**Kết luận.** Cả **50/50 ca từng skip trên Windows đã thực thi và đạt** trên Linux, gồm 48 ca trong container và hai ca cgroup trong guest. Không phát hiện lỗi mới do refactor. Giữ kết quả full suite Windows ở mục trước và dùng hai lượt Linux để bổ sung độ phủ. Cổng kiến trúc cũng đạt trong lượt xác nhận Linux.

**Nhật ký điều phối.** Agent chính dựng container `supervisor-linux-check-179712`, cấu hình database và fixture, đối chiếu đúng Git SHA, chạy kiểm thử và xác minh quá trình OOM trong log kernel. Container Linux đã dừng sau kiểm thử và giữ lại để có thể chạy lại. Lượt này chỉ cập nhật báo cáo trong workspace.

## Kế hoạch xử lý ba lỗi P1 từ review cuối

1. Giữ nguyên các migration đã phát hành trên `origin/main`, cấp số mới cho cutover và xác minh đường nâng cấp từ cơ sở dữ liệu đã áp dụng migration production.
2. Khôi phục gửi và theo dõi GitHub review qua MCP, cùng automatic activation và cấu hình Reviewer provider trong Web Admin. Giữ kiểm tra quyền, ràng buộc project và cách quản lý credential.
3. Tích hợp, chạy kiểm thử hồi quy, cổng kiến trúc và full suite. Review độc lập trước khi commit và push nhánh `agent/supervisor`.

### Kết quả xử lý ba lỗi P1

| Phạm vi | Thay đổi |
| --- | --- |
| PostgreSQL | Migration 001–024 khớp từng byte với `origin/main`. Cutover SQLite chuyển sang số 025, giữ nguyên SQL. Ca nâng cấp kiểm tra ledger, dữ liệu cấu hình Reviewer và tính lặp lại của migration. |
| GitHub review qua MCP | Khôi phục hai công cụ gửi và đọc trạng thái review. Giữ xác thực Agent theo project, phân tách token GitHub đọc và ghi, kiểm tra preflight, ghi nhận và phát lại kết quả qua PostgreSQL. |
| Web Admin và Reviewer | Khôi phục automatic activation, trang cấu hình Reviewer và đường gọi worker. Credential được cấp theo project. Worker Reviewer nhận quyền tạm thời qua proxy cục bộ, còn bootstrap giữ khóa provider. |

Reviewer xác nhận cả ba P1 đã được xử lý và phát hiện giới hạn 210 giây ở launcher có thể ngắt review còn trong thời hạn. Đã sửa launcher để client dùng deadline của từng review và dọn Git, Codex khi bị hủy. Lượt review cuối **PASS**.

| Lượt xác minh | Kết quả |
| --- | --- |
| Windows, PostgreSQL 16 mới, `python -m pytest -q` với các ca nâng cấp và nhập SQLite | **4 passed**. |
| Windows, PostgreSQL mới, cổng kiến trúc và các nhóm Reviewer, Portal, Management API, Review Submission, GitHub và Managed MCP | **49 passed**. |
| Windows sau sửa deadline, cổng kiến trúc và các nhóm Reviewer Worker, Reviewer Provider, Portal Activation | **21 passed**. |
| Linux sau sửa deadline, cổng kiến trúc và các nhóm Reviewer Worker, Reviewer Provider | **17 passed, 1 skipped**. Ca yêu cầu PostgreSQL đã chạy ở lượt Windows. |
| Windows, `tests/test_cancellation_recovery.py`, `tests/test_verifier_abort.py` và ca `test_timeout_kills_and_cleans` | **17 passed, 2 skipped**. Hai ca POSIX có trong full suite Linux. Bốn ca lỗi trong baseline Windows đều đạt. |
| Guest Debian với cgroup v2 được ủy quyền, `tests/test_isolated_executor.py -k real_cgroup` | **2 passed**, xác minh giới hạn bộ nhớ và PID. |
| Full suite Linux trên bản cuối, PostgreSQL mới, fixture Git HTTPS và Git pin, `python -m pytest -q --tb=short -rs -p no:cacheprovider` | **679 passed, 6 skipped, 0 failed, 0 errors** trong 348,14 giây. Bốn ca Windows Job Object và hai ca cgroup đã đạt ở hai lượt riêng trên. Cảnh báo còn lại là deprecation của Starlette TestClient. |
| `pnpm install --frozen-lockfile` và `pnpm build` tại `src/frontend` | Thành công, có route Web Admin `/llm`. |

Các ca GitHub dùng fixture. Database kiểm thử cũ từng ghi migration cutover chưa phát hành với số 022 cần tạo lại. Migration đã phát hành trên `origin/main` giữ nguyên.

`git push origin HEAD:refs/heads/agent/supervisor` thành công. `git ls-remote --exit-code origin refs/heads/agent/supervisor` xác nhận SHA refactor `0b742c3e5f17ce0ce76397f89bf1c9b64746effd`. SHA được bổ sung bằng commit chỉ sửa báo cáo. Phiên làm việc không có kết nối Supervisor MCP để nộp SHA qua MCP.

**Nhật ký điều phối.** `migration_p1` phụ trách SQL migration và ca nâng cấp. `review_submission` phụ trách giao diện MCP, dịch vụ Verification, hàng đợi và GitHub adapter. `activation_provider` phụ trách cài đặt Web Admin, Onboarding và Reviewer, gồm bản sửa deadline. `final_refactor_review` đọc toàn bộ diff và trả PASS sau khi xác minh bản sửa. Agent chính tích hợp bootstrap và module map, chạy các lượt kiểm thử, xác nhận Git blob của cả 24 migration đã phát hành và kiểm tra `git diff --cached --check`. Các bản ghi audit có sẵn ngoài phạm vi được giữ trong workspace.

## Agent Connector · 2026-12-13

Kế hoạch gồm ba phần. Tạo connector STDIO độc lập dùng Windows Credential Manager, ghép nối một lần qua Web Admin, rồi bổ sung quản lý thiết bị, đổi khóa và thu hồi. Xác minh hai project mở đồng thời, kiểm tra quyền và chạy các cổng trước khi bàn giao.

Migration 026 bổ sung thông tin thiết bị và grant theo workflow. Chỉ Admin quản lý thiết bị. Đổi mã dùng một lần kiểm tra Git remote, hạn năm phút, thế hệ STOP và trạng thái workflow trước khi đổi credential trong transaction. Connector chỉ công bố công cụ Agent và tự gắn workflow. Cách cài đặt, xử lý lỗi sau khi đổi mã và rollback được ghi trong [hướng dẫn triển khai](../../deploy/README.md).

Hai thư mục Git tạm, hai credential thử nghiệm trong Windows Credential Manager và hai thread đồng thời trong cùng `codex app-server` đi kèm Codex Desktop đã chạy thành công. Cả hai kết nối `supervisor_connector` báo `ready`. Cùng gọi `get_report_status` với cùng request ID qua STDIO và MCP HTTPS loopback. Fixture kiểm tra từng bearer và trả đúng workflow riêng. Đã dọn credential thử nghiệm. Công cụ UI không liệt kê cửa sổ Codex Desktop nên phép thử dừng ở runtime, chưa xác minh giao diện chuyển project. Windows Credential Manager dùng chung trong một tài khoản Windows.

Lượt đầu phát hiện lỗi mã hóa CredWrite và xung đột cấu hình với kết nối HTTP toàn cục. Đã sửa cả hai. Reviewer phát hiện rủi ro phát lại mã và đổi khóa khi chọn sai repo. Đã kiểm tra hồi quy hai tình huống này, bổ sung hướng dẫn rollback trước khi dùng API cũ.

Lệnh `pnpm build` tại frontend và cài gói connector trong venv tạm đều thành công. Nhóm xác nhận Linux trên bản cuối có 28 ca đạt, gồm kiến trúc, quản lý, connector, nâng cấp migration và preflight. Trên Windows, ca `test_verifier_abort.py` với tham số `finished-failing` tái hiện lỗi Git worktree trong baseline khi chạy nhóm và đạt khi chạy riêng trên cả bản mới và HEAD trước thay đổi.

Full suite Linux với PostgreSQL 16 và fixture HTTPS chạy `python -m pytest -q --tb=short -rs -p no:cacheprovider` đạt 691 passed, 6 skipped, 0 failed trong 452,87 giây. Bốn ca Windows Job Object và hai ca cgroup v2 đã đạt ở Windows và QEMU tương ứng. Snapshot full suite đi trước chỉnh sửa cuối về cấu hình HTTP kế thừa và thông báo lỗi connector. Lượt 28 ca nêu trên và kiểm thử app-server dùng phiên bản cuối. Không có lỗi mới so với baseline. `git diff --cached --check` đạt.

**Nhật ký điều phối.** `connector_api` phụ trách backend, migration và test API. `desktop_ui` phụ trách Web Admin. `desktop_connector` phụ trách gói Python và kiểm thử STDIO. `connector_review` rà soát độc lập, kết luận PASS sau sửa. Agent chính cập nhật module map, cổng kiến trúc, ledger và hướng dẫn, kiểm tra diff, chạy build, thử hai thread của app-server và chạy test trên Windows, Linux.

### Kiểm tra Agent Connector trên production ngày 13/12/2026

Bản phát hành `60d5fa07d840b2c0dcdc316f239a6c7a602ace55` đã được Supervisor ghi nhận với verdict `done`. Endpoint HTTPS `/mcp` trả HTTP 401 khi gọi thiếu credential.

Phép thử hai project qua runtime Codex Desktop dừng trước khi cấp mã ghép nối. Cả hai workflow smoke `mcp-v2-smoke-4f524a2-b0b116a6` và `production-release-smoke-0f4d2c5` đang STOP. Truy vấn PostgreSQL chỉ đọc xác nhận production chỉ có một workflow hoạt động, thuộc project `supervisor`. Giữ nguyên STOP. Lượt thử không tạo credential thiết bị.

Kết quả production còn chờ hai workflow được phép ghép nối. Việc ghép nối đồng thời, thời gian phản hồi sau thu hồi và khả năng hoạt động của project còn lại chưa được xác nhận trên production. Trên staging, cả hai thread trả kết quả trong 0,296 giây sau khi thu hồi token project A. A báo lỗi quyền và B vẫn hoạt động.

**Nhật ký điều phối.** Agent chính chạy phép thử với hai project smoke, kiểm tra endpoint, đối chiếu trạng thái workflow bằng truy vấn chỉ đọc và cập nhật báo cáo. Lượt xác minh này không sửa mã nguồn.

### Xác nhận hai workflow smoke mới trên production

Đã tạo `desktop-prod-smoke-a` (`bdc93eda-8cf9-4d59-9ae8-d6a849767fbb`) và `desktop-prod-smoke-b` (`f0bf4187-3f35-48d3-a2d4-0369941811ba`) qua Web Admin. Mỗi checkout ghép nối thành công và Windows Credential Manager lưu đúng workflow tương ứng. Hai thread chạy đồng thời trong cùng `codex app-server` đi kèm Codex Desktop. Cả hai connector đều báo `ready` và gọi `get_report_status` thành công qua endpoint HTTPS production.

Sau khi thu hồi credential thiết bị của A qua Web Admin, hai lệnh MCP gửi đồng thời trả kết quả trong tổng cộng 0,301 giây. A nhận lỗi quyền và B tiếp tục gọi thành công. Đã thu hồi credential còn lại và dọn credential thử nghiệm trên Windows. Truy vấn sau kiểm thử xác nhận hai workflow smoke cũ vẫn STOP và workflow `supervisor` vẫn hoạt động. Hai workflow mới được giữ lại để dùng cho smoke test.

**Nhật ký điều phối.** Agent chính tạo workflow, ghép nối và chạy kịch bản kiểm thử production, kiểm tra cleanup và đối chiếu STOP. Phép thử xác nhận qua runtime Codex Desktop, chưa thao tác trên hai cửa sổ giao diện.

### Kiểm tra khả năng thao tác trên giao diện Codex Desktop

Computer Use không tìm thấy cửa sổ Codex Desktop có thể điều khiển. Khi thử mở executable của gói OpenAI.Codex đã cài, công cụ trả về `product policy blocks this app`. Phép thử qua giao diện chưa chạy. Lượt này không cấp thêm mã ghép nối hay credential production. Kết quả 301 ms và việc thu hồi cả hai credential ở mục trên thuộc phép thử runtime.

### E2E CLI connect và init trên production

Chạy executable `supervisor connect` một lần với cấu hình người dùng QA tạm, kiểm tra URL production đã lưu, sau đó chạy `supervisor init` qua terminal tương tác trên hai checkout độc lập. A dùng Git origin tự dò, B nhập URL Git. Cả hai ghép nối bằng mã production thật. Đã đối chiếu workflow ID trong file repo và Windows Credential Manager với workflow đã chọn cho từng project.

Hai thread đồng thời trong app-server của Codex Desktop đều báo ready và gọi thành công `get_report_status`. Sau khi Web Admin thu hồi thiết bị A, gửi hai lệnh đồng thời trên hai thread cũ. A trả lỗi, B trả `unknown_request` đúng như dự kiến, tổng thời gian 0,3005 giây (ngưỡng 5 giây). Đã thu hồi cả hai thiết bị, xóa hai credential Windows và dọn checkout cùng cấu hình QA tạm. Chưa xác minh thao tác mở hai project trên cửa sổ Desktop.

**Nhật ký điều phối.** Agent chính chạy CLI đã cài, kiểm tra hai workflow, kết quả MCP, thời gian phản hồi và kết quả cleanup. Kịch bản kết thúc với exit code 0.

Đã cài CLI cho tài khoản Windows của người kiểm thử trong `%LOCALAPPDATA%\Programs\SupervisorCLI\venv`. CMD tìm thấy launcher qua `where supervisor`. Cả `supervisor connect --help` và `supervisor init --help` đều chạy được. Hai checkout giao diện đã có đúng Git origin. Đang chờ kết quả thao tác trên Codex Desktop trước khi ghi verdict giao diện và thu hồi credential của lượt này.

### Thiết bị khởi tạo mã ghép nối

CLI tạo mã 6 ký tự và giữ bí mật riêng của phiên. Web Admin duyệt mã cho workflow. CLI kiểm tra kết quả trong tối đa 5 phút. Migration 027 bổ sung yêu cầu đang chờ. API kiểm tra Git remote, quyền quản trị, vòng đời STOP và chỉ phát token một lần cho thiết bị có bí mật tương ứng.

Linux PostgreSQL QA chạy pytest với 693 passed, 9 skipped, 1 warning. Bốn ca Windows, hai ca cgroup và ba ca cần fixture Git chưa chạy. Nhóm 16 ca gồm cổng kiến trúc, migration, API qua build_app, CLI và MCP đạt. Web Admin build thành công. Chưa thử luồng mới trên production. Workspace còn cấu hình /v2/mcp và thiếu credential Agent để nộp review.

**Nhật ký điều phối.** device_backend viết API và migration trước khi bị ngắt do hạn mức. device_web sửa Web Admin. device_cli viết CLI và test. Agent chính sửa định tuyến sau review, cập nhật module map, kiểm tra STOP và migration, chạy test và build. device_review_final xác nhận PASS sau sửa.

### Production sau PR #29 — PASS

Supervisor duyệt ce2e318, GitHub merge 96478c0 vào codex/supervisor-review. Bản phát hành main 4209b7f9e88f8194b5c776dec17b1bbde6bd9841 có cùng cây nguồn. Đã sao lưu PostgreSQL, kiểm tra checksum gói, triển khai API và worker, xác nhận cả hai active với NRestarts=0. Supervisor MCP ghi nhận release-4209b7f-device-v1 ở trạng thái finalized, verdict done.

CLI đã cài trên Windows chạy connect một lần với cấu hình tạm và init hai checkout smoke. Mỗi lần CLI phát mã 6 ký tự, API Web Admin duyệt mã và CLI tự nhận đúng workflow. Đã đối chiếu file repo và Windows Credential Manager cho desktop-prod-smoke-a và desktop-prod-smoke-b. Hai thread của Codex app-server đều ready, gọi get_report_status thành công. Sau khi thu hồi A, A trả lỗi và B trả unknown_request hợp lệ trong tổng cộng 0,2805 giây. Đã dọn cả hai credential Windows và xác nhận cả hai thiết bị thử nghiệm được thu hồi. Credential review và báo cáo đã được thu hồi. Lượt này dùng API Web Admin và runtime Desktop, chưa kiểm tra tương tác bằng cửa sổ giao diện.

**Nhật ký điều phối.** Agent chính kiểm tra verdict, merge, triển khai, cập nhật CLI, chạy smoke production, đối chiếu kết quả, dọn credential và cập nhật báo cáo.

### Xác minh chat Codex Desktop trên project A

Lượt đầu của chat A báo thiếu công cụ trước khi gọi MCP. Khi yêu cầu tra cứu công cụ theo tên trong chính chat đó, get_report_status hoàn tất trong 283 ms. Một chat Desktop mới trong cùng project gọi thành công với yêu cầu ban đầu. Cả hai trả unknown_request và stop_active=false cho desktop-ui-before. Chưa đủ bằng chứng phân biệt lỗi khám phá công cụ của mô hình với thời điểm Desktop nạp MCP ở lượt đầu.

**Nhật ký điều phối.** Agent chính đối chiếu hai credential còn hiệu lực, chạy doctor, kiểm tra inventory của hai thread tạm và đọc sự kiện MCP của hai chat Desktop A. B chưa xuất hiện trong danh sách project Desktop. Chờ thử B trước khi thu hồi A và dọn thiết bị.

### Hoàn tất kiểm thử hai chat Codex Desktop trên production

Trước thu hồi, hai chat A và B gọi get_report_status với desktop-ui-before thành công trong 283 ms và 186 ms. Cả hai trả unknown_request, stop_active=false. Sau khi thu hồi A, cùng hai chat gọi desktop-ui-after. A trả lỗi chung Supervisor call failed trong 143 ms, kiểm tra HTTP riêng xác nhận token A nhận 401. B trả unknown_request, stop_active=false trong 167 ms. Thời gian đo theo sự kiện MCP trên Desktop. Đạt tiêu chí cô lập và phản hồi trước timeout. Giao diện A chưa phân biệt thu hồi quyền với lỗi chung.

**Nhật ký điều phối.** Agent chính đối chiếu sự kiện hai chat với thiết bị production, thu hồi A rồi B, xác nhận cả hai token trả 401 và kiểm tra hai mục Windows Credential Manager đã được xóa. Người dùng thực hiện ghép nối trên giao diện và gọi thử trước khi thu hồi.

### Phản hồi khi thiết bị mất quyền

Connector chuyển HTTP 401/403 thành thông báo từ chối quyền kèm hướng dẫn chạy supervisor init. CLI kiểm tra phiên MCP trước khi dùng lại liên kết. Lỗi mạng không tự kích hoạt ghép nối lại. Đã cài bản sửa vào môi trường CLI Windows. Kiểm thử Windows gồm test_desktop_connector, test_cli_device_pairing và test_architecture đạt 19/19 với hai cảnh báo thư viện. Lượt kiểm tra này dùng HTTPS thử nghiệm, chưa chạy lại trên production.

**Nhật ký điều phối.** Agent chính sửa CLI và Connector, bổ sung kiểm thử hồi quy, chạy pytest và xác minh gói đã cài.

### Production — ghép nối lại sau thu hồi

Đạt trên hai checkout tạm của desktop-prod-smoke-a và desktop-prod-smoke-b, dùng CLI đã cài, API Web Admin production và các thread Codex app-server. Sau khi thu hồi A, hai lệnh hoàn tất trong 337 ms. B trả unknown_request hợp lệ. A trả “Supervisor denied access. Your credential may have been revoked. Run supervisor init in this repository.”

Chạy supervisor init ở A khi credential cũ vẫn trong Windows Credential Manager. Duyệt mã sáu ký tự mới và xác nhận token thay đổi, workflow giữ nguyên. Thread mới của A và thread ban đầu của B cùng gọi get_report_status thành công. Đã thu hồi cả ba credential smoke, kiểm tra danh sách thiết bị và dọn hai mục Windows cùng checkout tạm.

**Nhật ký điều phối.** Agent chính chạy kiểm thử production qua CLI và runtime, xác minh phản hồi, ghép nối lại, cleanup và cập nhật báo cáo. Lượt này dùng API duyệt mã, chưa đo trên giao diện Web Admin.

### Phát hành production PR #30

Supervisor xác nhận approved cho 234b303. GitHub merge a50f50d vào codex/supervisor-review. SHA main d5d98af51c8ab148a4346604da6ca119b8723439 có cùng cây nguồn. Đã xác thực checksum gói, dùng lại frontend của 4209b7f và triển khai API cùng worker khi không có job đang xử lý. Web Admin phản hồi thành công, cả hai service active và NRestarts=0. Ba file CLI và Connector đã cài trên Windows khớp bản phát hành.

Supervisor MCP lưu request release-d5d98af-device-repair-v1 với status finalized, verdict done và stop_active=false. Nhật ký và PostgreSQL xác nhận thu hồi credential review. API xác nhận thu hồi credential nộp báo cáo.

**Nhật ký điều phối.** Agent chính đối chiếu duyệt, merge, kiểm tra cây nguồn, triển khai, xác minh dịch vụ, nộp SHA và đọc lại kết quả. Lượt phát hành dùng kết quả smoke production của bản đã duyệt ở mục trước.

### 13/12/2026 — Tự động hóa GitHub Review, D1–D7

Kế hoạch trước khi sửa mã. Dùng credential ghép nối cho CLI và Connector, gắn quyết định vào danh tính GitHub của reviewer, cấu hình Direct/Integration/Manual theo project. Tách quyền merge, mặc định tắt, kiểm tra STOP generation và SHA trước phát lệnh. Deployment độc lập. Kiểm thử cổng kiến trúc, hồi quy và staging cách ly, đối soát sự cố và ghi kết quả tại đây.

**Kết quả triển khai trên nhánh `codex/supervisor-task/review-automation-d1-d7`.** Cây nguồn ban đầu của `agent/supervisor` và `origin/main` trùng nhau. Chọn base `d7bf69a` trên main để giữ lịch sử của nhánh đích. Không di chuyển file.

| Phần | Mã và hành vi |
| --- | --- |
| CLI và MCP | `src/cli/supervisor_review.py`, CLI, Connector và router cung cấp submit, review, status và thông tin workflow theo quyền của project đã ghép nối. |
| Quyết định của người duyệt | `projects/change-review.jsx`, Bootstrap và Verification `change_review.py` ràng buộc OAuth PKCE một lần với người duyệt, marker và SHA. Từ chối tự duyệt. |
| Chính sách | Project, `release-branches.jsx` và migration 028 quản lý Manual, Direct, Integration theo revision. Tự động hóa mặc định tắt. |
| Thực thi | Verification domain/application, `merge_queue.py`, `github_merge.py`, migration 029, Bootstrap và service worker riêng. Project tự kiểm tra quyền và khóa dữ liệu của mình. Giữ ranh giới transaction hiện có, không giữ transaction qua HTTP. |
| Đối soát và vận hành | Lưu trạng thái trước khi gửi, kiểm tra cha và tree của commit, chỉ fast-forward bằng App riêng khi promotion. Đối soát khi mất phản hồi, không gửi lại lệnh ghi mù. Xem `src/backend/DECISIONS.md` và `deploy/github-review.md`. |

**Kiểm chứng.** Không thay đổi baseline hoặc nới cổng kiến trúc. Hai assertion migration kiểm tra đủ 001–029. Đã sửa lỗi migration, tách khóa advisory của worker, giữ marker ở chế độ thủ công và chặn tự động khi có veto cùng head. Chỉ cho phép tự động khi kiểm chứng được giới hạn nhánh của App trên GitHub. STOP và thu hồi quyền chặn phát lệnh tiếp theo. Không thể hủy một lệnh GitHub đã nhận.

- Windows `python -m pytest -q` với Git config cô lập đạt 408, bỏ qua 382, 2 cảnh báo. Chạy lại cổng kiến trúc cùng nhóm GitHub, CLI, OAuth và Desktop sau các sửa đổi cuối đạt 82, 2 cảnh báo. Frontend `pnpm build` tạo 8/8 trang.
- Staging Linux dùng PostgreSQL 16.16 tạm, database riêng từng lượt. Lần đầu 6 lỗi, 722 đạt, 19 bỏ qua. Sau sửa chạy nhóm 91 ca đạt. Lượt cuối `python -m pytest -q -rfs --tb=short` theo nhóm đạt 98/98, 1 cảnh báo, gồm migration, architecture, preflight, hàng đợi merge, recovery, quyền và MCP HTTP hai project. Thu hồi A không ảnh hưởng B. Không cộng dồn các lượt có ca trùng.
- PostgreSQL và MCP dùng thật trong môi trường cô lập. OAuth và GitHub HTTP dùng giả lập. Chưa xác nhận trực tiếp ruleset, quyền hai installation, duyệt, squash hay promotion trên GitHub. Cần cấu hình App staging riêng trước khi bật. Không triển khai production.
- Phiên Codex không liệt kê Supervisor MCP, `supervisor status` báo lỗi ghép nối hoặc quyền thiết bị. Chưa xác thực được tới `https://ubuntu-1.tail1c890f.ts.net/mcp` cho repo này. Chưa gửi yêu cầu review. Không dùng lại credential tạm của PR trước.

**Hồi quy staging đầy đủ.** `python -m pytest -q -rfs --tb=short` đạt 771, bỏ qua 19, 1 cảnh báo, 0 lỗi trong 775,74 giây. Không ghi nhận lỗi mới so với baseline trên các ca đã chạy. Các ca bỏ qua cần Windows, namespace/cgroup Linux, checkout cố định, sample-pilot hoặc Git HTTPS riêng. Hai lượt full có trước các điều chỉnh cuối về marker, team và ca MCP bổ sung. Nhóm 82 và 98 ca ở trên kiểm tra bản cuối. Đã dọn PostgreSQL và thư mục staging tạm cùng 7 gói cục bộ.

**Nhật ký điều phối**

| Vai trò | Phạm vi | Kết quả |
| --- | --- | --- |
| cli5 | CLI, Connector, test CLI | Đã tích hợp |
| ui5 | Web Admin, change_review, test OAuth | Đã tích hợp, build đạt |
| branch5 | Project, release-branches, migration 028, test policy và GitHub | Đã tích hợp |
| review5 | Đọc độc lập toàn diff | PASS sau sửa các điểm về nhánh đích, veto, marker và đối soát |
| Agent chính | Bootstrap, MCP, Verification, migration 029, service, kiểm thử worker và workflow, tài liệu và tích hợp | Tự kiểm tra diff, cổng kiến trúc, full Windows và staging, kiểm thử lại các thay đổi cuối và dọn môi trường |

### 14/12/2026 — PAT và GitHub Actions

Kế hoạch. Thêm PAT theo workflow, duyệt trên GitHub. Chỉ cho Actions merge Direct sau xác thực OIDC, mã workflow, SHA, STOP và thẩm quyền. Đối soát qua GitHub, giữ GitHub App và promotion riêng. Kiểm thử kiến trúc, hồi quy và staging cách ly, review độc lập.

**Triển khai.** Trên nền 7347dbd, mỗi workflow có thể dùng GitHub App hoặc PAT giới hạn theo tài khoản dịch vụ và ID repo. Với PAT, người duyệt độc lập dùng marker trên GitHub. Actions chỉ được dùng cho Direct. Integration tiếp tục tách App merge và promotion. Không di chuyển file, không đổi schema, không bổ sung truy vấn vào bảng Project. Giữ transaction và khóa cấp quyền hiện có. App worker và Actions tách quyền nhận, phục hồi yêu cầu. Xem [hướng dẫn cấu hình](../../deploy/github-review.md) và [workflow mẫu](../../deploy/supervisor-merge.yml).

**Kiểm chứng.** Agent chính chạy pytest trên Linux staging với PostgreSQL 16 tạm. Nhóm ban đầu đạt 130 ca. Sau khi xử lý nhận nhầm dispatch, STOP và base cũ theo review, 138/138 ca đạt, một cảnh báo. Bao gồm test_architecture, test_merge_worker, test_actions_oidc, test_actions_template, test_actions_gateway, test_pat_review, test_change_review, test_merge_github, test_review_workflow, test_review_submission và test_github_review. HTTP GitHub và token OIDC trong test dùng giả lập. Đã kiểm tra discovery và JWKS công khai của GitHub, dọn database và thư mục tạm.

**Điều kiện còn thiếu.** GitHub API xác nhận testgit (118206060, master) có một cộng tác viên, chưa có workflow, environment, ruleset hay bảo vệ nhánh. Chưa có tài khoản PAT riêng và ingress HTTPS cho runner tới hai endpoint Actions. Không cấp quyền ghi hay thay đổi repo thử, chưa kiểm chứng luồng GitHub thật. Tài khoản Actions có thể dùng chung giữa các workflow nên chỉ bật khi kiểm soát được mọi đường ghi. Không bật tự động trên production. Supervisor MCP chưa có liên kết checkout, lần ghép nối trước trả HTTP 401, chưa nộp SHA.

**Hồi quy Windows.** Python hệ thống thiếu tomlkit khi thu thập và khi chạy tiến trình Desktop. Chạy lại toàn bộ bằng Python của CLI và thư viện hệ thống, `python -m pytest -q --tb=short -p no:cacheprovider` đạt 474, bỏ qua 388, 2 cảnh báo, 1 lỗi finished-ok do Git còn đăng ký worktree sau abort. Lượt trước có cùng hiện tượng ở finished-failing. Cả hai đã ghi ở baseline.md dòng 15–16. Chạy lại `tests/test_verifier_abort.py tests/test_architecture.py` đạt 15, bỏ qua 2, không có lỗi. Không nới baseline. Nhánh đang dùng cho review thủ công có nhiều commit, chưa đáp ứng điều kiện một commit cho Direct.

**Nhật ký điều phối**

| Vai trò | File phụ trách | Kết quả |
| --- | --- | --- |
| pat14 | github_review.py, test_pat_review.py | Adapter PAT và kiểm tra quyền |
| actions14 | deploy/supervisor-merge.yml, test_actions_template.py | Template và mô phỏng HTTPS |
| policy14 | actions_oidc.py, test_actions_oidc.py | Kiểm tra chữ ký và ràng buộc run |
| rev14 | Đọc độc lập diff | PASS sau xử lý ba phát hiện |
| Agent chính | Bootstrap, application, actions_repository, merge_queue, test_actions_gateway, test_merge_worker, map, tài liệu | Tích hợp, kiểm tra diff, tự chạy architecture, full Windows và nhóm PostgreSQL staging |
