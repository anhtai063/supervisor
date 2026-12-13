-- Failed administrator sign-ins, used to throttle repeated attempts per source address.
CREATE TABLE management_login_failures (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source text NOT NULL CHECK (length(source) BETWEEN 1 AND 64),
    failed_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX management_login_failures_lookup ON management_login_failures (source, failed_at DESC);
