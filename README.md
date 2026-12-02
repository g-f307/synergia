# SYNERGIA

Sistema em desenvolvimento para automação e consolidação de indicadores de
suprimentos. A primeira etapa utiliza Angular, FastAPI, PostgreSQL, arquivos
manuais e dados sintéticos; integrações RPA serão incorporadas posteriormente.

## Estrutura

- [`web/`](web/): aplicação web;
- [`backend/`](backend/): API FastAPI;
- [`database/`](database/): migrations e documentação do modelo persistente;
- [`data/synthetic/`](data/synthetic/): massas sintéticas controladas;
- [`docker-compose.yml`](docker-compose.yml): PostgreSQL local.

## Documentação e governança

O README é o ponto de entrada. Os detalhes vigentes ficam em:

- [guia consolidado de implantação, diagnóstico, atualização e recuperação](docs/deployment/README.md);
- [consulta, exportação segura e inventário de auditoria](docs/audit-export.md);
- [arquitetura implementada e componentes planejados](docs/architecture.md);
- [matriz de rastreabilidade dos requisitos e issues](docs/traceability-matrix.md);
- [roadmap e estado das etapas](docs/roadmap.md);
- [propostas e contratos das PoCs locais de IA](docs/ai-poc-proposals.md);
- [plano de avaliação das PoCs locais de IA](docs/ai-poc-evaluation-plan.md);
- [Agente de qualidade integrada à interface, geração local e referências visuais](docs/ai-quality-ui.md);
- [PoC isolada de orientação investigativa com conhecimento documentado — #183](docs/ai-knowledge-poc.md);
- [apresentação e roteiros do Demo Day de IA](docs/demo-day/README.md);
- [convenções de versionamento](docs/versioning.md);
- [reconstrução completa do ambiente local](docs/local-environment.md);
- [primeiros passos com a aplicação conteinerizada](docs/getting-started.md);
- [contrato de implantação em containers](docs/container-deployment.md);
- [perfis e pré-validação dos ambientes](docs/deployment-environments.md);
- [contratos da API](docs/api-contracts.md);
- [contratos sanitizados dos workbooks reais de homologação](docs/real-workbook-contracts.md);
- [adapter de Total Decision para GMES/OQC](docs/total-decision-adapter.md);
- [corpus, reconciliação e volume de ingestão](docs/ingestion-corpus-validation.md);
- [entrega SMTP substituível, smoke e reconciliação](docs/smtp-email-provider.md);
- [PoC da API interna de e-mail LG, com roteiro Windows sem downloads na rede restrita](docs/lg-email-poc.md) e [contrato sanitizado pendente de validação](docs/lg-email-api-contract.md);
- [relatórios persistentes, versões e estados](docs/reports.md);
- [plano de desempenho e confiabilidade pré-RPA](docs/performance-test-plan.md);
- [síntese da baseline exploratória e decisão pré-RPA](docs/performance-baseline-pre-rpa.md);
- [baseline exploratória local pré-RPA](docs/performance-baseline-local-pg18.md);
- [concorrência e idempotência exploratórias pré-RPA](docs/performance-concurrency-local-pg18.md);
- [falhas controladas e recuperação exploratórias pré-RPA](docs/performance-recovery-local-pg18.md);
- [planos PostgreSQL exploratórios pré-RPA](docs/performance-postgres-plans-local-pg18.md);
- [catálogo, visualização e exportação web de relatórios](docs/reports-ui.md);
- [ciclo de vida, idempotência e reprocessamento](docs/execution-lifecycle.md);
- [recebimento seguro, quarentena e retenção](docs/upload-security.md);
- [orçamento de recursos, medição e operação da ingestão de XLSX](docs/xlsx-ingestion-budget.md);
- [adapters da planilha WO Status, validação sem persistência e reconciliação](docs/wo-status-adapters.md);
- [sincronização automática N-FP, janela mensal, configuração pelo gestor e retomada](docs/nfp-api-integration.md);
- [integração GERP OQC WIP Check com worker, agendamento e Compose](integrations/gerp-rpa/README.md);
- [ADR da estratégia de identidade e sessão](docs/adr/0001-identity-strategy.md);
- [contrato de identidade corporativa, decisões e plano de transição](docs/corporate-identity-contract.md) e [ADR 0002](docs/adr/0002-corporate-identity-contract.md);
- [runbook de ativação da identidade corporativa](docs/runbooks/corporate-identity-activation.md);
- [matriz de papéis, permissões, recursos e rotas](docs/access-control-matrix.md);
- [modelo de ameaças e baseline de riscos](docs/threat-model.md);
- [checklist de revisão de segurança](docs/security-review-checklist.md);
- [baseline de segurança HTTP e navegador](docs/http-security-baseline.md);
- [observabilidade, sondas, métricas, alertas e painel técnico](docs/observability.md);
- [contrato e exercícios de observabilidade da homologação](docs/homologation-observability.md);
- [retenção, minimização e expurgo](docs/data-retention.md);
- [backup, restauração e integridade](docs/data-recovery.md);
- [runbooks operacionais](docs/runbooks/backup-restore.md);
- [relatório de validação HTTP, cache e conteúdo](docs/http-security-validation-report.md);
- [mapa de jornadas, rotas e estados da aplicação web](docs/web-journey-map.md);
- [paridade funcional com o protótipo](docs/web-prototype-parity.md);
- [relatório final e demonstração reproduzível da Etapa 3](docs/stage-3-validation-report.md);
- [relatório final, decisão e demonstração da Etapa 5](docs/stage-5-validation-report.md);
- [roteiro operacional reproduzível da Etapa 5](docs/stage-5-demonstration.md);
- [roteiro da homologação assistida e decisão do piloto da Etapa 6](docs/stage-6-pilot.md) e [checklist de suporte da janela](docs/runbooks/pilot-support-window.md);
- [auditoria de paridade entre FastAPI e Angular](docs/web-api-parity.md);
- [design system, ativos e fundação web](docs/web-design-system.md);
- [norma obrigatória de implementação visual do frontend](docs/frontend-implementation-standard.md);
- [administração de grupos, papéis, permissões e associações](docs/access-control-administration.md);
- [modelo persistente de identidade e acesso](docs/identity-data-model.md);
- [autenticação JWT, refresh, logout e revogação](docs/authentication.md);
- [guia de contribuição, Definition of Ready e Definition of Done](CONTRIBUTING.md).

## Protótipo navegável

O protótipo estático aprovado não é duplicado na `main`. Ele permanece em:

- branch `prototype-pages`;
- tag `prototype-v1.0`;
- GitHub Pages: <https://g-f307.github.io/synergia/>.

## Pré-requisitos

- Node.js 20.19, 22.13 ou versão posterior compatível com Angular 20;
- Python 3.11 ou superior;
- Docker com Docker Compose.

Para reconstruir banco, backend e frontend desde um clone, use o procedimento
reproduzível em [docs/local-environment.md](docs/local-environment.md). As
seções abaixo são apenas uma referência rápida.

## Execução completa em containers

Para homologação, diagnóstico e rollback, comece pelo
[guia operacional de implantação](docs/deployment/README.md).

```bash
cp .env.example .env
docker compose up -d --build
python scripts/smoke_containers.py
```

- aplicação web: <http://localhost:8080>;
- API: <http://localhost:8000>;
- OpenAPI: <http://localhost:8000/docs>.

O guia completo, incluindo persistência, logs e limpeza segura, está em
[`docs/getting-started.md`](docs/getting-started.md).

## PostgreSQL isolado

```bash
docker compose up -d postgres
```

## Backend

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install --require-hashes -r requirements-dev-py312.lock
pip check
uvicorn app.main:app --reload
```

> Os arquivos `requirements*.txt` registram a intenção de dependências; em Linux/WSL Python 3.12 use `requirements-dev-py312.lock` com `--require-hashes` (detalhes por alvo e caminho Windows/PowerShell em [`docs/local-environment.md`](docs/local-environment.md) e [`docs/deployment/supply-chain-locking.md`](docs/deployment/supply-chain-locking.md)).

A API ficará disponível em `http://localhost:8000`; as sondas são
`GET /health/live`, `GET /health/ready` e `GET /health`. Uploads rastreáveis são feitos em `POST /imports` e consultados
em `GET /imports/{execution_id}`; exemplos e configuração estão em
[`backend/README.md`](backend/README.md).

Testes:

```bash
cd backend
pytest
```

## Aplicação web

```bash
cd web
npm ci
npm start
```

O frontend ficará disponível em `http://localhost:4200` e consultará o endpoint
de saúde da API.

O endereço da API utilizado pelo Angular é definido em
`web/src/environments/environment.ts`. O `.env` da raiz é
reservado aos serviços de backend e infraestrutura; aplicações Angular não
carregam esse arquivo automaticamente.

Build e testes:

```bash
cd web
npm run build
npm test -- --watch=false
```

## Configuração

Copie `.env.example` para `.env` apenas no ambiente local. O arquivo `.env` é
ignorado pelo Git e não deve conter credenciais reais compartilhadas.

## Integração contínua

O workflow `.github/workflows/ci.yml` valida Pull Requests e pushes para
`main`. Ele executa lint, testes com relatórios e build do Angular e FastAPI,
valida migrations, dados sintéticos e Docker Compose e confirma, somente para
leitura, que o protótipo permanece disponível na branch `prototype-pages`.

As migrations SQL em `database/migrations/` são aplicadas, em ordem pelo nome,
em um PostgreSQL 16 temporário durante a CI. A validação falha quando não há
migrations ou quando qualquer arquivo contém SQL inválido para PostgreSQL.
Os dados sintéticos aceitos em `data/synthetic/` são arquivos JSON válidos,
CSV ou XLSX com cabeçalho preenchido. Fixtures geradas possuem manifesto com
seed, versão, contagens e hashes verificados pela CI. Consulte o
[guia das massas sintéticas](data/synthetic/README.md) para regeneração e
perfis de volume.
