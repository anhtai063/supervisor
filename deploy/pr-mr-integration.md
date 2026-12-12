# Quy trình PR/MR và cổng merge cho Supervisor

Trạng thái: đề xuất chờ PO chốt cơ chế tích hợp và quyền thực thi. Áp dụng cho
Supervisor và các team tích hợp theo quy ước từng project. Quyền quyết định
và hard rules tiếp tục theo [R7](../src/backend/DECISIONS.md).

## Quy trình và bằng chứng

| Bước | Chủ thể | Điều kiện chuyển bước |
| --- | --- | --- |
| Push và preflight | Developer dùng token agent của project | Chọn nhánh theo quy ước project. Gọi `start_preflight` với workflow, nhánh, SHA đầy đủ và request ID. Chờ PASS từ `get_preflight_status` cho đúng SHA và verifier profile. Đổi SHA hoặc profile thì tạo request mới. |
| Liên kết PR/MR | Developer mở PR/MR. Supervisor đối chiếu với dữ liệu provider và preflight đã lưu | Gắn ID repository và PR/MR với project, workflow, task, revision tiêu chí task, source branch, head SHA, target branch, base SHA và request ID preflight. Đối chiếu repository đích và source với cấu hình workflow đã duyệt. |
| Review | Reviewer có quyền của project | Xem diff của head so với nhánh đích tại base đã ghi nhận và tiêu chí task. Reject trả task về developer cùng nhận xét. Approve gắn với revision đang xem và mở bước deploy test. Verdict R7 giữ nguyên hiệu lực trong workflow của nó. |
| Deploy test | Người hoặc hệ thống đã được project ủy quyền | Build và deploy đúng revision tích hợp đã định danh. Ghi nhận integration SHA hoặc Git tree, digest bất biến của artifact, fingerprint cấu hình build có ảnh hưởng và ID deployment trên môi trường test của project. |
| QA | QA có quyền của project | Xác nhận trên đúng deployment đang phục vụ. Ghi ID deployment, digest artifact, revision tích hợp và kết quả. Khi deployment bị thay thế hoặc artifact đổi, xác nhận lại revision thực sự đang chạy. |
| Merge | Người có quyền merge theo chính sách của repository | Cổng merge chỉ đạt khi preflight, review, deployment và QA khớp cùng PR/MR và revision hiện hành. Merge xong ghi SHA kết quả và chuyển sang chờ deploy production. |

[Hợp đồng preflight hiện hành](preflight.md) kiểm tra quyền project, branch
membership và fingerprint của verifier profile. Tại lúc liên kết và lúc đánh giá
cổng merge, đọc lại head/base từ provider và đối chiếu kết quả lưu trong
Supervisor với profile hiện hành. Dùng ID repository bất biến của provider
và host đã đăng ký để định tuyến. Dữ liệu từ event và lời khai của developer
cần được đối chiếu với API provider và scope đã xác thực. Mỗi project dùng
workspace, verifier profile, môi trường test và credentials đã được cấp riêng.

### Khi bằng chứng hết hiệu lực

- Head SHA mới yêu cầu preflight mới rồi review, deploy và QA cho revision mới.
  Nếu profile thay đổi, chạy lại preflight. Chạy lại build/deploy và QA nếu thay
  đổi profile ảnh hưởng artifact hoặc môi trường đã xác nhận.
- Đổi target branch hoặc base làm thay đổi diff yêu cầu review lại. Đổi base
  làm thay đổi nội dung tích hợp yêu cầu build/verify, deploy và QA lại.
  Pilot dùng cách bảo thủ là làm mới toàn bộ bằng chứng review và tích hợp
  khi base đổi. Nếu team cập nhật nhánh làm việc theo base và tạo head SHA mới,
  preflight của head cũ hết hiệu lực.
- Retarget, đóng hoặc đổi nguồn PR/MR làm mất hiệu lực các xác nhận đã gắn
  với revision cũ. STOP, kết quả thiếu hoặc nguồn evidence không truy cập
  được giữ gate ở trạng thái chưa đạt.
- Dùng một revision bất biến cho từng bộ head/base/task. Ghi sự kiện theo
  khóa idempotency và kiểm tra revision khi ghi. Event trùng hoặc đến muộn
  không được khôi phục PASS của revision đã cũ. Xác thực webhook, đối chiếu
  lại với provider, kiểm tra trạng thái cuối trước khi công bố kết quả.

## Phương án tích hợp

| Phương án | Khả năng thực thi | Hạn chế và điều kiện |
| --- | --- | --- |
| Checklist do maintainer kiểm tra | Dùng ngay cho chạy thử nghiệp vụ. Supervisor cung cấp evidence, người được phân quyền đối chiếu và thực hiện merge. | Phụ thuộc thao tác thủ công. Head/base có thể đổi giữa lúc đọc và lúc merge. Chỉ phù hợp để khảo sát luồng và xác nhận chất lượng evidence. |
| GitHub App và required check trong ruleset | App đọc PR và review, công bố check với danh tính riêng. Ruleset yêu cầu PR, bảo vệ nhánh đích, bắt buộc check từ App dự kiến và yêu cầu nhánh cập nhật. | Check theo SHA có thể bị dùng chung khi nhiều PR dùng cùng SHA. Cần chứng minh check bắt buộc được đánh giá trên revision tích hợp đúng PR. Nếu provider không cô lập được context thì để gate đóng khi định danh mơ hồ. Kiểm thử direct push, bypass, đổi base và stale approval trên repo pilot. |
| GitLab External Status Check | Dùng callback ở cấp MR, bật **Status checks must succeed** trên nhánh được bảo vệ và gửi kết quả cho head SHA hiện hành. | Cần GitLab Ultimate. Head SHA chưa đủ để ràng buộc base hoặc artifact tích hợp. Cần verify lại base hiện hành và chứng minh rule xử lý thay đổi base trong repo pilot. |
| GitLab CI do project kiểm soát | Dùng **Pipelines must succeed** và job bắt buộc kiểm tra evidence Supervisor trên MR hoặc merged result. | Cấu hình job và quyền công bố kết quả phải do nguồn tin cậy kiểm soát. Phải kiểm thử trường hợp job bị bỏ qua, pipeline rỗng hoặc mã trong MR thay đổi cấu hình gate. Merged results và merge trains có yêu cầu tier riêng. |
| Merge queue / merge train | Provider xét kết quả tích hợp có cả các thay đổi đứng trước trong hàng đợi. | Phải xác minh lại đúng revision của nhóm hoặc train, kể cả khi nhóm được dựng lại. Việc provider tự merge sau khi check đạt cần PO chốt quyền. Thiếu evidence QA cho revision nhóm thì gate vẫn đóng. |

Nguồn: [GitHub rulesets](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/available-rules-for-rulesets),
[GitHub required status checks](https://docs.github.com/en/pull-requests/how-tos/merge-and-close-pull-requests/troubleshooting-required-status-checks),
[GitLab external status checks](https://docs.gitlab.com/user/project/merge_requests/status_checks/),
[GitLab merged results pipelines](https://docs.gitlab.com/ci/pipelines/merged_results_pipelines/),
[GitLab merge trains](https://docs.gitlab.com/ci/pipelines/merge_trains/).

## Đề xuất pilot

Chọn **GitHub App phát required check, deploy test và merge do người đã có
quyền thực hiện**. Supervisor đánh giá chuỗi bằng chứng. GitHub chặn merge ở
nhánh đích. Cấp cho App quyền đọc metadata cần thiết và ghi check trong
repository pilot. Dùng nhánh làm việc đã cập nhật từ base và một revision tích
hợp có thể đối chiếu với artifact đã qua QA. Trước khi bật bắt buộc, thử trường
hợp cùng SHA xuất hiện ở hai PR, retarget, base đổi, force-push, replay
webhook, STOP, truy cập chéo project và nguồn check ngoài App. Đánh giá nguy cơ
head/base đổi giữa lúc kiểm tra và lúc merge bằng bài test trên provider.
Nếu ruleset của repository pilot không giữ được ràng buộc này, giữ pilot ở chế
độ quan sát và đánh giá cổng theo revision tích hợp hoặc queue với PO.

Nếu project pilot đặt trên GitLab Ultimate, thử external check theo MR trước.
Với tier khác, xác minh khả năng bắt buộc job từ pipeline tin cậy và kiểm tra
revision tích hợp. Kết quả pilot quyết định adapter nào được bật và cơ chế nào
đủ mạnh cho từng project. Team giữ quyền chọn nhánh làm việc phù hợp quy ước
của project.

PO cần chốt provider và repository pilot, cơ chế gate, và quyền tự động
deploy test hoặc merge nếu muốn cấp thêm. Việc deploy production theo quy
trình vận hành hiện hành.
