ALTER TABLE project_setup_steps DROP CONSTRAINT project_setup_steps_state_check;
ALTER TABLE project_setup_steps ADD CHECK (state IN ('passed','pending','locked','running','failed'));
CREATE TABLE setup_jobs (
 id uuid PRIMARY KEY, project_id uuid NOT NULL, step integer NOT NULL,
 revision integer NOT NULL, state text NOT NULL CHECK (state IN ('queued','running','passed','failed')),
 evidence jsonb, created_at timestamptz NOT NULL DEFAULT now(), finished_at timestamptz,
 FOREIGN KEY(project_id,step) REFERENCES project_setup_steps(project_id,step)
);
CREATE UNIQUE INDEX setup_jobs_active ON setup_jobs(project_id) WHERE state IN ('queued','running');
