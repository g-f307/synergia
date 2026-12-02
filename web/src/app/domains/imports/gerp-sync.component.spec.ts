import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed, fakeAsync, tick } from '@angular/core/testing';

import { GerpSyncComponent } from './gerp-sync.component';
import { GerpRunSummary, GerpSyncStatus } from './gerp.service';

function makeRun(overrides: Partial<GerpRunSummary> = {}): GerpRunSummary {
  return {
    id: 'run-1',
    organization_id: 'org-1',
    trigger_type: 'manual',
    scheduled_day: '2026-12-01',
    from_date: '2026-12-01',
    to_date: '2026-12-01',
    responsibilities: ['NW1', 'NW4'],
    state: 'completed',
    stage: 'completed',
    progress_percent: 100,
    current_organization: null,
    completed_organizations: 2,
    total_organizations: 2,
    attempts: 1,
    error_code: null,
    created_at: '2026-12-01T12:00:00Z',
    started_at: '2026-12-01T12:00:05Z',
    finished_at: '2026-12-01T12:03:00Z',
    updated_at: '2026-12-01T12:03:00Z',
    result_status: 'com_holds',
    total_records: 1,
    ...overrides
  };
}

function makeStatus(overrides: Partial<GerpSyncStatus> = {}): GerpSyncStatus {
  const latest = makeRun();
  return {
    organization_id: 'org-1',
    enabled: true,
    timezone: 'America/Manaus',
    daily_time: '08:00',
    lookback_days: 1,
    responsibilities: ['NW1', 'NW4'],
    next_run_at: '2026-12-02T12:00:00Z',
    updated_at: '2026-12-01T12:03:00Z',
    can_manage: true,
    can_read_holds: true,
    active_run: null,
    latest_run: latest,
    recent_runs: [latest],
    ...overrides
  };
}

describe('GerpSyncComponent', () => {
  let http: HttpTestingController;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [GerpSyncComponent],
      providers: [provideHttpClient(), provideHttpClientTesting()]
    }).compileComponents();
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  it('displays live progress bar when a collection is running', fakeAsync(() => {
    const fixture = TestBed.createComponent(GerpSyncComponent);
    fixture.detectChanges();

    http.expectOne((r) => r.url.endsWith('/integrations/gerp/organizations')).flush([
      { id: 'org-1', display_name: 'Manaus OQC', organization_code: 'NW4' }
    ]);
    tick(0);

    const active = makeRun({
      state: 'collecting',
      stage: 'collecting_org',
      progress_percent: 65,
      current_organization: 'NW4',
      completed_organizations: 1,
      total_organizations: 2,
      result_status: null,
      total_records: null
    });
    http
      .expectOne((r) => r.urlWithParams.includes('/integrations/gerp/sync?organization_id=org-1'))
      .flush(makeStatus({ active_run: active, latest_run: active, recent_runs: [active] }));
    fixture.detectChanges();

    const bar = fixture.nativeElement.querySelector('[role="progressbar"]') as HTMLElement;
    expect(bar).toBeTruthy();
    expect(bar.getAttribute('aria-valuenow')).toBe('65');
    expect(fixture.nativeElement.querySelector('.gerp-shell.is-locked')).toBeTruthy();
    expect(fixture.nativeElement.querySelector('.gerp-lock-overlay')).toBeTruthy();
    expect(fixture.nativeElement.textContent).toContain('NW4');
    const runBtn = fixture.nativeElement.querySelector('.gerp-run-button') as HTMLButtonElement;
    expect(runBtn.disabled).toBeTrue();

    fixture.destroy();
  }));

  it('saves schedule, triggers manual run, and renders synthetic com_holds table', fakeAsync(() => {
    const fixture = TestBed.createComponent(GerpSyncComponent);
    fixture.detectChanges();

    http.expectOne((r) => r.url.endsWith('/integrations/gerp/organizations')).flush([
      { id: 'org-1', display_name: 'Manaus OQC', organization_code: 'NW4' }
    ]);
    tick(0);

    http
      .expectOne((r) => r.urlWithParams.includes('/integrations/gerp/sync?organization_id=org-1'))
      .flush(makeStatus());
    http
      .expectOne((r) => r.url.includes('/integrations/gerp/wip-check'))
      .flush({
        ...makeRun(),
        page: 1,
        page_size: 25,
        result: {
          schema_version: 'gerp-wip-rpa@1.0.0',
          status: 'com_holds',
          filtros: {
            receipt_date_inicio: '2026-12-01',
            receipt_date_fim: '2026-12-01',
            outgoing_status: 'Hold'
          },
          organizacoes: [],
          total_registros: 1,
          holds: [
            {
              organizacao: 'NW4',
              dados: {
                HOLDGROUPCODE: 'NW4H20261201',
                STATUS: 'Hold',
                MODEL: 'OLED55C4'
              }
            }
          ]
        }
      });
    fixture.detectChanges();

    expect(fixture.nativeElement.textContent).toContain('NW4H20261201');
    expect(fixture.nativeElement.textContent).toContain('OLED55C4');

    const timeInput = fixture.nativeElement.querySelector('#gerp-daily-time') as HTMLInputElement;
    timeInput.value = '09:45';
    timeInput.dispatchEvent(new Event('input'));
    fixture.componentInstance.saveSchedule();

    const saveReq = http.expectOne((r) => r.method === 'PUT' && r.url.endsWith('/integrations/gerp/sync'));
    expect(saveReq.request.body.daily_time).toBe('09:45');
    saveReq.flush(makeStatus({ daily_time: '09:45' }));
    fixture.detectChanges();

    fixture.componentInstance.runNow();
    const runReq = http.expectOne((r) => r.method === 'POST' && r.url.endsWith('/integrations/gerp/sync/run'));
    expect(runReq.request.body).toEqual({ organization_id: 'org-1' });
    const queued = makeRun({ state: 'queued', stage: 'queued', progress_percent: 0, result_status: null, total_records: null });
    runReq.flush(makeStatus({ active_run: queued, latest_run: queued, recent_runs: [queued] }));
    fixture.detectChanges();

    expect(fixture.nativeElement.querySelector('[role="progressbar"]')).toBeTruthy();
    fixture.destroy();
  }));
});
