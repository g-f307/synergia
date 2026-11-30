import AxeBuilder from '@axe-core/playwright';
import { execSync } from 'node:child_process';
import { mkdir, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { expect, Page, test } from '@playwright/test';

const apiOrigin = `http://127.0.0.1:${process.env.E2E_API_PORT ?? '8000'}`;
const webOrigin = `http://127.0.0.1:${process.env.E2E_WEB_PORT ?? '4200'}`;
const orgId = '20400000-0000-4000-8000-000000000001';
const execSingleId = '20400000-0000-4000-8000-000000000101';
const execMultiId = '20400000-0000-4000-8000-000000000102';
const execZeroId = '20400000-0000-4000-8000-000000000103';
const execDupAuthId = '20400000-0000-4000-8000-000000000104';
const execDupCrossId = '20400000-0000-4000-8000-000000000105';
const reportId = '20400000-0000-4000-8000-000000000201';
const versionId = '20400000-0000-4000-8000-000000000202';
const inactiveUserId = '20400000-0000-4000-8000-000000000301';
const adminUserId = '20400000-0000-4000-8000-000000000302';

async function registerContracts(page: Page): Promise<void> {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.route(`${apiOrigin}/**`, async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const headers: Record<string, string> = {
      'access-control-allow-origin': webOrigin,
      'access-control-allow-credentials': 'true',
      'access-control-allow-headers': 'authorization,content-type',
      'access-control-expose-headers': 'content-disposition,x-correlation-id',
      'x-correlation-id': 'synthetic-204',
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
        display_name: 'Operadora 204',
        emails: [],
        locale: 'pt-BR',
        timezone: 'America/Manaus',
        notifications: { email: false, in_app: false },
        appearance: { density: 'comfortable', font_scale: 'normal' },
        avatar: null,
        permissions: [
          { key: 'execution.read', organizations: [orgId] },
          { key: 'artifact.read', organizations: [orgId] },
          { key: 'import.read', organizations: [orgId] },
          { key: 'import.create', organizations: [orgId] },
          { key: 'report.read', organizations: [orgId] },
          { key: 'report.export', organizations: [orgId] },
          { key: 'access.admin', organizations: null },
        ],
        version: 1,
      });
      return;
    }
    if (url.pathname === '/notifications/unread-count') {
      await json({ count: 0 });
      return;
    }
    if (url.pathname === '/executions/summary') {
      await json({
        generated_at: '2026-11-29T15:10:00Z',
        total: 3,
        by_outcome: {
          active: 0,
          completed: 3,
          partial: 0,
          skipped_duplicate: 0,
          failed: 0,
          cancelled: 0,
          unknown: 0,
        },
        by_source: [
          {
            source: 'N-FP',
            total: 1,
            by_outcome: {
              active: 0,
              completed: 1,
              partial: 0,
              skipped_duplicate: 0,
              failed: 0,
              cancelled: 0,
              unknown: 0,
            },
            rows_read: 120,
            latest_started_at: '2026-11-29T15:00:00Z',
          },
        ],
        filters: {},
        scope: { permission: 'execution.read', organization_ids: [orgId] },
      });
      return;
    }
    if (url.pathname === '/executions') {
      await json({
        generated_at: '2026-11-29T15:10:00Z',
        sort: 'newest',
        pagination: { page: 1, page_size: 20, total: 3, pages: 1 },
        items: [
          {
            execution_id: execSingleId,
            organization_id: orgId,
            status: 'completed',
            outcome: 'completed',
            lifecycle: 'completed',
            attempt: 1,
            source: 'N-FP',
            file_types: ['csv'],
            file_count: 1,
            rows_read: 120,
            error_count: 0,
            warning_count: 0,
            started_at: '2026-11-29T15:00:00Z',
            finished_at: '2026-11-29T15:01:00Z',
            display_context: {
              source_code: 'N-FP',
              source_name: 'N-FP',
              file_name: 'lote_unico_204.csv',
              file_count: 1,
              started_at: '2026-11-29T15:00:00Z',
            },
          },
          {
            execution_id: execMultiId,
            organization_id: orgId,
            status: 'completed',
            outcome: 'completed',
            lifecycle: 'completed',
            attempt: 1,
            source: 'OWM',
            file_types: ['csv'],
            file_count: 3,
            rows_read: 300,
            error_count: 0,
            warning_count: 0,
            started_at: '2026-11-29T14:30:00Z',
            finished_at: '2026-11-29T14:32:00Z',
            display_context: {
              source_code: 'OWM',
              source_name: 'OWM',
              file_name: null,
              file_count: 3,
              started_at: '2026-11-29T14:30:00Z',
            },
          },
          {
            execution_id: execZeroId,
            organization_id: orgId,
            status: 'completed',
            outcome: 'completed',
            lifecycle: 'completed',
            attempt: 1,
            source: 'WO Status',
            file_types: [],
            file_count: 0,
            rows_read: 0,
            error_count: 0,
            warning_count: 0,
            started_at: '2026-11-29T14:00:00Z',
            finished_at: '2026-11-29T14:01:00Z',
            display_context: {
              source_code: 'WO Status',
              source_name: 'WO Status',
              file_name: null,
              file_count: 0,
              started_at: '2026-11-29T14:00:00Z',
            },
          },
        ],
      });
      return;
    }
    if (url.pathname === `/executions/${execSingleId}`) {
      await json({
        execution_id: execSingleId,
        organization_id: orgId,
        status: 'completed',
        outcome: 'completed',
        lifecycle: 'completed',
        attempt: 1,
        source: 'N-FP',
        pipeline_version: '1.0.0',
        rule_catalog_version: '1.0.0',
        started_at: '2026-11-29T15:00:00Z',
        finished_at: '2026-11-29T15:01:00Z',
        display_context: {
          source_code: 'N-FP',
          source_name: 'N-FP',
          file_name: 'lote_unico_204.csv',
          file_count: 1,
          started_at: '2026-11-29T15:00:00Z',
        },
        counts: {
          files: 1,
          files_received: 1,
          files_accepted: 1,
          files_rejected: 0,
          rows_read: 120,
          valid_records: 120,
          rejected_records: 0,
          normalized_records: 120,
          workorders: 10,
          lots: 5,
          serials: 20,
          classifications: 0,
          pending_items: 0,
          errors: 0,
          warnings: 0,
        },
        state_history: [
          {
            state_version: 1,
            from_state: 'received',
            to_state: 'completed',
            occurred_at: '2026-11-29T15:01:00Z',
            reason: 'Processamento concluído',
            ref_id: 'HIS-1',
          },
        ],
      });
      return;
    }
    if (url.pathname === `/executions/${execSingleId}/divergences`) {
      await json({
        items: [],
        pagination: { page: 1, page_size: 20, total: 0, pages: 0 },
      });
      return;
    }
    if (url.pathname.endsWith('/inspections')) {
      await json([]);
      return;
    }
    if (url.pathname.endsWith('/issues')) {
      await json({
        items: [],
        pagination: { page: 1, page_size: 20, total: 0, pages: 0 },
        sort: 'oldest',
        generated_at: '2026-11-29T15:05:01Z',
      });
      return;
    }
    if (url.pathname.endsWith('/pipeline-summary')) {
      await json({
        execution_id: execDupAuthId,
        status: 'duplicate',
        rows_read: 0,
        valid_records: 0,
        rejected_records: 0,
        normalized_records: 0,
        errors: 0,
        warnings: 0,
      });
      return;
    }
    if (url.pathname === `/imports/${execDupAuthId}`) {
      await json({
        execution_id: execDupAuthId,
        status: 'duplicate',
        source: 'N-FP',
        file_name: 'lote_unico_204.csv',
        started_at: '2026-11-29T15:05:00Z',
        finished_at: '2026-11-29T15:05:01Z',
        failure_reason: null,
        duplicate_of_execution_id: execSingleId,
        duplicate_of: {
          execution_id: execSingleId,
          started_at: '2026-11-29T15:00:00Z',
          submitted_by_display_name: 'Maria Operadora',
          outcome: 'completed',
        },
      });
      return;
    }
    if (url.pathname === `/imports/${execDupAuthId}/result-summary`) {
      await json({
        execution_id: execDupAuthId,
        execution_status: 'duplicate',
        summary_status: 'not_applicable',
        summary: null,
        issues_total: 0,
        generated_at: '2026-11-29T15:05:01Z',
        reason_code: 'duplicate',
        inspection_reason_code: null,
        duplicate_of_execution_id: execSingleId,
        duplicate_of: {
          execution_id: execSingleId,
          started_at: '2026-11-29T15:00:00Z',
          submitted_by_display_name: 'Maria Operadora',
          outcome: 'completed',
        },
      });
      return;
    }
    if (url.pathname === `/imports/${execDupCrossId}`) {
      await json({
        execution_id: execDupCrossId,
        status: 'duplicate',
        source: 'N-FP',
        file_name: 'lote_cross_org.csv',
        started_at: '2026-11-29T15:06:00Z',
        finished_at: '2026-11-29T15:06:01Z',
        failure_reason: null,
        duplicate_of_execution_id: null,
        duplicate_of: null,
      });
      return;
    }
    if (url.pathname === `/imports/${execDupCrossId}/result-summary`) {
      await json({
        execution_id: execDupCrossId,
        execution_status: 'duplicate',
        summary_status: 'not_applicable',
        summary: null,
        issues_total: 0,
        generated_at: '2026-11-29T15:06:01Z',
        reason_code: 'duplicate',
        inspection_reason_code: null,
        duplicate_of_execution_id: null,
        duplicate_of: null,
      });
      return;
    }
    if (url.pathname === '/reports/policy') {
      await json({
        report_types: ['workorder_consolidated', 'oqc_summary'],
        export_formats: ['csv', 'json'],
        schema_version: '1.1.0',
      });
      return;
    }
    if (url.pathname === `/reports/${reportId}/versions/1`) {
      await json({
        version_id: versionId,
        report_id: reportId,
        report_type: 'workorder_consolidated',
        version: 1,
        state: 'succeeded',
        completeness: 'complete',
        execution_id: execSingleId,
        execution_display_context: {
          source_code: 'N-FP',
          source_name: 'N-FP',
          file_name: 'lote_unico_204.csv',
          file_count: 1,
          started_at: '2026-11-29T15:00:00Z',
        },
        organization_id: orgId,
        requested_by_user_id: inactiveUserId,
        requested_by_display_name: null,
        reference_at: '2026-11-29T15:00:00Z',
        created_at: '2026-11-29T15:02:00Z',
        completed_at: '2026-11-29T15:02:05Z',
        schema_version: '1.1.0',
        filters: {},
        data: { kind: 'workorder_consolidated', count: 0, workorders: [] },
      });
      return;
    }
    if (url.pathname === `/reports/${reportId}/versions/1/export`) {
      await route.fulfill({
        status: 200,
        headers: {
          ...headers,
          'content-disposition':
            'attachment; filename="consolidado-workorders-20261129-150000-v1-20400000.csv"',
          'x-content-type-options': 'nosniff',
        },
        contentType: 'text/csv; charset=utf-8',
        body: 'workorder_number,status\n',
      });
      return;
    }
    if (url.pathname === `/admin/users/${adminUserId}`) {
      await json({
        id: adminUserId,
        display_name: 'Ana Administradora',
        status: 'active',
        emails: [
          {
            email: 'ana.admin@example.invalid',
            is_primary: true,
            is_verified: true,
            verification_status: 'verified_by_provider',
          },
        ],
        version: 2,
        created_at: '2026-11-01T12:00:00Z',
        updated_at: '2026-11-29T12:00:00Z',
        deactivated_at: null,
        last_login_at: '2026-11-29T14:00:00Z',
      });
      return;
    }
    if (url.pathname === `/admin/access/users/${adminUserId}/effective-permissions`) {
      await json({ user_id: adminUserId, permissions: [] });
      return;
    }
    await json({ code: 'resource_not_found', message: 'Synthetic missing resource' }, 404);
  });
}

test('exposes readable execution context, preserves detail title across tabs, masks inactive actors, and downloads readable filenames', async ({
  page,
}) => {
  await registerContracts(page);

  // 1. Execution catalog shows readable context for 1, N, and 0 files without raw UUIDs
  await page.goto('/executions');
  const singleRow = page.locator(`button.execution-row[data-execution-id="${execSingleId}"]`);
  const multiRow = page.locator(`button.execution-row[data-execution-id="${execMultiId}"]`);
  const zeroRow = page.locator(`button.execution-row[data-execution-id="${execZeroId}"]`);
  await expect(singleRow).toContainText('Fonte N-FP • lote_unico_204.csv');
  await expect(singleRow).not.toContainText(execSingleId);
  await expect(multiRow).toContainText('Fonte OWM • 3 arquivos');
  await expect(zeroRow).toContainText('Fonte WO Status • Arquivo não disponível');

  // 2. Execution detail displays source + file + date/time and preserves topbar title across tab changes
  await singleRow.click();
  await expect(page).toHaveURL(new RegExp(`/executions/${execSingleId}`));
  const detailSummary = page.locator('.execution-context-summary');
  await expect(detailSummary).toContainText('Fonte N-FP • lote_unico_204.csv');
  await expect(detailSummary).toContainText('29/11/2026');
  await expect(page.locator('.topbar-context')).toContainText('Fonte N-FP • lote_unico_204.csv');
  await expect(page.locator('.topbar-context')).toContainText('29/11/2026');

  // Switching tabs must keep the readable title in the topbar
  await page.getByRole('button', { name: 'Histórico' }).click();
  await expect(page).toHaveURL(/tab=history/);
  await expect(page.locator('.topbar-context')).toContainText('Fonte N-FP • lote_unico_204.csv');
  await expect(page.locator('.topbar-context')).toContainText('29/11/2026');

  // Technical details disclosure holds copyable execution ID
  await page.locator('details.execution-technical-id > summary').click();
  await expect(page.locator('details.execution-technical-id code.technical')).toHaveText(execSingleId);

  // 3. Duplicate import detail: authorized shows origin metadata, cross-org hides it
  await page.goto(`/imports/${execDupAuthId}`);
  const duplicateOrigin = page.locator('.duplicate-origin');
  await expect(duplicateOrigin).toContainText('Maria Operadora');
  await expect(duplicateOrigin).toContainText('29/11/2026');

  await page.goto(`/imports/${execDupCrossId}`);
  await expect(page.locator('.duplicate-origin')).toHaveCount(0);
  await expect(page.getByText('Maria Operadora')).toHaveCount(0);

  // 4. Report detail: readable execution context, masked inactive user, and readable CSV download filename
  await page.goto(`/reports/${reportId}?version=1`);
  await expect(page.locator('.report-facts')).toContainText('Fonte N-FP • lote_unico_204.csv');
  await expect(page.locator('.report-facts')).toContainText('Usuário não disponível');
  const downloadPromise = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Exportar' }).click();
  const download = await downloadPromise;
  expect(download.suggestedFilename()).toBe(
    'consolidado-workorders-20261129-150000-v1-20400000.csv',
  );

  // 5. TV Mode shows readable execution context without raw UUID
  await page.goto('/tv');
  const tvRow = page.locator(`.tv-execution-table tbody tr[data-execution-id="${execSingleId}"]`);
  await expect(tvRow).toContainText('Fonte N-FP • lote_unico_204.csv');
  await expect(tvRow).not.toContainText(execSingleId);

  // 6. Administrative user detail shows authorized display_name in topbar instead of raw UUID
  await page.goto(`/admin/users/${adminUserId}`);
  await expect(page.locator('.topbar-context')).toContainText('Ana Administradora');
  await expect(page.locator('.topbar-context')).not.toContainText(adminUserId);
});

test('validates 390/768/1440 px, light/dark themes, keyboard navigation, and 250% zoom for issue #204', async ({
  browser,
  page,
}, testInfo) => {
  test.setTimeout(120_000);
  await registerContracts(page);

  const scenarios = [
    { name: 'executions-catalog', path: '/executions', expectedText: 'Fonte N-FP • lote_unico_204.csv' },
    { name: 'execution-detail', path: `/executions/${execSingleId}`, expectedText: '29/11/2026' },
    { name: 'duplicate-import', path: `/imports/${execDupAuthId}`, expectedText: 'Maria Operadora' },
    { name: 'report-detail', path: `/reports/${reportId}?version=1`, expectedText: 'Usuário não disponível' },
    { name: 'admin-user-detail', path: `/admin/users/${adminUserId}`, expectedText: 'Ana Administradora' },
    { name: 'tv-mode', path: '/tv', expectedText: 'Fonte N-FP • lote_unico_204.csv' },
  ] as const;

  const viewports = [
    { width: 390, height: 844 },
    { width: 768, height: 1024 },
    { width: 1440, height: 900 },
  ] as const;

  const themes = ['light', 'dark'] as const;
  const screenshotDir = process.env.E2E_204_EVIDENCE_DIR;
  if (screenshotDir) {
    await mkdir(screenshotDir, { recursive: true });
  }
  const responsiveCaptureScenarios = new Set([
    'executions-catalog',
    'execution-detail',
    'duplicate-import',
    'admin-user-detail',
  ]);
  const records: Array<Record<string, unknown>> = [];

  for (const theme of themes) {
    for (const scenario of scenarios) {
      await page.goto(scenario.path);
      await page.evaluate((targetTheme) => {
        document.documentElement.dataset['theme'] = targetTheme;
        localStorage.setItem('synergia.theme', targetTheme);
      }, theme);
      await expect(page.locator('body')).toContainText(scenario.expectedText);
      if (theme === 'dark') {
        await expect
          .poll(() =>
            page.evaluate(() => getComputedStyle(document.body).color),
          )
          .not.toBe('rgb(17, 17, 17)');
      }
      await page.evaluate(() => document.fonts.ready);
      for (const viewport of viewports) {
        await page.setViewportSize(viewport);
        const axe = await new AxeBuilder({ page }).analyze();
        const blocking = axe.violations.filter((v) => ['critical', 'serious'].includes(v.impact ?? ''));
        expect(blocking, `${scenario.name} ${theme} ${viewport.width}px`).toEqual([]);
        const shouldCapture =
          viewport.width === 1440 ||
          (responsiveCaptureScenarios.has(scenario.name) &&
            ((viewport.width === 390 && theme === 'light') ||
              (viewport.width === 768 && theme === 'dark')));
        let screenshotRel: string | null = null;
        if (shouldCapture) {
          const filename = `${scenario.name}-${viewport.width}-${theme}.png`;
          const body = await page.screenshot({ fullPage: true });
          await testInfo.attach(filename, { body, contentType: 'image/png' });
          if (screenshotDir) {
            await writeFile(path.join(screenshotDir, filename), body);
            screenshotRel = `docs/evidence/issue-204/${filename}`;
          }
        }
        records.push({
          scenario: scenario.name,
          route: scenario.path,
          theme,
          viewport: `${viewport.width}x${viewport.height}`,
          zoom: '100%',
          axe_critical_serious: blocking.length,
          screenshot: screenshotRel,
          passed: true,
        });
      }
    }
  }

  // Keyboard navigation + 250% browser zoom emulation (576x360 CSS viewport @ 2.5x DPR = 1440x900 @ 250%)
  for (const zoomTheme of themes) {
    const zoomContext = await browser.newContext({
      viewport: { width: 576, height: 360 },
      deviceScaleFactor: 2.5,
      reducedMotion: 'reduce',
    });
    try {
      const zoomPage = await zoomContext.newPage();
      await registerContracts(zoomPage);
      await zoomPage.goto(`${webOrigin}/executions/${execSingleId}`);
      await zoomPage.evaluate((targetTheme) => {
        document.documentElement.dataset['theme'] = targetTheme;
        localStorage.setItem('synergia.theme', targetTheme);
      }, zoomTheme);
      if (zoomTheme === 'dark') {
        await expect
          .poll(() => zoomPage.evaluate(() => getComputedStyle(document.body).color))
          .not.toBe('rgb(17, 17, 17)');
      }
      const contextSummary = zoomPage.locator('.execution-context-summary');
      await expect(contextSummary).toContainText('Fonte N-FP • lote_unico_204.csv');
      await expect(contextSummary).toContainText('29/11/2026');

      const summary = zoomPage.locator('details.execution-technical-id > summary');
      await summary.focus();
      await expect(summary).toBeFocused();
      await zoomPage.keyboard.press('Enter');
      const techCode = zoomPage.locator('details.execution-technical-id code.technical');
      const copyButton = zoomPage.locator('details.execution-technical-id button');
      await expect(techCode).toBeVisible();
      await expect(copyButton).toBeVisible();

      // Verify zero horizontal clipping or overflow at 250% zoom
      const layoutCheck = await zoomPage.evaluate(() => {
        const vw = document.documentElement.clientWidth;
        const selectors = [
          '.execution-context-summary',
          'details.execution-technical-id code.technical',
          'details.execution-technical-id button',
        ];
        const clipped = selectors
          .map((sel) => {
            const el = document.querySelector(sel);
            if (!el) return { sel, missing: true };
            const rect = el.getBoundingClientRect();
            return { sel, right: Math.ceil(rect.right), vw, overflow: Math.ceil(rect.right) > vw + 1 };
          })
          .filter((item) => 'missing' in item || item.overflow);
        const scrollEl = document.querySelector('.detail-scroll');
        const detailOverflow = scrollEl ? scrollEl.scrollWidth > scrollEl.clientWidth + 1 : false;
        return { clipped, detailOverflow, vw };
      });
      expect(layoutCheck.clipped, `clipped elements at 250% zoom (${zoomTheme})`).toEqual([]);
      expect(layoutCheck.detailOverflow, `horizontal overflow in .detail-scroll at 250% zoom (${zoomTheme})`).toBe(false);

      const zoomFile = `execution-detail-zoom250-${zoomTheme}.png`;
      const zoomBody = await zoomPage.screenshot({ fullPage: true });
      await testInfo.attach(zoomFile, { body: zoomBody, contentType: 'image/png' });
      let zoomRel: string | null = null;
      if (screenshotDir) {
        await writeFile(path.join(screenshotDir, zoomFile), zoomBody);
        zoomRel = `docs/evidence/issue-204/${zoomFile}`;
      }

      records.push({
        scenario: `execution-detail-keyboard-zoom-250-${zoomTheme}`,
        route: `/executions/${execSingleId}`,
        theme: zoomTheme,
        viewport: '576x360@2.5x (1440x900 @ 250%)',
        zoom: '250%',
        keyboard_disclosure_opened: true,
        no_horizontal_clipping: true,
        screenshot: zoomRel,
        passed: true,
      });
    } finally {
      await zoomContext.close();
    }
  }

  const evidencePath = process.env.E2E_204_EVIDENCE_JSON;
  if (evidencePath) {
    let commit = 'unknown';
    try {
      commit = execSync('git rev-parse HEAD', { encoding: 'utf8' }).trim();
    } catch {
      commit = 'unknown';
    }
    const payload = {
      issue: 204,
      title: 'feat(ux): expor identidades legíveis e contexto autorizado das execuções',
      commit,
      validated_at: new Date().toISOString(),
      viewports: viewports.map((v) => `${v.width}x${v.height}`),
      themes: [...themes],
      zoom_levels: ['100%', '250%'],
      keyboard_verified: true,
      total_checks: records.length,
      records,
    };
    await mkdir(path.dirname(evidencePath), { recursive: true });
    await writeFile(evidencePath, `${JSON.stringify(payload, null, 2)}\n`, 'utf8');
    await testInfo.attach('issue-204-validation.json', {
      body: Buffer.from(JSON.stringify(payload, null, 2)),
      contentType: 'application/json',
    });
  }
});
