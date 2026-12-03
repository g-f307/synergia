import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { ReportScheduleRoutine } from './report-schedule.service';
import { ReportSchedulesComponent } from './report-schedules.component';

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
      reports: [{ report_type: 'oqc_summary', filters: {} }],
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

  it('lists routines, opens preview, and confirms explicit test send with recipients', () => {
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

    expect(fixture.nativeElement.textContent).toContain('Resumo Diário OQC');
    expect(fixture.nativeElement.textContent).toContain('gestor@lge.com');

    fixture.componentInstance.openPreview(routine);
    http.expectOne((r) => r.url.endsWith('/reports/schedules/routine-1/preview')).flush({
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
          filename: 'oqc_summary_v1.csv',
          media_type: 'text/csv',
          size_bytes: 14,
          sha256: 'a'.repeat(64),
          content_base64: 'Y29sMQoxCg=='
        }
      ]
    });
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('iframe.preview-frame')).toBeTruthy();
    fixture.componentInstance.closePreview();

    fixture.componentInstance.requestRun(routine, true);
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('qualidade@lge.com');

    fixture.componentInstance.confirmRun();
    const runReq = http.expectOne((r) => r.method === 'POST' && r.url.endsWith('/reports/schedules/routine-1/run'));
    expect(runReq.request.body.test_send).toBeTrue();
    runReq.flush({
      id: 'occ-1',
      revision: 1,
      trigger_type: 'manual',
      scheduled_at: '2026-12-03T12:00:00Z',
      period_start: '2026-11-26T04:00:00Z',
      period_end: '2026-12-03T04:00:00Z',
      state: 'queued',
      failure_code: null,
      delivery_id: null,
      updated_at: '2026-12-03T12:00:00Z'
    });
    http.expectOne((r) => r.url.endsWith('/reports/schedules')).flush({
      items: [routine],
      total: 1,
      page: 1,
      page_size: 25
    });
    fixture.detectChanges();
    expect(fixture.componentInstance.confirmRunRoutine()).toBeNull();
  });

  it('toggles routine state and loads paginated occurrence history', () => {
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

    fixture.componentInstance.toggleEnabled(routine);
    const toggleReq = http.expectOne((r) => r.url.endsWith('/reports/schedules/routine-1/toggle'));
    expect(toggleReq.request.body).toEqual({ enabled: false, expected_revision: 1 });
    toggleReq.flush({ id: 'routine-1', revision: 2, organization_id: 'org-1', next_run_at: null });
    http.expectOne((r) => r.url.endsWith('/reports/schedules')).flush({
      items: [makeRoutine({ current_revision: 2, next_run_at: null })],
      total: 1,
      page: 1,
      page_size: 25
    });

    fixture.componentInstance.openHistory(routine);
    http.expectOne((r) => r.url.endsWith('/reports/schedules/routine-1/occurrences')).flush({
      items: [
        {
          id: 'occ-1',
          revision: 1,
          trigger_type: 'scheduled',
          scheduled_at: '2026-12-03T12:00:00Z',
          period_start: '2026-11-26T04:00:00Z',
          period_end: '2026-12-03T04:00:00Z',
          state: 'accepted',
          failure_code: null,
          delivery_id: 'del-1',
          updated_at: '2026-12-03T12:01:00Z',
          attachments: []
        }
      ],
      total: 1,
      page: 1,
      page_size: 25
    });
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('accepted');
  });
});
