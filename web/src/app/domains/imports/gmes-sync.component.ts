import { Component, DestroyRef, OnInit, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { RouterLink } from '@angular/router';
import { Subscription, exhaustMap, finalize, timer } from 'rxjs';

import { ApiFailure } from '../../shared/api/api-error';
import { I18nService } from '../../shared/i18n/i18n.service';
import { ResponsiveTableComponent, StateComponent } from '../../shared/ui/ui-kit';
import {
  GmesCollection,
  GmesConfiguration,
  GmesService,
  GmesSourceOrganization,
  GmesSyncStatus,
} from './gmes.service';
import { OrganizationOption } from './import.models';

@Component({
  imports: [RouterLink, StateComponent, ResponsiveTableComponent],
  templateUrl: './gmes-sync.component.html',
  styleUrl: './nfp-collection.component.css',
  styles: [
    `.nfp-form .sync-toggle{display:flex;align-items:center;gap:var(--space-3);min-height:46px;cursor:pointer}
     .sync-toggle input[type=checkbox]{width:1.25rem;height:1.25rem;min-height:0;flex:none;accent-color:var(--syn-primary)}`,
  ],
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
  readonly collections = signal<GmesCollection[]>([]);
  readonly queuedCollectionId = signal<string | null>(null);
  readonly failure = signal<ApiFailure | null>(null);
  readonly loading = signal(true);
  readonly busy = signal(false);
  readonly enabled = signal(false);
  readonly zone = signal('America/Manaus');
  readonly hour = signal('06:00');

  private polling?: Subscription;
  private mutation?: Subscription;
  private discovery?: Subscription;
  private dirty = false;

  constructor() {
    this.destroy.onDestroy(() => {
      this.polling?.unsubscribe();
      this.mutation?.unsubscribe();
      this.discovery?.unsubscribe();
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
        },
        error: (error: ApiFailure) => {
          this.failure.set(error);
          this.loading.set(false);
        },
      });
  }

  refreshSources(): void {
    if (this.sourcesLoading()) return;
    this.sourcesLoading.set(true);
    this.sourcesFailure.set(null);
    this.sourceOrganizations.set([]);
    this.discovery = this.api
      .sourceOrganizations()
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
      .listCollections(15, 0)
      .pipe(takeUntilDestroyed(this.destroy))
      .subscribe({
        next: (rows) => this.collections.set(rows),
        error: () => undefined,
      });
  }

  select(id: string): void {
    this.polling?.unsubscribe();
    this.mutation?.unsubscribe();
    this.busy.set(false);
    this.organizationId.set(id);
    this.status.set(null);
    this.queuedCollectionId.set(null);
    this.failure.set(null);
    this.dirty = false;
    if (!id) return;
    this.loading.set(true);
    this.polling = timer(0, 15000)
      .pipe(
        exhaustMap(() => this.api.syncStatus(id)),
        takeUntilDestroyed(this.destroy)
      )
      .subscribe({
        next: (value) => {
          this.accept(value);
          this.refreshCollections();
        },
        error: (error: ApiFailure) => {
          this.status.set(null);
          this.failure.set(error);
          this.loading.set(false);
        },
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
        },
        error: (error: ApiFailure) => this.failure.set(error),
      });
  }

  runSync(): void {
    if (!this.status()?.can_manage || this.busy()) return;
    this.busy.set(true);
    this.failure.set(null);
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
          this.refreshCollections();
        },
        error: (error: ApiFailure) => this.failure.set(error),
      });
  }

  runRpa(): void {
    if (!this.organizationId() || this.busy()) return;
    this.busy.set(true);
    this.failure.set(null);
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
          this.refreshCollections();
        },
        error: (error: ApiFailure) => this.failure.set(error),
      });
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
