import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ActivatedRoute, Router, UrlTree, convertToParamMap, provideRouter } from '@angular/router';
import { BehaviorSubject, Subject } from 'rxjs';

import { ConsolidatedWorkorder } from './query.models';
import { QueryService } from './query.service';
import { WorkorderDetailComponent } from './workorder-detail.component';

describe('WorkorderDetailComponent', () => {
  let fixture: ComponentFixture<WorkorderDetailComponent>;
  let response: Subject<ConsolidatedWorkorder>;
  let router: jasmine.SpyObj<Router>;
  let path: BehaviorSubject<ReturnType<typeof convertToParamMap>>;
  let params: BehaviorSubject<ReturnType<typeof convertToParamMap>>;
  let api: jasmine.SpyObj<QueryService>;

  beforeEach(async () => {
    response = new Subject<ConsolidatedWorkorder>();
    path = new BehaviorSubject(convertToParamMap({ workorderNumber: 'WO-001' }));
    params = new BehaviorSubject(convertToParamMap({ execution_id: 'exec-001', organization_id: '19500000-0000-4000-8000-000000000001', from: '/dashboard/related/workorders?page=2' }));
    api = jasmine.createSpyObj<QueryService>('QueryService', ['workorder']);
    api.workorder.and.callFake(() => response.asObservable());
    router = jasmine.createSpyObj<Router>('Router', ['navigateByUrl','createUrlTree','serializeUrl'], { events: new Subject(), url: '/workorders/WO-001?execution_id=exec-001&from=%2Fdashboard%2Frelated%2Fworkorders%3Fpage%3D2' });
    router.createUrlTree.and.returnValue({} as UrlTree); router.serializeUrl.and.returnValue('/synthetic-link');
    await TestBed.configureTestingModule({ imports:[WorkorderDetailComponent],providers:[provideRouter([]),{provide:Router,useValue:router},{provide:ActivatedRoute,useValue:{paramMap:path.asObservable(),queryParamMap:params.asObservable()}},{provide:QueryService,useValue:api}] }).compileComponents();
    fixture=TestBed.createComponent(WorkorderDetailComponent);fixture.detectChanges();
  });

  it('distinguishes missing, real zero, and populated quantities',()=>{
    response.next(result());fixture.detectChanges();
    const metrics=[...fixture.nativeElement.querySelectorAll('.metrics strong')].map((node:Element)=>node.textContent?.trim());
    expect(metrics[0]).toBe('Não informado');
    expect(metrics[1]).toBe('0');
    expect(metrics[2]).toBe('8');
  });

  it('shows related records and sanitized logical provenance',()=>{
    response.next(result());fixture.detectChanges();const text=fixture.nativeElement.textContent as string;
    expect(text).toContain('LOT-001');expect(text).toContain('SER-001');expect(text).toContain('OWM');expect(text).toContain('Decisão OQC pendente');
    expect(text).not.toContain('/internal/imports');expect(text).not.toContain('source_file_id');
  });

  it('preserves the current Workorder as the parent of linked lots',()=>{
    response.next(result());fixture.detectChanges();
    const linkCall=router.createUrlTree.calls.allArgs().find(([commands])=>JSON.stringify(commands)===JSON.stringify(['/lots','LOT-001']));
    expect(linkCall?.[1]?.queryParams?.['from']).toBe(router.url);
  });

  it('omits response-quality banners while keeping the operational partial-release state',()=>{
    response.next({ ...result(), workorder: { ...result().workorder, updated_at: '2000-01-01T00:00:00Z' } });fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('[data-state="partial"]')).toBeNull();
    expect(fixture.nativeElement.querySelector('[data-state="stale"]')).toBeNull();
    expect(fixture.nativeElement.textContent).not.toContain('Resposta parcial');
    expect(fixture.nativeElement.textContent).not.toContain('Dados desatualizados');
    expect(fixture.nativeElement.textContent).toContain('Workorder com liberação parcial');
  });

  it('uses one consistent surface with an internally scrolling detail body',()=>{
    response.next(result());fixture.detectChanges();
    const page=fixture.nativeElement.querySelector('.workorder-detail') as HTMLElement;
    const body=fixture.nativeElement.querySelector('.detail-scroll') as HTMLElement;
    expect(getComputedStyle(page).overflow).toBe('hidden');
    expect(getComputedStyle(body).overflowY).toBe('auto');
    expect(fixture.nativeElement.querySelectorAll('.card').length).toBe(0);
    expect(fixture.nativeElement.querySelector('h1')?.textContent).toContain('Detalhes do Workorder');
    expect(fixture.nativeElement.querySelector('h1')?.classList).not.toContain('sr-only');
    expect(fixture.nativeElement.querySelector('.eyebrow')).toBeNull();
    expect(fixture.nativeElement.querySelector('.status-icon')).toBeNull();
  });

  it('loads the exact execution and IAM organization, with its period', () => {
    params.next(convertToParamMap({ execution_id: 'exec-old', organization_id: '19500000-0000-4000-8000-000000000001', started_from: '2026-10-01T00:00:00Z', started_to: '2026-10-05T23:59:59.999999Z' }));
    expect(api.workorder).toHaveBeenCalledWith('WO-001', 'exec-old', jasmine.objectContaining({ organizationId: '19500000-0000-4000-8000-000000000001', startedTo: '2026-10-05T23:59:59.999999Z' }));
  });

  it('cancels the previous request and clears all protected sections when selection changes', () => {
    response.next(result()); fixture.detectChanges();
    const old = response;
    response = new Subject<ConsolidatedWorkorder>();
    params.next(convertToParamMap({ execution_id: 'exec-new' }));
    fixture.detectChanges();
    expect(old.observers.length).toBe(0);
    expect(fixture.componentInstance.result()).toBeNull();
    expect(fixture.nativeElement.querySelector('.metrics')).toBeNull();
    old.next(result());
    response.error({ kind: 'forbidden', status: 403, code: 'access_denied', message: '', correlationId: null, fields: [] });
    fixture.detectChanges();
    expect(fixture.componentInstance.result()).toBeNull();
    expect(fixture.nativeElement.querySelector('[data-state="forbidden"]')).not.toBeNull();
  });

  it('reacts to Workorder route changes and releases the request on destruction', () => {
    const old = response;
    response = new Subject<ConsolidatedWorkorder>();
    path.next(convertToParamMap({ workorderNumber: '000002' }));
    expect(old.observers.length).toBe(0);
    expect(api.workorder).toHaveBeenCalledWith('000002', 'exec-001', jasmine.any(Object));
    fixture.destroy();
    expect(response.observers.length).toBe(0);
  });

  it('explains ambiguity without choosing an organization or retrying', () => {
    const calls = api.workorder.calls.count();
    response.error({ kind: 'conflict', status: 409, code: 'ambiguous_workorder', message: '', correlationId: null, fields: [] });
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Selecione a organização');
    expect(api.workorder.calls.count()).toBe(calls);
    expect(fixture.componentInstance.result()).toBeNull();
  });

  it('rejects invalid periods locally and does not retain the previous result', () => {
    response.next(result());
    const calls = api.workorder.calls.count();
    params.next(convertToParamMap({ started_from: '2026-10-05T00:00:00Z', started_to: '2026-10-01T00:00:00Z' }));
    expect(api.workorder.calls.count()).toBe(calls);
    expect(fixture.componentInstance.result()).toBeNull();
    expect(response.observers.length).toBe(0);
  });

  it('preserves search history and report URLs but rejects external return targets', () => {
    for (const from of ['/search?view=history&organization_id=org-a&page=3&query=000123', '/reports/11111111-1111-4111-8111-111111111111?version=2&tab=data&page=3']) {
      params.next(convertToParamMap({ from }));
      fixture.componentInstance.back();
      expect(router.navigateByUrl).toHaveBeenCalledWith(from);
    }
    for (const from of ['https://example.invalid', '//example.invalid', '/search-evil', '/reports/../admin']) {
      params.next(convertToParamMap({ from }));
      expect(fixture.componentInstance.returnUrl()).toBe('/search');
    }
  });

  it('returns to the exact originating Workorders URL',()=>{fixture.componentInstance.back();expect(router.navigateByUrl).toHaveBeenCalledWith('/dashboard/related/workorders?page=2')});

  it('displays separate processing and partial data coverage badges with grouped missing details', () => {
    const partial = result();
    partial.workorder = {
      ...partial.workorder,
      planned_quantity: 10,
      produced_quantity: null,
      received_quantity: 8,
      released_quantity: null,
      pending_quantity: null,
      retained_quantity: null,
      partially_released: null,
      data_coverage: {
        status: 'partial',
        missing_sources: ['GMES/OQC', 'TMS'],
        quantity_fields_missing: ['produced_quantity', 'released_quantity', 'pending_quantity', 'retained_quantity']
      }
    };
    partial.data_coverage = partial.workorder.data_coverage;
    response.next(partial); fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('.status-pill')?.textContent?.trim()).toBe('Processamento consolidado');
    expect(el.querySelector('.coverage-pill')?.getAttribute('data-coverage')).toBe('partial');
    expect(el.querySelector('.coverage-pill')?.textContent?.trim()).toBe('Dados parciais');
    expect(el.querySelector('[data-coverage-group="missing-sources"]')?.textContent).toContain('GMES/OQC');
    expect(el.querySelector('[data-coverage-group="missing-sources"]')?.textContent).toContain('TMS');
    expect(el.querySelector('[data-coverage-group="missing-quantities"]')?.textContent).toContain('Produzida');
    expect(el.querySelector('[data-coverage-group="missing-quantities"]')?.textContent).toContain('Retida');
    const details = el.querySelector('details.coverage-details') as HTMLDetailsElement;
    expect(details).not.toBeNull();
    expect(details.open).toBeFalse();
  });

  it('shows unverifiable coverage without inventing missing sources when provenance is absent', () => {
    const legacy = result();
    legacy.provenance = [];
    legacy.data_coverage = { status: 'unknown', missing_sources: [], quantity_fields_missing: ['planned_quantity'] };
    legacy.workorder = { ...legacy.workorder, data_coverage: legacy.data_coverage };
    response.next(legacy); fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('.coverage-pill')?.getAttribute('data-coverage')).toBe('unknown');
    expect(el.querySelector('.coverage-pill')?.textContent?.trim()).toBe('Cobertura não verificável');
    expect(el.querySelector('[data-coverage-group="missing-sources"]')).toBeNull();
    expect(el.querySelector('[data-coverage-group="missing-quantities"]')?.textContent).toContain('Planejada');
    expect(el.textContent).toContain('evidência suficiente');
    expect(el.textContent).not.toContain('não possui proveniência persistida');
  });

  it('shows neutral unknown coverage message even when persisted provenance exists', () => {
    const unknownWithProv = result();
    unknownWithProv.data_coverage = { status: 'unknown', missing_sources: [], quantity_fields_missing: [] };
    unknownWithProv.workorder = {
      ...unknownWithProv.workorder,
      planned_quantity: 10,
      data_coverage: unknownWithProv.data_coverage
    };
    response.next(unknownWithProv); fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('.coverage-pill')?.getAttribute('data-coverage')).toBe('unknown');
    expect(el.querySelector('.coverage-pill')?.textContent?.trim()).toBe('Cobertura não verificável');
    expect(el.textContent).toContain('evidência suficiente');
    expect(el.textContent).not.toContain('não possui proveniência persistida');
    expect(el.querySelector('.provenance')?.textContent).toContain('OWM');
  });

  it('shows complete coverage with real zero quantities and omits missing groups', () => {
    const complete = result();
    complete.workorder = {
      ...complete.workorder,
      planned_quantity: 10,
      produced_quantity: 0,
      received_quantity: 0,
      released_quantity: 0,
      pending_quantity: 0,
      retained_quantity: 0,
      partially_released: false,
      data_coverage: { status: 'complete', missing_sources: [], quantity_fields_missing: [] }
    };
    complete.data_coverage = complete.workorder.data_coverage;
    response.next(complete); fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('.status-pill')?.textContent?.trim()).toBe('Processamento consolidado');
    expect(el.querySelector('.coverage-pill')?.getAttribute('data-coverage')).toBe('complete');
    expect(el.querySelector('.coverage-pill')?.textContent?.trim()).toBe('Dados completos');
    expect(el.querySelector('.coverage-groups')).toBeNull();
    expect(el.querySelector('details.coverage-details')).toBeNull();
  });

  it('renders active, closed, and unknown classification states with domain labels', () => {
    const payload = result();
    payload.classifications = [
      { classification_id: 'c-active', rule_id: 'oqc_hold', state: 'active', entity_type: 'workorder', entity_id: 'WO-001', justification: 'Ativa', reason: null, data_quality: 'complete' },
      { classification_id: 'c-closed', rule_id: 'oqc_pass', state: 'closed', entity_type: 'workorder', entity_id: 'WO-001', justification: 'Encerrada', reason: null, data_quality: 'complete' },
      { classification_id: 'c-unknown', rule_id: 'oqc_pending', state: 'mystery_state', entity_type: 'workorder', entity_id: 'WO-001', justification: 'Desconhecida', reason: null, data_quality: 'partial' }
    ];
    response.next(payload); fixture.detectChanges();
    const states = Array.from(
      (fixture.nativeElement as HTMLElement).querySelectorAll('.detail-section:nth-of-type(4) .record-state')
    ).map((node) => node.textContent?.trim());
    expect(states).toEqual(['Ativa', 'Encerrada', 'Tipo não reconhecido']);
  });
});

function result():ConsolidatedWorkorder{return{workorder:{organization_id:'19500000-0000-4000-8000-000000000001',organization_name:'Synthetic A',snapshot_id:17,execution_id:'exec-001',workorder_number:'WO-001',organization_code:'ORG-1',processing_status:'consolidated',planned_quantity:null,produced_quantity:0,received_quantity:8,released_quantity:6,pending_quantity:2,retained_quantity:1,partially_released:true,lots:['LOT-001'],serials:['SER-001'],updated_at:'2026-09-04T12:00:00Z'},classifications:[{classification_id:'c-1',rule_id:'partial_release',state:'active',entity_type:'workorder',entity_id:'WO-001',justification:'Synthetic',reason:null,data_quality:'partial'}],pending_items:[{id:7,execution_id:'exec-001',workorder_number:'WO-001',lot_number:'LOT-001',serial_number:'SER-001',category:'oqc_pending',reason:'Synthetic',status:'open',priority:'high',updated_at:'2026-09-04T12:00:00Z'}],provenance:[{field_name:'received_quantity',source:'OWM',observed_value:8,created_at:'2026-09-04T12:00:00Z'}]}}
