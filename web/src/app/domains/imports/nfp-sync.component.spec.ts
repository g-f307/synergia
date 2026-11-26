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
});
