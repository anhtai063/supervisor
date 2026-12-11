ALTER TABLE preflight_runs
    ADD COLUMN review_request jsonb CHECK (jsonb_typeof(review_request) = 'object'),
    ADD COLUMN review_result jsonb CHECK (
        review_result IS NULL OR (
            jsonb_typeof(review_result) = 'object' AND review_request IS NOT NULL AND state = 'finished'
        )
    );

CREATE INDEX pending_review_submissions
    ON preflight_runs (created_at, project_id, workflow_id, request_id)
    WHERE review_request IS NOT NULL AND review_result IS NULL AND state = 'finished';
