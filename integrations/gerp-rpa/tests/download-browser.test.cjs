'use strict';

const assert = require('node:assert/strict');
const { execFile } = require('node:child_process');
const fs = require('node:fs/promises');
const http = require('node:http');
const os = require('node:os');
const path = require('node:path');
const test = require('node:test');
const { promisify } = require('node:util');

test('Chromium baixa dois TSVs consecutivos sem sobrescrever o primeiro', { timeout: 20000 }, async () => {
  const directory = await fs.mkdtemp(path.join(os.tmpdir(), 'gerp-download-test-'));
  const server = http.createServer((request, response) => {
    response.setHeader('Content-Disposition', 'attachment; filename=fnd_gfm_42.tsv');
    response.end('Hold Group Code\tStatus\n' + request.url + '\tHold\n');
  });
  try {
    await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
    const script = path.resolve(__dirname, '../src/download-browser.cjs');
    const env = { ...process.env, GERP_RPA_DOWNLOADS: directory };
    for (const id of ['first', 'second']) {
      await promisify(execFile)(process.execPath, [script, `http://127.0.0.1:${server.address().port}/${id}`], { env });
    }
    assert.deepEqual((await fs.readdir(directory)).sort(), ['fnd_gfm_42 (1).tsv', 'fnd_gfm_42.tsv']);
    assert.match(await fs.readFile(path.join(directory, 'fnd_gfm_42.tsv'), 'utf8'), /first/);
    assert.match(await fs.readFile(path.join(directory, 'fnd_gfm_42 (1).tsv'), 'utf8'), /second/);
  } finally {
    server.close();
    await fs.rm(directory, { recursive: true, force: true });
  }
});
