import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed, discardPeriodicTasks, fakeAsync, tick } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { GmesSyncComponent } from './gmes-sync.component';

describe('GmesSyncComponent', () => {
  it('loads GMES/OQC configuration, sources, status and triggers RPA collection', fakeAsync(() => {
    TestBed.configureTestingModule({
      imports: [GmesSyncComponent],
      providers: [provideHttpClient(), provideHttpClientTesting(), provideRouter([])],
    });
    const http = TestBed.inject(HttpTestingController);
    const fixture = TestBed.createComponent(GmesSyncComponent);
    fixture.detectChanges();

    http.expectOne((r) => r.url.endsWith('/integrations/gmes-oqc/configuration')).flush({
      rpa_enabled: true,
      api_enabled: true,
      available: true,
      primary_channel: 'rpa',
      complementary_channel: 'api',
      reason: null,
      organizations: [],
    });
    http.expectOne((r) => r.url.endsWith('/integrations/gmes-oqc/source-organizations')).flush([
      { organization_id: '220922', organization_name: '[NW1] AZ_LTV', applicable: true },
    ]);
    http.expectOne((r) => r.url.includes('/integrations/gmes-oqc/collections')).flush([]);
    http.expectOne((r) => r.url.endsWith('/integrations/gmes-oqc/synchronizations/organizations')).flush([
      { id: '11111111-1111-1111-1111-111111111111', organization_code: 'ORG-1', display_name: 'Planta 1' },
    ]);

    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('[NW1] AZ_LTV');

    fixture.componentInstance.select('11111111-1111-1111-1111-111111111111');
    tick(0);
    http
      .expectOne((r) => r.url.endsWith('/integrations/gmes-oqc/synchronizations/11111111-1111-1111-1111-111111111111'))
      .flush({
        organization_id: '11111111-1111-1111-1111-111111111111',
        configured: true,
        enabled: true,
        can_manage: true,
        timezone: 'America/Manaus',
        daily_time: '06:00',
        revision: 1,
        next_run_at: null,
        error_code: null,
        window_from: '2026-11-02',
        window_to: '2026-12-02',
        last_collection: null,
        last_published_collection_id: null,
        last_published_execution_id: null,
        last_published_at: null,
      });
    http.expectOne((r) => r.url.includes('/integrations/gmes-oqc/collections')).flush([]);

    fixture.componentInstance.runRpa();
    const triggerReq = http.expectOne((r) => r.method === 'POST' && r.url.endsWith('/integrations/gmes-oqc/rpa/trigger'));
    triggerReq.flush({
      id: '22222222-2222-2222-2222-222222222222',
      organization_id: '11111111-1111-1111-1111-111111111111',
      executor: 'gmes-worker:hybrid',
      from_date: '2026-11-02',
      to_date: '2026-12-02',
      state: 'queued',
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
      created_at: '2026-12-02T17:00:00Z',
      updated_at: '2026-12-02T17:00:00Z',
      finished_at: null,
    });
    http.expectOne((r) => r.url.includes('/integrations/gmes-oqc/collections')).flush([]);

    expect(fixture.componentInstance.queuedCollectionId()).toBe('22222222-2222-2222-2222-222222222222');
    discardPeriodicTasks();
    http.verify();
  }));
});
