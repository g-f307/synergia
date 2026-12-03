-- Foundation only: routines are not scheduled or transmitted by this migration.
UPDATE synergia.permission_catalog_versions SET is_active=false WHERE is_active;
INSERT INTO synergia.permission_catalog_versions(version,description,is_active)
VALUES('1.8.0','Gestão de rotinas de relatórios por e-mail',true)
ON CONFLICT(version) DO UPDATE SET is_active=true;
INSERT INTO synergia.permissions(permission_key,resource_type,description,catalog_version,is_reserved)
VALUES('report.schedule.manage','report','Gerir rotinas de envio de relatórios','1.8.0',true)
ON CONFLICT(normalized_key) DO UPDATE SET is_active=true,deactivated_at=NULL,updated_at=now();
INSERT INTO synergia.role_permissions(role_id,permission_id)
SELECT r.id,p.id FROM synergia.roles r CROSS JOIN synergia.permissions p
WHERE r.normalized_key IN ('gestor','administrador','admin') AND p.normalized_key='report.schedule.manage'
ON CONFLICT (role_id,permission_id) WHERE revoked_at IS NULL DO NOTHING;

ALTER TABLE synergia.email_deliveries DROP CONSTRAINT email_deliveries_provider_check,
    ADD CONSTRAINT email_deliveries_provider_check CHECK(provider IN('local_capture','smtp','lg_email_api'));
ALTER TABLE synergia.email_delivery_reconciliations
    DROP CONSTRAINT email_delivery_reconciliations_evidence_check,
    DROP CONSTRAINT email_delivery_reconciliations_check,
    ADD CONSTRAINT email_delivery_reconciliations_evidence_check
        CHECK(evidence IN('smtp_log','provider_log','recipient_confirmation')),
    ADD CONSTRAINT email_delivery_reconciliations_check
        CHECK(resolution='accepted' OR evidence IN('smtp_log','provider_log'));

CREATE TABLE synergia.report_email_recipients (
    organization_id uuid NOT NULL REFERENCES synergia.iam_organizations(id),
    normalized_email text NOT NULL CHECK(length(normalized_email) BETWEEN 3 AND 254 AND normalized_email=lower(btrim(normalized_email)) AND normalized_email !~ '[\r\n]'),
    authorized_by uuid NOT NULL REFERENCES synergia.identity_users(id),
    authorized_at timestamptz NOT NULL DEFAULT now(),
    disabled_at timestamptz,
    PRIMARY KEY(organization_id,normalized_email)
);
CREATE INDEX report_email_recipients_actor ON synergia.report_email_recipients(authorized_by);

CREATE TABLE synergia.report_email_routines (
    id uuid PRIMARY KEY,
    organization_id uuid NOT NULL REFERENCES synergia.iam_organizations(id),
    created_by uuid NOT NULL REFERENCES synergia.identity_users(id),
    current_revision integer NOT NULL CHECK(current_revision>0),
    next_run_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(id,organization_id)
);
CREATE INDEX report_email_routines_org ON synergia.report_email_routines(organization_id,created_at DESC,id);
CREATE INDEX report_email_routines_actor ON synergia.report_email_routines(created_by);
CREATE INDEX report_email_routines_due ON synergia.report_email_routines(next_run_at) WHERE next_run_at IS NOT NULL;

CREATE TABLE synergia.report_email_revisions (
    routine_id uuid NOT NULL,
    organization_id uuid NOT NULL,
    revision integer NOT NULL CHECK(revision>0),
    configured_by uuid NOT NULL REFERENCES synergia.identity_users(id),
    definition jsonb NOT NULL CHECK(jsonb_typeof(definition)='object'
        AND definition ?& ARRAY['schema_version','organization_id']
        AND definition->>'schema_version'='report-email-routine@1.0.0'
        AND definition->>'organization_id'=organization_id::text),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(routine_id,revision),
    UNIQUE(routine_id,organization_id,revision),
    FOREIGN KEY(routine_id,organization_id) REFERENCES synergia.report_email_routines(id,organization_id)
);
CREATE INDEX report_email_revisions_actor ON synergia.report_email_revisions(configured_by);
ALTER TABLE synergia.report_email_routines ADD CONSTRAINT report_email_current_revision
    FOREIGN KEY(id,organization_id,current_revision)
    REFERENCES synergia.report_email_revisions(routine_id,organization_id,revision)
    DEFERRABLE INITIALLY DEFERRED;

CREATE TABLE synergia.report_email_occurrences (
    id uuid PRIMARY KEY,
    routine_id uuid NOT NULL,
    organization_id uuid NOT NULL,
    revision integer NOT NULL,
    requested_by uuid NOT NULL REFERENCES synergia.identity_users(id),
    request_id uuid NOT NULL UNIQUE,
    trigger_type text NOT NULL CHECK(trigger_type IN('manual','scheduled')),
    scheduled_at timestamptz NOT NULL,
    period_start timestamptz NOT NULL,
    period_end timestamptz NOT NULL CHECK(period_end>period_start),
    state text NOT NULL DEFAULT 'queued' CHECK(state IN('queued','generating','ready','enqueued','sending','uncertain','accepted','skipped','blocked','failed','cancelled')),
    delivery_id uuid UNIQUE REFERENCES synergia.email_deliveries(id),
    failure_code text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY(routine_id,organization_id,revision)
        REFERENCES synergia.report_email_revisions(routine_id,organization_id,revision)
);
CREATE UNIQUE INDEX report_email_scheduled_once ON synergia.report_email_occurrences(routine_id,revision,scheduled_at) WHERE trigger_type='scheduled';
CREATE UNIQUE INDEX report_email_one_active ON synergia.report_email_occurrences(routine_id)
    WHERE state IN('queued','generating','ready','enqueued','sending','uncertain');
CREATE INDEX report_email_occurrences_org ON synergia.report_email_occurrences(organization_id,created_at DESC,id);
CREATE INDEX report_email_occurrences_revision ON synergia.report_email_occurrences(routine_id,organization_id,revision);
CREATE INDEX report_email_occurrences_actor ON synergia.report_email_occurrences(requested_by);

CREATE TABLE synergia.report_email_events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    routine_id uuid NOT NULL,
    organization_id uuid NOT NULL,
    actor_id uuid NOT NULL REFERENCES synergia.identity_users(id),
    revision integer NOT NULL CHECK(revision>0),
    event_type text NOT NULL CHECK(event_type IN('configuration_saved','occurrence_reserved','pending_cancelled')),
    correlation_id uuid NOT NULL,
    occurred_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY(routine_id,organization_id,revision) REFERENCES synergia.report_email_revisions(routine_id,organization_id,revision)
);
CREATE INDEX report_email_events_routine ON synergia.report_email_events(routine_id,organization_id,revision,id);
CREATE INDEX report_email_events_actor ON synergia.report_email_events(actor_id);

CREATE FUNCTION synergia.prevent_report_email_history_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'report_email_history_is_immutable' USING ERRCODE='23514';
END; $$;
CREATE TRIGGER report_email_revisions_immutable BEFORE UPDATE OR DELETE ON synergia.report_email_revisions
    FOR EACH ROW EXECUTE FUNCTION synergia.prevent_report_email_history_mutation();
CREATE TRIGGER report_email_events_immutable BEFORE UPDATE OR DELETE ON synergia.report_email_events
    FOR EACH ROW EXECUTE FUNCTION synergia.prevent_report_email_history_mutation();
CREATE FUNCTION synergia.protect_report_email_identity() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='DELETE' THEN
        RAISE EXCEPTION 'report_email_history_is_immutable' USING ERRCODE='23514';
    END IF;
    IF OLD.id IS DISTINCT FROM NEW.id OR OLD.organization_id IS DISTINCT FROM NEW.organization_id
       OR OLD.created_at IS DISTINCT FROM NEW.created_at THEN
        RAISE EXCEPTION 'report_email_identity_is_immutable' USING ERRCODE='23514';
    END IF;
    IF TG_TABLE_NAME='report_email_occurrences' THEN
      IF (
       OLD.routine_id IS DISTINCT FROM NEW.routine_id OR OLD.revision IS DISTINCT FROM NEW.revision
       OR OLD.request_id IS DISTINCT FROM NEW.request_id OR OLD.requested_by IS DISTINCT FROM NEW.requested_by
       OR OLD.period_start IS DISTINCT FROM NEW.period_start OR OLD.period_end IS DISTINCT FROM NEW.period_end
       OR OLD.scheduled_at IS DISTINCT FROM NEW.scheduled_at OR OLD.trigger_type IS DISTINCT FROM NEW.trigger_type) THEN
        RAISE EXCEPTION 'report_email_occurrence_is_immutable' USING ERRCODE='23514';
      END IF;
    ELSE
      IF OLD.created_by IS DISTINCT FROM NEW.created_by OR NEW.current_revision<OLD.current_revision THEN
        RAISE EXCEPTION 'report_email_revision_must_advance' USING ERRCODE='23514';
      END IF;
    END IF;
    RETURN NEW;
END; $$;
CREATE TRIGGER report_email_routines_identity BEFORE UPDATE OR DELETE ON synergia.report_email_routines
    FOR EACH ROW EXECUTE FUNCTION synergia.protect_report_email_identity();
CREATE TRIGGER report_email_occurrences_identity BEFORE UPDATE OR DELETE ON synergia.report_email_occurrences
    FOR EACH ROW EXECUTE FUNCTION synergia.protect_report_email_identity();
