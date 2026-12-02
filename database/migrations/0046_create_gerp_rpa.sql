-- GERP OQC WIP Check RPA scheduling, real-time progress tracking, and atomic publication.

CREATE TABLE synergia.gerp_rpa_schedules (
    organization_id uuid PRIMARY KEY REFERENCES synergia.iam_organizations(id),
    enabled boolean NOT NULL DEFAULT false,
    timezone text NOT NULL DEFAULT 'America/Manaus' CHECK (length(timezone) BETWEEN 1 AND 100),
    daily_time text NOT NULL DEFAULT '08:00' CHECK (daily_time ~ '^([01][0-9]|2[0-3]):[0-5][0-9]$'),
    lookback_days integer NOT NULL DEFAULT 1 CHECK (lookback_days BETWEEN 1 AND 366),
    responsibilities text[] NOT NULL DEFAULT ARRAY['NW1', 'NW4', 'NW7', 'NW8']::text[]
        CHECK (cardinality(responsibilities) > 0),
    configured_by uuid NOT NULL REFERENCES synergia.identity_users(id),
    next_run_at timestamptz,
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE INDEX gerp_rpa_schedules_due
    ON synergia.gerp_rpa_schedules (next_run_at)
    WHERE enabled;

CREATE TABLE synergia.gerp_rpa_publications (
    organization_id uuid NOT NULL REFERENCES synergia.iam_organizations(id),
    fingerprint text NOT NULL CHECK (fingerprint ~ '^[0-9a-f]{64}$'),
    collected_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    document jsonb NOT NULL CHECK (jsonb_typeof(document) = 'object'),
    PRIMARY KEY (organization_id, fingerprint)
);

CREATE TABLE synergia.gerp_rpa_runs (
    id uuid PRIMARY KEY,
    organization_id uuid NOT NULL REFERENCES synergia.iam_organizations(id),
    requested_by uuid NOT NULL REFERENCES synergia.identity_users(id),
    trigger_type text NOT NULL CHECK (trigger_type IN ('scheduled', 'manual')),
    scheduled_day date NOT NULL,
    from_date date NOT NULL,
    to_date date NOT NULL CHECK (to_date >= from_date),
    responsibilities text[] NOT NULL CHECK (cardinality(responsibilities) > 0),
    state text NOT NULL CHECK (state IN ('queued', 'collecting', 'publishing', 'completed', 'failed', 'cancelled')),
    stage text NOT NULL DEFAULT 'queued',
    progress_percent integer NOT NULL DEFAULT 0 CHECK (progress_percent BETWEEN 0 AND 100),
    current_organization text,
    completed_organizations integer NOT NULL DEFAULT 0 CHECK (completed_organizations >= 0),
    total_organizations integer NOT NULL DEFAULT 0 CHECK (total_organizations >= 0),
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    error_code text,
    fingerprint text,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    started_at timestamptz,
    finished_at timestamptz,
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY (organization_id, fingerprint)
        REFERENCES synergia.gerp_rpa_publications (organization_id, fingerprint),
    CHECK ((state = 'completed') = (fingerprint IS NOT NULL))
);

CREATE UNIQUE INDEX gerp_rpa_one_active_run
    ON synergia.gerp_rpa_runs (organization_id)
    WHERE state IN ('queued', 'collecting', 'publishing');

CREATE INDEX gerp_rpa_runs_org_history
    ON synergia.gerp_rpa_runs (organization_id, created_at DESC);

CREATE INDEX gerp_rpa_runs_queue
    ON synergia.gerp_rpa_runs (created_at ASC)
    WHERE state = 'queued';
