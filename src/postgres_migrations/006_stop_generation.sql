ALTER TABLE project_workflows ADD COLUMN stop_generation bigint NOT NULL DEFAULT 0;
ALTER TABLE managed_report_requests ADD COLUMN stop_generation bigint NOT NULL DEFAULT 0;
