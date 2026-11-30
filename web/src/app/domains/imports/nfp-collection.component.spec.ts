import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed, fakeAsync, tick } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { SessionService } from '../../core/session.service';
import { NfpCollectionComponent } from './nfp-collection.component';

describe('NfpCollectionComponent', () => {
  let http: HttpTestingController;
  beforeEach(async () => {
    await TestBed.configureTestingModule({ imports: [NfpCollectionComponent], providers: [
      provideRouter([]), provideHttpClient(), provideHttpClientTesting(),
      { provide: SessionService, useValue: { hasPermission: () => true } }
    ] }).compileComponents();
    http = TestBed.inject(HttpTestingController);
  });
  afterEach(() => http.verify());
  function setup(available = true) {
    const fixture = TestBed.createComponent(NfpCollectionComponent);
    fixture.detectChanges();
    http.expectOne((r) => r.url.endsWith('/integrations/nfp/configuration')).flush({
      available, max_days: 7, organizations: [
        { id: 'org-a', display_name: 'Synthetic A', organization_code: 'SYN-A' },
        { id: 'org-b', display_name: 'Synthetic B', organization_code: 'SYN-B' }
      ]
    });
    http.expectOne((r) => r.url.endsWith('/integrations/nfp/collections')).flush([]);
    fixture.detectChanges();
    return fixture;
  }

  it('requires an explicit IAM destination and shows scope without credentials', () => {
    const fixture = setup();
    expect(fixture.componentInstance.organizationId()).toBe('');
    expect(fixture.componentInstance.canSubmit()).toBeFalse();
    const element = fixture.nativeElement as HTMLElement;
    expect(element.textContent).toContain('F / SET / Current');
    expect(element.querySelector('input[type=password]')).toBeNull();
    expect(element.querySelectorAll('select option').length).toBe(3);
    fixture.destroy();
  });

  it('does not submit until scope confirmation and sends no external configuration', () => {
    const fixture = setup();
    const c = fixture.componentInstance;
    c.organizationId.set('org-b'); c.fromDate.set('2026-06-15'); c.toDate.set('2026-06-16');
    c.requestConfirmation();
    http.expectNone((r) => r.method === 'POST');
    expect(c.confirmationOpen()).toBeTrue();
    c.submit();
    const request = http.expectOne((r) => r.method === 'POST');
    expect(Object.keys(request.request.body).sort()).toEqual(['from_date', 'idempotency_key', 'organization_id', 'to_date']);
    expect(request.request.body.organization_id).toBe('org-b');
    c.submit();
    http.expectNone((r) => r.method === 'POST');
    request.flush({}, { status: 503, statusText: 'Unavailable' });
    fixture.destroy();
  });

  it('rejects periods beyond seven inclusive days before sending requests', () => {
    const fixture = setup(); const c = fixture.componentInstance;
    c.organizationId.set('org-a'); c.fromDate.set('2026-06-15'); c.toDate.set('2026-06-22');
    expect(c.canSubmit()).toBeFalse();
    c.requestConfirmation();
    expect(c.confirmationOpen()).toBeFalse();
    http.expectNone((r) => r.method === 'POST');
    fixture.destroy();
  });

  it('keeps the manual import available when the integration is disabled', () => {
    const fixture = setup(false);
    expect(fixture.componentInstance.canSubmit()).toBeFalse();
    expect(fixture.nativeElement.querySelector('a[href="/imports/new"]')).not.toBeNull();
    fixture.destroy();
  });

  it('keeps different bucket identities distinct when identifier fragments concatenate equally', () => {
    const fixture = setup();
    const common = { day: '2026-06-15', demand_id: null, production_line: null,
      workorder_number: null, quantity: '1', origins: [] };
    const first = { ...common, plant: 'A', target_id: 'BC' };
    const second = { ...common, plant: 'AB', target_id: 'C' };
    expect(fixture.componentInstance.bucketKey(first)).not.toBe(fixture.componentInstance.bucketKey(second));
    fixture.destroy();
  });

  it('restores persisted progress and reads decimal buckets only after completion', fakeAsync(() => {
    const fixture = setup(); const c = fixture.componentInstance;
    c.collectionId.set('collection-a'); c.watch('collection-a'); tick(0);
    http.expectOne((r) => r.url.endsWith('/collections/collection-a')).flush({
      id: 'collection-a', state: 'collecting', units: [], units_done: 1, units_expected: 2
    });
    http.expectNone((r) => r.url.endsWith('/buckets'));
    tick(3000);
    http.expectOne((r) => r.url.endsWith('/collections/collection-a')).flush({
      id: 'collection-a', state: 'completed', execution_id: 'execution-a', units: [], units_done: 2, units_expected: 2
    });
    http.expectOne((r) => r.url.endsWith('/collections/collection-a/buckets')).flush({
      total: 1, page: 1, page_size: 20, items: [{plant:'SYN-PLANT', target_id:'000012', demand_id:'000034',workorder_number:'000056',
        production_line:'SYN-LINE', day:'2026-06-15',quantity:'4.125000000000',origins:[]}]
    });
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('000056');
    expect(fixture.nativeElement.textContent).toContain('4,125');
    tick(3000); http.expectNone((r) => r.url.endsWith('/collections/collection-a'));
    fixture.destroy();
  }));

  it('clears collection data when access is revoked during polling', fakeAsync(() => {
    const fixture = setup(); const c = fixture.componentInstance;
    c.collectionId.set('collection-a'); c.watch('collection-a'); tick(0);
    http.expectOne((r) => r.url.endsWith('/collections/collection-a')).flush({id:'collection-a',state:'collecting',units:[]});
    tick(3000);
    http.expectOne((r) => r.url.endsWith('/collections/collection-a')).flush({}, {status:403,statusText:'Forbidden'});
    expect(c.collection()).toBeNull();
    fixture.destroy();
  }));

  it('formats zero, exponential fractions, and large decimals without BigInt errors', () => {
    const fixture = setup();
    const c = fixture.componentInstance;
    expect(c.quantity('0E-12')).toBe('0');
    expect(c.quantity('0.000000000000')).toBe('0');
    expect(c.quantity('1E-12')).toBe('0,000000000001');
    expect(c.quantity('1.5E+6')).toBe('1.500.000');
    expect(c.quantity('1234567890123456789012345.123456789012')).toBe(
      '1.234.567.890.123.456.789.012.345,123456789012'
    );
    expect(c.quantity(null)).toBe('Não informado');
    fixture.destroy();
  });
});
