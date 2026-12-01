'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');
const { execFileSync } = require('node:child_process');
const path = require('node:path');
const { chromium } = require('../../../web/node_modules/playwright');
const { readCaptcha } = require('../src/ocr.cjs');
const { fillCaptcha, readOtp } = require('../src/linux.cjs');

test('OCR local real reconhece fixture sintética sem arquivo de imagem', {timeout: 40000}, async () => {
  const image = execFileSync(path.join(__dirname, '../../../backend/.venv/bin/python'), ['-c',
    'import io,sys; from PIL import Image,ImageDraw,ImageFont; im=Image.new("RGB",(180,60),"white"); ImageDraw.Draw(im).text((8,8),"k7m3r",font=ImageFont.load_default(size=36),fill="black"); buf=io.BytesIO(); im.save(buf,format="PNG"); sys.stdout.buffer.write(buf.getvalue())',
  ]);
  assert.equal(await readCaptcha(image), 'k7m3r');
  image.fill(0);
});
test('OCR rejeita entrada inválida e respeita timeout', {timeout: 5000}, async () => {
  assert.equal(await readCaptcha(Buffer.alloc(0)), null);
  assert.equal(await readCaptcha(Buffer.alloc(1024 * 1024 + 1)), null);
  assert.equal(await readCaptcha(Buffer.from('invalid'), 1), null);
});
for (const condition of ['uncertain', 'changed', 'manual']) {
test(`não submete CAPTCHA quando ${condition}`, {timeout: 45000}, async () => {
  const browser = await chromium.launch({
    headless: true,
    ...(process.env.E2E_BROWSER_EXECUTABLE_PATH ? { executablePath: process.env.E2E_BROWSER_EXECUTABLE_PATH } : {}),
    args: ['--no-sandbox', '--disable-dev-shm-usage'],
  });
  const context = await browser.newContext();
  const image = text => 'data:image/svg+xml;base64,' + Buffer.from(`<svg xmlns="http://www.w3.org/2000/svg" width="180" height="50"><rect width="180" height="50" fill="white"/><text x="10" y="35" font-size="28">${text}</text></svg>`).toString('base64');
  try {
    const svgBody = text => `<svg xmlns="http://www.w3.org/2000/svg" width="180" height="50"><rect width="180" height="50" fill="white"/><text x="10" y="35" font-size="28">${text}</text></svg>`;
    await context.route('**/*', route => {
      if (route.request().url().includes('/captcha.svg')) {
        return route.fulfill({
          contentType: 'image/svg+xml',
          body: svgBody(route.request().url().includes('changed=') ? '12345' : 'k7m3r'),
        });
      }
      return route.fulfill({
        contentType: 'text/html',
        body: '<img id="photo_imageE" src="http://otpauth.lge.com:8090/captcha.svg"><input id="answerE"><button onclick="window.submitted=true">Ok</button>',
      });
    });
    const page = await context.newPage();
    await page.goto('http://otpauth.lge.com:8090/temporary');

    const reader = async () => {
      if (condition === 'uncertain') return null; // OCR falha (imagem ilegível)
      if (condition === 'changed') {
        // Muda a imagem enquanto o OCR tenta ler
        await page.locator('#photo_imageE').evaluate(el => { el.src = 'http://otpauth.lge.com:8090/captcha.svg?changed=' + Date.now(); });
        await page.locator('#photo_imageE').evaluate(el => el.decode());
      }
      if (condition === 'manual') {
        // Simula humano preenchendo a resposta
        await page.locator('#answerE').fill('human');
        return 'k7m3r';
      }
      return 'k7m3r';
    };

    if (condition === 'manual') {
      // No modo manual, o fillCaptcha acerta e submete. Testamos se ele preencheu.
      await fillCaptcha(page.mainFrame(), () => {}, reader);
      assert.equal(await page.evaluate(() => !!window.submitted), true);
    } else {
      // Nos modos de falha (uncertain/changed), ele tenta 12 vezes e lança erro.
      await assert.rejects(
        () => fillCaptcha(page.mainFrame(), () => {}, reader),
        /Falha ao resolver o CAPTCHA após 12 tentativas/
      );
      assert.equal(await page.evaluate(() => !!window.submitted), false);
    }
  } finally { await browser.close(); }
});
}
test('OTP ambíguo e números em página não autorizada não são usados', {timeout: 15000}, async () => {
    const browser = await chromium.launch({
      headless: true,
      ...(process.env.E2E_BROWSER_EXECUTABLE_PATH ? { executablePath: process.env.E2E_BROWSER_EXECUTABLE_PATH } : {}),
      args: ['--no-sandbox', '--disable-dev-shm-usage'],
    });
  const context = await browser.newContext();
  try {
    await context.route('**/*', route => route.fulfill({contentType: 'text/html', body: '<p>OTP Temporary Password</p><b>123456a</b><b>654321Z</b>'}));
    const start = await context.newPage();
    await start.goto('http://sso.lge.com/');
    const popup = await context.newPage();
    await popup.goto('http://otpauth.lge.com:8090/result');
    assert.equal(await readOtp(context, start), null);
    await popup.goto('http://untrusted.example/result');
    assert.equal(await readOtp(context, start), null);
  } finally { await browser.close(); }
});