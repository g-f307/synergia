import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { ReportScheduleRoutine } from './report-schedule.service';
import { ReportSchedulesComponent, generateUuidV4 } from './report-schedules.component';

function makeRoutine(overrides: Partial<ReportScheduleRoutine> = {}): ReportScheduleRoutine {
  return {
    id: 'routine-1',
    organization_id: 'org-1',
    organization_name: 'Manaus OQC',
    organization_code: 'NW4',
    current_revision: 1,
    next_run_at: '2026-12-04T12:00:00Z',
    created_at: '2026-12-03T12:00:00Z',
    updated_at: '2026-12-03T12:00:00Z',
    definition: {
      schema_version: 'report-email-routine@1.0.0',
      name: 'Resumo Diário OQC',
      organization_id: 'org-1',
      enabled: true,
      timezone: 'America/Manaus',
      daily_time: '08:00',
      frequency: 'daily',
      weekdays: [],
      lookback_days: 7,
      stale_after_hours: 48,
      reports: [
        {
          report_type: 'oqc_summary',
          filters: { state: 'hold', lot_number: 'LOT-01' }
        }
      ],
      export_format: 'csv',
      to: ['gestor@lge.com'],
      cc: ['qualidade@lge.com'],
      empty_policy: 'skip',
      incomplete_policy: 'block'
    },
    latest_occurrence: null,
    ...overrides
  };
}

describe('ReportSchedulesComponent', () => {
  let http: HttpTestingController;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [ReportSchedulesComponent],
      providers: [provideHttpClient(), provideHttpClientTesting(), provideRouter([])]
    }).compileComponents();
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  it('preserves existing filters on edit, renders Blob preview, and preserves idempotency key on retry', () => {
    const fixture = TestBed.createComponent(ReportSchedulesComponent);
    fixture.detectChanges();

    http.expectOne((r) => r.url.endsWith('/reports/schedules/options')).flush({
      organizations: [{ id: 'org-1', display_name: 'Manaus OQC', organization_code: 'NW4' }],
      report_types: ['workorder_consolidated', 'oqc_summary'],
      export_formats: ['csv', 'json'],
      empty_policies: ['skip', 'send_empty'],
      incomplete_policies: ['block', 'send_with_warning']
    });
    const routine = makeRoutine();
    http.expectOne((r) => r.url.endsWith('/reports/schedules')).flush({
      items: [routine],
      total: 1,
      page: 1,
      page_size: 25
    });
    fixture.detectChanges();

    // #2: Edit routine name only -> existing filters must be preserved
    fixture.componentInstance.openEdit(routine);
    http.expectOne((r) => r.url.includes('/reports/schedules/recipients')).flush([
      { normalized_email: 'gestor@lge.com', authorized_at: '2026-12-03T12:00:00Z' },
      { normalized_email: 'qualidade@lge.com', authorized_at: '2026-12-03T12:00:00Z' }
    ]);
    fixture.componentInstance.name.set('Resumo Renomeado');
    fixture.componentInstance.saveRoutine(new Event('submit'));
    const putReq = http.expectOne((r) => r.method === 'PUT' && r.url.endsWith('/reports/schedules/routine-1'));
    expect(putReq.request.body.reports[0].filters).toEqual({ state: 'hold', lot_number: 'LOT-01' });
    putReq.flush({ id: 'routine-1', revision: 2, organization_id: 'org-1', next_run_at: '2026-12-04T12:00:00Z' });
    http.expectOne((r) => r.url.endsWith('/reports/schedules')).flush({
      items: [routine],
      total: 1,
      page: 1,
      page_size: 25
    });

    // #9: Preview uses Blob URL inside sandboxed iframe
    fixture.componentInstance.openPreview(routine);
    http.expectOne((r) => r.url.endsWith('/reports/schedules/routine-1/preview')).flush({
      preview_id: 'preview-view-1',
      routine_id: 'routine-1',
      revision: 1,
      period_start: '2026-11-26T04:00:00Z',
      period_end: '2026-12-03T04:00:00Z',
      reference_at: '2026-12-03T12:00:00Z',
      subject: 'SYNERGIA — Resumo Diário OQC',
      body: 'Resumo',
      html: '<html><head><style>body{color:#222}</style></head><body>Preview</body></html>',
      template_version: 'report-email-v16@1.0.0',
      warnings: [],
      to: ['gestor@lge.com'],
      cc: ['qualidade@lge.com'],
      export_format: 'csv',
      attachments: []
    });
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('iframe.preview-frame')).toBeTruthy();
    expect(fixture.componentInstance.previewUrl()).toBeTruthy();
    fixture.componentInstance.closePreview();

    // #3, #4, #6, #10: Confirmation fetches server preview, shows exact filename,
    // passes reference_at, and reuses request_id across retry
    fixture.componentInstance.requestRun(routine, true);
    http.expectOne((r) => r.url.endsWith('/reports/schedules/routine-1/preview')).flush({
      preview_id: 'preview-run-1',
      routine_id: 'routine-1',
      revision: 1,
      period_start: '2026-11-26T04:00:00Z',
      period_end: '2026-12-03T04:00:00Z',
      reference_at: '2026-12-03T12:00:00Z',
      subject: 'SYNERGIA — Resumo Diário OQC',
      body: 'Resumo',
      html: '<html><body>Preview</body></html>',
      template_version: 'report-email-v16@1.0.0',
      warnings: [],
      to: ['gestor@lge.com'],
      cc: ['qualidade@lge.com'],
      export_format: 'csv',
      attachments: [
        {
          report_type: 'oqc_summary',
          filename: 'oqc_summary_20261203_v1.csv',
          media_type: 'text/csv',
          size_bytes: 18,
          sha256: 'a'.repeat(64),
          content_base64: 'Y29sMQoxCg=='
        }
      ]
    });
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Manaus OQC');
    expect(fixture.nativeElement.textContent).toContain('oqc_summary_20261203_v1.csv');
    const firstKey = fixture.componentInstance.pendingRunRequestId();
    expect(firstKey).toBeTruthy();

    fixture.componentInstance.confirmRun();
    const failedReq = http.expectOne((r) => r.method === 'POST' && r.url.endsWith('/reports/schedules/routine-1/run'));
    expect(failedReq.request.body.request_id).toBe(firstKey);
    expect(failedReq.request.body.reference_at).toBe('2026-12-03T12:00:00Z');
    expect(failedReq.request.body.preview_id).toBe('preview-run-1');
    failedReq.flush({ message: 'Transient error' }, { status: 503, statusText: 'Service Unavailable' });

    fixture.componentInstance.confirmRun();
    const retryReq = http.expectOne((r) => r.method === 'POST' && r.url.endsWith('/reports/schedules/routine-1/run'));
    expect(retryReq.request.body.request_id).toBe(firstKey);
    retryReq.flush({
      id: 'occ-1',
      revision: 1,
      trigger_type: 'manual',
      scheduled_at: '2026-12-03T12:00:00Z',
      period_start: '2026-11-26T04:00:00Z',
      period_end: '2026-12-03T04:00:00Z',
      state: 'queued',
      failure_code: null,
      delivery_id: null,
      is_test: true,
      updated_at: '2026-12-03T12:00:00Z'
    });
    http.expectOne((r) => r.url.endsWith('/reports/schedules')).flush({
      items: [routine],
      total: 1,
      page: 1,
      page_size: 25
    });
    fixture.destroy();
  });

  it('cancels stale organization requests and generates distinct UUID v4 values', () => {
    expect(generateUuidV4()).not.toBe(generateUuidV4());

    const fixture = TestBed.createComponent(ReportSchedulesComponent);
    fixture.detectChanges();

    http.expectOne((r) => r.url.endsWith('/reports/schedules/options')).flush({
      organizations: [
        { id: 'org-1', display_name: 'Org A', organization_code: 'A' },
        { id: 'org-2', display_name: 'Org B', organization_code: 'B' }
      ],
      report_types: ['workorder_consolidated', 'oqc_summary'],
      export_formats: ['csv', 'json'],
      empty_policies: ['skip', 'send_empty'],
      incomplete_policies: ['block', 'send_with_warning']
    });
    http.expectOne((r) => r.url.endsWith('/reports/schedules')).flush({
      items: [],
      total: 0,
      page: 1,
      page_size: 25
    });

    fixture.componentInstance.filterByOrganization('org-1');
    const reqA = http.expectOne((r) => r.params.get('organization_id') === 'org-1');
    fixture.componentInstance.filterByOrganization('org-2');
    expect(reqA.cancelled).toBeTrue();

    const reqB = http.expectOne((r) => r.params.get('organization_id') === 'org-2');
    reqB.flush({
      items: [makeRoutine({ id: 'routine-b', organization_id: 'org-2', organization_name: 'Org B' })],
      total: 1,
      page: 1,
      page_size: 25
    });
    expect(fixture.componentInstance.routines()?.items[0]?.id).toBe('routine-b');

    // #5: Closing and reopening preview cancels the stale preview request
    const routineB = makeRoutine({ id: 'routine-b', organization_id: 'org-2', organization_name: 'Org B' });
    fixture.componentInstance.openPreview(routineB);
    const stalePreview = http.expectOne((r) => r.url.endsWith('/reports/schedules/routine-b/preview'));
    fixture.componentInstance.closePreview();
    expect(stalePreview.cancelled).toBeTrue();

    // Timezone formatting uses routine timezone explicitly (UTC stays 00:00, never local shift)
    const utcRoutine = makeRoutine({
      id: 'routine-utc',
      current_revision: 1,
      definition: { ...makeRoutine().definition, timezone: 'UTC' }
    });
    fixture.componentInstance.requestRun(utcRoutine, false);
    http.expectOne((r) => r.url.endsWith('/reports/schedules/routine-utc/preview')).flush({
      preview_id: 'preview-utc-1',
      routine_id: 'routine-utc',
      revision: 1,
      period_start: '2026-11-26T00:00:00Z',
      period_end: '2026-12-03T00:00:00Z',
      reference_at: '2026-12-03T12:00:00Z',
      subject: 'UTC',
      body: 'UTC',
      html: '<html></html>',
      template_version: 'report-email-v16@1.0.0',
      warnings: [],
      to: ['gestor@lge.com'],
      cc: ['qualidade@lge.com'],
      export_format: 'csv',
      attachments: []
    });
    const summary = fixture.componentInstance.confirmPeriodSummary(utcRoutine);
    expect(summary).toContain('00:00');
    expect(summary).toContain('(UTC)');
    fixture.componentInstance.dismissRunConfirm();

    // Revision drift between list card and preview rejects stale confirmation and refreshes list
    fixture.componentInstance.requestRun(utcRoutine, false);
    http.expectOne((r) => r.url.endsWith('/reports/schedules/routine-utc/preview')).flush({
      preview_id: 'preview-utc-2',
      routine_id: 'routine-utc',
      revision: 2,
      period_start: '2026-11-26T00:00:00Z',
      period_end: '2026-12-03T00:00:00Z',
      reference_at: '2026-12-03T12:00:00Z',
      subject: 'UTC v2',
      body: 'UTC v2',
      html: '<html></html>',
      template_version: 'report-email-v16@1.0.0',
      warnings: [],
      to: ['novo@lge.com'],
      cc: ['qualidade@lge.com'],
      export_format: 'json',
      attachments: []
    });
    expect(fixture.componentInstance.confirmPreview()).toBeNull();
    expect(fixture.componentInstance.confirmRevisionChanged()).toBeTrue();
    http.expectOne((r) => r.url.endsWith('/reports/schedules')).flush({
      items: [],
      total: 0,
      page: 1,
      page_size: 25
    });
    fixture.destroy();
  });
});
