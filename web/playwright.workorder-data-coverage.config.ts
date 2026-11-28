import { defineConfig } from '@playwright/test';
import base from './playwright.config';

const apiPort = process.env.E2E_API_PORT ?? '18197';
const webPort = process.env.E2E_WEB_PORT ?? '14197';
const apiOrigin = `http://127.0.0.1:${apiPort}`;
const webOrigin = `http://127.0.0.1:${webPort}`;

export default defineConfig({
  ...base,
  testMatch: 'workorder-data-coverage.spec.ts',
  testIgnore: [],
  use: {
    ...base.use,
    baseURL: webOrigin,
  },
  webServer: {
    command: `python3 ../scripts/serve_secure_web.py --directory dist/synergia-web/browser --host 127.0.0.1 --port ${webPort}`,
    url: webOrigin,
    reuseExistingServer: false,
    timeout: 60_000,
    env: {
      ...process.env,
      SYNERGIA_API_ORIGIN: apiOrigin,
    },
  },
  outputDir: 'reports/e2e-workorder-data-coverage-results',
  reporter: [
    ['line'],
    ['json', { outputFile: 'reports/e2e-workorder-data-coverage-results/summary.json' }],
  ],
});
