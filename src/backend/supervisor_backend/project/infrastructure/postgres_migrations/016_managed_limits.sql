-- MP-12-01-A D1-c: durable per-workflow session counters for managed reports.
-- session_rounds counts requests claimed in the open session; last_signature and same_error_count
-- track the consecutive failure streak. All three are written only under the workflow row lock.
ALTER TABLE project_workflows
    ADD COLUMN session_rounds integer NOT NULL DEFAULT 0 CHECK (session_rounds >= 0),
    ADD COLUMN last_signature text,
    ADD COLUMN same_error_count integer NOT NULL DEFAULT 0 CHECK (same_error_count >= 0);
ALTER TABLE managed_report_requests ADD COLUMN round_no integer CHECK (round_no IS NULL OR round_no >= 1);
