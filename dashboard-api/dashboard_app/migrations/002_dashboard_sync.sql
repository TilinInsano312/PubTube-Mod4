CREATE TABLE IF NOT EXISTS m4_dashboard_sync (
    owner_id text PRIMARY KEY,
    state text NOT NULL CHECK (state IN ('syncing', 'ready', 'pending', 'error')),
    updated_at timestamptz NOT NULL DEFAULT now()
);
