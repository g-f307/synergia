import { Component, DestroyRef, OnDestroy, OnInit, computed, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { Subscription, exhaustMap, finalize, takeWhile, timer } from 'rxjs';

import { SessionService } from '../../core/session.service';
import { ApiFailure } from '../../shared/api/api-error';
import { I18nService } from '../../shared/i18n/i18n.service';
import { TranslationKey } from '../../shared/i18n/i18n.models';
import { ConfirmationComponent, ResponsiveTableComponent, StateComponent } from '../../shared/ui/ui-kit';
import { NfpBucket, NfpBucketPage, NfpCollection, NfpConfiguration, NfpService, NfpState } from './nfp.service';

const STATES: Record<NfpState, TranslationKey> = {
  queued: 'nfp.state.queued', collecting: 'nfp.state.collecting', processing: 'nfp.state.processing',
  incomplete: 'nfp.state.incomplete', completed: 'nfp.state.completed',
  completed_with_errors: 'nfp.state.completed_with_errors', validation_failed: 'nfp.state.validation_failed'
};
const ERRORS: Record<string, TranslationKey> = {
  nfp_credentials: 'nfp.error.credentials', nfp_forbidden: 'nfp.error.forbidden',
  nfp_version_changed: 'nfp.error.version', nfp_artifact_integrity: 'nfp.error.artifact',
  nfp_contract_version: 'nfp.error.contract', nfp_response_contract: 'nfp.error.contract',
  nfp_filter_contract: 'nfp.error.contract', nfp_filter_mismatch: 'nfp.error.contract',
  nfp_units_incomplete: 'nfp.error.units', nfp_timeout: 'nfp.error.network',
  nfp_network: 'nfp.error.network', nfp_upstream: 'nfp.error.network',
  nfp_collection_limit: 'nfp.error.limit', nfp_response_limit: 'nfp.error.limit',
  nfp_disabled: 'nfp.error.disabled', nfp_configuration: 'nfp.error.disabled',
  nfp_rate_limited: 'nfp.error.retry', nfp_retry_after_exceeded: 'nfp.error.retry'
};

@Component({
  imports: [RouterLink, StateComponent, ConfirmationComponent, ResponsiveTableComponent],
  templateUrl: './nfp-collection.component.html', styleUrl: './nfp-collection.component.css'
})
export class NfpCollectionComponent implements OnInit, OnDestroy {
  readonly i18n = inject(I18nService);
  readonly session = inject(SessionService);
  private readonly api = inject(NfpService);
  private readonly route = inject(ActivatedRoute);
  private readonly router = inject(Router);
  private readonly destroyRef = inject(DestroyRef);
  readonly configuration = signal<NfpConfiguration | null>(null);
  readonly collection = signal<NfpCollection | null>(null);
  readonly recent = signal<NfpCollection[]>([]);
  readonly organizationId = signal('');
  readonly fromDate = signal('');
  readonly toDate = signal('');
  readonly loading = signal(true);
  readonly busy = signal(false);
  readonly failure = signal<ApiFailure | null>(null);
  readonly confirmationOpen = signal(false);
  readonly collectionId = signal('');
  readonly recentPage = signal(1);
  readonly buckets = signal<NfpBucketPage | null>(null);
  readonly bucketLoading = signal(false);
  private bucketRequest?: Subscription;
  private bucketExecution = '';
  private polling?: Subscription;
  private requestIdentity = '';
  private requestKey = '';
  readonly periodValid = computed(() => {
    const a = this.fromDate(), b = this.toDate();
    if (!/^\d{4}-\d{2}-\d{2}$/.test(a) || !/^\d{4}-\d{2}-\d{2}$/.test(b)) return false;
    const first = Date.parse(`${a}T00:00:00Z`), last = Date.parse(`${b}T00:00:00Z`);
    return Number.isFinite(first) && Number.isFinite(last)
      && new Date(first).toISOString().slice(0, 10) === a && new Date(last).toISOString().slice(0, 10) === b
      && last >= first && (last - first) / 86400000 < (this.configuration()?.max_days ?? 7);
  });
  readonly canSubmit = computed(() => !!this.configuration()?.available && !this.busy() && this.periodValid()
    && !!this.configuration()?.organizations.some((item) => item.id === this.organizationId()));
  readonly canResume = computed(() => this.collection()?.state === 'incomplete' && this.session.hasPermission('import.create')
    && !['nfp_version_changed', 'nfp_artifact_integrity', 'nfp_contract_version'].includes(this.collection()?.error_code ?? ''));
  readonly finished = computed(() => ['completed', 'completed_with_errors', 'validation_failed'].includes(this.collection()?.state ?? ''));

  ngOnInit(): void {
    this.route.paramMap.pipe(takeUntilDestroyed(this.destroyRef)).subscribe((params) => {
      this.polling?.unsubscribe(); this.bucketRequest?.unsubscribe(); this.buckets.set(null); this.bucketExecution = ''; this.collection.set(null); this.failure.set(null);
      const id = params.get('collectionId'); this.collectionId.set(id ?? '');
      if (id) this.watch(id);
      else {
        this.api.configuration().pipe(takeUntilDestroyed(this.destroyRef)).subscribe({
          next: (value) => { this.configuration.set(value); this.loading.set(false); },
          error: (error: ApiFailure) => { this.failure.set(error); this.loading.set(false); }
        });
        if (this.session.hasPermission('import.read')) this.loadRecent(1);
      }
    });
  }
  ngOnDestroy(): void { this.polling?.unsubscribe(); this.bucketRequest?.unsubscribe(); }
  requestConfirmation(): void { if (this.canSubmit()) this.confirmationOpen.set(true); }
  submit(): void {
    if (!this.canSubmit() || !this.confirmationOpen()) return;
    this.confirmationOpen.set(false); this.busy.set(true); this.failure.set(null);
    const identity = [this.organizationId(), this.fromDate(), this.toDate()].join('|');
    if (this.requestIdentity !== identity) { this.requestIdentity = identity; this.requestKey = crypto.randomUUID(); }
    this.api.create({ organization_id: this.organizationId(), from_date: this.fromDate(), to_date: this.toDate(), idempotency_key: this.requestKey })
      .pipe(takeUntilDestroyed(this.destroyRef), finalize(() => this.busy.set(false))).subscribe({
        next: (value) => { void this.router.navigate(['/imports/nfp', value.id]); },
        error: (error: ApiFailure) => this.failure.set(error)
      });
  }
  watch(id: string): void {
    this.polling?.unsubscribe(); this.loading.set(true); this.failure.set(null);
    this.buckets.set(null); this.bucketExecution = '';
    this.polling = timer(0, 3000).pipe(exhaustMap(() => this.api.get(id)),
      takeWhile((value) => ['queued', 'collecting', 'processing'].includes(value.state), true),
      takeUntilDestroyed(this.destroyRef)).subscribe({
      next: (value) => {
        this.collection.set(value); this.loading.set(false);
        if (value.execution_id && this.finished() && this.bucketExecution !== value.execution_id && this.session.hasPermission('business.read')) {
          this.bucketExecution = value.execution_id; this.loadBuckets(1);
        }
      },
      error: (error: ApiFailure) => { this.collection.set(null); this.buckets.set(null); this.failure.set(error); this.loading.set(false); }
    });
  }
  resume(): void {
    if (!this.canResume() || this.busy()) return;
    this.busy.set(true);
    this.api.resume(this.collectionId()).pipe(takeUntilDestroyed(this.destroyRef), finalize(() => this.busy.set(false))).subscribe({
      next: () => this.watch(this.collectionId()), error: (error: ApiFailure) => this.failure.set(error)
    });
  }
  replay(): void {
    if (!this.finished() || this.busy() || !this.session.hasPermission('execution.reprocess') || !this.session.hasPermission('import.create')) return;
    this.busy.set(true);
    this.api.replay(this.collectionId(), crypto.randomUUID()).pipe(takeUntilDestroyed(this.destroyRef), finalize(() => this.busy.set(false))).subscribe({
      next: (value) => { void this.router.navigate(['/imports/nfp', value.id]); }, error: (error: ApiFailure) => this.failure.set(error)
    });
  }
  loadRecent(page: number): void {
    if (!this.session.hasPermission('import.read')) return;
    this.recentPage.set(page);
    this.api.list(page).pipe(takeUntilDestroyed(this.destroyRef)).subscribe({ next: (value) => this.recent.set(value), error: (error: ApiFailure) => this.failure.set(error) });
  }
  loadBuckets(page: number): void {
    this.bucketRequest?.unsubscribe(); this.bucketLoading.set(true);
    this.bucketRequest = this.api.buckets(this.collectionId(), page).pipe(takeUntilDestroyed(this.destroyRef), finalize(() => this.bucketLoading.set(false))).subscribe({
      next: (value) => this.buckets.set(value),
      error: (error: ApiFailure) => { this.buckets.set(null); this.failure.set(error); }
    });
  }
  bucketKey(bucket: NfpBucket): string {
    return JSON.stringify([bucket.plant, bucket.target_id, bucket.day, bucket.production_line, bucket.demand_id]);
  }
  quantity(value: string | null): string {
    if (value === null) return this.i18n.t('common.notAvailable');
    const trimmed = value.trim();
    const match = /^([+-]?)(\d+)(?:\.(\d+))?(?:[eE]([+-]?\d+))?$/.exec(trimmed);
    if (!match) return trimmed;
    const [, rawSign, intPart, fracPart = '', expStr] = match;
    const digits = intPart + fracPart;
    const pos = intPart.length + (expStr ? Number.parseInt(expStr, 10) : 0);
    let rawInt: string;
    let rawFrac: string;
    if (pos <= 0) {
      rawInt = '0';
      rawFrac = '0'.repeat(-pos) + digits;
    } else if (pos >= digits.length) {
      rawInt = digits + '0'.repeat(pos - digits.length);
      rawFrac = '';
    } else {
      rawInt = digits.slice(0, pos);
      rawFrac = digits.slice(pos);
    }
    const integer = rawInt.replace(/^0+(?=\d)/, '') || '0';
    const fraction = rawFrac.replace(/0+$/, '');
    const negative = rawSign === '-' && (integer !== '0' || fraction.length > 0);
    const locale = this.i18n.locale();
    const separator = new Intl.NumberFormat(locale).formatToParts(1.1).find((part) => part.type === 'decimal')?.value ?? '.';
    const formattedInt = new Intl.NumberFormat(locale).format(BigInt(integer));
    const minus = negative ? (new Intl.NumberFormat(locale).formatToParts(-1).find((part) => part.type === 'minusSign')?.value ?? '-') : '';
    return minus + formattedInt + (fraction ? separator + fraction : '');
  }
  stateLabel(state: NfpState): string { return this.i18n.t(STATES[state]); }
  errorLabel(code: string | null | undefined): string { return this.i18n.t(ERRORS[code ?? ''] ?? 'nfp.error.generic'); }
  unitLabel(state: 'done' | 'pending' | 'failed'): string { return this.i18n.t(state === 'done' ? 'nfp.unit.done' : state === 'failed' ? 'nfp.unit.failed' : 'nfp.unit.pending'); }
  confirmationMessage(): string {
    const name = this.configuration()?.organizations.find((item) => item.id === this.organizationId())?.display_name ?? '';
    return this.i18n.t('nfp.confirmScope', { organization: name, from: this.fromDate(), to: this.toDate() });
  }
}
