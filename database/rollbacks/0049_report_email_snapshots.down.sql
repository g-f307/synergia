DO $$ BEGIN
    IF EXISTS(SELECT 1 FROM synergia.report_versions WHERE generation_mode='periodic')
       OR EXISTS(SELECT 1 FROM synergia.report_email_packages)
       OR EXISTS(SELECT 1 FROM synergia.report_email_events WHERE occurrence_id IS NOT NULL)
       OR EXISTS(SELECT 1 FROM synergia.email_deliveries WHERE report_email_occurrence_id IS NOT NULL) THEN
        RAISE EXCEPTION 'report_email_snapshot_rollback_requires_empty_history';
    END IF;
END $$;
DROP TRIGGER report_email_delivery_outcome ON synergia.email_deliveries;
DROP FUNCTION synergia.sync_report_email_outcome();
ALTER TABLE synergia.email_deliveries DROP CONSTRAINT email_delivery_origin,
    DROP COLUMN report_email_occurrence_id,
    ALTER COLUMN notification_id SET NOT NULL, ALTER COLUMN notification_version SET NOT NULL;
ALTER TABLE synergia.report_email_events DROP COLUMN occurrence_id,
    DROP CONSTRAINT report_email_events_event_type_check,
    ADD CONSTRAINT report_email_events_event_type_check CHECK(event_type IN(
        'configuration_saved','occurrence_reserved','pending_cancelled'));
DROP TABLE synergia.report_email_attachments;
DROP TABLE synergia.report_email_packages;
ALTER TABLE synergia.report_email_occurrences DROP CONSTRAINT report_email_occurrence_org;
DROP TRIGGER report_generation_mode_immutable ON synergia.report_versions;
DROP FUNCTION synergia.protect_report_generation_mode();
ALTER TABLE synergia.report_versions DROP CONSTRAINT report_generation_origin,
    DROP CONSTRAINT report_version_organization, DROP COLUMN generation_mode,
    ALTER COLUMN execution_id SET NOT NULL;
