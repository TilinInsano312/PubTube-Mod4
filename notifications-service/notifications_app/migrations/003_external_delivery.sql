CREATE TABLE notification_deliveries (
    notification_id uuid NOT NULL REFERENCES notifications(id) ON DELETE CASCADE,
    channel text NOT NULL CHECK (channel IN ('email', 'slack', 'discord')),
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'sent', 'failed')),
    attempts integer NOT NULL DEFAULT 0,
    next_attempt_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (notification_id, channel)
);
CREATE INDEX notification_deliveries_pending
    ON notification_deliveries (next_attempt_at) WHERE status = 'pending';
