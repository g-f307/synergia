# Issue #234 — integração N-FP por API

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
