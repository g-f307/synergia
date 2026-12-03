import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed, discardPeriodicTasks, fakeAsync, tick } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { GmesSyncComponent } from './gmes-sync.component';

describe('GmesSyncComponent', () => {
  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [GmesSyncComponent],
      providers: [provideRouter([]), provideHttpClient(), provideHttpClientTesting()],
    }).compileComponents();
  });

  it('loads configuration, renders KPIs, and supports cancelling an active collection', fakeAsync(() => {
    const fixture = TestBed.createComponent(GmesSyncComponent);
    const http = TestBed.inject(HttpTestingController);
    fixture.detectChanges();

    http.expectOne((req) => req.url.endsWith('/integrations/gmes-oqc/configuration')).flush({
      rpa_enabled: true,
      api_enabled: true,
      available: true,
      primary_channel: 'rpa',
      complementary_channel: 'api',
      organizations: [],
    });
    http.expectOne((req) => req.url.endsWith('/integrations/gmes-oqc/source-organizations')).flush([
      { organization_id: '201941', organization_name: 'LGEAZ', applicable: true },
    ]);
    http.expectOne((req) => req.url.includes('/integrations/gmes-oqc/collections')).flush([]);
    http.expectOne((req) => req.url.endsWith('/integrations/gmes-oqc/synchronizations/organizations')).flush([
      { id: 'org-1', organization_code: 'LGEAZ', display_name: 'Manaus' },
    ]);

    tick(0);

    const activeStatus = {
      organization_id: 'org-1',
      configured: true,
      enabled: true,
      can_manage: true,
      timezone: 'America/Manaus',
      daily_time: '06:00',
      revision: 1,
      next_run_at: '2026-05-01T10:00:00Z',
      error_code: null,
      window_from: '2026-04-01',
      window_to: '2026-04-30',
      last_collection: {
        id: 'col-active',
        organization_id: 'org-1',
        executor: 'gmes-worker:hybrid',
        from_date: '2026-04-01',
        to_date: '2026-04-30',
        state: 'collecting_rpa',
        rpa_state: 'pending',
        api_state: 'pending',
        source_organizations: [],
        reconciliation_summary: null,
        execution_id: null,
        error_code: null,
        replay_of: null,
        accepted: 0,
        rejected: 0,
        duplicates: 0,
        units_expected: 0,
        units_done: 0,
        units_failed: 0,
        units: [],
        created_at: '2026-04-20T10:00:00Z',
        updated_at: '2026-04-20T10:00:10Z',
        finished_at: null,
      },
      last_published_collection_id: null,
      last_published_execution_id: null,
      last_published_at: null,
    };

    http.expectOne((req) => req.url.endsWith('/integrations/gmes-oqc/synchronizations/org-1')).flush(activeStatus);
    http.match((req) => req.url.includes('/integrations/gmes-oqc/collections')).forEach((r) => r.flush([]));
    tick(0);
    http
      .match((req) => req.url.endsWith('/integrations/gmes-oqc/synchronizations/org-1'))
      .forEach((r) => r.flush(activeStatus));
    http.match((req) => req.url.includes('/integrations/gmes-oqc/collections')).forEach((r) => r.flush([]));
    fixture.detectChanges();

    const text = fixture.nativeElement.textContent as string;
    expect(text).toContain('LGEAZ');
    expect(text).toContain('40%');

    // Open and confirm cancellation modal
    fixture.componentInstance.requestCancel();
    expect(fixture.componentInstance.cancelConfirmOpen()).toBeTrue();
    fixture.componentInstance.confirmCancel();

    const cancelReq = http.expectOne((req) => req.url.endsWith('/integrations/gmes-oqc/collections/col-active/cancel'));
    expect(cancelReq.request.method).toBe('POST');
    cancelReq.flush({
      ...activeStatus.last_collection,
      state: 'cancelled',
      rpa_state: 'skipped',
      api_state: 'skipped',
      error_code: 'gmes_cancelled',
      finished_at: '2026-04-20T10:00:20Z',
    });
    tick(0);
    http.match((req) => req.url.includes('/integrations/gmes-oqc/')).forEach((r) =>
      r.flush(r.request.url.includes('/collections') ? [] : { ...activeStatus, last_collection: null })
    );
    discardPeriodicTasks();
    fixture.destroy();
  }));
});
