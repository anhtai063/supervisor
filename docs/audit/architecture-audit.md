# Audit kiến trúc Supervisor

> Hồ sơ trước refactor tại `27052d3`. Đường dẫn và nhận định áp dụng cho phiên bản này.

Ngày 12/12/2026 · nhánh **agent/supervisor** · SHA **27052d34e58e79810eab335702d20475538f46ad**

## 1. Tổng quan

**[SỰ THẬT]** ADR gọi thiết kế là **modular monolith**. Release có một listener cho MCP v1/v2 và Web Admin cùng origin. Setup worker có unit riêng trong cùng layout release. Reviewer Worker là client MCP riêng. Legacy và managed có hai authority đã duyệt, SQLite và PostgreSQL. Cây tracked có 197 file. Phạm vi Python gồm 111 file và 20.852 dòng vật lý, tính cả test và tool. [00](parts/00-recon.md) · STR-005, STR-007, STR-016, DOM-008, TOOL-006.

**[NHẬN ĐỊNH]** Topology quan sát được là backend triển khai tập trung kèm worker, có một số seam nội bộ. Tính độc lập theo nghiệp vụ và chiều phụ thuộc của Clean Architecture chưa được thiết lập nhất quán. Bố cục backend phẳng, hard rules phụ thuộc Verifier cụ thể, use case onboarding gọi hai chiều và HTTP trực tiếp đổi trạng thái. Tên gọi trong ADR thể hiện định hướng. Mức độ đạt cần đánh giá qua quyền sở hữu invariant, giao diện nội bộ, chiều import và phạm vi giao dịch. STR-004, STR-006, DEP-002, DEP-005, DEP-018, LOG-001.

Phép đo động trong lượt audit là collection test bằng virtualenv local. Kết quả thực thi suite, smoke và systemd ở mục 9–10 đến từ nghiệm thu trước. Không xác nhận trạng thái Production.

## 2. Cấu trúc và phân cấp

| Vùng | Hiện trạng | Dẫn chiếu |
|---|---|---|
| Backend | 47 file trực tiếp dưới src, gồm 41 module Python. Server, rule, worker, adapter, CLI và persistence cùng cấp | STR-001, STR-004 |
| Vận hành và lưu trữ | Hai cây 10 migration SQLite và 21 PostgreSQL. Runbook, unit, script mẫu và rehearsal chung src/deploy. CLI vận hành nằm cả src và tools | STR-003, STR-012, STR-014, STR-017 |
| Kiểm thử | 64 file dưới src/tests cùng cấp. 61 file test và 3 file hỗ trợ | STR-002 |
| Web và reviewer | Route group và panel React, build static riêng trong cùng release. Reviewer có schema, hướng dẫn và entry point riêng | STR-007, STR-015, STR-016, DEP-014 |

Không tìm thấy package theo tên chung kiểu helpers hoặc domain trong kiểm kê tracked. Các tên cần đọc theo chức năng gồm history.py chuẩn hóa bản ghi, publication.py xuất snapshot và runtime_owner.py khóa runtime. Công cụ vận hành, CLI và plugin có đường gọi riêng. STR-013, DEP-015, HOT-008.

## 3. Bản đồ nghiệp vụ và bounded context nháp

| Ranh giới ứng viên | Trách nhiệm và dữ kiện trao đổi | Tự tin | Dẫn chiếu |
|---|---|---|---|
| Danh tính, quyền và secret | Account, session, principal, project grant, credential Git. Portal và integration có chủ thể riêng | Cao | DOM-002, DOM-004, XCT-002, XCT-003 |
| Đăng ký và onboarding | Project, Git binding, profile, setup job và proof. Activation công bố cấu hình chạy khi đủ điều kiện | Cao | DOM-003–007, DOM-019, LOG-011 |
| Điều phối workflow | Report request, claim, round, STOP, verdict, replay và runtime advisory | Cao | DOM-009–012, DOM-015, DAT-003 |
| Xác minh revision và evidence | Nhận cấu hình và SHA, trả bằng chứng cho setup, report hoặc preflight. Quyền sở hữu manifest cần chốt | Vừa | DOM-012–014, DOM-020, DEP-005 |
| Đánh giá thay đổi Git | Liên kết revision PR với evidence. Có thể là adapter của verification hoặc capability riêng | Vừa | DOM-014, DOM-017, DEP-019 |
| Tương thích legacy | Duy trì MCP hiện hành, STOP theo tệp và SQLite. Dùng chung được rule có cùng nghĩa | Cao cho authority | DOM-008, DOM-021, TOOL-006 |
| Vận hành dữ liệu | Migration, backup, restore, rehearsal và quyết định cutover | Cao | DOM-018, DAT-001, DAT-011 |

Thuật ngữ cần đặc tả gồm task checklist và task manifest, workflow legacy và workflow project, STOP theo tệp và theo record, cùng ba nghĩa của review là onboarding proof, runtime advisory và đánh giá PR. Mỗi loại proof/evidence có điều kiện hợp lệ và nguồn quyết định riêng. Owner vận hành theo đội và SLA chưa xác định. DOM-011–017, DOM-019–021.

## 4. Ranh giới module và phụ thuộc

- **[SỰ THẬT]** Phép đo AST của Vai 3 ghi 95 cạnh giữa module gốc. Có 60 cạnh đi qua nhóm ứng viên theo phép gán của vai này. Tỷ lệ phụ thuộc cách gán rule, context và adapter. DEP-001, DEP-019.
- **[SỰ THẬT]** Hai local import tạo quan hệ hai chiều giữa portal_activation và setup_jobs. Cạnh đến setup_worker có thêm qua nhánh CLI. Đồ thị tổng và đồ thị top-level có phạm vi khác nhau. DEP-002–004, LOG-010.
- **[SỰ THẬT]** rules import kiểu từ verifier, cùng module chứa Git/subprocess và Windows Job. Preflight biết psycopg. Portal activation mở kết nối và lắp Verifier. Một số caller truy cập rules._HALT. DEP-005–012, STR-018.
- **[NHẬN ĐỊNH]** WorkflowOperations, DecisionProvider và cách truyền router vào server là seam có caller thực. Đánh giá chiều phụ thuộc cần xét thêm MCP, HTTP, SQL và plugin. STR-006, DEP-013–018.

## 5. Nơi đặt business logic

| Nơi hiện có | Trách nhiệm quan sát được | Dẫn chiếu |
|---|---|---|
| Route quản trị | Origin, phiên, quyền, throttle, cấp credential, đăng ký, STOP, environment profile và audit | LOG-001, LOG-008, LOG-009, LOG-012, LOG-016 |
| Orchestration và rule | rules.decide áp ưu tiên verdict. Hai runtime áp coverage theo hợp đồng tuyến. Legacy storage quyết định revision manifest | LOG-002, LOG-013, LOG-015 |
| Queue, worker và SQL | Prerequisite, revision, job state, polling, cancellation, trigger review-branch và quota nguyên tử | LOG-003, LOG-004, LOG-006, LOG-011, XCT-009 |
| Parser, CLI và UI | Chuẩn hóa manifest/history và thủ tục vận hành. UI suy diễn thao tác theo bước. Worker lọc action trước khi submit, backend kiểm quyết định | LOG-005, LOG-007, LOG-014, LOG-017 |

**[NHẬN ĐỊNH]** Lát cắt hữu ích để đánh giá thiết kế là một ca sử dụng có caller, owner và giao dịch rõ. Ví dụ đổi environment profile cần giữ cập nhật profile, invalidate evidence, hủy job và audit cùng hành vi hiện tại. LOG-009, DAT-006, DAT-012.

## 6. Tầng dữ liệu

- Hai authority theo tuyến. Kiểm kê 15 bảng SQLite và 16 bảng ứng dụng PostgreSQL cùng một migration ledger. Migration và query dùng SQL trực tiếp. Registry dựng DTO từ tuple. Rehearsal copy/restore có đường riêng. DAT-001, DAT-010, DAT-011, DAT-013.
- SQLite gom session, round và request trong finalize. Managed cấp round khi claim được và khóa theo project/workflow. Owner/fence ràng buộc UPDATE. Khi STOP generation đổi trong lúc chạy, finalize chốt verdict STOP và bỏ evidence. DAT-002, DAT-003, DOM-010.
- Setup claim dùng SKIP LOCKED, commit trước command, kiểm cancel và dùng revision để chốt kết quả bước. SQL có join qua project/profile/activation. Shared audit và setup steps có nhiều nơi ghi. DAT-006–009.
- Hai thân hàm cho STOP và đăng ký là bằng chứng mã song song. Caller ghi production quan sát được là Admin. ManagedReportStorage.set_stop và ProjectRegistry.register có caller tracked trong test. DAT-004, DAT-005, LOG-008, LOG-012.
- **[NHẬN ĐỊNH]** Việc phân quyền sở hữu thao tác cần đi cùng xác định invariant và transaction. project_workflows ghép nhiều invariant. project_setup_steps nối worker với activation. Tách giao dịch hoặc đảo lock order có thể làm kết quả và evidence lệch nhau. DAT-003, DAT-006, DAT-007, DAT-012.

## 7. Hotspot và smell

- 46 file production khảo sát có 531 hàm/phương thức. 17 hàm dài hơn 50 dòng, 31 hàm trên 6 tham số tính cả self và 13 hàm lồng hơn 4 cấp. storage.py dài 898 dòng, verifier.py 630, engine.py 519. management.handle dài 255 dòng, Engine._round 150 và managed _process 112. HOT-001–005.
- Môi trường thiếu radon/cloc/uvx/pipx. Vai 6 dùng điểm AST theo quy tắc riêng. MI KHÔNG XÁC ĐỊNH. Verifier độc lập kiểm lại số dòng của handler và các cặp churn. Bảng top 15 và top 20 ở [phần 06](parts/06-hotspots.md). HOT-001, HOT-009.
- Trên 79 commit không merge chạm phạm vi, Engine/Storage đổi cùng 13 lần, Engine/Server 11, Config/Engine 10, Managed Workflow/Verifier 6. Tín hiệu này giúp chọn điểm đọc. HOT-009, HOT-010.
- Setup jobs giữ context thread-local cho cancel, limits và fetch env rồi dọn trong finally. Plugin pytest có đường nạp gián tiếp. Reachability toàn cây KHÔNG XÁC ĐỊNH. HOT-007, HOT-008, DEP-015.

## 8. Cross-cutting và tích hợp ngoài

- Legacy env, bootstrap listener và setup worker đọc cấu hình riêng. Các đường vào kiểm bearer, project grant hoặc phiên web. Vault Git có AAD theo scope và redaction. Verifier và reviewer xây môi trường subprocess theo quy tắc riêng. XCT-001–004.
- Managed runtime lắp storage, verifier, portal, preflight và reader. Clock, UUID và token được lấy trực tiếp tại nhiều nơi. Một số hàm nhận giá trị thời gian thay thế được trong test. XCT-005, XCT-006, DEP-013.
- HTTP ngoài gồm LLM, GitHub và notification. Setup và Verifier sử dụng Git, filesystem và subprocess. Reviewer dùng MCP và CLI. Setup poll queue DB, reviewer poll MCP, managed poll advisory và theo dõi ownership. Không thấy cron/email entry point tracked. Logging/giám sát thực tế KHÔNG XÁC ĐỊNH. XCT-007–011.

## 9. Test và chất lượng

**[SỰ THẬT]** Windows với virtualenv Python 3.12.14 chạy **python -B -m pytest --collect-only -q -p no:cacheprovider** từ src, exit 0, 714 node và một cảnh báo Starlette. Phân nhóm theo file cho 8 E2E, 303 integration hoặc hỗn hợp có tín hiệu, 103 unit ứng viên và 300 hỗn hợp chưa phân lớp. Một unittest riêng trong tools. Coverage dòng/nhánh KHÔNG XÁC ĐỊNH. TOOL-001–003, TOOL-009.

**Bằng chứng nghiệm thu trước trên cùng SHA.** Linux ban đầu 704 pass, 1 fail, 9 skip. Ca loopback qua khi bổ sung iproute2 fixture, HTTPS qua với CA tổng hợp và R6 qua với bundle đúng pin. Windows gộp 661 pass, 3 fail, 50 skip. Năm ca đỏ còn ghi nhận gồm MP-70 chờ reviewer trên hai checkout release, ba ca Windows cleanup đăng ký worktree và một ca cgroup PID trên Linux. MP-70 và ba ca Windows tái hiện trên baseline trước refactor. Nguyên nhân MP-70 và PID chưa xác định. Audit chỉ thu thập test, chưa chạy lại các ca này. TOOL-004.

Source có test barrier sau committed claim, replay và vòng sau tại src/tests/test_mp12_acceptance.py:212, coverage lineage/profile tại src/tests/test_mp12_acceptance.py:422,450, hợp đồng fingerprint preflight tại src/tests/test_preflight.py:52, Viewer và retry tại src/tests/test_management_api.py:90,142 và src/tests/test_setup_jobs.py:63,136. Đây là bằng chứng test hiện diện. TOOL-002, TOOL-003, DOM-009, DOM-013, XCT-003, XCT-004.

## 10. Tài liệu và cấu hình agent

- AGENTS.md là hướng dẫn tracked ở gốc, quy định nghiệm thu theo phần và đối soát report/commit nếu Supervisor MCP gián đoạn. Lượt này là audit chỉ đọc. README gốc chỉ có tiêu đề. ADR và deploy runbook chứa phần lớn hướng dẫn. TOOL-006.
- src/DECISIONS.md:159 ghi topology và authority. ARCHITECTURE_BASELINE.md:52–60 ghi trạng thái tại R7.8. Reviewer Worker hiện có trong cây và trong quyết định pilot sau đó. TOOL-006, TOOL-007.
- Runbook dùng web-admin/out, hai unit dùng virtualenv ở root checkout và cwd ở src. Nghiệm thu trước cùng SHA ghi hai unit start/stop qua systemd trên WSL Debian disposable và kiểm v1. Smoke v2/admin/assets và setup worker được lưu riêng. Audit chưa kiểm lại các kết quả này. STR-005, STR-016, STR-017, TOOL-004.
- Type hint hiện diện, gồm 336/531 khai báo hàm có return annotation trong phạm vi đo. Không tìm thấy cấu hình CI, lint, type checker, pre-commit hoặc frontend test tracked theo kiểm kê. CI ngoài repo và coverage đo thực thi KHÔNG XÁC ĐỊNH. TOOL-005, TOOL-008.

## 11. Đính chính sau kiểm chứng

Verifier độc lập đối chiếu 53 phát hiện gồm 20 chọn ngẫu nhiên có seed và 33 chọn theo ưu tiên. Kết quả gồm 43 đúng, 2 sai và 8 chưa kiểm chứng được trong lượt đọc tĩnh độc lập.

- **DOM-015.** Envelope bổ sung project/workflow vào facts rồi được hash. expires_ms nằm ở bản ghi review bên ngoài. Submit kiểm deadline từ dữ liệu đã lưu. Quyền advisory theo hard verdict và quota UTC vẫn có căn cứ. src/managed_workflow.py:257–285, src/managed_report_storage.py:272–300.
- **DEP-016.** managed_runtime có 12 đích import nội bộ, gồm 8 ở top-level và 4 local. Server có 8 đích theo phạm vi đếm. Fan-out ở điểm lắp ghép cần đọc theo vai trò. Xem output AST của DEP-016 ở [phần 03](parts/03-dependencies.md) và phép đếm độc lập ở [phần 09](parts/09-verification.md).
- **DOM-010 / DAT-003.** Owner/fence chặn UPDATE của caller cũ. So sánh STOP generation trong finalize chọn verdict STOP và quyết định lưu evidence. Kiểm claim còn active thực hiện ở đường riêng. src/managed_report_storage.py:215–224,303–343.
- **DAT-004 / DAT-005 / LOG-008 / LOG-012.** Hai vị trí SQL được xác minh. Caller ghi production quan sát được là Admin. Các caller tracked của ManagedReportStorage.set_stop và ProjectRegistry.register nằm trong test. Caller ngoài repo KHÔNG XÁC ĐỊNH. src/management.py:421–456, src/managed_report_storage.py:100–109, src/project_registry.py:51–62.
- **DEP-001 / DEP-003 / DEP-015 / HOT-001 / TOOL-001 / TOOL-004.** Verifier xác nhận các cạnh và cấu trúc nêu cụ thể. Toàn bộ điểm AST/đồ thị, collection và log lịch sử giữ nguồn gốc và phương pháp của vai đã đo. Cạnh CLI trong đồ thị đầy đủ không chứng minh lỗi lúc khởi động.
- **Điểm mù.** Caller ngoài repo, schema drift, hành vi trong trình duyệt, chất lượng prompt/schema qua các model, rollback qua từng revision và topology vận hành thực tế. Chưa có bằng chứng để kết luận các điểm này. Danh sách mẫu và kết quả từng ID ở [phần 09](parts/09-verification.md).

## 12. Tổng hợp

### Top 10 vấn đề kiến trúc

Mức độ bên dưới là rủi ro khi đổi code, xếp theo hệ quả với invariant và phạm vi tác động. Hậu quả nêu trong bảng là nhận định.

| # | Mức | Phát hiện và bằng chứng | Hậu quả khi thay đổi |
|---:|---|---|---|
| 1 | Cao | STOP generation và round ở chung workflow record. SQL STOP có hai thân hàm, caller production quan sát được là Admin. DAT-003, DAT-005, LOG-008 | Di chuyển thao tác STOP có thể lệch generation, mất audit cùng giao dịch hoặc chốt evidence sau STOP |
| 2 | Cao | Setup và activation gọi lẫn nhau. Chuyển bước qua nhiều writer và revision. DEP-002, LOG-010, LOG-011, DAT-006, DAT-007 | Đổi lock order hoặc invalidate sai mốc có thể nhận kết quả job theo revision cũ |
| 3 | Cao | Hard rules import kiểu từ Verifier, module thực thi Git và subprocess. Caller xuyên module gọi rules._HALT. DEP-005–007, STR-018 | Hợp đồng policy và adapter có thể đổi cùng nhau, tác động hai tuyến report |
| 4 | Cao | Legacy và managed áp coverage sau hard verdict theo điều kiện và key riêng. DOM-012, DOM-013, LOG-013 | Sửa một tuyến có thể làm lệch ưu tiên, lineage hoặc cách tái sử dụng evidence |
| 5 | Cao | Verifier sở hữu Git, isolation, abort, cleanup và fingerprint. HOT-004, XCT-008, TOOL-003, TOOL-004 | Đổi lifecycle có thể để lại child/worktree hoặc làm sai verdict khi hủy đồng thời với lệnh kết thúc |
| 6 | Cao | Managed ownership và drain ràng buộc listener chung. STR-005, XCT-005, XCT-009, DOM-010, src/server.py:235–280,320–353 | Mất ownership dẫn đến shutdown toàn listener theo quyết định hiện hành. Tách lifecycle dễ thay đổi thứ tự drain hoặc đường lỗi |
| 7 | Vừa | Callback Admin gom 20 route, quyền, throttle và SQL. Đăng ký tại route thêm setup và audit. LOG-001, LOG-009, LOG-012, HOT-001 | Tái sử dụng sai contract có thể tạo project thiếu setup, lệch audit hoặc đổi quyền Viewer |
| 8 | Vừa | Portal proof và runtime advisory chung đường reviewer. Worker giữ bản lọc action riêng. DOM-015–017, LOG-014 | Action có thể lệch giữa worker và backend. Gộp hợp đồng dễ nhầm context, scope hoặc thời hạn |
| 9 | Vừa | UI diễn giải bước/trạng thái trong khi server kiểm chuyển bước. LOG-007, LOG-017, STR-015, TOOL-008 | UI có thể ẩn thao tác hợp lệ hoặc gửi thao tác bị từ chối khi đổi policy |
| 10 | Vừa | Backend phẳng, thiếu kiểm soát chiều import trong tooling tracked. STR-001, STR-004, DEP-018, DEP-019, TOOL-005, TOOL-008 | Di chuyển file có thể để lại dependency ngược và caller xuyên owner |

### Top 5 khu vực rủi ro khi refactor

1. **Report, claim và finalize.** Giữ transaction, owner/fence, round count, STOP generation, task độc lập khỏi waiter và exact replay. DOM-009, DOM-010, DAT-002, DAT-003.
2. **Setup và activation.** Giữ revision, prerequisite, invalidation, lock order, job cancellation, proof và scope credential. DOM-005, DOM-006, DAT-006–009, LOG-009–011.
3. **Verifier, preflight và managed coverage.** Giữ canonical SHA, branch lineage, phiên bản key, policy/tool path và hành vi legacy. Profile đổi đòi xác minh lại evidence cho verdict managed mới, exact replay trả verdict đã lưu. DOM-012–014, DOM-020, HOT-004.
4. **Isolation, process và restart.** Giữ giới hạn tài nguyên, timeout, cleanup và shutdown khi mất ownership. Hành vi Linux và Windows cần cổng riêng. XCT-008–011, TOOL-003, TOOL-004.
5. **Auth, reviewer và Admin.** Giữ role, project scope, hạn review, giới hạn advisory, origin/session, API shape và asset path. DOM-002, DOM-015–017, STR-005, STR-016, XCT-002–004.

### Phần code và hợp đồng đáng giữ

- WorkflowOperations, DecisionProvider và điểm truyền router có caller thật. DEP-013, XCT-005.
- Scope project/workflow, kiểm quyền ở server, redaction và ràng buộc SHA/revision, cùng hard rules, advisory, hai DB authority, fencing, finalize và replay. DOM-002, DOM-008–011, DOM-014, DOM-017, DAT-001–003, XCT-002–004.
- Kiểm thử commit claim/disconnect, proof/profile, isolation/cancel và role. Static UI export cùng listener, setup worker có vòng đời riêng theo unit. STR-005, STR-016, TOOL-001–004.

### Câu hỏi cho PO

1. Ai sở hữu STOP/round và chuyển bước onboarding/activation, gồm quyền mở thêm caller cho các thao tác ghi này?
2. Ai sở hữu manifest/evidence và hợp đồng của verifier? GitHub PR review nên là capability độc lập hay adapter của quy trình xác minh?
3. Capability nào cần cách ly sự cố, scale hoặc triển khai độc lập? Có SLA, tải đo được hoặc kế hoạch tách service cụ thể nào?
4. Caller nào ngoài repository phụ thuộc vào MCP, registry, storage hoặc dữ liệu legacy? Schema, volume và retention nào của Production được phép thu thập để xác minh contract? Cutover cần quyết định riêng khi nào?
5. Tiêu chí bắt buộc cho Linux namespace/cgroup, Windows cleanup, MP-70, frontend và kiểm ranh giới module là gì?

## Phụ lục — Phân công và giới hạn

Thời lượng là ước lượng theo lượt vai. Các vai có chồng thời gian.

| Vai | Người thực hiện | Thời lượng | Vấn đề gặp phải |
|---|---|---|---|
| 00 Recon | Orchestrator | Khoảng 3 phút | Thiếu cloc, dùng kiểm kê Git/Python |
| 01 Domain | Subagent Domain | 5–10 phút | Ownership và SLA ngoài cây mã chưa rõ |
| 02 Structure | Subagent Structure | 3–5 phút | Đổi truy vấn glob sang cú pháp Windows |
| 03 Dependency | Subagent Dependencies | Khoảng 5 phút | Tách local/conditional và quan hệ runtime |
| 04 Logic placement | Subagent Logic | Khoảng 5 phút | Phân biệt SQL trong thân hàm và đường thực thi |
| 05 Data | Orchestrator | Khoảng 3 phút | Chạm giới hạn thread khi giao việc. Không có dữ liệu DB thực tế |
| 06 Hotspots | Orchestrator | Khoảng 2 phút | Thiếu radon. Dùng AST, MI chưa đo |
| 07 Cross-cutting | Orchestrator | Khoảng 2 phút | Đọc cấu hình, chưa kiểm kết nối ngoài |
| 08 Tests/tooling | Orchestrator | Khoảng 2 phút | Collection trong audit, đối chiếu lịch sử chạy trước |
| 09 Verifier | Subagent độc lập | Khoảng 5–10 phút, ước lượng của vai trước khi mở rộng mẫu | Mẫu theo ưu tiên và 20 ID ngẫu nhiên có seed, xem phần 09 |
| Tổng hợp | Orchestrator | Xuyên suốt | Đính chính theo kiểm chứng và đối chiếu caller |

SOURCE_REVIEW_REPORT.md là tệp untracked có từ đầu. Kiểm tra cuối dùng Git status và diff trên cây tracked. Không tạo commit.
