# 0.6 — Các phụ thuộc cần giữ khi tách test

## Import private

40 lượt ở 12 file nếu tính cả conftest. Nếu chỉ xét hai đầu đều là test_*.py thì có 39 lượt ở 11 file. [Bằng chứng](private-imports.csv).

| Bên dùng | Dòng và nguồn |
|---|---|
| [test_connector_api.py](../../../tests/test_connector_api.py) | 13 `tests.test_management_api._login`, 13 `tests.test_management_api._register` |
| [test_environment_profiles.py](../../../tests/test_environment_profiles.py) | 14 `tests.test_management_api._login`, 14 `tests.test_management_api._register`, 15 `tests.test_setup_jobs._setup` |
| [test_merge_worker.py](../../../tests/test_merge_worker.py) | 20 `tests.test_management_api._login`, 20 `tests.test_management_api._register` |
| [test_mp12_shutdown.py](../../../tests/test_mp12_shutdown.py) | 19 `tests.conftest._free_port` |
| [test_portal_activation.py](../../../tests/test_portal_activation.py) | 10 `tests.test_management_api._register` |
| [test_release_policy.py](../../../tests/test_release_policy.py) | 13 `tests.test_management_api._login`, 13 `tests.test_management_api._register` |
| [test_review_workflow.py](../../../tests/test_review_workflow.py) | 19 `tests.test_management_api._login`, 19 `tests.test_management_api._register` |
| [test_setup_cancel_invalidate.py](../../../tests/test_setup_cancel_invalidate.py) | 11 `tests.test_management_api._login`, 11 `tests.test_management_api._register`, 12 `tests.test_setup_jobs._jobs`, 12 `tests.test_setup_jobs._setup`, 12 `tests.test_setup_jobs._steps`, 16 `tests.test_management_api._client` |
| [test_setup_job_cancel_running.py](../../../tests/test_setup_job_cancel_running.py) | 21 `tests.test_management_api._login`, 21 `tests.test_management_api._register`, 22 `tests.test_setup_cancel_invalidate._anonymous`, 22 `tests.test_setup_cancel_invalidate._cancel`, 22 `tests.test_setup_cancel_invalidate._queue`, 22 `tests.test_setup_cancel_invalidate._revisions`, 23 `tests.test_setup_jobs._jobs`, 23 `tests.test_setup_jobs._setup`, 23 `tests.test_setup_jobs._steps` |
| [test_setup_job_limits.py](../../../tests/test_setup_job_limits.py) | 23 `tests.test_management_api._login`, 23 `tests.test_management_api._register`, 24 `tests.test_setup_cancel_invalidate._queue`, 25 `tests.test_setup_jobs._jobs`, 25 `tests.test_setup_jobs._setup`, 25 `tests.test_setup_jobs._steps` |
| [test_setup_jobs.py](../../../tests/test_setup_jobs.py) | 15 `tests.test_management_api._client`, 15 `tests.test_management_api._login`, 15 `tests.test_management_api._register` |
| [test_setup_worker.py](../../../tests/test_setup_worker.py) | 14 `tests.test_setup_jobs._jobs`, 14 `tests.test_setup_jobs._setup`, 14 `tests.test_setup_jobs._steps` |

## Can thiệp vào src

[26 vị trí setattr](private-patches.csv) gồm 18 lần thay hàm hoặc phương thức (17 monkeypatch.setattr và một patch.setattr ở test_sqlite_pg_rehearsal.py:68), 8 lần thay hằng. Đây là tham chiếu trực tiếp tới chi tiết triển khai. Phép gán trực tiếp và mã trong chuỗi không thuộc số này.

| File | Dòng và đích theo tên cục bộ |
|---|---|
| [test_cli_review.py](../../../tests/test_cli_review.py) | 93 `cli.infrastructure._git`, 186 `cli.infrastructure._git` |
| [test_isolated_executor.py](../../../tests/test_isolated_executor.py) | 390 `v._git`, 580 `v._run`, 622 `isolated_executor._rmdir`, 624 `CgroupRun._members`, 738 `isolated_executor._write`, 765 `isolated_executor._write`, 770 `CgroupRun._members` |
| [test_r13.py](../../../tests/test_r13.py) | 48 `Verifier._run` |
| [test_r15.py](../../../tests/test_r15.py) | 54 `Verifier._git`, 94 `verifier._run` |
| [test_setup_job_cancel_running.py](../../../tests/test_setup_job_cancel_running.py) | 264 `setup_jobs._TERM_GRACE_SEC`, 265 `setup_jobs._CANCEL_POLL_SEC` |
| [test_setup_job_limits.py](../../../tests/test_setup_job_limits.py) | 131 `setup_jobs._TERM_GRACE_SEC`, 182 `setup_jobs._CANCEL_POLL_SEC`, 183 `setup_jobs._TERM_GRACE_SEC` |
| [test_sqlite_pg_rehearsal.py](../../../tests/test_sqlite_pg_rehearsal.py) | 68 `rehearsal._read_mirror` |
| [test_storage.py](../../../tests/test_storage.py) | 681 `verifier._run` |
| [test_verifier.py](../../../tests/test_verifier.py) | 127 `v._run`, 150 `v._run`, 252 `v._verify_unlocked` |
| [test_verifier_abort.py](../../../tests/test_verifier_abort.py) | 104 `verifier_execution._REAP_SEC`, 217 `v._run`, 238 `verifier_execution._RETRY_CLEANUP`, 239 `verifier_execution._CLEANUP_RETRY_SEC` |

[Import qua trung gian](reexports.csv) có 10 lượt trong 9 file. Ví dụ test_rules.py:4 lấy VerifyResult từ Verifier thay vì policy.domain.verify_result. Các tên khác gồm ManagedReportConflict, ManagedReportRecord, ManagedPrincipal và QueueFull. Xem [đường import cụ thể](test-imports.csv) và [chủ thể assertion](CLASSIFICATION.md) để phân biệt truy cập nội bộ với phối hợp cần thiết. Import tên không có dấu gạch dưới vẫn có thể gắn test với cấu trúc bên trong module.

## Điều kiện ẩn theo môi trường

[signals.csv](signals.csv) ghi file, dòng, scope và biểu thức. Bảng sau chỉ gồm test, không tính nhánh os.name trong gitrepo.py:42. Đọc DSN ở cấp module có thể ảnh hưởng collection. Kiểm tra OS có thể chỉ chọn cách chạy.

| File | Dòng và loại |
|---|---|
| [test_accounts.py](../../../tests/test_accounts.py) | 42 DSN |
| [test_cancellation_recovery.py](../../../tests/test_cancellation_recovery.py) | 63 OS |
| [test_credential_vault.py](../../../tests/test_credential_vault.py) | 9 DSN, 91 DSN |
| [test_desktop_connector.py](../../../tests/test_desktop_connector.py) | 166 OS |
| [test_environment_profiles.py](../../../tests/test_environment_profiles.py) | 82 OS |
| [test_isolated_executor.py](../../../tests/test_isolated_executor.py) | 16 OS, 136 DSN, 166 OS, 649 OS, 821 OS, 836 OS |
| [test_managed_mcp.py](../../../tests/test_managed_mcp.py) | 17 DSN |
| [test_managed_report_storage.py](../../../tests/test_managed_report_storage.py) | 13 DSN |
| [test_managed_workflow_e2e.py](../../../tests/test_managed_workflow_e2e.py) | 36 DSN |
| [test_management_accounts_api.py](../../../tests/test_management_accounts_api.py) | 24 DSN |
| [test_management_api.py](../../../tests/test_management_api.py) | 19 DSN |
| [test_management_git_credentials_api.py](../../../tests/test_management_git_credentials_api.py) | 25 DSN |
| [test_management_login_throttle.py](../../../tests/test_management_login_throttle.py) | 23 DSN, 60 DSN, 75 DSN |
| [test_mcp_pytest_diagnostics.py](../../../tests/test_mcp_pytest_diagnostics.py) | 120 DSN |
| [test_mp12_acceptance.py](../../../tests/test_mp12_acceptance.py) | 23 DSN |
| [test_mp12_shutdown.py](../../../tests/test_mp12_shutdown.py) | 256 OS, 323 OS |
| [test_preflight.py](../../../tests/test_preflight.py) | 22 DSN, 62 DSN |
| [test_project_registry.py](../../../tests/test_project_registry.py) | 16 DSN |
| [test_setup_https_e2e.py](../../../tests/test_setup_https_e2e.py) | 61 OS |
| [test_setup_job_cancel_running.py](../../../tests/test_setup_job_cancel_running.py) | 16 DSN, 239 OS |
| [test_setup_job_limits.py](../../../tests/test_setup_job_limits.py) | 17 DSN, 27 OS |
| [test_sqlite_pg_rehearsal.py](../../../tests/test_sqlite_pg_rehearsal.py) | 17 DSN |
| [test_verifier_abort.py](../../../tests/test_verifier_abort.py) | 23 OS, 24 OS |

- Có 21 điểm đọc DSN trong 17 file và 15 lần kiểm tra os.name trong 9 file. test_mp12_limits và test_mp12_shutdown còn dùng DSN từ test_mp12_acceptance.py:23. test_storage.py:578 đọc biến trong chuỗi mã. Hai guard ở test_setup_job_cancel_running.py:16 và test_setup_job_limits.py:17 không chứng minh mọi ca trong file đều cần DB. Chưa thấy getfixturevalue trực tiếp. 46 vị trí skip trong 26 file không cho biết số ca sẽ skip.
- [schema_dsn](../../../tests/test_management_api.py#L18) chỉ kiểm tra có DSN, tạo schema mgmt theo UUID, đặt search_path rồi DROP SCHEMA CASCADE. Không chặn nhầm DB theo tên hoặc host. Phải xác minh đích thực sự là DB thử nghiệm riêng có hậu tố _test trước khi chạy.
- [conftest](../../../tests/conftest.py#L12) nhập Bootstrap và fixture từ test nghiệp vụ, lọc SUPERVISOR_/LLM_ và đổi cwd theo test. [git](../../../tests/gitrepo.py#L45) đặt danh tính và nhánh main nhưng vẫn kế thừa cấu hình hệ thống và người dùng, kể cả core.autocrlf và hook.
- [_free_port](../../../tests/conftest.py#L40) đóng socket trước khi tiến trình khác bind. Có khoảng tranh chấp ở test_mp12_shutdown.py:231,342. Đối chiếu listener giữ mở ở test_desktop_connector.py:211. Chế độ -I ở dòng 171 còn đòi dependency như tomlkit có trong môi trường con.
- Trong test_*.py có 40 lời gọi sleep ở 20 file (19 time, 21 asyncio), 68 lần đọc đồng hồ thực hoặc đo thời gian ở 15 file và 20 vị trí gọi tiến trình trực tiếp ở 13 file. Còn có Git qua helper, script con và tiến trình do sản phẩm tạo. Xem [ma trận tài nguyên](FIXTURES.md) và [rủi ro đã biết](../baseline.md#L14) ở test_verifier_abort.py:183–221. Chưa kết luận flaky.
- [Giới hạn setup](../../../tests/test_setup_job_limits.py#L153) thử cấp phát 1 GiB dưới giới hạn 256 MiB và có vòng lặp CPU. [Cgroup](../../../tests/test_isolated_executor.py#L832) có phép đối chứng 400 MiB rồi giới hạn 128 MB, thử 64 tiến trình con với trần 24. Chưa có đo đạc RAM thực tế.
- [Preflight](../../../tests/test_preflight.py#L168) có nhánh thay wrap_command nếu thiếu scope mà cấu hình không bắt buộc. Một kết quả pass theo nhánh này chưa chứng minh namespace hoạt động.
