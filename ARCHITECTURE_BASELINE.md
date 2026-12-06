# Supervisor — Architecture Baseline

**Approved · PO-01 đến PO-08 và Architecture Review**

R1 bắt đầu từ commit R0.1 `22412a9ce94ba53752bab913985efe8134f919c9`. Suite Windows sau commit đạt 164/164 test trong 148,10 giây. Tài liệu [thiết kế](RELIABILITY_REMEDIATION_DESIGN.md) giữ dấu vết đề xuất ban đầu. Các quyết định dưới đây áp dụng cho triển khai.

| Quyết định | Baseline đã duyệt |
|---|---|
| PO-01 | SQLite trên đĩa cục bộ, rollback journal, synchronous FULL, khóa ngoại bật, bounded busy timeout, một service owner. R1 có một workflow MCP v1 và một repo theo cấu hình. |
| PO-02 | Chặn cutover nếu legacy không nhất quán. Backup hằng ngày, retention 30 ngày, RPO ≤ 24 giờ khi mất đĩa, RTO ≤ 30 phút. Crash thông thường phải giữ verdict đã commit. |
| PO-03 | Giữ MCP v1 trong giai đoạn chuyển tiếp. Coverage enforcement yêu cầu v2. Replay retention tối thiểu 90 ngày và tombstone trong vòng đời workflow áp dụng khi R2 cung cấp replay. |
| PO-04 | Tối đa một lần automatic recovery khi xác minh quyền còn hiệu lực. Re-verify/reopen tuân thủ approval. STOP giữ ưu tiên. |
| PO-05 | Durable outbox. Với endpoint thiếu deduplication, dùng single dispatch. |
| PO-06 | Một task/commit, lịch sử tuyến tính, task ID ổn định và manifest đã duyệt. Coverage legacy để unknown. |
| PO-07 | Budget UTC, metadata theo allowlist, verdict nghiệp vụ lưu với chỉ thị mẫu, giữ Safety Validation. Raw prompt và raw response nằm ngoài dữ liệu lưu. Benchmark trước khi chốt KPI fallback. |
| PO-08 | Supervisor phụ trách R1–R4. sample-pilot phụ trách R5. PO nghiệm thu trước khi chuyển Wave. |

| Quyết định bổ sung | Baseline đã duyệt |
|---|---|
| DEC-R1-001/002 | Conservative Cutover Guard và remediation R1.1. Giữ schema v2, UTC guard và đối soát repeat counter. |
| DEC-R1-003 | Structured Diagnostic Boundary. MCP v1 giữ contract. Diagnostic từ Git, infrastructure và build/test chỉ xuất metadata và chỉ dẫn theo mẫu cố định. |
| DEC-R1-004 | Positive Backup Confirmation. Restore/retention yêu cầu receipt giao dịch gắn đúng identity, checksum, manifest digest, schema version và protocol. Backup cũ cần đối soát offline. |

| Điều kiện Architecture Review | Ràng buộc |
|---|---|
| ARCH-001 | Schema migration theo Wave. Schema R1 giới hạn ở repositories, workflows, sessions, rounds, legacy_imports, llm_budget_days và schema_migrations. |
| ARCH-002 | Approval là trust boundary độc lập với storage, MCP verdict và LLM. |
| ARCH-003 | External side effects có semantics phụ thuộc receiver. Hệ thống không cam kết exactly-once cho webhook. |
| ARCH-004 | Coverage chỉ đến từ bằng chứng trực tiếp gắn với immutable Git snapshot. |

## Rủi ro được PO chấp nhận chuyển tiếp

| ID | Điều kiện theo dõi |
|---|---|
| RISK-001 | Linux full regression chưa được kiểm chứng. Bắt buộc PASS trên Linux trước deployment. |
| RISK-002 | Fallback timeout Windows chưa chứng minh dọn toàn bộ descendant process. Đưa vào acceptance criteria của R2 Recovery. |
| RISK-003 | Hai deprecation warnings từ websockets/Uvicorn. Theo dõi ở maintenance backlog. |

## Roadmap R7

Sau R6, triển khai theo thứ tự abstraction → routing → queue → API provider → MCP provider → project context → delegation policy → acceptance. DEC-R7-001–008 xác định quyền của Supervisor và Human PO. Kiểm chứng trong môi trường cô lập, giữ runtime điều phối hiện tại.

[ADR](src/DECISIONS.md) · [Runbook R1](src/deploy/R1_STORAGE_RUNBOOK.md)
