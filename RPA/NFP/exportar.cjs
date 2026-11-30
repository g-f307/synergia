'use strict';

const fs = require('node:fs');
const path = require('node:path');
const { execFile } = require('node:child_process');
const { promisify } = require('node:util');
const { chromium } = require('../../web/node_modules/playwright');
const { waitForAuthenticatedPortal, openNfp, openProductionPlan, listPlantCodes, exportProductionPlan, FlowError } = require('./production-plan.cjs');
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
    await run(python, [path.join(__dirname, 'consolidar.py'), ...files, '--output', output]);
  } catch (error) {
    const detail = error.stderr?.trim().split('\n').at(-1) || 'Falha ao executar o conversor Python.';
    throw new FlowError(`Não foi possível consolidar ${round}. ${detail}`);
  }
  notify(`JSON do lote salvo em ${output}`);
  return output;
}

async function batchPython() {
  const localPython = path.resolve(__dirname, '../../backend/.venv/bin/python');
  const python = process.env.NFP_PYTHON || (fs.existsSync(localPython) ? localPython : 'python3');
  try {
    await run(python, ['-c', 'import openpyxl']);
  } catch {
    throw new FlowError('O modo --todas precisa de Python com openpyxl. Indique o executável em NFP_PYTHON.');
  }
  return python;
}

async function main(args) {
  const all = args[0] === '--todas';
  const match = /^--nwm?(\d+)$/.exec(args[0] || '--nwm1');
  if ((!all && !match) || args.length > 1) throw new FlowError('Uso: node RPA/NFP/exportar.cjs [--todas | --nwm4]');
  process.umask(0o077);
  const python = all ? await batchPython() : null;
  const browser = await chromium.launch({ channel: 'chrome', headless: false });
  try {
    const context = await browser.newContext({ viewport: null, acceptDownloads: true });
    const page = await context.newPage();
    console.log('Abrindo a tela de login do SSO. Conclua a autenticação na janela do Chrome.');
    try {
      await page.goto('http://sso.lge.com/', { waitUntil: 'commit', timeout: 30000 });
    } catch {
      throw new FlowError('Não consegui abrir a tela de login do SSO. Confira a conexão com a rede corporativa.');
    }
    const authenticated = await waitForAuthenticatedPortal(context);
    console.log('Login concluído. Abrindo o NFP.');
    const nfp = await openNfp(context, authenticated);
    const report = await openProductionPlan(context, nfp);
    const directory = path.join(__dirname, 'downloads');
    if (all) await exportRound(report, directory, python);
    else await exportProductionPlan(report, directory, 'NW' + match[1]);
  } finally {
    await browser.close();
  }
}

module.exports = { exportRound, batchPython };

if (require.main === module) main(process.argv.slice(2)).catch(error => {
  console.error(error instanceof FlowError ? error.message : 'Falha na etapa indicada. Confira o acesso ao portal e ao Chrome.');
  process.exitCode = 1;
});
