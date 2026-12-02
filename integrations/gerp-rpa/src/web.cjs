'use strict';

const { rmSync } = require('node:fs');
const fs = require('node:fs/promises');
const path = require('node:path');
const { spawn } = require('node:child_process');
const os = require('node:os');

const PORTAL = 'newep.lge.com';
const GERP = 'gerp.lge.com';
const MY_SYSTEM = '#systemMapLinkLayer';
const MAP = 'a.btn_systemMap[onclick*="systemMapFavoriteAppLink(\'B\')"]';
const COMPACT_MAP = 'a[onclick*="systemMapFavoriteAppLink(\'S\')"]';
const FAVORITE = /^Inquiry\s+S\/N\s*\(SP OWM SCREEN USER\s*\(AZ\)\)$/i;
const NOTICE_WINDOW = '.dhtmlx_window_active, .dhtmlx_window_inactive';
const CLOSE_NOTICE = '.dhtmlx_wins_btns_button[title="Close"]';
const GO_ICON = 'img[src*="/btn_go2.png"], img[src^="btn_go2.png"]';
const DESKTOP_PYTHON = process.env.GERP_RPA_PYTHON || path.resolve(__dirname, '../../../backend/.venv/bin/python');
const RENEW_JNLP = 20; // Exit status returned by desktop.py for a rejected Java session.

class GerpError extends Error {}

function emitProgress(stage, percent) {
  console.log(`GERP_PROGRESS ${JSON.stringify({ stage, percent })}`);
}

function webHost(url) {
  try {
    const address = new URL(url);
    return ['http:', 'https:'].includes(address.protocol) ? address.hostname : '';
  } catch {
    return '';
  }
}

async function uniqueVisible(locators, description) {
  let match = null;
  for (const locator of locators) {
    for (const candidate of await locator.all()) {
      if (!await candidate.isVisible()) continue;
      if (match) throw new GerpError(`Mais de um controle visível para ${description}.`);
      match = candidate;
    }
  }
  return match;
}

function onHost(page, host, locate, description) {
  const frames = page.frames().filter(frame => webHost(frame.url()) === host);
  return uniqueVisible(frames.map(locate), description);
}

async function waitFor(find, timeout, message) {
  const deadline = Date.now() + timeout;
  do {
    const result = await find();
    if (result) return result;
    await new Promise(resolve => setTimeout(resolve, 100));
  } while (Date.now() < deadline);
  throw new GerpError(message);
}

async function openGerp(context, portal, timeout) {
  if (webHost(portal.url()) !== PORTAL) throw new GerpError('A home do SSO precisa estar autenticada.');
  await portal.bringToFront();
  const visibleOnHome = (selector, description) => onHost(portal, PORTAL, frame => frame.locator(selector), description);
  const menu = () => visibleOnHome(MY_SYSTEM, 'a lista My System');
  const map = async () => await visibleOnHome(MAP, 'abrir My System no painel expandido')
    || await visibleOnHome(COMPACT_MAP, 'abrir My System no painel compacto');
  let lastMapClick = 0;
  if (!await menu()) {
    const trigger = await waitFor(async () => {
      const direct = await map();
      if (direct) return { map: direct };
      const unfold = await visibleOnHome('a.btn_open[title="Unfold"]', 'expandir o painel do portal');
      return unfold && { unfold };
    }, timeout, 'O controle de My System não apareceu na home.');
    if (trigger.unfold) await trigger.unfold.click({ timeout });
    const mapButton = trigger.map || await waitFor(map, timeout, 'My System não apareceu após expandir o painel.');
    if (!await menu()) {
      await mapButton.click({ timeout });
      lastMapClick = Date.now();
    }
  }

  const shortcut = await waitFor(async () => {
    const found = await onHost(portal, PORTAL, frame => {
      const list = frame.locator(MY_SYSTEM);
      return list.getByText('GERP (GERP)', { exact: true });
    }, 'o atalho GERP (GERP)');
    if (found) return found;
    if (!await menu() && Date.now() - lastMapClick >= 2500) {
      const retryButton = await map();
      if (retryButton) {
        await retryButton.click({ timeout }).catch(() => {});
        lastMapClick = Date.now();
      }
    }
    return null;
  }, timeout, 'My System não apresentou o atalho GERP (GERP).');

  const previous = new Map(context.pages().map(page => [page, page.url()]));
  await shortcut.click({ timeout });
  return waitFor(() => context.pages().find(page => webHost(page.url()) === GERP && previous.get(page) !== page.url()),
    timeout, 'O clique em GERP (GERP) não abriu uma página nova do GERP.');
}

function findNotice(gerp) {
  return onHost(gerp, GERP, frame => frame.locator(NOTICE_WINDOW)
    .filter({ has: frame.getByText('NOTICE', { exact: true }) }), 'a janela NOTICE');
}

async function dismissNotice(gerp, timeout) {
  const popup = await findNotice(gerp);
  if (!popup) return;
  const close = await uniqueVisible([popup.locator(CLOSE_NOTICE)], 'fechar o aviso NOTICE');
  if (!close) throw new GerpError('O aviso NOTICE apareceu sem um controle de fechamento reconhecido.');
  await close.click({ timeout });
  await popup.waitFor({ state: 'hidden', timeout });
}

async function clickFavoriteControl(gerp, control, label, timeout) {
  const deadline = Date.now() + timeout;
  const message = `Não consegui clicar em ${label} no GERP.`;
  while (Date.now() < deadline) {
    await dismissNotice(gerp, deadline - Date.now());
    const remaining = deadline - Date.now();
    if (remaining <= 0) break;
    try {
      await control.click({ timeout: Math.min(1000, remaining), noWaitAfter: true });
      return;
    } catch (error) {
      // A new NOTICE can intercept the pointer after the first visibility check.
      // Retry only before Playwright reports dispatching a click.
      if (error.name !== 'TimeoutError' || /performing click action|click action done/.test(error.message)) {
        throw new GerpError(message, { cause: error });
      }
    }
  }
  throw new GerpError(message);
}

async function openFavorite(gerp, timeout) {
  const favorite = () => onHost(gerp, GERP, frame => frame.locator('ul[title="Inquiry S/N"]'), 'o favorito Inquiry S/N');
  await waitFor(async () => await findNotice(gerp) || await favorite(), timeout, 'O menu de favoritos do GERP não apareceu.');
  const inquiry = await waitFor(async () => {
    await dismissNotice(gerp, timeout);
    return favorite();
  }, timeout, 'O favorito Inquiry S/N não apareceu no GERP.');
  const label = (await inquiry.textContent({ timeout })).replace(/\s+/g, ' ').trim();
  if (!FAVORITE.test(label)) throw new GerpError('Inquiry S/N não está associado à responsabilidade SP OWM SCREEN USER(AZ).');
  return inquiry;
}

function isGerpDownload(download) {
  return /\.jnlp$|^frmservlet(?:\s*\(\d+\))?$/i.test(download.suggestedFilename())
    && webHost(download.url()).endsWith('.lge.com');
}

async function captureDownload(context, gerp, favorite, timeout) {
  await clickFavoriteControl(gerp, favorite, 'Inquiry S/N', timeout);
  const row = favorite.locator('xpath=ancestor::tr[1]');
  const go = await waitFor(async () => {
    await dismissNotice(gerp, timeout);
    return uniqueVisible([row.locator(GO_ICON)], 'o botão GO! de Inquiry S/N');
  }, timeout, 'A seleção de Inquiry S/N não exibiu o botão GO!.');
  let download;
  const pages = new Set();
  const onDownload = event => {
    if (!download && isGerpDownload(event)) download = event;
  };
  const watch = page => {
    pages.add(page);
    page.on('download', onDownload);
  };
  watch(gerp);
  context.on('page', watch);
  try {
    await clickFavoriteControl(gerp, go, 'GO! de Inquiry S/N', timeout);
    return await waitFor(() => download, timeout, 'O download do JNLP do GERP não começou no prazo.');
  } finally {
    context.off('page', watch);
    for (const page of pages) page.off('download', onDownload);
  }
}

async function saveJnlp(download) {
  const downloaded = await download.path().catch(() => null);
  if (!downloaded) throw new GerpError('O download do JNLP não foi concluído.');
  const handle = await fs.open(downloaded);
  try {
    const buffer = Buffer.alloc(4096);
    const { bytesRead } = await handle.read(buffer, 0, buffer.length, 0);
    const header = buffer.toString('utf8', 0, bytesRead);
    if (!/^\s*(?:<\?xml[^?]*\?>\s*)?(?:<!--[\s\S]*?-->\s*)*<jnlp[\s>]/.test(header)) {
      throw new GerpError('O download do GERP não contém o cabeçalho esperado de um JNLP.');
    }
  } finally {
    await handle.close();
  }

  const directory = await fs.mkdtemp(path.join(os.tmpdir(), 'synergia-gerp-'));
  const file = path.join(directory, 'frmservlet.jnlp');
  try {
    await download.saveAs(file);
    await fs.chmod(file, 0o600);
    return file;
  } catch (error) {
    await fs.rm(directory, { recursive: true, force: true });
    throw error;
  }
}

async function downloadGerpJnlp(context, portal, { timeout = 45000, notify = console.log } = {}) {
  notify('Abrindo GERP (GERP) em My System.');
  const gerp = await openGerp(context, portal, timeout);
  await gerp.bringToFront();
  notify('GERP aberto. Aguardando o menu de favoritos.');
  const favorite = await openFavorite(gerp, timeout);
  notify('Abrindo Inquiry S/N e aguardando o download do JNLP.');
  return saveJnlp(await captureDownload(context, gerp, favorite, timeout));
}

async function allowPortalHttp(profile) {
  const directory = path.join(profile, 'Default');
  await fs.mkdir(directory, { mode: 0o700 });
  // Chromium stores per-site HTTP decisions as microseconds since 1601.
  const nextWeek = BigInt(Date.now() + 7 * 24 * 60 * 60 * 1000);
  const expiration = (nextWeek * 1000n + 11_644_473_600_000_000n).toString();
  const http_allowed = {
    [`https://${PORTAL}:443,*`]: { setting: { decision_expiration_time: expiration } },
  };
  const preferences = { profile: { content_settings: { exceptions: { http_allowed } } } };
  await fs.writeFile(path.join(directory, 'Preferences'), JSON.stringify(preferences), { mode: 0o600 });
}

function runDesktop(file, args) {
  return new Promise((resolve, reject) => {
    const child = spawn(DESKTOP_PYTHON, [path.join(__dirname, 'desktop.py'), '--jnlp', file, ...args], { stdio: 'inherit' });
    child.once('error', () => reject(new GerpError('Não foi possível iniciar o Python da etapa Java.')));
    child.once('exit', code => resolve(code ?? 1));
  });
}

async function main(args = process.argv.slice(2)) {
  const desktop = args[0] === '--desktop';
  if (args.length && (!desktop || args.slice(1).some(arg => /^--jnlp(?:=|$)/.test(arg)))) {
    throw new GerpError('Uso: node integrations/gerp-rpa/src/web.cjs [--desktop [--todas | --organizacao NWn] --inicio AAAA-MM-DD --fim AAAA-MM-DD]');
  }
  if (desktop) {
    try { await fs.access(DESKTOP_PYTHON); }
    catch { throw new GerpError('Prepare o Python do GERP em GERP_RPA_PYTHON antes de executar --desktop.'); }
  }
  process.umask(0o077);
  const { chromium } = require('../../../web/node_modules/playwright');
  let sso;
  try {
    sso = require('../../nfp-rpa/src/linux.cjs');
  } catch (error) {
    if (error.code !== 'MODULE_NOT_FOUND') throw error;
    throw new GerpError('O módulo versionado de SSO do N-FP ou uma dependência está indisponível.');
  }
  let credentials;
  try {
    const config = process.env.GERP_RPA_SSO_FILE;
    if (!config || !path.isAbsolute(config)) throw new GerpError('GERP_RPA_SSO_FILE deve ser absoluto.');
    credentials = sso.loadCredentials(config);
  } catch {
    throw new GerpError('As credenciais locais do SSO estão ausentes ou incompletas.');
  }
  const profile = await fs.mkdtemp(path.join(os.tmpdir(), 'synergia-gerp-chrome-'));
  let autoDownloads = null;
  const hasExplicitDownloads = args.some(arg => arg === '--downloads' || arg.startsWith('--downloads='));
  if (desktop && !hasExplicitDownloads && !process.env.GERP_RPA_DOWNLOADS) {
    autoDownloads = await fs.mkdtemp(path.join(os.tmpdir(), 'synergia-gerp-downloads-'));
    process.env.GERP_RPA_DOWNLOADS = autoDownloads;
  }
  const removeProfile = () => {
    rmSync(profile, { recursive: true, force: true });
    if (autoDownloads) rmSync(autoDownloads, { recursive: true, force: true });
  };
  process.once('exit', removeProfile);
  let context;
  const temporaryJnlp = [];
  const stop = () => { context?.close().catch(() => {}); };
  process.once('SIGTERM', stop);
  process.once('SIGINT', stop);
  try {
    await allowPortalHttp(profile);
    context = await chromium.launchPersistentContext(profile, {
      headless: false, args: ['--window-size=1280,900'], viewport: null, acceptDownloads: true,
    });
    context.setDefaultTimeout(15000);
    const initialPage = context.pages()[0] || await context.newPage();
    // Close the blank tab when the shared login opens its first tab.
    context.once('page', () => { initialPage.close().catch(() => {}); });

    emitProgress('sso', 10);
    const portal = await sso.login(context, credentials, message => { if (message === 'Login confirmado no portal. Nenhuma exportação iniciada.') console.log('SSO confirmado.'); }, 300000, { manualCaptcha: true }).catch(error => {
      if (error instanceof sso.FlowError) throw new GerpError(error.message);
      if (/\bERR_NAME_NOT_RESOLVED\b/.test(error.message)) {
        throw new GerpError('O Chromium não conseguiu resolver o endereço do SSO (DNS). Conecte-se à rede corporativa ou à VPN da LG e execute o comando novamente.');
      }
      throw new GerpError('Falha no login do SSO. Confira a etapa exibida.');
    });

    const home = portal.url();
    const download = async () => {
      emitProgress('jnlp', 20);
      const file = await downloadGerpJnlp(context, portal);
      console.log(`JNLP do GERP salvo em ${file}`);
      return file;
    };
    const file = await download();
    if (desktop) {
      temporaryJnlp.push(file);
      emitProgress('forms_open', 30);
      let status = await runDesktop(file, args.slice(1));
      if (status === RENEW_JNLP) {
        console.log('O Oracle Forms recusou o JNLP. Baixando outro na sessão atual do SSO.');
        for (const tab of context.pages()) {
          if (tab !== portal && webHost(tab.url()) === GERP) await tab.close();
        }
        if (webHost(portal.url()) !== PORTAL) await portal.goto(home, { waitUntil: 'domcontentloaded' });
        const renewed = await download();
        temporaryJnlp.push(renewed);
        status = await runDesktop(renewed, args.slice(1));
      }
      process.exitCode = status;
    }
  } finally {
    try {
      await context?.close();
    } finally {
      for (const file of temporaryJnlp) await fs.rm(path.dirname(file), { recursive: true, force: true });
      removeProfile();
      process.removeListener('SIGTERM', stop);
      process.removeListener('SIGINT', stop);
      process.removeListener('exit', removeProfile);
    }
  }
}

module.exports = { downloadGerpJnlp };

if (require.main === module) main().catch(error => {
  console.error(error instanceof GerpError ? error.message : 'Falha na etapa web do GERP. Confira a última etapa exibida.');
  process.exitCode = 1;
});
