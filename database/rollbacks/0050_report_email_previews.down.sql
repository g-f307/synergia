DO $$ BEGIN
    IF EXISTS(SELECT 1 FROM synergia.report_email_occurrences WHERE preview_id IS NOT NULL)
       OR EXISTS(SELECT 1 FROM synergia.report_email_previews) THEN
        RAISE EXCEPTION 'report_email_preview_rollback_requires_empty_history';
    END IF;
END $$;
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
DROP INDEX synergia.report_email_occurrences_preview_once;
ALTER TABLE synergia.report_email_occurrences DROP COLUMN preview_id;
DROP TABLE synergia.report_email_preview_attachments;
DROP TABLE synergia.report_email_previews;
DROP FUNCTION synergia.protect_report_email_previews();
