'use strict';

// Linux-only local PoC. Reuses SCM selectors, never imports its side effects.
const fs = require('node:fs');
const path = require('node:path');
const { parseEnv } = require('node:util');
const { chromium } = require('../../../web/node_modules/playwright');
const { readCaptcha } = require('./ocr.cjs');
const { createHash } = require('node:crypto');

const CREDENTIAL_FILE = path.resolve(__dirname, '../.env');
const REQUIRED = ['USERNAME_CREDENTIAL', 'PASSWORD_CREDENTIAL', 'EMPLOYEE_NUMBER', 'PERSONAL_ID_CODE'];
const ORIGINS = {
  sso: 'http://sso.lge.com', otp: 'http://otp.lge.com',
  portal: 'http://newep.lge.com', nfp: 'http://nfp.lge.com',
};
const ALLOWED = new Set(Object.values(ORIGINS).flatMap(origin => [origin, origin.replace('http:', 'https:')]));
// Exact origin confirmed in the real OTP popup; do not allow arbitrary ports.
const OTP_ORIGINS = new Set(['http://otp.lge.com', 'https://otp.lge.com', 'http://otpauth.lge.com:8090']);
for (const origin of OTP_ORIGINS) ALLOWED.add(origin);
function otpOrigin(url) {
  try { return OTP_ORIGINS.has(new URL(url).origin); } catch { return false; }
}

const { FlowError, waitForAuthenticatedPortal, mySystemControl, openNfp } = require('./production-plan.cjs');
class WaitTimeout extends FlowError {}
function allowed(url) {
  try { return ALLOWED.has(new URL(url).origin); } catch { return false; }
}
function portalReady(page) {
  try {
    const url = new URL(page.url());
    return ['http://newep.lge.com', 'https://newep.lge.com'].includes(url.origin)
      && url.pathname.startsWith('/portal/') && !/login|ssoagent/i.test(url.pathname);
  } catch { return false; }
}
function loadCredentials(file = CREDENTIAL_FILE) {
  const env = parseEnv(fs.readFileSync(file, 'utf8'));
  if (REQUIRED.some(key => !env[key]?.trim())) throw new FlowError('Credenciais obrigatórias ausentes.');
  return Object.fromEntries(REQUIRED.map(key => [key, env[key]]));
}
async function waitFor(find, timeout = 30000) {
  const deadline = Date.now() + timeout;
  while (Date.now() < deadline) {
    const result = await find();
    if (result) return result;
    await new Promise(resolve => setTimeout(resolve, 200));
  }
  throw new WaitTimeout('Etapa não concluída no prazo; nenhuma repetição automática de login.');
}
async function findControl(context, selector, timeout = 30000, origin = null) {
  try { return await waitFor(async () => {
    for (const page of context.pages()) {
      if (!allowed(page.url())) continue;
      for (const frame of page.frames()) {
        if (!allowed(frame.url())) continue;
        if (origin === 'otp' ? !otpOrigin(frame.url()) : origin && new URL(frame.url()).hostname !== origin) continue;
        const loc = frame.locator(selector);
        if (await loc.count() === 1 && await loc.isVisible().catch(() => false)) {
          return { page, frame, loc };
        }
      }
    }
    return null;
  }, timeout); } catch (error) {
    if (error instanceof FlowError) throw new FlowError(`Campo ou botão não encontrado: ${selector}. Verifique a janela de OTP e o diagnóstico local.`);
    throw error;
  }
}

async function diagnose(context) {
  const selectors = ['#pw', '#myButton', '.tempPw', '#bizidE', '#pcodeE', '#answerE', '#OTP', '#OTPPASSWORD'];
  const pages = [];
  for (const [index, page] of context.pages().entries()) {
    const frames = [];
    for (const frame of page.frames()) {
      let origin = 'unknown';
      try { origin = new URL(frame.url()).origin; } catch {}
      const fields = {};
      for (const selector of selectors) {
        const loc = frame.locator(selector);
        const count = await loc.count().catch(() => 0);
        fields[selector] = {
          count,
          visible: count === 1 && await loc.isVisible().catch(() => false),
        };
      }
      frames.push({ origin, allowed: allowed(frame.url()), fields });
    }
    pages.push({ index, frames });
  }
  // No URLs with paths/query, titles, values, HTML, cookies or exception text.
  return { pages };
}
async function fill(control, value) {
  if (!allowed(control.frame.url()) || !allowed(control.page.url())) {
    throw new FlowError('Origem inesperada; preenchimento bloqueado.');
  }
  await control.loc.fill(value);
}

function emptyEmployeeNotice(text) {
  const message = text.toLowerCase().replace(/\s+/g, ' ');
  return /\b(employ(?:ee|er)\s*(?:number|no\.?|id)|matr[ií]cula)\b/.test(message)
    && (/\b(empty|blank|required|vazi[oa]|obrigat[oó]ri[oa])\b/.test(message)
      || /please\s+(?:enter|input|fill)/.test(message));
}

function otpCode(value) {
  const text = value.trim();
  return /^[A-Za-z0-9]{4,16}$/.test(text) && /[0-9]/.test(text) ? text : null;
}

async function fillCaptcha(frame, notify, reader = readCaptcha) {
  if (!otpOrigin(frame.url()) || !allowed(frame.page().url())) throw new FlowError('Origem do CAPTCHA não autorizada.');

  const page = frame.page();

  // Variável para capturar se o site recusou o captcha
  let captchaRejected = false;
  const dialogHandler = async dialog => {
    if (dialog.type() === 'alert' && /captcha|símbolo|symbol|incorrect|inválido|wrong/i.test(dialog.message())) {
      captchaRejected = true;
      await dialog.dismiss().catch(() => {});
    } else {
      // Se for outro tipo de alerta (ex: matrícula vazia), NÃO marca como recusa de captcha
      console.log(`Aviso do site: ${dialog.message()}`);
    }
  };
  page.on('dialog', dialogHandler);

  // Contadores para a mensagem de aborto explicar por que o login foi cancelado.
  let ocrFailed = 0;
  let imageChanged = 0;
  let siteRejected = 0;

  try {
    for (let attempt = 1; attempt <= 12; attempt++) {
      notify(`Tentativa ${attempt}/12 de leitura do CAPTCHA...`);
      captchaRejected = false;

      // Re-localiza os elementos a cada iteração (a página pode ter recarregado)
      const image = frame.locator('#photo_imageE');
      const answer = frame.locator('#answerE');

      // 1. Espera a imagem carregar
      await image.waitFor({ state: 'visible', timeout: 10000 });
      await waitFor(() => image.evaluate(el => el.complete && el.naturalWidth > 8), 10000);

      // 2. Screenshot
      const first = await image.screenshot({ timeout: 10000 });
      const imageHash = createHash('sha256').update(first).digest('hex');

      // 3. OCR
      let text;
      try { text = await reader(first); } finally { first.fill(0); }

      // 4. Se OCR falhou, renova o captcha e tenta de novo
      if (!text || !/^[A-Za-z0-9]{4,5}$/.test(text)) {
        ocrFailed++;
        notify(`OCR inconclusivo (tentativa ${attempt}). Renovando captcha...`);
        await refreshCaptcha(frame);
        await new Promise(r => setTimeout(r, 1500));
        continue;
      }

      // 5. Verifica se o captcha não mudou enquanto lia
      const current = await image.screenshot({ timeout: 10000 });
      const unchanged = createHash('sha256').update(current).digest('hex') === imageHash;
      current.fill(0);

      if (!unchanged) {
        imageChanged++;
        notify('A imagem do CAPTCHA mudou durante a leitura. Renovando...');
        await refreshCaptcha(frame);
        await new Promise(r => setTimeout(r, 1500));
        continue;
      }

      // 6. Preenche o campo
      await answer.fill(text);
      await answer.press('Tab');
      if (await answer.inputValue() !== text) {
        throw new FlowError('Campo do CAPTCHA não manteve o preenchimento.');
      }

      // 7. Clica em Ok
      let submit = frame.locator('xpath=//*[@id="form1"]/div[2]/table/tbody/tr[7]/td/input[1]');
      if (await submit.count() !== 1 || !await submit.isVisible()) {
        submit = frame.locator('input[type="button"][value="Ok"], input[type="submit"][value="Ok"], input[type="button"][value="OK"], input[type="submit"][value="OK"]');
        if (await submit.count() !== 1) submit = frame.getByRole('button', { name: /^ok$/i });
      }
      if (await submit.count() !== 1) throw new FlowError('Botão de confirmação do CAPTCHA ambíguo.');

      notify('CAPTCHA preenchido; confirmando e aguardando resposta do site...');
      await submit.click({ noWaitAfter: true });
      await new Promise(r => setTimeout(r, 2000));

      // 8. Se o site recusou, renova e tenta de novo
      if (captchaRejected) {
        siteRejected++;
        notify(`Site recusou o CAPTCHA (tentativa ${attempt}). Renovando...`);
        await refreshCaptcha(frame);
        await new Promise(r => setTimeout(r, 1500));
        continue;
      }

      // Se chegou aqui, o site aceitou (não deu alerta de erro de captcha)
      notify('CAPTCHA aceito pelo site.');
      return true;
    }

    const reasons = [];
    if (ocrFailed) reasons.push(`OCR não leu ${ocrFailed} de 12 tentativas`);
    if (imageChanged) reasons.push(`a imagem mudou durante a leitura ${imageChanged}×`);
    if (siteRejected) reasons.push(`o site recusou ${siteRejected}×`);
    const detail = reasons.length ? reasons.join('; ') : 'motivo não classificado';
    throw new FlowError(`Falha ao resolver o CAPTCHA após 12 tentativas (${detail}). Login cancelado.`);
  } finally {
    page.off('dialog', dialogHandler);
  }
}

// Função auxiliar para renovar o captcha de forma robusta
async function refreshCaptcha(frame) {
  // Tenta clicar no botão de refresh
  try {
    const refreshBtn = frame.locator('a[href="javascript:refreshCode();"]');
    if (await refreshBtn.count() === 1 && await refreshBtn.isVisible()) {
      await refreshBtn.click({ timeout: 5000 });
      return;
    }
  } catch (error) {
    // Se falhar, ignora e tenta o JavaScript
  }

  // Fallback: chama a função JavaScript diretamente
  try {
    await frame.evaluate(() => {
      if (typeof refreshCode === 'function') {
        refreshCode();
      } else {
        // Último recurso: força o recarregamento da imagem
        const img = document.getElementById('photo_imageE');
        if (img) {
          const base = img.src.split('?')[0];
          img.src = base + '?di=' + Math.random();
        }
      }
    });
  } catch (error) {
    // Se falhar também, espera um pouco
  }
}

async function readOtp(context, start) {
  for (const page of context.pages()) {
    if (!allowed(page.url())) continue;
    for (const frame of page.frames()) {
      if (!otpOrigin(frame.url())) continue;
      const exact = frame.locator('xpath=/html/body/div[2]/table/tbody/tr[4]/td/font/div/b');
      if (await exact.count() === 1 && await exact.isVisible().catch(() => false)) {
        const code = otpCode(await exact.innerText());
        if (code) return code;
      }
      // The actual result popup may differ from the template's absolute XPath.
      if (!await frame.getByText('OTP Temporary Password', { exact: true }).isVisible().catch(() => false)) continue;
      const candidates = frame.locator('b, strong, font[color="red"], [style*="color: red"], [style*="color:red"]');
      const codes = new Set();
      for (let i = 0; i < await candidates.count(); i++) {
        const item = candidates.nth(i);
        if (await item.isVisible()) {
          const code = otpCode(await item.innerText());
          if (code) codes.add(code);
        }
      }
      if (codes.size === 1) return [...codes][0];
    }
  }
  const input = start.locator('#OTPPASSWORD');
  if (allowed(start.url()) && await input.count() === 1) return otpCode(await input.inputValue());
  return null;
}

async function login(context, credentials, notify = console.log, timeout = 300000, options = {}) {
  let requestPage = null;
  let emptyEmployee = false;
  context.on('dialog', async dialog => {
    if (dialog.type() === 'alert' && dialog.page() === requestPage
      && requestPage && otpOrigin(requestPage.url()) && emptyEmployeeNotice(dialog.message())) {
      await dialog.dismiss().catch(() => {});
      emptyEmployee = true;
      return;
    }
    notify('Há um aviso do sistema na janela. Leia e feche manualmente para continuar.');
  });
  const start = await context.newPage();
  // Only the known empty-employee alert is dismissed for bounded recovery.
  notify('Abrindo SSO. Avisos e desafios devem ser tratados na janela do navegador.');
  await start.goto(ORIGINS.sso, { waitUntil: 'domcontentloaded', timeout: 30000 });
  await fill(await findControl(context, '#USER', 30000, 'sso.lge.com'), credentials.USERNAME_CREDENTIAL);
  await fill(await findControl(context, '#LDAPPASSWORD', 30000, 'sso.lge.com'), credentials.PASSWORD_CREDENTIAL);
  await (await findControl(context, '#OTP', 30000, 'sso.lge.com')).loc.click({ noWaitAfter: true });
  notify('Etapa OTP: aguardando campo de senha do SelfService (#pw).');
  const pw = await findControl(context, '#pw', 30000, 'otp');
  await fill(pw, credentials.PASSWORD_CREDENTIAL);
  notify('Etapa OTP: senha preenchida; enviando uma única vez.');
  await (await findControl(context, '#myButton', 30000, 'otp')).loc.click({ noWaitAfter: true });
  let otp;
  for (let attempt = 0; attempt < 2; attempt++) {
  emptyEmployee = false;
  notify('Etapa OTP: aguardando opção de senha temporária (.tempPw).');
  const temp = await findControl(context, '.tempPw', 30000, 'otp');
  await temp.loc.click({ noWaitAfter: true });
  notify('Etapa OTP: aguardando formulário de identificação (#bizidE / #pcodeE).');
  const employee = await findControl(context, '#bizidE', 30000, 'otp');
  requestPage = employee.page;
  if (requestPage === start || requestPage === temp.page) {
    throw new FlowError('Solicitação OTP não abriu em janela separada; recuperação automática suspensa.');
  }
  await fill(employee, credentials.EMPLOYEE_NUMBER);
  await fill(await findControl(context, '#pcodeE', 30000, 'otp'), credentials.PERSONAL_ID_CODE);
  await employee.loc.press('Tab');
  await employee.page.bringToFront();
  if (options.manualCaptcha) await fillCaptcha(employee.frame, notify, options.captchaReader || readCaptcha);
  else notify('Preencha o CAPTCHA e confirme o pedido na janela.');
  const result = await waitFor(async () => {
    if (emptyEmployee) return { retry: true };
    const code = await readOtp(context, start);
    return code ? { code } : null;
  }, timeout);
  if (result.retry) {
    if (attempt === 1) throw new FlowError('Aviso de matrícula vazia persistiu após reabrir o OTP. Tentativas interrompidas.');
    notify('Aviso de matrícula vazia: fechando somente a solicitação OTP e reabrindo uma vez.');
    await requestPage.close();
    requestPage = null;
    await temp.page.bringToFront();
    continue;
  }
  otp = result.code;
  break;
  }
  await start.bringToFront();
  notify('OTP capturado; preenchendo o campo e concluindo o login sem expor o código.');
  await fill(await findControl(context, '#USER', 30000, 'sso.lge.com'), credentials.USERNAME_CREDENTIAL);
  await fill(await findControl(context, '#LDAPPASSWORD', 30000, 'sso.lge.com'), credentials.PASSWORD_CREDENTIAL);
  await fill(await findControl(context, '#OTPPASSWORD', 30000, 'sso.lge.com'), otp);
  await (await findControl(context, '#loginSsobtn', 30000, 'sso.lge.com')).loc.click({ noWaitAfter: true });
  const portal = await waitForAuthenticatedPortal(context, 60000);
  await portal.bringToFront();

  // Fecha abas que não sejam o portal (OTP, SSO, etc.)
  for (const page of context.pages()) {
    if (page !== portal && page !== start) {
      try {
        await page.close();
      } catch {}
    }
  }

  notify('Login confirmado no portal. Nenhuma exportação iniciada.');
  return portal;
}

async function visibleItems(locator) {
  const items = [];
  for (let i = 0; i < await locator.count(); i++) {
    if (await locator.nth(i).isVisible().catch(() => false)) items.push(locator.nth(i));
  }
  return items;
}

function productionPlanPage(page) {
  if (!allowed(page.url())) return false;
  const url = new URL(page.url());
  return url.hostname === 'nfp.lge.com' && url.hash.split('?')[0] === '#/nfp/planning/production-plan-rf';
}

function reportAction(page, label, icon) {
  return page.locator('.q-gutter-xs button.say-ico-btn').filter({
    has: page.locator('span.block').filter({ hasText: new RegExp(`^\\s*${label}\\s*$`) }),
  }).filter({
    has: page.locator('i.material-icons').filter({ hasText: new RegExp(`^\\s*${icon}\\s*$`) }),
  });
}

async function openProductionPlan(context, nfp, notify = console.log, timeout = 30000) {
  await nfp.bringToFront();
  await nfp.waitForLoadState('networkidle').catch(() => {});
  await new Promise(r => setTimeout(r, 1000));
  if (!allowed(nfp.url()) || new URL(nfp.url()).hostname !== 'nfp.lge.com') throw new FlowError('Origem NFP não confirmada.');
  const analysis = await waitFor(async () => {
    const items = await visibleItems(nfp.getByText('Analysis', { exact: true }));
    if (items.length > 1) throw new FlowError('Menu Analysis ambíguo.');
    return items.length ? items : null;
  }, timeout).catch(error => {
    if (error instanceof WaitTimeout) {
      throw new FlowError('O NFP abriu, mas o menu Analysis não apareceu.');
    }
    throw error;
  });
  notify('Abrindo Analysis → Production Plan [R+F].');
  await analysis[0].hover();
  const rows = nfp.locator('.q-item[role="listitem"]').filter({ has: nfp.getByText('Production Plan [R+F]', { exact: true }) });
  if (!(await visibleItems(rows)).length) await analysis[0].click();
  const row = await waitFor(async () => {
    const items = await visibleItems(rows);
    if (items.length > 1) throw new FlowError('Item Production Plan ambíguo.');
    return items[0] || null;
  }, timeout);
  // botao.html: open_in_new button inside the specific Quasar list item.
  const buttons = await visibleItems(row.getByRole('button').filter({ has: nfp.locator('i').filter({ hasText: /^open_in_new$/ }) }));
  if (buttons.length !== 1) throw new FlowError('Botão de abertura do Production Plan ausente ou ambíguo.');
  const before = new Set(context.pages());
  await buttons[0].click({ noWaitAfter: true });
  const report = await waitFor(async () => {
    for (const page of context.pages()) {
      if (before.has(page) && page !== nfp) continue;
      if (!productionPlanPage(page)) continue;
      if (await page.getByText('Production Plan [R+F]', { exact: true }).first().isVisible().catch(() => false)
        && await reportAction(page, 'Search', 'refresh').isVisible().catch(() => false)) return page;
    }
    return null;
  }, timeout);
  await report.bringToFront();
  notify('Tela Production Plan [R+F] aberta.');
  return report;
}

async function plantControl(report) {
  const labelled = await visibleItems(report.getByLabel('Plant', { exact: true }).and(
    report.locator('select, input, [role="combobox"], button, .q-select')
  ));
  if (labelled.length === 1) return labelled[0];
  if (labelled.length > 1) throw new FlowError('Filtro Plant ambíguo.');

  // Some versions render Plant as plain text next to the dropdown.
  const controls = [];
  for (const label of await visibleItems(report.getByText('Plant', { exact: true }))) {
    const group = label.locator('xpath=ancestor::*[descendant::select or descendant::*[@role="combobox"] or descendant::*[contains(concat(" ", normalize-space(@class), " "), " q-select ")]][1]');
    const items = await visibleItems(group.locator('select, [role="combobox"], .q-select:not(:has([role="combobox"]))'));
    if (items.length === 1) controls.push(items[0]);
  }
  if (controls.length > 1) throw new FlowError('Filtro Plant ambíguo.');
  return controls[0] || null;
}

async function unlabelledPlantOptions(report, plantCode) {
  const matches = await visibleItems(report.getByText(plantCode, { exact: true }));
  const options = [];
  for (const match of matches) {
    const inPlantList = await match.evaluate(el => {
      if (el.closest('table, [role="grid"], [role="row"], [role="cell"], [role="gridcell"]')) return false;
      // Custom dropdowns may render plain sibling items instead of ARIA options.
      for (let item = el; item?.parentElement; item = item.parentElement) {
        if (!/^NW[A-Z0-9]+$/.test(item.innerText?.trim() || '')) return false;
        const codes = [...item.parentElement.children]
          .filter(sibling => sibling.getClientRects().length && getComputedStyle(sibling).visibility === 'visible')
          .map(sibling => sibling.innerText?.trim())
          .filter(text => /^NW[A-Z0-9]+$/.test(text || ''));
        if (new Set(codes).size >= 3) return true;
      }
      return false;
    });
    if (inPlantList) options.push(match);
  }
  return options;
}

async function exportProductionPlan(report, directory, plantCode, notify = console.log, timeout = 180000) {
  if (!/^NW\d+$/.test(plantCode)) throw new FlowError('Código de plant inválido.');
  if (!productionPlanPage(report)) throw new FlowError('Tela Production Plan [R+F] não confirmada.');
  const loading = report.getByText(/^Loading,\s*please wait(?:\.{1,3}|…)?$/i);
  const busy = async () => (await visibleItems(loading)).length > 0;
  const search = reportAction(report, 'Search', 'refresh');
  const downloadButton = reportAction(report, 'Download', 'download');
  if (await search.count() !== 1 || await downloadButton.count() !== 1) {
    throw new FlowError('Não encontrei um único botão Search e um único Download na barra do relatório.');
  }
  notify('Procurando o filtro Plant.');
  await waitFor(async () => !(await busy()), timeout);
  const plant = await waitFor(() => plantControl(report), 15000).catch(error => {
    if (error instanceof WaitTimeout) throw new FlowError('Não encontrei o controle do filtro Plant.');
    throw error;
  });
  const nativeSelect = await plant.evaluate(el => el.tagName === 'SELECT');
  if (nativeSelect) {
    await plant.selectOption({ label: plantCode });
  } else {
    const inputSelector = 'input.q-field__input[type="search"][role="combobox"]';
    const inputs = await visibleItems(plant.and(report.locator(inputSelector)).or(plant.locator(inputSelector)));
    if (inputs.length > 1) throw new FlowError('Campo de busca do filtro Plant ambíguo.');
    const input = inputs[0];
    const control = input || plant;
    await control.click();
    if (input && await input.isEditable()) {
      notify(`Filtrando a lista de plantas por ${plantCode}.`);
      await input.fill(plantCode);
    }
    const option = await waitFor(async () => {
      const menuId = await control.getAttribute('aria-controls') || await control.getAttribute('aria-owns');
      const linkedMenu = menuId?.trim().split(/\s+/).map(id => `[id=${JSON.stringify(id)}]`).join(', ');
      const menu = report.locator(linkedMenu || '.q-menu, .q-select__dialog, [role="listbox"]');
      const namedOptions = (linkedMenu ? menu : report).getByRole('option', { name: plantCode, exact: true });
      const namedItems = await visibleItems(namedOptions);
      const menuItems = namedItems.length
        ? namedItems
        : await visibleItems(menu.getByText(plantCode, { exact: true }));
      const items = menuItems.length || linkedMenu ? menuItems : await unlabelledPlantOptions(report, plantCode);
      if (items.length > 1) throw new FlowError(`Opção ${plantCode} ambígua.`);
      return items[0] || null;
    }, 15000).catch(error => {
      if (error instanceof WaitTimeout) throw new FlowError(`Abri o filtro Plant, mas não encontrei a opção ${plantCode}.`);
      throw error;
    });
    await option.click();
    if (input) {
      await waitFor(async () => await input.getAttribute('aria-expanded') !== 'true', 15000).catch(error => {
        if (error instanceof WaitTimeout) throw new FlowError(`A lista de plantas não fechou após clicar em ${plantCode}.`);
        throw error;
      });
    }
  }

  notify(`Opção ${plantCode} escolhida. Confirmando o valor no campo Plant.`);
  await waitFor(() => plant.evaluate((el, code) => {
    if (el.tagName === 'SELECT') return el.selectedOptions[0]?.textContent.trim() === code;
    const field = el.matches('input') ? el : el.querySelector('input');
    if (field?.value.trim() === code || el.innerText.trim() === code) return true;
    const select = el.closest('.q-select') || el.closest('.q-field');
    const native = select?.querySelector('.q-field__native');
    if (native?.innerText.trim() === code) return true;
    return Array.from(native?.querySelectorAll('span') || []).some(span =>
      span.getClientRects().length > 0
      && getComputedStyle(span).visibility === 'visible'
      && span.innerText.trim() === code
    );
  }, plantCode), 15000).catch(error => {
    if (error instanceof WaitTimeout) throw new FlowError(`O campo Plant não confirmou ${plantCode}. A busca não foi iniciada.`);
    throw error;
  });
  notify(`Plant ${plantCode} confirmada. Aguardando o botão Search ficar disponível.`);
  await waitFor(async () => !(await busy()) && await search.isVisible() && await search.isEnabled(), timeout).catch(error => {
    if (error instanceof WaitTimeout) throw new FlowError(`O botão Search não ficou disponível para a consulta da ${plantCode}.`);
    throw error;
  });
  const downloadWasEnabled = await downloadButton.isEnabled();
  try {
    await search.click();
  } catch (error) {
    if (error.name === 'TimeoutError') throw new FlowError('O navegador não conseguiu clicar em Search.');
    throw error;
  }
  notify(`Clique em Search concluído. Aguardando os resultados da ${plantCode}.`);
  try {
    // An enabled Download can belong to the previous search. Require a new loading cycle.
    await waitFor(async () => await busy() || (downloadWasEnabled && !(await downloadButton.isEnabled()))
      || (!downloadWasEnabled && await downloadButton.isEnabled()), timeout);
    await waitFor(async () => !(await busy()) && await search.isEnabled() && await downloadButton.isEnabled(), timeout);
  } catch (error) {
    if (error instanceof WaitTimeout) throw new FlowError(`Não foi possível confirmar a conclusão da busca da ${plantCode}.`);
    throw error;
  }
  if (!productionPlanPage(report)) throw new FlowError('A tela do relatório mudou durante a consulta.');
  notify(`Busca ${plantCode} concluída. Clicando em Download.`);
  const [download] = await Promise.all([
    report.waitForEvent('download', { timeout }),
    downloadButton.click(),
  ]);
  if (!/\.xlsx$/i.test(download.suggestedFilename())) throw new FlowError('O NFP não retornou um arquivo XLSX.');
  fs.mkdirSync(directory, { recursive: true, mode: 0o700 });
  const runDirectory = fs.mkdtempSync(path.join(directory, `${plantCode}-`));
  const file = path.join(runDirectory, `Production_Plan_${plantCode}.xlsx`);
  try {
    await download.saveAs(file);
    if (!fs.statSync(file).size) throw new FlowError('A planilha baixada está vazia.');
  } catch (error) {
    fs.rmSync(runDirectory, { recursive: true, force: true });
    throw error;
  }
  notify(`Planilha ${plantCode} salva em ${file}`);
  return file;
}

function loginReporter(directory) {
  const file = path.join(directory, `diagnostic-login-${require('node:crypto').randomUUID()}.jsonl`);
  let attempt = 1;
  let writable = true;
  function record(event) {
    if (!writable) return;
    try {
      const line = JSON.stringify({ time: new Date().toISOString(), attempt, event });
      fs.appendFileSync(file, line + '\n', { mode: 0o600 });
    } catch {
      writable = false;
      console.warn('Registro local indisponível.');
    }
  }
  record('login_iniciado');
  if (writable) console.log('Registro local da execução:', file);
  return message => {
    console.log(message);
    if (message.startsWith('OCR inconclusivo ou indisponível.')) record('intervencao_manual');
    if (message.startsWith('Aviso de matrícula vazia:')) {
      record('solicitacao_reaberta_por_matricula');
      attempt++;
    }
    if (message.startsWith('Login confirmado no portal.')) record('login_confirmado');
  };
}

async function main(args = process.argv.slice(2)) {
  process.umask(0o077);

  // Flags de login (agora com nome claro)
  const loginMode = ['--login', '--captcha-auto'].includes(args[0]);

  // Captcha sempre resolvido pelo OCR local, tendo igualmente ao GERP.
  const autoCaptcha = true;

  // Extrai o número da plant de argumentos como --nw1, --nwm1, --nwm10, etc.
  const plantNumber = /^--nwm?(\d+)$/.exec(args[1] || '')?.[1];
  const allPlants = args[1] === '--todas';
  const plantCode = plantNumber ? `NW${plantNumber}` : 'NW1';

  // Validação de argumentos
  const validLoginArgs = loginMode && (
    args.length === 1 ||
    (args.length === 2 && (allPlants || plantNumber || ['--navigation-only', '--export-nw1'].includes(args[1])))
  );
  const validCheckArgs = args.length === 1 && ['--check', '--smoke-browser'].includes(args[0]);

  if (!validLoginArgs && !validCheckArgs) {
    console.log('Uso: node RPA/NFP/linux.cjs --check | --smoke-browser | (--login | --captcha-auto) [--todas | --nwm<número> | --navigation-only]');
    return;
  }

  const { exportRound, batchPython } = require('./export.cjs');
  const python = allPlants ? await batchPython() : null;
  const exportPlant = loginMode && args[1] !== '--navigation-only';

  if (args[0] === '--check') {
    loadCredentials();
    console.log('Credenciais obrigatórias presentes (valores não exibidos).');
    console.log('Linux: Playwright disponível; Chromium do Playwright será usado sem ChromeDriver.');
    console.log(fs.existsSync(path.join(__dirname, '..', '.venv', 'bin', 'python')) ? 'Ambiente OCR local presente.' : 'Ambiente OCR ausente; a leitura automática exigirá instalação.');
    return;
  }

  const credentials = args[0].startsWith('--login') || args[0] === '--captcha-auto' ? loadCredentials() : null;
  const executablePath = process.env.E2E_BROWSER_EXECUTABLE_PATH || undefined;
  const headless =
    args[0] === '--smoke-browser' ||
    process.env.NFP_RPA_HEADLESS === 'true' ||
    (process.platform === 'linux' && !process.env.DISPLAY);
  const browser = await chromium.launch({
    headless,
    ...(executablePath ? { executablePath } : {}),
    ...(headless && process.platform === 'linux'
      ? { args: ['--no-sandbox', '--disable-dev-shm-usage'] }
      : {}),
  });
  const context = await browser.newContext({ viewport: null, acceptDownloads: exportPlant });
  context.setDefaultTimeout(15000);
  const close = () => { browser.close().catch(() => {}); };
  process.once('SIGINT', close);
  process.once('SIGTERM', close);

  try {
    if (args[0] === '--smoke-browser') {
      const page = await context.newPage();
      await page.setContent('<h1>Teste local Linux</h1>');
      if (await page.locator('h1').innerText() !== 'Teste local Linux') throw new FlowError('Smoke falhou.');
      console.log('Chromium/Playwright funcionais no Linux; sem acesso à rede corporativa.');
    } else {
      const portal = await login(context, credentials, loginReporter(__dirname), 300000, { manualCaptcha: autoCaptcha });
      const nfp = await openNfp(context, portal);
      const report = await openProductionPlan(context, nfp);
      if (allPlants) {
        await exportRound(report, path.join(__dirname, 'downloads'), python);
      } else if (exportPlant) {
        console.log(`Iniciando o teste de exportação da plant ${plantCode}.`);
        await exportProductionPlan(report, path.join(__dirname, 'downloads'), plantCode);
      }
      console.log('Janela mantida aberta para conferência. Feche o navegador ou use Ctrl+C para encerrar.');
      if (browser.isConnected()) await new Promise(resolve => browser.once('disconnected', resolve));
    }
  } catch (error) {
    if ((args[0].startsWith('--login') || args[0] === '--captcha-auto') && browser.isConnected()) {
      try {
        const diagnostic = await diagnose(context);
        const file = path.join(__dirname, 'diagnostic.json');
        fs.writeFileSync(file, JSON.stringify(diagnostic, null, 2), { mode: 0o600 });
        fs.chmodSync(file, 0o600);
        console.log('Diagnóstico sem valores salvo em RPA/NFP/diagnostic.json.');
      } catch { console.log('Não foi possível coletar o diagnóstico local.'); }
      console.log(error instanceof FlowError ? error.message : 'A etapa foi interrompida; confira a janela e o diagnóstico local.');
      console.log('Janela preservada para inspeção. Nenhum login será repetido. Feche o navegador ou use Ctrl+C para encerrar.');
      if (browser.isConnected()) await new Promise(resolve => browser.once('disconnected', resolve));
    }
    throw error;
  } finally {
    for (const key of Object.keys(credentials || {})) credentials[key] = '';
    await browser.close();
    process.removeListener('SIGINT', close);
    process.removeListener('SIGTERM', close);
  }
}

module.exports = { allowed, portalReady, loadCredentials, login, openNfp, main, FlowError, diagnose, emptyEmployeeNotice, otpCode, readOtp, fillCaptcha, mySystemControl, openProductionPlan, productionPlanPage, exportProductionPlan };
if (require.main === module) main().catch(error => {
  console.error('ERRO REAL:', error); // <-- Adicione esta linha
  console.error(error instanceof FlowError ? error.message : 'Execução interrompida. Verifique a etapa e a janela; detalhes sensíveis não foram registrados.');
  process.exitCode = 1;
});