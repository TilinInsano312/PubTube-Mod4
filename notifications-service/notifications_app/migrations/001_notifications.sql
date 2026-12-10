CREATE TABLE notifications (
    id uuid PRIMARY KEY,
    recipient uuid NOT NULL,
    channel text NOT NULL CHECK (length(trim(channel)) > 0),
    subject text NOT NULL,
    body text NOT NULL,
    read boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT now(),
    event_id text NOT NULL CHECK (length(trim(event_id)) > 0),
    UNIQUE (event_id, recipient)
);
CREATE INDEX notifications_recipient_created_idx ON notifications (recipient, created_at DESC, id DESC);
