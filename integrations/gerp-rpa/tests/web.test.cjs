'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');
const test = require('node:test');
const { chromium } = require('../../../web/node_modules/playwright');
const { downloadGerpJnlp } = require('../src/web.cjs');

const portalUrl = 'https://newep.lge.com/portal/main/portalMain.do';
const gerpUrl = 'https://gerp.lge.com:6010/index.jsp';
const jnlp = '<?xml version="1.0"?>\n<jnlp><application-desc /></jnlp>';

for (const scenario of ['nova aba com aviso', 'mesma aba sem aviso', 'NOTICE tardio', 'resposta HTML']) {
  test(`GERP pelo My System, ${scenario}`, async () => {
    const browser = await chromium.launch({ headless: true });
    let output;
    try {
      const lateNotice = scenario === 'NOTICE tardio';
      const popup = scenario === 'nova aba com aviso' || lateNotice;
      const expectedMap = scenario === 'mesma aba sem aviso' ? 'S' : 'B';
      const context = await browser.newContext({ acceptDownloads: true });
      const requests = [];
      await context.route('**/*', route => {
        const url = route.request().url();
        requests.push(url);
        if (url === portalUrl) return route.fulfill({ contentType: 'text/html', body: `
          <a href="#" class="btn_open" title="Unfold" onclick="this.hidden = true; controls.hidden = false">Unfold</a>
          <div id="controls" hidden>
            ${expectedMap === 'B' ? `<a href="#" class="btn_systemMap" onclick="systemMapFavoriteAppLink('B'); return false">My System</a>` : ''}
            <a href="#" onclick="systemMapFavoriteAppLink('S'); return false">My System compacto</a>
          </div>
          <a href="http://nfp.lge.com/">GERP (GERP)</a>
          <div id="systemMapLinkLayer" hidden>
            <a href="http://nfp.lge.com/">N-FP (GERP)</a>
            <a href="${gerpUrl}" ${popup ? 'target="_blank"' : ''}>GERP (GERP)</a>
          </div>
          <script>
            function systemMapFavoriteAppLink(mode) {
              if (mode === '${expectedMap}') document.querySelector('#systemMapLinkLayer').hidden = false;
              else location.href = '/wrong-map';
            }
          </script>` });
        if (url === gerpUrl && popup) return route.fulfill({ contentType: 'text/html', body: '<iframe src="/favorites"></iframe>' });
        if (url === gerpUrl || url.endsWith('/favorites')) return route.fulfill({ contentType: 'text/html', body: `
          ${popup ? `<div id="notice" class="dhtmlx_window_active" ${lateNotice ? 'hidden style="position:fixed;inset:0;z-index:10;background:white"' : ''}>
            <div class="dhtmlx_wins_title">NOTICE</div>
            <div class="dhtmlx_wins_btns_button" title="Close" onclick="this.parentElement.remove(); menu.hidden = false">×</div>
          </div>` : ''}
          ${lateNotice ? `<style>
            @keyframes move { from { transform: translateX(0px) } to { transform: translateX(60px) } }
            ul { animation: move 650ms linear; }
          </style><script>setTimeout(() => document.getElementById('notice').hidden = false, 280);</script>` : ''}
          <table id="menu" ${popup && !lateNotice ? 'hidden' : ''}>
            <tr><td><a href="/wrong"><img src="/images/btn_go2.png"></a></td><td>Other Inquiry</td></tr>
            <tr>
              <td>
                <a id="go" href="/start" hidden><img src="/images/btn_go2.png"></a>
                <ul title="Inquiry S/N" onclick="setTimeout(() => go.hidden = false, 250)">Inquiry S/N&nbsp;&nbsp;(SP OWM SCREEN USER(AZ))</ul>
              </td>
            </tr>
          </table>` });
        if (url.endsWith('/start')) return route.fulfill({
          headers: { 'content-disposition': `attachment; filename="${popup ? 'frmservlet' : 'frmservlet.jnlp'}"` },
          contentType: 'application/octet-stream',
          body: scenario === 'resposta HTML' ? '<html>Login required</html>' : jnlp,
        });
        return route.fulfill({ status: 404 });
      });

      const portal = await context.newPage();
      await portal.goto(portalUrl);
      const run = downloadGerpJnlp(context, portal, { timeout: 5000, notify() {} });
      if (scenario === 'resposta HTML') {
        await assert.rejects(run, /cabeçalho esperado de um JNLP/);
      } else {
        output = await run;
        assert.match(output, /^\/tmp\/synergia-gerp-[^/]+\/frmservlet\.jnlp$/);
        assert.equal(await fs.readFile(output, 'utf8'), jnlp);
        assert.equal((await fs.stat(output)).mode & 0o777, 0o600);
        assert.equal((await fs.stat(path.dirname(output))).mode & 0o777, 0o700);
      }
      assert.equal(requests.filter(url => url.endsWith('/start')).length, 1);
      assert.ok(!requests.some(url => url.includes('nfp.lge.com') || url.endsWith('/wrong') || url.endsWith('/wrong-map')));
    } finally {
      await browser.close();
      if (output) await fs.rm(path.dirname(output), { recursive: true });
    }
  });
}
