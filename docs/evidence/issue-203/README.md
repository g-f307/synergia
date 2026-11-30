# Issue #203 — rótulos, plurais e datas

## Contexto da execução

- Data local: 29/11/2026 (America/Manaus).
- Base: `0e487be`; alterações da branch `fix/203-centralizar-rotulos-pluralizacao-datas`.
- Implementação validada: `4a4289a` (conteúdo de aplicação, catálogos e migration); os testes E2E e este registro acompanham o commit de evidências da mesma branch.
- Janela das capturas e verificações E2E: 30/11/2026, 02:53–03:14 UTC (29/11, 22:53–23:14 em Manaus).
- Dados: fixtures sintéticas do repositório e contratos controlados dos testes visuais.
- Ambiente: Node 22.18.0, Python 3.12, PostgreSQL 16 em contêiner descartável, Chrome headless e Chromium Playwright.
- As capturas não contêm dados de clientes. Tokens, traces e logs de autenticação não integram esta evidência.

## Inventário de apresentação

| Item da análise | Rotas / origem | Código ou texto anterior | Catálogo / função | Idiomas |
| --- | --- | --- | --- | --- |
| 11 | Administração / chaves de permissão | `execution.read`, `import.create` e demais permissões | `permissions.label.*`, `permissionDisplayLabel` | pt-BR / en-US |
| 12 | Administração e erros da API / descrições sistêmicas | Descrições sem acento | `roles.label.*`, migration 0043; mensagens do backend | pt-BR / en-US na apresentação; pt-BR na persistência |
| 16 | Visão geral e execuções / outcome e status | `duplicate`, `skipped_duplicate` | `executions.outcome.*`, `executions.status.*`, `processingStatusLabel` | pt-BR / en-US |
| 21 | Importações, execuções e Monitor / fonte persistida | Código isolado da fonte | `common.sourceWithCode`, `sourceDisplayLabel` | pt-BR / en-US |
| 27 | Consulta, detalhes e relatório / processamento | `consolidated` | `business.processing.*`, `processingStatusLabel` | pt-BR / en-US |
| 29 | Consultas / origem e instantes | Jargão de origem e formatos locais diferentes | Microtexto dos catálogos `queries.*`; formatadores compartilhados | pt-BR / en-US |
| 30 | Pendências e execuções / categoria, regra e divergência | `oqc_pending`, `ship_block`, `invalid_header` | `business.rule.*`, `imports.issueReason.*`; código em detalhes técnicos | pt-BR / en-US |
| 36 | Notificações, feedback e formulários / quantidades e limites | Plurais artificiais e limites sem unidade | Chaves `.zero`/`.one`/`.other`, `plural`; contadores de caracteres | pt-BR / en-US; feedback também es-ES |
| 38 | Relatórios e fila / prioridade e motivos | Prioridades técnicas e ordem incidental | `pending.priority.*`, `PRIORITY_ORDER`; motivos livres preservados | pt-BR / en-US |
| 39 | Relatórios / geração e completude | `snapshot`, completude ambígua | Microtexto `reports.*`: retrato versionado, geração e cobertura | pt-BR / en-US |
| 43 | Monitor / atividade por fonte | Jargão de participação | Microtexto `tv.*`, fontes neutras | pt-BR / en-US |
| 50 | Telas operacionais / ajuda e avisos | Explicações técnicas na apresentação principal | Microtexto dos catálogos; avisos de upload, privacidade e IA preservados | pt-BR / en-US |
| 52 | Listas e detalhes / timestamps da API | Formatos short/medium distintos | `formatTableDateTime`, `formatDetailDateTime`, `toIsoDateTime` | Locale e fuso do perfil |
| 96 | Todas as rotas cobertas / códigos e erros | Códigos crus e fallback espanhol implícito | Catálogo tipado, tradução por `code`, seletor explicita es-ES parcial | pt-BR / en-US; es-ES parcial |

Textos livres de motivos e justificativas não são interpretados como códigos. `freeTextDisplay` preserva inclusive `oqc_pending`, `ship_block` e espaços. Agrupamentos do relatório tratam apenas o sentinela de ausência `not_informed` definido pelo backend; os demais valores permanecem literais.

## Cenários e evidências

| Cenário | Verificação | Registro |
| --- | --- | --- |
| Rótulos, desconhecidos, prioridades, plurais e datas | Testes tabelados; quantidades 0/1/2; Manaus/UTC e atualização do perfil | `web/src/app/shared/i18n/business-labels.spec.ts` |
| Preservação de texto livre | Valores iguais a códigos e espaços; componente de execução | `business-labels.spec.ts`, `execution-detail.component.spec.ts` |
| Migração | Base vazia, upgrade 0042→0043, repetição idempotente e descrições personalizadas | `backend/tests/test_i18n_migration_0043_persistence.py` |
| Idiomas integrados | Oito rotas com pt-BR/en-US e mudança de fuso, sem erros HTTP da API; operador nas rotas operacionais, gestor nos relatórios e administrador na administração | `web/e2e/i18n-203.spec.ts`, `feedback.spec.ts`; capturas `i18n-*-*.png` |
| Responsividade | 390/768/1440 px, temas claro/escuro | `i18n-*-dashboard-*.png`, `focus-dashboard-*.png` |
| Contraste e teclado | Axe, foco visível, links, filtros e modal | `web/e2e/dark-theme-contrast-199.spec.ts`; capturas `focus-*.png` |
| Zoom nativo 250% | Extensão de teste confirma fator 2.5; ausência de overflow horizontal e auditoria Axe | `dashboard-zoom250-light.png`, `dashboard-zoom250-dark.png` |
| Jornada e autorização | Upload, duplicidade, consulta, pendência, decisão humana, administração, notificação e exportação | `web/e2e/operational-flow.spec.ts` |
| Feedback espanhol | Preferência no perfil e envio; cobertura parcial explícita | `web/e2e/feedback.spec.ts` |

## Resultados locais

| Comando | Resultado |
| --- | --- |
| `git diff --check` | Aprovado |
| `npm run lint` | Aprovado |
| `npm run build` (Node 22) | Aprovado, com avisos de orçamento de bundle/CSS |
| `npm test -- --watch=false --browsers=ChromeHeadless` | 522 testes aprovados |
| `.venv/bin/ruff check app tests` | Aprovado |
| `.venv/bin/pytest -q -m 'not integration'` | 2518 aprovados; 1043 desmarcados; 16 subtestes aprovados |
| `.venv/bin/pytest -q -m 'security and not integration'` | 437 aprovados; 3124 desmarcados |
| `.venv/bin/pytest -q -m integration tests/test_i18n_migration_0043_persistence.py` | 1 aprovado |
| `python scripts/validate_i18n.py` | 1233 chaves pt-BR/en-US; es-ES parcial 76/1233; sem ausências, órfãs ou plurais artificiais |
| `python scripts/validate_visual_system.py` | Aprovado |
| `python scripts/validate_project_assets.py` | 43 migrations e 218 arquivos sintéticos aprovados em banco vazio |
| `python -m compileall -q backend/app` | Aprovado |
| Playwright: `dark-theme-contrast-199.spec.ts` com zoom nativo | 11 cenários aprovados, incluindo zoom 250% nos dois temas |
| Playwright: `feedback.spec.ts` | 5 cenários aprovados, incluindo espanhol |
| Playwright: `i18n-203.spec.ts` | 3 cenários aprovados: operador, gestor e administrador; oito rotas em pt-BR/en-US |
| Playwright: `operational-flow.spec.ts` | 14 cenários aprovados em etapas; os três cenários finais foram repetidos após atualizar as expectativas dos rótulos de permissão |

Os comandos Python usam o executável de `backend/.venv`. O validador de assets foi executado com `psql` encaminhado ao contêiner PostgreSQL descartável, em banco separado do E2E. O Node 18 padrão da máquina não atende ao Angular; a execução válida utilizou o Node 22 já instalado. Karma, navegador e servidores locais foram executados com permissão para abrir portas locais.

São 33 cenários E2E distintos aprovados em execuções parciais. As primeiras tentativas encontraram expectativas antigas para fonte, contador vazio e permissão; os seletores foram atualizados para os novos rótulos, preservando as verificações de autorização. Uma repetição também detectou duplicidade esperada de upload por reutilização da base; a execução funcional foi refeita em base vazia. A matriz de idiomas usa cada ator nas rotas autorizadas e confere a URL depois da navegação, evitando registrar redirecionamentos ao perfil como sucesso.

Comandos dos recortes E2E usados na revisão (com as variáveis de ambiente descritas abaixo):

```bash
npx playwright test dark-theme-contrast-199.spec.ts feedback.spec.ts operational-flow.spec.ts --reporter=line
npx playwright test operational-flow.spec.ts i18n-203.spec.ts --reporter=line
npx playwright test operational-flow.spec.ts \
  --grep 'completes the administrative|supports English|governs notification' --reporter=line
```

O primeiro grupo foi também executado com `E2E_NATIVE_ZOOM=true` durante a validação completa. Os logs e traces locais não são versionados; as capturas e este registro compõem a evidência sanitizada.

## Reprodução

### Correção da CI em 30/11/2026

O run `46345884963` identificou dois problemas que a validação local inicial
não cobriu: o lint da CI também inclui `scripts/`, e a suíte completa de
persistência testa a adoção de bases legadas até a última migration.

- O comando `ruff check . ../scripts`, executado em `backend/`, agora passa.
  Foram ajustadas somente as quebras de linha em `validate_i18n.py`.
- O executor registra a verificação de adoção da migration 0043. Como ela
  altera dados, a verificação recusa cada descrição sistêmica antiga que ainda
  corresponde ao default exato. Descrições personalizadas são aceitas e não são
  alteradas durante a verificação.
- Foram acrescentados 14 casos para os defaults antigos e um caso de adoção
  com descrições personalizadas. Os cenários existentes de adoção legada,
  upgrade, checksums e concorrência permanecem na suíte do executor.
- `pytest -q tests/test_i18n_validator_and_migration_0043.py`: 3 aprovados.
- `python scripts/compile_python_locks.py --verify`: seis locks aprovados.
- `pytest -q -m integration tests/test_migration_runner.py
  tests/test_i18n_migration_0043_persistence.py`: 74 aprovados em PostgreSQL 16.
- A revisão dos E2E executados pelo job de banco encontrou seis expectativas
  antigas de `resultado(s)` na reconciliação de execuções; foram atualizadas
  para `resultados`, preservando as contagens e os recortes verificados.
- `npx playwright test execution-reconciliation.spec.ts --grep 'reconciles|keeps'
  --reporter=line`: 3 cenários aprovados; `npm run lint` aprovado.

```bash
# Em backend/, com PGHOST/PGPORT/PGUSER/PGPASSWORD e DATABASE_URL apontando
# para PostgreSQL 16 descartável:
.venv/bin/ruff check . ../scripts
.venv/bin/pytest -q -m integration tests/test_migration_runner.py \
  tests/test_i18n_migration_0043_persistence.py
```

### Preparação e comandos gerais

Use um PostgreSQL 16 descartável com `DATABASE_URL` e configure Node 22 no `PATH` e o Python de `backend/.venv`. Aplique `scripts/apply_migrations.py` e execute `scripts/bootstrap_web_e2e.py` nesse banco sintético. Nunca aponte esses comandos para dados reais.

```bash
# Na raiz
backend/.venv/bin/python scripts/validate_i18n.py
backend/.venv/bin/python scripts/validate_visual_system.py

# Em backend/
.venv/bin/ruff check app tests
.venv/bin/pytest -q -m 'not integration'
.venv/bin/pytest -q -m 'security and not integration'
.venv/bin/pytest -q -m integration tests/test_i18n_migration_0043_persistence.py

# Em web/, com DATABASE_URL do banco sintético preparado
npm run lint
npm run build
npm test -- --watch=false --browsers=ChromeHeadless
E2E_NATIVE_ZOOM=true E2E_RECORD_VIDEO=false npx playwright test \
  operational-flow.spec.ts i18n-203.spec.ts dark-theme-contrast-199.spec.ts feedback.spec.ts
```

Para salvar novas capturas, use `E2E_EVIDENCE_DIR` apontando para uma pasta de evidências sintéticas. `E2E_BROWSER_EXECUTABLE_PATH` seleciona um Chromium com suporte a extensões no teste de zoom. As portas podem ser isoladas com `E2E_API_PORT`/`E2E_WEB_PORT`; a revisão utilizou 8203/4203.
