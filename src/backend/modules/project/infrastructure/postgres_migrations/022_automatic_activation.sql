CREATE TABLE portal_automatic_activation (
    project_id uuid PRIMARY KEY REFERENCES projects(id),
    agent_credential uuid NOT NULL,
    reviewer_credential uuid NOT NULL,
    model text NOT NULL,
    budget integer CHECK (budget BETWEEN 1 AND 100),
    review_timeout integer CHECK (review_timeout BETWEEN 1 AND 300),
    key_id text NOT NULL,
    ciphertext bytea NOT NULL,
    state text NOT NULL CHECK (state IN ('running','failed','passed')),
    error text,
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX portal_automatic_activation_running ON portal_automatic_activation(updated_at) WHERE state='running';
