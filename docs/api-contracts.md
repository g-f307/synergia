# Contratos da API

A API `0.27.0` (entrega de rotinas de relatórios por e-mail, #254) acrescenta os endpoints sob `/reports/schedules` (todos exigindo `report.schedule.manage`, `report.read`, `report.generate` e `report.export` na organização ativa; migrations `0048`–`0050`):
- `GET /reports/schedules/options`: retorna organizações autorizadas, tipos de relatório (`workorder_consolidated`, `oqc_summary`), formatos (`csv`, `json`) e políticas.
- `GET /reports/schedules/recipients?organization_id=<UUID>`, `POST /reports/schedules/recipients` (`201`) e `POST /reports/schedules/recipients/revoke`: listam, autorizam e revogam destinatários por organização.
- `GET /reports/schedules?organization_id=<UUID>&page=1&page_size=25` e `POST /reports/schedules` (`201`): listam e criam rotinas com revisões imutáveis e cálculo de `next_run_at` em UTC.
- `GET /reports/schedules/{routine_id}`, `PUT /reports/schedules/{routine_id}` (concorrência otimista por `expected_revision`) e `POST /reports/schedules/{routine_id}/toggle`: consultam, alteram e ativam/pausam rotinas.
- `POST /reports/schedules/{routine_id}/preview`: renderiza o template v16 e materializa o pacote imutável da prévia (anexos CSV/JSON + metadados, TTL de 24h) retornando `preview_id`, sem enfileirar envio.
- `POST /reports/schedules/{routine_id}/run` (`202`): reserva execução imediata ou envio de teste idempotente por `request_id` (vinculável ao `preview_id` materializado para preservar bytes/hashes exatos), bloqueando com `409` quando há ocorrência ativa/`uncertain` ou prévia expirada/alterada/já consumida.
- `GET /reports/schedules/{routine_id}/occurrences?page=1&page_size=25` e `GET /reports/schedules/{routine_id}/occurrences/{occurrence_id}/attachments/{report_type}`: expõem histórico paginado e download dos anexos imutáveis com `X-Content-Type-Options: nosniff` e `ETag` SHA-256.

A API `0.26.0` acrescenta a integração híbrida GMES/OQC (#249), com **RPA Total
Decision como canal principal** e **API GMES Local como canal complementar**:
`GET /integrations/gmes-oqc/configuration`, `GET /integrations/gmes-oqc/source-organizations`,
`GET /integrations/gmes-oqc/synchronizations/organizations`,
`GET/PUT /integrations/gmes-oqc/synchronizations/{organization_id}`,
`POST /integrations/gmes-oqc/synchronizations/{organization_id}/run` (`202`),
`POST /integrations/gmes-oqc/rpa/trigger` (`202`),
`GET /integrations/gmes-oqc/collections`,
`GET /integrations/gmes-oqc/collections/{collection_id}`,
`GET /integrations/gmes-oqc/collections/{collection_id}/production-facts`,
`POST /integrations/gmes-oqc/collections/{collection_id}/cancel` (`200`),
`POST /integrations/gmes-oqc/collections/{collection_id}/resume` (`202`) e
`POST /integrations/gmes-oqc/collections/{collection_id}/replay` (`201`, offline).
Ambos os canais iniciam desabilitados (`GMES_RPA_ENABLED=false`,
`GMES_API_ENABLED=false`, fail-closed `503 gmes_rpa_disabled`), e a gestão da
sincronização exige `import.create` e `import.read` no escopo da organização
(alinhada ao GERP; migration aditiva `0047`). Ver [guia GMES/OQC](gmes-oqc-integration.md).

A integração GERP OQC WIP Check (#242) acrescenta os endpoints sob `/integrations/gerp`:
- `GET /integrations/gerp/organizations` (`import.read`): lista organizações ativas autorizadas.
- `GET /integrations/gerp/sync?organization_id=<UUID>` (`import.read`): retorna configuração de agendamento, execução ativa com barra de progresso real (`stage`, `progress_percent`, `current_organization`, `completed_organizations`, `total_organizations`) e histórico recente.
- `PUT /integrations/gerp/sync` (`import.create`): persiste agendamento diário (`enabled`, `timezone`, `daily_time`, `lookback_days`, `responsibilities`).
- `POST /integrations/gerp/sync/run` (`202`, `import.create`): enfileira execução manual imediata, rejeitando execução concorrente na mesma organização com `409 gerp_run_already_active`.
- `POST /integrations/gerp/sync/cancel` (`import.create`): cancela a execução ativa na organização e impede a publicação do lote cancelado.
- `GET /integrations/gerp/wip-check?organization_id=<UUID>&run_id=<UUID>&page=1&page_size=50` (`import.read`, holds exigem `business.read`): retorna o lote consolidado no contrato `gerp-wip-rpa@1.0.0` de forma paginada.

Disparos manuais e ativação de agendamentos retornam `503 gerp_rpa_disabled`
quando `GERP_RPA_ENABLED` está false. A pausa e as consultas autorizadas continuam
disponíveis.

A API `0.24.0` acrescenta o fallback RPA para N-FP (#245):
`POST /integrations/nfp/rpa/ingest` (`201`, ingestão idempotente de lotes
`nfp-rpa@1.0.0` com revalidação de delegação e lock atômico por chave e
fingerprint) e `POST /integrations/nfp/rpa/trigger` (`202`, enfileiramento
manual na fila durável, consumido pelo `nfp-worker` mesmo quando
`NFP_ENABLED=false`). Ambas exigem `NFP_RPA_FALLBACK_ENABLED=true` (fail-closed
`503 nfp_rpa_disabled`) e permissão `import.create` na organização ativa.
`CollectionStatus` passa a expor `executor` opcional, e
`POST /integrations/nfp/collections/{collection_id}/replay` retorna
`409 nfp_replay_not_supported` para coletas `nfp-rpa:fallback`. Ver
[fallback RPA N-FP](nfp-rpa-fallback.md).

A API `0.20.0` acrescenta a coleta N-FP assíncrona sob `/integrations/nfp`
(#234), sem alterar uploads manuais ou quantidades de indicadores. Solicitação
estrita recebe IAM, período inclusivo e UUID idempotente e retorna 202 durável.
Leitura de progresso usa `import.read`; buckets diários usam `business.read`;
retomada usa `import.create`; reprodução exige também `execution.reprocess`.
Decimais são strings JSON exatas. Artefatos e credencial externa não são expostos.
O [contrato N-FP](nfp-api-integration.md) especifica filtros, organização/planta,
deduplicação, estados, limites e operação do worker. Validação na rede LG permanece
pendente; não é inferida dos testes sintéticos.

Os contratos administrativos de usuarios, incluindo autorizacao temporaria por
contexto confiavel, filtros, concorrencia otimista e ciclo de vida, estao em
[user-administration.md](user-administration.md). O OpenAPI publica essas rotas
sob a tag `user administration`.

Consulte também [Acompanhamento de execuções](execution-monitoring.md) para os
contratos integrados de estado, divergências, classificações, pendências e evidências.

A API FastAPI é a fronteira pública do backend. Clientes não devem consultar o
PostgreSQL nem ler arquivos importados diretamente. A especificação executável
fica em `/openapi.json` e a interface interativa em `/docs`.

A API emite sessões, access tokens JWT e refresh tokens rotativos conforme
[autenticação e sessões](authentication.md). Login local permanece restrito a
ambientes não produtivos; a integração corporativa continua bloqueada pelos
portões da [ADR 0001](adr/0001-identity-strategy.md). A aplicação de RBAC e
escopo organizacional a todas as operações existentes será incremental.

## Recursos e códigos HTTP

A API `0.22.0` acrescenta projeções opcionais de apresentação (#204):

- Catálogo e detalhe de execuções expõem `display_context` com `source_code`,
  `source_name`, `file_name`, `file_count` e `started_at`. O nome vem de
  `source_files.file_name`, sanitizado e limitado a 180 caracteres; aparece
  somente quando há um arquivo. Zero ou múltiplos arquivos retornam nome nulo.
- Status/resumo de importação e conflitos `duplicate_file` acrescentam
  `duplicate_of` com `execution_id`, `started_at`,
  `submitted_by_display_name`, `status` e `outcome`. O original exige
  `import.read` no seu escopo organizacional; sem autorização, seu ID e contexto
  ficam nulos/ausentes. Nome de remetente inexistente ou inativo é nulo.
- Catálogo, histórico e detalhe de relatórios acrescentam
  `execution_display_context`. `requested_by_display_name` é nulo para usuário
  inativo ou ausente. As projeções usam as autorizações das rotas existentes.
- Downloads usam `<tipo>-<referência UTC YYYYMMDD-HHmmss>-v<versão>-<código curto>.<formato>`:
  tipos conhecidos são `consolidado-workorders` e `sumario-oqc`; o código curto
  contém os oito primeiros caracteres alfanuméricos do `report_id`.
  `Content-Disposition` restringe o nome a `[a-zA-Z0-9._-]` e remove controles.

IDs de auditoria, rotas, deduplicação, formatos de conteúdo e persistência
permanecem compatíveis. Os campos novos aceitam ausência/nulo no cliente legado;
nenhuma migration é necessária.

A API `0.21.0` impede verificação manual de e-mail por administradores (#198) e
acrescenta os campos somente leitura `verification_status`
(`unverified|legacy_admin_attested|verified_by_provider`), `verified_at` e
`legacy_attested_at` aos e-mails de `/admin/users` e `/me`. `POST /admin/users`
e `PATCH /admin/users/{user_id}` mantêm temporariamente `is_verified` apenas
quando `false` (ou ausente); `is_verified=true` retorna `422` com código
`email_verification_read_only` antes de qualquer mutação, mesmo para
`access.admin`. A migration `0042` converte marcações históricas para
`legacy_admin_attested` preservando `legacy_attested_at` e removendo o sinal de
prova (`is_verified=false`, `verified_at=NULL`). O canal de e-mail recusa
atestação legada com `state=skipped` e `failure_code=legacy_attestation_not_verified`.

A API `0.20.0` acrescenta o campo aditivo `data_coverage` (`status` em
`complete|partial|unknown`, `missing_sources` e `quantity_fields_missing`) a
`GET /workorders/{workorder_number}` e
`GET /workorders/{workorder_number}/consolidated-result` (#197), preservando
`processing_status` como estado técnico do processamento. O conjunto de fontes
esperadas é resolvido a partir da `pipeline_version` persistida na execução
selecionada (contrato `1.0.0`: `N-FP`, `GMES/OQC`, `OWM`, `TMS`), e
`missing_sources` é derivado exclusivamente da proveniência persistida em
`consolidated_field_provenance` para `(workorder_id, execution_id)`, sem inferir
fonte ausente a partir de quantidades `NULL`; `quantity_fields_missing` lista os
campos nulos entre as seis quantidades (`0` é valor informado). Execuções com
versão de contrato desconhecida ou registros com proveniência ausente/incompleta
retornam `status=unknown` com `missing_sources=[]`, sem promoção retroativa a
`complete` nem acusação falsa de fontes ausentes.

A API `0.19.0` acrescenta `workorders_current` e `quantities_coverage` a
`GET /indicators` (#196), usando snapshots atuais sem misturar versões.
Os campos legados `workorders` e `quantities` permanecem históricos e inalterados.
`GET /indicators/workorders?view=current` usa a mesma seleção, com paginação
posterior; o default `history` preserva clientes antigos. As listagens retornam
`view` e `scope`, explicitando a interseção de permissões. Cobertura significa
presença de quantidades informadas, não aplicabilidade ou garantia de fontes.
Exemplos e regras em [indicator-coverage.md](indicator-coverage.md).

A API `0.18.0` acrescenta a seleção `view=current|history` à busca de Workorders
(#195), preservando `history` como default. A versão atual é selecionada por
organização IAM e número, após autorização e recorte, antes de contar/paginar.
Busca e detalhe expõem a identidade do snapshot e permitem organização,
execução e período explícitos. Detalhe sem contexto suficiente para distinguir
organizações autorizadas retorna `409 ambiguous_workorder`; acesso fora de
escopo continua 404. Veja o [contrato de snapshots](workorder-snapshots.md).

A API `0.17.0` acrescenta o campo aditivo `ref_id` aos itens de `state_history`
em `GET /executions/{execution_id}` e às coleções paginadas
`GET /executions/{execution_id}/divergences`, `classifications`, `pending` e
`evidences`, além do parâmetro opcional de query `reference` nessas quatro
rotas paginadas (#227). Quando `reference` corresponde a um registro da
execução na aba consultada (e compatível com os filtros ativos em
`divergences`), o backend resolve automaticamente a página correspondente e a
retorna em `pagination.page` com a ordenação solicitada. Referências ausentes,
fora dos filtros ativos ou com prefixo incompatível com a aba (`DIV-`, `PEN-`,
`CLA-`, `EVI-`, `HIS-`) não alteram a página solicitada nem retornam erro,
mantendo a paginação padrão; valores fora do formato aceito pela query retornam
`422`. O contrato de permissões (`execution.read`, `artifact.read`) e o escopo
organizacional permanecem inalterados; veja também
[Acompanhamento de execuções](execution-monitoring.md) e
[Assistência na interface web](ai-assistance-web.md).

A API `0.16.0` acrescenta o [resultado persistido da importação](import-result-summary.md)
em `GET /imports/{execution_id}/result-summary`. Exige `import.read` e distingue
disponibilidade do resumo de estado da execução e de existência do artefato.
Inclui também `GET /imports/{execution_id}/issues` e `issues/export`, com
divergências paginadas/CSV sanitizados sob `import.read` no mesmo escopo.
As rotas legadas permanecem disponíveis com seus contratos anteriores.
Diagnóstico operacional: [resumo/divergências indisponíveis](runbooks/import-result-unavailable.md).
Aceite e roteiro reproduzível: [validação da #194](import-diagnostics-validation.md).

A API `0.15.0` acrescenta `GET /executions/summary`, `outcome` ao catálogo/detalhe
e `execution_summary` a `/indicators` (#193). O campo `lifecycle` e o mapa
`executions` legado permanecem compatíveis; novas métricas usam o agregado
canônico. Escopos, limites UTC inclusivos, filtros e compatibilidade temporal
estão em [Acompanhamento de execuções](execution-monitoring.md#situação-canônica-e-agregado-autorizado-193).

A API `0.14.0` retira da aplicação operacional as rotas experimentais
`/ai/quality/scenarios` e `/ai/quality/scenarios/{scenario_id}/explanations`
(#192). As entregas #179 e #183 permanecem registradas como antecedentes
experimentais em `scripts/`, sem exposição na API ou no bundle web.

A API `0.13.0` acrescenta a sonda técnica autenticada
`GET /operations/ai-assistance/health`, independente da readiness, e a suspensão
apenas da geração da assistência. O contrato de resultado `1.0.0` permanece
inalterado; veja [ai-assistance-api.md](ai-assistance-api.md).

A API 0.10.0 acrescenta consulta e exportação sanitizada de auditoria, sem
alterar `GET /history`. Filtros, limites, formatos e erros estão em
[audit-export.md](audit-export.md); campos e emissores estão no
[inventário versionado](audit-event-inventory.json).

| Método e rota | Resultado | Sucesso |
| --- | --- | --- |
| `GET /audit/events` | auditoria consolidada, sanitizada, filtrada e paginada em escopo único | `200` |
| `GET /audit/events/export` | arquivo JSON/CSV com manifest; exige consulta e exportação no mesmo escopo | `200` |
| `GET /health/live` | confirma que o processo responde, sem consultar dependências | `200` |
| `GET /health/ready` | confirma PostgreSQL, schema e armazenamento; falha fechada | `200`/`503` |
| `GET /health` | apresenta estado sanitizado de dependências críticas e opcionais | `200`/`503` |
| `GET /metrics` | métricas Prometheus com credencial técnica dedicada | `200` |
| `GET /operations/ai-assistance/health` | sonda informativa do runtime, com a credencial técnica de observabilidade; sem inferência | `200`/`401`/`503` |
| `POST /auth/login` | cria sessão e emite access/refresh pelo adaptador configurado; hoje só o local (desenvolvimento, teste e homologação temporária); `503 identity_adapter_unavailable` quando desabilitado e `503 auth_configuration_invalid` com configuração inválida; contrato corporativo em [corporate-identity-contract.md](corporate-identity-contract.md) | `200` |
| `GET /me` | consulta identidade e preferências próprias | `200` |
| `PATCH /me` | atualiza perfil, notificações e aparência próprias com versão otimista | `200` |
| `POST /me/avatar` | valida e grava avatar próprio | `201` |
| `GET /me/avatar` | baixa avatar próprio após autenticação | `200` |
| `DELETE /me/avatar` | remove avatar próprio | `200` |
| `POST /auth/refresh` | rotaciona refresh e renova access | `200` |
| `POST /auth/logout` | revoga a sessão atual | `200` |
| `POST /auth/logout-all` | revoga as sessões próprias | `200` |
| `GET /auth/sessions` | lista somente sessões próprias ativas com metadados sanitizados | `200` |
| `DELETE /auth/sessions/{session_id}` | revoga sessão própria específica; `404` uniforme para ausente, alheia ou inativa | `200` |
| `POST /auth/sessions/revoke-others` | revoga outras sessões próprias, mantendo a atual | `200` |
| `POST /imports` | inicia uma importação rastreável | `201` |
| `GET /imports/policy` | políticas por fonte e organizações ativas autorizadas | `200` |
| `GET /imports/{execution_id}/inspections` | decisões de segurança dos arquivos | `200` |
| `GET /executions` | catálogo paginado e filtrado no escopo autorizado, com `generated_at` UTC referente ao cálculo da resposta | `200` |
| `GET /executions/{execution_id}` | estado e tentativa da execução | `200` |
| `GET /imports/{execution_id}/validation-report` | erros e avisos | `200` |
| `GET /workorders/{workorder_number}` | Workorder, lotes e seriais | `200` |
| `GET /search` | busca exata e paginada por Workorder, lote ou serial | `200` |
| `GET /lots/{lot_number}` | lote e seus seriais | `200` |
| `GET /serials/{serial_number}` | serial, lote e Workorder | `200` |
| `GET /pending-items` | fila de pendências | `200` |
| `GET /pending-items/{pending_id}` | detalhe da pendência | `200` |
| `GET /history` | eventos auditáveis | `200` |
| `GET /workorders/{workorder_number}/consolidated-result` | consolidado | `200` |
| `POST /executions/{execution_id}/reprocess` | cria nova tentativa | `202` |
| `GET /indicators` | totais legados e cobertura de Workorders atuais; aceita os filtros documentados do painel | `200` |
| `GET /indicators/{entity}` | registros paginados do indicador; exige `dashboard.read` e permissão específica da entidade | `200` |
| `GET /indicators/{entity}` | registros paginados relacionados aos indicadores com o mesmo escopo e período | `200` |
| `GET /admin/access/permissions` | catálogo versionado de permissões | `200` |
| `GET /admin/access/organizations` | organizações ativas para escopo administrativo | `200` |
| `GET /admin/access/associations` | associações paginadas e filtráveis por entidade, organização e estado | `200` |
| `GET /admin/access/users/{user_id}/effective-permissions` | permissões efetivas e origens | `200` |
| `POST /reports` | gera e persiste o primeiro snapshot de um relatório | `201` |
| `POST /reports/{report_id}/versions` | gera uma nova versão sem sobrescrever anteriores | `201` |
| `GET /reports` | catálogo paginado, mostrando a versão mais recente | `200` |
| `GET /reports/policy` | tipos, filtros, formatos e organizações disponíveis na jornada web | `200` |
| `GET /reports/{report_id}` | dados da versão mais recente | `200` |
| `GET /reports/{report_id}/versions` | histórico paginado | `200` |
| `GET /reports/{report_id}/versions/{version}` | metadados e snapshot de uma versão | `200` |
| `GET /reports/{report_id}/versions/{version}/export` | exporta o snapshot persistido em CSV ou JSON | `200` |
| `POST /reports/{report_id}/versions/{version}/cancel` | cancela uma geração ainda em andamento | `200` |
| `GET /notifications` | lista paginada de notificações internas próprias | `200` |
| `GET /notifications/unread-count` | conta notificações próprias não lidas | `200` |
| `PATCH /notifications/{notification_id}/read` | persiste a leitura individual com versão otimista | `200` |
| `POST /notifications/read-all` | persiste a leitura em lote dentro do escopo atual | `200` |
| `GET /admin/notification-templates/policy` | eventos permitidos, placeholders, canais, locales e estado do e-mail | `200` |
| `GET /admin/notification-templates` | catálogo paginado e histórico filtrável de revisões | `200` |
| `POST /admin/notification-templates/drafts` | cria nova revisão editável e auditada | `201` |
| `GET /admin/notification-templates/{revision_id}` | consulta uma revisão exata | `200` |
| `PATCH /admin/notification-templates/{revision_id}` | altera somente rascunho com versão otimista | `200` |
| `POST /admin/notification-templates/{revision_id}/preview` | renderiza prévia exclusivamente sintética | `200` |
| `POST /admin/notification-templates/{revision_id}/publish` | publica e ativa uma revisão imutável | `200` |
| `POST /admin/notification-templates/{revision_id}/deactivate` | encerra a ativação sem excluir histórico | `200` |

Recursos inexistentes retornam `404`, estado incompatível retorna `409`, corpo
ou parâmetros inválidos retornam `422`, arquivo acima do limite retorna `413`,
tipo/extensão incompatível retorna `415`, e falhas inesperadas retornam `500`
sem expor detalhes internos.

## Erros padronizados

Toda resposta de erro possui o mesmo envelope:

```json
{
  "error": {
    "code": "execution_not_found",
    "message": "Execution não encontrado",
    "details": {"identifier": "exec-inexistente"}
  }
}
```

`code` é estável para tratamento pelo frontend; `message` é legível; `details`
traz somente contexto seguro. Erros de validação usam
`request_validation_error` e incluem uma lista `issues`.

## Importação com múltiplas fontes

`POST /imports` aceita um ou mais pares `source`/`file` em `multipart/form-data`.
Os campos são posicionais: a primeira fonte descreve o primeiro arquivo, e assim
por diante. Quantidades diferentes retornam `422` com
`source_file_mismatch`. Um único par mantém o comportamento anterior.

Todos os arquivos do pedido pertencem ao mesmo `execution_id`. Cada arquivo é
reservado no banco antes do pipeline e recebe um `source_file_id` real, usado
nos registros importados, normalizados e na proveniência consolidada. A
normalização de todas as fontes elegíveis é reunida antes da consolidação, o que
torna alcançáveis a precedência e as divergências multifuente pelo fluxo HTTP.

Antes da reserva e do pipeline, cada arquivo permanece em quarentena e passa
pela política da fonte. Uma rejeição retorna `reason_code` estável e deixa
metadados consultáveis em `GET /imports/{execution_id}/inspections`; a resposta
nunca inclui caminho absoluto, chave de storage ou nome interno. Formatos,
limites, inspeções de conteúdo e retenção estão em
[upload-security.md](upload-security.md).

A fonte `WO Status` (somente XLSX) reúne abas de várias fontes lógicas: cada aba
autorizada entra no pipeline com a fonte N-FP, OWM ou TMS, e `GET /imports/policy`
lista a política da fonte composta. Os adapters, as abas e os códigos de rejeição por
linha estão em [wo-status-adapters.md](wo-status-adapters.md).

Uma rejeição por capacidade de uma planilha (`workbook_*`, `ingestion_*`,
`no_authorized_sheet` e `unreadable_workbook`) usa o envelope de erro comum e
acrescenta a `error.details` os campos `guidance` e, quando aplicável, `limit`,
`observed` e `sheet`. Os limites `workbook_*` respondem `413`; os demais,
`422`. A execução termina como `failed` com o código como motivo, sem registros
parciais, e o mesmo arquivo pode ser reenviado depois de ajustado o orçamento.
Os códigos e a operação estão em
[xlsx-ingestion-budget.md](xlsx-ingestion-budget.md).

## Paginação, filtros e ordenação

`GET /executions`, `GET /pending-items` e `GET /history` aceitam `page` (padrão `1`) e
`page_size` (padrão `25`, máximo `100`). A resposta informa:

```json
{
  "items": [],
  "pagination": {"page": 1, "page_size": 25, "total": 0, "pages": 0},
  "sort": "oldest",
  "generated_at": "2026-09-04T12:00:00Z"
}
```

Em `GET /executions`, o `page_size` padrão é `20`. O campo `generated_at` é o
instante UTC, com fuso horário, em que o servidor calculou o catálogo. Ele pode
ser usado pela interface para informar a atualidade da consulta, sem representar
o início ou o término de qualquer execução.

A fila retorna apenas pendências `open` por padrão. Ela pode ser filtrada por
`status`, `category`, `priority`, `responsible_area`, `workorder_number`,
`lot_number`, `serial_number` e `execution_id`, e ordenada por `oldest`,
`newest`, `priority` ou `category`. O detalhe inclui o código e a versão da
regra, a área responsável e a evidência persistida como objeto JSON. O histórico pode ser filtrado por
`execution_id`, `entity_type`, `entity_id` e `event_type`, com ordem `newest`
ou `oldest`. Critérios de desempate por ID deixam os resultados determinísticos.

Consultas de Workorder aceitam `execution_id` e organização IAM explícitos;
sem execução, selecionam a versão mais recente dentro da organização e recorte
autorizados, recusando ambiguidade entre organizações. Consultas de lote aceitam
`workorder_number`; seu comportamento de seleção permanece inalterado.

## Reprocessamento

```http
POST /executions/exec-001/reprocess
Content-Type: application/json

{"technical_origin":"web"}
```

A operação cria uma nova execução `reprocessing`, incrementa `attempt`,
referencia a execução raiz em `reprocessed_from_execution_id` e registra o
evento `reprocessing_requested`. `idempotency_key`, `pipeline_version` e
`rule_catalog_version` fazem parte da reserva transacional; uma repetição
idêntica retorna a mesma execução com `idempotent_replay=true`. A execução
anterior e seus resultados permanecem inalterados e consultáveis. Estados
ativos ou não reprocessáveis são rejeitados com `409` e código
`execution_still_active`.

## Massa sintética

Os testes de contrato usam a Workorder `WO-SYN-001`, lote `LOT-SYN-001` e serial
`SER-SYN-001`. O teste de persistência exercita os contratos no PostgreSQL,
inclusive a preservação da execução anterior. O arquivo
`data/synthetic/database_example.json` fornece uma massa mínima adicional.

## Decisões de contrato

- Seriais, lotes e Workorders permanecem texto para preservar zeros à esquerda.
- A prioridade da pendência é persistida com a versão do catálogo que produziu
  o resultado; dados legados sem prioridade usam o catálogo atual como fallback.
- O consolidado restringe holds, decisões OQC, pendências, classificações,
  avaliações de regras e proveniência à execução escolhida.
- Indicadores agregados não substituem o histórico auditável.
- Notificações, integrações RPA e a aplicação geral de autorização permanecem
  fora desta etapa; autenticação e sessões seguem o ADR e a matriz de acesso.

## Total Decision — API 0.8.0

`POST /imports` aceita `source=Total Decision` com XLSX e organização IAM autorizada. `GET /imports/policy` anuncia apenas `xlsx` para essa fonte, mesmo quando a configuração global permite CSV/JSON. O arquivo e a execução guardam `Total Decision`; os registros entregues ao pipeline são GMES/OQC. A migration `0032` amplia apenas as três restrições de fonte.

O adapter valida os dois níveis de cabeçalho, exclui a linha de totais e preserva proveniência. Conteúdo de usuário e observação vira apenas presença antes de qualquer registro importado, transformação ou artefato normalizado. `ORG_ID` da origem não autoriza acesso nem se torna organização IAM. Campos ambíguos não criam decisões humanas ou equivalências entre IDs.

Exemplo (token e organização obtidos pelo fluxo autenticado existente):

```bash
curl -X POST http://localhost:8000/imports \
  -H 'Authorization: Bearer <access-token>' \
  -F 'source=Total Decision' \
  -F 'organization_id=<organizacao-autorizada>' \
  -F 'file=@data/synthetic/total-decision_minimal.xlsx'
```

A seleção da fonte pela interface Angular fica para issue própria; este incremento é de backend. Consulte [o contrato do adapter](total-decision-adapter.md).


## Entrega externa de e-mail — API 0.26.0

As respostas de relatórios acrescentam `generation_mode=execution|periodic`.
`execution_id` é nulo somente no modo periódico; `POST /reports` e criação de
nova versão por execução continuam exigindo esse campo. Snapshots periódicos
usam schema `periodic-report@1.0.0` e metadados em `data.periodic`: intervalo
UTC semiaberto, base `updated_at`, fuso, revisão/ocorrência, cobertura, atualização,
avisos e execuções contribuintes. CSV/JSON e links preservam a versão exata.
Não foram criadas rotas de gestão de rotinas nesta etapa. Ver
[contrato periódico](report-email-periodic.md).

`GET /admin/notification-templates/policy` expõe os valores de
`external_delivery`: `disabled`, `local_capture`, `smtp`, `lg_email_api`, `unavailable`. A resposta
é apenas de configuração, sem conexão ao provedor, envio, endereço ou segredo. Uma
configuração inválida retorna `unavailable`; o canal desabilitado ignora parâmetros
dos provedores. `external_delivery_corporate` permanece `false` e não é inferido pelo host.

A versão `0.26.0` adiciona `lg_email_api`; não adiciona rotas de rotinas nem
agendamento. Ver [fundação da #254](report-email-foundation.md).

O incremento de `0.8.0` para `0.9.0` acompanha modelos OpenAPI, Angular e testes.
Implante backend e frontend da mesma revisão. A prévia de templates continua
sintética e sem envio. A execução opt-in fica nos comandos operacionais, sem
novo endpoint HTTP de transmissão. Configuração e aceite pendente do smoke real
estão em [smtp-email-provider.md](smtp-email-provider.md).
