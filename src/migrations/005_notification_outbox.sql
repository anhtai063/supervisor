CREATE TABLE notification_outbox (
    delivery_id TEXT PRIMARY KEY NOT NULL REFERENCES rounds(write_id),
    destination_digest TEXT NOT NULL CHECK (length(destination_digest) = 64),
    payload_json TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('pending', 'sending', 'delivered', 'ambiguous')),
    updated_at TEXT NOT NULL
);

CREATE INDEX pending_notifications ON notification_outbox(destination_digest, state);
