'use strict';
const { spawn } = require('node:child_process');
const path = require('node:path');

function readCaptcha(image, timeout = 30000) {
  if (!Buffer.isBuffer(image) || image.length === 0 || image.length > 1024 * 1024) {
    return Promise.resolve(null);
  }
  return new Promise(resolve => {
    const child = spawn(path.join(__dirname, '../../../backend/.venv/bin/python'), [path.join(__dirname, 'ocr.py')], {
      stdio: ['pipe', 'pipe', 'ignore'],
      env: { ...process.env, OMP_NUM_THREADS: '1', MKL_NUM_THREADS: '1', ORT_NUM_THREADS: '1' },
    });
    let output = '';
    let finished = false;
    const done = result => {
      if (finished) return;
      finished = true;
      clearTimeout(timer);
      resolve(result);
    };
    const timer = setTimeout(() => { child.kill('SIGKILL'); done(null); }, timeout);
    child.on('error', () => done(null));
    child.stdin.on('error', () => {});
    child.stdout.on('data', chunk => {
      output += chunk.toString('utf8');
      if (output.length > 4096) { child.kill('SIGKILL'); done(null); }
    });
    child.on('close', code => {
      try {
        const parsed = JSON.parse(output);
        done(code === 0 && parsed.status === 'ok' && /^[A-Za-z0-9]{4,5}$/.test(parsed.text) ? parsed.text : null);
      } catch { done(null); }
    });
    child.stdin.end(image);
  });
}
module.exports = { readCaptcha };
