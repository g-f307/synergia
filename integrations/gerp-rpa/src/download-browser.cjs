'use strict';

const fs = require('node:fs/promises');
const path = require('node:path');
const { chromium } = require('../../../web/node_modules/playwright');

async function main() {
  const url = new URL(process.argv[2]);
  if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password) {
    throw new Error('URL de exportação inválida.');
  }
  const directory = process.env.GERP_RPA_DOWNLOADS;
  if (!directory || !path.isAbsolute(directory)) throw new Error('Downloads do GERP não configurados.');
  process.umask(0o077);
  const stage = await fs.mkdtemp(path.join(directory, '.gerp-download-'));
  let browser;
  try {
    browser = await chromium.launch({ headless: true });
    const page = await browser.newPage({ acceptDownloads: true });
    const [download] = await Promise.all([
      page.waitForEvent('download', { timeout: 65000 }),
      page.goto(url.href, { waitUntil: 'commit', timeout: 60000 }).catch(error => {
        if (!/net::ERR_ABORTED|Download is starting/.test(error.message)) throw error;
      }),
    ]);
    const name = download.suggestedFilename();
    const match = /^(fnd_gfm_\d+)(?: \(\d+\))?(\.tsv)$/i.exec(name);
    if (!match) throw new Error('O GERP entregou um tipo de arquivo inesperado.');
    const temporary = path.join(stage, 'export.tsv');
    await download.saveAs(temporary);
    for (let copy = 0; copy < 9999; copy++) {
      const target = path.join(directory, match[1] + (copy ? ` (${copy})` : '') + match[2]);
      try {
        await fs.link(temporary, target);
        return;
      } catch (error) {
        if (error.code !== 'EEXIST') throw error;
      }
    }
    throw new Error('Não foi possível reservar o nome do TSV.');
  } finally {
    try {
      await browser?.close();
    } finally {
      await fs.rm(stage, { recursive: true, force: true });
    }
  }
}

main().catch(() => {
  console.error('O navegador de exportação do GERP não conseguiu gravar o TSV.');
  process.exitCode = 1;
});
