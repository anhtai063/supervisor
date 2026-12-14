# Bước 0 — Baseline kiểm thử Supervisor

## 0B · Đối chiếu động ngày 14/12/2026

PO đã xác nhận 0A và SHA `c279f5cd023ec5d01800b42ec8391f633cc78a1e`. Dữ liệu ở phần này thay thế các dự kiến môi trường trong 0A. **Hai lượt chuẩn có PostgreSQL phủ 860/860 khóa Tier A.** Độ phủ hợp nhất không đồng nghĩa với kết quả ổn định ở mọi lượt.

[Thống kê](summary.csv) · [Lý do skip](skip.csv) · [Ma trận theo khóa](union.csv) · [Khóa chưa pass](no-pass.csv) · [Kết quả thay đổi](changes.csv) · [Lỗi và vị trí](failures.csv) · [10 ca chậm mỗi lượt](slow.csv) · [Dữ liệu từng lượt](runs/)

### Phương pháp và khả năng tái lập

- Git worktree detached sạch tại `C:\Users\anhta\.codex\worktrees\sup0b\supervisor`. Linux nhận Git objects của đúng SHA qua snapshot depth 1 rồi tạo worktree detached tại `/tmp/clean`. Không chạy trên cây giải nén có khác biệt xuống dòng. Kiểm tra HEAD và git status --porcelain trước từng lượt. Báo cáo nằm ngoài cả hai worktree.
- Cùng CPython 3.12.16, pytest 9.2.0. Python Windows Store bị từ chối thực thi, dùng bản managed do uv tải riêng. Linux dùng Python 3.12 trong VM Debian. Hai venv baseline mới chỉ cài `python -m pip install -r src/backend/requirements-dev.txt` và phụ thuộc bắc cầu, bỏ PYTHONPATH hệ thống. [D1, kernel và năng lực VM](linux-probe.md) · [D2, kiểm tra đích và image PostgreSQL](pg-probe.md). Image Python Docker nền có ID `sha256:e42e087de056a377bf5a86d7232f81772108ed6a277ec716e7903617be331eb1`.
- Dùng PostgreSQL 16.15 riêng qua TCP với hai DB độc lập. Xác minh current_database() trước khi có DSN trong mỗi lượt. Linux bật TEST_PREFLIGHT_REQUIRE_NAMESPACES và TEST_CGROUP_PARENT. Windows không bật điều kiện Linux. Cô lập Git cấp tiến trình bằng GIT_CONFIG_NOSYSTEM, GIT_CONFIG_GLOBAL trỏ thiết bị rỗng, GIT_TERMINAL_PROMPT và bỏ các biến GIT_CONFIG_COUNT/KEY/VALUE kế thừa trên Windows. Thư mục tạm Windows riêng qua PYTEST_DEBUG_TEMPROOT.
- Chạy `python observe.py <run>` từ gốc worktree với observer ngoài repo. Lệnh tương đương `python -m pytest -q -rs --durations=0 --tb=line --show-capture=no -p no:cacheprovider -p no:randomly`, thêm `--collect-only` riêng từng môi trường. Hook pytest_collection_finish lưu key, nodeid, fixturenames. pytest_runtest_logreport ghi lý do skip từ longrepr dùng cho -rs, cộng thời gian setup/call/teardown và giữ fail nếu bất kỳ phase lỗi. Không xuất log thô chứa thông tin nhạy cảm. Mỗi JSON có meta ghi SHA, OS, Python, pip freeze, Git, tên biến, argv, cờ pytest, giờ UTC, exit code và tổng giây.
- [Windows không DSN](runs/win-no-pg-collection.json), [Windows PG](runs/win-pg-collection.json), [Linux PG](runs/linux-pg-collection.json) đều có 863 khóa D4 duy nhất và cùng multiset 862 cặp tên/ID. Giữ hai test_cross_project_denial riêng. [Sáu ID thay đổi từ 0A](parameter-id-diff.json) đều là tham số dài được pytest 9.2.0 thay bằng tên tham số kèm chỉ số. Đã đối chiếu theo thứ tự, file và tên hàm trên cùng commit. Dùng ID thực của 0B cho mọi so sánh, không thay ID trong dữ liệu thô.
- Lượt 1 là mốc D5 cố định của từng môi trường. Windows không DSN chỉ tham khảo. Sau hai lượt chuẩn PG, mỗi hệ chạy serial thêm ba lần. Hai hệ có thể chạy đồng thời trên hai DB, cùng máy vật lý nên tải nền có thể tác động thời gian. Nhóm a là khác nền tảng, gồm namespace/cgroup trên Windows và Job Object trên Linux. Nhóm b thiếu hạ tầng. Nhóm c thiếu checkout hoặc cấu hình Tier B. Ghi lý do theo nhánh thực sự chạy trước.
- Các lần dò bị loại trước mốc chuẩn gồm 765 lỗi setup do WinError 5 ở thư mục tạm mặc định, sau đó 49 ca lỗi không DSN và 142 ca lỗi có DSN khi còn kế thừa cấu hình Git của phiên. Tái hiện lỗi Git missing config value GIT_CONFIG_VALUE_0 và xác minh ca đối chứng pass sau khi cô lập. Không quy mọi lỗi trong các lần dò về cùng một nguyên nhân. Không thay đổi test.

### Kết quả D5

| Môi trường và lượt | Pass | Fail | Skip | a | b | c | Giây |
|---|---:|---:|---:|---:|---:|---:|---:|
| Windows không DSN, tham khảo | 475 | 0 | 388 | 48 | 339 | 1 | 337,74 |
| Windows PG 1 | 813 | 0 | 50 | 48 | 0 | 2 | 1543,48 |
| Windows PG 2 | 810 | 3 | 50 | 48 | 0 | 2 | 1765,41 |
| Windows PG 3 | 813 | 0 | 50 | 48 | 0 | 2 | 1634,92 |
| Windows PG 4 | 812 | 1 | 50 | 48 | 0 | 2 | 1512,92 |
| Linux PG 1 | 856 | 0 | 7 | 4 | 0 | 3 | 664,06 |
| Linux PG 2 | 856 | 0 | 7 | 4 | 0 | 3 | 781,27 |
| Linux PG 3 | 856 | 0 | 7 | 4 | 0 | 3 | 777,42 |
| Linux PG 4 | 856 | 0 | 7 | 4 | 0 | 3 | 929,80 |

**Không có lỗi cố định trong hai lượt chuẩn.** Cả tám lượt PG đều không skip nhóm b. Linux khớp từng khóa qua cả bốn lượt. Ba khóa Windows đổi kết quả trong [test_verifier_abort.py](../../../tests/test_verifier_abort.py#L200). Cả ba đều đã được ghi trong [baseline lịch sử](../baseline.md#L14).

| Ca Windows | Lượt 1 | 2 | 3 | 4 |
|---|---|---|---|---|
| test_abort_during_a_run_returns_aborted_cleans_the_worktree_and_stops_the_command, dòng 200 | pass | fail | pass | fail |
| test_an_abort_that_races_a_finished_command_is_never_a_pass_or_a_test_failure[finished-ok], dòng 220 | pass | fail | pass | pass |
| Cùng hàm [finished-failing], dòng 220 | pass | fail | pass | pass |

Dòng 200 kiểm số worktree Git còn đăng ký. Dòng 220 kiểm cả thư mục tạm và số đăng ký nên chưa xác định vế lỗi chỉ từ vị trí. Giữ nguyên cả ba khóa khi đối chiếu tương lai. Không sửa lỗi, không tự cho phép sai khác. Ca chậm nhất ở cả hai lượt chuẩn là test_pilot_gdc_001_requires_the_original_t07_completion_commit, Windows 130,72 giây và Linux 13,25 giây. [Danh sách chi tiết](slow.csv).

### D3 · Khảo sát riêng

Venv survey trên từng hệ lấy phiên bản nền từ pip freeze rồi bổ sung pytest-randomly 5.1.0, pytest-xdist 3.9.0, pytest-cov 7.1.0 và pytest-timeout 2.4.0. Windows pip không đọc được -r - nên đã dùng file pins.txt. Không cài plugin vào baseline. Random thay cờ tắt randomly bằng `--randomly-seed=2795`. Xdist giữ cờ tắt và thêm `-n 2`. Master xdist không có session.items, nên đối chiếu tất cả 863 nodeid từ báo cáo worker với collection tương ứng.

| Khảo sát | Pass | Fail | Skip | Giây |
|---|---:|---:|---:|---:|
| Windows random | 812 | 1 | 50 | 1717,92 |
| Linux random | 855 | 1 | 7 | 770,94 |
| Windows xdist | 800 | 13 | 50 | 990,84 |
| Linux xdist | 845 | 11 | 7 | 573,62 |

Cả bốn lượt đều fail [test_pytest_diagnostics_survive_mcp_status_and_replay[cases]](../../../tests/test_mcp_pytest_diagnostics.py#L108) ở assertion so danh sách có thứ tự. Đây là ca duy nhất đổi ở cả hai lượt random. Xdist còn ảnh hưởng MP12 trên cả hai hệ, verifier_abort trên Windows, ping và storage trên Linux. [Đầy đủ từng biến thể và kết quả so với lượt 1](changes.csv). Chưa phân lập ảnh hưởng của môi trường plugin, thứ tự chạy, dữ liệu dùng chung và tải đồng thời. Không gán nguyên nhân khi chưa có phép đối chứng.

### D2 · Tier B

Sau bốn khảo sát, sao chép bundle vào `C:\Users\anhta\.codex\worktrees\sup0b\bundles` ngoài worktree, chuyển sang `/tmp/bundles` trong VM, so SHA256 và clone vào `/tmp/exact-<tên>`.

| Bundle | HEAD | SHA256 |
|---|---|---|
| sample-pilot.bundle | b0ed5bb0a96d9e3a9de2031524f83afb816781e3 | AB2EA7E59B267882387ED3E18412740F8C34A8333FB7A1AD7AA8D507A62AB7F7 |
| supervisor.bundle | 27052d34e58e79810eab335702d20475538f46ad | CD0C7E4C1809079E164BE7F7AC3AC5AC212CA5A1F300AEF749D2742CC74303D2 |
| companion.bundle | 66963b233777aeddf44c93b5bf8fadb813f1b495 | 065E4BB17475151F72718CB0FA0F7DEB7F0ABE286EEE54A420EFAE2C588ADC91 |

VM Tier B dùng lại phiên bản Python và dependency baseline, worktree sạch tại cùng SHA, cùng DB linux_test. CA tạm chỉ tin cậy trong VM. Git HTTPS phục vụ ở loopback 443, kiểm tra chưa xác thực trả 401. Token ngẫu nhiên tồn tại trong tiến trình fixture, không ghi vào báo cáo. [Lượt Tier B](runs/linux-tierB.json) chạy đúng ba khóa serial trong 30,13 giây. R6 pass 10,38 giây, HTTPS pass 6,27 giây và MP70 pass 11,19 giây. Đây là lượt bổ sung riêng, không sửa các skip trong mốc chuẩn.

**Kết luận 0B.** Phủ hợp nhất 863/863 khóa (860 A + 3 B), không có khóa chưa pass ở môi trường đủ năng lực. Đây là kết quả hợp nhất, không có lượt đơn lẻ chạy xanh cả 863 ca. Chưa thể giả định tính lặp lại tuyệt đối trên Windows. Chưa có dữ liệu sau refactor. Dừng ở 0B. Không sửa mã hay cấu hình repo, không commit. Đã dừng sup0b-linux và sup0b-pg, xác minh trạng thái exited. Giữ worktree, venv và dữ liệu thử nghiệm ngoài repo để đối chiếu.

---



# Bước 0A — Khảo sát tĩnh hệ thống test Supervisor

14/12/2026 · HEAD `c279f5cd023ec5d01800b42ec8391f633cc78a1e`. Hoàn tất 0.4–0.8. **Trạng thái lịch sử trước khi PO duyệt 0A.** Chưa có baseline kết quả chạy. Không sửa mã, cấu hình, assertion hay môi trường, không commit.

| Mục | Kết quả và bằng chứng |
|---|---|
| 0.4 | [Fixture và tài nguyên từng file](FIXTURES.md) · [Khóa và fixture từng ca](case-index.json) · [Điểm kiểm tra DSN, OS, skip, thời gian và tiến trình](signals.csv) |
| 0.5 | [Lớp, hợp đồng, fake, dữ liệu, giao dịch, build và CI](ARCHITECTURE.md) · [Đồ thị so với module map](GRAPH.md) · [Cạnh nguồn](source-edges.csv) |
| 0.6 | [Rủi ro khi di chuyển và danh sách 12 file](RISKS.md) · [Import nguồn trong test](test-imports.csv) · [Re-export](reexports.csv) · [Private import](private-imports.csv) · [Private patch](private-patches.csv) |
| 0.7 | [81 file theo hành vi, helper, đích, Tier và skip dự kiến](CLASSIFICATION.md) · [Việc cần kiểm chứng trước khi tách hoặc loại bỏ](BACKLOG.md) |
| 0.8 | [9 module backend × 12 tiêu chí, kèm bằng chứng](READINESS.md) |

## Đối chiếu giả thuyết

- Đúng 81 file test phẳng và 6 file hỗ trợ, gồm 2 __init__.py. [AST ban đầu](ast.json) có 476 định nghĩa test, 84 async và 92 decorator parametrize trong 46 file. 27 file nhập test khác, 18 dùng test_management_api. Ngoài ra conftest.py:13 nhập schema_dsn từ đó. Có 10 file test cung cấp helper cho test khác.
- 45 file import Bootstrap. Cũng có 45 file import từ hai module backend trở lên. Khi loại Bootstrap khỏi phép đếm, còn 28 file đa module, giảm 17. Cần xác định chủ theo assertion vì chỉ nhập hàm dựng ứng dụng cũng làm tăng số module. Fixture runtime thay verifier nhưng vẫn dựng ProjectRegistry và ManagedReportStorage trên PostgreSQL.
- **346 ca trong 58 file có dấu hiệu cần PostgreSQL** là mức tối thiểu nhận diện tĩnh. schema_dsn chỉ giải thích 238 ca trong 43 file. Thêm 108 ca gồm 64 qua DSN cấp module, 24 qua dsn, 14 qua db, 2 qua registry và 4 đọc trực tiếp. Chưa chứng minh 517 ca còn lại độc lập DB. Chưa có số skip Windows thực tế. Không suy ra skip từ số ca có DSN.
- 12 file dùng tên private nếu tính cả conftest, còn 11 khi giới hạn hai đầu là file test_*.py. Helper Git kế thừa cấu hình toàn cục, _free_port trả cổng đã đóng, schema_dsn thiếu kiểm tra đích DB. Cả ba có thể làm sai kết quả khi đổi máy hoặc chạy đồng thời.
- Cổng hiện quét mã Python trong src. 113/113 file khớp map, 20 cạnh khác chủ đều đúng thứ tự và ngoại lệ. Không thấy import backend.modules.* song song với modules.*. Đây là phép đối chiếu tĩnh, chưa chạy cổng. Nếu đặt test dưới src, bộ quét và pytest.ini hiện tại cần được xử lý trước khi chuyển.
- Đúng tầng chưa đủ để tách dịch vụ. Có 29 migration PostgreSQL tập trung ở Project, sáu câu lệnh nguyên tử sử dụng SQL do Project sở hữu và bảy nhóm giao dịch ghi nhiều chủ. Không thấy outbox nghiệp vụ chung. Chưa thấy quy tắc loại test khỏi bản sao backend, CI chạy pytest trong repo hoặc suite frontend. Peer Playwright tùy chọn chưa xác nhận có runner.
- 108 ô sẵn sàng tách gồm **10 đạt, 51 không đạt, 47 chưa biết**. Chưa có module nào đủ bằng chứng đạt cả 12 tiêu chí. Không dùng các điểm chưa biết làm căn cứ xóa hay di chuyển test.

## Dữ liệu đầu vào và quy tắc đối chiếu

[Collection Windows không PG](windows-no-pg.json) từ lượt trước thu 863 mục trong 2,17 giây bằng pytest 9.0.3, venv CLI trộn PYTHONPATH Python hệ thống 3.14, lệnh Python `pytest.main(['--collect-only','-q','-p','no:cacheprovider'], plugins=[Capture()])`. Chỉ dùng làm dữ liệu khảo sát. Không chạy lại collection trong 0A.

D4 có 863 khóa riêng biệt (basename, originalname, param id), giữ nodeid và fixturenames. Multiset (originalname, param id) có 862 giá trị phân biệt vì (test_cross_project_denial, null) hiện diện ở cả test_credential_vault.py và test_management_git_credentials_api.py. Phải giữ cả hai lần xuất hiện.

D5 dự kiến 860 ca Tier A. Ba ca Tier B là biến thể release-repositories của test_managed_workflow_e2e.py (MP70), ca R6 trong test_r6_acceptance.py và ca HTTPS trong test_setup_https_e2e.py. Những biến thể khác trong file MP70 vẫn thuộc A. Chưa có baseline B thì không chuyển các ca đó ở Bước 5 nếu thiếu phê duyệt riêng.

## 0B đã duyệt phương pháp, chưa bắt đầu

- **Cần chốt SHA.** Tiền tố c279f5c0 trong yêu cầu khác HEAD c279f5cd ở ký tự thứ tám. Dùng worktree sạch tại đúng SHA được xác nhận, để tài liệu ngoài worktree. Không tự thay SHA. Hai pyproject yêu cầu Python ≥3.11, không có pin CI chung. Ưu tiên 3.12 cả hai phía theo staging. Không trộn PYTHONPATH. Mỗi lượt ghi SHA, OS, Python, pip freeze, digest image, tên biến, lệnh và thời gian. Chỉ thêm dependency thực sự cần để chạy và ghi nhận.
- D1 ưu tiên container privileged hoặc WSL2, chỉ dùng VM nếu có bằng chứng thất bại. Phép dò cũ trong container thường báo Operation not permitted và thiếu ip, chưa kiểm chứng delegation. Kết quả đó không đủ để loại container. Theo [executor](../../../src/backend/modules/verification/infrastructure/isolated_executor.py#L151), [test isolation](../../../tests/test_isolated_executor.py#L467) và [E2E](../../../tests/test_managed_workflow_e2e.py#L29), cần đo riêng user/PID, mount, network, ip và bật loopback, scoping_available, network_isolation_available, cgroup v2 có memory và pids được ủy quyền, quyền đi qua và ghi tại TEST_CGROUP_PARENT. Ghi lệnh, đầu ra và kết luận từng năng lực, kể cả nhánh TEST_PREFLIGHT_REQUIRE_NAMESPACES tại dòng 493. Khi cài iproute2 cần mạng.
- D2 dùng PostgreSQL 16 Docker, DB hậu tố _test, TCP từ Windows và Linux. Bundle R6 và Companion từng thấy có head b0ed5bb và 66963b2, commit 27052d34e58e79810eab335702d20475538f46ad từng được nhận diện. Chưa xác minh bản sao. Lưu bản sao R6, Companion và MP70 ngoài repo, ghi đường dẫn và SHA256. Git HTTPS loopback dùng CA và token tạm, không ghi bí mật.
- D3 chạy serial với `-p no:randomly --durations=0 -rs` và JUnit, lần lượt win-no-pg tham khảo, win-pg, linux-pg sau khi dò. Lặp mỗi môi trường chính ba lần. Khảo sát random và xdist -n 2 riêng trong venv khác có pytest-randomly, pytest-xdist, pytest-cov, pytest-timeout. Tier B dựng cuối cùng.
- Đối chiếu từng khóa trong từng môi trường, giữ nguyên outcome và nhóm skip, ghi lỗi có sẵn, không sửa. Nhóm a nội tại OS hợp lệ, b thiếu hạ tầng phải bằng 0 trên CI chuẩn, c thiếu cấu hình đặc thù là Tier B chưa xác minh. Liệt kê khóa chưa pass ở bất kỳ môi trường đủ năng lực nào, thời gian, ca chậm, flaky và fail sẵn có. Báo cáo rồi dừng. Tier A hoàn tất mới đủ điều kiện xét Bước 1.

## Nhật ký điều phối

| Vai trò | Phạm vi sở hữu | Kết quả và đối chiếu của agent chính |
|---|---|---|
| Explorer arch0a | ARCHITECTURE.md | Hoàn thành. Đối chiếu graph AST, migration, giao dịch mẫu và cấu hình đóng gói. |
| Explorer cases0a | CLASSIFICATION.md | Hoàn thành. Đối chiếu tên, số ca, PG và tài nguyên với bảng fixture, đọc lại các trường hợp MCP và HTTPS. |
| Explorer ready0a | READINESS.md | Hoàn thành. Kiểm đếm ma trận và kiểm tra mẫu bằng chứng ranh giới dữ liệu. |
| Agent chính | REPORT, GRAPH, FIXTURES, RISKS, BACKLOG, case-index và CSV | Dùng git ls-files, git rev-parse HEAD, git status, rg và Python AST/JSON/CSV chỉ đọc mã. Kiểm tra 81 dòng, 863 khóa, fixture và liên kết cục bộ. Chỉ ghi tài liệu trong thư mục này. Không chạy pytest hoặc thiết lập môi trường trong 0A. |

| Explorer linuxd1 | linux-probe.md, VM KVM | Xác minh trực tiếp namespace, loopback, cgroup và chuẩn bị CA. Agent chính chạy đủ suite trong VM và ba ca Tier B. |
| Explorer dbverify | pg-probe.md | Xác minh PostgreSQL 16 TCP. Agent chính kiểm tra tên DB mỗi lượt có DSN và kết quả nhóm b. |
| Explorer tierplan | Chỉ đọc bundle, điều kiện skip, script HTTPS | Agent chính xác minh lại SHA256, HEAD, lý do skip và phản hồi 401. |
| Agent chính 0B | Worktree, môi trường Windows, observer ngoài repo, toàn bộ kết quả runs, CSV và REPORT | Trực tiếp chạy collection, 9 full serial, 4 khảo sát và 1 lượt Tier B. Đối chiếu khóa, multiset, outcome, lý do, thời gian, git status và dừng container. |
