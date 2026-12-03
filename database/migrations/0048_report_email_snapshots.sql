-- Periodic snapshots reuse report identity/history; no arbitrary execution.
ALTER TABLE synergia.report_versions
    ALTER COLUMN execution_id DROP NOT NULL,
    ADD COLUMN generation_mode text NOT NULL DEFAULT 'execution'
        CHECK(generation_mode IN('execution','periodic')),
    ADD CONSTRAINT report_generation_origin CHECK(
        (generation_mode='execution' AND execution_id IS NOT NULL)
        OR (generation_mode='periodic' AND execution_id IS NULL)),
    ADD CONSTRAINT report_version_organization UNIQUE(id,organization_id);
CREATE FUNCTION synergia.protect_report_generation_mode() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.generation_mode IS DISTINCT FROM NEW.generation_mode THEN
        RAISE EXCEPTION 'report_generation_mode_is_immutable' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END; $$;
CREATE TRIGGER report_generation_mode_immutable BEFORE UPDATE ON synergia.report_versions
    FOR EACH ROW EXECUTE FUNCTION synergia.protect_report_generation_mode();

ALTER TABLE synergia.report_email_occurrences
    ADD CONSTRAINT report_email_occurrence_org UNIQUE(id,organization_id);
CREATE TABLE synergia.report_email_packages (
    occurrence_id uuid PRIMARY KEY,
    organization_id uuid NOT NULL,
    subject text NOT NULL CHECK(octet_length(subject) BETWEEN 1 AND 998),
    body text NOT NULL CHECK(octet_length(body)<=262144),
    html_body text NOT NULL CHECK(octet_length(html_body)<=262144),
    template_version text NOT NULL CHECK(template_version='report-email-v16@1.0.0'),
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY(occurrence_id,organization_id)
        REFERENCES synergia.report_email_occurrences(id,organization_id)
);
CREATE TABLE synergia.report_email_attachments (
    occurrence_id uuid NOT NULL,
    organization_id uuid NOT NULL,
    report_version_id uuid NOT NULL,
    report_type text NOT NULL CHECK(report_type IN('workorder_consolidated','oqc_summary')),
    filename text NOT NULL CHECK(filename ~ '^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,119}$' AND strpos(filename,'..')=0),
    media_type text NOT NULL CHECK(media_type IN('text/csv','application/json')),
    content bytea NOT NULL CHECK(octet_length(content) BETWEEN 1 AND 5242880),
    content_hash text NOT NULL CHECK(content_hash=encode(sha256(content),'hex')),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(occurrence_id,report_type),
    UNIQUE(occurrence_id,filename),
    FOREIGN KEY(occurrence_id,organization_id)
        REFERENCES synergia.report_email_occurrences(id,organization_id),
    FOREIGN KEY(report_version_id,organization_id)
        REFERENCES synergia.report_versions(id,organization_id),
    CHECK((media_type='text/csv' AND filename LIKE '%.csv')
        OR (media_type='application/json' AND filename LIKE '%.json'))
);
CREATE INDEX report_email_attachments_version ON synergia.report_email_attachments(report_version_id,organization_id);
CREATE INDEX report_email_attachments_org ON synergia.report_email_attachments(organization_id);
CREATE INDEX report_email_packages_org ON synergia.report_email_packages(organization_id);
CREATE TRIGGER report_email_packages_immutable BEFORE UPDATE OR DELETE ON synergia.report_email_packages
    FOR EACH ROW EXECUTE FUNCTION synergia.prevent_report_email_history_mutation();
CREATE TRIGGER report_email_attachments_immutable BEFORE UPDATE OR DELETE ON synergia.report_email_attachments
    FOR EACH ROW EXECUTE FUNCTION synergia.prevent_report_email_history_mutation();

ALTER TABLE synergia.email_deliveries
    ALTER COLUMN notification_id DROP NOT NULL,
    ALTER COLUMN notification_version DROP NOT NULL,
    ADD COLUMN report_email_occurrence_id uuid UNIQUE REFERENCES synergia.report_email_occurrences(id),
    ADD CONSTRAINT email_delivery_origin CHECK(
        (notification_id IS NOT NULL AND notification_version IS NOT NULL AND report_email_occurrence_id IS NULL)
        OR (notification_id IS NULL AND notification_version IS NULL AND report_email_occurrence_id IS NOT NULL));

ALTER TABLE synergia.report_email_events
    ADD COLUMN occurrence_id uuid REFERENCES synergia.report_email_occurrences(id),
    DROP CONSTRAINT report_email_events_event_type_check,
    ADD CONSTRAINT report_email_events_event_type_check CHECK(event_type IN(
        'configuration_saved','occurrence_reserved','pending_cancelled',
        'snapshot_prepared','skipped','blocked','generation_failed',
        'delivery_enqueued','send_authorized','outcome_recorded'));
CREATE INDEX report_email_events_occurrence ON synergia.report_email_events(occurrence_id);

-- Delivery state remains authoritative, including reconciliation by the existing CLI.
CREATE FUNCTION synergia.sync_report_email_outcome() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE target_state text; occurrence synergia.report_email_occurrences%ROWTYPE;
BEGIN
    IF NEW.report_email_occurrence_id IS NULL THEN RETURN NEW; END IF;
    target_state := CASE
        WHEN NEW.state='sent' THEN 'accepted'
        WHEN NEW.state='failed' AND NEW.failure_code IN('smtp_confirmation_unknown','lg_email_confirmation_unknown') THEN 'uncertain'
        WHEN NEW.state='failed' THEN 'failed'
        WHEN NEW.state='skipped' THEN 'blocked'
        WHEN NEW.state IN('queued','retry') THEN 'enqueued'
        ELSE NULL END;
    IF target_state IS NOT NULL THEN
        UPDATE synergia.report_email_occurrences
        SET state=target_state,failure_code=NEW.failure_code,updated_at=now()
        WHERE id=NEW.report_email_occurrence_id;
        SELECT * INTO occurrence FROM synergia.report_email_occurrences
            WHERE id=NEW.report_email_occurrence_id;
        INSERT INTO synergia.report_email_events
            (routine_id,organization_id,actor_id,revision,event_type,correlation_id,occurrence_id)
            VALUES(occurrence.routine_id,occurrence.organization_id,occurrence.requested_by,
                occurrence.revision,'outcome_recorded',NEW.correlation_id,occurrence.id);
        INSERT INTO synergia.identity_access_events
            (event_key,actor_user_id,organization_id,entity_type,entity_id,payload)
            VALUES('report_email.outcome_recorded',occurrence.requested_by,occurrence.organization_id,
                'report_email_routine',occurrence.routine_id::text,
                jsonb_build_object('revision',occurrence.revision,'occurrence_id',occurrence.id,'state',target_state));
    END IF;
    RETURN NEW;
END; $$;
CREATE TRIGGER report_email_delivery_outcome AFTER UPDATE OF state ON synergia.email_deliveries
    FOR EACH ROW EXECUTE FUNCTION synergia.sync_report_email_outcome();
