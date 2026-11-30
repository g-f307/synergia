import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed, fakeAsync, tick } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { NfpSyncComponent } from './nfp-sync.component';

describe('NfpSyncComponent', () => {
  let http: HttpTestingController;
  beforeEach(async () => {
    await TestBed.configureTestingModule({ imports: [NfpSyncComponent], providers: [
      provideHttpClient(), provideHttpClientTesting(), provideRouter([])
    ] }).compileComponents();
    http = TestBed.inject(HttpTestingController);
  });
  afterEach(() => http.verify());
  function setup(canManage = true, timezone = 'America/Manaus') {
    const fixture = TestBed.createComponent(NfpSyncComponent);
    fixture.detectChanges();
    http.expectOne(r => r.url.endsWith('/synchronizations/organizations')).flush([
      { id: 'org-a', display_name: 'Synthetic A', organization_code: 'SYN-A' }
    ]);
    http.expectOne(r => r.url.endsWith('/source-organizations')).flush(['NW1', 'NW4']);
    fixture.detectChanges();
    const select = fixture.nativeElement.querySelector('select') as HTMLSelectElement;
    select.value = 'org-a'; select.dispatchEvent(new Event('change')); tick(0); fixture.detectChanges();
    http.expectOne(r => r.url.endsWith('/synchronizations/org-a')).flush({
      organization_id: 'org-a', enabled: false, timezone, daily_time: '02:00',
      can_manage: canManage, coverage: 'partial', from_date:'2026-10-26',to_date:'2026-11-26',
      expected_days:32,covered_days:0,fresh_days:0,next_run_at:'2026-11-27T06:00:00Z',error_code:null,current_run:null
    });
    fixture.detectChanges();
    return fixture;
  }
  it('shows month coverage without requesting dates or credentials', fakeAsync(() => {
    const fixture = setup();
    const element = fixture.nativeElement as HTMLElement;
    expect(element.textContent).toContain('2026-10-26');
    expect(element.textContent).toContain('2026-11-26');
    expect(element.querySelector('input[type=date]')).toBeNull();
    expect(element.querySelector('input[type=password]')).toBeNull();
    expect(element.querySelectorAll('input[type=time]').length).toBe(1);
    fixture.destroy();
  }));
  it('shows real source codes separately from the internal storage destination', fakeAsync(() => {
    const fixture = setup();
    const element = fixture.nativeElement as HTMLElement;
    const sources = element.querySelector('[aria-labelledby="sync-sources"]')!;
    expect(sources.textContent).toContain('NW1');
    expect(sources.textContent).toContain('NW4');
    expect(sources.textContent).not.toContain('Synthetic A');
    expect(element.querySelector('label[for="sync-organization"]')!.textContent).toContain('Destino interno');
    fixture.destroy();
  }));
  it('saves only schedule settings for the explicit destination', fakeAsync(() => {
    const fixture = setup();
    const checkbox = fixture.nativeElement.querySelector('input[type=checkbox]') as HTMLInputElement;
    checkbox.checked = true; checkbox.dispatchEvent(new Event('change'));
    fixture.nativeElement.querySelector('form').dispatchEvent(new Event('submit', {cancelable:true}));
    const request = http.expectOne(r => r.method === 'PUT');
    expect(request.request.url).toContain('/synchronizations/org-a');
    expect(request.request.body).toEqual({enabled:true,timezone:'America/Manaus',daily_time:'02:00'});
    request.flush({}, {status:503,statusText:'Unavailable'});
    fixture.destroy();
  }));
  it('keeps monitoring read-only without manager permission', fakeAsync(() => {
    const fixture = setup(false);
    expect(fixture.nativeElement.querySelector('form')).toBeNull();
    expect(fixture.nativeElement.textContent).toContain('2026-10-26');
    fixture.destroy();
  }));
  it('displays the next run in the schedule timezone rather than the user timezone', fakeAsync(() => {
    const fixture = setup(true, 'America/New_York');
    expect(fixture.nativeElement.textContent).toContain('27/11/2026, 01:00');
    fixture.destroy();
  }));
  it('clears outdated source codes when discovery fails, without hiding schedule coverage', fakeAsync(() => {
    const fixture = setup();
    const element = fixture.nativeElement as HTMLElement;
    element.querySelector<HTMLButtonElement>('section[aria-labelledby="sync-sources"] button')!.click();
    http.expectOne(r => r.url.endsWith('/source-organizations')).flush({}, {status:503,statusText:'Unavailable'});
    fixture.detectChanges();
    const sources = element.querySelector('section[aria-labelledby="sync-sources"]')!;
    expect(sources.textContent).not.toContain('NW1');
    expect(sources.querySelector('[role=alert]')).not.toBeNull();
    expect(element.textContent).toContain('2026-10-26');
    fixture.destroy();
  }));
  it('allows manager to trigger RPA fallback manually and shows collection link', fakeAsync(() => {
    const fixture = setup();
    const buttons = Array.from(fixture.nativeElement.querySelectorAll('footer.actions button')) as HTMLButtonElement[];
    const rpaButton = buttons.find(b => b.textContent?.includes('Executar fallback RPA'))!;
    expect(rpaButton).toBeTruthy();
    rpaButton.click();
    const request = http.expectOne(r => r.method === 'POST' && r.url.endsWith('/integrations/nfp/rpa/trigger'));
    expect(request.request.body.organization_id).toBe('org-a');
    expect(request.request.body.reference_date).toBe('2026-11-26');
    request.flush({ collection_id: 'rpa-col-1', state: 'queued' }, { status: 202, statusText: 'Accepted' });
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Coleta fallback RPA enfileirada.');
    fixture.destroy();
  }));
});
