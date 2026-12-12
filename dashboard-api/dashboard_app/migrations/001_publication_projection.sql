CREATE TABLE IF NOT EXISTS m4_publications (
    publication_id text PRIMARY KEY,
    content_id text NOT NULL,
    owner_id text NOT NULL,
    state text NOT NULL CHECK (state IN ('scheduled', 'published', 'failed')),
    scheduled_at timestamptz NOT NULL,
    published_at timestamptz,
    updated_at timestamptz NOT NULL,
    event_id text NOT NULL,
    version bigint NOT NULL CHECK (version >= 0)
);
CREATE INDEX IF NOT EXISTS m4_publications_owner_schedule_idx
    ON m4_publications (owner_id, scheduled_at, publication_id);
CREATE TABLE IF NOT EXISTS m4_publication_events (
    event_id text PRIMARY KEY,
    publication_id text NOT NULL,
    owner_id text NOT NULL
);
