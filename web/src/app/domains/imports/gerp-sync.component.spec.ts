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

  it('auto-follows newly completed runs while preserving explicit historical selection', fakeAsync(() => {
    const fixture = TestBed.createComponent(GerpSyncComponent);
    fixture.detectChanges();

    http.expectOne((r) => r.url.endsWith('/integrations/gerp/organizations')).flush([
      { id: 'org-1', display_name: 'Manaus OQC', organization_code: 'NW4' }
    ]);
    tick(0);

    const run1 = makeRun({ id: 'run-1', updated_at: '2026-12-01T12:03:00Z' });
    http
      .expectOne((r) => r.urlWithParams.includes('/integrations/gerp/sync?organization_id=org-1'))
      .flush(makeStatus({ latest_run: run1, recent_runs: [run1] }));
    const wip1 = http.expectOne((r) => r.urlWithParams.includes('run_id=run-1'));
    wip1.flush({ ...run1, page: 1, page_size: 25, result: null });

    fixture.componentInstance.page.set(2);
    tick(15000);

    const run2 = makeRun({ id: 'run-2', updated_at: '2026-12-01T12:15:00Z' });
    http
      .expectOne((r) => r.urlWithParams.includes('/integrations/gerp/sync?organization_id=org-1'))
      .flush(makeStatus({ latest_run: run2, recent_runs: [run2, run1] }));
    const wip2 = http.expectOne(
      (r) =>
        r.url.includes('/integrations/gerp/wip-check') &&
        r.params.get('run_id') === 'run-2' &&
        r.params.get('page') === '1'
    );
    wip2.flush({ ...run2, page: 1, page_size: 25, result: null });
    expect(fixture.componentInstance.selectedRunId()).toBe('run-2');
    expect(fixture.componentInstance.page()).toBe(1);

    fixture.componentInstance.inspectRun(run1);
    const pinnedReq = http.expectOne(
      (r) =>
        r.url.includes('/integrations/gerp/wip-check') &&
        r.params.get('run_id') === 'run-1' &&
        r.params.get('page') === '1'
    );
    pinnedReq.flush({ ...run1, page: 1, page_size: 25, result: null });
    expect(fixture.componentInstance.pinnedRunId()).toBe('run-1');

    tick(15000);
    const run3 = makeRun({ id: 'run-3', updated_at: '2026-12-01T12:30:00Z' });
    http
      .expectOne((r) => r.urlWithParams.includes('/integrations/gerp/sync?organization_id=org-1'))
      .flush(makeStatus({ latest_run: run3, recent_runs: [run3, run2, run1] }));
    expect(fixture.componentInstance.selectedRunId()).toBe('run-1');

    fixture.componentInstance.followLatestRun();
    const latestReq = http.expectOne(
      (r) =>
        r.url.includes('/integrations/gerp/wip-check') &&
        r.params.get('run_id') === 'run-3' &&
        r.params.get('page') === '1'
    );
    latestReq.flush({ ...run3, page: 1, page_size: 25, result: null });
    expect(fixture.componentInstance.pinnedRunId()).toBeNull();
    expect(fixture.componentInstance.selectedRunId()).toBe('run-3');

    fixture.destroy();
  }));

  it('recovers polling after transient 503 and stops on 401/403', fakeAsync(() => {
    const fixture = TestBed.createComponent(GerpSyncComponent);
    fixture.detectChanges();

    http.expectOne((r) => r.url.endsWith('/integrations/gerp/organizations')).flush([
      { id: 'org-1', display_name: 'Manaus OQC', organization_code: 'NW4' }
    ]);
    tick(0);

    http
      .expectOne((r) => r.urlWithParams.includes('/integrations/gerp/sync?organization_id=org-1'))
      .flush({ message: 'Temporarily unavailable' }, { status: 503, statusText: 'Service Unavailable' });
    expect(fixture.componentInstance.failure()).toBeTruthy();

    tick(15000);
    http
      .expectOne((r) => r.urlWithParams.includes('/integrations/gerp/sync?organization_id=org-1'))
      .flush(makeStatus());
    http
      .expectOne((r) => r.urlWithParams.includes('/integrations/gerp/wip-check'))
      .flush({ ...makeRun(), page: 1, page_size: 25, result: null });
    expect(fixture.componentInstance.failure()).toBeNull();
    expect(fixture.componentInstance.status()).toBeTruthy();

    tick(15000);
    http
      .expectOne((r) => r.urlWithParams.includes('/integrations/gerp/sync?organization_id=org-1'))
      .flush({ message: 'Forbidden' }, { status: 403, statusText: 'Forbidden' });
    expect(fixture.componentInstance.status()).toBeNull();
    expect(fixture.componentInstance.wipCheck()).toBeNull();

    tick(60000);
    http.expectNone((r) => r.urlWithParams.includes('/integrations/gerp/sync?organization_id=org-1'));
    fixture.destroy();
  }));

  it('retries wip-check on subsequent poll after a transient failure for the same run', fakeAsync(() => {
    const fixture = TestBed.createComponent(GerpSyncComponent);
    fixture.detectChanges();

    http.expectOne((r) => r.url.endsWith('/integrations/gerp/organizations')).flush([
      { id: 'org-1', display_name: 'Manaus OQC', organization_code: 'NW4' }
    ]);
    tick(0);

    const status = makeStatus();
    http
      .expectOne((r) => r.urlWithParams.includes('/integrations/gerp/sync?organization_id=org-1'))
      .flush(status);
    http
      .expectOne((r) => r.url.includes('/integrations/gerp/wip-check'))
      .flush({ message: 'Holds temporarily unavailable' }, { status: 503, statusText: 'Service Unavailable' });
    fixture.detectChanges();

    expect(fixture.componentInstance.holdsFailure()).toBeTruthy();
    expect(fixture.componentInstance.wipCheck()).toBeNull();

    tick(15000);
    http
      .expectOne((r) => r.urlWithParams.includes('/integrations/gerp/sync?organization_id=org-1'))
      .flush(status);
    http
      .expectOne((r) => r.url.includes('/integrations/gerp/wip-check'))
      .flush({
        ...makeRun(),
        page: 1,
        page_size: 25,
        result: {
          schema_version: 'gerp-wip-rpa@1.0.0',
          status: 'sem_holds',
          filtros: {
            receipt_date_inicio: '2026-12-01',
            receipt_date_fim: '2026-12-01',
            outgoing_status: 'Hold'
          },
          organizacoes: [],
          total_registros: 0,
          holds: []
        }
      });
    fixture.detectChanges();

    expect(fixture.componentInstance.holdsFailure()).toBeNull();
    expect(fixture.componentInstance.wipCheck()?.result?.status).toBe('sem_holds');
    fixture.destroy();
  }));

  it('manages focus, traps Tab, closes on Escape, and restores focus in cancel modal', fakeAsync(() => {
    const fixture = TestBed.createComponent(GerpSyncComponent);
    fixture.detectChanges();

    http.expectOne((r) => r.url.endsWith('/integrations/gerp/organizations')).flush([
      { id: 'org-1', display_name: 'Manaus OQC', organization_code: 'NW4' }
    ]);
    tick(0);

    const active = makeRun({
      state: 'collecting',
      stage: 'collecting_org',
      progress_percent: 45,
      result_status: null,
      total_records: null
    });
    http
      .expectOne((r) => r.urlWithParams.includes('/integrations/gerp/sync?organization_id=org-1'))
      .flush(makeStatus({ active_run: active, latest_run: active, recent_runs: [active] }));
    fixture.detectChanges();

    const trigger = fixture.nativeElement.querySelector('.gerp-progress-panel button') as HTMLButtonElement;
    document.body.appendChild(fixture.nativeElement);
    trigger.focus();
    trigger.click();
    fixture.detectChanges();

    const dialog = fixture.nativeElement.querySelector('syn-confirmation [role="dialog"]') as HTMLElement;
    expect(dialog).toBeTruthy();
    expect(document.activeElement).toBe(dialog);

    const buttons = Array.from(dialog.querySelectorAll('button')) as HTMLButtonElement[];
    expect(buttons.length).toBeGreaterThanOrEqual(2);
    buttons[buttons.length - 1].focus();
    const tabEvent = new KeyboardEvent('keydown', { key: 'Tab', cancelable: true });
    document.dispatchEvent(tabEvent);
    expect(tabEvent.defaultPrevented).toBeTrue();
    expect(document.activeElement).toBe(buttons[0]);

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    fixture.detectChanges();
    expect(fixture.componentInstance.cancelConfirmOpen()).toBeFalse();
    expect(document.activeElement).toBe(trigger);

    fixture.destroy();
  }));
});
