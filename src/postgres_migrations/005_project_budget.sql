CREATE TABLE project_budget_days (
    project_id uuid NOT NULL REFERENCES projects(id),
    utc_day date NOT NULL,
    used integer NOT NULL CHECK (used > 0),
    PRIMARY KEY (project_id, utc_day)
);
