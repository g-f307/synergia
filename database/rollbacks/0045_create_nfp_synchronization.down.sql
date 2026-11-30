-- Feature rollback preserves delegations, collected data, audit and provenance.
UPDATE synergia.nfp_sync_settings SET enabled=false,next_run_at=NULL,revision=revision+1;
UPDATE synergia.nfp_sync_runs SET state='abandoned',finished_at=clock_timestamp() WHERE state='running';
UPDATE synergia.role_permissions SET revoked_at=now() WHERE revoked_at IS NULL
AND permission_id IN (SELECT id FROM synergia.permissions WHERE normalized_key='nfp.manage');
UPDATE synergia.permissions SET is_active=false,deactivated_at=now(),updated_at=now()
WHERE normalized_key='nfp.manage';
UPDATE synergia.permission_catalog_versions SET is_active=false WHERE version='1.7.0';
UPDATE synergia.permission_catalog_versions SET is_active=true WHERE version='1.6.0';
