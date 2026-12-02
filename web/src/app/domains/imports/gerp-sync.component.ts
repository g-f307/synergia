import { Component, DestroyRef, OnInit, computed, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { EMPTY, Subscription, catchError, exhaustMap, finalize, timer } from 'rxjs';

import { ApiFailure } from '../../shared/api/api-error';
import { I18nService } from '../../shared/i18n/i18n.service';
import {
  AlertComponent,
  ConfirmationComponent,
  PaginationComponent,
  ResponsiveTableComponent,
  StateComponent
} from '../../shared/ui/ui-kit';
import {
  GerpRunSummary,
  GerpService,
  GerpSyncStatus,
  GerpWipCheckResponse
} from './gerp.service';
import { OrganizationOption } from './import.models';

const ACTIVE_POLL_MS = 3000;
const IDLE_POLL_MS = 15000;
const MAX_BACKOFF_POLL_MS = 30000;
const PAGE_SIZE = 25;

const STAGE_KEYS = {
  queued: 'gerpSync.stages.queued',
  starting: 'gerpSync.stages.starting',
  sso: 'gerpSync.stages.sso',
  jnlp: 'gerpSync.stages.jnlp',
  forms_open: 'gerpSync.stages.forms_open',
  discovering_orgs: 'gerpSync.stages.discovering_orgs',
  collecting_org: 'gerpSync.stages.collecting_org',
  org_exported: 'gerpSync.stages.org_exported',
  validating: 'gerpSync.stages.validating',
  publishing: 'gerpSync.stages.publishing',
  completed: 'gerpSync.stages.completed',
  failed: 'gerpSync.stages.failed',
  cancelled: 'gerpSync.stages.cancelled'
} as const;

const STATE_KEYS = {
  queued: 'gerpSync.states.queued',
  collecting: 'gerpSync.states.collecting',
  publishing: 'gerpSync.states.publishing',
  completed: 'gerpSync.states.completed',
  failed: 'gerpSync.states.failed',
  cancelled: 'gerpSync.states.cancelled'
} as const;

const TRIGGER_KEYS = {
  scheduled: 'gerpSync.triggers.scheduled',
  manual: 'gerpSync.triggers.manual'
} as const;

@Component({
  imports: [
    AlertComponent,
    ConfirmationComponent,
    PaginationComponent,
    ResponsiveTableComponent,
    StateComponent
  ],
  templateUrl: './gerp-sync.component.html',
  styleUrl: './gerp-sync.component.css'
})
export class GerpSyncComponent implements OnInit {
  readonly i18n = inject(I18nService);
  private readonly api = inject(GerpService);
  private readonly destroy = inject(DestroyRef);

  readonly organizations = signal<OrganizationOption[]>([]);
  readonly organizationId = signal('');
  readonly status = signal<GerpSyncStatus | null>(null);
  readonly selectedRunId = signal<string | null>(null);
  readonly pinnedRunId = signal<string | null>(null);
  readonly wipCheck = signal<GerpWipCheckResponse | null>(null);
  readonly page = signal(1);

  readonly loading = signal(true);
  readonly holdsLoading = signal(false);
  readonly busy = signal(false);
  readonly cancelConfirmOpen = signal(false);
  readonly feedback = signal<string | null>(null);
  readonly failure = signal<ApiFailure | null>(null);
  readonly holdsFailure = signal<ApiFailure | null>(null);

  readonly enabled = signal(false);
  readonly timezone = signal('America/Manaus');
  readonly dailyTime = signal('08:00');
  readonly lookbackDays = signal(1);
  readonly responsibilitiesText = signal('NW1, NW4, NW7, NW8');

  readonly activeRun = computed(() => this.status()?.active_run ?? null);
  readonly latestRun = computed(() => this.status()?.latest_run ?? null);
  readonly totalPages = computed(() => {
    const total = this.wipCheck()?.result?.total_registros ?? 0;
    return Math.max(1, Math.ceil(total / PAGE_SIZE));
  });
  readonly holdColumns = computed(() => {
    const first = this.wipCheck()?.result?.holds[0]?.dados;
    if (!first) return [];
    const preferred = ['HOLDGROUPCODE', 'STATUS', 'MODEL', 'ITEM', 'SERIALNUMBER', 'RECEIPTDATE'];
    const keys = Object.keys(first);
    const ordered = preferred.filter((key) => keys.includes(key));
    const remaining = keys.filter((key) => !ordered.includes(key));
    return [...ordered, ...remaining];
  });

  private polling?: Subscription;
  private mutation?: Subscription;
  private holdsSub?: Subscription;
  private pollingIntervalMs = IDLE_POLL_MS;
  private consecutivePollErrors = 0;
  private pollFailed = false;
  private dirty = false;
  private lastLoadedRunKey = '';

  constructor() {
    this.destroy.onDestroy(() => {
      this.polling?.unsubscribe();
      this.mutation?.unsubscribe();
      this.holdsSub?.unsubscribe();
    });
  }

  ngOnInit(): void {
    this.api
      .organizations()
      .pipe(takeUntilDestroyed(this.destroy))
      .subscribe({
        next: (list) => {
          this.organizations.set(list);
          this.loading.set(false);
          if (list.length === 1) {
            this.selectOrganization(list[0].id);
          }
        },
        error: (error: ApiFailure) => {
          this.failure.set(error);
          this.loading.set(false);
        }
      });
  }

  selectOrganization(id: string): void {
    this.polling?.unsubscribe();
    this.mutation?.unsubscribe();
    this.holdsSub?.unsubscribe();
    this.organizationId.set(id);
    this.status.set(null);
    this.selectedRunId.set(null);
    this.pinnedRunId.set(null);
    this.wipCheck.set(null);
    this.page.set(1);
    this.feedback.set(null);
    this.failure.set(null);
    this.holdsFailure.set(null);
    this.busy.set(false);
    this.consecutivePollErrors = 0;
    this.pollFailed = false;
    this.dirty = false;
    this.lastLoadedRunKey = '';
    if (!id) return;
    this.loading.set(true);
    this.startPolling(id, IDLE_POLL_MS);
  }

  markDirty(): void {
    this.dirty = true;
    this.feedback.set(null);
  }

  saveSchedule(): void {
    const current = this.status();
    if (!current?.can_manage || this.busy()) return;
    const responsibilities = this.responsibilitiesText()
      .split(/[\s,;]+/)
      .map((item) => item.trim().toUpperCase())
      .filter(Boolean);
    this.busy.set(true);
    this.failure.set(null);
    this.feedback.set(null);
    this.mutation = this.api
      .configureSync({
        organization_id: this.organizationId(),
        enabled: this.enabled(),
        timezone: this.timezone().trim(),
        daily_time: this.dailyTime(),
        lookback_days: Number(this.lookbackDays()) || 1,
        responsibilities
      })
      .pipe(
        takeUntilDestroyed(this.destroy),
        finalize(() => this.busy.set(false))
      )
      .subscribe({
        next: (value) => {
          this.dirty = false;
          this.feedback.set(this.i18n.t('gerpSync.scheduleSaved'));
          this.acceptStatus(value);
        },
        error: (error: ApiFailure) => this.failure.set(error)
      });
  }

  runNow(): void {
    const current = this.status();
    if (!current?.can_manage || current.active_run || this.busy()) return;
    this.busy.set(true);
    this.failure.set(null);
    this.feedback.set(null);
    this.mutation = this.api
      .runNow(this.organizationId())
      .pipe(
        takeUntilDestroyed(this.destroy),
        finalize(() => this.busy.set(false))
      )
      .subscribe({
        next: (value) => {
          this.feedback.set(this.i18n.t('gerpSync.manualRunQueued'));
          this.acceptStatus(value);
        },
        error: (error: ApiFailure) => this.failure.set(error)
      });
  }

  requestCancel(): void {
    if (!this.status()?.can_manage || !this.activeRun() || this.busy()) return;
    this.cancelConfirmOpen.set(true);
  }

  dismissCancel(): void {
    this.cancelConfirmOpen.set(false);
  }

  confirmCancel(): void {
    const current = this.status();
    if (!current?.can_manage || !current.active_run || this.busy()) return;
    this.cancelConfirmOpen.set(false);
    this.busy.set(true);
    this.failure.set(null);
    this.feedback.set(null);
    this.mutation = this.api
      .cancelRun(this.organizationId())
      .pipe(
        takeUntilDestroyed(this.destroy),
        finalize(() => this.busy.set(false))
      )
      .subscribe({
        next: (value) => {
          this.feedback.set(this.i18n.t('gerpSync.runCancelled'));
          this.acceptStatus(value);
        },
        error: (error: ApiFailure) => this.failure.set(error)
      });
  }

  inspectRun(run: GerpRunSummary): void {
    if (run.state !== 'completed') return;
    const latestCompleted = this.status()?.recent_runs.find((item) => item.state === 'completed');
    this.pinnedRunId.set(latestCompleted && run.id === latestCompleted.id ? null : run.id);
    this.selectedRunId.set(run.id);
    this.page.set(1);
    this.lastLoadedRunKey = `${run.id}:${run.updated_at}:1`;
    this.loadWipCheck(this.organizationId(), run.id, 1);
  }

  followLatestRun(): void {
    this.pinnedRunId.set(null);
    const current = this.status();
    const latestCompleted = current?.recent_runs.find((item) => item.state === 'completed');
    this.page.set(1);
    if (!current || !current.can_read_holds || !latestCompleted) {
      this.selectedRunId.set(null);
      this.lastLoadedRunKey = '';
      return;
    }
    this.selectedRunId.set(latestCompleted.id);
    this.lastLoadedRunKey = `${latestCompleted.id}:${latestCompleted.updated_at}:1`;
    this.loadWipCheck(current.organization_id, latestCompleted.id, 1);
  }

  changePage(nextPage: number): void {
    const runId = this.selectedRunId();
    const summary = this.status()?.recent_runs.find((item) => item.id === runId);
    this.page.set(nextPage);
    if (runId && summary) {
      this.lastLoadedRunKey = `${runId}:${summary.updated_at}:${nextPage}`;
    }
    this.loadWipCheck(this.organizationId(), runId ?? undefined, nextPage);
  }

  stageLabel(stage: string): string {
    const key = STAGE_KEYS[stage as keyof typeof STAGE_KEYS];
    return key ? this.i18n.t(key) : stage;
  }

  stateLabel(state: string): string {
    const key = STATE_KEYS[state as keyof typeof STATE_KEYS];
    return key ? this.i18n.t(key) : state;
  }

  triggerLabel(trigger: string): string {
    const key = TRIGGER_KEYS[trigger as keyof typeof TRIGGER_KEYS];
    return key ? this.i18n.t(key) : trigger;
  }

  formatDateTime(value: string | null): string {
    if (!value) return this.i18n.t('common.notAvailable');
    return this.i18n.formatDate(value, {
      dateStyle: 'short',
      timeStyle: 'short',
      timeZone: this.status()?.timezone ?? this.i18n.timezone()
    });
  }

  private startPolling(organizationId: string, intervalMs: number, immediate = true): void {
    this.polling?.unsubscribe();
    this.pollingIntervalMs = intervalMs;
    this.polling = timer(immediate ? 0 : intervalMs, intervalMs)
      .pipe(
        exhaustMap(() =>
          this.api.syncStatus(organizationId).pipe(
            catchError((error: ApiFailure) => {
              this.handlePollError(organizationId, error);
              return EMPTY;
            })
          )
        ),
        takeUntilDestroyed(this.destroy)
      )
      .subscribe({
        next: (value) => {
          this.consecutivePollErrors = 0;
          if (this.pollFailed) {
            this.failure.set(null);
            this.pollFailed = false;
          }
          this.acceptStatus(value);
        }
      });
  }

  private handlePollError(organizationId: string, error: ApiFailure): void {
    this.failure.set(error);
    this.loading.set(false);
    const isAuthFailure =
      error.kind === 'unauthorized' ||
      error.kind === 'forbidden' ||
      error.status === 401 ||
      error.status === 403;
    if (isAuthFailure) {
      this.polling?.unsubscribe();
      this.holdsSub?.unsubscribe();
      this.status.set(null);
      this.wipCheck.set(null);
      this.holdsFailure.set(null);
      this.selectedRunId.set(null);
      this.pinnedRunId.set(null);
      this.lastLoadedRunKey = '';
      this.pollFailed = false;
      this.consecutivePollErrors = 0;
      return;
    }
    this.pollFailed = true;
    this.consecutivePollErrors += 1;
    const baseInterval = this.status()?.active_run ? ACTIVE_POLL_MS : IDLE_POLL_MS;
    const backoffMs = Math.min(
      MAX_BACKOFF_POLL_MS,
      baseInterval * Math.pow(2, Math.min(this.consecutivePollErrors - 1, 2))
    );
    if (backoffMs !== this.pollingIntervalMs) {
      this.startPolling(organizationId, backoffMs, false);
    }
  }

  private acceptStatus(value: GerpSyncStatus): void {
    this.status.set(value);
    this.loading.set(false);
    if (!this.dirty) {
      this.enabled.set(value.enabled);
      this.timezone.set(value.timezone);
      this.dailyTime.set(value.daily_time);
      this.lookbackDays.set(value.lookback_days);
      this.responsibilitiesText.set(value.responsibilities.join(', '));
    }

    const desiredInterval = value.active_run ? ACTIVE_POLL_MS : IDLE_POLL_MS;
    if (desiredInterval !== this.pollingIntervalMs) {
      this.startPolling(value.organization_id, desiredInterval, false);
    }

    const latestCompleted = value.recent_runs.find((run) => run.state === 'completed');
    const pinned = this.pinnedRunId();
    if (value.can_read_holds && (pinned || latestCompleted)) {
      const targetRunId = pinned ?? latestCompleted!.id;
      const targetSummary =
        value.recent_runs.find((run) => run.id === targetRunId) ?? latestCompleted;
      const runChanged = this.selectedRunId() !== targetRunId;
      if (runChanged) {
        this.page.set(1);
      }
      const nextPage = this.page();
      const stamp = targetSummary?.updated_at ?? '';
      const runKey = `${targetRunId}:${stamp}:${nextPage}`;
      if (runKey !== this.lastLoadedRunKey) {
        this.selectedRunId.set(targetRunId);
        this.lastLoadedRunKey = runKey;
        this.loadWipCheck(value.organization_id, targetRunId, nextPage);
      }
    } else if (!latestCompleted && !pinned) {
      this.selectedRunId.set(null);
      this.lastLoadedRunKey = '';
      this.wipCheck.set(null);
    }
  }

  private loadWipCheck(organizationId: string, runId: string | undefined, page: number): void {
    this.holdsSub?.unsubscribe();
    this.holdsLoading.set(true);
    this.holdsFailure.set(null);
    this.holdsSub = this.api
      .wipCheck(organizationId, runId, page, PAGE_SIZE)
      .pipe(
        takeUntilDestroyed(this.destroy),
        finalize(() => this.holdsLoading.set(false))
      )
      .subscribe({
        next: (response) => {
          this.holdsFailure.set(null);
          this.wipCheck.set(response);
        },
        error: (error: ApiFailure) => {
          this.lastLoadedRunKey = '';
          this.holdsFailure.set(error);
          this.wipCheck.set(null);
        }
      });
  }
}
