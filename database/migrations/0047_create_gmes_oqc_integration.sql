-- GMES/OQC hybrid integration (RPA primary + GMES API complementary).
-- Explicit, revocable manager delegation; IAM destination never derives from external org.
UPDATE synergia.permission_catalog_versions SET is_active = false WHERE is_active;
INSERT INTO synergia.permission_catalog_versions(version, description, is_active)
VALUES ('1.8.0', 'Sincronizacao automatica GMES/OQC (RPA principal + API complementar)', true);
INSERT INTO synergia.permissions(permission_key, resource_type, description, catalog_version, is_reserved)
VALUES ('gmes.manage', 'gmes_synchronization', 'Configure and request automatic GMES/OQC synchronization', '1.8.0', true);
INSERT INTO synergia.role_permissions(role_id, permission_id)
SELECT r.id, p.id
FROM synergia.roles r
CROSS JOIN synergia.permissions p
WHERE r.normalized_key = 'gestor' AND p.normalized_key = 'gmes.manage';

CREATE TABLE synergia.gmes_sync_settings (
    organization_id uuid PRIMARY KEY REFERENCES synergia.iam_organizations(id),
    enabled boolean NOT NULL DEFAULT false,
    timezone text NOT NULL CHECK (length(timezone) BETWEEN 1 AND 100),
    daily_time text NOT NULL CHECK (daily_time ~ '^([01][0-9]|2[0-3]):[0-5][0-9]$'),
    configured_by uuid NOT NULL REFERENCES synergia.identity_users(id),
    session_id uuid NOT NULL REFERENCES synergia.identity_sessions(id),
    revision integer NOT NULL DEFAULT 1 CHECK (revision > 0),
    next_run_at timestamptz,
    error_code text CHECK (error_code IS NULL OR error_code ~ '^gmes_[a-z_]+$'),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX gmes_sync_settings_owner ON synergia.gmes_sync_settings(configured_by);
CREATE INDEX gmes_sync_settings_session ON synergia.gmes_sync_settings(session_id);
CREATE INDEX gmes_sync_settings_due ON synergia.gmes_sync_settings(next_run_at) WHERE enabled;

CREATE TABLE synergia.gmes_sync_runs (
    id uuid PRIMARY KEY,
    organization_id uuid NOT NULL REFERENCES synergia.gmes_sync_settings(organization_id),
    revision integer NOT NULL CHECK (revision > 0),
    from_date date NOT NULL,
    to_date date NOT NULL CHECK (to_date >= from_date AND to_date <= from_date + 31),
    state text NOT NULL DEFAULT 'running' CHECK (state IN ('running', 'completed', 'partial', 'abandoned', 'cancelled')),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    finished_at timestamptz,
    UNIQUE (id, organization_id)
);
CREATE UNIQUE INDEX gmes_sync_one_active_run
    ON synergia.gmes_sync_runs(organization_id)
    WHERE state = 'running';
CREATE INDEX gmes_sync_runs_history
    ON synergia.gmes_sync_runs(organization_id, created_at DESC);

CREATE TABLE synergia.gmes_collections (
    id uuid PRIMARY KEY,
    organization_id uuid NOT NULL REFERENCES synergia.iam_organizations(id),
    requested_by uuid NOT NULL REFERENCES synergia.identity_users(id),
    session_id uuid NOT NULL REFERENCES synergia.identity_sessions(id),
    correlation_id uuid NOT NULL,
    executor text NOT NULL DEFAULT 'gmes-worker:hybrid',
    idempotency_key uuid NOT NULL,
    request_hash text NOT NULL CHECK (request_hash ~ '^[0-9a-f]{64}$'),
    from_date date NOT NULL,
    to_date date NOT NULL CHECK (to_date >= from_date AND to_date <= from_date + 31),
    state text NOT NULL DEFAULT 'queued' CHECK (state IN (
        'queued',
        'collecting_rpa',
        'collecting_api',
        'reconciling',
        'processing',
        'awaiting_authentication',
        'incomplete',
        'completed',
        'completed_with_errors',
        'validation_failed',
        'cancelled'
    )),
    rpa_state text NOT NULL DEFAULT 'pending' CHECK (rpa_state IN (
        'pending', 'done', 'failed', 'awaiting_authentication', 'skipped'
    )),
    api_state text NOT NULL DEFAULT 'pending' CHECK (api_state IN (
        'pending', 'done', 'failed', 'disabled', 'skipped'
    )),
    contract_version text NOT NULL DEFAULT '1.0.0',
    adapter_version text NOT NULL DEFAULT '1.0.0',
    pipeline_version text NOT NULL,
    rule_catalog_version text NOT NULL,
    source_organizations jsonb CHECK (source_organizations IS NULL OR jsonb_typeof(source_organizations) = 'array'),
    rpa_manifest jsonb CHECK (rpa_manifest IS NULL OR jsonb_typeof(rpa_manifest) = 'object'),
    reconciliation_summary jsonb CHECK (reconciliation_summary IS NULL OR jsonb_typeof(reconciliation_summary) = 'object'),
    replay_of uuid REFERENCES synergia.gmes_collections(id),
    sync_run_id uuid,
    sync_round integer NOT NULL DEFAULT 0 CHECK (sync_round BETWEEN 0 AND 3),
    retry_at timestamptz,
    execution_id text REFERENCES synergia.executions(id),
    error_code text CHECK (error_code IS NULL OR error_code ~ '^gmes_[a-z_]+$'),
    accepted integer NOT NULL DEFAULT 0 CHECK (accepted >= 0),
    rejected integer NOT NULL DEFAULT 0 CHECK (rejected >= 0),
    duplicates integer NOT NULL DEFAULT 0 CHECK (duplicates >= 0),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    finished_at timestamptz,
    UNIQUE (organization_id, idempotency_key),
    UNIQUE (id, organization_id),
    CONSTRAINT gmes_sync_run_scope FOREIGN KEY (sync_run_id, organization_id)
        REFERENCES synergia.gmes_sync_runs(id, organization_id)
);
CREATE INDEX gmes_collections_queue ON synergia.gmes_collections(created_at, id)
    WHERE state IN ('queued', 'collecting_rpa', 'collecting_api', 'reconciling', 'processing');
CREATE INDEX gmes_collections_scope ON synergia.gmes_collections(organization_id, created_at DESC, id);
CREATE INDEX gmes_collections_requester ON synergia.gmes_collections(requested_by);
CREATE INDEX gmes_collections_session ON synergia.gmes_collections(session_id);
CREATE INDEX gmes_collections_replay ON synergia.gmes_collections(replay_of);
CREATE INDEX gmes_collections_execution ON synergia.gmes_collections(execution_id);

CREATE TABLE synergia.gmes_collection_units (
    collection_id uuid NOT NULL REFERENCES synergia.gmes_collections(id),
    channel text NOT NULL CHECK (channel IN ('rpa', 'api')),
    unit_key text NOT NULL CHECK (length(unit_key) BETWEEN 1 AND 160),
    external_organization text NOT NULL CHECK (external_organization ~ '^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$'),
    from_date date NOT NULL,
    to_date date NOT NULL CHECK (to_date >= from_date),
    state text NOT NULL DEFAULT 'pending' CHECK (state IN ('pending', 'done', 'failed', 'awaiting_authentication')),
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    budget_used integer NOT NULL DEFAULT 0 CHECK (budget_used BETWEEN 0 AND 3),
    row_count integer CHECK (row_count >= 0),
    error_code text CHECK (error_code IS NULL OR error_code ~ '^gmes_[a-z_]+$'),
    query_fingerprint text NOT NULL CHECK (query_fingerprint ~ '^[0-9a-f]{64}$'),
    source_sha256 text CHECK (source_sha256 IS NULL OR source_sha256 ~ '^[0-9a-f]{64}$'),
    artifact_sha256 text CHECK (artifact_sha256 IS NULL OR artifact_sha256 ~ '^[0-9a-f]{64}$'),
    artifact_key text,
    size_bytes bigint CHECK (size_bytes IS NULL OR size_bytes >= 0),
    duration_ms bigint NOT NULL DEFAULT 0 CHECK (duration_ms >= 0),
    metadata jsonb CHECK (metadata IS NULL OR jsonb_typeof(metadata) = 'object'),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (collection_id, channel, unit_key),
    CHECK (state <> 'done' OR (row_count IS NOT NULL AND artifact_key IS NOT NULL AND artifact_sha256 IS NOT NULL))
);
CREATE INDEX gmes_units_collection_state ON synergia.gmes_collection_units(collection_id, channel, state);

CREATE TABLE synergia.gmes_publications (
    organization_id uuid NOT NULL REFERENCES synergia.iam_organizations(id),
    fingerprint text NOT NULL CHECK (fingerprint ~ '^[0-9a-f]{64}$'),
    collection_id uuid NOT NULL,
    execution_id text NOT NULL UNIQUE REFERENCES synergia.executions(id),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (organization_id, fingerprint),
    FOREIGN KEY (collection_id, organization_id)
        REFERENCES synergia.gmes_collections(id, organization_id)
);
CREATE INDEX gmes_publications_collection ON synergia.gmes_publications(collection_id, organization_id);

CREATE TABLE synergia.gmes_production_facts (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    execution_id text NOT NULL REFERENCES synergia.executions(id),
    source_file_id bigint NOT NULL,
    collection_id uuid NOT NULL REFERENCES synergia.gmes_collections(id),
    identity_sha256 text NOT NULL CHECK (identity_sha256 ~ '^[0-9a-f]{64}$'),
    external_organization text NOT NULL,
    schedule_group_name text,
    wip_line_code text,
    workorder_id text,
    workorder_number text NOT NULL,
    model_name text,
    suffix_name text,
    wo_qty numeric(37, 12) CHECK (wo_qty IS NULL OR wo_qty >= 0),
    plan_qty numeric(37, 12) CHECK (plan_qty IS NULL OR plan_qty >= 0),
    finish_qty numeric(37, 12) CHECK (finish_qty IS NULL OR finish_qty >= 0),
    complete_qty numeric(37, 12) CHECK (complete_qty IS NULL OR complete_qty >= 0),
    wo_result_qty numeric(37, 12) CHECK (wo_result_qty IS NULL OR wo_result_qty >= 0),
    oqc_rslt_raw text,
    oqc_ok_qty numeric(37, 12) CHECK (oqc_ok_qty IS NULL OR oqc_ok_qty >= 0),
    oqc_hold_qty numeric(37, 12) CHECK (oqc_hold_qty IS NULL OR oqc_hold_qty >= 0),
    oqc_ng_qty numeric(37, 12) CHECK (oqc_ng_qty IS NULL OR oqc_ng_qty >= 0),
    oqc_rework_qty numeric(37, 12) CHECK (oqc_rework_qty IS NULL OR oqc_rework_qty >= 0),
    wms_transfer_qty numeric(37, 12) CHECK (wms_transfer_qty IS NULL OR wms_transfer_qty >= 0),
    erp_transfer_qty numeric(37, 12) CHECK (erp_transfer_qty IS NULL OR erp_transfer_qty >= 0),
    reconciliation_status text NOT NULL CHECK (reconciliation_status IN (
        'matched_rpa',
        'api_only_no_oqc_lot',
        'oqc_rslt_masked_conflict'
    )),
    source_values jsonb NOT NULL CHECK (jsonb_typeof(source_values) = 'object'),
    origins jsonb NOT NULL CHECK (jsonb_typeof(origins) = 'array'),
    UNIQUE (execution_id, identity_sha256),
    FOREIGN KEY (source_file_id, execution_id)
        REFERENCES synergia.source_files(id, execution_id)
);
CREATE INDEX gmes_prod_facts_collection ON synergia.gmes_production_facts(collection_id, id);
CREATE INDEX gmes_prod_facts_workorder ON synergia.gmes_production_facts(execution_id, workorder_number, id);
CREATE INDEX gmes_prod_facts_source ON synergia.gmes_production_facts(source_file_id, execution_id);

COMMENT ON TABLE synergia.gmes_production_facts IS
    'Immutable complementary GMES API production facts per Workorder; OQC lot decisions remain authoritative in Total Decision RPA/file records.';
CREATE TRIGGER gmes_prod_facts_immutable BEFORE UPDATE OR DELETE ON synergia.gmes_production_facts
    FOR EACH ROW EXECUTE FUNCTION synergia.prevent_data_operation_event_mutation();

CREATE FUNCTION synergia.gmes_audit_metadata(payload jsonb) RETURNS jsonb
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog AS $$
    SELECT COALESCE(jsonb_object_agg(key, value), '{}'::jsonb)
    FROM jsonb_each(payload)
    WHERE key IN ('record_count', 'attempt_number', 'duration_ms', 'matched_workorders', 'masked_conflicts')
      AND CASE
            WHEN jsonb_typeof(value) = 'number' AND value::text ~ '^[0-9]{1,19}$'
            THEN value::text::numeric <= 9223372036854775807
            ELSE false
          END;
$$;

CREATE FUNCTION synergia.project_gmes_graylog_metadata() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, synergia AS $$
BEGIN
    IF NEW.event_key LIKE 'gmes.%' THEN
        UPDATE synergia.graylog_deliveries
        SET source_snapshot = jsonb_set(
            source_snapshot,
            '{metadata}',
            synergia.gmes_audit_metadata(NEW.payload)
        )
        WHERE event_key = 'identity:' || NEW.id::text AND state = 'pending';
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER zz_gmes_graylog_metadata AFTER INSERT ON synergia.identity_access_events
FOR EACH ROW EXECUTE FUNCTION synergia.project_gmes_graylog_metadata();
