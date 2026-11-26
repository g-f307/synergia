import AxeBuilder from '@axe-core/playwright';
import { expect, Page, test, TestInfo } from '@playwright/test';

const api = `http://127.0.0.1:${process.env.E2E_API_PORT ?? '14235'}`;
const web = `http://127.0.0.1:${process.env.E2E_WEB_PORT ?? '14234'}`;
const org = '23400000-0000-4000-8000-000000000001';
const id = '23400000-0000-4000-8000-000000000002';

async function contracts(page: Page, state = 'completed', locale = 'pt-BR') {
  let creates = 0;
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.route(`${api}/**`, async route => {
    const request = route.request(), url = new URL(request.url());
    const headers = { 'access-control-allow-origin': web, 'access-control-allow-credentials': 'true', 'access-control-allow-headers': 'authorization,content-type' };
    const json = (body: unknown, status = 200) => route.fulfill({ status, headers, contentType: 'application/json', body: JSON.stringify(body) });
    if (request.method() === 'OPTIONS') return route.fulfill({ status: 204, headers });
    if (url.pathname === '/auth/refresh') return json({ access_token: 'synthetic-token', token_type: 'Bearer', expires_in: 3600, session_id: id });
    if (url.pathname === '/me') return json({ id, status: 'active', display_name: 'Gestor sintético', emails: [], locale, timezone: 'America/Manaus', notifications: { email: false, in_app: false }, appearance: { density: 'comfortable', font_scale: 'normal' }, avatar: null, version: 1,
      permissions: ['import.create', 'import.read', 'business.read', 'execution.reprocess'].map(key => ({ key, organizations: [org] })) });
    if (url.pathname === '/notifications/unread-count') return json({ count: 0 });
    if (url.pathname === '/integrations/nfp/configuration') return json({ available: true, max_days: 7, organizations: [{ id: org, organization_code: 'SYN-IAM', display_name: 'Destino sintético' }] });
    if (url.pathname.endsWith('/buckets')) return json({ total: 1, page: 1, page_size: 20, items: [{ plant: 'SYN-PLANT', target_id: '000012', demand_id: '000034', workorder_number: '000056', production_line: 'SYN-LINE', day: '2026-06-15', quantity: '4.125000000000', origins: [] }] });
    if (url.pathname === '/integrations/nfp/collections') {
      if (request.method() === 'GET') return json([]);
      const body = request.postDataJSON();
      expect(Object.keys(body).sort()).toEqual(['from_date', 'idempotency_key', 'organization_id', 'to_date']);
      expect(body.organization_id).toBe(org); expect(body.from_date).toBe('2026-06-15');
      creates++; return json({ id, state: 'queued' }, 202);
    }
    if (url.pathname === `/integrations/nfp/collections/${id}`) return json({
      id, organization_id: org, from_date: '2026-06-15', to_date: '2026-06-15', state,
      organizations: ['SYN-A', 'SYN-B'], execution_id: state === 'completed' ? id : null,
      error_code: state === 'incomplete' ? 'nfp_units_incomplete' : null, replay_of: null,
      accepted: state === 'completed' ? 1 : 0, rejected: 0, duplicates: state === 'completed' ? 1 : 0,
      units_expected: 2, units_done: state === 'completed' ? 2 : 1, units_empty: 0, units_failed: state === 'incomplete' ? 1 : 0,
      created_at: '2026-06-15T12:00:00Z', updated_at: '2026-06-15T12:00:30Z', finished_at: null,
      units: ['SYN-A', 'SYN-B'].map((external_organization, i) => ({ external_organization, day: '2026-06-15', state: i === 1 && state === 'incomplete' ? 'failed' : 'done', attempts: 1, row_count: i === 1 && state === 'incomplete' ? null : 1, error_code: i === 1 && state === 'incomplete' ? 'nfp_forbidden' : null, plan_version: 'SYN-V1', duration_ms: 10 }))
    });
    return json({ error: { code: 'not_found', message: 'Synthetic unavailable resource' } }, 404);
  });
  return () => creates;
}

async function evidence(page: Page, info: TestInfo, name: string) {
  await page.evaluate(() => document.fonts.ready);
  const audit = await new AxeBuilder({ page }).analyze();
  expect(audit.violations).toEqual([]);
  await info.attach(`axe-${name}`, { body: JSON.stringify(audit.violations), contentType: 'application/json' });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
  const image = info.outputPath(name + '.png');
  await page.screenshot({ path: image });
  await info.attach(name, { path: image, contentType: 'image/png' });
}

for (const width of [390, 768, 1440]) for (const theme of ['light', 'dark']) {
  test(`N-FP request and persisted result ${width}px ${theme}`, async ({ page }, info) => {
    const creates = await contracts(page); await page.setViewportSize({ width, height: 1000 });
    await page.goto('/imports/nfp/new');
    await expect(page.getByRole('heading', { name: 'Consultar N-FP via API' })).toBeVisible();
    if (theme === 'dark') await page.locator('.theme-button').click();
    await page.getByRole('combobox', { name: 'Organização', exact: true }).selectOption(org);
    await page.getByLabel('Data inicial').fill('2026-06-15');
    await page.getByLabel('Data final').fill('2026-06-15');
    await evidence(page, info, `nfp-request-${width}-${theme}`);
    await page.getByRole('button', { name: 'Iniciar coleta', exact: true }).click();
    const dialog = page.getByRole('dialog'); await expect(dialog).toContainText('F / SET / Current');
    await dialog.getByRole('button', { name: 'Iniciar coleta', exact: true }).click();
    await expect(page.getByRole('heading', { name: 'Buckets diários de planejamento' })).toBeVisible();
    expect(creates()).toBe(1);
    await page.getByRole('heading', { name: 'Coleta concluída', exact: true }).scrollIntoViewIfNeeded();
    await evidence(page, info, `nfp-result-${width}-${theme}`);
    await page.reload(); await expect(page.getByText('000056', { exact: true })).toBeVisible();
    await expect(page.getByText('4,125', { exact: true })).toBeVisible();
    await page.getByRole('heading', { name: 'Buckets diários de planejamento' }).scrollIntoViewIfNeeded();
    await evidence(page, info, `nfp-buckets-${width}-${theme}`);
  });
}

test('incomplete source access remains explicit without an execution link', async ({ page }, info) => {
  await contracts(page, 'incomplete'); await page.goto(`/imports/nfp/${id}`);
  await expect(page.getByRole('heading', { name: 'Coleta incompleta — resultados não publicados' })).toBeVisible();
  await expect(page.getByText('A fonte negou acesso à unidade.', { exact: false })).toBeVisible();
  await expect(page.getByRole('link', { name: 'Ver resultado' })).toHaveCount(0);
  await evidence(page, info, 'nfp-incomplete');
});

test('scope confirmation cancels without a request and English stays localized', async ({ page }) => {
  const creates = await contracts(page, 'completed', 'en-US'); await page.goto('/imports/nfp/new');
  await page.getByRole('combobox', { name: 'Organization', exact: true }).selectOption(org);
  await page.getByLabel('Start date').fill('2026-06-15'); await page.getByLabel('End date').fill('2026-06-15');
  await page.getByRole('button', { name: 'Start collection', exact: true }).click();
  await expect(page.getByRole('dialog')).toBeVisible(); await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog')).toHaveCount(0); expect(creates()).toBe(0);
});
