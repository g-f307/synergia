import AxeBuilder from '@axe-core/playwright';
import { expect, Page, test, TestInfo } from '@playwright/test';
import { mkdir, mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { executionAggregate } from '../src/testing/execution-fixtures';
import { completeQuantityCoverage } from '../src/testing/indicator-fixtures';

const apiOrigin = `http://127.0.0.1:${process.env.E2E_API_PORT ?? '8000'}`;
const webOrigin = `http://127.0.0.1:${process.env.E2E_WEB_PORT ?? '4200'}`;
const evidenceDir = process.env.E2E_EVIDENCE_DIR;
const organization = '19900000-0000-4000-8000-000000000001';
const nowIso = '2026-10-05T12:00:00Z';

async function contracts(page: Page): Promise<void> {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  const coverage = completeQuantityCoverage({ planned: 12, produced: 10, received: 8, released: 6 });
  await page.route(`${apiOrigin}/**`, async route => {
    const request = route.request();
    const url = new URL(request.url());
    const headers = {
      'access-control-allow-origin': webOrigin,
      'access-control-allow-credentials': 'true',
      'access-control-allow-headers': 'authorization,content-type',
      'x-correlation-id': 'synthetic-199',
    };
    const json = (body: unknown, status = 200) =>
      route.fulfill({ status, headers, contentType: 'application/json', body: JSON.stringify(body) });
    if (request.method() === 'OPTIONS') { await route.fulfill({ status: 204, headers }); return; }
    if (url.pathname === '/auth/refresh') {
      await json({ access_token: 'synthetic-token', token_type: 'Bearer', expires_in: 3600, session_id: 'synthetic-session' });
      return;
    }
    if (url.pathname === '/me') {
      await json({
        id: '19900000-0000-4000-8000-000000000099',
        status: 'active',
        display_name: 'Operador Tema 199',
        emails: [{ email: 'theme199@example.invalid', is_primary: true, is_verified: false, verification_status: 'unverified', verified_at: null, legacy_attested_at: null }],
        locale: 'pt-BR',
        timezone: 'America/Manaus',
        notifications: { email: false, in_app: true },
        appearance: { density: 'comfortable', font_scale: 'normal' },
        avatar: null,
        permissions: [
          { key: 'dashboard.read', organizations: [organization] },
          { key: 'execution.read', organizations: [organization] },
          { key: 'business.read', organizations: [organization] },
          { key: 'pending.read', organizations: [organization] },
          { key: 'report.read', organizations: [organization] },
          { key: 'notification.read', organizations: [organization] },
          { key: 'access.admin', organizations: null },
        ],
        version: 1,
      });
      return;
    }
    if (url.pathname === '/notifications/unread-count') { await json({ count: 2 }); return; }
    if (url.pathname === '/indicators') {
      await json({
        generated_at: nowIso,
        source: 'synergia.operational',
        organizations: [{ id: organization, code: 'SYN', name: 'Organização 199' }],
        filters: { organization_id: organization, date_from: null, date_to: null },
        executions: { completed: 5, partial: 1 },
        execution_summary: executionAggregate({ completed: 5, partial: 1 }, { scope: { permission: 'dashboard.read', organization_ids: [organization] } }),
        workorders: { total: 12, partially_released: 2 },
        quantities: { planned: 12, produced: 10, received: 8, released: 6 },
        workorders_current: { total: 12, partially_released: 2 },
        quantities_coverage: coverage,
        pending_items: { open: 3 },
      });
      return;
    }
    if (url.pathname === '/executions/summary') {
      await json(executionAggregate(
        { completed: 3, partial: 1, failed: 1, active: 1 },
        { scope: { permission: 'execution.read', organization_ids: [organization] } },
      ));
      return;
    }
    if (url.pathname === '/executions') {
      await json({
        items: [
          {
            execution_id: 'exec-199-01',
            organization_id: organization,
            organization_name: 'Organização 199',
            status: 'completed',
            outcome: 'completed',
            source: 'N-FP',
            file_type: 'nfp',
            file_types: ['nfp'],
            rows_read: 120,
            started_at: nowIso,
            finished_at: nowIso,
            files_received: 1,
            files_accepted: 1,
            files_rejected: 0,
            workorders: 12,
            pending_items: 0,
            errors: 0,
            warnings: 0,
          },
          {
            execution_id: 'exec-199-02',
            organization_id: organization,
            organization_name: 'Organização 199',
            status: 'completed_with_errors',
            outcome: 'partial',
            source: 'GMES',
            file_type: 'gmes',
            file_types: ['gmes'],
            rows_read: 85,
            started_at: nowIso,
            finished_at: nowIso,
            files_received: 2,
            files_accepted: 1,
            files_rejected: 1,
            workorders: 8,
            pending_items: 2,
            errors: 1,
            warnings: 1,
          },
          {
            execution_id: 'exec-199-03',
            organization_id: organization,
            organization_name: 'Organização 199',
            status: 'failed',
            outcome: 'failed',
            source: 'OWM',
            file_type: 'owm',
            file_types: ['owm'],
            rows_read: 42,
            started_at: nowIso,
            finished_at: nowIso,
            files_received: 1,
            files_accepted: 0,
            files_rejected: 1,
            workorders: 0,
            pending_items: 1,
            errors: 3,
            warnings: 0,
          },
          {
            execution_id: 'exec-199-04',
            organization_id: organization,
            organization_name: 'Organização 199',
            status: 'processing',
            outcome: 'active',
            source: 'TMS',
            file_type: 'tms',
            file_types: ['tms'],
            rows_read: 64,
            started_at: nowIso,
            finished_at: null,
            files_received: 1,
            files_accepted: 1,
            files_rejected: 0,
            workorders: 4,
            pending_items: 0,
            errors: 0,
            warnings: 0,
          },
        ],
        pagination: { page: 1, page_size: 25, total: 4, pages: 1 },
        summary: executionAggregate({ completed: 3, partial: 1, failed: 1, active: 1 }, { scope: { permission: 'execution.read', organization_ids: [organization] } }),
        organizations: [{ id: organization, code: 'SYN', name: 'Organização 199' }],
        generated_at: nowIso,
      });
      return;
    }
    if (url.pathname === '/search') {
      await json({
        items: [{
          entity_type: 'workorder',
          identifier: 'WO-199',
          workorder_number: 'WO-199',
          execution_id: 'exec-199-01',
          organization_id: organization,
          organization_name: 'Organização 199',
          organization_code: 'SYN',
          snapshot_id: 199,
          processing_status: 'consolidated',
          lot_number: null,
          serial_number: null,
          updated_at: nowIso,
        }],
        view: 'current',
        entity_type: 'workorder',
        query: 'WO-199',
        sort: 'updated_desc',
        pagination: { page: 1, page_size: 25, total: 1, pages: 1 },
        source: 'synergia.operational',
        generated_at: nowIso,
      });
      return;
    }
    if (url.pathname === '/pending-items') {
      await json({
        items: [{
          id: 199,
          execution_id: 'exec-199-01',
          workorder_number: 'WO-199',
          lot_number: null,
          serial_number: null,
          category: 'oqc_pending',
          reason: 'Aguardando inspeção',
          status: 'open',
          priority: 'high',
          priority_score: 80,
          responsible_area: 'OQC',
          created_at: nowIso,
          updated_at: nowIso,
        }],
        pagination: { page: 1, page_size: 25, total: 1, pages: 1 },
      });
      return;
    }
    if (url.pathname === '/reports/policy') {
      await json({
        report_types: [{ report_type: 'workorder_consolidated', allowed_states: ['succeeded'], allowed_filters: ['date_from', 'date_to'] }],
        export_formats: ['json', 'csv'],
        read_organizations: [{ id: organization, organization_code: 'SYN', display_name: 'Organização 199' }],
        generation_organizations: [{ id: organization, organization_code: 'SYN', display_name: 'Organização 199' }],
        stale_after_seconds: 300,
      });
      return;
    }
    if (url.pathname === '/reports') {
      await json({
        items: [],
        pagination: { page: 1, page_size: 25, total: 0, pages: 0 },
      });
      return;
    }
    if (url.pathname === '/feedback/my') {
      await json({ items: [], pagination: { page: 1, page_size: 25, total: 0, pages: 0 } });
      return;
    }
    if (url.pathname === '/admin/users') {
      await json({
        items: [{
          id: '19900000-0000-4000-8000-000000000010',
          display_name: 'Usuário 199',
          status: 'active',
          emails: [{ email: 'user199@example.invalid', is_primary: true, is_verified: false, verification_status: 'unverified', verified_at: null, legacy_attested_at: null }],
          version: 1,
          created_at: nowIso,
          updated_at: nowIso,
          deactivated_at: null,
          last_login_at: null,
        }],
        page: 1,
        page_size: 25,
        total: 1,
        pages: 1,
        sort: 'created_at,id',
      });
      return;
    }
    if (url.pathname === '/tv/monitor') {
      await json({
        generated_at: nowIso,
        refresh_seconds: 60,
        organizations: [{ id: organization, code: 'SYN', name: 'Organização 199' }],
        summary: executionAggregate({ completed: 5, partial: 1 }, { scope: { permission: 'dashboard.read', organization_ids: [organization] } }),
        recent_executions: [{
          execution_id: 'exec-199-01',
          organization_name: 'Organização 199',
          source: 'N-FP',
          status: 'completed',
          outcome: 'completed',
          workorders: 12,
          pending_items: 2,
          started_at: nowIso,
          finished_at: nowIso,
        }],
        sources: [{
          source: 'N-FP',
          executions: 5,
          workorders: 12,
          pending_items: 2,
          attention_rate: 16.7,
          latest_at: nowIso,
        }],
      });
      return;
    }
    await json({ items: [], pagination: { page: 1, page_size: 25, total: 0, pages: 0 } });
  });
}

async function computeContrast(page: Page, fg: string, bg: string): Promise<number> {
  return page.evaluate(([a, b]) => {
    const parse = (color: string): [number, number, number] => {
      const m = color.match(/rgba?\((\d+),\s*(\d+),\s*(\d+)/);
      if (m) return [Number(m[1]), Number(m[2]), Number(m[3])];
      const hex = color.replace('#', '');
      const full = hex.length === 3 ? hex.split('').map(c => c + c).join('') : hex;
      return [parseInt(full.slice(0, 2), 16), parseInt(full.slice(2, 4), 16), parseInt(full.slice(4, 6), 16)];
    };
    const lum = ([r, g, bl]: [number, number, number]) => {
      const [rl, gl, bll] = [r, g, bl].map(v => {
        const s = v / 255;
        return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
      });
      return 0.2126 * rl + 0.7152 * gl + 0.0722 * bll;
    };
    const l1 = lum(parse(a));
    const l2 = lum(parse(b));
    return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
  }, [fg, bg]);
}

async function auditAndCapture(page: Page, info: TestInfo, name: string): Promise<void> {
  await page.evaluate(() => document.fonts.ready);
  const audit = await new AxeBuilder({ page }).analyze();
  const severe = audit.violations.filter(v => v.impact === 'critical' || v.impact === 'serious');
  await info.attach(`axe-${name}`, { body: JSON.stringify(audit.violations), contentType: 'application/json' });
  expect(severe).toEqual([]);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
  const screenshot = info.outputPath(`${name}.png`);
  await page.screenshot({ path: screenshot });
  await info.attach(name, { path: screenshot, contentType: 'image/png' });
  if (evidenceDir) {
    await mkdir(evidenceDir, { recursive: true });
    await page.screenshot({ path: path.join(evidenceDir, `${name}.png`) });
  }
}

const ROUTES = [
  { key: 'dashboard', url: '/dashboard' },
  { key: 'executions', url: '/executions' },
  { key: 'search', url: '/search?type=workorder&query=WO-199&view=current' },
  { key: 'pending', url: '/pending-items' },
  { key: 'reports', url: '/reports' },
  { key: 'feedback', url: '/feedback' },
  { key: 'admin', url: '/admin/users' },
  { key: 'tv', url: '/tv' },
] as const;

for (const theme of ['light', 'dark'] as const) {
  test(`WCAG contrast and Axe audit across all 8 routes in ${theme} theme`, async ({ page }, info) => {
    await contracts(page);
    await page.setViewportSize({ width: 1440, height: 960 });

    for (const route of ROUTES) {
      await page.goto(route.url);
      if (route.key !== 'tv') {
        const currentTheme = await page.locator('html').getAttribute('data-theme');
        if (currentTheme !== theme) await page.locator('.theme-button').click();
      } else if (theme === 'dark') {
        await page.evaluate(() => document.documentElement.setAttribute('data-theme', 'dark'));
      } else {
        await page.evaluate(() => document.documentElement.setAttribute('data-theme', 'light'));
      }
      await expect(page.locator('html')).toHaveAttribute('data-theme', theme);
      if (route.key === 'dashboard') {
        await expect(page.locator('.notification-badge')).toBeVisible();
        const iconFilters = await page.locator('.topbar-action > img').evaluateAll(imgs =>
          imgs.map(img => getComputedStyle(img).filter),
        );
        expect(iconFilters.length).toBeGreaterThanOrEqual(4);
        for (const f of iconFilters) {
          if (theme === 'dark') expect(f).toContain('invert(1)');
          else expect(f).toBe('none');
        }
      }
      if (route.key === 'executions') {
        for (const state of ['completed', 'partial', 'failed', 'active'] as const) {
          const pill = page.locator(`.status-pill[data-state="${state}"]`).first();
          await expect(pill).toBeVisible();
          const colors = await pill.evaluate(el => {
            const s = getComputedStyle(el);
            return { fg: s.color, bg: s.backgroundColor };
          });
          expect(await computeContrast(page, colors.fg, colors.bg)).toBeGreaterThanOrEqual(4.5);
        }
      }
      await page.evaluate(() => document.fonts.ready);

      // Verify computed CSS tokens meet WCAG thresholds
      const tokens = await page.evaluate(() => {
        const s = getComputedStyle(document.documentElement);
        return {
          link: s.getPropertyValue('--syn-link').trim(),
          focus: s.getPropertyValue('--syn-focus').trim(),
          chartBar: s.getPropertyValue('--syn-chart-bar').trim(),
          bgCard: s.getPropertyValue('--syn-bg-card').trim(),
          bg: s.getPropertyValue('--syn-bg').trim(),
        };
      });
      expect(await computeContrast(page, tokens.link, tokens.bgCard)).toBeGreaterThanOrEqual(4.5);
      expect(await computeContrast(page, tokens.focus, tokens.bgCard)).toBeGreaterThanOrEqual(3.0);
      expect(await computeContrast(page, tokens.chartBar, tokens.bgCard)).toBeGreaterThanOrEqual(3.0);

      if (route.key === 'dashboard' || route.key === 'executions' || route.key === 'tv') {
        await auditAndCapture(page, info, `${route.key}-1440-${theme}`);
      } else {
        const audit = await new AxeBuilder({ page }).analyze();
        const severe = audit.violations.filter(v => v.impact === 'critical' || v.impact === 'serious');
        expect(severe).toEqual([]);
      }
    }
  });
}

for (const width of [390, 768, 1440]) {
  for (const theme of ['light', 'dark'] as const) {
    test(`keyboard focus visibility on shell and links at ${width}px ${theme}`, async ({ page }, info) => {
      await contracts(page);
      await page.setViewportSize({ width, height: 960 });
      await page.goto('/dashboard');
      const themeButton = page.locator('.theme-button');
      await expect(themeButton).toBeVisible();
      await expect(page.locator('.notification-badge')).toBeVisible();
      await expect(page.locator('main')).toBeVisible();
      await page.evaluate(() => document.fonts.ready);

      if (theme === 'dark') await themeButton.click();
      await expect(page.locator('html')).toHaveAttribute('data-theme', theme);

      // Start from a neutral focus state and reach the shell control via keyboard Tab
      await page.evaluate(() => {
        const active = document.activeElement as HTMLElement | null;
        if (active && active !== document.body) active.blur();
      });

      let reachedThemeButton = false;
      for (let step = 0; step < 30; step += 1) {
        await page.keyboard.press('Tab');
        const isThemeButton = await themeButton.evaluate(el => document.activeElement === el);
        if (isThemeButton) {
          reachedThemeButton = true;
          break;
        }
      }
      expect(reachedThemeButton).toBe(true);
      await expect(themeButton).toBeFocused();

      const focusState = await themeButton.evaluate(el => {
        const style = getComputedStyle(el);
        const root = getComputedStyle(document.documentElement);
        return {
          focusVisible: el.matches(':focus-visible'),
          outlineStyle: style.outlineStyle,
          outlineWidth: parseFloat(style.outlineWidth),
          outlineColor: style.outlineColor,
          surfaceBg: root.getPropertyValue('--syn-bg').trim(),
        };
      });
      expect(focusState.focusVisible).toBe(true);
      expect(focusState.outlineStyle).not.toBe('none');
      expect(focusState.outlineWidth).toBeGreaterThanOrEqual(2);
      expect(await computeContrast(page, focusState.outlineColor, focusState.surfaceBg)).toBeGreaterThanOrEqual(3.0);

      await auditAndCapture(page, info, `focus-dashboard-${width}-${theme}`);
    });
  }
}

for (const theme of ['light', 'dark'] as const) {
  test(`keyboard focus visibility across filters, execution links, and modal in ${theme} theme`, async ({ page }, info) => {
    await contracts(page);
    await page.setViewportSize({ width: 1440, height: 960 });

    // 1. Filters and execution links on /executions
    await page.goto('/executions');
    await expect(page.locator('.status-pill[data-state="failed"]').first()).toBeVisible();
    if ((await page.locator('html').getAttribute('data-theme')) !== theme) {
      await page.locator('.theme-button').click();
    }
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme);
    await page.evaluate(() => document.fonts.ready);

    // Open filters panel and Tab into filter control
    const filtersSummary = page.locator('.catalog-filters > summary');
    await filtersSummary.click();
    const firstFilterControl = page.locator('.catalog-filters input, .catalog-filters select').first();
    await expect(firstFilterControl).toBeVisible();

    let reachedFilter = false;
    for (let step = 0; step < 15; step += 1) {
      await page.keyboard.press('Tab');
      if (await firstFilterControl.evaluate(el => document.activeElement === el)) {
        reachedFilter = true;
        break;
      }
    }
    expect(reachedFilter).toBe(true);
    const filterFocus = await firstFilterControl.evaluate(el => {
      const style = getComputedStyle(el);
      const root = getComputedStyle(document.documentElement);
      return {
        focusVisible: el.matches(':focus-visible'),
        outlineStyle: style.outlineStyle,
        outlineWidth: parseFloat(style.outlineWidth),
        outlineColor: style.outlineColor,
        surfaceBg: root.getPropertyValue('--syn-bg-card').trim(),
      };
    });
    expect(filterFocus.focusVisible).toBe(true);
    expect(filterFocus.outlineStyle).not.toBe('none');
    expect(filterFocus.outlineWidth).toBeGreaterThanOrEqual(2);
    expect(await computeContrast(page, filterFocus.outlineColor, filterFocus.surfaceBg)).toBeGreaterThanOrEqual(3.0);

    // Collapse filters and Tab to the first execution row link
    await filtersSummary.click();
    const firstExecutionRow = page.locator('.execution-row').first();
    await expect(firstExecutionRow).toBeVisible();
    let reachedExecutionRow = false;
    for (let step = 0; step < 20; step += 1) {
      await page.keyboard.press('Tab');
      if (await firstExecutionRow.evaluate(el => document.activeElement === el)) {
        reachedExecutionRow = true;
        break;
      }
    }
    expect(reachedExecutionRow).toBe(true);
    const rowFocus = await firstExecutionRow.evaluate(el => {
      const style = getComputedStyle(el);
      const root = getComputedStyle(document.documentElement);
      return {
        focusVisible: el.matches(':focus-visible'),
        outlineStyle: style.outlineStyle,
        outlineWidth: parseFloat(style.outlineWidth),
        outlineColor: style.outlineColor,
        surfaceBg: root.getPropertyValue('--syn-bg-card').trim(),
      };
    });
    expect(rowFocus.focusVisible).toBe(true);
    expect(rowFocus.outlineStyle).not.toBe('none');
    expect(rowFocus.outlineWidth).toBeGreaterThanOrEqual(2);
    expect(await computeContrast(page, rowFocus.outlineColor, rowFocus.surfaceBg)).toBeGreaterThanOrEqual(3.0);
    await auditAndCapture(page, info, `focus-executions-1440-${theme}`);

    // 2. Open lifecycle modal on /admin/users and Tab inside modal
    await page.goto('/admin/users');
    const deactivateBtn = page.locator('[data-action="deactivate-user"]').first();
    await expect(deactivateBtn).toBeVisible();
    if ((await page.locator('html').getAttribute('data-theme')) !== theme) {
      await page.locator('.theme-button').click();
    }
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme);
    await deactivateBtn.click();

    const modal = page.locator('section.admin-modal[role="dialog"]');
    await expect(modal).toBeVisible();
    const modalTarget = modal.locator('button, textarea').first();
    await page.evaluate(() => {
      const active = document.activeElement as HTMLElement | null;
      if (active && active !== document.body) active.blur();
    });
    let reachedModalControl = false;
    for (let step = 0; step < 30; step += 1) {
      await page.keyboard.press('Tab');
      if (await modal.evaluate(m => m.contains(document.activeElement))) {
        reachedModalControl = true;
        break;
      }
    }
    expect(reachedModalControl).toBe(true);
    const modalFocus = await page.evaluate(() => {
      const el = document.activeElement as HTMLElement;
      const style = getComputedStyle(el);
      const root = getComputedStyle(document.documentElement);
      return {
        tag: el.tagName.toLowerCase(),
        focusVisible: el.matches(':focus-visible'),
        outlineStyle: style.outlineStyle,
        outlineWidth: parseFloat(style.outlineWidth),
        outlineColor: style.outlineColor,
        surfaceBg: root.getPropertyValue('--syn-bg-card').trim(),
      };
    });
    expect(modalFocus.focusVisible).toBe(true);
    expect(modalFocus.outlineStyle).not.toBe('none');
    expect(modalFocus.outlineWidth).toBeGreaterThanOrEqual(2);
    expect(await computeContrast(page, modalFocus.outlineColor, modalFocus.surfaceBg)).toBeGreaterThanOrEqual(3.0);
    await expect(modalTarget).toBeVisible();
    await auditAndCapture(page, info, `focus-modal-admin-1440-${theme}`);
  });
}

test('native zoom 250% preserves dark and light theme legibility without overflow', async ({ playwright }, info) => {
  test.skip(process.env.E2E_NATIVE_ZOOM !== 'true', 'Opt-in: Chromium extension support required.');
  test.setTimeout(90_000);
  const profile = await mkdtemp(path.join(tmpdir(), 'synergia-199-zoom-'));
  const extension = path.join(info.project.testDir, 'support/native-zoom');
  const context = await playwright.chromium.launchPersistentContext(profile, {
    headless: true,
    viewport: { width: 1440, height: 1000 },
    executablePath: process.env.E2E_BROWSER_EXECUTABLE_PATH,
    args: [`--disable-extensions-except=${extension}`, `--load-extension=${extension}`],
  });
  try {
    const page = context.pages()[0];
    await contracts(page);
    await page.goto(webOrigin + '/dashboard');
    const worker = context.serviceWorkers()[0] ?? (await context.waitForEvent('serviceworker'));
    const zoom = await worker.evaluate(async () => {
      const api = (globalThis as unknown as {
        chrome: { tabs: { query(q: { active: boolean }): Promise<Array<{ id: number }>>; setZoom(id: number, f: number): Promise<void>; getZoom(id: number): Promise<number>; } };
      }).chrome;
      const [tab] = await api.tabs.query({ active: true });
      await api.tabs.setZoom(tab.id, 2.5);
      return api.tabs.getZoom(tab.id);
    });
    expect(zoom).toBe(2.5);
    await expect.poll(() => page.evaluate(() => devicePixelRatio)).toBe(2.5);
    for (const theme of ['light', 'dark'] as const) {
      await page.goto(webOrigin + '/dashboard');
      await expect(page.locator('.theme-button')).toBeVisible();
      await expect(page.locator('.notification-badge')).toBeVisible();
      if ((await page.locator('html').getAttribute('data-theme')) !== theme) {
        await page.locator('.theme-button').click();
      }
      await expect(page.locator('html')).toHaveAttribute('data-theme', theme);
      await auditAndCapture(page, info, `dashboard-zoom250-${theme}`);
    }
  } finally {
    await context.close();
    await rm(profile, { recursive: true, force: true });
  }
});
