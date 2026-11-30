import { Component, computed, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { catchError, combineLatest, EMPTY, map, of, switchMap } from 'rxjs';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';

import { ApiFailure } from '../../shared/api/api-error';
import { businessRuleLabel, classificationStateLabel as businessClassificationStateLabel, dataQualityLabel, freeTextDisplay, priorityLabel as businessPriorityLabel, processingStatusLabel, sourceDisplayLabel } from '../../shared/i18n/business-labels';
import { I18nService } from '../../shared/i18n/i18n.service';
import { StateComponent, UiState } from '../../shared/ui/ui-kit';
import { ConsolidatedWorkorder, Workorder, WorkorderCoverageStatus, WorkorderDataCoverage } from './query.models';
import { workorderSelectionFromParams } from './workorder-selection';
import { QueryService } from './query.service';

@Component({
  imports: [RouterLink, StateComponent],
  template: `
    <section class="workorder-detail" aria-labelledby="workorder-title">
      <header class="detail-toolbar">
        <button type="button" class="back-link" (click)="back()"><span aria-hidden="true">←</span>{{ i18n.t('queries.backWorkorders') }}</button>
        <h1 id="workorder-title">{{ i18n.t('queries.workorderDetailTitle') }}</h1>
      </header>

      <div class="detail-scroll" tabindex="0">
        @if (loading()) {
          <syn-state state="loading" [title]="i18n.t('queries.loadingTitle')" [message]="i18n.t('queries.loadingDetail')" />
        }
        @if (failureState(); as state) {
          <syn-state [state]="state" [title]="failureTitle()" [message]="failureMessage()" />
        }
        @if (result(); as current) {
          <section class="overview" [attr.aria-label]="i18n.t('queries.status')">
            <div class="status-summary">
              <div><small>{{ i18n.t('queries.processing') }}</small><strong class="status-pill" [attr.data-state]="statusKind(current.workorder.processing_status)">{{ statusLabel(current.workorder.processing_status) }}</strong></div>
              <div><small>{{ i18n.t('queries.dataCoverage') }}</small><strong class="coverage-pill" [attr.data-coverage]="coverage(current).status">{{ coverageLabel(coverage(current).status) }}</strong></div>
            </div>
            <dl class="metadata">
              <div><dt>{{ i18n.t('queries.organization') }}</dt><dd>{{ current.workorder.organization_name || current.workorder.organization_id }}</dd></div>
              <div><dt>{{ i18n.t('queries.organizationCode') }}</dt><dd>{{ current.workorder.organization_code || i18n.t('common.notAvailable') }}</dd></div>
              <div><dt>{{ i18n.t('queries.execution') }}</dt><dd><a class="technical" [routerLink]="['/executions',current.workorder.execution_id]" [queryParams]="{from:returnUrl()}">{{ current.workorder.execution_id }}</a></dd></div>
              <div><dt>{{ i18n.t('queries.updatedAt') }}</dt><dd><time [attr.datetime]="i18n.toIsoDateTime(current.workorder.updated_at)">{{ i18n.formatDetailDateTime(current.workorder.updated_at) }}</time></dd></div>
            </dl>
          </section>

          <section class="detail-section quantities-section">
            <header><h2>{{ i18n.t('queries.quantities') }}</h2></header>
            <div class="metrics">
              @for (quantity of quantities(current.workorder); track quantity.key) {
                <div><span>{{ i18n.t(quantity.label) }}</span><strong>{{ quantity.value === null ? i18n.t('common.notAvailable') : i18n.formatNumber(quantity.value) }}</strong></div>
              }
            </div>
            @if (coverage(current); as cov) {
              @if (cov.status === 'unknown') {
                <p class="inline-note">{{ i18n.t('queries.dataCoverage.unknownHelp') }}</p>
              }
              @if (cov.missing_sources.length || cov.quantity_fields_missing.length) {
                <div class="coverage-groups">
                  @if (cov.missing_sources.length) {
                    <div class="coverage-group" data-coverage-group="missing-sources">
                      <h3>{{ i18n.t('queries.dataCoverage.missingSources') }} <span>{{ cov.missing_sources.length }}</span></h3>
                      <ul class="coverage-chips">@for (source of cov.missing_sources; track source) {<li>{{ sourceLabel(source) }}</li>}</ul>
                    </div>
                  }
                  @if (cov.quantity_fields_missing.length) {
                    <div class="coverage-group" data-coverage-group="missing-quantities">
                      <h3>{{ i18n.t('queries.dataCoverage.missingQuantities') }} <span>{{ cov.quantity_fields_missing.length }}</span></h3>
                      <ul class="coverage-chips">@for (field of cov.quantity_fields_missing; track field) {<li>{{ quantityFieldLabel(field) }}</li>}</ul>
                    </div>
                  }
                </div>
              }
              @if (cov.status !== 'complete') {
                <details class="coverage-details">
                  <summary>{{ i18n.t('queries.dataCoverage.technicalDetails') }}</summary>
                  <dl class="technical">
                    <div><dt>processing_status</dt><dd>{{ current.workorder.processing_status }}</dd></div>
                    <div><dt>data_coverage.status</dt><dd>{{ cov.status }}</dd></div>
                    <div><dt>missing_sources</dt><dd>{{ cov.missing_sources.length ? cov.missing_sources.join(', ') : i18n.t('common.notAvailable') }}</dd></div>
                    <div><dt>quantity_fields_missing</dt><dd>{{ cov.quantity_fields_missing.length ? cov.quantity_fields_missing.join(', ') : i18n.t('common.notAvailable') }}</dd></div>
                  </dl>
                </details>
              }
            }
            @if(current.workorder.partially_released===null){<p class="inline-note">{{ i18n.t('queries.partialUnknown') }}</p>}
            @else if(current.workorder.partially_released){<p class="inline-note partial">{{ i18n.t('queries.partialRelease') }}</p>}
          </section>

          <section class="detail-section related-section">
            <header><h2>{{ i18n.t('queries.relatedEntities') }}</h2></header>
            <div class="related-columns">
              <div>
                <h3>{{ i18n.t('queries.lots') }} <span>{{ current.workorder.lots.length }}</span></h3>
                @if(!current.workorder.lots.length){<p class="empty-copy">{{ i18n.t('queries.none') }}</p>}
                <div class="link-list">@for(lot of current.workorder.lots;track lot){<a class="entity-link technical" [routerLink]="['/lots',lot]" [queryParams]="{from:currentUrl(),execution_id:current.workorder.execution_id}">{{ lot }}<span aria-hidden="true">›</span></a>}</div>
              </div>
              <div>
                <h3>{{ i18n.t('queries.serials') }} <span>{{ current.workorder.serials.length }}</span></h3>
                @if(!current.workorder.serials.length){<p class="empty-copy">{{ i18n.t('queries.none') }}</p>}
                <div class="link-list">@for(serial of current.workorder.serials;track serial){<a class="entity-link technical" [routerLink]="['/serials',serial]" [queryParams]="{from:currentUrl(),execution_id:current.workorder.execution_id}">{{ serial }}<span aria-hidden="true">›</span></a>}</div>
              </div>
            </div>
          </section>

          <section class="detail-section">
            <header><h2>{{ i18n.t('queries.classifications') }}</h2><span class="count">{{ current.classifications.length }}</span></header>
            @if(!current.classifications.length){<p class="empty-copy">{{ i18n.t('queries.none') }}</p>}
            <div class="record-list">@for(item of current.classifications;track item.classification_id){<article><div><strong>{{ ruleLabel(item.rule_id) }}</strong><span class="record-state">{{ classificationStateLabel(item.state) }}</span></div><p>{{ item.justification }}</p><small>{{ qualityLabel(item.data_quality) }}</small></article>}</div>
          </section>

          <section class="detail-section">
            <header><h2>{{ i18n.t('queries.pending') }}</h2><span class="count">{{ current.pending_items.length }}</span></header>
            @if(!current.pending_items.length){<p class="empty-copy">{{ i18n.t('queries.none') }}</p>}
            <div class="record-list">@for(item of current.pending_items;track item.id){<article><div><strong>{{ ruleLabel(item.category) }}</strong><span class="record-state">{{ statusLabel(item.status) }}</span></div><p>{{ reasonLabel(item.reason) }}</p><small>{{ priorityLabel(item.priority) }} · <time [attr.datetime]="i18n.toIsoDateTime(item.updated_at)">{{ i18n.formatTableDateTime(item.updated_at) }}</time></small></article>}</div>
          </section>

          <section class="detail-section provenance-section">
            <header><div><h2>{{ i18n.t('queries.provenance') }}</h2><p>{{ i18n.t('queries.provenanceHelp') }}</p></div><span class="count">{{ current.provenance.length }}</span></header>
            @if(!current.provenance.length){<p class="empty-copy">{{ i18n.t('queries.none') }}</p>}
            <dl class="provenance">@for(item of current.provenance;track $index){<div><dt>{{ item.field_name }}</dt><dd><strong>{{ sourceLabel(item.source) }}</strong><span>{{ observed(item.observed_value) }}</span><time [attr.datetime]="i18n.toIsoDateTime(item.created_at)">{{ i18n.formatTableDateTime(item.created_at) }}</time></dd></div>}</dl>
          </section>
        }
      </div>
    </section>
  `,
  styleUrl: './workorder-detail.component.css'
})
export class WorkorderDetailComponent {
  readonly i18n = inject(I18nService);
  private readonly route = inject(ActivatedRoute);
  private readonly router = inject(Router);
  private readonly api = inject(QueryService);
  readonly loading = signal(true);
  readonly result = signal<ConsolidatedWorkorder | null>(null);
  readonly failure = signal<ApiFailure | null>(null);
  readonly failureState = computed<UiState | null>(() => this.toState(this.failure()));
  readonly workorderNumber = signal('');
  private readonly origin = signal('/search');

  constructor() {
    combineLatest([this.route.paramMap, this.route.queryParamMap]).pipe(
      switchMap(([path, params]) => {
        this.workorderNumber.set(path.get('workorderNumber') ?? '');
        this.origin.set(this.safeReturnUrl(params.get('from')));
        this.result.set(null);
        this.failure.set(null);
        this.loading.set(true);
        try {
          const selection = workorderSelectionFromParams(params, this.i18n.timezone());
          return this.api.workorder(this.workorderNumber(), selection.executionId, selection).pipe(
            map(value => ({ value, failure: null })),
            catchError((failure: ApiFailure) => of({ value: null, failure }))
          );
        } catch {
          this.failure.set({ kind: 'validation', status: 422, code: 'invalid_period', message: '', correlationId: null, fields: [] });
          this.loading.set(false);
          return EMPTY;
        }
      }),
      takeUntilDestroyed()
    ).subscribe(({ value, failure }) => {
      this.result.set(value); this.failure.set(failure); this.loading.set(false);
    });
  }
  back(): void { void this.router.navigateByUrl(this.returnUrl()); }
  currentUrl(): string { return this.router.url; }
  returnUrl(): string { return this.origin(); }
  private safeReturnUrl(from: string | null): string {
    const allowed = ['/search', '/dashboard/related/workorders'];
    if (from && allowed.some(path => from === path || from.startsWith(`${path}?`))) return from;
    return from && /^\/reports\/[A-Za-z0-9-]+(?:\?[^#]*)?$/.test(from) ? from : '/search';
  }
  quantities(item: Workorder) { return [
    { key:'planned', label:'queries.quantity.planned' as const, value:item.planned_quantity },
    { key:'produced', label:'queries.quantity.produced' as const, value:item.produced_quantity },
    { key:'received', label:'queries.quantity.received' as const, value:item.received_quantity },
    { key:'released', label:'queries.quantity.released' as const, value:item.released_quantity },
    { key:'pending', label:'queries.quantity.pending' as const, value:item.pending_quantity },
    { key:'retained', label:'queries.quantity.retained' as const, value:item.retained_quantity }
  ]; }
  statusKind(status: string): string {
    if (status === 'consolidated' || status === 'validated') return 'success';
    if (status === 'failed') return 'error';
    return 'pending';
  }
  statusLabel(status: string): string {
    return processingStatusLabel(this.i18n, status);
  }
  classificationStateLabel(state: string | null | undefined): string {
    return businessClassificationStateLabel(this.i18n, state);
  }
  ruleLabel(code: string | null | undefined): string {
    return businessRuleLabel(this.i18n, code);
  }
  reasonLabel(reason: string | null | undefined): string {
    return freeTextDisplay(this.i18n, reason);
  }
  priorityLabel(priority: string | null | undefined): string {
    return businessPriorityLabel(this.i18n, priority);
  }
  qualityLabel(quality: string | null | undefined): string {
    return dataQualityLabel(this.i18n, quality);
  }
  sourceLabel(source: string | null | undefined): string {
    return sourceDisplayLabel(this.i18n, source, true);
  }
  coverage(current: ConsolidatedWorkorder): WorkorderDataCoverage {
    const provided = current.data_coverage ?? current.workorder.data_coverage;
    if (provided) return provided;
    const missing = this.quantities(current.workorder)
      .filter(q => q.value === null)
      .map(q => `${q.key}_quantity`);
    return { status: 'unknown', missing_sources: [], quantity_fields_missing: missing };
  }
  coverageLabel(status: WorkorderCoverageStatus): string {
    const labels: Record<WorkorderCoverageStatus, 'queries.dataCoverage.complete' | 'queries.dataCoverage.partial' | 'queries.dataCoverage.unknown'> = {
      complete: 'queries.dataCoverage.complete',
      partial: 'queries.dataCoverage.partial',
      unknown: 'queries.dataCoverage.unknown'
    };
    return this.i18n.t(labels[status]);
  }
  quantityFieldLabel(field: string): string {
    const labels: Record<string, 'queries.quantity.planned' | 'queries.quantity.produced' | 'queries.quantity.received' | 'queries.quantity.released' | 'queries.quantity.pending' | 'queries.quantity.retained'> = {
      planned_quantity: 'queries.quantity.planned',
      produced_quantity: 'queries.quantity.produced',
      received_quantity: 'queries.quantity.received',
      released_quantity: 'queries.quantity.released',
      pending_quantity: 'queries.quantity.pending',
      retained_quantity: 'queries.quantity.retained'
    };
    return labels[field] ? this.i18n.t(labels[field]) : field;
  }
  observed(value: unknown): string {
    if (value === null || value === undefined) return this.i18n.t('common.notAvailable');
    return typeof value === 'string' ? value : JSON.stringify(value);
  }
  failureTitle(): string {
    if (this.failure()?.code === 'ambiguous_workorder') return this.i18n.t('queries.ambiguousTitle');
    return this.i18n.t(this.failure()?.kind === 'not-found' ? 'queries.notFoundTitle' : this.failure()?.kind === 'forbidden' ? 'queries.forbiddenTitle' : this.failure()?.kind === 'unavailable' ? 'queries.unavailableTitle' : 'queries.errorTitle'); }
  failureMessage(): string {
    if (this.failure()?.code === 'ambiguous_workorder') return this.i18n.t('queries.ambiguous');
    if (this.failure()?.code === 'invalid_period') return this.i18n.t('executions.invalidPeriod');
    return this.i18n.t(this.failure()?.kind === 'not-found' ? 'queries.notFound' : this.failure()?.kind === 'forbidden' ? 'queries.forbidden' : this.failure()?.kind === 'unavailable' ? 'queries.unavailable' : 'queries.error'); }
  private toState(failure: ApiFailure | null): UiState | null {
    if (!failure || failure.kind === 'unauthorized') return null;
    if (failure.kind === 'not-found') return 'empty';
    if (failure.kind === 'forbidden') return 'forbidden';
    if (failure.kind === 'unavailable') return 'unavailable';
    return 'error';
  }
}
