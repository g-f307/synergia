# Relatório da matriz de segurança

Relatório determinístico da suíte da issue #43. `permitido` e `negado`
representam os casos positivos e negativos exigidos para cada papel.

- operações privadas cobertas: 147
- papéis iniciais: 5
- combinações papel x operação: 735
- rotas públicas explicitamente verificadas: 5

| Operação | Permissão | Escopo | Permitido | Negado |
| --- | --- | --- | --- | --- |
| `GET /integrations/nfp/configuration` | `import.create` | `org` | gestor, operador | admin, analista, consulta |
| `GET /integrations/nfp/synchronizations/organizations` | `import.read` | `org` | gestor, analista, operador | admin, consulta |
| `GET /integrations/nfp/source-organizations` | `import.read` | `org` | gestor, analista, operador | admin, consulta |
| `GET /integrations/nfp/synchronizations/{organization_id}` | `import.read` | `org` | gestor, analista, operador | admin, consulta |
| `PUT /integrations/nfp/synchronizations/{organization_id}` | `nfp.manage + import.create + import.read` | `org` | gestor | admin, analista, operador, consulta |
| `POST /integrations/nfp/synchronizations/{organization_id}/run` | `nfp.manage + import.create + import.read` | `org` | gestor | admin, analista, operador, consulta |
| `POST /integrations/nfp/collections` | `import.create` | `org` | gestor, operador | admin, analista, consulta |
| `POST /integrations/nfp/rpa/ingest` | `import.create` | `org` | gestor, operador | admin, analista, consulta |
| `POST /integrations/nfp/rpa/trigger` | `import.create` | `org` | gestor, operador | admin, analista, consulta |
| `GET /integrations/nfp/collections` | `import.read` | `org` | gestor, analista, operador | admin, consulta |
| `GET /integrations/nfp/collections/{collection_id}` | `import.read` | `org` | gestor, analista, operador | admin, consulta |
| `POST /integrations/nfp/collections/{collection_id}/resume` | `import.create` | `org` | gestor, operador | admin, analista, consulta |
| `POST /integrations/nfp/collections/{collection_id}/replay` | `execution.reprocess + import.create` | `org` | gestor | admin, analista, operador, consulta |
| `GET /integrations/nfp/collections/{collection_id}/buckets` | `business.read` | `org` | gestor, analista, operador, consulta | admin |
| `GET /integrations/gerp/organizations` | `import.read` | `org` | gestor, analista, operador | admin, consulta |
| `GET /integrations/gerp/sync` | `import.read` | `org` | gestor, analista, operador | admin, consulta |
| `PUT /integrations/gerp/sync` | `import.create` | `org` | gestor, operador | admin, analista, consulta |
| `POST /integrations/gerp/sync/run` | `import.create` | `org` | gestor, operador | admin, analista, consulta |
| `POST /integrations/gerp/sync/cancel` | `import.create` | `org` | gestor, operador | admin, analista, consulta |
| `GET /integrations/gerp/wip-check` | `import.read` | `org` | gestor, analista, operador | admin, consulta |
| `GET /integrations/gmes-oqc/configuration` | `import.read` | `org` | gestor, analista, operador | admin, consulta |
| `GET /integrations/gmes-oqc/source-organizations` | `import.read` | `org` | gestor, analista, operador | admin, consulta |
| `GET /integrations/gmes-oqc/synchronizations/organizations` | `import.read` | `org` | gestor, analista, operador | admin, consulta |
| `GET /integrations/gmes-oqc/synchronizations/{organization_id}` | `import.read` | `org` | gestor, analista, operador | admin, consulta |
| `PUT /integrations/gmes-oqc/synchronizations/{organization_id}` | `import.create` | `org` | gestor, operador | admin, analista, consulta |
| `POST /integrations/gmes-oqc/synchronizations/{organization_id}/run` | `import.create` | `org` | gestor, operador | admin, analista, consulta |
| `POST /integrations/gmes-oqc/rpa/trigger` | `import.create` | `org` | gestor, operador | admin, analista, consulta |
| `GET /integrations/gmes-oqc/collections` | `import.read` | `org` | gestor, analista, operador | admin, consulta |
| `GET /integrations/gmes-oqc/collections/{collection_id}` | `import.read` | `org` | gestor, analista, operador | admin, consulta |
| `GET /integrations/gmes-oqc/collections/{collection_id}/production-facts` | `business.read` | `org` | gestor, analista, operador, consulta | admin |
| `POST /integrations/gmes-oqc/collections/{collection_id}/cancel` | `import.create` | `org` | gestor, operador | admin, analista, consulta |
| `POST /integrations/gmes-oqc/collections/{collection_id}/resume` | `import.create` | `org` | gestor, operador | admin, analista, consulta |
| `POST /integrations/gmes-oqc/collections/{collection_id}/replay` | `execution.reprocess + import.create` | `org` | gestor | admin, analista, operador, consulta |
| `POST /auth/logout` | `session.revoke.own` | `own` | admin, gestor, analista, operador, consulta |  |
| `POST /auth/logout-all` | `session.revoke.own` | `own` | admin, gestor, analista, operador, consulta |  |
| `GET /auth/sessions` | `session.revoke.own` | `own` | admin, gestor, analista, operador, consulta |  |
| `POST /auth/sessions/revoke-others` | `session.revoke.own` | `own` | admin, gestor, analista, operador, consulta |  |
| `DELETE /auth/sessions/{session_id}` | `session.revoke.own` | `own` | admin, gestor, analista, operador, consulta |  |
| `GET /feedback/policy` | `feedback.own` | `own/org` | admin, gestor, analista, operador, consulta |  |
| `POST /feedback` | `feedback.own` | `own/org` | admin, gestor, analista, operador, consulta |  |
| `GET /feedback` | `feedback.own` | `own/org` | admin, gestor, analista, operador, consulta |  |
| `GET /feedback/{feedback_id}` | `feedback.own` | `own/org` | admin, gestor, analista, operador, consulta |  |
| `GET /feedback/triage` | `feedback.triage` | `org` | gestor | admin, analista, operador, consulta |
| `GET /feedback/triage/{feedback_id}` | `feedback.triage` | `org` | gestor | admin, analista, operador, consulta |
| `PATCH /feedback/triage/{feedback_id}` | `feedback.triage` | `org` | gestor | admin, analista, operador, consulta |
| `GET /me` | `profile.own` | `own` | admin, gestor, analista, operador, consulta |  |
| `PATCH /me` | `profile.own` | `own` | admin, gestor, analista, operador, consulta |  |
| `POST /me/avatar` | `profile.own` | `own` | admin, gestor, analista, operador, consulta |  |
| `DELETE /me/avatar` | `profile.own` | `own` | admin, gestor, analista, operador, consulta |  |
| `GET /me/avatar` | `profile.own` | `own` | admin, gestor, analista, operador, consulta |  |
| `POST /imports` | `import.create` | `org` | gestor, operador | admin, analista, consulta |
| `GET /imports/policy` | `import.create` | `org` | gestor, operador | admin, analista, consulta |
| `GET /imports/{execution_id}` | `import.read` | `org` | gestor, analista, operador | admin, consulta |
| `GET /imports/{execution_id}/inspections` | `import.read` | `org` | gestor, analista, operador | admin, consulta |
| `GET /imports/{execution_id}/validation-report` | `artifact.read` | `org` | gestor, analista, operador | admin, consulta |
| `GET /imports/{execution_id}/normalized-data` | `artifact.read` | `org` | gestor, analista, operador | admin, consulta |
| `GET /imports/{execution_id}/pipeline-summary` | `import.read` | `org` | gestor, analista, operador | admin, consulta |
| `GET /imports/{execution_id}/result-summary` | `import.read` | `org` | gestor, analista, operador | admin, consulta |
| `GET /imports/{execution_id}/issues` | `import.read` | `org` | gestor, analista, operador | admin, consulta |
| `GET /imports/{execution_id}/issues/export` | `import.read` | `org` | gestor, analista, operador | admin, consulta |
| `GET /executions` | `execution.read` | `org` | gestor, analista, operador, consulta | admin |
| `GET /executions/summary` | `execution.read` | `org` | gestor, analista, operador, consulta | admin |
| `GET /me/ai-assistance-capability` | `execution.read + (ai.assistance.read ou ai.assistance.generate)` | `org` | gestor, analista | admin, operador, consulta |
| `POST /executions/{execution_id}/ai-assistance` | `execution.read + ai.assistance.generate` | `org` | gestor, analista | admin, operador, consulta |
| `GET /executions/{execution_id}/ai-assistance/latest` | `execution.read + ai.assistance.read` | `org` | gestor, analista | admin, operador, consulta |
| `GET /executions/{execution_id}` | `execution.read` | `org` | gestor, analista, operador, consulta | admin |
| `GET /workorders/{workorder_number}` | `business.read` | `org` | gestor, analista, operador, consulta | admin |
| `GET /search` | `business.read` | `org` | gestor, analista, operador, consulta | admin |
| `GET /lots/{lot_number}` | `business.read` | `org` | gestor, analista, operador, consulta | admin |
| `GET /serials/{serial_number}` | `business.read` | `org` | gestor, analista, operador, consulta | admin |
| `GET /pending-items` | `pending.read` | `org` | gestor, analista, operador, consulta | admin |
| `GET /pending-items/{pending_id}` | `pending.read` | `org` | gestor, analista, operador, consulta | admin |
| `GET /history` | `audit.read` | `org` | admin, gestor, analista | operador, consulta |
| `GET /audit/events` | `audit.read` | `org/global` | admin, gestor, analista | operador, consulta |
| `GET /audit/events/export` | `audit.export` | `org/global` | gestor, analista | admin, operador, consulta |
| `GET /workorders/{workorder_number}/consolidated-result` | `business.read` | `org` | gestor, analista, operador, consulta | admin |
| `POST /executions/{execution_id}/reprocess` | `execution.reprocess` | `org` | gestor | admin, analista, operador, consulta |
| `GET /indicators` | `dashboard.read` | `org` | gestor, analista, operador, consulta | admin |
| `GET /indicators/{entity}` | `dashboard.read` | `org` | gestor, analista, operador, consulta | admin |
| `POST /reports` | `report.generate` | `org` | gestor | admin, analista, operador, consulta |
| `POST /reports/{report_id}/versions` | `report.generate` | `org` | gestor | admin, analista, operador, consulta |
| `GET /reports` | `report.read` | `org` | gestor, analista, consulta | admin, operador |
| `GET /reports/policy` | `report.read` | `org` | gestor, analista, consulta | admin, operador |
| `GET /reports/{report_id}` | `report.read` | `org` | gestor, analista, consulta | admin, operador |
| `GET /reports/{report_id}/versions` | `report.read` | `org` | gestor, analista, consulta | admin, operador |
| `GET /reports/{report_id}/versions/{version}` | `report.read` | `org` | gestor, analista, consulta | admin, operador |
| `GET /reports/{report_id}/versions/{version}/export` | `report.export` | `org` | gestor, analista | admin, operador, consulta |
| `POST /reports/{report_id}/versions/{version}/cancel` | `report.cancel` | `org` | gestor | admin, analista, operador, consulta |
| `GET /reports/schedules/options` | `report.schedule.manage + report.read + report.generate + report.export` | `org` | gestor | admin, analista, operador, consulta |
| `GET /reports/schedules/recipients` | `report.schedule.manage + report.read + report.generate + report.export` | `org` | gestor | admin, analista, operador, consulta |
| `POST /reports/schedules/recipients` | `access.admin` | `global` | admin | gestor, analista, operador, consulta |
| `POST /reports/schedules/recipients/revoke` | `access.admin` | `global` | admin | gestor, analista, operador, consulta |
| `GET /reports/schedules` | `report.schedule.manage + report.read + report.generate + report.export` | `org` | gestor | admin, analista, operador, consulta |
| `POST /reports/schedules` | `report.schedule.manage + report.read + report.generate + report.export` | `org` | gestor | admin, analista, operador, consulta |
| `GET /reports/schedules/{routine_id}` | `report.schedule.manage + report.read + report.generate + report.export` | `org` | gestor | admin, analista, operador, consulta |
| `PUT /reports/schedules/{routine_id}` | `report.schedule.manage + report.read + report.generate + report.export` | `org` | gestor | admin, analista, operador, consulta |
| `POST /reports/schedules/{routine_id}/toggle` | `report.schedule.manage + report.read + report.generate + report.export` | `org` | gestor | admin, analista, operador, consulta |
| `POST /reports/schedules/{routine_id}/preview` | `report.schedule.manage + report.read + report.generate + report.export` | `org` | gestor | admin, analista, operador, consulta |
| `POST /reports/schedules/{routine_id}/run` | `report.schedule.manage + report.read + report.generate + report.export` | `org` | gestor | admin, analista, operador, consulta |
| `GET /reports/schedules/{routine_id}/occurrences` | `report.read` | `org` | gestor, analista, consulta | admin, operador |
| `GET /reports/schedules/{routine_id}/occurrences/{occurrence_id}/attachments/{report_type}` | `report.schedule.manage + report.read + report.generate + report.export` | `org` | gestor | admin, analista, operador, consulta |
| `GET /notifications` | `notification.read` | `org` | gestor, analista, operador, consulta | admin |
| `GET /notifications/unread-count` | `notification.read` | `org` | gestor, analista, operador, consulta | admin |
| `PATCH /notifications/{notification_id}/read` | `notification.read` | `org` | gestor, analista, operador, consulta | admin |
| `POST /notifications/read-all` | `notification.read` | `org` | gestor, analista, operador, consulta | admin |
| `GET /admin/notification-templates/policy` | `access.admin` | `global` | admin | gestor, analista, operador, consulta |
| `GET /admin/notification-templates` | `access.admin` | `global` | admin | gestor, analista, operador, consulta |
| `POST /admin/notification-templates/drafts` | `access.admin` | `global` | admin | gestor, analista, operador, consulta |
| `GET /admin/notification-templates/{revision_id}` | `access.admin` | `global` | admin | gestor, analista, operador, consulta |
| `PATCH /admin/notification-templates/{revision_id}` | `access.admin` | `global` | admin | gestor, analista, operador, consulta |
| `POST /admin/notification-templates/{revision_id}/preview` | `access.admin` | `global` | admin | gestor, analista, operador, consulta |
| `POST /admin/notification-templates/{revision_id}/publish` | `access.admin` | `global` | admin | gestor, analista, operador, consulta |
| `POST /admin/notification-templates/{revision_id}/deactivate` | `access.admin` | `global` | admin | gestor, analista, operador, consulta |
| `GET /pending-items/{pending_id}/approval` | `approval.read` | `org` | gestor, analista, operador | admin, consulta |
| `POST /pending-items/{pending_id}/approval` | `approval.submit` | `org` | gestor, analista, operador | admin, consulta |
| `POST /approvals/{request_id}/assign` | `approval.assign` | `org` | gestor | admin, analista, operador, consulta |
| `POST /approvals/{request_id}/resubmit` | `approval.submit` | `org` | gestor, analista, operador | admin, consulta |
| `POST /approvals/{request_id}/approve` | `approval.decide` | `org` | gestor | admin, analista, operador, consulta |
| `POST /approvals/{request_id}/reject` | `approval.decide` | `org` | gestor | admin, analista, operador, consulta |
| `POST /approvals/{request_id}/return` | `approval.decide` | `org` | gestor | admin, analista, operador, consulta |
| `GET /executions/{execution_id}/divergences` | `artifact.read` | `org` | gestor, analista, operador | admin, consulta |
| `GET /executions/{execution_id}/classifications` | `execution.read` | `org` | gestor, analista, operador, consulta | admin |
| `GET /executions/{execution_id}/pending-items` | `execution.read` | `org` | gestor, analista, operador, consulta | admin |
| `GET /executions/{execution_id}/evidences` | `artifact.read` | `org` | gestor, analista, operador | admin, consulta |
| `GET /executions/{execution_id}/evidences/{evidence_id}/download` | `artifact.export` | `org` | gestor, analista | admin, operador, consulta |
| `POST /admin/users` | `access.admin` | `global` | admin | gestor, analista, operador, consulta |
| `GET /admin/users` | `access.admin` | `global` | admin | gestor, analista, operador, consulta |
| `GET /admin/users/{user_id}` | `access.admin` | `global` | admin | gestor, analista, operador, consulta |
| `PATCH /admin/users/{user_id}` | `access.admin` | `global` | admin | gestor, analista, operador, consulta |
| `POST /admin/users/{user_id}/deactivate` | `access.admin` | `global` | admin | gestor, analista, operador, consulta |
| `POST /admin/users/{user_id}/reactivate` | `access.admin` | `global` | admin | gestor, analista, operador, consulta |
| `POST /admin/users/{user_id}/block` | `access.admin` | `global` | admin | gestor, analista, operador, consulta |
| `POST /admin/users/{user_id}/unblock` | `access.admin` | `global` | admin | gestor, analista, operador, consulta |
| `DELETE /admin/users/{user_id}` | `access.admin` | `global` | admin | gestor, analista, operador, consulta |
| `POST /admin/access/groups` | `access.admin` | `global` | admin | gestor, analista, operador, consulta |
| `GET /admin/access/groups` | `access.admin` | `global` | admin | gestor, analista, operador, consulta |
| `GET /admin/access/groups/{group_id}` | `access.admin` | `global` | admin | gestor, analista, operador, consulta |
| `PATCH /admin/access/groups/{group_id}` | `access.admin` | `global` | admin | gestor, analista, operador, consulta |
| `POST /admin/access/groups/{group_id}/deactivate` | `access.admin` | `global` | admin | gestor, analista, operador, consulta |
| `POST /admin/access/groups/{group_id}/activate` | `access.admin` | `global` | admin | gestor, analista, operador, consulta |
| `POST /admin/access/roles` | `access.admin` | `global` | admin | gestor, analista, operador, consulta |
| `GET /admin/access/roles` | `access.admin` | `global` | admin | gestor, analista, operador, consulta |
| `GET /admin/access/roles/{role_id}` | `access.admin` | `global` | admin | gestor, analista, operador, consulta |
| `PATCH /admin/access/roles/{role_id}` | `access.admin` | `global` | admin | gestor, analista, operador, consulta |
| `POST /admin/access/roles/{role_id}/deactivate` | `access.admin` | `global` | admin | gestor, analista, operador, consulta |
| `POST /admin/access/roles/{role_id}/activate` | `access.admin` | `global` | admin | gestor, analista, operador, consulta |
| `GET /admin/access/permissions` | `access.admin` | `global` | admin | gestor, analista, operador, consulta |
| `GET /admin/access/organizations` | `access.admin` | `global` | admin | gestor, analista, operador, consulta |
| `PUT /admin/access/users/{left_id}/groups/{right_id}` | `access.admin` | `global` | admin | gestor, analista, operador, consulta |
| `DELETE /admin/access/users/{left_id}/groups/{right_id}` | `access.admin` | `global` | admin | gestor, analista, operador, consulta |
| `PUT /admin/access/users/{left_id}/roles/{right_id}` | `access.admin` | `global/org` | admin | gestor, analista, operador, consulta |
| `DELETE /admin/access/users/{left_id}/roles/{right_id}` | `access.admin` | `global/org` | admin | gestor, analista, operador, consulta |
| `PUT /admin/access/roles/{left_id}/permissions/{right_id}` | `access.admin` | `global` | admin | gestor, analista, operador, consulta |
| `DELETE /admin/access/roles/{left_id}/permissions/{right_id}` | `access.admin` | `global` | admin | gestor, analista, operador, consulta |
| `PUT /admin/access/groups/{left_id}/roles/{right_id}` | `access.admin` | `global/org` | admin | gestor, analista, operador, consulta |
| `DELETE /admin/access/groups/{left_id}/roles/{right_id}` | `access.admin` | `global/org` | admin | gestor, analista, operador, consulta |
| `PUT /admin/access/users/{left_id}/permissions/{right_id}` | `access.admin` | `global/org` | admin | gestor, analista, operador, consulta |
| `DELETE /admin/access/users/{left_id}/permissions/{right_id}` | `access.admin` | `global/org` | admin | gestor, analista, operador, consulta |
| `GET /admin/access/associations` | `access.admin` | `global` | admin | gestor, analista, operador, consulta |
| `GET /admin/access/users/{user_id}/effective-permissions` | `access.admin` | `global/org` | admin | gestor, analista, operador, consulta |

## Evidências automatizadas

- `test_security_matrix_persistence.py`: 735 requisições HTTP reais
  com JWT, papéis e permissões carregados do PostgreSQL;
- `test_security_regression.py`: completude OpenAPI, mass assignment,
  respostas uniformes e ausência de segredos;
- `test_auth.py`: tokens expirados, adulterados, emissor, audiência
  e algoritmo inválidos;
- `test_auth_persistence.py`: replay sequencial e concorrente,
  revogação, usuário bloqueado e auditoria de autenticação;
- `test_authorization_persistence.py`: escopo horizontal e vertical,
  mudança de papel, sessão revogada e auditoria de negações;
- PostgreSQL 16: todos os testes `integration` no job `project-data`.

A suíte usa somente UUIDs, domínios `.invalid` e dados sintéticos.
