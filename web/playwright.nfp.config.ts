import { defineConfig } from '@playwright/test';

const webPort = process.env.E2E_WEB_PORT ?? '14234';
const apiPort = process.env.E2E_API_PORT ?? '14235';
export default defineConfig({
  testDir: './e2e', testMatch: 'nfp.spec.ts', workers: 1, retries: 0, maxFailures: 1,
  outputDir: 'reports/e2e-nfp-results',
  reporter: [['line'], ['json', { outputFile: 'reports/e2e-nfp-results/summary.json' }]],
  use: { baseURL: `http://127.0.0.1:${webPort}`, trace: 'retain-on-failure',
    launchOptions: { executablePath: process.env.E2E_BROWSER_EXECUTABLE_PATH } },
  webServer: {
    command: `npm run build && python ../scripts/serve_secure_web.py --directory dist/synergia-web/browser --host 127.0.0.1 --port ${webPort}`,
    url: `http://127.0.0.1:${webPort}`, reuseExistingServer: false, timeout: 120000,
    env: { ...process.env, SYNERGIA_API_ORIGIN: `http://127.0.0.1:${apiPort}` }
  }
});
