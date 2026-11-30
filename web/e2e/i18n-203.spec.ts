import { expect, test } from '@playwright/test';
import { execFileSync } from 'node:child_process';
import { mkdir } from 'node:fs/promises';
import path from 'node:path';

const actors = [
  { key: 'operator', email: 'operator.e2e@example.invalid', routes: ['/dashboard', '/executions', '/search', '/pending-items', '/notifications', '/feedback'] },
  { key: 'manager', email: 'manager.e2e@example.invalid', routes: ['/reports'] },
  { key: 'admin', email: 'admin.e2e@example.invalid', routes: ['/admin/users'] },
];

for (const actor of actors) {
test(`issue 203: ${actor.key} profile locale propagates to authorized routes`, async ({ page }, info) => {
  test.setTimeout(180_000);
  const email = actor.email;
  execFileSync(process.env.E2E_PYTHON ?? 'python', ['../scripts/bootstrap_web_e2e.py', '--revoke-email', email]);
  await page.goto('/login');
  await page.getByLabel(/e-mail|email/i).fill(email);
  await page.getByLabel(/senha|password/i).fill(process.env.E2E_PASSWORD ?? 'synthetic-e2e-password-63');
  await page.getByRole('button', { name: /entrar|sign in/i }).click();
  await expect(page).toHaveURL(/\/profile/);
  const originalLocale = await page.locator('#profile-locale').inputValue();
  const originalTimezone = await page.locator('#profile-timezone').inputValue();
  const evidence = process.env.E2E_EVIDENCE_DIR;
  if (evidence) await mkdir(evidence, { recursive: true });
  try {
    for (const locale of ['en-US', 'pt-BR']) {
      await page.goto('/profile');
      await page.locator('#profile-locale').selectOption(locale);
      await page.locator('#profile-timezone').fill(locale === 'en-US' ? 'UTC' : 'America/Manaus');
      await Promise.all([
        page.waitForResponse(response => response.url().endsWith('/me') && response.request().method() === 'PATCH' && response.ok()),
        page.locator('form button[type=submit]').first().click(),
      ]);
      await expect(page.locator('html')).toHaveAttribute('lang', locale);
      for (const route of actor.routes) {
        const responses: number[] = [];
        const listener = (response: import('@playwright/test').Response) => {
          if (response.url().includes(`:${process.env.E2E_API_PORT ?? '8000'}/`) && response.status() >= 400) responses.push(response.status());
        };
        page.on('response', listener);
        await page.goto(route);
        await page.waitForLoadState('networkidle');
        await expect(page.locator('main')).toBeVisible();
        await expect(page).toHaveURL(new RegExp(`${route.replaceAll('/', '\\/')}(?:\\?|$)`));
        await expect(page.locator('main')).not.toBeEmpty();
        await expect(page.locator('html')).toHaveAttribute('lang', locale);
        page.off('response', listener);
        expect(responses, `${locale} ${route}: API errors`).toEqual([]);
        const name = `i18n-${locale}-${route.slice(1).replaceAll('/', '-')}`;
        const screenshot = info.outputPath(`${name}.png`);
        await page.screenshot({ path: screenshot });
        await info.attach(name, { path: screenshot, contentType: 'image/png' });
        if (evidence) await page.screenshot({ path: path.join(evidence, `${name}.png`) });
      }
      if (actor.key !== 'operator') continue;
      await page.goto('/dashboard');
      await page.waitForLoadState('networkidle');
      await expect(page).toHaveURL(/\/dashboard$/);
      await expect(page.locator('.metric-grid')).toBeVisible();
      for (const width of [390, 768, 1440]) {
        await page.setViewportSize({ width, height: 960 });
        for (const theme of ['light', 'dark']) {
          if (await page.locator('html').getAttribute('data-theme') !== theme) await page.locator('.theme-button').click();
          await expect(page.locator('html')).toHaveAttribute('data-theme', theme);
          expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
          const name = `i18n-${locale}-dashboard-${width}-${theme}`;
          const screenshot = info.outputPath(`${name}.png`);
          await page.screenshot({ path: screenshot });
          await info.attach(name, { path: screenshot, contentType: 'image/png' });
          if (evidence) await page.screenshot({ path: path.join(evidence, `${name}.png`) });
        }
      }
    }
  } finally {
    await page.goto('/profile');
    await page.locator('#profile-locale').selectOption(originalLocale);
    await page.locator('#profile-timezone').fill(originalTimezone);
    await Promise.all([
      page.waitForResponse(response => response.url().endsWith('/me') && response.request().method() === 'PATCH' && response.ok()),
      page.locator('form button[type=submit]').first().click(),
    ]);
  }
});
}
