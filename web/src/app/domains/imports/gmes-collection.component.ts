import { Component, DestroyRef, OnInit, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ActivatedRoute, RouterLink } from '@angular/router';
import { finalize } from 'rxjs';

import { ApiFailure } from '../../shared/api/api-error';
import { I18nService } from '../../shared/i18n/i18n.service';
import { ConfirmationComponent, ResponsiveTableComponent, StateComponent } from '../../shared/ui/ui-kit';
import { GmesCollection, GmesProductionFact, GmesService } from './gmes.service';

const CANCELLABLE_STATES = new Set([
  'queued',
  'collecting_rpa',
  'collecting_api',
  'reconciling',
  'processing',
  'awaiting_authentication',
]);

@Component({
  imports: [RouterLink, ConfirmationComponent, StateComponent, ResponsiveTableComponent],
  templateUrl: './gmes-collection.component.html',
  styleUrl: './nfp-collection.component.css',
})
export class GmesCollectionComponent implements OnInit {
  readonly i18n = inject(I18nService);
  private readonly api = inject(GmesService);
  private readonly route = inject(ActivatedRoute);
  private readonly destroy = inject(DestroyRef);

  readonly collection = signal<GmesCollection | null>(null);
  readonly facts = signal<GmesProductionFact[]>([]);
  readonly factsTotal = signal(0);
  readonly matchedOnly = signal(true);
  readonly loading = signal(true);
  readonly busy = signal(false);
  readonly failure = signal<ApiFailure | null>(null);
  readonly cancelConfirmOpen = signal(false);

  toggleMatchedOnly(checked: boolean): void {
    this.matchedOnly.set(checked);
    const col = this.collection();
    if (col) {
      this.loadFacts(col.id);
    }
  }

  canCancel(col: GmesCollection): boolean {
    return CANCELLABLE_STATES.has(col.state);
  }

  requestCancel(): void {
    const col = this.collection();
    if (!col || !this.canCancel(col) || this.busy()) return;
    this.cancelConfirmOpen.set(true);
  }

  dismissCancel(): void {
    this.cancelConfirmOpen.set(false);
  }

  confirmCancel(): void {
    const col = this.collection();
    if (!col || this.busy()) return;
    this.cancelConfirmOpen.set(false);
    this.busy.set(true);
    this.api
      .cancel(col.id)
      .pipe(
        takeUntilDestroyed(this.destroy),
        finalize(() => this.busy.set(false))
      )
      .subscribe({
        next: (updated) => this.collection.set(updated),
        error: (error: ApiFailure) => this.failure.set(error),
      });
  }

  ngOnInit(): void {
    const id = this.route.snapshot.paramMap.get('collectionId');
    if (id) {
      this.load(id);
    } else {
      this.loading.set(false);
    }
  }

  load(id: string): void {
    this.loading.set(true);
    this.failure.set(null);
    this.api
      .getCollection(id)
      .pipe(
        takeUntilDestroyed(this.destroy),
        finalize(() => this.loading.set(false))
      )
      .subscribe({
        next: (col) => {
          this.collection.set(col);
          this.loadFacts(col.id);
        },
        error: (error: ApiFailure) => this.failure.set(error),
      });
  }

  private loadFacts(id: string): void {
    this.api
      .productionFacts(id, 1, 50, this.matchedOnly())
      .pipe(takeUntilDestroyed(this.destroy))
      .subscribe({
        next: (page) => {
          this.facts.set(page.items);
          this.factsTotal.set(page.total);
        },
        error: () => {
          this.facts.set([]);
          this.factsTotal.set(0);
        },
      });
  }

  resume(): void {
    const col = this.collection();
    if (!col || this.busy()) return;
    this.busy.set(true);
    this.api
      .resume(col.id)
      .pipe(
        takeUntilDestroyed(this.destroy),
        finalize(() => this.busy.set(false))
      )
      .subscribe({
        next: (updated) => this.collection.set(updated),
        error: (error: ApiFailure) => this.failure.set(error),
      });
  }

  replay(): void {
    const col = this.collection();
    if (!col || this.busy()) return;
    this.busy.set(true);
    this.api
      .replay(col.id, crypto.randomUUID())
      .pipe(
        takeUntilDestroyed(this.destroy),
        finalize(() => this.busy.set(false))
      )
      .subscribe({
        next: (replayed) => this.collection.set(replayed),
        error: (error: ApiFailure) => this.failure.set(error),
      });
  }
}
