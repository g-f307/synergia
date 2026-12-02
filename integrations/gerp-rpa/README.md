# Integração GERP | OQC WIP Check

O executor RPA em `integrations/gerp-rpa/src/` reutiliza o login versionado do N-FP,
baixa o JNLP, opera o Oracle Forms em sessão X11 isolada e entrega o lote consolidado
(`gerp-wip-rpa@1.0.0`) ao worker `backend/app/gerp_worker.py`, que atualiza o progresso
real no PostgreSQL e publica os resultados na API (`/integrations/gerp/*`) e na tela
web (`/integrations/gerp`).

```text
Agendamento / Botão manual (UI) → PostgreSQL (fila + progresso real)
  → backend/app/gerp_worker.py → sessão X11 isolada → SSO do N-FP → JNLP → Oracle Forms
  → TSVs em diretório temporário privado → contrato gerp-wip-rpa@1.0.0
  → publicação transacional → /integrations/gerp (API + Angular)
```

## Preparar a estação Linux

- Requisitos do host corporativo: `xvfb-run` (Xvfb e xauth), `xfwm4`, `xprop`,
  `dbus-run-session`, `gio`, Java/`javaws` autorizados, ImageMagick (`magick`) e
  Tesseract (`eng`). Os TSVs são recebidos por Chromium headless em diretório
  temporário privado criado e limpo automaticamente a cada execução.
- Instale o Node de `web/.nvmrc`, o Chromium do Playwright e as dependências Python:

```bash
npm ci --prefix web
node web/node_modules/playwright/cli.js install chromium
python3.12 -m venv backend/.venv
backend/.venv/bin/python -m pip install --require-hashes \
  -r backend/requirements-py312.lock \
  -r integrations/nfp-rpa/requirements-ocr.lock \
  -r integrations/gerp-rpa/requirements-desktop.lock
```

## Subir tudo junto via Docker Compose

Para subir o SYNERGIA completo (PostgreSQL, migrations, backend, frontend e `gerp-worker`)
em qualquer estação Linux na rede corporativa com um único comando:

```bash
GERP_RPA_ENABLED=true GERP_RPA_SSO_HOST_FILE=/caminho/privado/gerp-sso/.env \
  docker compose --profile gerp up -d --build
```

Para ativar o worker com `docker compose up -d --build`, inclua `gerp` em
`COMPOSE_PROFILES` e configure `GERP_RPA_ENABLED=true` e
`GERP_RPA_SSO_HOST_FILE` no ambiente do Compose.

Instalações existentes podem continuar usando `GERP_RPA_CONFIG_DIR` e o
overlay `docker-compose.gerp-rpa.yml`. O Compose usa o mesmo arquivo `.env`
desse diretório e monta o arquivo no caminho já usado pelo worker.
O arquivo de SSO deve ficar fora do repositório, pertencer ao UID 10001 na
implantação Linux padrão e ter permissão `600`. Só o worker monta esse arquivo,
em modo somente leitura. O conteúdo do arquivo privado segue este formato:

```dotenv
USERNAME_CREDENTIAL=
PASSWORD_CREDENTIAL=
EMPLOYEE_NUMBER=
PERSONAL_ID_CODE=
```

A imagem provisiona um repositório de publicadores do IcedTea-Web para o GERP
com o [certificado público de assinatura da LG Electronics](trust/lg-electronics-code-signing.pem).
O Java usa esse repositório para verificar a assinatura e abrir o Forms
automaticamente. Em caso de troca do certificado, confirme a impressão digital
com a equipe responsável pelo GERP, substitua o PEM e reconstrua a imagem.

No fluxo oficial de entrega, o perfil `gerp` precisa estar ativo no arquivo de
ambiente externo. O manifesto guarda a imagem própria do worker. O deploy e a
recuperação recusam iniciar enquanto houver um worker em execução e a
verificação de um release ativo confere a imagem e o ambiente dele.

## Configurar e iniciar o worker localmente (sem Docker)

O agendamento (horário diário, fuso, janela em dias e responsabilidades) e o disparo
manual ficam na tela `/integrations/gerp` (persistidos pela migration
`database/migrations/0046_create_gerp_rpa.sql`). O arquivo privado do host precisa
apenas das variáveis essenciais documentadas em [.env.example](.env.example) além de
`DATABASE_URL`:

```bash
PYTHONPATH="$PWD/backend" backend/.venv/bin/python -m app.gerp_worker
```

## Validar

```bash
node --test integrations/gerp-rpa/tests/*.test.cjs
PYTHONPATH=integrations/gerp-rpa/src backend/.venv/bin/python -m unittest discover \
  -s integrations/gerp-rpa/tests -p 'test_wip_tsv.py'
PYTHONPATH=integrations/gerp-rpa/src backend/.venv/bin/python -m unittest discover \
  -s integrations/gerp-rpa/tests -p 'test_desktop.py'
PYTHONPATH=backend backend/.venv/bin/python -m pytest -q \
  backend/tests/test_gerp_rpa_contract.py \
  backend/tests/test_gerp_rpa_routes.py \
  backend/tests/test_gerp_rpa_persistence.py
```

Para exercitar a persistência e o fluxo sintético completo (`com_holds`) em banco
descartável, defina `TEST_DATABASE_URL` com as migrations aplicadas até a `0046`.
