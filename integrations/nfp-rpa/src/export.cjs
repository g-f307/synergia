'use strict';

const fs = require('node:fs');
const path = require('node:path');
const { execFile } = require('node:child_process');
const { promisify } = require('node:util');
const { chromium } = require('../../../web/node_modules/playwright');
const {
  waitForAuthenticatedPortal,
  openNfp,
  openProductionPlan,
  listPlantCodes,
  exportProductionPlan,
  FlowError,
} = require('./production-plan.cjs');

const run = promisify(execFile);

async function exportRound(report, directory, python, notify = console.log) {
  const plants = await listPlantCodes(report);
  fs.mkdirSync(directory, { recursive: true, mode: 0o700 });
  const round = fs.mkdtempSync(path.join(directory, 'lote-'));
  notify(`Lote com ${plants.length} plantas: ${plants.join(', ')}. Destino: ${round}`);
  const files = [];
  for (const plant of plants) {
    try {
      files.push(await exportProductionPlan(report, round, plant, notify));
    } catch (error) {
      const detail = error instanceof FlowError ? ` ${error.message}` : '';
      throw new FlowError(`Falha na exportação da ${plant}. Arquivos já baixados em ${round}.${detail}`);
    }
  }
  const output = path.join(round, 'production_plan_unificado.json');
  try {
    await run(python, [path.join(__dirname, 'consolidate.py'), ...files, '--output', output]);
  } catch (error) {
    const detail = error.stderr?.trim().split('\n').at(-1) || 'Falha ao executar o conversor Python.';
    throw new FlowError(`Não foi possível consolidar ${round}. ${detail}`);
  }
  notify(`JSON do lote salvo em ${output}`);
  if (process.env.NFP_RPA_OUTPUT_JSON) {
    fs.copyFileSync(output, process.env.NFP_RPA_OUTPUT_JSON);
  }
  return output;
}

async function batchPython() {
  const windows = process.platform === 'win32';
  const repoRoot = path.resolve(__dirname, '../../..');
  const backendVenv = path.join(repoRoot, 'backend', '.venv', windows ? 'Scripts/python.exe' : 'bin/python');
  const systemPython = windows ? 'python' : 'python3';
  const python = process.env.NFP_PYTHON || (fs.existsSync(backendVenv) ? backendVenv : systemPython);
  try {
    await run(python, ['-c', 'import openpyxl']);
  } catch {
    throw new FlowError(
      'O modo --all/--todas precisa de openpyxl. Instale backend/requirements-dev-py312.lock em backend/.venv ou indique o Python em NFP_PYTHON.'
    );
  }
  return python;
}

function parseCliArgs(args) {
  const first = args[0] || '--nwm1';
  if (args.length > 1) {
    throw new FlowError('Uso: node integrations/nfp-rpa/src/export.cjs [--all | --todas | --nwm4 | --nw4]');
  }
  if (first === '--all' || first === '--todas') return { all: true, plant: null };
  const match = /^--nwm?(\d+)$/.exec(first);
  if (!match) {
    throw new FlowError('Uso: node integrations/nfp-rpa/src/export.cjs [--all | --todas | --nwm4 | --nw4]');
  }
  const number = Number(match[1]);
  if (!Number.isInteger(number) || number < 1) {
    throw new FlowError('Código de plant inválido: use --nw1..--nw999 (NW0 não é uma planta).');
  }
  return { all: false, plant: `NW${number}` };
}

// Login automático (Linux + .env) reutiliza linux.cjs; sem .env, mantém o
// caminho de login manual que já existia. A presença do .env é o único sinal.
function localLoginEnabled() {
  if (process.platform === 'win32') return false;
  return fs.existsSync(path.resolve(__dirname, '../.env'));
}

async function main(args, notify = console.log) {
  const { all, plant } = parseCliArgs(args);
  if (process.platform !== 'win32') process.umask(0o077);

  if (localLoginEnabled()) {
    const local = require('./linux.cjs');
    const delegated = ['--login', all ? '--todas' : `--nw${plant.slice(2)}`];
    // linux.cjs já cobre loadCredentials, login, openNfp, openProductionPlan,
    // exportProductionPlan e exportRound, e preserva a janela em caso de erro.
    return local.main(delegated);
  }

  const python = all ? await batchPython() : null;
  const executablePath = process.env.E2E_BROWSER_EXECUTABLE_PATH || undefined;
  const headless =
    process.env.NFP_RPA_HEADLESS === 'true' ||
    (process.platform === 'linux' && !process.env.DISPLAY);
  const browser = await chromium.launch({
    headless,
    ...(executablePath ? { executablePath } : {}),
    ...(headless && process.platform === 'linux'
      ? { args: ['--no-sandbox', '--disable-dev-shm-usage'] }
      : {}),
  });
  try {
    const context = await browser.newContext({ viewport: null, acceptDownloads: true });
    const page = await context.newPage();
    notify('Conclua a autenticação corporativa (SSO/OTP) na janela do Chromium.');
    try {
      await page.goto('http://sso.lge.com/', { waitUntil: 'commit', timeout: 30000 });
    } catch {
      throw new FlowError('Não foi possível abrir a tela de login do SSO. Confira a conexão com a rede corporativa.');
    }
    const authenticated = await waitForAuthenticatedPortal(context);
    notify('Login concluído. Abrindo o N-FP (GERP).');
    const nfp = await openNfp(context, authenticated, notify);
    const report = await openProductionPlan(context, nfp, notify);
    const directory = path.resolve(__dirname, '../downloads');
    if (all) await exportRound(report, directory, python, notify);
    else await exportProductionPlan(report, directory, plant, notify);
  } finally {
    await browser.close();
  }
}

module.exports = {
  exportRound,
  batchPython,
  parseCliArgs,
  main,
  // Reexports para a integração orquestrar login + navegação sem importar
  // production-plan.cjs diretamente.
  waitForAuthenticatedPortal,
  openNfp,
  openProductionPlan,
  listPlantCodes,
  exportProductionPlan,
  FlowError,
};

if (require.main === module) {
  main(process.argv.slice(2)).catch(error => {
    console.error(error instanceof FlowError ? error.message : 'Falha na etapa indicada. Confira o acesso ao portal e ao Chromium.');
    process.exitCode = 1;
  });
}