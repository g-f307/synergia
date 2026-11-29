# Isolamento de rede e menor privilégio no PostgreSQL (#201)

Este documento descreve a separação de identidades PostgreSQL (`admin`, `migrator` e `runtime`), o provisionamento idempotente de roles/grants e o isolamento da porta `5432` entre desenvolvimento local e entrega (`homologation` / `production`).

## Matriz de identidades e privilégios

| Identidade | Variáveis | Serviços | Atributos PostgreSQL | Privilégios |
| --- | --- | --- | --- | --- |
| **Admin / DBA** | `POSTGRES_USER`, `POSTGRES_PASSWORD` | `postgres` (bootstrap), backup/restore e `scripts/provision_db_roles.py` | Superusuário / bootstrap | Nunca repassada a `backend`, `email-worker`, `graylog-worker`, `migrate` ou `web`. |
| **Migrator** | `DB_MIGRATOR_USER`, `DB_MIGRATOR_PASSWORD` | Exclusivamente `migrate` | `LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS` | Owner do schema `synergia`, seus objetos e `public.synergia_schema_migrations`. Executa `scripts/apply_migrations.py`. |
| **Runtime** | `DB_RUNTIME_USER`, `DB_RUNTIME_PASSWORD` | `backend`, `email-worker`, `graylog-worker`, `config-check` | `LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS` | Sem ownership e sem membership em `admin`/`migrator`. `USAGE` no schema `synergia`, `USAGE, SELECT` em sequências, `EXECUTE` em funções e DML restrito por classe de tabela. |

### Classificação DML do `runtime` em `synergia.*`

- **Trilhas append-only / imutáveis (19 tabelas)** — somente `SELECT, INSERT` (sem `UPDATE`, `DELETE` ou `TRUNCATE`): `ai_assistance_events`, `approval_events`, `approval_policy_activation_events`, `audit_events`, `audit_export_events`, `data_operation_events`, `email_delivery_attempts`, `email_delivery_reconciliations`, `execution_state_transitions`, `feedback_events`, `graylog_delivery_history`, `identity_access_events`, `notification_events`, `notification_occurrences` (com exceção restrita em nível de coluna `UPDATE (notification_id)` para vinculação única `NULL -> NOT NULL` imposta pelo trigger `notification_occurrences_immutable`), `notification_template_events`, `observability_events`, `report_artifacts`, `report_events`, `reports`.
- **Tabelas operacionais com `DELETE` explícito (7 tabelas)** — `SELECT, INSERT, UPDATE, DELETE` (sem `TRUNCATE`): `ai_assistance_rate_attempts`, `ai_assistances`, `execution_idempotency`, `identity_login_attempts`, `rate_limit_buckets`, `rate_limit_events`, `source_files`.
- **Demais tabelas operacionais** — `SELECT, INSERT, UPDATE` (sem `DELETE` e sem `TRUNCATE`).
- **Views do schema `synergia` (ex.: `synergia.audit_event_catalog` e views encadeadas)** — ownership transferido ao `migrator`; somente `SELECT` concedido ao `runtime`.
- **`public.synergia_schema_migrations`** — revogada para `runtime` e `PUBLIC`.

## Isolamento da porta do banco

- **Desenvolvimento local (`docker-compose.yml`)**: publica a porta do PostgreSQL apenas em loopback (`127.0.0.1:${POSTGRES_PORT:-5432}:5432`).
- **Entrega (`homologation` / `production`)**: combina o Compose base com [docker-compose.delivery.yml](../../docker-compose.delivery.yml), que remove completamente a publicação da porta no host (`ports: !reset []`). `scripts/deploy.py` recusa configurações de entrega que publiquem `POSTGRES_PORT` ou reutilizem credenciais administrativas/de migração no runtime.

```bash
# Desenvolvimento local (loopback apenas)
docker compose -f docker-compose.yml up -d

# Entrega (homologação / produção — sem porta 5432 publicada no host)
docker compose -f docker-compose.yml -f docker-compose.delivery.yml --env-file /caminho/privado/env up -d
```

## Provisionamento DBA e transição em banco existente

Todas as credenciais são lidas exclusivamente por variáveis de ambiente (nunca via argumentos de linha de comando, SQL versionado ou logs).

1. **Backup prévio** com identidade privilegiada (sem recriar volume nem alterar migrations publicadas).
2. **Janela de manutenção**: pausar escritores (`backend`, `email-worker`, `graylog-worker`).
3. **Provisionar roles e transferir ownership/grants (idempotente)**:
   ```bash
   # Executar com credenciais administrativas em variáveis de ambiente privadas:
   python scripts/provision_db_roles.py
   ```
4. **Aplicar novas migrations** pelo serviço controlado `migrate` (usando `DB_MIGRATOR_USER` / `DB_MIGRATOR_PASSWORD`):
   ```bash
   python scripts/apply_migrations.py
   ```
5. **Reaplicar grants para novos objetos** após cada nova migration (sem alterar senhas):
   ```bash
   python scripts/provision_db_roles.py --grant-only
   ```
6. **Subir runtime** (`backend` e workers com `DB_RUNTIME_USER` / `DB_RUNTIME_PASSWORD`) e validar readiness (`/health/ready`).
