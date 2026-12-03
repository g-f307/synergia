import { Component, DestroyRef, OnInit, computed, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { Subscription, catchError, exhaustMap, finalize, of, timer } from 'rxjs';

import { ApiFailure } from '../../shared/api/api-error';
import { I18nService } from '../../shared/i18n/i18n.service';
import { AlertComponent, ConfirmationComponent, ResponsiveTableComponent, StateComponent } from '../../shared/ui/ui-kit';
import {
  GmesCollection,
  GmesCollectionState,
  GmesConfiguration,
  GmesProductionFact,
  GmesService,
  GmesSourceOrganization,
  GmesSyncStatus,
} from './gmes.service';
import { OrganizationOption } from './import.models';

type TranslationKey = Parameters<I18nService['t']>[0];

const ACTIVE_STATES: ReadonlySet<GmesCollectionState> = new Set([
  'queued',
  'collecting_rpa',
  'collecting_api',
  'reconciling',
  'processing',
  'awaiting_authentication',
]);

const STATE_KEYS: Record<GmesCollectionState, TranslationKey> = {
  queued: 'gmesSync.states.queued',
  collecting_rpa: 'gmesSync.states.collecting_rpa',
  collecting_api: 'gmesSync.states.collecting_api',
  reconciling: 'gmesSync.states.reconciling',
  processing: 'gmesSync.states.processing',
  awaiting_authentication: 'gmesSync.states.awaiting_authentication',
  incomplete: 'gmesSync.states.incomplete',
  completed: 'gmesSync.states.completed',
  completed_with_errors: 'gmesSync.states.completed_with_errors',
  validation_failed: 'gmesSync.states.validation_failed',
  cancelled: 'gmesSync.states.cancelled',
};

const STAGE_KEYS: Record<GmesCollectionState, TranslationKey> = {
  queued: 'gmesSync.stages.queued',
  collecting_rpa: 'gmesSync.stages.collecting_rpa',
  collecting_api: 'gmesSync.stages.collecting_api',
  reconciling: 'gmesSync.stages.reconciling',
  processing: 'gmesSync.stages.processing',
  awaiting_authentication: 'gmesSync.stages.awaiting_authentication',
  incomplete: 'gmesSync.stages.incomplete',
  completed: 'gmesSync.stages.completed',
  completed_with_errors: 'gmesSync.stages.completed_with_errors',
  validation_failed: 'gmesSync.stages.validation_failed',
  cancelled: 'gmesSync.stages.cancelled',
};

@Component({
  imports: [AlertComponent, ConfirmationComponent, ResponsiveTableComponent, StateComponent],
  templateUrl: './gmes-sync.component.html',
  styleUrl: './gmes-sync.component.css',
})
export class GmesSyncComponent implements OnInit {
  readonly i18n = inject(I18nService);
  private readonly api = inject(GmesService);
  private readonly destroy = inject(DestroyRef);

  readonly config = signal<GmesConfiguration | null>(null);
  readonly organizations = signal<OrganizationOption[]>([]);
  readonly sourceOrganizations = signal<GmesSourceOrganization[]>([]);
  readonly sourcesLoading = signal(false);
  readonly sourcesFailure = signal<ApiFailure | null>(null);
  readonly organizationId = signal('');
  readonly status = signal<GmesSyncStatus | null>(null);
  readonly schedulePeriod = computed(() => {
    const current = this.status();
    if (!current) return '';
    const { window_from: from, window_to: to } = current;
    const format = new Intl.DateTimeFormat('pt-BR', {
      day: '2-digit', month: '2-digit', year: '2-digit', timeZone: 'UTC',
    });
    return format.format(new Date(from)) + '–' + format.format(new Date(to));
  });
  readonly collections = signal<GmesCollection[]>([]);
  readonly queuedCollectionId = signal<string | null>(null);
  readonly failure = signal<ApiFailure | null>(null);
  readonly feedback = signal<string | null>(null);
  readonly loading = signal(true);
  readonly busy = signal(false);
  readonly enabled = signal(false);
  readonly zone = signal('America/Manaus');
  readonly hour = signal('06:00');
  readonly cancelConfirmOpen = signal(false);
  readonly selectedCollectionId = signal<string | null>(null);
  readonly facts = signal<GmesProductionFact[]>([]);
  readonly factsTotal = signal(0);
  readonly factsPage = signal(1);
  readonly factsPageSize = 50;
  readonly factsLoading = signal(false);
  readonly factsFailure = signal<ApiFailure | null>(null);
  readonly matchedOnly = signal(true);
  readonly factsTotalPages = computed(() =>
    Math.max(1, Math.ceil(this.factsTotal() / this.factsPageSize))
  );

  readonly latestCollection = computed<GmesCollection | null>(() => {
    const fromStatus = this.status()?.last_collection ?? null;
    if (fromStatus) return fromStatus;
    const orgId = this.organizationId();
    if (!orgId) return null;
    return this.collections().find((c) => c.organization_id === orgId) ?? null;
  });

  readonly activeCollection = computed<GmesCollection | null>(() => {
    const latest = this.latestCollection();
    if (latest && ACTIVE_STATES.has(latest.state)) return latest;
    const orgId = this.organizationId();
    if (!orgId) return null;
    return this.collections().find((c) => c.organization_id === orgId && ACTIVE_STATES.has(c.state)) ?? null;
  });

  readonly orgCollections = computed<GmesCollection[]>(() => {
    const orgId = this.organizationId();
    if (!orgId) return this.collections();
    return this.collections().filter((c) => c.organization_id === orgId);
  });

  private polling?: Subscription;
  private mutation?: Subscription;
  private discovery?: Subscription;
  private factsSub?: Subscription;
  private dirty = false;
  private pollingFast = false;

  constructor() {
    this.destroy.onDestroy(() => {
      this.polling?.unsubscribe();
      this.mutation?.unsubscribe();
      this.discovery?.unsubscribe();
      this.factsSub?.unsubscribe();
    });
  }

  ngOnInit(): void {
    this.api
      .configuration()
      .pipe(takeUntilDestroyed(this.destroy))
      .subscribe({ next: (cfg) => this.config.set(cfg), error: () => undefined });
    this.refreshSources();
    this.refreshCollections();
    this.api
      .syncOrganizations()
      .pipe(takeUntilDestroyed(this.destroy))
      .subscribe({
        next: (value) => {
          this.organizations.set(value);
          this.loading.set(false);
          if (value.length === 1 && !this.organizationId()) {
            this.select(value[0].id);
          }
        },
        error: (error: ApiFailure) => {
          this.failure.set(error);
          this.loading.set(false);
        },
      });
  }

  refreshSources(refresh = false): void {
    if (this.sourcesLoading()) return;
    this.sourcesLoading.set(true);
    this.sourcesFailure.set(null);
    if (refresh) {
      this.sourceOrganizations.set([]);
    }
    this.discovery = this.api
      .sourceOrganizations(refresh)
      .pipe(
        takeUntilDestroyed(this.destroy),
        finalize(() => this.sourcesLoading.set(false))
      )
      .subscribe({
        next: (value) => this.sourceOrganizations.set(value),
        error: (error: ApiFailure) => this.sourcesFailure.set(error),
      });
  }

  refreshCollections(): void {
    this.api
      .listCollections(20, 0)
      .pipe(takeUntilDestroyed(this.destroy))
      .subscribe({
        next: (rows) => this.collections.set(rows),
        error: () => undefined,
      });
  }

  select(id: string): void {
    this.polling?.unsubscribe();
    this.mutation?.unsubscribe();
    this.factsSub?.unsubscribe();
    this.busy.set(false);
    this.cancelConfirmOpen.set(false);
    this.organizationId.set(id);
    this.status.set(null);
    this.queuedCollectionId.set(null);
    this.selectedCollectionId.set(null);
    this.facts.set([]);
    this.factsTotal.set(0);
    this.factsPage.set(1);
    this.factsLoading.set(false);
    this.factsFailure.set(null);
    this.failure.set(null);
    this.feedback.set(null);
    this.dirty = false;
    if (!id) return;
    this.loading.set(true);
    this.startPolling(id, false);
  }

  private startPolling(id: string, fast: boolean): void {
    this.polling?.unsubscribe();
    this.pollingFast = fast;
    const intervalMs = fast ? 3500 : 15000;
    this.polling = timer(0, intervalMs)
      .pipe(
        exhaustMap(() =>
          this.api.syncStatus(id).pipe(
            catchError((error: ApiFailure) => {
              this.failure.set(error);
              this.loading.set(false);
              return of(null);
            })
          )
        ),
        takeUntilDestroyed(this.destroy)
      )
      .subscribe((value) => {
        if (!value) return;
        this.failure.set(null);
        this.accept(value);
        this.refreshCollections();
        const isActive = !!(value.last_collection && ACTIVE_STATES.has(value.last_collection.state));
        if (isActive !== this.pollingFast) {
          this.startPolling(id, isActive);
        }
      });
  }

  edit(): void {
    this.dirty = true;
  }

  private accept(value: GmesSyncStatus): void {
    this.status.set(value);
    this.loading.set(false);
    if (!this.dirty) {
      this.enabled.set(value.enabled);
      this.zone.set(value.timezone);
      this.hour.set(value.daily_time);
    }
  }

  save(): void {
    if (!this.status()?.can_manage || this.busy()) return;
    this.busy.set(true);
    this.failure.set(null);
    this.feedback.set(null);
    this.mutation = this.api
      .configureSync(this.organizationId(), {
        enabled: this.enabled(),
        timezone: this.zone(),
        daily_time: this.hour(),
      })
      .pipe(
        takeUntilDestroyed(this.destroy),
        finalize(() => this.busy.set(false))
      )
      .subscribe({
        next: (value) => {
          this.dirty = false;
          this.accept(value);
          this.feedback.set(this.i18n.t('gmesSync.scheduleSaved'));
        },
        error: (error: ApiFailure) => this.failure.set(error),
      });
  }

  runSync(): void {
    if (!this.status()?.can_manage || this.busy() || this.activeCollection()) return;
    this.busy.set(true);
    this.failure.set(null);
    this.feedback.set(null);
    this.queuedCollectionId.set(null);
    this.mutation = this.api
      .runSync(this.organizationId())
      .pipe(
        takeUntilDestroyed(this.destroy),
        finalize(() => this.busy.set(false))
      )
      .subscribe({
        next: (col) => {
          this.queuedCollectionId.set(col.id);
          this.feedback.set(this.i18n.t('gmesSync.queued'));
          this.refreshCollections();
          this.startPolling(this.organizationId(), true);
        },
        error: (error: ApiFailure) => this.failure.set(error),
      });
  }

  runRpa(): void {
    if (!this.organizationId() || this.busy() || this.activeCollection()) return;
    this.busy.set(true);
    this.failure.set(null);
    this.feedback.set(null);
    this.queuedCollectionId.set(null);
    this.mutation = this.api
      .triggerRpa(this.organizationId())
      .pipe(
        takeUntilDestroyed(this.destroy),
        finalize(() => this.busy.set(false))
      )
      .subscribe({
        next: (col) => {
          this.queuedCollectionId.set(col.id);
          this.feedback.set(this.i18n.t('gmesSync.queued'));
          this.refreshCollections();
          this.startPolling(this.organizationId(), true);
        },
        error: (error: ApiFailure) => this.failure.set(error),
      });
  }

  inspectCollection(col: GmesCollection): void {
    this.selectedCollectionId.set(col.id);
    this.factsPage.set(1);
    this.loadFacts(col.id, 1);
  }

  toggleMatchedOnly(checked: boolean): void {
    this.matchedOnly.set(checked);
    const id = this.selectedCollectionId();
    if (id) {
      this.factsPage.set(1);
      this.loadFacts(id, 1);
    }
  }

  goToFactsPage(page: number): void {
    const id = this.selectedCollectionId();
    const clamped = Math.max(1, Math.min(page, this.factsTotalPages()));
    if (!id || clamped === this.factsPage()) return;
    this.factsPage.set(clamped);
    this.loadFacts(id, clamped);
  }

  private loadFacts(id: string, page = this.factsPage()): void {
    this.factsSub?.unsubscribe();
    this.factsLoading.set(true);
    this.factsFailure.set(null);
    this.factsSub = this.api
      .productionFacts(id, page, this.factsPageSize, this.matchedOnly())
      .pipe(
        takeUntilDestroyed(this.destroy),
        finalize(() => this.factsLoading.set(false))
      )
      .subscribe({
        next: (res) => {
          if (this.selectedCollectionId() !== id) return;
          this.facts.set(res.items);
          this.factsTotal.set(res.total);
        },
        error: (error: ApiFailure) => {
          if (this.selectedCollectionId() !== id) return;
          this.facts.set([]);
          this.factsTotal.set(0);
          this.factsFailure.set(error);
        },
      });
  }

  resumeActive(): void {
    const active = this.activeCollection();
    if (!active || active.state !== 'awaiting_authentication') return;
    this.resumeCollection(active.id);
  }

  resumeCollection(collectionId: string): void {
    if (!this.status()?.can_manage || this.busy()) return;
    this.busy.set(true);
    this.failure.set(null);
    this.feedback.set(null);
    this.mutation = this.api
      .resume(collectionId)
      .pipe(
        takeUntilDestroyed(this.destroy),
        finalize(() => this.busy.set(false))
      )
      .subscribe({
        next: () => {
          this.feedback.set(this.i18n.t('gmesSync.runResumed'));
          this.refreshCollections();
          this.startPolling(this.organizationId(), true);
        },
        error: (error: ApiFailure) => this.failure.set(error),
      });
  }

  requestCancel(): void {
    if (!this.activeCollection() || this.busy()) return;
    this.cancelConfirmOpen.set(true);
  }

  dismissCancel(): void {
    this.cancelConfirmOpen.set(false);
  }

  confirmCancel(): void {
    const active = this.activeCollection();
    if (!active || this.busy()) return;
    this.cancelConfirmOpen.set(false);
    this.busy.set(true);
    this.failure.set(null);
    this.feedback.set(null);
    this.mutation = this.api
      .cancel(active.id)
      .pipe(
        takeUntilDestroyed(this.destroy),
        finalize(() => this.busy.set(false))
      )
      .subscribe({
        next: () => {
          this.feedback.set(this.i18n.t('gmesSync.runCancelled'));
          this.refreshCollections();
          this.startPolling(this.organizationId(), false);
        },
        error: (error: ApiFailure) => this.failure.set(error),
      });
  }

  progressPercent(state: GmesCollectionState): number {
    switch (state) {
      case 'queued':
        return 15;
      case 'collecting_rpa':
        return 40;
      case 'awaiting_authentication':
        return 45;
      case 'collecting_api':
        return 70;
      case 'reconciling':
        return 85;
      case 'processing':
        return 95;
      case 'completed':
      case 'completed_with_errors':
        return 100;
      default:
        return 0;
    }
  }

  stateBadgeTone(state: GmesCollectionState): 'completed' | 'active' | 'failed' | 'neutral' {
    if (state === 'completed' || state === 'completed_with_errors') return 'completed';
    if (ACTIVE_STATES.has(state)) return 'active';
    if (state === 'cancelled') return 'neutral';
    return 'failed';
  }

  stateLabel(state: GmesCollectionState): string {
    return this.i18n.t(STATE_KEYS[state]);
  }

  stageLabel(state: GmesCollectionState): string {
    return this.i18n.t(STAGE_KEYS[state]);
  }

  date(value: string | null): string {
    return value
      ? this.i18n.formatDate(value, {
          dateStyle: 'short',
          timeStyle: 'short',
          timeZone: this.status()?.timezone ?? this.i18n.timezone(),
        })
      : this.i18n.t('common.notAvailable');
  }
}
