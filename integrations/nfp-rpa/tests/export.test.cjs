'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { chromium } = require('../../../web/node_modules/playwright');
const { exportProductionPlan, listPlantCodes } = require('../src/production-plan.cjs');
const launchOpts = { headless: true, ...(process.env.E2E_BROWSER_EXECUTABLE_PATH ? { executablePath: process.env.E2E_BROWSER_EXECUTABLE_PATH } : {}) };

test('NW4 só é exportada depois de uma busca confirmada', { timeout: 15000 }, async () => {
  const browser = await chromium.launch(launchOpts);
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), 'nfp-export-'));
  try {
    const context = await browser.newContext({ acceptDownloads: true });
    await context.route('**/*', route => route.fulfill({
      contentType: 'text/html',
      body: `
        <div><span>Plant</span><div class="q-field__native">
          <input class="q-field__input" type="search" role="combobox" id="plant" value="NW1" aria-expanded="false" aria-controls="plant-options">
        </div></div>
        <div id="plant-options" hidden>
          <div id="nw4-option" hidden><span>NW4</span></div>
          <div><span>NW40</span></div>
        </div>
        <input id="date" value="2026-11-01">
        <button onclick="window.wrongButton=true">Search</button>
        <div class="q-gutter-xs">
          <button id="download" class="q-btn say-ico-btn" type="button"><span class="q-btn__content"><i class="material-icons" aria-hidden="true">download</i><span class="block">Download</span></span></button>
          <button id="search" class="q-btn say-ico-btn" type="button" disabled><span class="q-btn__content"><i class="material-icons" aria-hidden="true">refresh</i><span class="block">Search</span></span></button>
        </div>
        <p id="loading" hidden>Loading, please wait...</p>
        <table><tr><td>NW4</td><td>Previous results</td></tr></table>
        <script>
          window.clicks = 0;
          window.finished = false;
          const menu = document.getElementById('plant-options');
          const option = document.getElementById('nw4-option');
          plant.onclick = () => {
            menu.hidden = false;
            plant.setAttribute('aria-expanded', 'true');
            option.hidden = true;
          };
          plant.oninput = () => { option.hidden = plant.value !== 'NW4'; };
          option.onclick = () => {
            menu.hidden = true;
            plant.setAttribute('aria-expanded', 'false');
            plant.value = 'NW4';
            window.selectedPlant = 'NW4';
            document.getElementById('search').disabled = false;
          };
          download.onclick = () => {
            window.clicks++;
            const link = document.createElement('a');
            link.href = 'data:application/octet-stream,' + (window.finished ? 'new-results' : 'stale-results');
            link.download = 'Production_Plan_NW4.xlsx';
            link.click();
          };
        </script>`,
    }));
    const report = await context.newPage();
    await report.goto('http://nfp.lge.com/#/nfp/planning/production-plan-rf');
    await assert.rejects(exportProductionPlan(report, directory, 'NW4', () => {}, 700), /conclusão da busca da NW4/);
    assert.equal(await report.evaluate(() => window.clicks), 0);
    await report.evaluate(() => {
      document.getElementById('search').onclick = () => {
        const loading = document.getElementById('loading');
        loading.hidden = false;
        setTimeout(() => {
          window.finished = window.selectedPlant === 'NW4'
            && document.getElementById('date').value === '2026-11-01';
          loading.hidden = true;
        }, 500);
      };
    });
    const file = await exportProductionPlan(report, directory, 'NW4', () => {}, 3000);
    assert.equal(path.basename(file), 'Production_Plan_NW4.xlsx');
    assert.equal(fs.readFileSync(file, 'utf8'), 'new-results');
    assert.equal(await report.evaluate(() => window.clicks), 1);
    assert.equal(await report.evaluate(() => Boolean(window.wrongButton)), false);
  } finally {
    await browser.close();
    fs.rmSync(directory, { recursive: true, force: true });
  }
});

test('descobre as plantas do menu Quasar sem vínculo válido no campo Plant', { timeout: 15000 }, async () => {
  const browser = await chromium.launch(launchOpts);
  try {
    const context = await browser.newContext();
    const report = await context.newPage();
    await context.route('**/*', route => route.fulfill({ contentType: 'text/html', body: '' }));
    await report.goto('https://nfp.lge.com/#/nfp/planning/production-plan-rf');

    for (const link of ['', 'aria-controls="menu-antigo"']) {
      await report.setContent(`
        <input aria-label="Plant" role="combobox" type="text" ${link} value="NW4"
          onclick="document.getElementById('lista').hidden = false"
          onkeydown="if (event.key === 'Escape') document.getElementById('lista').hidden = true">
        <div id="menu-antigo" hidden><span>NW0</span></div>
        <div id="lista" class="q-menu" hidden>
          <div role="listbox"><div role="option">NW4</div><div role="option">NWA</div></div>
        </div>
        <table><tr><td>NW9</td></tr></table>
      `);
      assert.deepEqual(await listPlantCodes(report), ['NW4', 'NWA']);
      assert.equal(await report.locator('#lista').isVisible(), false);
    }

    await report.setContent(`
      <select aria-label="Plant">
        <option disabled>NW0</option><option>NW4</option><option>NWA</option><option>All</option>
      </select>
    `);
    assert.deepEqual(await listPlantCodes(report), ['NW4', 'NWA']);
  } finally { await browser.close(); }
});

test('recupera a lista de Plant quando limpar o campo fecha o menu e a lista exige busca', { timeout: 25000 }, async () => {
  const browser = await chromium.launch(launchOpts);
  try {
    const context = await browser.newContext();
    await context.route('**/*', route => route.fulfill({ contentType: 'text/html', body: `
      <input id="plant" aria-label="Plant" class="q-field__input" aria-expanded="false" value="NW1">
      <div id="plants" role="listbox" hidden></div>
      <table><tr><td>NW9</td></tr></table>
      <script>
        function toggle(open) {
          plants.hidden = !open;
          plant.setAttribute('aria-expanded', String(open));
        }
        function render() {
          const options = plant.value === 'N' ? ['NW1', 'NW4', 'NWX'] : [];
          plants.replaceChildren(...options.map(code => {
            const option = document.createElement('div');
            option.textContent = code;
            return option;
          }));
        }
        plant.onclick = () => toggle(true);
        plant.oninput = () => { toggle(false); render(); };
        plant.onkeydown = event => {
          if (event.key === 'ArrowDown') toggle(true);
          if (event.key === 'Escape') { toggle(false); plant.value = 'NW1'; }
        };
      </script>` }));
    const report = await context.newPage();
    await report.goto('https://nfp.lge.com/#/nfp/planning/production-plan-rf');
    assert.deepEqual(await listPlantCodes(report), ['NW1', 'NW4', 'NWX']);
    assert.equal(await report.locator('#plants').isVisible(), false);
    assert.equal(await report.getByLabel('Plant').inputValue(), 'NW1');
  } finally { await browser.close(); }
});

test('demo local: autenticação fictícia, download e consolidação', { timeout: 25000 }, async () => {
  const { execFileSync } = require('node:child_process');
  const { exportRound, batchPython } = require('../src/export.cjs');
  const python = await batchPython();
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), 'nfp-round-'));
  const browser = await chromium.launch(launchOpts);
  try {
    execFileSync(python, ['-c', `
from pathlib import Path
from openpyxl import Workbook
for plant in ('NW1', 'NWA', 'NW5'):
    book = Workbook()
    sheet = book.active
    sheet.title = 'Production_Plan_R+F'
    if plant == 'NWA':
        sheet.append(['Plant', 'Target ID', 'Line', '11/01', 'Mix Rate'])
        sheet.append([plant, 'example', 'line-1', 2, 85])
        sheet.append(['NW1', 'shared', 'line-2', 10, 90])
        sheet.append([' ', None, None, '=SUMIFS(D:D,B:B,"",C:C,"<> ")', None])
    else:
        sheet.append(['Plant', 'Target ID', '11/01'])
        sheet.append([plant, 'example', 2])
        sheet.append(['NW1', 'shared', 10])
    book.save(Path.cwd() / (plant + '.xlsx'))
`], { cwd: directory });
    const page = await browser.newPage({ acceptDownloads: true, serviceWorkers: 'block' });
    const demoOrigin = 'https://demo.invalid';
    const reportUrl = 'https://nfp.lge.com/#/nfp/planning/production-plan-rf';
    let challengeAccepted = false;
    let sessionStarted = false;
    await page.context().route('**/*', route => {
      const url = new URL(route.request().url());
      const html = body => route.fulfill({ contentType: 'text/html; charset=utf-8', body });
      if (url.origin === demoOrigin) {
        const submitted = new URLSearchParams(route.request().postData() || '');
        if (url.pathname === '/') return html(`
          <h1>Simulador local</h1>
          <svg role="img" aria-label="Cartão de teste" width="150" height="50">
            <text x="12" y="33" font-size="24">DEMO</text>
          </svg>
          <form method="post" action="/desafio">
            <label>Texto do cartão <input name="answer"></label><button>Conferir</button>
          </form>`);
        if (url.pathname === '/desafio' && submitted.get('answer') === 'DEMO') {
          challengeAccepted = true;
          return html(`<p>Código de treinamento: TESTE-42</p>
            <form method="post" action="/sessao">
              <label>Código fictício <input name="code"></label><button>Entrar</button>
            </form>`);
        }
        if (url.pathname === '/sessao' && challengeAccepted && submitted.get('code') === 'TESTE-42') {
          sessionStarted = true;
          return html(`<a href="${reportUrl}">Abrir relatório simulado</a>`);
        }
        return route.fulfill({ status: 403, body: 'Etapa inválida' });
      }
      if (url.origin !== new URL(reportUrl).origin) return route.abort();
      if (!sessionStarted) return route.fulfill({ status: 403, body: 'Sessão fictícia necessária' });
      if (/^\/(NW1|NWA|NW5)\.xlsx$/.test(url.pathname)) {
        return route.fulfill({ path: path.join(directory, path.basename(url.pathname)),
          headers: { 'content-disposition': 'attachment; filename="report.xlsx"' } });
      }
      return route.fulfill({ contentType: 'text/html', body: `
        <div><span>Plant</span><input id="plant" type="search" class="q-field__input" role="combobox" aria-expanded="false" aria-controls="plants" value="NW1"></div>
        <div id="plants" style="overflow-y:auto;height:22px" hidden></div>
        <div class="q-gutter-xs">
          <button id="search" class="say-ico-btn"><i class="material-icons">refresh</i><span class="block">Search</span></button>
          <button id="download" class="say-ico-btn"><i class="material-icons">download</i><span class="block">Download</span></button>
        </div>
        <div id="loading" hidden>Loading, please wait...</div>
        <script>
          const codes = ['NW1', 'NWA', 'NW5'];
          let selected, searched;
          function toggle(open) {
            plants.hidden = !open;
            plant.setAttribute('aria-expanded', String(open));
          }
          function render(query) {
            plants.replaceChildren(...codes.filter(code => code.startsWith(query)).map(code => {
              const option = document.createElement('div');
              option.setAttribute('role', 'option');
              option.style.height = '22px';
              option.textContent = code;
              option.onclick = () => { selected = plant.value = code; toggle(false); };
              return option;
            }));
          }
          plant.onclick = () => { toggle(true); render(plant.value); };
          plant.oninput = () => { toggle(false); render(plant.value); };
          plant.onkeydown = event => {
            if (event.key === 'ArrowDown') toggle(true);
            if (event.key === 'Escape') toggle(false);
          };
          search.onclick = () => {
            searched = selected;
            loading.hidden = false;
            setTimeout(() => { loading.hidden = true; }, 400);
          };
          download.onclick = () => {
            const link = document.createElement('a');
            link.href = '/' + searched + '.xlsx';
            link.click();
          };
        </script>` });
    });
    assert.equal((await page.goto(reportUrl)).status(), 403);
    await page.goto(demoOrigin);
    await page.getByRole('img', { name: 'Cartão de teste' }).waitFor();
    await page.getByLabel('Texto do cartão').fill('DEMO');
    await page.getByRole('button', { name: 'Conferir' }).click();
    await page.getByLabel('Código fictício').fill('TESTE-42');
    await page.getByRole('button', { name: 'Entrar' }).click();
    await page.getByRole('link', { name: 'Abrir relatório simulado' }).click();
    const output = await exportRound(page, directory, python, () => {});
    const merged = JSON.parse(fs.readFileSync(output, 'utf8'));
    assert.equal(merged.schema_version, 'nfp-rpa@1.0.0');
    assert.deepEqual(merged.sources.map(source => source.requested_plant), ['NW1', 'NWA', 'NW5']);
    assert.equal(merged.record_count, 4);
    assert.equal(merged.records.find(record => record.target_id === 'shared').additional_sources.length, 2);
    if (process.env.NFP_DEMO_JSON) {
      fs.copyFileSync(output, process.env.NFP_DEMO_JSON, fs.constants.COPYFILE_EXCL);
    }
  } finally {
    await browser.close();
    fs.rmSync(directory, { recursive: true, force: true });
  }
});
