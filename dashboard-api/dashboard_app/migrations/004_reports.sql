CREATE TABLE IF NOT EXISTS m4_report_schedules (
 id uuid PRIMARY KEY, owner_id text NOT NULL, name text NOT NULL CHECK (length(name) BETWEEN 1 AND 120),
 frequency text NOT NULL CHECK (frequency IN ('daily','weekly','monthly')),
 local_time time NOT NULL, timezone text NOT NULL, day_of_week smallint CHECK (day_of_week BETWEEN 0 AND 6),
 day_of_month smallint CHECK (day_of_month BETWEEN 1 AND 31),
 period_definition text NOT NULL CHECK (period_definition IN ('previous_day','previous_week','previous_month')),
 filters jsonb NOT NULL DEFAULT '{}'::jsonb, enabled boolean NOT NULL DEFAULT true,
 email_delivery_enabled boolean NOT NULL DEFAULT false, next_run_at timestamptz,
 created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS m4_report_schedules_due_idx ON m4_report_schedules(next_run_at) WHERE enabled;
CREATE INDEX IF NOT EXISTS m4_report_schedules_owner_idx ON m4_report_schedules(owner_id, created_at DESC);
CREATE TABLE IF NOT EXISTS m4_report_runs (
 id uuid PRIMARY KEY, schedule_id uuid REFERENCES m4_report_schedules(id) ON DELETE SET NULL,
 owner_id text NOT NULL, trigger_type text NOT NULL CHECK (trigger_type IN ('manual','scheduled')),
 scheduled_for timestamptz NOT NULL, period_from timestamptz NOT NULL, period_to timestamptz NOT NULL,
 generation_status text NOT NULL CHECK (generation_status IN ('pending','running','generated','blocked','failed','cancelled')),
 delivery_status text NOT NULL CHECK (delivery_status IN ('not_requested','pending','sent','retry_wait','blocked','failed')),
 attempt_count integer NOT NULL DEFAULT 0 CHECK (attempt_count >= 0), next_attempt_at timestamptz,
 started_at timestamptz, finished_at timestamptz, last_error_code text,
 correlation_id text, artifact_id uuid, lease_until timestamptz, created_at timestamptz NOT NULL DEFAULT now(),
 CONSTRAINT m4_report_run_period CHECK (period_from <= period_to)
);
CREATE UNIQUE INDEX IF NOT EXISTS m4_report_runs_schedule_slot_idx ON m4_report_runs(schedule_id, scheduled_for) WHERE trigger_type = 'scheduled';
CREATE INDEX IF NOT EXISTS m4_report_runs_owner_idx ON m4_report_runs(owner_id, created_at DESC);
CREATE TABLE IF NOT EXISTS m4_report_artifacts (
 id uuid PRIMARY KEY, run_id uuid NOT NULL UNIQUE REFERENCES m4_report_runs(id) ON DELETE CASCADE,
 owner_id text NOT NULL, filename text NOT NULL, content_type text NOT NULL CHECK (content_type = 'application/pdf'),
 size_bytes integer NOT NULL CHECK (size_bytes BETWEEN 1 AND 10000000), checksum text NOT NULL,
 content bytea NOT NULL, created_at timestamptz NOT NULL DEFAULT now(), expires_at timestamptz NOT NULL,
 CONSTRAINT m4_report_artifact_size CHECK (octet_length(content) = size_bytes)
);
CREATE INDEX IF NOT EXISTS m4_report_artifacts_expiry_idx ON m4_report_artifacts(expires_at);
ALTER TABLE m4_report_runs ADD CONSTRAINT m4_report_runs_artifact_fk FOREIGN KEY (artifact_id) REFERENCES m4_report_artifacts(id) DEFERRABLE INITIALLY DEFERRED;
