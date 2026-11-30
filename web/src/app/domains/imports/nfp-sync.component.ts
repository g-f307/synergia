import { Component, DestroyRef, OnInit, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { RouterLink } from '@angular/router';
import { Subscription, exhaustMap, finalize, timer } from 'rxjs';

import { ApiFailure } from '../../shared/api/api-error';
import { I18nService } from '../../shared/i18n/i18n.service';
import { ResponsiveTableComponent, StateComponent } from '../../shared/ui/ui-kit';
import { OrganizationOption } from './import.models';
import { NfpService, NfpSyncStatus } from './nfp.service';

@Component({
  imports: [RouterLink, StateComponent, ResponsiveTableComponent],
  templateUrl: './nfp-sync.component.html', styleUrl: './nfp-collection.component.css',
  styles: [`.nfp-form .sync-toggle{display:flex;align-items:center;gap:var(--space-3);min-height:46px;cursor:pointer}
    .sync-toggle input[type=checkbox]{width:1.25rem;height:1.25rem;min-height:0;flex:none;accent-color:var(--syn-primary)}`]
})
export class NfpSyncComponent implements OnInit {
  readonly i18n = inject(I18nService);
  private readonly api = inject(NfpService);
  private readonly destroy = inject(DestroyRef);
  readonly organizations = signal<OrganizationOption[]>([]);
  readonly sourceOrganizations = signal<string[]>([]);
  readonly sourcesLoading = signal(false);
  readonly sourcesFailure = signal<ApiFailure | null>(null);
  readonly organizationId = signal('');
  readonly status = signal<NfpSyncStatus | null>(null);
  readonly rpaCollectionId = signal<string | null>(null);
  readonly failure = signal<ApiFailure | null>(null);
  readonly loading = signal(true);
  readonly busy = signal(false);
  readonly enabled = signal(false);
  readonly zone = signal('America/Manaus');
  readonly hour = signal('02:00');
  private polling?: Subscription;
  private mutation?: Subscription;
  private discovery?: Subscription;
  private dirty = false;

  constructor() { this.destroy.onDestroy(() => { this.polling?.unsubscribe(); this.mutation?.unsubscribe(); this.discovery?.unsubscribe(); }); }
  ngOnInit(): void {
    this.refreshSources();
    this.api.syncOrganizations().pipe(takeUntilDestroyed(this.destroy)).subscribe({
      next: value => { this.organizations.set(value); this.loading.set(false); },
      error: (error: ApiFailure) => { this.failure.set(error); this.loading.set(false); }
    });
  }
  refreshSources(): void {
    if (this.sourcesLoading()) return;
    this.sourcesLoading.set(true); this.sourcesFailure.set(null); this.sourceOrganizations.set([]);
    this.discovery = this.api.sourceOrganizations().pipe(takeUntilDestroyed(this.destroy),
      finalize(() => this.sourcesLoading.set(false))).subscribe({
        next: value => this.sourceOrganizations.set(value),
        error: (error: ApiFailure) => this.sourcesFailure.set(error)
      });
  }
  select(id: string): void {
    this.polling?.unsubscribe(); this.mutation?.unsubscribe(); this.busy.set(false);
    this.organizationId.set(id); this.status.set(null); this.rpaCollectionId.set(null); this.failure.set(null); this.dirty = false;
    if (!id) return;
    this.loading.set(true);
    this.polling = timer(0, 15000).pipe(exhaustMap(() => this.api.syncStatus(id)), takeUntilDestroyed(this.destroy)).subscribe({
      next: value => this.accept(value),
      error: (error: ApiFailure) => { this.status.set(null); this.failure.set(error); this.loading.set(false); }
    });
  }
  edit(): void { this.dirty = true; }
  private accept(value: NfpSyncStatus): void {
    this.status.set(value); this.loading.set(false);
    if (!this.dirty) { this.enabled.set(value.enabled); this.zone.set(value.timezone); this.hour.set(value.daily_time); }
  }
  save(): void {
    if (!this.status()?.can_manage || this.busy()) return;
    this.busy.set(true); this.failure.set(null);
    this.mutation = this.api.configureSync(this.organizationId(), {enabled:this.enabled(),timezone:this.zone(),daily_time:this.hour()})
      .pipe(takeUntilDestroyed(this.destroy),finalize(() => this.busy.set(false))).subscribe({
        next: value => { this.dirty = false; this.accept(value); }, error: (error: ApiFailure) => this.failure.set(error)
      });
  }
  run(): void {
    if (!this.status()?.can_manage || !this.status()?.enabled || this.busy()) return;
    this.busy.set(true); this.failure.set(null);
    this.mutation = this.api.runSync(this.organizationId()).pipe(takeUntilDestroyed(this.destroy),finalize(() => this.busy.set(false))).subscribe({
      next: value => this.accept(value), error: (error: ApiFailure) => this.failure.set(error)
    });
  }
  runRpa(): void {
    if (!this.status()?.can_manage || this.busy()) return;
    const referenceDate = this.status()?.to_date ?? new Date().toISOString().slice(0, 10);
    this.busy.set(true); this.failure.set(null); this.rpaCollectionId.set(null);
    this.mutation = this.api.triggerRpa(this.organizationId(), crypto.randomUUID(), referenceDate)
      .pipe(takeUntilDestroyed(this.destroy), finalize(() => this.busy.set(false))).subscribe({
        next: value => this.rpaCollectionId.set(value.collection_id),
        error: (error: ApiFailure) => this.failure.set(error)
      });
  }
  date(value: string | null): string {
    return value ? this.i18n.formatDate(value,{dateStyle:'short',timeStyle:'short',timeZone:this.status()?.timezone ?? this.i18n.timezone()})
      : this.i18n.t('common.notAvailable');
  }
}
