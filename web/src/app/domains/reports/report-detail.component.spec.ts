import { signal } from '@angular/core';
import { HttpHeaders, HttpResponse } from '@angular/common/http';
import { By } from '@angular/platform-browser';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ActivatedRoute, Router, RouterLink, UrlTree, convertToParamMap, provideRouter } from '@angular/router';
import { BehaviorSubject, Subject, of, throwError } from 'rxjs';

import { SessionService } from '../../core/session.service';
import { ApiFailure } from '../../shared/api/api-error';
import { I18nService } from '../../shared/i18n/i18n.service';
import { reportDetail, reportPage, reportPolicy, reportVersion } from './report.fixtures';
import { ReportDetailComponent } from './report-detail.component';
import { ReportService } from './report.service';

describe('ReportDetailComponent', () => {
  let fixture: ComponentFixture<ReportDetailComponent>; let router: jasmine.SpyObj<Router>; let params: BehaviorSubject<ReturnType<typeof convertToParamMap>>; let api: jasmine.SpyObj<ReportService>;
  const granted = signal(['report.read', 'report.export', 'report.cancel']);
  beforeEach(async () => {
    granted.set(['report.read', 'report.export', 'report.cancel']);
    params = new BehaviorSubject(convertToParamMap({ version: '1', tab: 'data', page: '1', from: '/reports?state=succeeded&page=2' }));
    router = jasmine.createSpyObj<Router>('Router', ['navigate', 'navigateByUrl', 'createUrlTree', 'serializeUrl'], { events: new Subject(), url: '/reports/id?version=1&tab=data' }); router.navigate.and.resolveTo(true); router.navigateByUrl.and.resolveTo(true); router.createUrlTree.and.returnValue({} as UrlTree); router.serializeUrl.and.returnValue('/related');
    api = jasmine.createSpyObj<ReportService>('ReportService', ['policy', 'get', 'versions', 'export', 'cancel']); api.policy.and.returnValue(of(reportPolicy())); api.get.and.returnValue(of(reportDetail())); api.versions.and.returnValue(of(reportPage([reportVersion()]))); api.export.and.returnValue(of(new HttpResponse({ body: new Blob(['safe']), headers: new HttpHeaders({ 'content-disposition': 'attachment; filename="report.csv"' }) })));
    await TestBed.configureTestingModule({ imports: [ReportDetailComponent], providers: [provideRouter([]), { provide: Router, useValue: router }, { provide: ActivatedRoute, useValue: { snapshot: { paramMap: convertToParamMap({ reportId: '11111111-1111-4111-8111-111111111111' }), queryParamMap: convertToParamMap({ from: '/reports?state=succeeded&page=2' }) }, queryParamMap: params.asObservable() } }, { provide: ReportService, useValue: api }, { provide: SessionService, useValue: { hasPermission: (key: string) => granted().includes(key) } }] }).compileComponents();
    fixture = TestBed.createComponent(ReportDetailComponent); fixture.detectChanges();
  });
  it('renders exact snapshot values and related scoped navigation', () => { const text = fixture.nativeElement.textContent as string; const links = [...fixture.nativeElement.querySelectorAll('a')] as HTMLAnchorElement[]; expect(text).toContain('WO-001'); expect(text).toContain('LOT-001'); expect(text).toContain('0'); expect(text).toContain('Não informado'); expect(links.some((link) => link.textContent?.includes('WO-001'))).toBeTrue(); expect(links.some((link) => link.textContent?.includes('LOT-001'))).toBeTrue(); });
  it('does not link a periodic report to a fictitious execution', () => {
    api.get.and.returnValue(of(reportDetail({ execution_id: null as unknown as string })));
    params.next(convertToParamMap({ version: '1', tab: 'summary' }));
    fixture.detectChanges();
    const links = [...fixture.nativeElement.querySelectorAll('a')] as HTMLAnchorElement[];
    expect(links.some((link) => link.getAttribute('href')?.includes('/executions'))).toBeFalse();
    expect(fixture.nativeElement.textContent).toContain('Consolidação por período');
  });
  it('pins Workorder links to the report execution and IAM organization in both report types', () => {
    const reports = [
      reportDetail(),
      reportDetail({ report_type: 'oqc_summary', data: { kind: 'oqc_summary', count: 1, distinct_lots: 1, by_reason: {}, by_priority: {}, by_organization: {}, items: [{ workorder_number: 'WO-002', lot_number: null, organization_code: 'ORG', decision_state: 'pending', reason: null, pending_item_id: null, priority: null, priority_score: null, pending_reason: null, pending_status: null }] } })
    ];
    for (const report of reports) {
      api.get.and.returnValue(of(report));
      params.next(convertToParamMap({ version: '1', tab: 'data' }));
      fixture.detectChanges();
      const link = fixture.debugElement.queryAll(By.directive(RouterLink))
        .find((element) => element.nativeElement.textContent.includes('WO-00'));
      expect(link).toBeDefined();
      expect(link!.injector.get(RouterLink).queryParams).toEqual({
        from: fixture.componentInstance.currentUrl(),
        execution_id: report.execution_id,
        organization_id: report.organization_id
      });
    }
  });
  it('preserves the exact catalog URL when returning', () => { fixture.componentInstance.back(); expect(router.navigateByUrl).toHaveBeenCalledWith('/reports?state=succeeded&page=2'); });
  it('keeps the report viewer inside one fixed frame with a single internal scroll surface', () => {
    const frame = fixture.nativeElement.querySelector('.report-detail') as HTMLElement;
    const scroll = fixture.nativeElement.querySelector('.detail-scroll') as HTMLElement;
    expect(Math.abs(frame.offsetHeight - fixture.nativeElement.clientHeight)).toBeLessThanOrEqual(2);
    expect(getComputedStyle(frame).overflowY).toBe('hidden');
    expect(getComputedStyle(scroll).overflowY).toBe('auto');
  });
  it('uses one concise toolbar without repeating the route hierarchy', () => {
    const toolbar = fixture.nativeElement.querySelector('.detail-toolbar') as HTMLElement;
    expect(toolbar.querySelector('h1')?.textContent).toContain('Visualização do relatório');
    expect(toolbar.querySelector('.back-link')).not.toBeNull();
    expect(toolbar.querySelector('.eyebrow')).toBeNull();
    expect(toolbar.querySelector('.page-subtitle')).toBeNull();
    expect(fixture.nativeElement.querySelector('.report-breadcrumbs')).toBeNull();
  });
  it('places the back action above the title and organizes report identity separately from its facts', () => {
    const toolbar = fixture.nativeElement.querySelector('.detail-toolbar') as HTMLElement;
    expect(toolbar.children[0].classList).toContain('back-link');
    expect(toolbar.children[1].tagName).toBe('H1');
    expect(toolbar.querySelector('.detail-title')).toBeNull();
    expect(fixture.nativeElement.querySelector('.report-overview')).not.toBeNull();
    expect(fixture.nativeElement.querySelector('.report-facts')).not.toBeNull();
  });
  it('shows at most one pagination control for the active report tab', () => {
    expect(fixture.nativeElement.querySelectorAll('syn-pagination').length).toBeLessThanOrEqual(1);
    params.next(convertToParamMap({ version: '1', tab: 'history', historyPage: '1' }));
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelectorAll('syn-pagination').length).toBeLessThanOrEqual(1);
  });
  it('shows history failures instead of hiding them as empty data', async () => { api.versions.and.returnValue(throwError(() => ({ kind: 'unavailable', status: 500, code: 'failure', message: 'safe', correlationId: 'corr', fields: [] } as ApiFailure))); params.next(convertToParamMap({ version: '1', tab: 'history' })); fixture.detectChanges(); expect(fixture.nativeElement.textContent).toContain('Histórico indisponível'); });
  it('renders OQC pending relationships without interpreting content as HTML', () => { api.get.and.returnValue(of(reportDetail({ report_type: 'oqc_summary', data: { kind: 'oqc_summary', count: 1, distinct_lots: 1, by_reason: { hold: 1 }, by_priority: { high: 1 }, by_organization: { ORG: 1 }, items: [{ workorder_number: 'WO-002', lot_number: 'LOT-002', organization_code: 'ORG', decision_state: 'pending', reason: '<script>unsafe()</script>', pending_item_id: 7, priority: 'high', priority_score: 90, pending_reason: 'Review', pending_status: 'open' }] } }))); params.next(convertToParamMap({ version: '1', tab: 'data' })); fixture.detectChanges(); const links = [...fixture.nativeElement.querySelectorAll('a')] as HTMLAnchorElement[]; expect(fixture.nativeElement.textContent).toContain('<script>unsafe()</script>'); expect(fixture.nativeElement.querySelector('script')).toBeNull(); expect(links.some((link) => link.textContent?.includes('Review'))).toBeTrue(); });
  it('supports arrow-key navigation between accessible tabs', () => { const tablist = fixture.nativeElement.querySelector('[role="tablist"]') as HTMLElement; tablist.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true })); expect(router.navigate).toHaveBeenCalledWith([], jasmine.objectContaining({ queryParams: { tab: 'history', page: 1 } })); expect(document.activeElement?.id).toBe('report-tab-history'); });
  it('represents policy failures and withholds export controls', () => { fixture.destroy(); api.policy.and.returnValue(throwError(() => ({ kind: 'unavailable', status: 503, code: 'unavailable', message: 'safe', correlationId: 'policy-correlation', fields: [] } as ApiFailure))); fixture = TestBed.createComponent(ReportDetailComponent); fixture.detectChanges(); expect(fixture.nativeElement.textContent).toContain('Opções indisponíveis'); expect(fixture.componentInstance.canExport()).toBeFalse(); });
  it('represents a forbidden policy distinctly from temporary unavailability', () => {
    fixture.destroy();
    api.policy.and.returnValue(throwError(() => ({ kind: 'forbidden', status: 403, code: 'access_denied', message: 'safe', correlationId: 'policy-403', fields: [] } as ApiFailure)));
    fixture = TestBed.createComponent(ReportDetailComponent); fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('[data-state="forbidden"]')).not.toBeNull();
    expect(fixture.nativeElement.textContent).toContain('Acesso não permitido');
    expect(fixture.nativeElement.textContent).toContain('policy-403');
    expect(fixture.nativeElement.textContent).not.toContain('Opções indisponíveis');
    expect(fixture.componentInstance.canExport()).toBeFalse();
  });
  it('distinguishes generating, completed, partial, stale and failed reports', () => {
    const cases = [
      { report: reportDetail({ state: 'generating', completed_at: null, data: null, created_at: new Date().toISOString() }), expected: 'Em geração' },
      { report: reportDetail(), expected: 'Gerado' },
      { report: reportDetail({ completeness: 'partial' }), expected: 'Cobertura parcial' },
      { report: reportDetail({ state: 'generating', completed_at: null, data: null, created_at: '2020-01-01T00:00:00Z' }), expected: 'Geração possivelmente interrompida' },
      { report: reportDetail({ state: 'failed', completeness: null, data: null, failure_code: 'generation_failed', failure_message: 'internal' }), expected: 'Geração não concluída' }
    ];
    for (const item of cases) { api.get.and.returnValue(of(item.report)); params.next(convertToParamMap({ version: '1', tab: 'summary' })); fixture.detectChanges(); expect(fixture.nativeElement.textContent).toContain(item.expected); }
  });
  it('keeps the partial status badge without rendering a partial-data banner', () => {
    api.get.and.returnValue(of(reportDetail({ completeness: 'partial' })));
    params.next(convertToParamMap({ version: '1', tab: 'summary' }));
    fixture.detectChanges();

    expect(fixture.nativeElement.textContent).toContain('Cobertura parcial');
    expect(fixture.nativeElement.querySelector('syn-state [data-state="partial"]')).toBeNull();
  });
  it('represents forbidden, not-found and unavailable report responses distinctly', () => {
    const cases: Array<{ failure: ApiFailure; expected: string }> = [
      { failure: { kind: 'forbidden', status: 403, code: 'access_denied', message: 'safe', correlationId: 'corr-403', fields: [] }, expected: 'Acesso não permitido' },
      { failure: { kind: 'not-found', status: 404, code: 'resource_not_found', message: 'safe', correlationId: 'corr-404', fields: [] }, expected: 'Relatório não encontrado' },
      { failure: { kind: 'unavailable', status: 500, code: 'internal_error', message: 'safe', correlationId: 'corr-500', fields: [] }, expected: 'Relatórios temporariamente indisponíveis' }
    ];
    for (const item of cases) { api.get.and.returnValue(throwError(() => item.failure)); params.next(convertToParamMap({ version: '1' })); fixture.detectChanges(); expect(fixture.nativeElement.textContent).toContain(item.expected); expect(fixture.nativeElement.textContent).toContain(item.failure.correlationId); }
  });
  it('downloads an authorized export and exposes a forbidden export as a safe state', () => {
    spyOn(URL, 'createObjectURL').and.returnValue('blob:report'); spyOn(URL, 'revokeObjectURL');
    fixture.componentInstance.export();
    expect(api.export).toHaveBeenCalledWith('11111111-1111-4111-8111-111111111111', 1, 'csv');
    api.export.and.returnValue(throwError(() => ({ kind: 'forbidden', status: 403, code: 'access_denied', message: 'safe', correlationId: 'corr-export', fields: [] } as ApiFailure)));
    fixture.componentInstance.export(); fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('[data-state="forbidden"]')).not.toBeNull();
    expect(fixture.nativeElement.textContent).toContain('corr-export');
  });
  it('renders the report viewer and semantic tab labels in English', () => { TestBed.inject(I18nService).configure('en-US'); params.next(convertToParamMap({ version: '1', tab: 'summary' })); fixture.detectChanges(); expect(fixture.nativeElement.textContent).toContain('Report viewer'); expect(fixture.nativeElement.textContent).toContain('Version history'); expect(fixture.nativeElement.querySelector('[role="tab"][aria-controls="report-panel-summary"]')).not.toBeNull(); });
});
