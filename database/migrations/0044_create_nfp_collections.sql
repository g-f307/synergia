-- N-FP API contract 1.0.0; IAM destination never derives from source Plant.
CREATE TABLE synergia.nfp_collections (
    id uuid PRIMARY KEY,
    organization_id uuid NOT NULL REFERENCES synergia.iam_organizations(id),
    requested_by uuid NOT NULL REFERENCES synergia.identity_users(id),
    session_id uuid NOT NULL REFERENCES synergia.identity_sessions(id),
    correlation_id uuid NOT NULL,
    executor text NOT NULL DEFAULT 'nfp-worker:delegated',
    idempotency_key uuid NOT NULL,
    request_hash text NOT NULL CHECK (request_hash ~ '^[0-9a-f]{64}$'),
    from_date date NOT NULL,
    to_date date NOT NULL CHECK (to_date >= from_date AND to_date < from_date + 7),
    state text NOT NULL DEFAULT 'queued' CHECK (state IN (
        'queued','collecting','processing','incomplete',
        'completed','completed_with_errors','validation_failed')),
    contract_version text NOT NULL DEFAULT '1.0.0',
    adapter_version text NOT NULL DEFAULT '1.0.0',
    pipeline_version text NOT NULL,
    rule_catalog_version text NOT NULL,
    organizations jsonb CHECK (jsonb_typeof(organizations) = 'array'),
    discovery_sha256 text CHECK (discovery_sha256 ~ '^[0-9a-f]{64}$'),
    discovery_attempts integer NOT NULL DEFAULT 0 CHECK (discovery_attempts >= 0),
    discovery_budget_used integer NOT NULL DEFAULT 0 CHECK (discovery_budget_used BETWEEN 0 AND 3),
    replay_of uuid REFERENCES synergia.nfp_collections(id),
    execution_id text REFERENCES synergia.executions(id),
    error_code text CHECK (error_code ~ '^nfp_[a-z_]+$'),
    accepted integer NOT NULL DEFAULT 0 CHECK (accepted >= 0),
    rejected integer NOT NULL DEFAULT 0 CHECK (rejected >= 0),
    duplicates integer NOT NULL DEFAULT 0 CHECK (duplicates >= 0),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    finished_at timestamptz,
    UNIQUE (organization_id, idempotency_key),
    UNIQUE (id, organization_id)
);
CREATE INDEX nfp_collections_queue ON synergia.nfp_collections(created_at,id)
    WHERE state IN ('queued','collecting','processing');
CREATE INDEX nfp_collections_scope ON synergia.nfp_collections
    (organization_id,created_at DESC,id);
CREATE INDEX nfp_collections_requester ON synergia.nfp_collections(requested_by);
CREATE INDEX nfp_collections_session ON synergia.nfp_collections(session_id);
CREATE INDEX nfp_collections_replay ON synergia.nfp_collections(replay_of);
CREATE INDEX nfp_collections_execution ON synergia.nfp_collections(execution_id);

CREATE TABLE synergia.nfp_collection_units (
    collection_id uuid NOT NULL REFERENCES synergia.nfp_collections(id),
    external_organization text NOT NULL CHECK (external_organization ~ '^[A-Z0-9][A-Z0-9._-]{0,63}$'),
    day date NOT NULL,
    state text NOT NULL DEFAULT 'pending' CHECK (state IN ('pending','done','failed')),
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    budget_used integer NOT NULL DEFAULT 0 CHECK (budget_used BETWEEN 0 AND 3),
    row_count integer CHECK (row_count >= 0),
    error_code text CHECK (error_code ~ '^nfp_[a-z_]+$'),
    query_fingerprint text NOT NULL CHECK (query_fingerprint ~ '^[0-9a-f]{64}$'),
    source_sha256 text CHECK (source_sha256 ~ '^[0-9a-f]{64}$'),
    artifact_sha256 text CHECK (artifact_sha256 ~ '^[0-9a-f]{64}$'),
    artifact_key text,
    size_bytes bigint CHECK (size_bytes > 0),
    duration_ms bigint NOT NULL DEFAULT 0 CHECK (duration_ms >= 0),
    plan_version text,
    metadata jsonb CHECK (jsonb_typeof(metadata) = 'object'),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (collection_id,external_organization,day),
    CHECK (state <> 'done' OR (row_count IS NOT NULL AND artifact_key IS NOT NULL
        AND artifact_sha256 IS NOT NULL AND source_sha256 IS NOT NULL))
);

CREATE TABLE synergia.nfp_publications (
    organization_id uuid NOT NULL REFERENCES synergia.iam_organizations(id),
    fingerprint text NOT NULL CHECK (fingerprint ~ '^[0-9a-f]{64}$'),
    collection_id uuid NOT NULL,
    execution_id text NOT NULL UNIQUE REFERENCES synergia.executions(id),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (organization_id,fingerprint),
    FOREIGN KEY (collection_id,organization_id)
        REFERENCES synergia.nfp_collections(id,organization_id)
);

CREATE TABLE synergia.nfp_plan_buckets (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    execution_id text NOT NULL REFERENCES synergia.executions(id),
    source_file_id bigint NOT NULL,
    collection_id uuid NOT NULL REFERENCES synergia.nfp_collections(id),
    identity_sha256 text NOT NULL CHECK (identity_sha256 ~ '^[0-9a-f]{64}$'),
    plant text NOT NULL,
    target_id text NOT NULL,
    demand_id text,
    workorder_number text,
    production_line text,
    day date NOT NULL,
    quantity numeric(37,12) CHECK (quantity >= 0),
    source_values jsonb NOT NULL CHECK (jsonb_typeof(source_values) = 'object'),
    origins jsonb NOT NULL CHECK (jsonb_typeof(origins) = 'array'),
    UNIQUE (execution_id,identity_sha256),
    FOREIGN KEY (source_file_id,execution_id)
        REFERENCES synergia.source_files(id,execution_id)
);
CREATE INDEX nfp_buckets_collection ON synergia.nfp_plan_buckets(collection_id,id);
CREATE INDEX nfp_buckets_workorder ON synergia.nfp_plan_buckets(execution_id,workorder_number,id);
CREATE INDEX nfp_buckets_source ON synergia.nfp_plan_buckets(source_file_id,execution_id);
CREATE INDEX nfp_publications_collection ON synergia.nfp_publications(collection_id,organization_id);

COMMENT ON TABLE synergia.nfp_plan_buckets IS
    'Immutable daily N-FP evidence, not produced/planned indicators; IAM is inherited from execution';
CREATE TRIGGER nfp_buckets_immutable BEFORE UPDATE OR DELETE ON synergia.nfp_plan_buckets
    FOR EACH ROW EXECUTE FUNCTION synergia.prevent_data_operation_event_mutation();

-- Reuse the canonical audit catalog and durable Graylog checkpoint. The
-- identity event is append-only; only bounded numerical metadata is projected.
CREATE FUNCTION synergia.nfp_audit_metadata(payload jsonb) RETURNS jsonb
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog AS $$
    SELECT COALESCE(jsonb_object_agg(key,value),'{}'::jsonb)
    FROM jsonb_each(payload) WHERE key IN ('record_count','attempt_number','duration_ms')
    AND CASE WHEN jsonb_typeof(value)='number' AND value::text ~ '^[0-9]{1,19}$'
        THEN value::text::numeric <= 9223372036854775807 ELSE false END;
$$;
CREATE FUNCTION synergia.project_nfp_graylog_metadata() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog,synergia AS $$
BEGIN
    IF NEW.event_key LIKE 'nfp.%' THEN
        UPDATE synergia.graylog_deliveries
        SET source_snapshot=jsonb_set(source_snapshot,'{metadata}',
            synergia.nfp_audit_metadata(NEW.payload))
        WHERE event_key='identity:' || NEW.id::text AND state='pending';
    END IF;
    RETURN NEW;
END $$;
-- AFTER triggers execute alphabetically: the checkpoint exists first.
CREATE TRIGGER zz_nfp_graylog_metadata AFTER INSERT ON synergia.identity_access_events
FOR EACH ROW EXECUTE FUNCTION synergia.project_nfp_graylog_metadata();
