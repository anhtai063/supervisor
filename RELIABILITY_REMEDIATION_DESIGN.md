# Supervisor — Thiết kế khắc phục độ tin cậy

**Trạng thái: Đề xuất trình PO · 04/12/2026**

Đề xuất dùng SQLite trên đĩa cục bộ làm nguồn dữ liệu chính, cấp định danh bền vững cho từng yêu cầu, và chỉ cho phép `all_done` khi đủ bằng chứng kiểm chứng từng task. R1–R4 thuộc Supervisor. R5 thuộc sample-pilot và cần một đợt nghiệm thu tích hợp riêng. Các số liệu 10 task, 9 round, gián đoạn T07 và fallback 37,5% lấy từ RCA do người yêu cầu cung cấp. Checkout này thiếu dữ liệu pilot và mẫu số của tỷ lệ fallback, nên báo cáo dùng các số liệu đó làm đầu vào thiết kế, chưa tái dựng timeline hay thống kê nguyên nhân.

## Đối chiếu source

| Khu vực | Hành vi hiện tại và điểm cần xử lý |
|---|---|
| [server.py](src/server.py), [auth.py](src/auth.py) | FastMCP trả chuỗi JSON từ `report_and_wait(summary, commit, test_output="")`. Bearer middleware bảo vệ ASGI. Chữ ký tool thiếu request ID, task ID và endpoint tra cứu. Checkout thể hiện Bearer và STOP. Approval của agent/host và quy trình cấp quyền khi re-verify cần chủ sở hữu xác nhận trước tích hợp. |
| [engine.py](src/engine.py), [state.py](src/state.py), [history.py](src/history.py) | Lock của Engine chỉ có hiệu lực trong tiến trình. State cập nhật trong bộ nhớ rồi thay file, sau đó history append riêng. Hai lỗi ghi có thể bị log rồi vẫn trả verdict. Lần gọi sau terminal mở session mới. Webhook terminal gửi sau khi thả lock, trước khi trả tool. |
| [verifier.py](src/verifier.py) | Chấp nhận 7–40 hex thường, fetch rồi resolve commit, chạy build/test cấu hình trong detached worktree. Timeout build/test thành fail. `TASKS.md` đọc từ worktree sau build/test, vì vậy dữ liệu dùng làm bằng chứng coverage phải được ràng buộc với Git blob của SHA đã resolve. |
| [rules.py](src/rules.py) | STOP → self-report → max rounds → failure/repeat → task kế tiếp → `all_done`. Parser dựa vào checkbox, dòng và text. Danh sách thiếu bằng chứng cho task đã tick vẫn có thể trả `done`. |
| [llm.py](src/llm.py), [prompt](src/prompts/supervisor_system.txt), [engine.py](src/engine.py) | Prompt cho phép `done`, Engine bác. Prompt cấm push main nhưng Safety Validation bác cả từ `push`. Retry một lần khi JSON/schema lỗi. Budget trừ trước mỗi lần gọi, history chỉ tổng hợp usage và giữ trường text đọc được gần nhất, kể cả đề xuất bị bác. `wait_for(to_thread(...))` có thể hết hạn khi thread còn chạy. |
| [config.py](src/config.py), [runbook](src/deploy/README.md), [show_history.py](tools/show_history.py) | Một repo theo cấu hình, `DATA_DIR` giữ hai file, `show_history.py` đọc JSONL và có thể lỗi khi gặp dòng hỏng. Prompt chỉ lấy các trường định danh/verdict từ năm dòng history gần nhất. |

## 1. Architecture Decision Records

| ADR | Quyết định đề xuất | Hệ quả và phương án đã xét |
|---|---|---|
| 01 · R1 | Một SQLite DB cho state, rounds, requests, coverage và ledger. Một service owner trên một host. Dùng rollback journal và `synchronous=FULL` cho pilot, `foreign_keys=ON` mỗi kết nối, bounded busy timeout, transaction ghi ngắn với `BEGIN IMMEDIATE`. | Giữ hai file sẽ cần journal phục hồi riêng. PostgreSQL phù hợp khi cần nhiều host ghi. Chỉ cân nhắc WAL sau khi có số liệu contention và xác nhận bản SQLite, filesystem cùng quy trình backup. [SQLite Transactions](https://sqlite.org/lang_transaction.html) · [SQLite WAL](https://sqlite.org/wal.html) |
| 02 · R2 | Request do server sở hữu sau khi nhận bền vững, có replay/status và fencing. Một worker thực thi trên mỗi repo trong pilot, active queue FIFO bền vững. | Khóa theo SHA đơn thuần gộp nhầm task hoặc re-verification. Sau crash có thể chạy lại phép kiểm chưa checkpoint. Round đã công bố có đúng một bản ghi. |
| 03 · R2 | Outbox trong transaction chốt round, một event ID cho mỗi verdict terminal. Với webhook hỗ trợ dedup, retry cùng event ID. Với endpoint hiện tại chưa xác nhận dedup, dùng một lần gửi ở tầng ứng dụng, kết quả mơ hồ chuyển đối soát thủ công. | Crash giữa claim và gửi có thể bỏ lỡ thông báo ở chế độ một lần gửi. Timeout sau khi receiver đã nhận tạo mơ hồ. Exactly-once đầu cuối cần receiver ghi dedup bền vững cùng side effect. |
| 04 · R3 | Coverage theo manifest có task ID ổn định, workflow/run đã định danh, bằng chứng trực tiếp cho từng task. Bật enforce theo workflow sau dry-run. | Dòng checkbox và quan hệ ancestor chỉ cho biết trạng thái/quan hệ Git. Bằng chứng lịch sử không đủ được phân loại unknown. |
| 05 · R4 | Ledger metadata từng lần gọi và prompt chỉ đề xuất `continue` hoặc `blocked`. Hard rules quyết định terminal trước LLM và giữ Safety Validation. | Phân biệt lỗi gateway, lỗi format, policy rejection và trường hợp chỉ thay instruction. Lưu verdict replay đã xử lý để phục hồi MCP, history và ledger chỉ lưu dữ liệu theo allowlist. |

## 2. Database schema và transaction

Schema logic theo từng Wave. PK kiểu integer cho thứ tự nội bộ, ID API dạng UUID, timestamp UTC, cột SHA canonical lowercase. FK scope chéo dùng khóa ghép hoặc kiểm tra cùng transaction. Trường định danh dựa trên đầu vào đều được validate theo kiểu, độ dài và scope trước khi ghi.

| Bảng | Trường và ràng buộc chính |
|---|---|
| `schema_migrations` | `version PK, checksum, applied_at`. Migration tuần tự, transactional, đối chiếu `PRAGMA user_version`, từ chối schema mới hơn binary hoặc checksum sai. |
| `repositories`, `workflows` | `repo_id PK, config_key UNIQUE, object_format`. `workflow_id PK, repo_id FK, run_key, manifest_digest, policy_version, coverage_mode`, unique `(repo_id, run_key)`. Repo ID cấp từ cấu hình, độc lập đường dẫn checkout hay chuỗi remote URL. |
| `sessions` | `session_id PK, workflow_id FK, session_no, last_round, last_signature, same_count, state, revision, opened_at, closed_at`. Unique `(workflow_id, session_no)`, partial unique một session mở/workflow. |
| `requests`, `request_events` | `request_pk PK, workflow_id FK, caller_scope, request_id, payload_hmac, fingerprint_version, input_sha, canonical_sha, task_id, intent, prior_request_pk FK, state, queue_seq, owner_epoch, lease_until, recovery_count, verdict_json, created_at, updated_at`. Unique `(workflow_id, caller_scope, request_id)`. `request_events(event_id PK, request_pk FK, epoch, from_state, to_state, reason_code, ts)` append-only. |
| `verification_runs` | `verify_id PK, request_pk FK, execution_no, canonical_sha, verifier_profile, manifest_blob_id, status, phase, exit_code, timed_out, signature, duration_ms, started_at, ended_at`. Unique `(request_pk, execution_no)`. Status gồm running, pass, fail, error, interrupted. Snapshot cấu trúc task (ID, revision, checkbox, marker) và dữ liệu quyết định tối thiểu, không lưu raw log. |
| `rounds` | `round_id PK, session_id FK, round_no, request_pk FK nullable, verify_id FK nullable, ts, verdict, rule, source, safe_history_json, origin`. Unique `(session_id, round_no)`, unique request khi có, unique verify khi có. Request nullable cho legacy/R1. Index theo thứ tự `round_id` phục vụ export và recent. |
| `workflow_tasks`, `coverage_evidence` | Task PK `(workflow_id, task_id, task_revision)`, thêm required và trạng thái lifecycle. Evidence FK tới task, verifier và round, có SHA, completion marker, policy/profile và timestamp. Một evidence được chấp nhận cho mỗi round ở pilot. Kiểm tra pass, SHA và scope khớp khi commit, index để tra theo task/revision. |
| `notification_outbox` | `event_id PK, round_id FK UNIQUE, delivery_mode, state, payload_safe, attempts, next_due_at, last_error_code`. Lưu destination alias từ cấu hình và idempotency key chính là event ID. Index `(state,next_due_at)`. |
| `llm_budget_days`, `llm_attempts` | Budget PK `(budget_scope, budget_day)`, có reserved, charged, imported_count. Attempt PK `(request_pk, attempt_no)`, FK budget, có phase, retry_parent, timestamps, safe model alias, usage nullable, outcome, reject_category, filter_version, prompt_version, charge_state. Index theo budget day/outcome. |
| `legacy_imports` | `source_digest PK, imported_at, counts, reconciliation_status, quarantine_manifest`. Quarantine chỉ ghi số dòng, digest và mã lỗi. Snapshot gốc được bảo quản riêng với quyền hạn chế. |

**Biên giao dịch**

1. R1 đọc context/revision rồi kết thúc transaction. Sau I/O, một transaction kiểm revision và chốt round, session counters và history. Khi ghi lỗi, trả lỗi hạ tầng qua MCP, giữ state cũ. R1 bảo toàn budget bằng transaction riêng tương đương `reserve_strong_call`, trước mỗi HTTP call.
2. R2 nhận request, ghi event enqueue rồi commit. Worker claim và chụp context/revision trong transaction riêng. Checkpoint resolve, verifier và LLM bằng các transaction ngắn. Round number dự kiến đến từ session và chỉ tiêu thụ khi chốt. Serialize theo repo, bao gồm thời gian thread/subprocess còn sống. Owner epoch và kiểm revision chặn worker cũ ghi kết quả.
3. Chốt trong một transaction: xác nhận epoch/revision, ghi round, cập nhật session, ghi evidence nếu hợp lệ, lưu verdict replay, terminal event và outbox nếu áp dụng. Đánh giá coverage gồm evidence dự kiến của chính round cuối. Commit xong mới phát MCP verdict. Nếu kết quả commit mơ hồ, đọc request trên kết nối mới; replay nếu đã chốt, còn lại đi recovery.
4. Git, Verifier, LLM, chờ MCP và webhook đều ở ngoài transaction. Outbox claim và ack tách riêng khỏi HTTP. JSONL xuất theo snapshot/high-water mark bằng file tạm rồi thay atomically, hoặc stream theo cursor `round_id` cho collector. Giữ keys cũ và thứ tự round, fields nhạy cảm trước đây xuất null/ẩn theo approve. Collector kiểu `tail -f` cần chuyển sang snapshot hoặc cursor vì thay file đổi inode. `History.recent` lấy năm round từ DB với thứ tự cũ.

## 3. Request lifecycle và recovery

```mermaid
stateDiagram-v2
    [*] --> queued: accept + commit
    queued --> running: claim + epoch
    running --> verified: checkpoint kết quả hoặc skipped
    verified --> ready: hard rules / LLM
    ready --> finalized: commit verdict + round + outbox
    running --> recovering: crash / worker timeout
    verified --> recovering: crash / worker timeout
    ready --> recovering: crash / worker timeout
    recovering --> queued: checkpoint hợp lệ và còn quota
    recovering --> failed: hết quota / cần xử lý vận hành
    finalized --> [*]
    failed --> [*]
```

- Client disconnect, MCP cancellation hoặc deadline của waiter chỉ hủy chờ. Worker do service quản lý tiếp tục, status trả giai đoạn hiện tại. Nếu cancellation xảy ra tại enqueue, client kiểm request ID cũ để phân biệt đã nhận/chưa nhận. Thiết kế pilot chưa bổ sung API hủy công việc. STOP là cơ chế dừng của người dùng.
- STOP giữ ưu tiên trước self-report và max rounds. Check trước công việc và ngay trước chốt, kể cả khi đang trong luồng LLM hoặc recovery. Khi STOP xuất hiện sau một verdict đã chốt, replay vẫn là verdict lịch sử. Status/replay v2 kèm `stop_active` đọc mới và giao thức agent coi STOP đang bật là lệnh dừng trước khi làm task kế. Kiểm tra file có biên quan sát, cần giữ nguyên cơ chế dừng phía agent/host.
- Restart xác nhận owner cũ đã chết và thu dọn process tree/worktree theo hồ sơ execution của Supervisor trước khi giao lại. Lease hết hạn đưa vào recovering, bản thân expiry chưa chứng minh thread hay subprocess đã dừng. Nếu chưa xác nhận cleanup, giữ repo ở trạng thái cần can thiệp. Pilot dùng singleton service lock và epoch DB. Khi worker timeout nhưng vẫn sống, drain hoặc terminate tiến trình thuộc execution trước khi cấp lại repo.
- Recovery dùng cùng request ID, SHA đã pin và checkpoint có cùng config/policy revision. Với input cần dựng lại mà chưa có snapshot an toàn, trả trạng thái `needs_resubmit` trong recovering, xác thực HMAC từ input gửi lại, rồi resume cùng ID. Tách timeout build/test (verifier fail có thể chốt round), timeout transport MCP (chỉ hủy đợi), và timeout worker (recovery). Quota đề xuất một lần recovery tự động cho mỗi request, sau đó lỗi hạ tầng terminal và xử lý theo quy trình được duyệt.
- Một request đã finalized không chạy lại Verifier, mở session, ghi round hay tạo thông báo. Nếu client đã nhận nhưng agent bị gián đoạn trước khi thực hiện chỉ thị, đó là trách nhiệm resume phía R5.

## 4. MCP contract và backward compatibility

Giữ `ping`, endpoint, Bearer và chữ ký/JSON chuỗi của `report_and_wait`. Giữ ưu tiên STOP, `BLOCKED:`, trường `rule/source` của self-report và quy tắc phiên cũ ở workflow legacy. R1 giữ hành vi legacy; R2 cung cấp đảm bảo request lifecycle trên v2. Legacy không gửi ID nên mỗi lần gọi vẫn có thể là một round mới. Công bố rõ giới hạn đó và yêu cầu v2 trước khi enforce coverage.

| Tool đề xuất | Input và output |
|---|---|
| `report_and_wait_v2` | `workflow_id, request_id, summary, commit, test_output="", task_id?, intent="report", prior_request_id?`. Trả JSON envelope có `request_id, status, stop_active`. Khi finalized có `session, round, canonical_sha, result` với verdict/assessment/next_instruction và metadata an toàn. Khi hết deadline chờ trả status hiện tại, client poll. |
| `get_report_status` | `workflow_id, request_id`. Trả envelope cùng shape với trạng thái bền vững. `unknown_request` nếu chưa nhận hoặc ngoài scope. Lỗi dùng mã cố định như `idempotency_conflict`, `invalid_input`, `approval_required`, `storage_unavailable`. Mã lỗi hạ tầng tách khỏi ba verdict nghiệp vụ. |

**Idempotency.** Key gồm repo/workflow, scope caller ổn định và UUID do client tạo, lưu trước lần gọi đầu. Auth hiện có chỉ cho một principal chia sẻ theo cấu hình, nên scope là principal được server cấu hình và giữ qua token rotation. Khi nhiều tenant cần principal thực sự riêng. Fingerprint HMAC theo encoding có version cho task ID, intent, prior ID và nội dung report đã chuẩn hóa, gồm test output. Khóa HMAC nằm ngoài DB và có version để tiếp tục nhận retry sau rotation. Giữ giá trị input SHA đã validate để nhận exact retry ngay cả khi Git tạm lỗi. Với alias khác, resolve ngoài transaction và so với canonical SHA đã pin. Nếu chưa pin, chỉ nhận đúng input gốc; nếu Git thiếu/ambiguous thì trả trạng thái chưa resolve hoặc conflict theo trường hợp, tuyệt đối tránh đổi SHA đã pin. Canonical SHA đến từ commit object duy nhất trong repo cấu hình. V2 pilot giới hạn SHA-1, cho phép hex hoa qua lowercase, giữ fullmatch và giới hạn 7–40; repo SHA-256 cần adapter/test riêng. Nhánh/tag và biểu thức rev tùy ý nằm ngoài contract. STOP/self-report có thể chốt khi chưa resolve.

**Retry và re-verification.** Cùng key, cùng payload replay hoặc theo dõi request đang chạy. Thay payload trả conflict. V2 kiểm trùng report theo workflow, task/revision và canonical SHA trong cùng transaction liên kết SHA, trả ID hiện hữu trong cùng scope hoặc conflict khi một UUID mới trùng mục tiêu. Lần kiểm lại cùng mục tiêu dùng UUID mới với `intent=reverify`, tham chiếu request terminal cũ cùng scope/task/SHA, và qua approval đã áp dụng. Re-verify có round mới, tính quota bình thường. Round đã settled bất biến. Khi workflow terminal, recovery/re-verification cần thao tác reopen được phê duyệt hoặc workflow mới có liên kết, tùy chính sách PO. Thành công trên SHA mới là report mới. Request chưa có SHA dùng UUID làm ranh giới chính.

**Approval.** Status/replay chỉ đọc. Một request mới hoặc re-verify chỉ được claim khi quyền hiện tại cho phép; ghi mã/bản ghi tham chiếu quyết định, không lưu token. Trước auto-recovery xác nhận quyền tiếp tục dưới approval gốc; nếu cơ chế hiện tại cấp theo từng tool invocation hoặc không kiểm được hiệu lực, chuyển trạng thái chờ approval. Không tự chạy thao tác của agent/host thay approval, và không cho LLM quyết định quyền.

## 5. Coverage enforcement

1. Đăng ký workflow với manifest đã duyệt, task ID bền vững như T07, revision theo tiêu chí hoàn thành và tập required. Pilot dùng Markdown parser mở rộng với ID rõ ràng và từ chối ID trùng/thiếu, manifest rỗng chỉ hợp lệ nếu được khai báo/duyệt. Task được thêm, bỏ, đổi tiêu chí hoặc mở lại cần revision/điều chỉnh baseline có audit. Reorder/đổi tiêu đề thuần túy không làm mất ID.
2. Verifier trả kết quả tied với SHA canonical. Coverage đọc snapshot bất biến từ Git blob ở SHA, kiểm hợp đồng manifest và marker hoàn thành tại chính commit được report. Profile lưu danh tính bộ build/test và policy. Client khai task ID chỉ chọn đối tượng kiểm; chỉ Verifier pass cộng marker hợp lệ và scope khớp mới cấp evidence. Pilot yêu cầu một task/round và một completion marker trực tiếp cho task/revision, được chứng minh từ baseline đã duyệt và thay đổi tại commit theo parent policy. Commit chỉ kế thừa marker của T07 phải report SHA hoàn thành T07 để bổ sung evidence.
3. Trước `all_done`, so tập required chạy hiện tại với evidence hợp lệ trong cùng workflow, cùng revision/profile tương thích, marker còn hiệu lực và commit evidence nằm trên lineage của candidate. Git lineage tính ngoài transaction từ SHA bất biến, kèm revision của snapshot dùng để chốt. Descendant chứa thay đổi của task chỉ giúp kiểm lineage cho evidence đã có. T07 thiếu report tạo `coverage_gap` trả `continue` với danh sách task thiếu và hướng dẫn report lại SHA gốc; manifest sai hoặc bằng chứng không thể phục hồi cần `blocked` và người duyệt. Hard rule coverage chạy trước LLM, LLM không đổi kết quả của gate. Giữ quota MAX_ROUNDS, workflow còn thiếu evidence và hết quota đi theo quy trình phê duyệt hiện hành.
4. Pilot chạy với lịch sử tuyến tính và quy ước một task/commit. Merge, squash/rebase làm đổi SHA, cherry-pick, monorepo và issue tracker cần adapter xác định manifest, marker, parent policy và verifier profile. Ví dụ monorepo gắn scope component và bắt buộc test profile đúng component. Merge/squash đa task cần PO chốt evidence riêng cho từng task hoặc workflow quay lại direct report. Audit theo chế độ observe cho adapter chưa được duyệt; workflow khai enforce mà adapter/manifest sai trả blocked. Session đóng/mở là trạng thái chạy; scope evidence là workflow run để không vay coverage của một run khác.

## 6. LLM observability và Safety Validation

- Wave R2 checkpoint bước LLM: khi dispatch có thể đã xảy ra và không xác định được kết quả sau restart, ưu tiên hard-rule fallback cho round đó; tránh gọi lại mù. R4 tạo ledger mỗi lần reserve, gồm các bước `reserved → dispatching → success | transport_error | timeout | invalid_schema | safety_rejected | unknown`. `not_sent` chỉ dùng khi biết chắc chưa dispatch. Tách `budget_denied`, `llm_config`, lỗi dựng prompt, và `skipped_by_rule` ở mức round. Ledger lưu loại lỗi hạ tầng, trạng thái validation, retry index, latency, token count nếu được báo, version prompt/filter. Model lấy từ allowlist, giá trị chưa biết quy thành mã unknown.
- Reserve atomically nếu `reserved + charged + imported_count < limit`. Ghi `dispatching` và chuyển quota từ reserved sang charged trước HTTP. Timeout, lỗi HTTP, JSON invalid và rejection đều tính một lần nếu đã dispatch hoặc không thể xác minh. Chỉ hoàn reserve khi chứng minh chưa gửi. Reconcile hàng ngày theo ledger, phân loại unknown và trị số token thiếu; bổ sung usage muộn chỉ từ nguồn đối soát tin cậy theo attempt ID, không sửa verdict. Mỗi attempt thuộc ngày lúc reserve, recovery qua nửa đêm không chuyển charge. Giữ ngày local server như `date.today()` khi chuyển đổi và chốt timezone rõ ràng trước rollout. Giữ tối đa hai POST/round, retry một lần chỉ cho format/schema như hiện tại, không retry để tìm đường vượt safety.
- Prompt bỏ lựa chọn `done`, đồng bộ lệnh cấm thao tác Git push và toàn bộ giới hạn hiện hành trong `rules._UNSAFE_INSTRUCTION`. Giữ chuẩn hóa Unicode và điều kiện instruction liên quan failure. Chạy parity test trên filter cũ và mới để xác nhận tập rejection được bao phủ. Mã nhóm cố định gồm forbidden_command, credential_access, system_or_scope, path_or_env, test_tampering, verdict_not_allowed, irrelevant_or_empty. Ghi filter version từ bộ pattern/normalizer có version kiểm thử. Dữ liệu repo và report tiếp tục nằm trong khối untrusted, context của task ở SHA đã kiểm cho workflow enforce.
- Ledger, export, diagnostic log và metrics chỉ lưu fields allowlist, không ghi raw prompt/response, rejected text, raw provider exceptions/payload/header, raw log, URL hay secret. Cần replay verdict nên dùng JSON nghiệp vụ đã dựng từ template, mã và trường cấu trúc validated. Nếu cần giữ diễn giải LLM trong live response, phải có hợp đồng rõ rằng persisted verdict là bản đã xử lý và an toàn, mọi text không thể xác minh dùng template; replay dùng đúng bản đã persist. Xóa hai cột preview LLM khỏi export mới hoặc xuất null. Kiểm tương thích nội dung với PO. Redaction trước truncation vẫn áp dụng ở chỗ gửi model, nhưng masking regex một mình không đủ để cam kết lưu free text an toàn.
- Dashboard đo round eligible, attempted, hard-rule fallback hoàn toàn, instruction-only fallback, attempt rejection theo category/version, retry yield, unknown charge và usage thiếu. Công bố mẫu số từng tỷ lệ. Báo cả fallback/eligible và fallback/attempted, tách config/budget denied, tránh so trực tiếp 37,5% khi chưa có mẫu số cùng định nghĩa.

## 7. Migration, backup và rollback

1. Duyệt cửa sổ bảo trì. Dừng intake, drain engine và webhook, dừng service cũ. Snapshot nhất quán hai file dưới quyền hạn chế, ghi checksum, inode/size theo nhu cầu đối soát và cấu hình định danh repo; dùng bản sao fixture cho dry-run. Nếu cả hai file vắng và được xác nhận là cài mới, khởi tạo DB trống; thiếu một file cần đối soát.
2. Import vào DB staging dưới transaction. Kiểm shape/types/ranges, số session/round và thứ tự, terminal semantics, duplicates, state watermark, repeat counters và budget date/count. Tái tạo sessions lịch sử từ history theo bằng chứng sẵn có; state hiện tại từ snapshot sau khi khớp watermark. So lệch tail state/history, dòng JSONL hỏng, budget dị thường, gap hay duplicate đều ghi manifest và chặn cutover đến khi PO/ops duyệt đối soát với nguồn gốc. Không tự tạo round, verdict replay, attempt hoặc delivery record lịch sử. Import history theo allowlist, loại nội dung raw/preview và dùng `origin=legacy`. Legacy budget count áp theo scope/ngày để giữ quota; không tạo attempt giả. Coverage legacy mặc định unknown.
3. Kiểm `integrity_check`, `foreign_key_check`, số dòng hợp lệ/đã cách ly, state và budget, và JSONL tương thích với `show_history.py`. Rehearse restore. Sau ký duyệt, chuyển cấu hình sang DB đã kiểm tra rồi chạy smoke qua fixture hoặc workflow mới được duyệt. Migration idempotent theo digest/version, chặn khởi động khi có import dở. Một backend ghi tại một thời điểm.
4. Dùng SQLite Online Backup API cho snapshot DB, kiểm restore trên bản tách biệt, giữ version/checksum, kiểm quyền và lưu theo retention được duyệt. Với DB đang hoạt động, backup qua API để có snapshot nhất quán. [SQLite Backup API](https://sqlite.org/backup.html)
5. Trước write đầu tiên vào DB có thể quay lại binary/file snapshot cũ. Sau write đầu tiên, ưu tiên rollback binary tương thích với cùng DB. Nếu bắt buộc quay về file, freeze, chụp DB và xuất state/history từ cùng snapshot, đối soát verdict đã trả, hàng chờ và delivery rồi phê duyệt mất chức năng replay/outbox/coverage của binary cũ. Giữ DB để phục hồi v2 về sau và chặn caller v2 trước downgrade. Restore từ backup cũ có thể mất verdict/delivery đã phát sau snapshot, nên cần đối soát trước khi mở intake. PO chốt RPO/RTO và cửa sổ rollback.

## 8. Implementation plan theo Wave

| Wave | Phạm vi và điều kiện chuyển |
|---|---|
| 0 · Design | PO duyệt ADR và các quyết định cuối tài liệu; chuẩn bị synthetic pilot và fixture legacy, xác nhận SQLite/runtime và ownership của approval. |
| 1 · R1 | Repository SQLite thay state/history, transaction finalize, budget counter tương thích, migrator, export, backup/restore drill. Xong khi fixture đối soát và failure injection đạt. |
| 2 · R2 | MCP v2, lifecycle, pin SHA, worker/checkpoint/cleanup, dedup/outbox, kiểm approval. Thử restart và mất response trên fixture. R5 có thể bắt đầu tích hợp trên contract đã chốt tại repo riêng. |
| 3 · R3 | Manifest và evidence, observe coverage trên fixture rồi enforce ở workflow v2 được duyệt. Replay kịch bản thiếu T07 và khôi phục bằng report trực tiếp. |
| 4 · R4 | Attempt ledger, budget reconciliation, prompt/safety parity, metrics và canary. Đo lại fallback theo mẫu số đã chốt trước đánh giá rollout. |
| Tích hợp R5 · sample-pilot | Chủ repo sample-pilot lưu ID trước báo cáo, kiểm verdict/status sau resume, tôn trọng STOP/approval, rồi mới bắt đầu task kế. Supervisor nghiệm thu contract và fixture chung. |

## 9. Regression test matrix

| Phạm vi | Baseline và case cần thêm | Kỳ vọng |
|---|---|---|
| R1 atomicity | `test_engine.py` state restart, history shape, concurrent reports. Inject lỗi giữa insert round và update state, commit mơ hồ, disk full, busy. | Hoặc cả state/round tồn tại hoặc cùng vắng. Write lỗi không phát verdict. `ping` phản hồi trong lúc chạy work dài. |
| R1 legacy | `test_show_history.py` và fixture empty, missing, corrupted, duplicate, lệch watermark, import hai lần, budget qua ngày, export khi writer hoạt động, restore. | Đối soát counts/counters, không import trùng, lỗi dữ liệu đưa vào báo cáo, snapshot parse được. |
| R2 MCP/compat | `test_report_tool.py`, `test_auth.py`, `test_engine.py` cho STOP, BLOCKED, timeout và session rollover. Retry UUID đồng thời, payload conflict, replay terminal, short/full SHA alias và ambiguous SHA, intentional reverify có/thiếu approval. | V1 giữ định dạng và ưu tiên luật; v2 chọn đúng cùng request, chỉ reverify hợp lệ tạo round mới. |
| R2 recovery | Hủy/timeout waiter tại enqueue, verify, LLM, trước commit và sau commit trước response; restart ở từng checkpoint; stale epoch, subprocess còn chạy, STOP xuất hiện giữa vòng. | Lookup/retry đúng, cleanup trước rerun, một verdict/round, STOP được áp lúc chốt hoặc báo qua status. |
| R2 webhook | Crash trước/sau send, mất ACK, duplicate poll/replay, receiver hỗ trợ và không hỗ trợ dedup. | Một outbox event/round, một hiệu ứng ở receiver có dedup. Endpoint cũ chỉ một lần dispatch, trường hợp mơ hồ có thể đối soát. |
| R3 coverage | `test_rules.py`, `test_verifier.py` cộng fixture 10 task/9 report thiếu T07, descendant pass, exact T07 pass, fail/skipped, fake test_output, blob bị build sửa, dup ID, reopen, SHA rewrite và sai workflow/profile. | Chỉ direct evidence hợp lệ được tính; lần chốt cuối có thể dùng evidence của chính nó, `all_done` chỉ xuất hiện khi đủ coverage. |
| R4 LLM | `test_llm.py` hard-rule terminal, invalid JSON retry, timeout, count restart, unsafe/irrelevant. Thêm crash trước/sau dispatch, usage thiếu, late response, Unicode safety parity và sentinel secrets trong DB/log/export. | Ledger phân loại từng attempt, quota chính xác hoặc charged unknown, giữ tập rejection hiện tại, không có raw payload/secret. |
| R5 tích hợp | Ngắt agent tại T07 trước send, trong wait và sau khi server commit. | Agent tiếp tục từ ID đã lưu hoặc gửi lại đúng report; chỉ làm task kế sau khi có verdict và clearance. |

## 10. Acceptance criteria

- R1 đạt khi failure injection ở mọi điểm ghi chốt vòng cho kết quả nguyên tử, restart khôi phục đúng counters, JSONL đọc được bởi công cụ hiện tại, và backup phục hồi được trên fixture. Xác minh trace chứng minh không có transaction mở lúc Git/Verifier/LLM đang chạy.
- R2 đạt khi mỗi request v2 hợp lệ có tối đa một round, verdict replay khớp payload đã persist, mọi lost response/restart trong ma trận khôi phục được hoặc chuyển trạng thái lỗi có lý do. Một terminal round có tối đa một event, giao hàng theo mode đã duyệt, và mọi nhánh recovery/re-verify giữ approval hiện có.
- R3 đạt khi fixture PILOT-GDC-001 thiếu đúng T07 không thể ra `all_done`, descendant pass vẫn thiếu T07, bổ sung direct evidence hợp lệ cho T07 rồi kiểm ứng viên cuối đủ coverage mới được `done`.
- R4 đạt khi mọi POST có ledger trước dispatch, reconcile được charged/reserved/imported và retry count, toàn bộ safety parity đạt và sentinel scan DB/log/export sạch. PO chốt baseline và ngưỡng fallback sau khi đo cùng định nghĩa; tiêu chí bắt buộc là không giảm Safety Validation để đạt mục tiêu tỷ lệ.

## 11. Risk assessment

| Rủi ro | Mức | Kiểm soát / chủ sở hữu |
|---|---|---|
| State và history legacy lệch nhau, bỏ lỡ round T07 | Cao | Snapshot, chặn cutover khi lệch, phân loại unknown và đối soát PO/Ops. |
| Worktree/process còn sống sau timeout hoặc lease hết hạn | Cao | Singleton, cleanup có ownership, fencing, drain; Ops xử lý khi không xác minh được. |
| Thông báo mơ hồ sau sự cố mạng | Cao | Receiver dedup hoặc một lần dispatch với trạng thái unknown; PO chọn ưu tiên giao hàng. |
| False positive coverage khi squash/rebase hoặc task bị đổi revision | Cao | Pilot tuyến tính, lineage và manifest version, audit, enforce theo adapter đã duyệt. |
| Text nhạy cảm trong verdict/log/history cũ | Cao | Allowlist, template hóa replay, giới hạn quyền snapshot legacy, test sentinel và retention. |
| SQLite busy, disk full hoặc filesystem từ xa | Trung bình | Đĩa local, transaction ngắn, backpressure, backup restore và giám sát dung lượng. |
| Client legacy gọi lại sau timeout hoặc downgrade | Cao | Giới hạn bảo đảm công bố theo phiên bản, bắt buộc v2 cho workflow enforce, freeze và đối soát khi rollback. |
| Budget bị charge khi dispatch mơ hồ | Trung bình | Charge bảo thủ, đếm riêng unknown, reconcile trên nguồn có bằng chứng. |

## 12. Quyết định cần PO phê duyệt trước R1

| ID | Quyết định cần chốt | Đề xuất |
|---|---|---|
| PO-01 | Backend, topology và phạm vi pilot | SQLite local, một service owner, rollback journal, một repo theo cấu hình. |
| PO-02 | Cutover, nguồn ưu tiên khi state/history lệch, retention, RPO/RTO | Chặn cutover, đối soát thủ công, lưu snapshot hạn chế quyền và diễn tập restore trước rollout. |
| PO-03 | Hợp đồng v2, thời gian giữ replay/ID và sunset legacy | Giữ v1 trong giai đoạn chuyển tiếp. Giữ verdict qua cửa sổ retry/resume đã duyệt và tombstone của key suốt thời gian workflow còn nhận request. Sau khi đóng vĩnh viễn workflow, từ chối request mới vào workflow đó. |
| PO-04 | Quyền thực thi lại, reopen workflow, recovery quota và STOP | Xác nhận owner của approval hiện tại, yêu cầu approval phù hợp cho re-verify/reopen và dùng một recovery tự động khi quyền gốc còn hiệu lực. Chốt cách xử lý khi quota không đủ để bù task thiếu. |
| PO-05 | Chế độ webhook | Ưu tiên receiver dedup nếu hỗ trợ; endpoint hiện tại áp dụng một lần dispatch với đối soát thủ công. |
| PO-06 | Chuẩn task ID/marker, baseline đang chạy, phạm vi repo và workflow | Enforce chỉ cho workflow v2 đã duyệt manifest tuyến tính; dữ liệu legacy observe/unknown. Chốt quy tắc xử lý squash, rebase và task mở lại trước khi mở rộng. |
| PO-07 | Loại dữ liệu được lưu, tính tương thích verdict/export và KPI LLM | Dùng template an toàn cho persisted verdict, bỏ preview LLM, chốt timezone budget, retention và baseline fallback trước canary. |
| PO-08 | Ownership R5 và nghiệm thu liên repo | sample-pilot chịu trách nhiệm persist request ID và resume trước khi tiến task; duyệt fixture chung và người chịu trách nhiệm nghiệm thu. |
