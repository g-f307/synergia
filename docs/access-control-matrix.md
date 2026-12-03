# Matriz inicial de acesso

Esta matriz especifica a política-alvo da Etapa 2. O catálogo, os papéis, as
associações e a consulta de permissões efetivas estão implementados pela camada
administrativa descrita em
[administração de acesso](access-control-administration.md). Login, tokens e
sessões estão implementados conforme [autenticação](authentication.md). A matriz
é aplicada no backend conforme [autorização](authorization.md); telas continuam
incrementais e não concedem acesso.

A estratégia de identidade, sessão e troca de provedor está em
[ADR 0001](adr/0001-identity-strategy.md). O backend deverá autorizar a ação,
o recurso e o escopo em cada requisição. Ocultar um menu não concede nem
revoga acesso.

`GET /health`, `/health/live` e `/health/ready` são sondas públicas sem dados
de negócio. `GET /metrics` é uma superfície técnica fora do RBAC de usuários e
exige a credencial exclusiva `OBSERVABILITY_METRICS_TOKEN`. A sonda informativa
`GET /operations/ai-assistance/health` usa a mesma credencial técnica, fora do
RBAC humano; não recebe fatos e não executa inferência.

## Convenções

- `✓`: papel recebe a permissão por padrão;
- `—`: papel não recebe a permissão; negar é o comportamento padrão;
- uma pessoa pode acumular papéis apenas quando a regra de segregação permitir;
- `own`: somente a própria sessão; `org`: uma das organizações do ator; `all`:
  todas as organizações, quando concedido explicitamente;
- consultas por identificador retornam `404` tanto para recurso inexistente
  quanto fora do escopo, evitando enumeração horizontal;
- filtros enviados pelo cliente só estreitam o escopo: nunca o ampliam.

## Papéis e catálogo de permissões

Papéis são conjuntos convenientes; permissões são o contrato de autorização.
Não há herança implícita nem papel `superuser`.

| Ação | Recurso | admin | gestor | analista | operador | consulta |
| --- | --- | :---: | :---: | :---: | :---: | :---: |
| `dashboard.read` | indicadores | — | ✓ | ✓ | ✓ | ✓ |
| `execution.read` | execução, classificação e pendência | — | ✓ | ✓ | ✓ | ✓ |
| `ai.assistance.read` | assistência informativa da execução | — | ✓ | ✓ | — | — |
| `ai.assistance.generate` | solicitação de assistência da execução | — | ✓ | ✓ | — | — |
| `business.read` | Workorder, lote, serial e consolidado | — | ✓ | ✓ | ✓ | ✓ |
| `pending.read` | fila e detalhe de pendências | — | ✓ | ✓ | ✓ | ✓ |
| `import.create` | arquivo de entrada | — | ✓ | — | ✓ | — |
| `import.read` | estado, inspeção e resumo do pipeline | — | ✓ | ✓ | ✓ | — |
| `nfp.manage` | delegação e configuração da sincronização N-FP | — | ✓ | — | — | — |
| `artifact.read` | validação, normalizado, divergência e evidência | — | ✓ | ✓ | ✓ | — |
| `execution.reprocess` | execução | — | ✓ | — | — | — |
| `audit.read` | histórico auditável | ✓ | ✓ | ✓ | — | — |
| `feedback.triage` | triagem de feedback organizacional | — | ✓ | — | — | — |
| `audit.export` | exportar auditoria sanitizada | — | ✓ | ✓ | — | — |
| `artifact.export` | download de evidência aceita | — | ✓ | ✓ | — | — |
| `report.export` | exportar versão concluída de relatório | — | ✓ | ✓ | — | — |
| `report.generate` | nova versão de relatório | — | ✓ | — | — | — |
| `report.schedule.manage` | gestão de rotinas de relatórios por e-mail (`/reports/schedules/*`); exige também leitura, geração e exportação no mesmo escopo | — | ✓ | — | — | — |
| `report.read` | catálogo, histórico e snapshot | — | ✓ | ✓ | — | ✓ |
| `report.cancel` | geração de relatório em andamento | — | ✓ | — | — | — |
| `notification.read` | notificações internas próprias | — | ✓ | ✓ | ✓ | ✓ |
| `approval.read` | solicitação e histórico de decisão | — | ✓ | ✓ | ✓ | — |
| `approval.submit` | submissão para decisão humana | — | ✓ | ✓ | ✓ | — |
| `approval.assign` | atribuição e reatribuição | — | ✓ | — | — | — |
| `approval.decide` | aprovação, rejeição e devolução | — | ✓ | — | — | — |
| `access.admin` | usuário, vínculo, papel e escopo futuros | ✓ | — | — | — | — |
| `session.revoke.any` | sessão de outro usuário futura | ✓ | — | — | — | — |
| `session.revoke.own` | própria sessão futura | ✓ | ✓ | ✓ | ✓ | ✓ |

As ações desta tabela são contratos efetivos dos endpoints inventariados
abaixo. Um novo endpoint privado deve reutilizar ou acrescentar uma ação e
entrar no inventário antes do merge.

### Capacidades por papel

- `admin`: administra identidades, vínculos, papéis, escopos e revogações. Não
  recebe operações de negócio por ser administrador.
- `gestor`: supervisiona a operação, pode importar contingência, reprocessar e
  exportar. Não administra os próprios acessos.
- `analista`: investiga dados, artefatos e auditoria e produz exportações, sem
  iniciar importação ou reprocessamento.
- `operador`: executa importação controlada e investiga o processamento, sem
  reprocessar, exportar ou administrar.
- `consulta`: vê indicadores e resultados operacionais já consolidados.

## Inventário das rotas privadas atuais

| Operação | Permissão | Recurso | Escopo | Papéis autorizados |
| --- | --- | --- | --- | --- |
| `GET /integrations/nfp/configuration` | `import.create` | disponibilidade e destinos | `org` | gestor, operador |
| `GET /integrations/nfp/synchronizations/organizations` | `import.read` | destinos para sincronização | `org` | gestor, operador, analista |
| `GET /integrations/nfp/source-organizations` | `import.read` | catálogo de organizações externas LG; exige destino interno ativo autorizado, sem conceder acesso aos registros de outras organizações IAM | `org` | gestor, operador, analista |
| `GET /integrations/nfp/synchronizations/{organization_id}` | `import.read` | cobertura mensal | `org` | gestor, operador, analista |
| `PUT /integrations/nfp/synchronizations/{organization_id}` | `nfp.manage + import.create + import.read` | configuração de sincronização | `org` | gestor |
| `POST /integrations/nfp/synchronizations/{organization_id}/run` | `nfp.manage + import.create + import.read` | sincronização imediata | `org` | gestor |
| `POST /integrations/nfp/collections` | `import.create` | coleta | `org` | gestor, operador |
| `POST /integrations/nfp/rpa/ingest` | `import.create` | ingestão de lote consolidado do fallback RPA N-FP | `org` | gestor, operador |
| `POST /integrations/nfp/rpa/trigger` | `import.create` | acionamento manual do fallback RPA N-FP na fila | `org` | gestor, operador |
| `GET /integrations/nfp/collections` | `import.read` | coletas | `org` | gestor, analista, operador |
| `GET /integrations/nfp/collections/{collection_id}` | `import.read` | coleta | `org` | gestor, analista, operador |
| `POST /integrations/nfp/collections/{collection_id}/resume` | `import.create` | coleta | `org` | gestor, operador |
| `POST /integrations/nfp/collections/{collection_id}/replay` | `execution.reprocess + import.create` | reprodução | `org` | gestor |
| `GET /integrations/nfp/collections/{collection_id}/buckets` | `business.read` | buckets diários | `org` | gestor, analista, operador, consulta |
| `GET /integrations/gerp/organizations` | `import.read` | destinos autorizados para coleta GERP | `org` | gestor, operador, analista |
| `GET /integrations/gerp/sync` | `import.read` | agendamento, progresso real e histórico GERP | `org` | gestor, operador, analista |
| `PUT /integrations/gerp/sync` | `import.create` | configuração de agendamento GERP | `org` | gestor, operador |
| `POST /integrations/gerp/sync/run` | `import.create` | acionamento manual da coleta GERP | `org` | gestor, operador |
| `POST /integrations/gerp/sync/cancel` | `import.create` | cancelamento de coleta GERP em andamento sem salvar dados | `org` | gestor, operador |
| `GET /integrations/gerp/wip-check` | `import.read` | resultado paginado do OQC WIP Check (holds exigem `business.read`) | `org` | gestor, operador, analista |
| `GET /integrations/gmes-oqc/configuration` | `import.read` | disponibilidade de canais RPA/API GMES/OQC e destinos | `org` | gestor, analista, operador |
| `GET /integrations/gmes-oqc/source-organizations` | `import.read` | catálogo de organizações externas GMES/OQC | `org` | gestor, analista, operador |
| `GET /integrations/gmes-oqc/synchronizations/organizations` | `import.read` | destinos IAM autorizados para GMES/OQC | `org` | gestor, analista, operador |
| `GET /integrations/gmes-oqc/synchronizations/{organization_id}` | `import.read` | configuração, janela mensal e cobertura GMES/OQC | `org` | gestor, analista, operador |
| `PUT /integrations/gmes-oqc/synchronizations/{organization_id}` | `import.create` | configuração de sincronização GMES/OQC | `org` | gestor, operador |
| `POST /integrations/gmes-oqc/synchronizations/{organization_id}/run` | `import.create` | sincronização imediata GMES/OQC | `org` | gestor, operador |
| `POST /integrations/gmes-oqc/rpa/trigger` | `import.create` | acionamento manual da coleta GMES/OQC (RPA principal + API complementar) | `org` | gestor, operador |
| `GET /integrations/gmes-oqc/collections` | `import.read` | coletas GMES/OQC | `org` | gestor, analista, operador |
| `GET /integrations/gmes-oqc/collections/{collection_id}` | `import.read` | detalhe da coleta GMES/OQC | `org` | gestor, analista, operador |
| `GET /integrations/gmes-oqc/collections/{collection_id}/production-facts` | `business.read` | fatos de produção complementares da API GMES | `org` | gestor, analista, operador, consulta |
| `POST /integrations/gmes-oqc/collections/{collection_id}/cancel` | `import.create` | cancelamento de coleta GMES/OQC em fila ou em andamento sem publicar dados | `org` | gestor, operador |
| `POST /integrations/gmes-oqc/collections/{collection_id}/resume` | `import.create` | retomada de coleta GMES/OQC incompleta ou aguardando autenticação | `org` | gestor, operador |
| `POST /integrations/gmes-oqc/collections/{collection_id}/replay` | `execution.reprocess + import.create` | reprodução offline dos artefatos GMES/OQC | `org` | gestor |

N-FP exige destino IAM explícito e ativo antes da reserva durável (202), sem
retornar token ou URL externa. A listagem é paginada e restrita ao escopo;
recursos fora do escopo retornam 404. Retomada mantém o destino e consulta
somente unidades faltantes. Reprodução exige ambas as permissões no mesmo
IAM e usa artefatos persistidos, sem nova chamada externa. Buckets expõem
decimais exatos, nunca chaves internas de armazenamento.

Todas as operações OpenAPI atuais, exceto as três sondas públicas, login,
refresh, `GET /metrics` e `GET /operations/ai-assistance/health`, são privadas por
RBAC. Métricas e a sonda operacional de IA usam credencial
técnica própria. `/docs`, `/redoc` e `/openapi.json` são rotas técnicas do
FastAPI e não aparecem em `paths` do OpenAPI. Em produção, sua publicação
também dependerá da política de rede da TI.

| Método e rota | Ação | Recurso | Escopo | Papéis autorizados |
| --- | --- | --- | --- | --- |
| `POST /auth/logout` | `session.revoke.own` | sessão atual | `own` | admin, gestor, analista, operador, consulta |
| `POST /auth/logout-all` | `session.revoke.own` | sessões próprias | `own` | admin, gestor, analista, operador, consulta |
| `GET /auth/sessions` | `session.revoke.own` | sessões próprias ativas | `own` | admin, gestor, analista, operador, consulta |
| `POST /auth/sessions/revoke-others` | `session.revoke.own` | outras sessões próprias | `own` | admin, gestor, analista, operador, consulta |
| `DELETE /auth/sessions/{session_id}` | `session.revoke.own` | sessão própria indicada | `own` | admin, gestor, analista, operador, consulta |
| `GET /feedback/policy` | `feedback.own` | feedback | `own/org` | admin, gestor, analista, operador, consulta |
| `POST /feedback` | `feedback.own` | feedback | `own/org` | admin, gestor, analista, operador, consulta |
| `GET /feedback` | `feedback.own` | feedback | `own/org` | admin, gestor, analista, operador, consulta |
| `GET /feedback/{feedback_id}` | `feedback.own` | feedback | `own/org` | admin, gestor, analista, operador, consulta |
| `GET /feedback/triage` | `feedback.triage` | feedback | `org` | gestor |
| `GET /feedback/triage/{feedback_id}` | `feedback.triage` | feedback | `org` | gestor |
| `PATCH /feedback/triage/{feedback_id}` | `feedback.triage` | feedback | `org` | gestor |
| `GET /me` | `profile.own` | perfil próprio | `own` | admin, gestor, analista, operador, consulta |
| `PATCH /me` | `profile.own` | perfil próprio | `own` | admin, gestor, analista, operador, consulta |
| `POST /me/avatar` | `profile.own` | avatar próprio | `own` | admin, gestor, analista, operador, consulta |
| `DELETE /me/avatar` | `profile.own` | avatar próprio | `own` | admin, gestor, analista, operador, consulta |
| `GET /me/avatar` | `profile.own` | avatar próprio | `own` | admin, gestor, analista, operador, consulta |
| `POST /imports` | `import.create` | importação | `org` | gestor, operador |
| `GET /imports/policy` | `import.create` | política ativa de upload | `org` | gestor, operador |
| `GET /imports/{execution_id}` | `import.read` | importação | `org` | gestor, analista, operador |
| `GET /imports/{execution_id}/inspections` | `import.read` | inspeções | `org` | gestor, analista, operador |
| `GET /imports/{execution_id}/validation-report` | `artifact.read` | validação | `org` | gestor, analista, operador |
| `GET /imports/{execution_id}/normalized-data` | `artifact.read` | dados normalizados | `org` | gestor, analista, operador |
| `GET /imports/{execution_id}/pipeline-summary` | `import.read` | resumo do pipeline | `org` | gestor, analista, operador |
| `GET /imports/{execution_id}/result-summary` | `import.read` | resultado persistido da importação | `org` | gestor, analista, operador |
| `GET /imports/{execution_id}/issues` | `import.read` | divergências sanitizadas da importação | `org` | gestor, analista, operador |
| `GET /imports/{execution_id}/issues/export` | `import.read` | CSV de divergências sanitizadas da importação | `org` | gestor, analista, operador |
| `GET /executions` | `execution.read` | catálogo de execuções | `org` | gestor, analista, operador, consulta |
| `GET /executions/summary` | `execution.read` | agregado de execuções | `org` | gestor, analista, operador, consulta |
| `GET /me/ai-assistance-capability` | `execution.read + (ai.assistance.read ou ai.assistance.generate)` | capacidade sem configuração interna | `org` | gestor, analista |
| `POST /executions/{execution_id}/ai-assistance` | `execution.read + ai.assistance.generate` | gerar assistência da execução | `org` | gestor, analista |
| `GET /executions/{execution_id}/ai-assistance/latest` | `execution.read + ai.assistance.read` | consultar assistência da execução | `org` | gestor, analista |
| `GET /executions/{execution_id}` | `execution.read` | execução | `org` | gestor, analista, operador, consulta |
| `GET /workorders/{workorder_number}` | `business.read` | Workorder | `org` | gestor, analista, operador, consulta |
| `GET /search` | `business.read` | busca operacional persistida | `org` | gestor, analista, operador, consulta |
| `GET /lots/{lot_number}` | `business.read` | lote | `org` | gestor, analista, operador, consulta |
| `GET /serials/{serial_number}` | `business.read` | serial | `org` | gestor, analista, operador, consulta |
| `GET /pending-items` | `pending.read` | pendências | `org` | gestor, analista, operador, consulta |
| `GET /pending-items/{pending_id}` | `pending.read` | pendência | `org` | gestor, analista, operador, consulta |
| `GET /history` | `audit.read` | eventos | `org` | admin, gestor, analista |
| `GET /audit/events` | `audit.read` | auditoria sanitizada | `org/global` | admin, gestor, analista |
| `GET /audit/events/export` | `audit.export` | exportação de auditoria | `org/global` | gestor, analista |
| `GET /workorders/{workorder_number}/consolidated-result` | `business.read` | consolidado | `org` | gestor, analista, operador, consulta |
| `POST /executions/{execution_id}/reprocess` | `execution.reprocess` | execução | `org` | gestor |
| `GET /indicators` | `dashboard.read` | indicadores | `org` | gestor, analista, operador, consulta |
| `GET /indicators/{entity}` | `dashboard.read` | registros relacionados aos indicadores | `org` | gestor, analista, operador, consulta |
| `POST /reports` | `report.generate` | novo relatório | `org` | gestor |
| `POST /reports/{report_id}/versions` | `report.generate` | nova versão imutável | `org` | gestor |
| `GET /reports` | `report.read` | catálogo de relatórios | `org` | gestor, analista, consulta |
| `GET /reports/policy` | `report.read` | tipos, formatos e organizações permitidas | `org` | gestor, analista, consulta |
| `GET /reports/{report_id}` | `report.read` | dados da versão mais recente | `org` | gestor, analista, consulta |
| `GET /reports/{report_id}/versions` | `report.read` | histórico de versões | `org` | gestor, analista, consulta |
| `GET /reports/{report_id}/versions/{version}` | `report.read` | dados de uma versão | `org` | gestor, analista, consulta |
| `GET /reports/{report_id}/versions/{version}/export` | `report.export` | exportação de snapshot concluído | `org` | gestor, analista |
| `POST /reports/{report_id}/versions/{version}/cancel` | `report.cancel` | geração em andamento | `org` | gestor |
| `GET /reports/schedules/options` | `report.schedule.manage + report.read + report.generate + report.export` | organizações e opções de rotinas de relatórios | `org` | gestor |
| `GET /reports/schedules/recipients` | `report.schedule.manage + report.read + report.generate + report.export` | destinatários autorizados por organização | `org` | gestor |
| `POST /reports/schedules/recipients` | `access.admin` | autorização administrativa de destinatário na organização | `global` | admin |
| `POST /reports/schedules/recipients/revoke` | `access.admin` | revogação administrativa de destinatário na organização | `global` | admin |
| `GET /reports/schedules` | `report.schedule.manage + report.read + report.generate + report.export` | catálogo paginado de rotinas | `org` | gestor |
| `POST /reports/schedules` | `report.schedule.manage + report.read + report.generate + report.export` | criação de rotina de relatório por e-mail | `org` | gestor |
| `GET /reports/schedules/{routine_id}` | `report.schedule.manage + report.read + report.generate + report.export` | detalhe de rotina | `org` | gestor |
| `PUT /reports/schedules/{routine_id}` | `report.schedule.manage + report.read + report.generate + report.export` | atualização versionada de rotina | `org` | gestor |
| `POST /reports/schedules/{routine_id}/toggle` | `report.schedule.manage + report.read + report.generate + report.export` | ativação ou pausa de rotina | `org` | gestor |
| `POST /reports/schedules/{routine_id}/preview` | `report.schedule.manage + report.read + report.generate + report.export` | prévia HTML e anexos sem envio | `org` | gestor |
| `POST /reports/schedules/{routine_id}/run` | `report.schedule.manage + report.read + report.generate + report.export` | execução manual ou envio de teste idempotente | `org` | gestor |
| `GET /reports/schedules/{routine_id}/occurrences` | `report.read` | histórico paginado de ocorrências (sem expor configuração ou destinatários) | `org` | gestor, analista, consulta |
| `GET /reports/schedules/{routine_id}/occurrences/{occurrence_id}/attachments/{report_type}` | `report.schedule.manage + report.read + report.generate + report.export` | download do anexo imutável da ocorrência | `org` | gestor |
| `GET /notifications` | `notification.read` | notificações internas próprias | `org` | gestor, analista, operador, consulta |
| `GET /notifications/unread-count` | `notification.read` | total próprio não lido | `org` | gestor, analista, operador, consulta |
| `PATCH /notifications/{notification_id}/read` | `notification.read` | leitura de notificação própria | `org` | gestor, analista, operador, consulta |
| `POST /notifications/read-all` | `notification.read` | leitura em lote das notificações próprias | `org` | gestor, analista, operador, consulta |
| `GET /admin/notification-templates/policy` | `access.admin` | eventos, placeholders, canais e estado de entrega | `global` | admin |
| `GET /admin/notification-templates` | `access.admin` | catálogo e histórico de templates | `global` | admin |
| `POST /admin/notification-templates/drafts` | `access.admin` | nova versão em rascunho | `global` | admin |
| `GET /admin/notification-templates/{revision_id}` | `access.admin` | revisão imutável ou rascunho | `global` | admin |
| `PATCH /admin/notification-templates/{revision_id}` | `access.admin` | edição otimista de rascunho | `global` | admin |
| `POST /admin/notification-templates/{revision_id}/preview` | `access.admin` | prévia com dados sintéticos | `global` | admin |
| `POST /admin/notification-templates/{revision_id}/publish` | `access.admin` | publicação versionada | `global` | admin |
| `POST /admin/notification-templates/{revision_id}/deactivate` | `access.admin` | desativação controlada | `global` | admin |
| `GET /pending-items/{pending_id}/approval` | `approval.read` | solicitação e histórico de decisão | `org` | gestor, analista, operador |
| `POST /pending-items/{pending_id}/approval` | `approval.submit` | submissão para análise | `org` | gestor, analista, operador |
| `POST /approvals/{request_id}/assign` | `approval.assign` | atribuição controlada | `org` | gestor |
| `POST /approvals/{request_id}/resubmit` | `approval.submit` | reenvio após correção | `org` | gestor, analista, operador |
| `POST /approvals/{request_id}/approve` | `approval.decide` | aprovação humana | `org` | gestor |
| `POST /approvals/{request_id}/reject` | `approval.decide` | rejeição humana | `org` | gestor |
| `POST /approvals/{request_id}/return` | `approval.decide` | devolução para correção | `org` | gestor |
| `GET /executions/{execution_id}/divergences` | `artifact.read` | divergências | `org` | gestor, analista, operador |
| `GET /executions/{execution_id}/classifications` | `execution.read` | classificações | `org` | gestor, analista, operador, consulta |
| `GET /executions/{execution_id}/pending-items` | `execution.read` | pendências da execução | `org` | gestor, analista, operador, consulta |

| `GET /executions/{execution_id}/evidences` | `artifact.read` | metadados de evidência | `org` | gestor, analista, operador |
| `GET /executions/{execution_id}/evidences/{evidence_id}/download` | `artifact.export` | arquivo de evidência | `org` | gestor, analista |
| `POST /admin/users` | `access.admin` | usuário | global | admin |
| `GET /admin/users` | `access.admin` | usuários | global | admin |
| `GET /admin/users/{user_id}` | `access.admin` | usuário | global | admin |
| `PATCH /admin/users/{user_id}` | `access.admin` | usuário | global | admin |
| `POST /admin/users/{user_id}/deactivate` | `access.admin` | usuário | global | admin |
| `POST /admin/users/{user_id}/reactivate` | `access.admin` | usuário | global | admin |
| `POST /admin/users/{user_id}/block` | `access.admin` | usuário | global | admin |
| `POST /admin/users/{user_id}/unblock` | `access.admin` | usuário | global | admin |
| `DELETE /admin/users/{user_id}` | `access.admin` | usuário | global | admin |
| `POST /admin/access/groups` | `access.admin` | grupo | global | admin |
| `GET /admin/access/groups` | `access.admin` | grupos | global | admin |
| `GET /admin/access/groups/{group_id}` | `access.admin` | grupo | global | admin |
| `PATCH /admin/access/groups/{group_id}` | `access.admin` | grupo | global | admin |
| `POST /admin/access/groups/{group_id}/deactivate` | `access.admin` | grupo | global | admin |
| `POST /admin/access/groups/{group_id}/activate` | `access.admin` | grupo | global | admin |
| `POST /admin/access/roles` | `access.admin` | papel | global | admin |
| `GET /admin/access/roles` | `access.admin` | papéis | global | admin |
| `GET /admin/access/roles/{role_id}` | `access.admin` | papel | global | admin |
| `PATCH /admin/access/roles/{role_id}` | `access.admin` | papel | global | admin |
| `POST /admin/access/roles/{role_id}/deactivate` | `access.admin` | papel | global | admin |
| `POST /admin/access/roles/{role_id}/activate` | `access.admin` | papel | global | admin |
| `GET /admin/access/permissions` | `access.admin` | catálogo de permissões | global | admin |
| `GET /admin/access/organizations` | `access.admin` | catálogo ativo de organizações | global | admin |
| `PUT /admin/access/users/{left_id}/groups/{right_id}` | `access.admin` | vínculo usuário-grupo | global | admin |
| `DELETE /admin/access/users/{left_id}/groups/{right_id}` | `access.admin` | vínculo usuário-grupo | global | admin |
| `PUT /admin/access/users/{left_id}/roles/{right_id}` | `access.admin` | vínculo usuário-papel | global/org | admin |
| `DELETE /admin/access/users/{left_id}/roles/{right_id}` | `access.admin` | vínculo usuário-papel | global/org | admin |
| `PUT /admin/access/roles/{left_id}/permissions/{right_id}` | `access.admin` | vínculo papel-permissão | global | admin |
| `DELETE /admin/access/roles/{left_id}/permissions/{right_id}` | `access.admin` | vínculo papel-permissão | global | admin |
| `PUT /admin/access/groups/{left_id}/roles/{right_id}` | `access.admin` | vínculo grupo-papel | global/org | admin |
| `DELETE /admin/access/groups/{left_id}/roles/{right_id}` | `access.admin` | vínculo grupo-papel | global/org | admin |
| `PUT /admin/access/users/{left_id}/permissions/{right_id}` | `access.admin` | concessão direta | global/org | admin |
| `DELETE /admin/access/users/{left_id}/permissions/{right_id}` | `access.admin` | concessão direta | global/org | admin |
| `GET /admin/access/associations` | `access.admin` | associações de acesso | global | admin |
| `GET /admin/access/users/{user_id}/effective-permissions` | `access.admin` | permissões efetivas | global/org | admin |

O detalhamento de indicadores exige adicionalmente `execution.read` para
execuções, `business.read` para Workorders e `pending.read` para pendências. O
escopo efetivo é a interseção entre `dashboard.read` e a permissão específica.

As três sondas, `POST /auth/login` e `POST /auth/refresh` permanecem públicas;
`GET /metrics` valida sua credencial técnica própria. Upload é
restrito a `import.create`; reprocessamento a `execution.reprocess`; downloads e
futuras exportações às ações `artifact.export` e `report.export`;
administração a `access.admin`.

## Escopo por organização

A auditoria consolidada exige uma única organização autorizada por requisição,
ou exclusivamente eventos globais com concessão global explícita. Exportar
também exige `audit.read` no mesmo escopo de `audit.export`; nenhum papel
administrativo implica exportação. Consulte [audit-export.md](audit-export.md).

O escopo organizacional é **obrigatório** para dados operacionais. Cada vínculo
de papel terá `organization_scope = list` com um ou mais `organization_id`, ou
`all` quando aprovado. `all` não decorre do papel `admin`; é uma concessão
separada e auditável.

Na implementação vigente:

1. importação exigirá exatamente uma organização autorizada, registrada na
   execução e propagada aos artefatos;
2. listas aplicarão o conjunto de organizações no repositório antes de paginação
   e agregação;
3. detalhes validarão a organização do recurso no servidor;
4. Workorder, lote ou serial presente em várias organizações exigirá contexto
   inequívoco; não será escolhido pelo registro mais recente fora do escopo;
5. indicadores e exportações serão calculados somente sobre o escopo efetivo;
6. uma troca de organização na interface não altera as concessões do token.

A migration `0017` vincula cada nova execução ao UUID IAM e as entidades
derivadas herdam esse escopo pela execução. O portão `ID-P06` ainda deve
fornecer o catálogo e os responsáveis de produção.

## Segregação de função

- quem concede `access.admin`, papéis ou `organization_scope` não pode aprovar
  a própria concessão;
- `admin` não recebe automaticamente importação, reprocessamento ou exportação;
- a combinação `admin` + `gestor` é proibida em produção; exceção temporária
  exige aprovador distinto, prazo, justificativa e evento auditável;
- `operador` não reprocessa nem exporta; `analista` não importa nem reprocessa;
- reprocessamento exige justificativa/origem técnica e preserva a execução
  anterior; o ator e a sessão são auditados;
- exportação exige organização autorizada, registra ator, sessão, versão,
  formato e correlação, e nunca amplia o conjunto consultável;
- conta de serviço não recebe papel humano nem acesso interativo. Suas
  permissões são específicas ao conector e fora desta matriz humana;
- decisão OQC, liberação, planejamento e correção de sistemas de origem
  continuam fora do SYNERGIA, conforme o levantamento.

O backend deve rejeitar na atribuição combinações incompatíveis, e não apenas
na interface administrativa.

## Verificações da matriz

| Verificação obrigatória | Evidência nesta entrega | Resultado |
| --- | --- | --- |
| Completude contra OpenAPI | `python scripts/validate_access_matrix.py` compara todas as operações atuais | aprovado quando o comando termina com `OK` |
| Toda ação privada aparece | inventário acompanha automaticamente as operações privadas; saúde é a única exceção pública | coberto |
| Conflitos entre papéis | revisão cruzada das colunas e regras acima | sem papel com administração e operação por padrão; combinações críticas explicitamente proibidas |
| Acesso horizontal | regra `org` em cada rota e comportamento de listas/detalhes | implementado e coberto em PostgreSQL |
| Acesso vertical | permissão por ação, negação padrão e papéis não hierárquicos | implementado e coberto em PostgreSQL |

## Identidade corporativa e grupos

A matriz de papéis e permissões não muda com a identidade corporativa. O contrato
([corporate-identity-contract.md](corporate-identity-contract.md)) define apenas
como uma asserção chega ao `ActorContext`:

- grupo corporativo **não** é permissão: só uma entrada revisada `{grupo, papel,
  organização}` o transforma em papel, e a correspondência é exata;
- papel sem organização (global) exige marca explícita de revisão e jamais é
  derivado por convenção; `access.admin` segue sendo concedido por ação
  administrativa auditável, com a segregação de função acima;
- organização ou grupo desconhecido não concede nada, e identidade sem escopo
  efetivo é rejeitada;
- o escopo continua sendo verificado no servidor a cada requisição, e a interface
  não altera as concessões.

## Pendências para implementação

Além dos portões `ID-P01` a `ID-P07` da ADR (registro em
[corporate-identity-decisions.json](corporate-identity-decisions.json)):

| ID | Pendência | Responsável |
| --- | --- | --- |
| AUTH-P01 | confirmar se operador pode importar para qualquer organização concedida ou apenas para uma organização primária | Gestor |
| AUTH-P02 | definir dupla aprovação e retenção para concessões administrativas | TI/Gestor |
| AUTH-P03 | classificar campos sensíveis de normalizados, evidências e exportações | Segurança/DPO/Gestor |
| AUTH-P04 | definir limite operacional para exportações; os formatos iniciais aprovados são CSV e JSON | Gestor |
| AUTH-P05 | revisar esta matriz por integrante diferente do autor antes do merge | Revisor do PR |



Feedback exige vínculo organizacional ativo único, derivado no servidor. Concessões globais não criam vínculo. Autores consultam exclusivamente seus registros; triadores precisam de `feedback.triage` nesse vínculo. Nenhum payload escolhe organização.
