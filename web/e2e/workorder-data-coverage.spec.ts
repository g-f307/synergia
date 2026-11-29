import AxeBuilder from '@axe-core/playwright';
import { expect, Page, test, TestInfo } from '@playwright/test';
import { mkdir, mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';

const apiOrigin = `http://127.0.0.1:${process.env.E2E_API_PORT ?? '8000'}`;
const webOrigin = `http://127.0.0.1:${process.env.E2E_WEB_PORT ?? '4200'}`;
const evidenceDir = process.env.E2E_EVIDENCE_DIR;
const organization = '19700000-0000-4000-8000-000000000001';

type CoverageFixture = {
  workorder_number: string;
  execution_id: string;
  processing_status: string;
  planned_quantity: number | null;
  produced_quantity: number | null;
  received_quantity: number | null;
  released_quantity: number | null;
  pending_quantity: number | null;
  retained_quantity: number | null;
  partially_released: boolean | null;
  data_coverage: {
    status: 'complete' | 'partial' | 'unknown';
    missing_sources: string[];
    quantity_fields_missing: string[];
  };
};

const FIXTURES: Record<string, CoverageFixture> = {
  'WO-197-PARTIAL': {
    workorder_number: 'WO-197-PARTIAL',
    execution_id: 'exec-197-partial',
    processing_status: 'consolidated',
    planned_quantity: 10,
    produced_quantity: null,
    received_quantity: 8,
    released_quantity: null,
    pending_quantity: null,
    retained_quantity: null,
    partially_released: null,
    data_coverage: {
      status: 'partial',
      missing_sources: ['GMES/OQC', 'TMS'],
      quantity_fields_missing: [
        'produced_quantity',
        'released_quantity',
        'pending_quantity',
        'retained_quantity',
      ],
    },
  },
  'WO-197-UNKNOWN': {
    workorder_number: 'WO-197-UNKNOWN',
    execution_id: 'exec-197-unknown',
    processing_status: 'consolidated',
    planned_quantity: 12,
    produced_quantity: 12,
    received_quantity: 12,
    released_quantity: 12,
    pending_quantity: 0,
    retained_quantity: 0,
    partially_released: false,
    data_coverage: {
      status: 'unknown',
      missing_sources: [],
      quantity_fields_missing: [],
    },
  },
  'WO-197-COMPLETE': {
    workorder_number: 'WO-197-COMPLETE',
    execution_id: 'exec-197-complete',
    processing_status: 'consolidated',
    planned_quantity: 10,
    produced_quantity: 0,
    received_quantity: 0,
    released_quantity: 0,
    pending_quantity: 0,
    retained_quantity: 0,
    partially_released: false,
    data_coverage: {
      status: 'complete',
      missing_sources: [],
      quantity_fields_missing: [],
    },
  },
};

function detailUrl(workorderNumber: string): string {
  const fixture = FIXTURES[workorderNumber];
  return (
    `/workorders/${workorderNumber}?` +
    new URLSearchParams({
      execution_id: fixture.execution_id,
      organization_id: organization,
    })
  );
}

// Synthetic HTTP contracts validate Workorder coverage states in the browser.
// PostgreSQL contract resolution, provenance sufficiency and real JWT scope
// are covered independently by backend/tests/test_workorder_data_coverage_persistence.py.
async function contracts(page: Page, locale = 'pt-BR'): Promise<void> {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.route(`${apiOrigin}/**`, async route => {
    const request = route.request();
    const url = new URL(request.url());
    const headers = {
      'access-control-allow-origin': webOrigin,
      'access-control-allow-credentials': 'true',
      'access-control-allow-headers': 'authorization,content-type',
      'x-correlation-id': 'synthetic-197',
    };
    const json = (body: unknown, status = 200) =>
      route.fulfill({
        status,
        headers,
        contentType: 'application/json',
        body: JSON.stringify(body),
      });
    if (request.method() === 'OPTIONS') {
      await route.fulfill({ status: 204, headers });
      return;
    }
    if (url.pathname === '/auth/refresh') {
      await json({
        access_token: 'synthetic-token',
        token_type: 'Bearer',
        expires_in: 3600,
        session_id: 'synthetic-session',
      });
      return;
    }
    if (url.pathname === '/me') {
      await json({
        id: 'synthetic-user',
        status: 'active',
        display_name: 'Operador sintético',
        emails: [],
        locale,
        timezone: 'America/Manaus',
        notifications: { email: false, in_app: false },
        appearance: { density: 'comfortable', font_scale: 'normal' },
        avatar: null,
        permissions: [{ key: 'business.read', organizations: [organization] }],
        version: 1,
      });
      return;
    }
    if (url.pathname === '/notifications/unread-count') {
      await json({ count: 0 });
      return;
    }
    const match = url.pathname.match(/^\/workorders\/([^/]+)\/consolidated-result$/);
    if (match) {
      const fixture = FIXTURES[match[1]];
      if (fixture) {
        await json({
          workorder: {
            ...fixture,
            organization_id: organization,
            organization_name: 'Organização sintética A',
            organization_code: 'SYN-A',
            snapshot_id: 197,
            lots: [],
            serials: [],
            updated_at: '2026-10-05T12:00:00Z',
          },
          data_coverage: fixture.data_coverage,
          holds: [],
          oqc_decisions: [],
          pending_items: [],
          classifications: [],
          rule_evaluations: [],
          provenance:
            fixture.workorder_number === 'WO-197-UNKNOWN'
              ? [
                  {
                    field_name: 'workorder_number',
                    source: 'N-FP',
                    observed_value: fixture.workorder_number,
                    created_at: '2026-10-05T12:00:00Z',
                  },
                ]
              : [],
        });
        return;
      }
    }
    await json({ code: 'resource_not_found', message: 'Synthetic missing resource' }, 404);
  });
}

async function evidence(page: Page, info: TestInfo, name: string): Promise<void> {
  await page.evaluate(() => document.fonts.ready);
  const audit = await new AxeBuilder({ page }).analyze();
  await info.attach(`axe-${name}`, {
    body: JSON.stringify(audit.violations),
    contentType: 'application/json',
  });
  expect(audit.violations).toEqual([]);
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)
  ).toBeTruthy();
  const screenshot = info.outputPath(`${name}.png`);
  await page.screenshot({ path: screenshot });
  await info.attach(name, { path: screenshot, contentType: 'image/png' });
  if (evidenceDir) {
    await mkdir(evidenceDir, { recursive: true });
    await page.screenshot({ path: path.join(evidenceDir, `${name}.png`) });
  }
}

for (const width of [390, 768, 1440]) {
  for (const theme of ['light', 'dark']) {
    test(`partial workorder coverage and keyboard details at ${width}px ${theme}`, async ({
      page,
    }, info) => {
      await contracts(page);
      await page.setViewportSize({ width, height: 960 });
      await page.goto(detailUrl('WO-197-PARTIAL'));
      await expect(page.locator('.status-pill')).toHaveText('Processamento consolidado');
      await expect(page.locator('.coverage-pill')).toHaveAttribute('data-coverage', 'partial');
      await expect(page.locator('.coverage-pill')).toHaveText('Dados parciais');
      if (theme === 'dark') await page.locator('.theme-button').click();
      await expect(page.locator('html')).toHaveAttribute('data-theme', theme);

      await expect(
        page.locator('[data-coverage-group="missing-sources"]')
      ).toContainText('GMES/OQC');
      await expect(
        page.locator('[data-coverage-group="missing-sources"]')
      ).toContainText('TMS');
      await expect(
        page.locator('[data-coverage-group="missing-quantities"]')
      ).toContainText('Produzida');
      await expect(
        page.locator('[data-coverage-group="missing-quantities"]')
      ).toContainText('Retida');
      await expect(page.locator('.coverage-details')).not.toHaveAttribute('open', '');

      await evidence(page, info, `partial-${width}-${theme}`);

      const summary = page.locator('.coverage-details summary');
      await summary.focus();
      await expect(summary).toBeFocused();
      await page.keyboard.press('Enter');
      await expect(page.locator('.coverage-details')).toHaveAttribute('open', '');
      await page.keyboard.press('Enter');
      await expect(page.locator('.coverage-details')).not.toHaveAttribute('open', '');
    });
  }
}

for (const theme of ['light', 'dark']) {
  test(`complete and unknown coverage states at 1440px ${theme}`, async ({ page }, info) => {
    await contracts(page);
    await page.setViewportSize({ width: 1440, height: 960 });

    await page.goto(detailUrl('WO-197-COMPLETE'));
    if (theme === 'dark') await page.locator('.theme-button').click();
    await expect(page.locator('.status-pill')).toHaveText('Processamento consolidado');
    await expect(page.locator('.coverage-pill')).toHaveAttribute('data-coverage', 'complete');
    await expect(page.locator('.coverage-pill')).toHaveText('Dados completos');
    await expect(page.locator('[data-coverage-group]')).toHaveCount(0);
    await expect(page.locator('.metrics')).toContainText('0');
    await evidence(page, info, `complete-1440-${theme}`);

    await page.goto(detailUrl('WO-197-UNKNOWN'));
    if ((await page.locator('html').getAttribute('data-theme')) !== theme) {
      await page.locator('.theme-button').click();
    }
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme);
    await expect(page.locator('.status-pill')).toHaveText('Processamento consolidado');
    await expect(page.locator('.coverage-pill')).toHaveAttribute('data-coverage', 'unknown');
    await expect(page.locator('.coverage-pill')).toHaveText('Cobertura não verificável');
    await expect(page.locator('.inline-note').first()).toContainText('evidência suficiente');
    await expect(page.locator('.provenance')).toContainText('N-FP');
    await expect(page.locator('[data-coverage-group="missing-sources"]')).toHaveCount(0);
    await evidence(page, info, `unknown-1440-${theme}`);
  });
}

test('English coverage labels for partial, unknown and complete states', async ({ page }) => {
  await contracts(page, 'en-US');
  await page.goto(detailUrl('WO-197-PARTIAL'));
  await expect(page.locator('.status-pill')).toHaveText('Processing consolidated');
  await expect(page.locator('.coverage-pill')).toHaveText('Partial data');

  await page.goto(detailUrl('WO-197-UNKNOWN'));
  await expect(page.locator('.coverage-pill')).toHaveText('Coverage unverifiable');
  await expect(page.locator('.inline-note').first()).toContainText('sufficient evidence');
  await expect(page.locator('.provenance')).toContainText('N-FP');

  await page.goto(detailUrl('WO-197-COMPLETE'));
  await expect(page.locator('.coverage-pill')).toHaveText('Complete data');
});

test('native zoom 250% preserves workorder coverage states in both themes', async ({
  playwright,
}, info) => {
  test.skip(
    process.env.E2E_NATIVE_ZOOM !== 'true',
    'Opt-in: Chromium extension support required.'
  );
  test.setTimeout(90_000);
  const profile = await mkdtemp(path.join(tmpdir(), 'synergia-197-zoom-'));
  const extension = path.join(info.project.testDir, 'support/native-zoom');
  const context = await playwright.chromium.launchPersistentContext(profile, {
    headless: true,
    viewport: { width: 1440, height: 1000 },
    executablePath: process.env.E2E_BROWSER_EXECUTABLE_PATH,
    args: [
      `--disable-extensions-except=${extension}`,
      `--load-extension=${extension}`,
    ],
  });
  try {
    const page = context.pages()[0];
    await contracts(page);
    await page.goto(webOrigin + detailUrl('WO-197-PARTIAL'));
    await expect(page.locator('.coverage-pill')).toHaveText('Dados parciais');
    const worker =
      context.serviceWorkers()[0] ?? (await context.waitForEvent('serviceworker'));
    const zoom = await worker.evaluate(async () => {
      const api = (
        globalThis as unknown as {
          chrome: {
            tabs: {
              query(query: { active: boolean }): Promise<Array<{ id: number }>>;
              setZoom(id: number, factor: number): Promise<void>;
              getZoom(id: number): Promise<number>;
            };
          };
        }
      ).chrome;
      const [tab] = await api.tabs.query({ active: true });
      await api.tabs.setZoom(tab.id, 2.5);
      return api.tabs.getZoom(tab.id);
    });
    expect(zoom).toBe(2.5);
    await expect.poll(() => page.evaluate(() => devicePixelRatio)).toBe(2.5);
    await info.attach('native-zoom', {
      body: JSON.stringify({
        factor: zoom,
        ...(await page.evaluate(() => ({ innerWidth, devicePixelRatio }))),
      }),
      contentType: 'application/json',
    });
    for (const theme of ['light', 'dark']) {
      await page.goto(webOrigin + detailUrl('WO-197-PARTIAL'));
      await expect(page.locator('.coverage-pill')).toHaveText('Dados parciais');
      if ((await page.locator('html').getAttribute('data-theme')) !== theme) {
        await page.locator('.theme-button').click();
      }
      await evidence(page, info, `partial-zoom250-${theme}`);
    }
  } finally {
    await context.close();
    await rm(profile, { recursive: true, force: true });
  }
});
