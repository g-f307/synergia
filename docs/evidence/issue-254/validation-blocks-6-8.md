# Validação integrada — Blocos 6, 7 e 8 (#254)

## Escopo entregue

- **Agendador durável (`backend/app/report_email_scheduler.py`)**: cálculo de próxima execução em UTC (`compute_next_routine_run_at`), suporte a frequência diária e semanal, reserva única com `FOR UPDATE SKIP LOCKED` + advisory lock, bloqueio automático quando há ocorrência `uncertain` e integração em `scripts/process_email_notifications.py`.
- **API de gestão e histórico (`backend/app/report_email_routes.py`)**: 13 endpoints sob `/reports/schedules/*` protegidos pelas 4 permissões (`report.schedule.manage`, `report.read`, `report.generate`, `report.export`), isolamento por organização, prévia materializada e imutável (`report_email_previews` / `report_email_preview_attachments`, migration `0050`, TTL de 24h com limpeza controlada de prévias expiradas sem envio), execução manual/teste idempotente vinculada ao `preview_id`, histórico paginado e download de anexos imutáveis.
- **Matriz de acesso e catálogos**: `docs/access-control-matrix.md`, `docs/security-test-report.md`, `docs/api-contracts.md`, `docs/web-route-map.json`, `backend/app/model/feedback_sources.json` e catálogos i18n (`pt-BR`, `en-US`, `es-ES`).
- **Jornada web (`/reports/schedules`)**: lista de rotinas, formulário com autorização e seleção de destinatários To/CC, resumo legível de agendamento/janela, prévia HTML em `iframe` sandboxed com download do anexo, confirmação explícita de execução/envio de teste e histórico paginado com download de anexos.
- **Validação integrada e runbook**: suíte `backend/tests/test_report_email_e2e_persistence.py` e atualização do guia operacional em `docs/deployment/lg-email-api.md`.

## Observação sobre envio corporativo

A validação desta entrega foi executada com dados sintéticos e provedor `local_capture` (sem transmissão externa automática). O envio corporativo controlado na rede LG permanece como passo operacional explícito seguindo o roteiro de `docs/deployment/lg-email-api.md`.
