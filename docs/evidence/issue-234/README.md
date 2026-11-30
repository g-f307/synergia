# Issue #234 — integração N-FP por API

## Relatório sanitizado de validação e fechamento — 30/11/2026

### 1. Validação autorizada na interface conectada à API LG

A integração foi validada operacionalmente pela interface autenticada do SYNERGIA
contra a API interna da LG (sem expor tokens, credenciais ou dados comerciais
reais no repositório):

- **Descoberta dinâmica autenticada**: a seção **Organizações N-FP na API LG**
  consultou `GET /api/v1/common/user-org?format=json` via backend e exibiu os
  **19 códigos** retornados pela credencial da implantação, separados do seletor
  **Destino interno de armazenamento** (IAM).
- **Coleta, reconciliação e leitura pela interface**: coleta autenticada
  concluída cobrindo **19 unidades**, **330 proveniências**, **109 buckets
  diários aceitos**, **221 duplicidades reconciliadas** e **0 rejeições**,
  com consulta dos resultados e reprodução a partir dos artefatos persistidos
  sem nova consulta externa.
- **Segregação de papéis e permissões**: perfil gestor visualizou e gerenciou a
  configuração da janela móvel mensal (`nfp.manage`, `import.create`,
  `import.read`), enquanto perfil operador permaneceu restrito a leitura.
- **Ausência de dados reais no repositório**: nenhuma credencial, token Bearer,
  planilha privada, captura real ou payload comercial da LG foi versionado;
  todas as fixtures e capturas nesta pasta são exclusivamente sintéticas.

### 2. Atualização com `main` e correções da revisão do PR #235

- **Alinhamento com `main` (`61ebfaf`)**: migrations renumeradas para
  `0044_create_nfp_collections.sql`, `0045_create_nfp_synchronization.sql` e
  rollback `database/rollbacks/0045_create_nfp_synchronization.down.sql`;
  API `0.23.0`; `nfp_plan_buckets` e `nfp_publications` registradas em
  `APPEND_ONLY_TABLES` com `nfp-worker` sob `*runtime-db-environment` (#201);
  lockfiles `requirements-py314.lock` e `requirements-py312.lock` recompilados
  com SHA-256 incluindo `httpx` (#202); correção da porta de interceptação em
  `web/e2e/nfp.spec.ts` para rodar tanto em `playwright.config.ts` quanto em
  `playwright.nfp.config.ts`.
- **[P1] Vigência em reutilização `A → B → A`**: `workorder_snapshot_query()`
  passou a considerar `GREATEST(w.updated_at, latest_finished_at)` das coletas
  N-FP concluídas vinculadas à execução reutilizada (respeitando `date_to`),
  mantendo o histórico de `workorders` e `nfp_plan_buckets` imutável e
  restaurando a vigência de `A` nas consultas e indicadores atuais.
- **[P2] Quantidades decimais em notação exponencial**: `PlanBucket` passou a
  serializar `Decimal` com `format(value, "f")` (sem expoente) e o formatador
  em `nfp-collection.component.ts` expande representações como `0E-12`, `1E-12`,
  `1.5E+6` e valores grandes sem converter para `Number` nem lançar exceção em
  `BigInt`.
- **[P2] Virada do ciclo diário da janela mensal**: quando uma rodada ativa
  atravessa o próximo horário diário (`next_run_at <= now` e `today > run.to_date`),
  ao concluir eventual coleta em voo o agendador encerra a rodada anterior como
  `partial` (preservando todo o histórico) e abre imediatamente a nova rodada
  com a janela atualizada, sem rodadas concorrentes.
- **[P2] Rollback operacional**: [docs/nfp-api-integration.md](../../nfp-api-integration.md)
  e a descrição do PR #235 atualizados para referenciar `0044`/`0045` e
  `database/rollbacks/0045_create_nfp_synchronization.down.sql`.

### 3. Matriz de critérios de aceite da #234

| Critério | Implementação | Evidência |
| --- | --- | --- |
| Coleta iniciada e acompanhada pela aplicação | Rotas `/integrations/nfp/*`, `NfpSyncComponent`, `NfpCollectionComponent`, `nfp_worker` | Validação via interface + `test_nfp_api_persistence.py` + `e2e/nfp.spec.ts` |
| Todas as organizações descobertas sem lista fixa | `discover_organizations()` via `common/user-org` | 19 códigos descobertos na LG + campanha sintética 19 orgs |
| Contexto IAM autorizado e preservado | `require_permission`, `organization_id` explícito em coleta/execução | `test_nfp_api_persistence.py` + `test_nfp_sync_persistence.py` |
| `targetOrgId`, `Plant` e IAM distintos | Separação em `nfp_collection_units`, `nfp_plan_buckets` e UI | `test_nfp_contract.py` + `source-organizations-desktop.png` |
| Período, filtros e versão rastreáveis | `query_fingerprint`, `plan_version`, `source_values`, `origins` | `test_nfp_contract.py` + `test_nfp_persistence.py` |
| Buckets diários sem multiplicar totais | `nfp_plan_buckets` imutável (`numeric(37,12)`), `Qty` isolada | `test_nfp_persistence.py` + `test_nfp_routes.py` |
| Semântica pendente não promovida | `Qty` não altera indicadores de produção/planejamento | `test_nfp_contract.py` + `docs/nfp-api-integration.md` |
| Sobreposições reconciliadas e conflitos explícitos | Reconciliação determinística e rejeição explícita | `test_nfp_contract.py` + validação real (221 duplicidades, 0 rejeições) |
| Idempotência, concorrência e vigência `A → B → A` | `idempotency_key`, advisory lock, `nfp_publications`, `workorder_snapshot_query` | `test_nfp_persistence.py` (incl. regressão `A → B → A`) |
| Falhas não aparecem como coleta completa | Publicação atômica apenas com todas as unidades concluídas | `test_nfp_persistence.py` + `e2e/nfp.spec.ts` (`incomplete`) |
| Retomada e reprodução sem nova rede | `resume()`, `replay()` com verificação SHA-256 | `test_nfp_persistence.py` + validação local |
| Credenciais apenas no backend e ausentes de logs/repo | `NFP_TOKEN` na implantação, sanitização de erros e auditoria | `test_nfp_client.py` + `test_nfp_persistence.py` + CI Trivy |
| Importação manual preservada | `/imports/new` exclusivo para arquivos; `nfp-api@1.0.0` separado | `test_imports.py` + `e2e/nfp.spec.ts` |
| Documentação operacional e rollback | `docs/nfp-api-integration.md`, ADR 0003, `0045_create_nfp_synchronization.down.sql` | Revisão + testes de migração e rollback em PostgreSQL 16 |

---

## Publicação para continuidade — 28/11/2026

Implementação preservada em PR para revisão e retomada quando houver acesso à
rede interna LG. O agendamento não foi ativado nesta publicação. A issue
permanece aberta até concluir a validação corporativa; publicar o código não
comprova a cobertura recorrente de toda a janela mensal.

Antes da publicação, foram repetidos, sem rede LG, os testes unitários de
cliente, contrato, rotas e calendário: **81 aprovados**. Ruff foi executado
a partir de `backend` com `.venv/bin/ruff check . ../scripts`; uma linha longa
do guard de deploy foi dividida sem alterar seu comportamento. ESLint e build
Angular com Node 22.18.0 foram executados; o build preserva avisos de orçamento
(bundle inicial de 514,43 kB para aviso de 500 kB e avisos CSS).
As campanhas PostgreSQL, Angular completa e Playwright abaixo são os resultados
anteriores, não reexecuções de 28/11. As falhas e limitações registradas permanecem.

## Correção: organizações externas na interface

A seção **Organizações N-FP na API LG** consulta diretamente `common/user-org`
pelo backend e exibe somente códigos validados, únicos e ordenados. O seletor
IAM anterior foi identificado como **Destino interno de armazenamento**, sem
renomear cadastros, migrar dados ou conceder permissões. Todas as organizações
externas continuam sendo descobertas pelo worker a cada coleta.

Validações desta correção: 74 testes direcionados backend aprovados, incluindo
JWT real, ausência de destino autorizado, resposta inválida, remoção de campos
extras e erros de autenticação sanitizados. Os 8 cenários Playwright passaram em
390/768/1440 px e ambos os temas, com verificações Axe e de overflow. A suíte
Angular executou 519 casos: 518 aprovados e a mesma falha conhecida de alinhamento
do Dashboard descrita abaixo. Ruff, ESLint, build de produção, i18n, mapa web e
matriz de acesso foram verificados; a matriz agora possui 126 operações privadas
e 630 combinações. O audit documental global permanece com pendências legadas.

Na implantação local, a nova rota e a tela na porta 18080 exibiram **19 códigos
retornados pela API LG**, utilizando a credencial já configurada. Não houve
ativação do agendamento, carga mensal, alteração de dados ou concessão IAM.
As capturas versionadas abaixo usam somente fixtures sintéticas de teste;
a captura de validação real não foi incluída no repositório.

Uma regressão backend ampla também foi iniciada e interrompida após 6min51s:
2.076 casos e 16 subtestes passaram; 6 falharam. Não foi uma execução completa
nem um resultado global verde. As falhas observadas foram:

- `test_access_control_contracts_and_effective_permissions`;
- `test_catalog_grants_only_explicit_business_roles`;
- `test_policy_version_publication_preserves_existing_requests`;
- `test_local_capture_respects_recipient_eligibility_and_audits`;
- `test_regeneration_reproduces_frozen_bytes_and_all_cases`;
- `test_semantic_comparison_rejects_modified_golden_even_if_its_hash_is_updated`.

O banco pai sintético dessa campanha estava no catálogo ativo 1.6.0, embora
os contratos atuais esperem 1.7.0; os casos N-FP direcionados usam bancos
isolados e migrados. As falhas de XLSX já constavam na campanha anterior.
Não se inferiu que todas as demais falhas eram preexistentes; seus módulos
não foram alterados nem suas asserções flexibilizadas nesta correção.

![Catálogo externo separado do destino interno em desktop](source-organizations-desktop.png)

![Catálogo externo em celular](source-organizations-mobile.png)

## Evolução: sincronização automática mensal

A solicitação manual por datas, documentada nas capturas históricas abaixo,
foi substituída na navegação por **Sincronização N-FP**. Nova importação continua
exclusiva para arquivos. Implementação da evolução em `96d3a09`, com ajustes
posteriores de exibição de fuso. Nenhuma credencial ou resposta comercial real
está incluída nesta pasta.

Verificações específicas da evolução:

- 24 casos backend: calendário (incluindo fim de mês, ano bissexto e transições
  de horário de verão), autorização real por IAM, concorrência, retomada,
  simulação dos 32 dias, avanço da janela, pausa, delegação revogada, auditoria
  da configuração, auditoria de negação entre destinos e limites das rodadas automáticas.
- 4 casos de componente para cobertura, gravação estrita, leitura sem gestão e
  exibição no fuso do agendamento, independentemente do perfil do usuário.
- 8 cenários Playwright aprovados em 390/768/1440 px, nos dois temas, incluindo
  detalhes persistidos, falha de uma unidade e redirecionamento legado.
  As 19 verificações Axe desses estados não apresentaram violações.
- Build de produção, Ruff, ESLint e validadores de acesso, mapa web, i18n,
  governança de dados e sistema visual executados. Permanecem avisos de orçamento
  de bundle/CSS; os limites não foram elevados.
- A campanha Angular completa executou 517 testes: 516 aprovados e uma falha em
  `DashboardComponent offers an accessible quick search above the calculation timestamp`.
  A mesma falha (`flow-start` versus `flex-start` no Chromium instalado) foi
  reproduzida em `c2619b4`, anterior à evolução; sua asserção não foi relaxada.

O schema possui migration 43 e rollback funcional sem exclusão de histórico.
O catálogo reservado de permissões evoluiu para 1.7.0. A matriz documenta 125
operações privadas e 625 combinações de papéis, sem conceder gestão N-FP ao
administrador de identidades por implicação.

### Regressão backend e revalidação

A campanha completa executou 3.603 casos e 16 subtestes: inicialmente 3.590
aprovados e 13 falhas. Dez eram contratos de testes que precisavam reconhecer as
duas tabelas novas, a permissão reservada do gestor e o catálogo 1.7.0, além de
reverter a etapa 43 antes de testar rollbacks anteriores. As expectativas foram
atualizadas sem remover asserções de segurança, unicidade ou preservação de
histórico. Os dez casos passaram na revalidação; as três falhas remanescentes são
as reproduções binárias de XLSX já descritas na campanha inicial. Não foi
afirmado que a suíte inteira estava verde. A auditoria de negação de escopo
adicionada ao final foi validada separadamente com JWT/PostgreSQL reais.

Na atualização local, backup foi concluído, migration aplicada e API/web/worker
verificados. Login normal do gestor confirmou a janela 26/10–26/11, 32 dias,
com gestão habilitada apenas por permissão; operador ficou em leitura. O
agendamento permaneceu desligado, sem disparar uma carga mensal na LG. A coleta
real anterior foi reconsultada pela API: 19 unidades concluídas, 330 proveniências,
109 buckets aceitos, 221 duplicidades e nenhuma rejeição, sem nova consulta à LG.
Isso não equivale a validar a rotina mensal inteira na origem corporativa.

Configuração, sem datas ou token no navegador:

![Sincronização mensal em desktop](sync-desktop-light.png)

Interface móvel em tema escuro:

![Sincronização mensal em celular](sync-mobile-dark.png)

O audit documental global r-doc continua bloqueado por entrypoints/índices
ausentes e links legados, já identificados antes desta evolução. Os documentos
da funcionalidade estão ligados pelo README e pelo guia N-FP; não foi criada uma
nova estrutura global de documentação fora do escopo solicitado.

## Campanha sintética inicial — histórico

Campanha local de 26/11/2026, sobre a base `445d8e4`. Dados, identidades,
respostas HTTP e credenciais de teste são sintéticos. Nenhuma consulta à LG,
importação de planilha privada ou alteração do ambiente em execução foi realizada.

## Escopo comprovado

- Descoberta dinâmica por `codeValue`, normalização e deduplicação; campanha
  com 19 organizações sintéticas, sem lista corporativa fixa no código.
- Filtragem explícita por organização/dia, F / SET / Current / Daily, período
  inclusivo de até sete dias e recusa de envelope incompleto ou filtros divergentes.
- Quantidades decimais exatas, zeros à esquerda, Demand ID sem Workorder,
  sobreposições equivalentes e conflitos. `Qty` não altera os indicadores de
  produção realizada ou quantidade total planejada sem regra de negócio.
- Reserva durável antes do HTTP, execução serializada entre workers, tentativas
  persistidas, interrupção/reinício, retomada somente de unidades faltantes,
  bloqueio de publicação parcial e reprodução sem rede com verificação de hash.
- Reutilização idempotente de execução equivalente e preservação de histórico
  quando muda a versão da fonte. Pipeline, buckets e publicação transacionais.
- JWT e permissões reais sobre PostgreSQL descartável: destino explícito,
  leitura por organização, negação cruzada e administrador sem privilégio de negócio.
- Auditoria persistida e checkpoint Graylog com metadados numéricos permitidos;
  não foi feita entrega a um servidor Graylog nesta campanha.
- Inventário de backup inclui a resposta necessária para retomar uma coleta
  incompleta. Backup/restauração reais e guardas de migração também exercitados.

## Verificações

| Campanha | Resultado |
| --- | --- |
| Backend completo em banco novo | 3.555 aprovados e 16 subtestes aprovados; 3 falhas legadas descritas abaixo |
| Testes específicos N-FP | 89 aprovados, incluídos na campanha backend |
| Regressões de persistência, segurança, catálogos e migrações | 764 aprovados |
| Backup/restauração e guardas N-FP adicionais | 7 aprovados |
| Documentação de implantação | 42 aprovados |
| Angular completo | 513 aprovados |
| Playwright N-FP | 8 aprovados, sem repetição automática |
| Acessibilidade automatizada | 19 verificações Axe sem violações, nos estados capturados |
| Python Ruff e Angular ESLint | aprovados |
| Matriz executável | 121 operações privadas, 605 combinações de papéis |
| Catálogos e contratos | mapa web, i18n, sistema visual, governança de dados e modelo de ameaças aprovados |

Os oito cenários Playwright usam API simulada: solicitação, confirmação,
resultado e reload em 390/768/1440 px nos dois temas; falha de acesso à fonte;
cancelamento por teclado e idioma inglês. Não substituem os testes de API real
com JWT/PostgreSQL nem a validação corporativa.

O build foi concluído sem elevar limites: há aviso de bundle inicial de
aproximadamente 506,69 kB para orçamento de aviso de 500 kB e avisos de CSS,
incluindo o componente de importação. Nenhum desses avisos foi suprimido.

Três testes de reprodução binária XLSX falham também na `main` original,
usando o mesmo ambiente. São as únicas falhas da campanha final completa;
não foram corrigidos nem tiveram as asserções relaxadas nesta issue:

- `test_ingestion_corpus::test_regeneration_reproduces_frozen_bytes_and_all_cases`;
- `test_ingestion_corpus::test_semantic_comparison_rejects_modified_golden_even_if_its_hash_is_updated`;
- `test_total_decision_spec::test_synthetic_workbook_is_reproducible`.

A auditoria documental global r-doc não está verde: o repositório não possui
os entrypoints/índices globais exigidos por ela e contém links legados quebrados.
Não foi criada uma nova estrutura documental ou versionado `AGENTS.md` nesta
issue. O guia desta integração está ligado ao README e aos guias existentes.

## Evidências visuais sintéticas

Solicitação com destino IAM explícito, sem seleção automática:

![Solicitação N-FP](request-desktop-light.png)

Resultado e bucket decimal, mantendo a separação entre organização da consulta
e planta da origem:

![Resultado N-FP](result-desktop-light.png)

Estado incompleto, sem link para execução falsamente concluída:

![Coleta incompleta](incomplete-desktop.png)

Layout móvel em tema escuro, com tabela acessível em região própria:

![Resultado móvel](result-mobile-dark.png)

## Reproduzir e concluir

Pré-requisitos: dependências backend, PostgreSQL 16 descartável com as 43
migrations, clientes `pg_dump`/`pg_restore`, Node suportado e Chromium. Execute
os testes `backend/tests/test_nfp_*.py`, os validadores do repositório,
`npm test -- --watch=false --browsers=ChromeHeadless` em `web` e
`npm run e2e -- --config=playwright.nfp.config.ts`. No host desta campanha,
os clientes PostgreSQL vieram do contêiner descartável e o Karma utilizou uma
configuração temporária local para Chromium; essas adaptações não foram versionadas.

**Pendente:** concluir a validação na rede LG com todas as organizações,
comparação de Workorder/Date/Qty na mesma versão e granularidade, janela mensal,
revisão diária, retomada e pausa. A coleta pontual e a descoberta autenticada
já descritas não substituem essa campanha. Os artefatos publicados nesta pasta
usam somente dados sintéticos; a issue permanece aberta.
Ativação e diagnóstico: [guia N-FP](../../nfp-api-integration.md).
