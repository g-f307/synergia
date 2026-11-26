# Issue #234 — integração N-FP por API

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

Pré-requisitos: dependências backend, PostgreSQL 16 descartável com as 42
migrations, clientes `pg_dump`/`pg_restore`, Node suportado e Chromium. Execute
os testes `backend/tests/test_nfp_*.py`, os validadores do repositório,
`npm test -- --watch=false --browsers=ChromeHeadless` em `web` e
`npm run e2e -- --config=playwright.nfp.config.ts`. No host desta campanha,
os clientes PostgreSQL vieram do contêiner descartável e o Karma utilizou uma
configuração temporária local para Chromium; essas adaptações não foram versionadas.

**Pendente:** validação na rede LG com credencial autorizada, todas as
organizações efetivamente descobertas e comparação de Workorder/Date/Qty na
mesma versão e granularidade. Não há resultado corporativo nesta pasta e a
issue não deve ser considerada integralmente aceita por esta campanha local.
Ativação e diagnóstico: [guia N-FP](../../nfp-api-integration.md).
