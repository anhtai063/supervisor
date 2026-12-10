CREATE TABLE project_setup_steps (
    project_id uuid NOT NULL REFERENCES projects(id),
    step integer NOT NULL CHECK (step BETWEEN 1 AND 8),
    state text NOT NULL CHECK (state IN ('passed','pending','locked')),
    revision integer NOT NULL DEFAULT 1 CHECK (revision > 0),
    PRIMARY KEY(project_id,step)
);
INSERT INTO project_setup_steps(project_id,step,state)
SELECT id,n,CASE WHEN n=1 THEN 'passed' WHEN n=2 THEN 'pending' ELSE 'locked' END
FROM projects CROSS JOIN generate_series(1,8) n;
