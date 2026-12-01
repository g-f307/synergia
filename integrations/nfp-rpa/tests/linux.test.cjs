'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { chromium } = require('../../../web/node_modules/playwright');
const { allowed, portalReady, loadCredentials, login, openNfp, diagnose, emptyEmployeeNotice, otpCode, fillCaptcha, readOtp } = require('../src/linux.cjs');

test('origens exatas, sem aceitar sufixos, portas ou esquemas inesperados', () => {
  assert.equal(allowed('http://sso.lge.com/'), true);
  assert.equal(allowed('https://otp.lge.com/'), true);
  assert.equal(allowed('http://otpauth.lge.com:8090/motp/OTPselfserviceLogin.jsp'), true);
  for (const url of ['http://otpauth.lge.com:8091/', 'http://otpauth.lge.com/', 'http://otpauth.lge.com.evil.test:8090/']) assert.equal(allowed(url), false);
  for (const url of ['http://sso.lge.com.evil.test', 'http://sso.lge.com:8080', 'file:///tmp/login', 'http://evil.test/?nfp.lge.com']) {
    assert.equal(allowed(url), false);
  }
});
test('portal exige origem e rota, rejeitando página intermediária', () => {
  for (const url of ['http://newep.lge.com/portal/main/portalMain.do']) {
    assert.equal(portalReady({url: () => url}), true);
  }
  for (const url of ['http://newep.lge.com/ssoAgentLogin.do', 'http://newep.lge.com/portal/login.jsp', 'http://evil.test/portal/main']) {
    assert.equal(portalReady({url: () => url}), false);
  }
});
test('credenciais preservam caracteres e ausência não expõe conteúdo', () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'nfp-unit-'));
  const file = path.join(dir, 'synthetic.env');
  try {
    fs.writeFileSync(file, 'USERNAME_CREDENTIAL=test\nPASSWORD_CREDENTIAL="synthetic#=x"\nEMPLOYEE_NUMBER=0001\nPERSONAL_ID_CODE=0002\n');
    assert.equal(loadCredentials(file).PASSWORD_CREDENTIAL, 'synthetic#=x');
    assert.equal(loadCredentials(file).EMPLOYEE_NUMBER, '0001');
    fs.writeFileSync(file, 'PASSWORD_CREDENTIAL=synthetic-private\n');
    assert.throws(() => loadCredentials(file), /^Error: Credenciais obrigatórias ausentes\.$/);
  } finally { fs.rmSync(dir, { recursive: true }); }
});
test('somente aviso de matrícula vazia permite reabertura', () => {
  for (const text of ['Employee number is empty', 'Employer number is blank', 'Please enter employee number', 'Matrícula vazia']) assert.equal(emptyEmployeeNotice(text), true);
  for (const text of ['Incorrect password', 'Invalid employee number', 'OTP is empty', 'OTP: 123456']) assert.equal(emptyEmployeeNotice(text), false);
});
test('OTP alfanumérico preserva caixa e rejeita mensagens', () => {
  assert.equal(otpCode(' 823741Z '), '823741Z');
  assert.equal(otpCode('123456'), '123456');
  for (const value of ['OTP Temporary Password', 'Error 123456', 'ABCDEF', '12', '12-34', '<b>123456</b>']) assert.equal(otpCode(value), null);
});
for (const [otpHost, emptyErrors, automated = false] of [['otp.lge.com', 0], ['otpauth.lge.com:8090', 0], ['otpauth.lge.com:8090', 1], ['otpauth.lge.com:8090', 2], ['otpauth.lge.com:8090', 0, true], ['otpauth.lge.com:8090', 1, true], ['otpauth.lge.com:8090', 2, true]]) {
test(`fluxo Linux: OTP ${otpHost}, erros de matrícula=${emptyErrors}, CAPTCHA automático=${automated}`, {timeout: 30000}, async () => {
  const browser = await chromium.launch({
    headless: true,
    ...(process.env.E2E_BROWSER_EXECUTABLE_PATH ? { executablePath: process.env.E2E_BROWSER_EXECUTABLE_PATH } : {}),
    args: ['--no-sandbox', '--disable-dev-shm-usage'],
  });
  const context = await browser.newContext();
  const messages = [];
  const notify = text => messages.push(text);
  const credentials = {
    USERNAME_CREDENTIAL: 'synthetic-user', PASSWORD_CREDENTIAL: 'synthetic-password',
    EMPLOYEE_NUMBER: '0001', PERSONAL_ID_CODE: '0002',
  };
  const visited = [];
  let requests = 0;
  await context.route('**/*', async route => {
    const url = new URL(route.request().url());
    visited.push(url.hostname + url.pathname);
    let html;
    if (url.hostname === 'sso.lge.com') html = `<input id="USER"><input id="LDAPPASSWORD" type="password"><input id="OTPPASSWORD"><button id="OTP" onclick="if(USER.value==='synthetic-user' && LDAPPASSWORD.value==='synthetic-password') window.open('http://otp.lge.com/')">OTP</button><button id="loginSsobtn" onclick="if(USER.value==='synthetic-user' && LDAPPASSWORD.value==='synthetic-password' && OTPPASSWORD.value==='123456') location.href='http://newep.lge.com/portal/main/portalMain.do'">Login</button>`;
    else if (url.hostname === 'otp.lge.com' && url.pathname === '/') html = `<input id="pw" type="password"><button id="myButton" onclick="if(pw.value==='synthetic-password') location.href='/self'">Login</button>`;
    else if (url.hostname === 'otp.lge.com' && url.pathname === '/self') html = `<button class="tempPw" onclick="window.open('/temporary')">Temporary</button>`;
    else if (url.hostname === 'otp.lge.com' && url.pathname === '/temporary') html = `<input id="bizidE"><input id="pcodeE"><button id="human-confirm" onclick="location.href='/code'">Synthetic human challenge</button>`;
    else if (url.hostname === 'otp.lge.com' && url.pathname === '/code') html = `<div></div><div><table><tbody><tr></tr><tr></tr><tr></tr><tr><td><font><div><b>123456</b></div></font></td></tr></tbody></table></div>`;
    else if (url.hostname === 'newep.lge.com') html = `<h2>My System</h2><a href="http://wrong.test/">N-FP (N-FP)</a><a target="_blank" href="http://nfp.lge.com/">N-FP (GERP)</a>`;
    else if (url.hostname === 'nfp.lge.com') html = '<nav>Analysis</nav>';
    if (url.host === otpHost && otpHost !== 'otp.lge.com') {
      const fixtures = {
        '/': `<input id="pw" type="password"><button id="myButton" onclick="if(pw.value==='synthetic-password') location.href='/self'">Login</button>`,
        '/self': `<button class="tempPw" onclick="window.open('/temporary')">Temporary</button>`,
        '/temporary': `<input id="bizidE"><input id="pcodeE"><button id="human-confirm" onclick="location.href='/code'">Synthetic human challenge</button>`,
        '/code': `<div></div><div><table><tbody><tr></tr><tr></tr><tr></tr><tr><td><font><div><b>123456</b></div></font></td></tr></tbody></table></div>`,
      };
      html = fixtures[url.pathname];
    }
    if (html && url.hostname === 'sso.lge.com') html = html.replace('http://otp.lge.com/', `http://${otpHost}/`);
    if (html) html = html.replaceAll('123456', '823741Z');
    if (automated && url.host === otpHost && url.pathname === '/temporary') {
      const svg = Buffer.from('<svg xmlns="http://www.w3.org/2000/svg" width="150" height="50"><rect width="150" height="50" fill="white"/><text x="10" y="35" font-size="28">Ab3dE</text></svg>').toString('base64');
      html = `<input id="bizidE"><input id="pcodeE"><img id="photo_imageE" src="data:image/svg+xml;base64,${svg}"><input id="answerE"><button id="human-confirm" onclick="if(answerE.value==='Ab3dE' && bizidE.value==='0001' && pcodeE.value==='0002') location.href='/code'">Ok</button>`;
    }
    if (automated && url.host === otpHost && url.pathname === '/code') html = '<p>OTP Temporary Password</p><font color="red"><b>823741Z</b></font>';
    if (url.host === otpHost && url.pathname === '/temporary') {
      requests++;
      if (requests <= emptyErrors) html = html.replace("location.href='/code'", "alert('Employee number is empty')");
    }
    if (!html) return route.abort();
    return route.fulfill({contentType: 'text/html', body: html});
  });
  try {
    let ocrCalls = 0;
    const pending = login(context, credentials, notify, 10000, {
      manualCaptcha: automated,
      captchaReader: async image => { assert.ok(Buffer.isBuffer(image) && image.length > 100); ocrCalls++; return 'Ab3dE'; },
    });
    // Attach rejection handler immediately while simulating the manual challenge.
    pending.catch(() => {});
    if (!automated) {
    let challenge;
    for (let i = 0; i < 100; i++) {
      challenge = context.pages().find(page => page.url().endsWith('/temporary'));
      if (challenge && await challenge.locator('#pcodeE').inputValue().catch(() => '') === '0002') break;
      await new Promise(resolve => setTimeout(resolve, 100));
    }
    assert.ok(challenge);
    assert.equal(await challenge.locator('#bizidE').inputValue(), '0001');
    const diagnostic = await diagnose(context);
    const serialized = JSON.stringify(diagnostic);
    for (const value of Object.values(credentials)) assert.equal(serialized.includes(value), false);
    assert.equal(serialized.includes('/temporary'), false);
    assert.ok(diagnostic.pages.some(p => p.frames.some(f => f.fields['#bizidE'].visible)));
    await challenge.locator('#human-confirm').click();
    if (emptyErrors) {
      const firstRequest = challenge;
      for (let i = 0; i < 100; i++) {
        challenge = context.pages().find(page => page !== firstRequest && page.url().endsWith('/temporary'));
        if (challenge && await challenge.locator('#pcodeE').inputValue().catch(() => '') === '0002') break;
        await new Promise(resolve => setTimeout(resolve, 100));
      }
      assert.ok(firstRequest.isClosed(), 'somente a solicitação anterior deve fechar');
      assert.ok(challenge);
      assert.equal(await challenge.locator('#bizidE').inputValue(), '0001');
      assert.ok(context.pages().some(page => page.url().includes('sso.lge.com')));
      assert.ok(context.pages().some(page => page.url().endsWith('/self')));
      await challenge.locator('#human-confirm').click();
      if (emptyErrors === 2) {
        await assert.rejects(pending, /persistiu após reabrir/);
        assert.equal(requests, 2);
        assert.equal(challenge.isClosed(), false);
        return;
      }
    }
    } else if (emptyErrors === 2) {
      await assert.rejects(pending, /persistiu após reabrir/);
      assert.equal(requests, 2);
      assert.equal(ocrCalls, 2);
      return;
    }
    const portal = await pending;
    if (automated) assert.equal(ocrCalls, emptyErrors ? 2 : 1);
    assert.equal(requests, emptyErrors ? 2 : 1);
    const nfp = await openNfp(context, portal, notify);
    assert.equal(new URL(nfp.url()).hostname, 'nfp.lge.com');
    assert.equal(visited.some(url => url.startsWith('wrong.test')), false);
    for (const value of [...Object.values(credentials), '823741Z', 'Ab3dE']) {
      assert.equal(messages.join('\n').includes(value), false);
    }
  } finally { await browser.close(); }
});
}
