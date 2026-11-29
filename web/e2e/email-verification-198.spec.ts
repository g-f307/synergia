import AxeBuilder from '@axe-core/playwright';
import { expect, Page, test, TestInfo } from '@playwright/test';
import { mkdir, mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';

const apiOrigin = `http://127.0.0.1:${process.env.E2E_API_PORT ?? '8000'}`;
const webOrigin = `http://127.0.0.1:${process.env.E2E_WEB_PORT ?? '4200'}`;
const evidenceDir = process.env.E2E_EVIDENCE_DIR;
const userId = '19800000-0000-4000-8000-000000000001';
const editUrl = `/admin/users/${userId}`;

type AdminUserFixture = {
  id: string;
  display_name: string;
  status: 'active';
  emails: Array<{
    email: string;
    is_primary: boolean;
    is_verified: boolean;
    verification_status: 'unverified' | 'legacy_admin_attested' | 'verified_by_provider';
    verified_at: string | null;
    legacy_attested_at: string | null;
  }>;
  version: number;
  created_at: string;
  updated_at: string;
  deactivated_at: null;
  last_login_at: null;
};

function makeFixture(): AdminUserFixture {
  return {
    id: userId,
    display_name: 'Usuário Legado 198',
    status: 'active',
    emails: [
      {
        email: 'legacy198@example.invalid',
        is_primary: true,
        is_verified: false,
        verification_status: 'legacy_admin_attested',
        verified_at: null,
        legacy_attested_at: '2026-10-02T14:30:00Z',
      },
      {
        email: 'provider198@example.invalid',
        is_primary: false,
        is_verified: true,
        verification_status: 'verified_by_provider',
        verified_at: '2026-10-03T09:15:00Z',
        legacy_attested_at: null,
      },
      {
        email: 'new198@example.invalid',
        is_primary: false,
        is_verified: false,
        verification_status: 'unverified',
        verified_at: null,
        legacy_attested_at: null,
      },
    ],
    version: 3,
    created_at: '2026-10-01T10:00:00Z',
    updated_at: '2026-10-03T09:15:00Z',
    deactivated_at: null,
    last_login_at: null,
  };
}

async function contracts(page: Page, locale = 'pt-BR'): Promise<{ lastPatchBody: () => Record<string, unknown> | null }> {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  const current = makeFixture();
  let lastPatch: Record<string, unknown> | null = null;

  await page.route(`${apiOrigin}/**`, async route => {
    const request = route.request();
    const url = new URL(request.url());
    const headers = {
      'access-control-allow-origin': webOrigin,
      'access-control-allow-credentials': 'true',
      'access-control-allow-headers': 'authorization,content-type',
      'x-correlation-id': 'synthetic-198',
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
        id: 'synthetic-admin',
        status: 'active',
        display_name: 'Admin sintético',
        emails: [
          {
            email: 'admin@example.invalid',
            is_primary: true,
            is_verified: false,
            verification_status: 'unverified',
            verified_at: null,
            legacy_attested_at: null,
          },
        ],
        locale,
        timezone: 'America/Manaus',
        notifications: { email: false, in_app: false },
        appearance: { density: 'comfortable', font_scale: 'normal' },
        avatar: null,
        permissions: [{ key: 'access.admin', organizations: null }],
        version: 1,
      });
      return;
    }
    if (url.pathname === '/notifications/unread-count') {
      await json({ count: 0 });
      return;
    }
    if (url.pathname === `/admin/users/${userId}` && request.method() === 'GET') {
      await json(current);
      return;
    }
    if (url.pathname === `/admin/users/${userId}` && request.method() === 'PATCH') {
      lastPatch = request.postDataJSON() as Record<string, unknown>;
      current.version += 1;
      current.display_name = String(lastPatch['display_name'] ?? current.display_name);
      await json(current);
      return;
    }
    if (url.pathname === `/admin/access/users/${userId}/effective-permissions`) {
      await json({ user_id: userId, permissions: [] });
      return;
    }
    await json({ code: 'resource_not_found', message: 'Synthetic missing resource' }, 404);
  });

  return { lastPatchBody: () => lastPatch };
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
    test(`read-only email verification states at ${width}px ${theme}`, async ({ page }, info) => {
      const tracker = await contracts(page);
      await page.setViewportSize({ width, height: 960 });
      await page.goto(editUrl);
      await expect(page.locator('.admin-email-verification')).toHaveCount(3);
      if (theme === 'dark') await page.locator('.theme-button').click();
      await expect(page.locator('html')).toHaveAttribute('data-theme', theme);

      await expect(page.locator('input[type="checkbox"][name^="verified-"]')).toHaveCount(0);
      await expect(
        page.locator('[data-verification-status="legacy_admin_attested"]')
      ).toHaveText('Atestação administrativa legada');
      await expect(
        page.locator('[data-verification-status="verified_by_provider"]')
      ).toHaveText('Verificado pelo provedor');
      await expect(
        page.locator('[data-verification-status="unverified"]')
      ).toHaveText('Não verificado');

      await evidence(page, info, `user-emails-${width}-${theme}`);

      // Keyboard focus & save without sending is_verified
      const reasonInput = page.locator('textarea[name="reason"]');
      await reasonInput.focus();
      await expect(reasonInput).toBeFocused();
      await reasonInput.fill('Revisão de cadastro');
      await page.keyboard.press('Tab');
      await expect(page.locator('button[type="submit"]')).toBeFocused();
      await page.keyboard.press('Enter');

      await expect.poll(() => tracker.lastPatchBody()).not.toBeNull();
      const sentEmails = tracker.lastPatchBody()!['emails'] as Array<Record<string, unknown>>;
      for (const item of sentEmails) {
        expect('is_verified' in item).toBe(false);
      }
    });
  }
}

test('English read-only email verification labels and address change reset', async ({ page }) => {
  await contracts(page, 'en-US');
  await page.goto(editUrl);
  await expect(
    page.locator('[data-verification-status="legacy_admin_attested"]')
  ).toHaveText('Legacy admin attestation');
  await expect(
    page.locator('[data-verification-status="verified_by_provider"]')
  ).toHaveText('Verified by provider');
  await expect(
    page.locator('[data-verification-status="unverified"]')
  ).toHaveText('Unverified');

  const firstEmail = page.locator('input[type="email"]').first();
  await firstEmail.fill('replaced198@example.invalid');
  await expect(page.locator('[data-verification-status="legacy_admin_attested"]')).toHaveCount(0);
  await expect(page.locator('[data-verification-status="unverified"]')).toHaveCount(2);
});

test('native zoom 250% preserves read-only email verification editor in both themes', async ({
  playwright,
}, info) => {
  test.skip(
    process.env.E2E_NATIVE_ZOOM !== 'true',
    'Opt-in: Chromium extension support required.'
  );
  test.setTimeout(90_000);
  const profile = await mkdtemp(path.join(tmpdir(), 'synergia-198-zoom-'));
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
    await page.goto(webOrigin + editUrl);
    await expect(page.locator('.admin-email-verification')).toHaveCount(3);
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
    for (const theme of ['light', 'dark']) {
      await page.goto(webOrigin + editUrl);
      await expect(page.locator('.admin-email-verification')).toHaveCount(3);
      if ((await page.locator('html').getAttribute('data-theme')) !== theme) {
        await page.locator('.theme-button').click();
      }
      await evidence(page, info, `user-emails-zoom250-${theme}`);
    }
  } finally {
    await context.close();
    await rm(profile, { recursive: true, force: true });
  }
});
