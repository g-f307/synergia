-- Destructive rollback is permitted only before the feature has stored history.
-- With data, restore the prior application with the provider disabled instead.
DO $$ BEGIN
    IF EXISTS(SELECT 1 FROM synergia.report_email_routines)
       OR EXISTS(SELECT 1 FROM synergia.report_email_recipients)
       OR EXISTS(SELECT 1 FROM synergia.email_deliveries WHERE provider='lg_email_api') THEN
        RAISE EXCEPTION 'report_email_rollback_requires_empty_history';
    END IF;
END $$;
DROP TABLE synergia.report_email_events;
DROP TABLE synergia.report_email_occurrences;
ALTER TABLE synergia.report_email_routines DROP CONSTRAINT report_email_current_revision;
DROP TABLE synergia.report_email_revisions;
DROP TABLE synergia.report_email_routines;
DROP TABLE synergia.report_email_recipients;
DROP FUNCTION synergia.prevent_report_email_history_mutation();
DROP FUNCTION synergia.protect_report_email_identity();
ALTER TABLE synergia.email_deliveries DROP CONSTRAINT email_deliveries_provider_check,
    ADD CONSTRAINT email_deliveries_provider_check CHECK(provider IN('local_capture','smtp'));
ALTER TABLE synergia.email_delivery_reconciliations
    DROP CONSTRAINT email_delivery_reconciliations_evidence_check,
    DROP CONSTRAINT email_delivery_reconciliations_check,
    ADD CONSTRAINT email_delivery_reconciliations_evidence_check
        CHECK(evidence IN('smtp_log','recipient_confirmation')),
    ADD CONSTRAINT email_delivery_reconciliations_check
        CHECK(resolution='accepted' OR evidence='smtp_log');
UPDATE synergia.role_permissions SET revoked_at=now() WHERE revoked_at IS NULL AND permission_id IN
    (SELECT id FROM synergia.permissions WHERE normalized_key='report.schedule.manage');
UPDATE synergia.permissions SET is_active=false,deactivated_at=now(),updated_at=now()
WHERE normalized_key='report.schedule.manage';
UPDATE synergia.permission_catalog_versions SET is_active=false WHERE version='1.8.0';
UPDATE synergia.permission_catalog_versions SET is_active=true WHERE version='1.7.0';
