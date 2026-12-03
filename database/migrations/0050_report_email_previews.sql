-- Immutable preview snapshots bound to manual report email dispatches.
CREATE TABLE synergia.report_email_previews (
    id uuid PRIMARY KEY,
    routine_id uuid NOT NULL,
    organization_id uuid NOT NULL,
    revision integer NOT NULL,
    requested_by uuid NOT NULL REFERENCES synergia.identity_users(id),
    reference_at timestamptz NOT NULL,
    period_start timestamptz NOT NULL,
    period_end timestamptz NOT NULL CHECK(period_end > period_start),
    export_format text NOT NULL CHECK(export_format IN ('csv', 'json')),
    warnings jsonb NOT NULL DEFAULT '[]'::jsonb CHECK(jsonb_typeof(warnings) = 'array'),
    is_empty boolean NOT NULL DEFAULT false,
    expires_at timestamptz NOT NULL CHECK(expires_at > created_at),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(id, organization_id),
    FOREIGN KEY(routine_id, organization_id, revision)
        REFERENCES synergia.report_email_revisions(routine_id, organization_id, revision)
);
CREATE INDEX report_email_previews_routine
    ON synergia.report_email_previews(routine_id, revision, created_at DESC);
CREATE INDEX report_email_previews_org
    ON synergia.report_email_previews(organization_id);
CREATE INDEX report_email_previews_actor
    ON synergia.report_email_previews(requested_by);

CREATE TABLE synergia.report_email_preview_attachments (
    preview_id uuid NOT NULL,
    organization_id uuid NOT NULL,
    report_type text NOT NULL CHECK(report_type IN ('workorder_consolidated', 'oqc_summary')),
    report_id uuid NOT NULL,
    report_version_id uuid NOT NULL,
    filters jsonb NOT NULL DEFAULT '{}'::jsonb CHECK(jsonb_typeof(filters) = 'object'),
    completeness text NOT NULL CHECK(completeness IN ('complete', 'partial')),
    report_data jsonb NOT NULL CHECK(jsonb_typeof(report_data) = 'object'),
    filename text NOT NULL CHECK(filename ~ '^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,119}$' AND strpos(filename, '..') = 0),
    media_type text NOT NULL CHECK(media_type IN ('text/csv', 'application/json')),
    content bytea NOT NULL CHECK(octet_length(content) BETWEEN 1 AND 5242880),
    content_hash text NOT NULL CHECK(content_hash = encode(sha256(content), 'hex')),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(preview_id, report_type),
    UNIQUE(preview_id, filename),
    FOREIGN KEY(preview_id, organization_id)
        REFERENCES synergia.report_email_previews(id, organization_id),
    CHECK((media_type = 'text/csv' AND filename LIKE '%.csv')
        OR (media_type = 'application/json' AND filename LIKE '%.json'))
);
CREATE INDEX report_email_preview_attachments_org
    ON synergia.report_email_preview_attachments(organization_id);

CREATE FUNCTION synergia.protect_report_email_previews() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION 'report_email_history_is_immutable' USING ERRCODE='23514';
    END IF;
    IF TG_TABLE_NAME = 'report_email_previews' THEN
        IF OLD.expires_at <= now()
           AND NOT EXISTS (
               SELECT 1 FROM synergia.report_email_occurrences WHERE preview_id = OLD.id
           ) THEN
            RETURN OLD;
        END IF;
    ELSIF TG_TABLE_NAME = 'report_email_preview_attachments' THEN
        IF EXISTS (
               SELECT 1 FROM synergia.report_email_previews p
               WHERE p.id = OLD.preview_id AND p.expires_at <= now()
           )
           AND NOT EXISTS (
               SELECT 1 FROM synergia.report_email_occurrences WHERE preview_id = OLD.preview_id
           ) THEN
            RETURN OLD;
        END IF;
    END IF;
    RAISE EXCEPTION 'report_email_history_is_immutable' USING ERRCODE='23514';
END; $$;
CREATE TRIGGER report_email_previews_immutable BEFORE UPDATE OR DELETE ON synergia.report_email_previews
    FOR EACH ROW EXECUTE FUNCTION synergia.protect_report_email_previews();
CREATE TRIGGER report_email_preview_attachments_immutable BEFORE UPDATE OR DELETE ON synergia.report_email_preview_attachments
    FOR EACH ROW EXECUTE FUNCTION synergia.protect_report_email_previews();

ALTER TABLE synergia.report_email_occurrences
    ADD COLUMN preview_id uuid REFERENCES synergia.report_email_previews(id);
CREATE UNIQUE INDEX report_email_occurrences_preview_once
    ON synergia.report_email_occurrences(preview_id) WHERE preview_id IS NOT NULL;

CREATE OR REPLACE FUNCTION synergia.protect_report_email_identity() RETURNS trigger LANGUAGE plpgsql AS $$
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
       OR OLD.scheduled_at IS DISTINCT FROM NEW.scheduled_at OR OLD.trigger_type IS DISTINCT FROM NEW.trigger_type
       OR OLD.preview_id IS DISTINCT FROM NEW.preview_id) THEN
        RAISE EXCEPTION 'report_email_occurrence_is_immutable' USING ERRCODE='23514';
      END IF;
    ELSE
      IF OLD.created_by IS DISTINCT FROM NEW.created_by OR NEW.current_revision<OLD.current_revision THEN
        RAISE EXCEPTION 'report_email_revision_must_advance' USING ERRCODE='23514';
      END IF;
    END IF;
    RETURN NEW;
END; $$;
