import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ActivatedRoute, Router, UrlTree, convertToParamMap, provideRouter } from '@angular/router';
import { BehaviorSubject, Subject } from 'rxjs';

import { OperationalSearchPage } from './query.models';
import { OperationalSearchComponent } from './operational-search.component';
import { QueryService } from './query.service';

describe('OperationalSearchComponent', () => {
  let fixture: ComponentFixture<OperationalSearchComponent>;
  let response: Subject<OperationalSearchPage>;
  let params: BehaviorSubject<ReturnType<typeof convertToParamMap>>;
  let router: jasmine.SpyObj<Router>;
  let api: jasmine.SpyObj<QueryService>;

  beforeEach(async () => {
    localStorage.removeItem('synergia.operational-search.recent');
    response = new Subject<OperationalSearchPage>();
    api = jasmine.createSpyObj<QueryService>('QueryService', ['search']);
    api.search.and.callFake(() => response.asObservable());
    params = new BehaviorSubject(convertToParamMap({ type: 'workorder', query: '000123', page: '1', pageSize: '10', sort: 'updated_desc' }));
    router = jasmine.createSpyObj<Router>('Router', ['navigate', 'navigateByUrl', 'createUrlTree', 'serializeUrl'], { url: '/search?type=workorder&query=000123&page=1&pageSize=10&sort=updated_desc', events: new Subject() });
    router.navigate.and.resolveTo(true);
    router.createUrlTree.and.returnValue({} as UrlTree);
    router.serializeUrl.and.returnValue('/synthetic-link');
    await TestBed.configureTestingModule({
      imports: [OperationalSearchComponent],
      providers: [
        provideRouter([]),
        { provide: ActivatedRoute, useValue: { queryParamMap: params.asObservable() } },
        { provide: Router, useValue: router },
        { provide: QueryService, useValue: api }
      ]
    }).compileComponents();
    fixture = TestBed.createComponent(OperationalSearchComponent);
    fixture.detectChanges();
  });

  afterEach(() => localStorage.removeItem('synergia.operational-search.recent'));

  it('renders scoped context and keeps leading zeroes in links', () => {
    response.next(page()); fixture.detectChanges();
    const text = fixture.nativeElement.textContent as string;
    expect(text).toContain('000123');
    expect(text).toContain('exec-001');
    expect(text).not.toContain('synergia.operational');
    expect(text).toContain('Consultado em');
    expect(text).toContain('04/09/2026');
  });

  it('uses the shared screen frame without repeating the visible page title', () => {
    const element = fixture.nativeElement as HTMLElement;
    const frame = element.querySelector('.operational-search') as HTMLElement;

    expect(getComputedStyle(frame).borderRadius).toBe('28px');
    expect(getComputedStyle(frame).overflowY).toBe('auto');
    expect(getComputedStyle(frame).alignContent).toBe('start');
    expect(element.querySelector('h1.sr-only')).not.toBeNull();
    expect(element.querySelector('.eyebrow')).toBeNull();
    expect(element.querySelector('.page-subtitle')).toBeNull();
  });

  it('keeps the compact search filters visible and explicitly labelled', () => {
    const element = fixture.nativeElement as HTMLElement;
    const form = element.querySelector('form.search-filters');
    const controls = [...element.querySelectorAll('.search-filters input, .search-filters select')] as Array<HTMLInputElement | HTMLSelectElement>;

    expect(form).not.toBeNull();
    expect(element.querySelector('details.scope-filters')).not.toBeNull();
    expect(controls.length).toBe(9);
    expect(controls.every((control) => !!control.id && !!control.getAttribute('name'))).toBeTrue();
    expect(controls.every((control) => element.querySelector(`label[for="${control.id}"]`))).toBeTrue();
  });

  it('keeps a local history of successful searches and lets the operator repeat one', () => {
    response.next(page());
    fixture.detectChanges();
    const recent = (fixture.nativeElement as HTMLElement).querySelector<HTMLButtonElement>('.recent-search');

    expect(recent?.textContent).toContain('000123');
    expect(JSON.parse(localStorage.getItem('synergia.operational-search.recent') ?? '[]')[0]).toEqual(jasmine.objectContaining({ type: 'workorder', query: '000123' }));

    recent?.click();
    expect(router.navigate).toHaveBeenCalledWith([], jasmine.objectContaining({ queryParams: jasmine.objectContaining({ type: 'workorder', query: '000123', page: 1 }) }));
  });

  it('preserves all filters when changing page', () => {
    response.next(page()); fixture.detectChanges();
    fixture.componentInstance.changePage(2);
    expect(router.navigate).toHaveBeenCalledWith([], jasmine.objectContaining({ queryParams: { type: 'workorder', query: '000123', page: 2, pageSize: 10, sort: 'updated_desc', view: 'current', organization_id: undefined, execution_id: undefined, started_from: undefined, started_to: undefined } }));
  });

  it('distinguishes an existing empty response from an error', () => {
    response.next({ ...page(), items: [], pagination: { page: 1, page_size: 10, total: 0, pages: 0 } }); fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Nenhum resultado');
    expect(fixture.nativeElement.querySelector('[data-state="error"]')).toBeNull();
  });

  it('keeps usable results visible while identifying partial and stale responses', () => {
    const partial = { ...page(), generated_at: '2000-01-01T00:00:00Z', items: [{ ...page().items[0], processing_status: null }] };
    response.next(partial); fixture.detectChanges();

    expect(fixture.nativeElement.querySelector('[data-state="partial"]')).not.toBeNull();
    expect(fixture.nativeElement.querySelector('[data-state="stale"]')).not.toBeNull();
    expect(fixture.nativeElement.textContent).toContain('000123');
  });

  it('explicitly requests current versions by default and preserves snapshot identity in links', () => {
    expect(api.search).toHaveBeenCalledWith('workorder', '000123', 1, 10, 'updated_desc', jasmine.objectContaining({ view: 'current' }));
    const item = { ...page().items[0], organization_id: 'org-a', organization_name: 'Synthetic A', snapshot_id: 42 };
    response.next({ ...page(), view: 'current', items: [item] }); fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Workorders atuais no recorte');
    expect(fixture.nativeElement.textContent).toContain('Synthetic A');
    expect(fixture.componentInstance.detailParams(item)).toEqual({ from: router.url, execution_id: 'exec-001', organization_id: 'org-a' });
  });

  it('restores history, scope, precision and pagination from the URL', () => {
    const selection = { view: 'history', organization_id: '19500000-0000-4000-8000-000000000001', execution_id: 'exec-old', started_from: '2026-10-01T04:00:00Z', started_to: '2026-10-05T03:59:59.999999Z' };
    params.next(convertToParamMap({ type: 'workorder', query: '000123', page: '2', pageSize: '10', sort: 'identifier_asc', ...selection }));
    expect(api.search).toHaveBeenCalledWith('workorder', '000123', 2, 10, 'identifier_asc', jasmine.objectContaining({ view: 'history', startedTo: selection.started_to }));
    response.next({ ...page(), view: 'history' }); fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Histórico de Workorders no recorte');
    expect(fixture.nativeElement.querySelector('.history-link')).toBeNull();
    fixture.componentInstance.changePage(3);
    expect(router.navigate).toHaveBeenCalledWith([], jasmine.objectContaining({ queryParams: { type: 'workorder', query: '000123', page: 3, pageSize: 10, sort: 'identifier_asc', ...selection } }));
    fixture.componentInstance.submit(new Event('submit'));
    expect(router.navigate).toHaveBeenCalledWith([], jasmine.objectContaining({ queryParams: jasmine.objectContaining({ ...selection, page: 1 }) }));
  });

  it('opens scoped history from a current row without losing the applied period', () => {
    params.next(convertToParamMap({ type: 'workorder', query: '000123', started_from: '2026-10-01T00:00:00Z', started_to: '2026-10-05T23:59:59.999999Z' }));
    const item = { ...page().items[0], organization_id: 'org-a', snapshot_id: 42 };
    response.next({ ...page(), view: 'current', items: [item] }); fixture.detectChanges();
    expect(fixture.componentInstance.historyParams(item)).toEqual(jasmine.objectContaining({ view: 'history', organization_id: 'org-a', started_from: '2026-10-01T00:00:00Z', started_to: '2026-10-05T23:59:59.999999Z', page: 1 }));
  });

  it('converts civil dates with the profile timezone and prevents inverted periods', () => {
    fixture.componentInstance.startedFrom.set('2026-10-01T00:00:00');
    fixture.componentInstance.startedTo.set('2026-10-02T00:00:00');
    fixture.componentInstance.submit(new Event('submit'));
    expect(router.navigate).toHaveBeenCalledWith([], jasmine.objectContaining({ queryParams: jasmine.objectContaining({ started_from: '2026-10-01T04:00:00Z', started_to: '2026-10-02T04:00:00Z' }) }));
    router.navigate.calls.reset();
    fixture.componentInstance.startedTo.set('2026-09-30T00:00:00');
    fixture.componentInstance.submit(new Event('submit')); fixture.detectChanges();
    expect(router.navigate).not.toHaveBeenCalled();
    expect(fixture.nativeElement.querySelector('#query-period-error')).not.toBeNull();
  });

  it('clears results and cancels the request for an invalid period in the URL', () => {
    response.next(page());
    const calls = api.search.calls.count();
    params.next(convertToParamMap({ query: '000123', started_from: 'bad-date' }));
    expect(api.search.calls.count()).toBe(calls);
    expect(response.observers.length).toBe(0);
    expect(fixture.componentInstance.result()).toBeNull();
    expect(fixture.componentInstance.loading()).toBeFalse();
  });

  it('does not apply Workorder selection parameters to lots or serials', () => {
    fixture.componentInstance.changeType('lot');
    fixture.componentInstance.submit(new Event('submit'));
    const parameters = router.navigate.calls.mostRecent().args[1]?.queryParams;
    expect(parameters?.['view']).toBeUndefined();
    expect(parameters?.['organization_id']).toBeUndefined();
    params.next(convertToParamMap({ type: 'lot', query: '000123', view: 'current', organization_id: 'org-a' }));
    expect(api.search).toHaveBeenCalledWith('lot', '000123', 1, 25, 'updated_desc', {});
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('#query-view')).toBeNull();
  });

  it('ignores a stale response after the URL starts a newer search', () => {
    const staleResponse = response;
    response = new Subject<OperationalSearchPage>();
    params.next(convertToParamMap({ type: 'serial', query: 'NEW-SERIAL', page: '2', pageSize: '10', sort: 'identifier_asc' }));
    expect(staleResponse.observers.length).toBe(0);

    response.next({ ...page(), entity_type: 'serial', query: 'NEW-SERIAL', items: [{ ...page().items[0], entity_type: 'serial', identifier: 'NEW-SERIAL', workorder_number: 'WO-NEW', serial_number: 'NEW-SERIAL' }] });
    staleResponse.next(page());
    fixture.detectChanges();

    expect(fixture.componentInstance.result()?.query).toBe('NEW-SERIAL');
    expect(fixture.componentInstance.result()?.items[0].identifier).toBe('NEW-SERIAL');
    expect(fixture.nativeElement.textContent).toContain('NEW-SERIAL');
  });
});

function page(): OperationalSearchPage { return { items: [{ entity_type:'workorder',identifier:'000123',execution_id:'exec-001',workorder_number:'000123',lot_number:null,serial_number:null,organization_code:'ORG-1',processing_status:'consolidated',updated_at:'2026-09-04T12:00:00Z' }],pagination:{page:1,page_size:10,total:1,pages:1},sort:'updated_desc',entity_type:'workorder',query:'000123',source:'synergia.operational',generated_at:'2026-09-04T12:00:00Z' }; }
