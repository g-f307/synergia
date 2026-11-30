-- Explicit, revocable manager delegation; credentials never live here.
UPDATE synergia.permission_catalog_versions SET is_active=false WHERE is_active;
INSERT INTO synergia.permission_catalog_versions(version,description,is_active)
VALUES ('1.7.0','Sincronizacao automatica N-FP com delegacao do gestor',true);
INSERT INTO synergia.permissions(permission_key,resource_type,description,catalog_version,is_reserved)
VALUES ('nfp.manage','nfp_synchronization','Configure and request automatic N-FP synchronization','1.7.0',true);
INSERT INTO synergia.role_permissions(role_id,permission_id)
SELECT r.id,p.id FROM synergia.roles r CROSS JOIN synergia.permissions p
WHERE r.normalized_key='gestor' AND p.normalized_key='nfp.manage';

CREATE TABLE synergia.nfp_sync_settings (
    organization_id uuid PRIMARY KEY REFERENCES synergia.iam_organizations(id),
    enabled boolean NOT NULL DEFAULT false,
    timezone text NOT NULL CHECK (length(timezone) BETWEEN 1 AND 100),
    daily_time text NOT NULL CHECK (daily_time ~ '^([01][0-9]|2[0-3]):[0-5][0-9]$'),
    configured_by uuid NOT NULL REFERENCES synergia.identity_users(id),
    session_id uuid NOT NULL REFERENCES synergia.identity_sessions(id),
    revision integer NOT NULL DEFAULT 1 CHECK (revision > 0),
    next_run_at timestamptz,
    error_code text,
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX nfp_sync_settings_owner ON synergia.nfp_sync_settings(configured_by);
CREATE INDEX nfp_sync_settings_session ON synergia.nfp_sync_settings(session_id);
CREATE INDEX nfp_sync_settings_due ON synergia.nfp_sync_settings(next_run_at) WHERE enabled;

CREATE TABLE synergia.nfp_sync_runs (
    id uuid PRIMARY KEY,
    organization_id uuid NOT NULL REFERENCES synergia.nfp_sync_settings(organization_id),
    revision integer NOT NULL,
    from_date date NOT NULL,
    to_date date NOT NULL CHECK (to_date >= from_date AND to_date <= from_date + 31),
    state text NOT NULL DEFAULT 'running' CHECK (state IN ('running','completed','partial','abandoned')),
    created_at timestamptz NOT NULL,
    finished_at timestamptz,
    UNIQUE(id,organization_id)
);
CREATE UNIQUE INDEX nfp_sync_one_active_run ON synergia.nfp_sync_runs(organization_id) WHERE state='running';
CREATE INDEX nfp_sync_runs_history ON synergia.nfp_sync_runs(organization_id,created_at DESC);
ALTER TABLE synergia.nfp_collections ADD COLUMN sync_run_id uuid;
ALTER TABLE synergia.nfp_collections ADD COLUMN sync_round integer NOT NULL DEFAULT 0 CHECK(sync_round BETWEEN 0 AND 3);
ALTER TABLE synergia.nfp_collections ADD COLUMN retry_at timestamptz;
ALTER TABLE synergia.nfp_collections ADD CONSTRAINT nfp_sync_run_scope
    FOREIGN KEY(sync_run_id,organization_id) REFERENCES synergia.nfp_sync_runs(id,organization_id);
CREATE UNIQUE INDEX nfp_sync_day ON synergia.nfp_collections(sync_run_id,from_date) WHERE sync_run_id IS NOT NULL;
CREATE INDEX nfp_sync_coverage ON synergia.nfp_collections(organization_id,from_date,finished_at DESC)
    WHERE sync_run_id IS NOT NULL AND state='completed';
