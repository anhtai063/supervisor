# Danh mục dữ liệu hệ thống cũ

Phạm vi gồm production và staging. Các vị trí bên dưới là dấu vết trong working tree, chưa xác minh cấu hình đang chạy. Không mở tệp môi trường, kho bí mật, nội dung Git, bản sao lưu hay log.

| Dữ liệu và vị trí | Môi trường | Thành phần ghi → đọc | Nhạy cảm | Thu hồi hoặc xóa sau cutover, khi PO duyệt danh sách D9 |
|---|---|---|---|---|
| Bare clone, checkout và worktree dưới setup root, vị trí thực theo project/profile | Cả hai | setup/preflight → verifier, reviewer, merge worker | Cao, gồm lịch sử source | Ngừng job và khóa truy cập trước, đối chiếu worktree dùng chung rồi duyệt xóa từng clone |
| Release ứng dụng, ví dụ /opt/supervisor-<môi trường>/releases/ và checkout /home/agent/supervisor/src | Cả hai, mẫu trong deploy/README.md:22 và deploy/supervisor.service:11 | deploy → service | Cao, code và cấu hình | Ngừng service, xác nhận release phục hồi trước khi dọn |
| PostgreSQL, gồm project, bằng chứng, audit, báo cáo, session, credential mã hóa | Cả hai, instance/database thực chưa xác minh | API, worker → API, worker, quản trị | Rất cao | Thu hồi session và role, cô lập DB cũ, duyệt xóa cả bản sao |
| PAT Git và metadata, migration 014_git_credentials.sql và 030_github_vault.sql; khóa giải mã riêng của worker | Cả hai theo khả năng runtime; tài liệu kiến trúc §5 ghi production trống danh mục PAT tại thời điểm khảo sát trước | Admin → vault → worker | Bí mật | Thu hồi PAT tại Git provider, nhập PAT mới ở Mediate, xử lý ciphertext và khóa riêng theo D9 |
| GitHub App private key, review token, merge PAT; ví dụ /srv/supervisor/credentials/github-review.pem và /etc/supervisor-merge/merge.pat | Theo deploy/github-review.md:37,244; vị trí từng môi trường chưa xác minh | Admin → review/merge worker → GitHub | Bí mật | Thu hồi ở issuer, sau đó xóa file, tham chiếu và bản sao được duyệt |
| File môi trường API/setup và merge, tham chiếu DB, credential dịch vụ | Cả hai theo mẫu deploy/supervisor.service:12 và deploy/supervisor-merge-worker.service:11 | Deploy → service qua systemd | Bí mật | Xoay từng credential ở issuer, thu hồi quyền đọc và dọn file cũ |
| `SUPERVISOR_POSTGRES_DSN`, `SUPERVISOR_ADMIN_SECRET`, `SUPERVISOR_VAULT_KEYS` trong cấu hình dịch vụ (deploy/README.md:3,75,419) | Hai môi trường, nguồn cấp thực chưa xác minh | Quản trị → API/vault | Bí mật, gồm quyền DB và khóa giải mã | Xoay mật khẩu ở DB, vô hiệu hóa đăng nhập cũ, chỉ hủy phiên bản khóa sau khi chốt xử lý các backup cần giải mã |
| Token agent/reviewer theo project trong client hoặc cấu hình worker, digest trong PostgreSQL (deploy/README.md:201,250 và 001_project_registry.sql:16) | Hai môi trường | Quản trị cấp → client/worker dùng với MCP, API đối chiếu digest | Bí mật | Thu hồi credential theo project, kết thúc session và gỡ token khỏi client đã ghép |
| Secret ký callback theo đường dẫn `SUPERVISOR_CHANGE_REVIEW_SECRET_FILE` và credential GitHub Actions nếu bật (deploy/github-review.md:148,218) | Cấu hình tích hợp tùy môi trường, chưa xác minh bật ở đâu | Quản trị → adapter change review/CI | Bí mật | Thu hồi ở hai đầu và đối chiếu callback đang chờ |
| LLM provider, cấu hình và API key, 023_reviewer_provider.sql; luồng ra qua reviewer_provider_proxy.py và reviewer_worker.py | Cả hai có đường code; provider đích, lịch sử gọi và retention thực tế chưa xác minh | Admin cấu hình → reviewer → provider mô hình; kết quả về reviewer | Rất cao, có thể gồm nội dung review từ source/snapshot và prompt | Tắt tích hợp, thu hồi key; yêu cầu provider xử lý lịch sử theo chính sách đã xác nhận |
| Git provider (GitHub), remote repo, PR, marker, review, CI và merge receipt | Cả hai; §5 ghi staging có merge thử, production dùng GitHub App | Worker ↔ Git provider; reviewer/CI đọc PR | Cao, source và metadata ngoài hệ thống | Thu hồi quyền App/PAT; quyết định riêng về retention PR, Git objects và CI artifacts ở provider |
| Workspace build/test, snapshot theo SHA và output tạm, cache dependency/toolchain và artifact đã duyệt (/srv/approved-artifacts là ví dụ deploy/environment-catalog.md:15) | Hai môi trường, đường dẫn thực chưa xác minh | Setup/executor/reviewer → build/test và verifier | Cao, có thể chứa source, stdout, binary | Đợi job kết thúc, phân biệt cache dùng chung, workspace riêng và artifact còn được tham chiếu trước khi duyệt dọn |
| Log của API, worker, journal và khả năng chuyển tiếp log bên ngoài | Hai môi trường, đích forward chưa xác minh | Service/systemd → vận hành và collector nếu bật | Cao | Chốt retention với vận hành; xử lý bản sao ở collector |
| Backup PostgreSQL/WAL, snapshot volume, dump, backup ngoài máy; SQLite lịch sử qua modules/ops/infrastructure/sqlite_snapshot.py | Hai môi trường, sự tồn tại và vị trí từng bản chưa xác minh | DBA, backup agent hoặc ops → phục hồi | Rất cao | Đối chiếu catalogue, retention và các bản immutable trước khi PO duyệt hết hạn/xóa |

## Số repo Git duy nhất

Hồ sơ vận hành ngày 16/12 cung cấp thêm các vị trí cụ thể. Đây là bằng chứng lịch sử. Sự tồn tại hiện tại và retention của từng bản vẫn **chưa xác minh**.

| Vị trí | Môi trường | Ghi → đọc | Nhạy cảm | Xử lý sau này |
|---|---|---|---|---|
| `/var/backups/supervisor-production/before-361c421d7f95.dump` (docs/refactor/backend-architecture-review-2026-12-12.md:524) | Production | DBA sao lưu trước khi nâng schema → người có quyền phục hồi | Rất cao, toàn bộ DB tại thời điểm dump | Kiểm kê snapshot và bản sao ngoài máy, chỉ xóa danh sách PO đã duyệt |
| `~/supervisor-deploy/{production,staging}/{packages,patches,archive}` và `~/supervisor-deploy/archive/packages/` (deploy/README.md:10–24) | Cả hai, thư mục lịch sử có gói chưa rõ môi trường | Người triển khai → công cụ phát hành | Cao, gói có thể chứa source | Gán chủ sở hữu, kiểm tra phụ thuộc rollback rồi xin duyệt từng gói |

Đối chiếu số bản lưu với biên bản tại `docs/refactor/backend-architecture-review-2026-12-12.md:529`. Bên ghi clone là setup job (`src/backend/modules/onboarding/infrastructure/setup_jobs.py:324`), verifier dựng bản chạy (`src/backend/modules/verification/application/verifier.py:251`), reviewer có thể nhận snapshot (`src/mcp_tool/reviewer/reviewer_worker.py:114`).

Tài liệu kiến trúc §5 ghi production **2 bare + 0 checkout**, staging **10 bare + 3 checkout**. Đây là số bản lưu có dữ liệu. **Repo duy nhất production: chưa xác minh. Repo duy nhất staging: chưa xác minh.** Cùng một upstream có thể có nhiều bare clone độc lập, một checkout có thể dùng gitdir ngoài. Hai repo có cùng HEAD cũng có thể là fork.

Chạy riêng trên từng môi trường bằng tài khoản chỉ đọc. Đặt ROOT thành thư mục setup/workspace đã được vận hành xác nhận; lặp lại cho mọi volume. Lệnh chỉ liệt kê gitdir ứng viên, không in URL hoặc đọc .git/config.

~~~sh
find "$ROOT" -xdev \( -name .git -o -type f -name HEAD \) -print
~~~

Vận hành đối chiếu mỗi ứng viên với project/profile qua catalogue chỉ chứa **provider instance và repository ID bất biến**. Tạo TSV không header, một dòng mỗi clone đã xác minh, chỉ hai cột này. Dùng lệnh sau riêng cho production và staging sau khi mọi clone đã được gán. Không đếm thư mục release của ứng dụng vào repo project. Báo riêng clone không gán được thay vì đoán.

~~~sh
LC_ALL=C sort -u repo-identities.tsv | wc -l
~~~

## Xác minh phần còn thiếu

Trên mỗi host dùng các lệnh chỉ đọc bên dưới. Không dùng systemctl cat, env, git remote -v hoặc in DSN. Lệnh PostgreSQL dùng phiên local peer đã cấp quyền đọc catalogue.

~~~sh
systemctl show supervisor supervisor-setup-worker supervisor-merge-worker -p User -p WorkingDirectory -p EnvironmentFiles -p StandardOutput -p StandardError
systemctl list-timers --all --no-pager
journalctl --disk-usage
findmnt -rn -o TARGET,FSTYPE
psql -X -d postgres -Atc "SELECT datname FROM pg_database WHERE NOT datistemplate"
find "$BACKUP_ROOT" "$CACHE_ROOT" "$WORKSPACE_ROOT" -maxdepth 1 -mindepth 1 -printf '%y %f\n'
~~~

Cần cấp bảng ánh xạ clone với ID provider, danh sách mount và storage root, quyền xem catalogue backup ngoài máy, cấu hình retention và thống kê đích egress đã loại payload/header. Đối chiếu các đích Git, LLM, registry tải dependency và log collector theo từng môi trường; kiểm tra bằng catalogue hoặc thống kê hostname đã lọc, không mở raw request. Các lệnh trên không chứng minh vắng dữ liệu ở volume hoặc dịch vụ chưa được cấp quyền.
