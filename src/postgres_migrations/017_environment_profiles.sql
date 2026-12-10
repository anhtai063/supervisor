CREATE TABLE project_environment_profiles (
    project_id uuid PRIMARY KEY REFERENCES projects(id),
    profile jsonb NOT NULL CHECK (jsonb_typeof(profile) = 'object')
);
