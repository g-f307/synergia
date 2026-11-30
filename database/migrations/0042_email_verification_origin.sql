ALTER TABLE synergia.user_emails
    ADD COLUMN verification_status text NOT NULL DEFAULT 'unverified',
    ADD COLUMN legacy_attested_at timestamptz,
    ADD COLUMN verification_provider text;

UPDATE synergia.user_emails
SET verification_status = 'legacy_admin_attested',
    legacy_attested_at = verified_at,
    is_verified = false,
    verified_at = NULL
WHERE is_verified;

ALTER TABLE synergia.user_emails
    ADD CONSTRAINT ck_user_emails_verification_status
        CHECK (
            verification_status IN (
                'unverified',
                'legacy_admin_attested',
                'verified_by_provider'
            )
        ),
    ADD CONSTRAINT ck_user_emails_verification_consistency
        CHECK (
            (
                verification_status = 'unverified'
                AND NOT is_verified
                AND verified_at IS NULL
                AND legacy_attested_at IS NULL
                AND verification_provider IS NULL
            )
            OR (
                verification_status = 'legacy_admin_attested'
                AND NOT is_verified
                AND verified_at IS NULL
                AND legacy_attested_at IS NOT NULL
                AND legacy_attested_at >= created_at
                AND verification_provider IS NULL
            )
            OR (
                verification_status = 'verified_by_provider'
                AND is_verified
                AND verified_at IS NOT NULL
                AND verification_provider IS NOT NULL
                AND btrim(verification_provider) <> ''
            )
        );

COMMENT ON COLUMN synergia.user_emails.verification_status IS
    'Origem do estado de verificacao: unverified, legacy_admin_attested ou verified_by_provider';

COMMENT ON COLUMN synergia.user_emails.legacy_attested_at IS
    'Timestamp preservado de marcacoes manuais historicas antes da issue #198; nao constitui prova de posse';

COMMENT ON COLUMN synergia.user_emails.verification_provider IS
    'Identificador interno do provedor autorizado que comprovou posse do endereco';
