# Convenções de versionamento

A API `0.27.0` acrescenta `lg_email_api` ao enum `external_delivery` da política
de notificações e os endpoints `/reports/schedules/*` (#254). A migration `0048`
publica o catálogo `1.8.0` e o contrato `report-email-routine@1.0.0`. A `0049`
acrescenta `periodic-report@1.0.0`, `generation_mode` e `execution_id` anulável
nas respostas de relatórios, mantendo a execução obrigatória no modo original,
além do template `report-email-v16@1.0.0`, snapshots e anexos na fila existente.
A `0050` persiste prévias imutáveis (`report_email_previews`, TTL 24h) vinculadas
ao disparo manual. Implantar os consumidores Angular da mesma revisão. Ver
[contrato periódico](report-email-periodic.md).

A API `0.26.0` acrescenta a integração híbrida GMES/OQC (#249), com RPA Total
Decision como canal principal e API GMES Local como canal complementar:
endpoints `/integrations/gmes-oqc/*` (incluindo cancelamento seguro),
migration aditiva `0047`, worker dedicado `gmes-worker` e aba
própria `/integrations/gmes-oqc` no Angular. Ver [guia GMES/OQC](gmes-oqc-integration.md).

A API `0.25.0` adiciona a integração GERP OQC WIP Check (#242). As rotas
`/integrations/gerp/*` expõem agendamento, execução manual, cancelamento,
progresso e leitura paginada da publicação `gerp-wip-rpa@1.0.0`. A migration
`0046` registra fila, agendamento e publicações em novas tabelas. Consulte
[os contratos da API](api-contracts.md).

A API `0.24.0` acrescenta o fallback RPA para a fonte N-FP (`nfp-rpa@1.0.0`,
#245): `POST /integrations/nfp/rpa/ingest` (`201`, ingestão idempotente de lote
consolidado) e `POST /integrations/nfp/rpa/trigger` (`202`, enfileiramento
manual independente da disponibilidade da API principal), ambas sob
`NFP_RPA_FALLBACK_ENABLED=true` e permissão `import.create`. `CollectionStatus`
expõe o campo opcional `executor`, e `POST /integrations/nfp/collections/{id}/replay`
recusa coletas RPA com `409 nfp_replay_not_supported`. Não há migration nova.
Ver [guia de fallback RPA](nfp-rpa-fallback.md).

A API `0.23.0` acrescenta coleta N-FP, sincronização mensal por gestor e leitura
autorizada de buckets diários (#234). As migrations `0044` e `0045` são
aditivas: fila durável, publicações idempotentes, buckets imutáveis, projeção
numérica de auditoria e sincronização agendada com a permissão `nfp.manage`. O
adaptador `nfp-api@1.0.0` é independente dos contratos Excel. `Qty` nunca altera
automaticamente as quantidades planejadas/produzidas. Ver
[contrato](nfp-api-integration.md).

A API `0.22.0` acrescenta contexto legível opcional a execuções, duplicidades
autorizadas e referências de relatórios (#204), além de nomes de exportação
ASCII com referência UTC, versão e código curto. IDs, URLs, permissões e dados
persistidos são preservados; não há migration. Consulte [api-contracts.md](api-contracts.md).

A API `0.21.0` impede verificação manual de e-mail em `/admin/users` (`422`
`email_verification_read_only` para `is_verified=true`) e adiciona os campos
somente leitura `verification_status`, `verified_at` e `legacy_attested_at`
(#198). A migration `0042_email_verification_origin.sql` preserva marcações
manuais históricas como `legacy_admin_attested` (mantendo o timestamp em
`legacy_attested_at`) sem usá-las como prova de posse; entregas de e-mail
passam a recusar atestação legada com `legacy_attestation_not_verified`.

A API `0.10.0` acrescenta `GET /audit/events` e
`GET /audit/events/export` (#169), preservando `GET /history`.
A migration `0034` publica a permissão `audit.export` no catálogo `1.4.0`.
O formato de exportação possui versão própria `1.0.0`, documentada em
[audit-export.md](audit-export.md).

O repositório usa GitHub Flow, releases com versionamento semântico e artefatos
de domínio versionados junto ao código. A versão permite responder qual
contrato, schema e conjunto de regras produziram um resultado.

## Aplicação e releases

Tags de release seguem `vMAJOR.MINOR.PATCH`:

- `MAJOR`: mudança incompatível para usuários, integrações ou operação;
- `MINOR`: capacidade nova compatível;
- `PATCH`: correção compatível, documentação ou manutenção sem quebra.

Uma release só pode partir da `main`, com CI verde, documentação coerente e sem
issue bloqueadora conhecida. O título e as notas relacionam issues e PRs. Tags
publicadas não são movidas ou recriadas; uma correção gera nova versão.

A automação de implantação registra separadamente o SHA completo do checkout
e os IDs imutáveis das imagens. O SHA aparece na label OCI
`org.opencontainers.image.revision` e no startup do backend. Esse identificador
operacional não altera `info.version` da API nem cria automaticamente uma tag
ou release. Consulte [deploy-automation.md](deploy-automation.md).

Antes da primeira release estável, a fundação pode permanecer em `0.x.y`, mas
toda incompatibilidade ainda deve ser destacada no PR e nas notas.

## Referências de preservação de experimentos

Tags anotadas `ai-poc-<issue>-experiment-v<N>` preservam o commit exato de um
experimento auditado. São referências de evidência, não releases da aplicação,
e podem apontar a um commit intermediário anterior ao squash. Após publicadas,
não devem ser movidas, recriadas ou excluídas; outro experimento recebe nova tag.

O relatório deve registrar tag, SHA completo do commit, comandos de obtenção e
checkout, e conferência dos hashes dos insumos. A referência
`ai-poc-148-experiment-v1` preserva o commit
`23669425d918d6699b914097c60c98f4128afe21` da avaliação reservada da #148.

## API e OpenAPI

A API `0.20.0` acrescenta o objeto aditivo `data_coverage` (`complete|partial|unknown`,
`missing_sources` e `quantity_fields_missing`) a `GET /workorders/{workorder_number}`
e `GET /workorders/{workorder_number}/consolidated-result` (#197), distinguindo
estado técnico de processamento (`processing_status`) da cobertura verificável
de fontes e quantidades da execução selecionada, sem reexecutar a consolidação
nem alterar snapshots ou relatórios legados.

A API `0.19.0` acrescenta `workorders_current` e `quantities_coverage` aos
indicadores (#196). A cobertura usa a seleção atual por IAM/número da #195;
`workorders` e `quantities` continuam históricos e preservam suas semânticas
legadas, inclusive o total all-or-nothing. A listagem relacionada aceita
`view=current|history`, com default histórico, e informa o escopo efetivo após
interseção de permissões. A consulta do painel continua exigindo `dashboard.read`;
a listagem exige também a permissão da entidade. Nenhum snapshot, quantidade
persistida ou relatório emitido é alterado. Ver o
[contrato de cobertura](indicator-coverage.md).

A API `0.18.0` acrescenta `view=current|history` para a busca de Workorders,
identidade IAM/snapshot e restrições explícitas de organização, execução e
período (#195). `history` permanece o default da API; o detalhe continua
singular e recusa ambiguidade entre organizações com `409 ambiguous_workorder`.
Nenhuma quantidade ou snapshot de relatório é reescrito. Ver o
[contrato de seleção](workorder-snapshots.md).

A API `0.17.0` acrescenta o campo aditivo `ref_id` aos itens de
`GET /executions/{execution_id}` (`state_history`), `/divergences`,
`/classifications`, `/pending-items` e `/evidences`, além do parâmetro opcional
`reference` nos quatro endpoints paginados para resolver automaticamente a
página do registro referenciado pela assistência (#227). Nenhuma migration ou
quebra de contrato é introduzida.

A API `0.16.0` acrescenta `GET /imports/{execution_id}/result-summary` (#194),
com contagens persistidas, disponibilidade explícita, total de ocorrências,
motivos públicos e referência anterior autorizada por `import.read`.
A mesma versão acrescenta `/imports/{execution_id}/issues` e `issues/export`,
com paginação/filtro de severidade, projeção sanitizada e CSV somente leitura.
O vínculo anterior em respostas legadas e 409 fica null quando não autorizado;
a deduplicação e o vínculo persistido não mudam.
A rota de artefato `pipeline-summary` preserva seu contrato. Leituras não criam
diretórios, não reprocessam e não recriam artefatos. Não há nova migration ou
alteração das transições. Ver [contrato do resultado](import-result-summary.md).

A API `0.15.0` acrescenta o agregado autorizado `GET /executions/summary`,
o campo `outcome` ao catálogo/detalhe e `execution_summary` aos indicadores
(#193). Adiciona `outcome` como filtro de catálogo/resumo e os filtros
`status`, `outcome`, `lifecycle`, `execution_id`, `source`, `file_type`,
`started_from` e `started_to` ao painel e suas consultas relacionadas.
`status`, `lifecycle`, o mapa `executions` e os parâmetros legados de data
permanecem disponíveis. `lifecycle` é depreciado para apresentação e métricas,
sem mudança de enum ou semântica. Não há alteração de schema, catálogo RBAC,
pipeline ou transições persistidas. Ver [contrato](execution-monitoring.md#situação-canônica-e-agregado-autorizado-193).

A API `0.14.0` remove as rotas experimentais `/ai/quality/scenarios` e
`/ai/quality/scenarios/{scenario_id}/explanations` da superfície operacional
(#192), preservando o núcleo de avaliação offline em `scripts/` e mantendo
inalterado o contrato de resultado `1.0.0` da assistência operacional.

A API `0.13.0` acrescenta a sonda operacional autenticada da assistência (#191).
O novo código `ai_assistance_generation_disabled` representa o kill switch de
geração. A flag geral e o resultado `1.0.0` preservam o comportamento/estrutura;
a capability existente representa suspensão com `generate=false` e leitura
conforme permissão.

A versão da API fica em `backend/app/main.py` e aparece em `info.version` de
`/openapi.json`. A documentação humana complementar fica em
[api-contracts.md](api-contracts.md).

- endpoint, campo ou resposta compatível adicionada: `MINOR`;
- correção que mantém o contrato: `PATCH`;
- remoção, renomeação, mudança de tipo/semântica ou novo requisito obrigatório:
  `MAJOR` e plano de migração/depreciação;
- mudança de contrato exige atualização simultânea de modelos, OpenAPI,
  documentação e testes.

Enquanto só houver uma versão pública, as rotas permanecem sem prefixo. Antes
de introduzir quebra, deve-se decidir entre convivência de rotas (`/v1`, `/v2`)
ou janela explícita de migração. Não se altera silenciosamente o significado de
um campo existente.

## Migrations PostgreSQL

A `0041_expand_ai_assistance_triage_findings.sql` amplia a função
`synergia.ai_assistance_result_shape_valid(jsonb)` para aceitar achados de
triagem fundamentados por fatos (regra, código, área responsável, Workorder,
aging e impacto em container) mantendo 100% de compatibilidade com resultados
legados `1.0.0` (#226). O rollback `0041` restaura a definição original de `0038`.

A `0040_add_ai_assistance_observability.sql` acrescenta dois datasets fechados e
guardas para manutenção de IA em `data_operation_events`. O rollback preserva o
histórico imutável e a aceitação dos valores de dataset; remove índices/guardas
específicos. O [contrato de telemetria](ai-assistance-observability.md) descreve
essa compatibilidade e a evolução dos labels experimentais anteriores.

Arquivos seguem `NNNN_descricao_em_snake_case.sql` e são executados em ordem
lexicográfica. O próximo arquivo usa um número maior que o último publicado.

> Uma migration presente na `main` ou em release publicada é imutável. Nunca a
> reescreva para corrigir um ambiente existente; crie uma nova migration.

Cada migration deve:

- partir corretamente do schema produzido pelas anteriores;
- ser válida em PostgreSQL 16;
- preservar dados ou documentar claramente a transformação necessária;
- atualizar modelo, testes de persistência e documentação afetada;
- ser aplicada pela CI desde um banco vazio.

Correções de dados não podem embutir dados reais ou sensíveis. Rollback, quando
necessário, é uma decisão operacional explícita; não se presume que todo DDL
seja reversível automaticamente.

## Catálogo de regras de negócio

`backend/app/model/business_rules.json` possui campo `version` em SemVer. O
evento de classificação registra essa versão.

- ajuste textual sem mudar resultado: `PATCH`;
- nova regra ou parâmetro compatível: `MINOR`;
- mudança que reclassifica entradas existentes ou remove regra: `MAJOR`.

Toda mudança inclui cenários em `rules_scenarios.json`, testes e atualização de
[business-rules.md](business-rules.md). O catálogo não deve ser alterado para
“corrigir” resultados históricos; eles permanecem ligados à versão aplicada.

## Adapters de planilhas estruturadas

`backend/app/model/wo_status_adapter.json` declara `adapter_version` (SemVer) e a
`contract_version` de [real-workbook-contracts-v1.json](real-workbook-contracts-v1.json).
A versão do adapter é gravada na proveniência de cada campo normalizado
(`wo_status@1.0.0`).

- coluna, tipo ou regra de janela compatível acrescentada: `MINOR`;
- correção sem mudar o resultado de nenhuma linha válida: `PATCH`;
- mudança de chave, de coluna lida, de nome canônico ou de interpretação:
  `MAJOR`, com nova versão do contrato, testes e matriz de rastreabilidade.

Um teste compara o adapter ao contrato versionado; os dois mudam juntos.

A mesma política aplica-se a `model/total_decision_adapter.json`, cuja proveniência usa `total_decision@1.0.0`. O contrato `1.2.0-draft` acrescenta as políticas conservadoras de ingestão e minimização de Total Decision; não muda os seletores ou a semântica do adapter WO Status. A API passa de `0.7.0` para `0.8.0` pela adição compatível da fonte de upload.

## Regras de normalização

`backend/app/model/normalization_rules.json` é declarativo e validado no
carregamento. Na fundação atual, sua versão reproduzível é a tag da aplicação ou
o SHA do commit. Quando for necessário manter catálogos simultâneos, deve-se
adicionar um campo SemVer e persistir essa versão no resultado antes de criar a
segunda variante.

- novo alias equivalente: mudança compatível;
- mudança de representação canônica ou interpretação de estado/flag: mudança
  incompatível;
- qualquer alteração acompanha `normalization_example.csv`, testes e
  [normalization.md](normalization.md).

O arquivo original e o valor original do campo nunca são reescritos.

## Massas sintéticas

Massas em `data/synthetic/` são artefatos de teste, não dados reais. Uma mudança
compatível pode ajustar o arquivo existente junto com seu teste. Quando um
cenário antigo ainda for necessário ou a estrutura mudar de forma incompatível,
crie uma nova fixture com sufixo de versão ou cenário, em vez de apagar a
evidência anterior.

O README do diretório descreve finalidade, fonte simulada e resultado esperado.
JSON deve ser válido e CSV/XLSX deve manter cabeçalho não vazio; a CI verifica
os três formatos. Conjuntos gerados possuem `generator_version`,
`schema_version`, seed, configuração, contagens e hashes no `manifest.json`.
Uma alteração incompatível no algoritmo ou contrato incrementa a versão
correspondente. A tag/commit da aplicação identifica a versão exata das
fixtures mínimas; perfis maiores são regenerados sob demanda e não versionados.

## Protótipo navegável

O protótipo é versionado fora da `main`:

- branch publicada: `prototype-pages`;
- versões imutáveis: `prototype-vMAJOR.MINOR`;
- `MAJOR`: mudança de fluxo ou estrutura de navegação;
- `MINOR`: refinamento visual compatível.

Uma nova versão exige issue/PR próprios na branch de publicação, nova tag e
validação do Pages. A aplicação Angular não herda automaticamente a versão do
protótipo.

## Registro mínimo de uma mudança versionada

O PR deve informar versão anterior e nova, compatibilidade, migrations ou
contratos afetados, testes executados e instruções de migração. A
[matriz de rastreabilidade](traceability-matrix.md) é atualizada quando uma
capacidade ou regra muda.


A API `0.9.0` acrescenta o estado de configuração `smtp` na política de templates
(#143), com atualização coordenada dos modelos OpenAPI e Angular. A migration
`0033` permite o provider SMTP e cria auditoria imutável de reconciliação.
Configuração válida não significa recebimento homologado; esse aceite depende
do smoke real autorizado e de confirmação do destinatário.
