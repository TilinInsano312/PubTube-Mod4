CREATE TABLE IF NOT EXISTS notification_deliveries (
    id uuid PRIMARY KEY,
    notification_id uuid NOT NULL,
    recipient_id uuid NOT NULL,
    channel text NOT NULL CHECK (channel IN ('email', 'webhook:discord', 'webhook:slack')),
    event_type text NOT NULL CHECK (event_type IN ('publish.scheduled', 'publish.completed', 'publish.failed')),
    payload jsonb NOT NULL CHECK (jsonb_typeof(payload) = 'object'),
    correlation_id text NOT NULL CHECK (length(trim(correlation_id)) > 0),
    status text NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'processing', 'retry_wait', 'sent', 'failed')),
    attempt_count integer NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
    next_attempt_at timestamptz NOT NULL DEFAULT now(),
    lease_until timestamptz,
    last_error_code text,
    provider_message_id text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (notification_id, recipient_id, channel)
);

CREATE INDEX IF NOT EXISTS notification_deliveries_due_idx
    ON notification_deliveries (next_attempt_at, created_at)
    WHERE status IN ('pending', 'retry_wait');

CREATE INDEX IF NOT EXISTS notification_deliveries_expired_lease_idx
    ON notification_deliveries (lease_until)
    WHERE status = 'processing';
