# Invariant dữ liệu hệ thống cũ

Khảo sát tĩnh working tree ngày 16/12/2026. Có đủ 32 migration liên tiếp 001–032. 030–032 đang ngoài Git index tại thời điểm khảo sát. Cột bằng chứng SQL dùng đường dẫn tương đối với `src/backend/modules/project/infrastructure/postgres_migrations/`. Đường dẫn test rút gọn tính từ `tests/system/`. Test được nhận diện bằng kiểm tra mã, chưa chạy lại. “không có” nghĩa là chưa tìm thấy test trực tiếp cho điều kiện ghi trong dòng. Nơi bảo đảm là đề xuất cho thiết kế mới theo Q-02.

ID | Quy tắc nghiệp vụ | Bằng chứng | Test | Module đích | Nơi bảo đảm
---|---|---|---|---|---
INV-1 | Khóa project duy nhất, bắt đầu bằng chữ thường, tối đa 63 ký tự, các ký tự sau thuộc a–z, 0–9 hoặc dấu gạch ngang. | 001_project_registry.sql:3 | không có | Projects | DB constraint
INV-2 | Project phải có tên hiển thị có nội dung. | 001_project_registry.sql:4 | không có | Projects | domain model
INV-3 | Remote và branch phải có nội dung trước khi đăng ký repo. | 001_project_registry.sql:6 | không có | Mediate/git_providers | domain model
INV-4 | Danh tính workflow được giải quyết trong phạm vi project. | 001_project_registry.sql:13 | không có | Workflows | DB constraint
INV-5 | Chỉ lưu digest 32 byte để nhận diện bearer token, có thể thu hồi. | 001_project_registry.sql:17 | test_auth.py:45 | Mediate/connector | DB constraint
INV-6 | Request ID dài 1–128 ký tự trong alphabet cho phép, duy nhất trong project và workflow. | 002_managed_report_requests.sql:4 | không có | Dispatch | DB constraint
INV-7 | Fingerprint cố định 32 byte ràng buộc nội dung yêu cầu. | 002_managed_report_requests.sql:5 | test_mp12_acceptance.py:86 | Dispatch | contract test
INV-8 | Report chỉ có thể queued, running, finalized hoặc interrupted. | 002_managed_report_requests.sql:6 | không có | Workflows | domain model
INV-9 | Fence ban đầu bằng 0 và không âm. | 002_managed_report_requests.sql:8 | không có | Dispatch | DB constraint
INV-10 | Chỉ request running có owner. | 002_managed_report_requests.sql:14 | không có | Dispatch | DB constraint
INV-11 | Chỉ request finalized có response và response phải là object. | 002_managed_report_requests.sql:15 | không có | Workflows | DB constraint
INV-12 | Mỗi workflow có tối đa một report running. | 002_managed_report_requests.sql:18 | test_managed_report_storage.py:12 | Dispatch | DB constraint
INV-13 | Principal phân biệt agent với reviewer, credential sai vai trò hoặc project bị từ chối. | 003_project_principals.sql:3 | test_mp12_acceptance.py:490 | Policies | contract test
INV-14 | Workflow mới mặc định chưa STOP, STOP chỉ áp dụng workflow được chọn. | 004_workflow_stop.sql:1 | test_mp12_acceptance.py:73 (phạm vi STOP) | Policies | domain model
INV-15 | Quota cũ dùng chung giữa các workflow trong project theo ngày UTC, cấp phát nguyên tử theo limit của caller. D11 thay chu kỳ bằng tháng cho AI Advisory Free, đếm ReviewPublished. Chỉ giữ tính nguyên tử và chống đếm lặp khi thiết kế lại. | 005_project_budget.sql:3, src/backend/modules/project/infrastructure/project_budget.py:17 | test_mp12_acceptance.py:427 | Subscription | contract test
INV-16 | Claim giữ generation của workflow, thay đổi STOP làm kết quả đang chạy mất hiệu lực kể cả khi resume. | 006_stop_generation.sql:1, R:109, R:256 | test_mp12_acceptance.py:46 | Policies | contract test
INV-17 | Quyết định review và bằng chứng thuộc đúng report, replay không tạo một quyết định mới. | 007_managed_review.sql:3, R:230 | test_mp12_acceptance.py:86 | Reviews | contract test
INV-18 | Management session hết hiệu lực khi quá expires_at. | 008_management.sql:3 | không có | Mediate/Admin | domain model
INV-19 | Bước setup mang revision dương để phân biệt bằng chứng sau khi thay cấu hình. | 009_setup.sql:5 | test_setup_job_cancel_running.py:159 | Mediate/runtime | contract test
INV-20 | Định danh credential đã cấp là duy nhất để thu hồi đúng principal. | 010_management_roles.sql:5 | test_management_api.py:136 | Mediate/credentials | DB constraint
INV-21 | Mỗi project chỉ có một setup job queued hoặc running. | 011_setup_jobs.sql:9 | không có | Mediate/runtime | DB constraint
INV-22 | Theo dõi login thất bại theo nguồn và thời điểm, giới hạn đồng thời, reset khi login thành công. | 012_login_throttle.sql:4, src/backend/modules/access/infrastructure/management_queries.py:27, :43 | test_management_login_throttle.py:59, :74 | Mediate/Admin | contract test
INV-23 | Username admin cục bộ là duy nhất, 3–64 ký tự theo alphabet quy định. | 013_accounts.sql:4, 013_accounts.sql:13 | không có | Mediate/Admin | DB constraint
INV-24 | Tài khoản lưu hash mật khẩu dài 40–512 ký tự. | 013_accounts.sql:5 | không có | Mediate/Admin | domain model
INV-25 | Rotation thay secret và tăng version, giữ định danh. | 014_git_credentials.sql:11, src/backend/modules/access/infrastructure/credential_vault.py:182 | test_credential_vault.py:156 | Mediate/credentials | contract test
INV-26 | Chỉ một credential Git hoạt động cho cùng project và host trong vault cũ. | 014_git_credentials.sql:20 | test_credential_vault.py:130 | Mediate/credentials | DB constraint
INV-27 | Yêu cầu hủy job đang chạy bền vững và idempotent, khi đã chấp nhận hủy thì completion không được ghi passed. | 015_setup_job_cancel.sql:1 | test_setup_job_cancel_running.py:180 | Mediate/runtime | contract test
INV-28 | Mỗi claim thành công tính đúng một round, replay và status không tính. | 016_managed_limits.sql:5, R:98 | test_mp12_limits.py:216 | Workflows | contract test
INV-29 | Chuỗi lỗi liên tiếp và số round không âm, round đã gán bắt đầu từ 1. | 016_managed_limits.sql:7 | không có | Workflows | DB constraint
INV-30 | Mỗi project có tối đa một environment profile dạng object. | 017_environment_profiles.sql:3 | không có | Mediate/runtime | DB constraint
INV-31 | Activation chỉ trỏ tới workflow cùng project, proof phải thuộc credential và STOP generation hiện hành. | 018_portal_activation.sql:8, src/backend/modules/onboarding/application/portal_activation.py:116, :137 | test_portal_activation.py:81 | Mediate/runtime | contract test
INV-32 | Preflight cố định theo commit SHA gồm đúng 40 chữ số hex thường. | 019_preflight_runs.sql:6 | không có | Mediate/verification | domain model
INV-33 | Chỉ run running có lease, chỉ run finished có result. | 019_preflight_runs.sql:17 | test_preflight.py:110 | Dispatch | DB constraint
INV-34 | Tên review branch và main branch dài 1–200 ký tự. | 020_project_release_branches.sql:3 | không có | Projects | domain model
INV-35 | Đổi review branch phải tăng revision ngay cả nếu sau đó đổi trở lại. | 021_review_branch_revision.sql:16 | test_release_policy.py:37 | Policies | contract test
INV-36 | Review result chỉ được ghi khi đã có yêu cầu review và preflight finished. | 024_review_submission.sql:4 | test_review_submission.py:13 | Reviews | DB constraint
INV-37 | Token connector phải là agent có credential ID, tên thiết bị và workflow thuộc đúng project. | 026_agent_connectors.sql:8 | test_connector_api.py:65 | Mediate/connector | contract test
INV-38 | Mã ghép đôi sống 5 phút, bị ràng buộc STOP generation, hết hạn hoặc dùng lại phải bị từ chối. | 026_agent_connectors.sql:18, src/backend/modules/project/infrastructure/connectors.py:92 | test_connector_api.py:123 | Mediate/connector | contract test
INV-39 | Ghép đôi do thiết bị khởi tạo ràng buộc mã băm và bí mật riêng của request với phê duyệt trong phạm vi project/workflow. | 027_connector_device_requests.sql:3 | test_connector_api.py:18 | Mediate/connector | contract test
INV-40 | Chế độ direct dùng chung nhánh review và main, các chế độ khác dùng nhánh khác nhau. | 028_release_policy.sql:7 | test_release_policy.py:17 | Policies | DB constraint
INV-41 | Manual không cho auto-merge. | 028_release_policy.sql:8 | test_release_policy.py:32 | Policies | DB constraint
INV-42 | Thay review, main, mode hoặc opt-in đều tăng release revision, kể cả đổi đi đổi lại. Khi branch review giữ nguyên nhưng policy thay đổi ở ngoài manual, review revision cũng tăng. | 028_release_policy.sql:17 | test_release_policy.py:37 | Policies | contract test
INV-43 | Chỉ có merge result sau review result. | 029_merge.sql:2 | test_merge_worker.py:84 (luồng hợp lệ, không kiểm tra trực tiếp CHECK) | Reviews | DB constraint
INV-44 | Credential chỉ active khi đã xác nhận owner dương. | 031_github_catalog.sql:15 | test_github_vault.py:53 (luồng active hợp lệ, không kiểm tra trực tiếp CHECK) | Mediate/credentials | DB constraint
INV-45 | Credential failed mất cả ciphertext và wrapped key. | 031_github_catalog.sql:16 | test_github_vault.py:106 | Mediate/credentials | DB constraint
INV-46 | Scope all dùng tập repo rỗng, selected yêu cầu danh sách repo không rỗng. | 031_github_catalog.sql:18 | không có | Mediate/credentials | DB constraint
INV-47 | Binding duy nhất theo project và workflow, xóa credential làm binding mất hiệu lực. | 031_github_catalog.sql:23 | test_github_vault.py:53 | Mediate/git_providers | DB constraint
INV-48 | Kết quả lookup bất đồng bộ ràng buộc đúng yêu cầu, kết quả đến muộn không được ghi đè sau thay đổi revision. | 032_review_lookup.sql:2, Q:95, src/backend/modules/verification/application/review_submission.py:103 | test_review_submission.py:61 | Reviews | contract test

## Điều kiện chỉ có ở code hoặc cần giao dịch phối hợp

Đường dẫn R = `src/backend/modules/workflow/infrastructure/managed_report_storage.py`, Q = `src/backend/modules/verification/infrastructure/preflight_queue.py`, M = `src/backend/modules/verification/infrastructure/merge_queue.py`.

ID | Quy tắc nghiệp vụ | Bằng chứng | Test | Module đích | Nơi bảo đảm
---|---|---|---|---|---
C01 | Cùng request ID và cùng fingerprint đọc lại response gốc. Cùng ID khác fingerprint bị từ chối cả sau khởi động lại. | R:41 | test_mp12_acceptance.py:86 | Dispatch | contract test
C02 | Chỉ claim từ queued, workflow tồn tại và chưa STOP. Owner, fence tăng, generation và round được ghi trong cùng transaction. | R:98 | test_managed_report_storage.py:12 | Dispatch | contract test
C03 | Request queued gặp STOP nhận verdict blocked bền vững. Resume không biến replay thành việc mới. | R:136 | test_mp12_acceptance.py:30 | Policies | contract test
C04 | Kết thúc report kiểm tra owner và fence, STOP có thể loại bằng chứng. Streak và đóng session phải commit cùng verdict. | R:156, R:256 | test_mp12_acceptance.py:46 | Workflows | contract test
C05 | Khi runtime khởi động lại, request đang chạy nhưng không rõ kết quả bị interrupt và fence, STOP vẫn giữ. | R:299 | test_cancellation_recovery.py:42 | Dispatch | contract test
C06 | Dữ liệu verification và phép trừ ngân sách review dùng chung transaction khi claim còn quyền. | R:187 | test_mp12_acceptance.py:46 | Reviews | contract test
C07 | Quyết định reviewer ràng buộc project, workflow, decision và context digest, chỉ cho phép action dự kiến. | R:230 | test_mp12_acceptance.py:442 | Reviews | contract test
C08 | Chỉ dùng evidence trong manifest và lineage đang xét, đúng verifier profile. Thiếu manifest hoặc test thất bại không thể xác nhận hoàn tất. | R:290, tests/system/test_mp12_acceptance.py:311 | test_mp12_acceptance.py:339, :371, :381 | Evidence | contract test
C09 | Preflight quá lease được claim lại với fence cao hơn, lần hết hạn thứ ba thành lỗi terminal. Không chạy quá giới hạn toàn cục hoặc theo project. | Q:153 | test_preflight.py:110 | Dispatch | contract test
C10 | Renew và finish chỉ ghi đúng run đang running, lease chưa hết, đúng fence. Giữ khóa STOP và token đến khi commit. | Q:188, Q:194 | test_preflight.py:110 | Dispatch | contract test
C11 | Trước khi công bố kết quả lookup hoặc review phải kiểm tra binding đang chờ, terminal result bất biến khi replay. | Q:95, Q:113 | test_review_submission.py:13, :61 | Reviews | contract test
C12 | Chuyển merge state chỉ thành công khi previous state khớp và kiểm tra credential revision đạt khi được yêu cầu. | M:52 | test_merge_worker.py:84 | Mediate/merge | contract test
C13 | Git write phải có scope, token, STOP và release policy hiện hành ở lần kiểm tra cuối. | tests/system/test_release_policy.py:87 | test_release_policy.py:87 | Policies + Mediate/merge | contract test
C14 | Không hạ quyền admin cuối cùng, đổi mật khẩu/đổi role vô hiệu hóa session cũ. | src/backend/modules/access/tests/infrastructure/test_accounts.py:147 | src/backend/modules/access/tests/infrastructure/test_accounts.py:130, :147 | Mediate/Admin | contract test

## Quy tắc cũ cần xử lý riêng

ID | Quy tắc hiện tại và lý do cần xem xét | Bằng chứng | Test | Module đích | Nơi bảo đảm đề xuất
---|---|---|---|---|---
L01 | Onboarding có đúng tám bước đánh số, project cũ khởi tạo bước 1 passed, bước 2 pending, bước sau locked. Wizard Mediate phải có proof theo năng lực, số bước là chi tiết cũ. | 009_setup.sql:3 | không có | Mediate/runtime | domain model
L02 | Admin/viewer được gắn vào session và audit. D6 hoãn nhiều vai trò của Mediate, còn SaaS dùng định danh owner theo D12. | 010_management_roles.sql:1 | không có | Mediate/Admin | domain model
L03 | Vault cũ lưu bản mã tại server, sau revoke chỉ giữ metadata. D3 chuyển bí mật vào SecretStore ở Mediate. Ràng buộc một credential hoạt động mỗi host ở INV-26 cần PO đối chiếu với yêu cầu nhiều credential. | 014_git_credentials.sql:1 | test_management_git_credentials_api.py:67 | Mediate/credentials | contract test
L04 | Automatic activation giới hạn budget 1–100 và review timeout 1–300, lưu credential của cả agent và reviewer cho một activation/project. D5 chỉ cho AI advisory, D11 tính quota theo ReviewPublished. | 022_automatic_activation.sql:2 | test_portal_activation.py:28 | Reviews, Subscription | domain model
L05 | Provider reviewer là singleton và key ID có mặt cùng ciphertext. D5 chuyển provider/key thành cấu hình theo project tại Mediate. | 023_reviewer_provider.sql:2 | không có | Mediate/reviewer | domain model
L06 | Mỗi project có một receipt import, digest snapshot cũ duy nhất và historical replay chỉ terminal, không cấp approval. Q-02 chỉ nhập metadata đã duyệt. | 025_sqlite_cutover.sql:1, 025_sqlite_cutover.sql:14 | test_managed_cutover.py:30 | Evidence | contract test
L07 | Tách bản probe khỏi cặp credential đang phục vụ của cùng project. Catalog 031 thay cơ chế này, không tự chuyển quyền từ cặp cũ. | 030_github_vault.sql:16, 031_github_catalog.sql:1 | không có | Mediate/credentials | DB constraint
L08 | Runtime managed cũ bắt buộc một owner lock, mất lock phải dừng trước khi ghi. Với Q-05 chỉ daemon mở DB, quyền ghi từng job còn được fence theo binding. | R:24, R:36 | test_mp12_acceptance.py:190 | Mediate/connector | contract test
L09 | 020 yêu cầu hai nhánh khác nhau. 028 thay bằng điều kiện phụ thuộc release mode, phải áp quy tắc của 028 khi thiết kế. | 020_project_release_branches.sql:5, 028_release_policy.sql:2 | test_release_policy.py:17 | Policies | DB constraint

L10 | Revision cặp credential cũ là duy nhất. Catalog 031 dùng revision riêng cho credential và binding. | 030_github_vault.sql:6, 031_github_catalog.sql:10 | không có | Mediate/credentials | DB constraint
L11 | Hai digest review/merge phải khác nhau nếu có mặt. D14 cần xác nhận hai danh tính Git độc lập. | 030_github_vault.sql:15 | không có | Mediate/credentials | contract test
L12 | Chỉ cặp pending hoặc cặp active phục vụ thật giữ đủ material mã hóa, cặp failed hoặc probe đã active phải bỏ material. D3 dời secret sang Mediate. | 030_github_vault.sql:18 | không có | Mediate/credentials | contract test
L13 | Một workflow chỉ có một cặp đang phục vụ. Catalog 031 thay cặp bằng binding. | 030_github_vault.sql:30, 031_github_catalog.sql:23 | không có | Mediate/git_providers | DB constraint

## Kiểm tra trước tác động bên ngoài và thay đổi credential

V = `src/backend/modules/access/infrastructure/github_vault.py`, A = `src/backend/modules/verification/application/merge.py`, B = `src/backend/modules/verification/application/review_submission.py`.

ID | Quy tắc nghiệp vụ | Bằng chứng | Test | Module đích | Nơi bảo đảm
---|---|---|---|---|---
C15 | Rotation credential làm mọi binding dùng nó chuyển pending và tăng revision. | V:119, V:123 | test_github_vault.py:53 | Mediate/credentials | contract test
C16 | Kết quả xác thực credential chỉ cập nhật đúng revision còn pending. | V:154, V:168 | test_github_vault.py:53 | Mediate/credentials | contract test
C17 | Kết quả xác thực binding chỉ cập nhật đúng revision còn pending. | V:258 | test_github_vault.py:53 | Mediate/git_providers | contract test
C18 | Khi kiểm quyền đang hoạt động, cả credential và binding phải active và binding phải đúng revision. | V:224 | test_github_vault.py:53 (rotation) | Mediate/credentials | contract test
C19 | Thông tin branch protection chỉ cập nhật đúng binding active và đúng revision. | V:215 | không có | Mediate/git_providers | contract test
C20 | Trước tạo PR, preflight phải đạt, target và task phải còn đúng revision, digest và criteria. | B:118, B:131 | test_review_submission.py:13 | Reviews | contract test
C21 | Merge không được thay thế review marker, PR, repository, workflow hoặc project đã ghi trong yêu cầu gốc. | src/backend/modules/verification/domain/merge.py:18 | test_merge_worker.py:84 (kịch bản merge) | Mediate/merge | contract test
C22 | Preflight dùng để merge phải khớp revision, SHA, profile, digest, branch và release policy hiện hành. | A:63 | test_merge_worker.py:84 (kịch bản merge) | Mediate/merge | contract test
C23 | Ngay trước Git write phải kiểm tra lại approval. | A:80 | test_merge_worker.py:84 | Mediate/merge | contract test
C24 | Chỉ công nhận squash commit có SHA đầy đủ, đúng một parent là base đã duyệt và đúng tree. | src/backend/modules/verification/domain/merge.py:29 | test_merge_worker.py:84 | Evidence | contract test
C25 | Chỉ hoàn tất merge sau khi đối chiếu tip và tree trên Git provider. | A:99 | test_merge_worker.py:84 | Mediate/merge | contract test
C26 | Marker hoàn tất task phải gắn đúng revision và commit, marker kế thừa hoặc nhiều marker bị từ chối. | tests/system/test_task_commit.py:85 | test_task_commit.py:85 | Mediate/verification | contract test
C27 | Stale finalize không thay đổi session counters. | R:256 | test_mp12_limits.py:273 | Workflows | contract test
C28 | Intent dispatching phải bền vững trước khi gọi Git. Mất response thì reconcile qua quan sát, sau năm lần chưa xác nhận thì blocked. | A:82, A:89, A:93 | test_merge_worker.py:84 | Mediate/merge | contract test
C29 | Promotion chỉ từ integration khi main vẫn trỏ base đã duyệt và chưa ở trạng thái promoting. | A:101 | test_merge_worker.py:84 | Mediate/merge | contract test
C30 | External Actions chỉ nhận quyền merge ở mode direct. | A:84 | test_merge_worker.py:84 (luồng merge chung) | Policies | contract test
C31 | Credential catalog chỉ có pending, active hoặc failed. | 031_github_catalog.sql:11 | không có | Mediate/credentials | DB constraint
C32 | Binding credential cũng chỉ có pending, active hoặc failed. | 031_github_catalog.sql:26 | không có | Mediate/git_providers | DB constraint
C33 | Preflight ID dài 1–128 ký tự trong alphabet quy định, duy nhất trong project/workflow. Cùng replay không tạo run khác. | 019_preflight_runs.sql:4, 019_preflight_runs.sql:15, Q:20 | test_preflight.py:159 (retry) | Dispatch | DB constraint
C34 | Preflight mới ở queued. Các trạng thái hợp lệ là queued, running, finished. | 019_preflight_runs.sql:10 | không có | Dispatch | DB constraint
C35 | AES-GCM của vault Git cũ xác thực project, credential ID, host và version trong AAD. Đổi một thành phần làm giải mã thất bại. | src/backend/modules/access/infrastructure/credential_vault.py:112, :217 | test_credential_vault.py:34, :140 | Mediate/credentials | contract test
C36 | Luồng đọc review có thể ghi nhận comment của tác giả dưới trạng thái self_reviewed nếu được bật rõ ràng, đúng allowlist, head và marker. | src/backend/modules/verification/infrastructure/github_review.py:223 | src/backend/modules/verification/tests/infrastructure/test_github_review.py:97 | Reviews | domain model
C37 | Auto Merge từ chối self_reviewed hoặc changes_requested, đòi status approved cùng tối thiểu một approved review; D14 giữ danh tính reviewer độc lập ngay cả với người dùng cá nhân. | src/backend/modules/verification/domain/merge.py:22 | test_merge_worker.py:84 (luồng merge) | Policies | contract test
C38 | Khi nhiều binding cùng repository, owner của credential bên này không được là reviewer bên kia, và ngược lại. | V:231, tests/system/test_github_vault.py:117 | test_github_vault.py:117 | Mediate/credentials | contract test
