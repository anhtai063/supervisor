CREATE TABLE reviewer_provider (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    base_url text NOT NULL,
    strong_model text NOT NULL,
    cheap_model text NOT NULL,
    key_id text,
    ciphertext bytea,
    CHECK ((key_id IS NULL) = (ciphertext IS NULL))
);
