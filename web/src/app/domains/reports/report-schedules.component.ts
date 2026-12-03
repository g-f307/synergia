import { Component, DestroyRef, OnInit, computed, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { DomSanitizer, SafeResourceUrl } from '@angular/platform-browser';
import { RouterLink } from '@angular/router';
import { EMPTY, Subscription, catchError, exhaustMap, finalize, timer } from 'rxjs';

import { SessionService } from '../../core/session.service';
import { ApiFailure } from '../../shared/api/api-error';
import { I18nService } from '../../shared/i18n/i18n.service';
import {
  AlertComponent,
  BadgeComponent,
  ModalComponent,
  PaginationComponent,
  ResponsiveTableComponent,
  StateComponent
} from '../../shared/ui/ui-kit';
import {
  AuthorizedRecipient,
  PreviewAttachment,
  ReportEmptyPolicy,
  ReportIncompletePolicy,
  ReportScheduleFormat,
  ReportScheduleFrequency,
  ReportScheduleOccurrencePage,
  ReportScheduleOptions,
  ReportSchedulePage,
  ReportSchedulePreview,
  ReportScheduleRoutine,
  ReportScheduleSelection,
  ReportScheduleService,
  ReportScheduleType
} from './report-schedule.service';

const POLL_INTERVAL_MS = 15000;

const WEEKDAY_KEYS = [
  'reportSchedules.weekday.mon',
  'reportSchedules.weekday.tue',
  'reportSchedules.weekday.wed',
  'reportSchedules.weekday.thu',
  'reportSchedules.weekday.fri',
  'reportSchedules.weekday.sat',
  'reportSchedules.weekday.sun'
] as const;

const STATE_KEYS = {
  queued: 'reportSchedules.state.queued',
  generating: 'reportSchedules.state.generating',
  ready: 'reportSchedules.state.ready',
  enqueued: 'reportSchedules.state.enqueued',
  sending: 'reportSchedules.state.sending',
  uncertain: 'reportSchedules.state.uncertain',
  accepted: 'reportSchedules.state.accepted',
  skipped: 'reportSchedules.state.skipped',
  blocked: 'reportSchedules.state.blocked',
  failed: 'reportSchedules.state.failed',
  cancelled: 'reportSchedules.state.cancelled'
} as const;

const TRIGGER_KEYS = {
  manual: 'reportSchedules.trigger.manual',
  scheduled: 'reportSchedules.trigger.scheduled'
} as const;

export function generateUuidV4(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  const bytes = new Uint8Array(16);
  if (typeof crypto !== 'undefined' && typeof crypto.getRandomValues === 'function') {
    crypto.getRandomValues(bytes);
  } else {
    for (let i = 0; i < 16; i++) bytes[i] = Math.floor(Math.random() * 256);
  }
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

@Component({
  selector: 'syn-report-schedules',
  imports: [
    AlertComponent,
    BadgeComponent,
    ModalComponent,
    PaginationComponent,
    ResponsiveTableComponent,
    RouterLink,
    StateComponent
  ],
  templateUrl: './report-schedules.component.html',
  styleUrl: './report-schedules.component.css'
})
export class ReportSchedulesComponent implements OnInit {
  readonly i18n = inject(I18nService);
  readonly session = inject(SessionService);
  private readonly api = inject(ReportScheduleService);
  private readonly sanitizer = inject(DomSanitizer);
  private readonly destroy = inject(DestroyRef);

  readonly options = signal<ReportScheduleOptions | null>(null);
  readonly filterOrganizationId = signal('');
  readonly page = signal(1);
  readonly routines = signal<ReportSchedulePage | null>(null);
  readonly loading = signal(true);
  readonly busy = signal(false);
  readonly failure = signal<ApiFailure | null>(null);
  readonly feedback = signal<string | null>(null);

  // Editor state
  readonly editorOpen = signal(false);
  readonly editingId = signal<string | null>(null);
  readonly editingRevision = signal<number | null>(null);
  readonly formError = signal('');
  readonly name = signal('');
  readonly organizationId = signal('');
  readonly enabled = signal(true);
  readonly timezone = signal('America/Manaus');
  readonly dailyTime = signal('08:00');
  readonly frequency = signal<ReportScheduleFrequency>('daily');
  readonly weekdays = signal<number[]>([0, 2, 4]);
  readonly lookbackDays = signal(7);
  readonly staleAfterHours = signal(48);
  readonly selectedReports = signal<ReportScheduleType[]>(['workorder_consolidated', 'oqc_summary']);
  readonly exportFormat = signal<ReportScheduleFormat>('csv');
  readonly emptyPolicy = signal<ReportEmptyPolicy>('skip');
  readonly incompletePolicy = signal<ReportIncompletePolicy>('block');
  readonly recipients = signal<AuthorizedRecipient[]>([]);
  readonly newRecipientEmail = signal('');
  readonly toEmails = signal<string[]>([]);
  readonly ccEmails = signal<string[]>([]);

  // Per-report filters preserved across edits
  readonly woFilterState = signal('');
  readonly woFilterWorkorder = signal('');
  readonly oqcFilterState = signal('');
  readonly oqcFilterWorkorder = signal('');
  readonly oqcFilterLot = signal('');
  readonly oqcFilterPriority = signal('');

  // Preview state (Blob URL inside sandboxed iframe preserves styles safely)
  readonly previewOpen = signal(false);
  readonly previewLoading = signal(false);
  readonly previewData = signal<ReportSchedulePreview | null>(null);
  readonly previewTimezone = signal<string | undefined>(undefined);
  readonly previewUrl = signal<SafeResourceUrl | null>(null);
  private previewBlobUrl: string | null = null;

  // Run / Test confirmation state (preserves idempotency key across retries)
  readonly confirmRunRoutine = signal<ReportScheduleRoutine | null>(null);
  readonly confirmTestSend = signal(false);
  readonly pendingRunRequestId = signal<string | null>(null);
  readonly confirmPreviewLoading = signal(false);
  readonly confirmPreview = signal<ReportSchedulePreview | null>(null);
  readonly confirmRevisionChanged = signal(false);

  // History state
  readonly historyRoutine = signal<ReportScheduleRoutine | null>(null);
  readonly historyPage = signal(1);
  readonly historyData = signal<ReportScheduleOccurrencePage | null>(null);
  readonly historyLoading = signal(false);

  readonly canAuthorizeRecipients = computed(() => this.session.hasPermission('access.admin'));
  readonly weekdayIndices = [0, 1, 2, 3, 4, 5, 6];
  readonly totalPages = computed(() => {
    const total = this.routines()?.total ?? 0;
    return Math.max(1, Math.ceil(total / 25));
  });
  readonly historyTotalPages = computed(() => {
    const total = this.historyData()?.total ?? 0;
    return Math.max(1, Math.ceil(total / 25));
  });

  private listSub?: Subscription;
  private pollSub?: Subscription;
  private recipientsSub?: Subscription;
  private historySub?: Subscription;
  private previewSub?: Subscription;
  private confirmPreviewSub?: Subscription;
  private listSeq = 0;
  private previewSeq = 0;

  constructor() {
    this.destroy.onDestroy(() => {
      this.listSub?.unsubscribe();
      this.pollSub?.unsubscribe();
      this.recipientsSub?.unsubscribe();
      this.historySub?.unsubscribe();
      this.previewSub?.unsubscribe();
      this.confirmPreviewSub?.unsubscribe();
      this.revokePreviewUrl();
    });
  }

  ngOnInit(): void {
    this.api
      .options()
      .pipe(takeUntilDestroyed(this.destroy))
      .subscribe({
        next: (opts) => {
          this.options.set(opts);
          if (opts.organizations.length === 1) {
            this.organizationId.set(opts.organizations[0].id);
          }
          this.loadRoutines();
          this.startAutoRefresh();
        },
        error: (err: ApiFailure) => {
          this.failure.set(err);
          this.loading.set(false);
        }
      });
  }

  loadRoutines(): void {
    this.listSub?.unsubscribe();
    const seq = ++this.listSeq;
    const orgId = this.filterOrganizationId();
    const currentPage = this.page();
    this.loading.set(true);
    this.failure.set(null);
    this.listSub = this.api
      .list(orgId, currentPage, 25)
      .pipe(
        takeUntilDestroyed(this.destroy),
        finalize(() => {
          if (seq === this.listSeq) this.loading.set(false);
        })
      )
      .subscribe({
        next: (data) => {
          if (seq === this.listSeq) this.routines.set(data);
        },
        error: (err: ApiFailure) => {
          if (seq === this.listSeq) this.failure.set(err);
        }
      });
  }

  private startAutoRefresh(): void {
    this.pollSub?.unsubscribe();
    this.pollSub = timer(POLL_INTERVAL_MS, POLL_INTERVAL_MS)
      .pipe(
        exhaustMap(() =>
          this.api.list(this.filterOrganizationId(), this.page(), 25).pipe(
            catchError((err: ApiFailure) => {
              const isAuthFailure =
                err.kind === 'unauthorized' ||
                err.kind === 'forbidden' ||
                err.status === 401 ||
                err.status === 403;
              if (isAuthFailure) {
                this.pollSub?.unsubscribe();
                this.historySub?.unsubscribe();
                this.routines.set(null);
                this.historyData.set(null);
                this.failure.set(err);
              }
              return EMPTY;
            }),
            finalize(() => {
              if (this.historyRoutine() && !this.historyLoading() && this.routines() !== null) {
                this.loadHistory(true);
              }
            })
          )
        ),
        takeUntilDestroyed(this.destroy)
      )
      .subscribe({
        next: (data) => this.routines.set(data)
      });
  }

  filterByOrganization(orgId: string): void {
    this.filterOrganizationId.set(orgId);
    this.page.set(1);
    this.loadRoutines();
    this.startAutoRefresh();
  }

  changePage(nextPage: number): void {
    this.page.set(nextPage);
    this.loadRoutines();
    this.startAutoRefresh();
  }

  openCreate(): void {
    this.editingId.set(null);
    this.editingRevision.set(null);
    this.formError.set('');
    this.name.set('');
    const defaultOrg = this.filterOrganizationId() || this.options()?.organizations[0]?.id || '';
    this.organizationId.set(defaultOrg);
    this.enabled.set(true);
    this.timezone.set('America/Manaus');
    this.dailyTime.set('08:00');
    this.frequency.set('daily');
    this.weekdays.set([0, 2, 4]);
    this.lookbackDays.set(7);
    this.staleAfterHours.set(48);
    this.selectedReports.set(['workorder_consolidated', 'oqc_summary']);
    this.exportFormat.set('csv');
    this.emptyPolicy.set('skip');
    this.incompletePolicy.set('block');
    this.woFilterState.set('');
    this.woFilterWorkorder.set('');
    this.oqcFilterState.set('');
    this.oqcFilterWorkorder.set('');
    this.oqcFilterLot.set('');
    this.oqcFilterPriority.set('');
    this.toEmails.set([]);
    this.ccEmails.set([]);
    this.newRecipientEmail.set('');
    this.editorOpen.set(true);
    if (defaultOrg) this.loadRecipients(defaultOrg);
  }

  openEdit(routine: ReportScheduleRoutine): void {
    const def = routine.definition;
    this.editingId.set(routine.id);
    this.editingRevision.set(routine.current_revision);
    this.formError.set('');
    this.name.set(def.name);
    this.organizationId.set(routine.organization_id);
    this.enabled.set(def.enabled);
    this.timezone.set(def.timezone);
    this.dailyTime.set(def.daily_time);
    this.frequency.set(def.frequency);
    this.weekdays.set([...(def.weekdays ?? [])]);
    this.lookbackDays.set(def.lookback_days);
    this.staleAfterHours.set(def.stale_after_hours);
    this.selectedReports.set(def.reports.map((item) => item.report_type));
    this.exportFormat.set(def.export_format);
    this.emptyPolicy.set(def.empty_policy);
    this.incompletePolicy.set(def.incomplete_policy);

    const woSel = def.reports.find((item) => item.report_type === 'workorder_consolidated');
    const oqcSel = def.reports.find((item) => item.report_type === 'oqc_summary');
    this.woFilterState.set(String(woSel?.filters?.['state'] ?? ''));
    this.woFilterWorkorder.set(String(woSel?.filters?.['workorder_number'] ?? ''));
    this.oqcFilterState.set(String(oqcSel?.filters?.['state'] ?? ''));
    this.oqcFilterWorkorder.set(String(oqcSel?.filters?.['workorder_number'] ?? ''));
    this.oqcFilterLot.set(String(oqcSel?.filters?.['lot_number'] ?? ''));
    this.oqcFilterPriority.set(String(oqcSel?.filters?.['priority'] ?? ''));

    this.toEmails.set([...def.to]);
    this.ccEmails.set([...def.cc]);
    this.newRecipientEmail.set('');
    this.editorOpen.set(true);
    this.loadRecipients(routine.organization_id);
  }

  closeEditor(): void {
    if (!this.busy()) this.editorOpen.set(false);
  }

  onEditorOrganizationChange(orgId: string): void {
    this.organizationId.set(orgId);
    this.toEmails.set([]);
    this.ccEmails.set([]);
    this.recipients.set([]);
    if (orgId) this.loadRecipients(orgId);
  }

  loadRecipients(orgId: string): void {
    this.recipientsSub?.unsubscribe();
    this.recipientsSub = this.api
      .recipients(orgId)
      .pipe(takeUntilDestroyed(this.destroy))
      .subscribe({
        next: (list) => this.recipients.set(list),
        error: (err: ApiFailure) => this.formError.set(err.message)
      });
  }

  addAuthorizedRecipient(): void {
    const email = this.newRecipientEmail().trim();
    const orgId = this.organizationId();
    if (!email || !orgId || this.busy() || !this.canAuthorizeRecipients()) return;
    this.busy.set(true);
    this.formError.set('');
    this.api
      .authorizeRecipient(orgId, email)
      .pipe(
        takeUntilDestroyed(this.destroy),
        finalize(() => this.busy.set(false))
      )
      .subscribe({
        next: () => {
          this.newRecipientEmail.set('');
          this.loadRecipients(orgId);
        },
        error: (err: ApiFailure) => this.formError.set(err.message)
      });
  }

  toggleWeekday(day: number): void {
    const current = this.weekdays();
    this.weekdays.set(
      current.includes(day) ? current.filter((d) => d !== day) : [...current, day].sort((a, b) => a - b)
    );
  }

  toggleReportType(type: ReportScheduleType): void {
    const current = this.selectedReports();
    this.selectedReports.set(
      current.includes(type) ? current.filter((item) => item !== type) : [...current, type]
    );
  }

  toggleRecipient(list: 'to' | 'cc', email: string): void {
    if (list === 'to') {
      const next = this.toEmails().includes(email)
        ? this.toEmails().filter((item) => item !== email)
        : [...this.toEmails(), email];
      this.toEmails.set(next);
      this.ccEmails.set(this.ccEmails().filter((item) => !next.includes(item)));
    } else {
      if (this.toEmails().includes(email)) return;
      const next = this.ccEmails().includes(email)
        ? this.ccEmails().filter((item) => item !== email)
        : [...this.ccEmails(), email];
      this.ccEmails.set(next);
    }
  }

  private buildReportSelections(): ReportScheduleSelection[] {
    return this.selectedReports().map((report_type) => {
      const filters: Record<string, string> = {};
      if (report_type === 'workorder_consolidated') {
        if (this.woFilterState().trim()) filters['state'] = this.woFilterState().trim();
        if (this.woFilterWorkorder().trim()) {
          filters['workorder_number'] = this.woFilterWorkorder().trim();
        }
      } else {
        if (this.oqcFilterState().trim()) filters['state'] = this.oqcFilterState().trim();
        if (this.oqcFilterWorkorder().trim()) {
          filters['workorder_number'] = this.oqcFilterWorkorder().trim();
        }
        if (this.oqcFilterLot().trim()) filters['lot_number'] = this.oqcFilterLot().trim();
        if (this.oqcFilterPriority().trim()) filters['priority'] = this.oqcFilterPriority().trim();
      }
      return { report_type, filters };
    });
  }

  saveRoutine(event: Event): void {
    event.preventDefault();
    this.formError.set('');
    if (!this.name().trim() || !this.organizationId()) {
      this.formError.set(this.i18n.t('reportSchedules.validationRequired'));
      return;
    }
    if (!this.selectedReports().length) {
      this.formError.set(this.i18n.t('reportSchedules.validationReports'));
      return;
    }
    if (!this.toEmails().length || !this.ccEmails().length) {
      this.formError.set(this.i18n.t('reportSchedules.validationRecipients'));
      return;
    }
    const payload = {
      name: this.name().trim(),
      organization_id: this.organizationId(),
      enabled: this.enabled(),
      timezone: this.timezone().trim(),
      daily_time: this.dailyTime(),
      frequency: this.frequency(),
      weekdays: this.frequency() === 'weekly' ? this.weekdays() : [],
      lookback_days: Number(this.lookbackDays()) || 7,
      stale_after_hours: Number(this.staleAfterHours()) || 48,
      reports: this.buildReportSelections(),
      export_format: this.exportFormat(),
      to: this.toEmails(),
      cc: this.ccEmails(),
      empty_policy: this.emptyPolicy(),
      incomplete_policy: this.incompletePolicy(),
      expected_revision: this.editingRevision()
    };
    this.busy.set(true);
    const id = this.editingId();
    const request$ = id ? this.api.update(id, payload) : this.api.create(payload);
    request$
      .pipe(
        takeUntilDestroyed(this.destroy),
        finalize(() => this.busy.set(false))
      )
      .subscribe({
        next: () => {
          this.editorOpen.set(false);
          this.feedback.set(this.i18n.t('reportSchedules.saved'));
          this.loadRoutines();
        },
        error: (err: ApiFailure) => this.formError.set(err.message)
      });
  }

  toggleEnabled(routine: ReportScheduleRoutine): void {
    if (this.busy()) return;
    this.busy.set(true);
    this.failure.set(null);
    this.api
      .toggle(routine.id, !routine.definition.enabled, routine.current_revision)
      .pipe(
        takeUntilDestroyed(this.destroy),
        finalize(() => this.busy.set(false))
      )
      .subscribe({
        next: () => {
          this.feedback.set(
            this.i18n.t(
              routine.definition.enabled ? 'reportSchedules.paused' : 'reportSchedules.activated'
            )
          );
          this.loadRoutines();
        },
        error: (err: ApiFailure) => this.failure.set(err)
      });
  }

  openPreview(routine: ReportScheduleRoutine): void {
    this.previewSub?.unsubscribe();
    const seq = ++this.previewSeq;
    this.revokePreviewUrl();
    this.previewOpen.set(true);
    this.previewLoading.set(true);
    this.previewData.set(null);
    this.previewTimezone.set(routine.definition.timezone);
    this.failure.set(null);
    this.previewSub = this.api
      .preview(routine.id)
      .pipe(
        takeUntilDestroyed(this.destroy),
        finalize(() => {
          if (seq === this.previewSeq) this.previewLoading.set(false);
        })
      )
      .subscribe({
        next: (data) => {
          if (seq !== this.previewSeq) return;
          this.previewData.set(data);
          this.setPreviewHtml(data.html);
        },
        error: (err: ApiFailure) => {
          if (seq !== this.previewSeq) return;
          this.previewOpen.set(false);
          this.failure.set(err);
        }
      });
  }

  closePreview(): void {
    this.previewSeq += 1;
    this.previewSub?.unsubscribe();
    this.previewOpen.set(false);
    this.previewLoading.set(false);
    this.previewData.set(null);
    this.previewTimezone.set(undefined);
    this.revokePreviewUrl();
  }

  private setPreviewHtml(html: string): void {
    this.revokePreviewUrl();
    const blob = new Blob([html], { type: 'text/html;charset=utf-8' });
    this.previewBlobUrl = URL.createObjectURL(blob);
    this.previewUrl.set(this.sanitizer.bypassSecurityTrustResourceUrl(this.previewBlobUrl));
  }

  private revokePreviewUrl(): void {
    if (this.previewBlobUrl) {
      URL.revokeObjectURL(this.previewBlobUrl);
      this.previewBlobUrl = null;
    }
    this.previewUrl.set(null);
  }

  downloadPreviewAttachment(att: PreviewAttachment): void {
    const raw = atob(att.content_base64);
    const bytes = new Uint8Array(raw.length);
    for (let i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
    const blob = new Blob([bytes], { type: att.media_type });
    this.triggerDownload(blob, att.filename);
  }

  requestRun(routine: ReportScheduleRoutine, testSend: boolean): void {
    this.confirmPreviewSub?.unsubscribe();
    this.confirmRunRoutine.set(routine);
    this.confirmTestSend.set(testSend);
    this.pendingRunRequestId.set(generateUuidV4());
    this.confirmPreview.set(null);
    this.confirmRevisionChanged.set(false);
    this.confirmPreviewLoading.set(true);
    this.confirmPreviewSub = this.api
      .preview(routine.id)
      .pipe(
        takeUntilDestroyed(this.destroy),
        finalize(() => this.confirmPreviewLoading.set(false))
      )
      .subscribe({
        next: (data) => {
          if (data.revision !== routine.current_revision) {
            // Routine was modified concurrently: refresh list and require a fresh confirmation.
            this.confirmPreview.set(null);
            this.pendingRunRequestId.set(null);
            this.confirmRevisionChanged.set(true);
            this.loadRoutines();
            return;
          }
          this.confirmPreview.set(data);
        },
        error: (err: ApiFailure) => this.failure.set(err)
      });
  }

  dismissRunConfirm(): void {
    if (!this.busy()) {
      this.confirmPreviewSub?.unsubscribe();
      this.confirmRunRoutine.set(null);
      this.pendingRunRequestId.set(null);
      this.confirmPreview.set(null);
      this.confirmRevisionChanged.set(false);
      this.confirmPreviewLoading.set(false);
    }
  }

  confirmRun(): void {
    const routine = this.confirmRunRoutine();
    const preview = this.confirmPreview();
    if (!routine || !preview || this.busy() || this.confirmPreviewLoading()) return;
    const requestId = this.pendingRunRequestId() ?? generateUuidV4();
    this.pendingRunRequestId.set(requestId);
    this.busy.set(true);
    this.failure.set(null);
    this.api
      .run(routine.id, requestId, this.confirmTestSend(), preview.reference_at, preview.preview_id)
      .pipe(
        takeUntilDestroyed(this.destroy),
        finalize(() => this.busy.set(false))
      )
      .subscribe({
        next: () => {
          this.confirmRunRoutine.set(null);
          this.pendingRunRequestId.set(null);
          this.confirmPreview.set(null);
          this.feedback.set(
            this.i18n.t(
              this.confirmTestSend() ? 'reportSchedules.testQueued' : 'reportSchedules.runQueued'
            )
          );
          this.loadRoutines();
        },
        error: (err: ApiFailure) => {
          if (err.code?.startsWith('report_email_preview_')) {
            // Package can no longer be used: require a fresh preview/confirmation.
            this.confirmPreview.set(null);
            this.pendingRunRequestId.set(null);
          }
          // For transient errors, keep confirm dialog & pendingRunRequestId intact for safe retry.
          this.failure.set(err);
        }
      });
  }

  confirmPeriodSummary(routine: ReportScheduleRoutine): string {
    const preview = this.confirmPreview();
    if (!preview) return this.i18n.t('common.notAvailable');
    const tz = routine.definition.timezone;
    return `${this.formatDateTime(preview.period_start, tz)} → ${this.formatDateTime(preview.period_end, tz)} (${tz})`;
  }

  confirmReportTypes(): ReportScheduleType[] {
    const preview = this.confirmPreview();
    if (!preview) return [];
    return preview.attachments.map((att) => att.report_type);
  }

  confirmAttachments(): string[] {
    const preview = this.confirmPreview();
    if (!preview) return [];
    return preview.attachments.map((att) => att.filename);
  }

  openHistory(routine: ReportScheduleRoutine): void {
    this.historyRoutine.set(routine);
    this.historyPage.set(1);
    this.loadHistory();
  }

  closeHistory(): void {
    this.historySub?.unsubscribe();
    this.historyRoutine.set(null);
    this.historyData.set(null);
  }

  changeHistoryPage(nextPage: number): void {
    this.historyPage.set(nextPage);
    this.loadHistory();
  }

  loadHistory(silent = false): void {
    const routine = this.historyRoutine();
    if (!routine) return;
    this.historySub?.unsubscribe();
    if (!silent) this.historyLoading.set(true);
    this.historySub = this.api
      .occurrences(routine.id, this.historyPage(), 25)
      .pipe(
        takeUntilDestroyed(this.destroy),
        finalize(() => {
          if (!silent) this.historyLoading.set(false);
        })
      )
      .subscribe({
        next: (data) => this.historyData.set(data),
        error: (err: ApiFailure) => {
          if (!silent) this.failure.set(err);
        }
      });
  }

  downloadOccurrenceAttachment(
    routineId: string,
    occurrenceId: string,
    reportType: ReportScheduleType,
    filename: string
  ): void {
    this.api
      .downloadAttachment(routineId, occurrenceId, reportType)
      .pipe(takeUntilDestroyed(this.destroy))
      .subscribe({
        next: (response) => {
          if (response.body) this.triggerDownload(response.body, filename);
        },
        error: (err: ApiFailure) => this.failure.set(err)
      });
  }

  frequencySummary(routine: ReportScheduleRoutine): string {
    const def = routine.definition;
    const daysLabel =
      def.frequency === 'weekly'
        ? def.weekdays.map((d) => this.i18n.t(WEEKDAY_KEYS[d])).join(', ')
        : this.i18n.t('reportSchedules.frequency.daily');
    return `${daysLabel} · ${def.daily_time} (${def.timezone}) · ${this.i18n.t(
      'reportSchedules.lookbackShort',
      { days: this.i18n.formatNumber(def.lookback_days) }
    )}`;
  }

  stateLabel(state: string): string {
    const key = STATE_KEYS[state as keyof typeof STATE_KEYS];
    return key ? this.i18n.t(key) : state;
  }

  triggerLabel(trigger: string, isTest = false): string {
    const key = TRIGGER_KEYS[trigger as keyof typeof TRIGGER_KEYS];
    const base = key ? this.i18n.t(key) : trigger;
    return isTest ? `${base} (${this.i18n.t('reportSchedules.testBadge')})` : base;
  }

  weekdayLabel(day: number): string {
    return this.i18n.t(WEEKDAY_KEYS[day]);
  }

  reportLabel(type: ReportScheduleType): string {
    return this.i18n.t(
      type === 'workorder_consolidated' ? 'reports.type.workorder' : 'reports.type.oqc'
    );
  }

  formatDateTime(value: string | null, timeZone?: string): string {
    if (!value) return this.i18n.t('common.notAvailable');
    return this.i18n.formatDate(value, {
      dateStyle: 'short',
      timeStyle: 'short',
      ...(timeZone ? { timeZone } : {})
    });
  }

  private triggerDownload(blob: Blob, filename: string): void {
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = filename;
    anchor.click();
    URL.revokeObjectURL(url);
  }
}
