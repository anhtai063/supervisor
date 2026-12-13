ALTER TABLE preflight_runs
    ADD COLUMN merge_result jsonb CHECK (merge_result IS NULL OR (jsonb_typeof(merge_result) = 'object' AND review_result IS NOT NULL)),
    ADD COLUMN merge_checked_at timestamptz;
CREATE INDEX preflight_merge_dispatch ON preflight_runs (merge_checked_at NULLS FIRST, created_at)
    WHERE merge_result IS NOT NULL;
