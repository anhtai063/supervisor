ALTER TABLE managed_report_requests
    ADD COLUMN review jsonb,
    ADD COLUMN review_submission jsonb,
    ADD COLUMN verification jsonb,
    ADD COLUMN evidence jsonb;
