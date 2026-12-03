import { Component, DestroyRef, OnInit, computed, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { RouterLink } from '@angular/router';
import { finalize } from 'rxjs';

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
  ReportScheduleService,
  ReportScheduleType
} from './report-schedule.service';

const WEEKDAY_KEYS = [
  'reportSchedules.weekday.mon',
  'reportSchedules.weekday.tue',
  'reportSchedules.weekday.wed',
  'reportSchedules.weekday.thu',
  'reportSchedules.weekday.fri',
  'reportSchedules.weekday.sat',
  'reportSchedules.weekday.sun'
] as const;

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
  private readonly api = inject(ReportScheduleService);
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

  // Preview state
  readonly previewOpen = signal(false);
  readonly previewLoading = signal(false);
  readonly previewData = signal<ReportSchedulePreview | null>(null);

  // Run / Test confirmation state
  readonly confirmRunRoutine = signal<ReportScheduleRoutine | null>(null);
  readonly confirmTestSend = signal(false);

  // History state
  readonly historyRoutine = signal<ReportScheduleRoutine | null>(null);
  readonly historyPage = signal(1);
  readonly historyData = signal<ReportScheduleOccurrencePage | null>(null);
  readonly historyLoading = signal(false);

  readonly weekdayIndices = [0, 1, 2, 3, 4, 5, 6];
  readonly totalPages = computed(() => {
    const total = this.routines()?.total ?? 0;
    return Math.max(1, Math.ceil(total / 25));
  });
  readonly historyTotalPages = computed(() => {
    const total = this.historyData()?.total ?? 0;
    return Math.max(1, Math.ceil(total / 25));
  });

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
        },
        error: (err: ApiFailure) => {
          this.failure.set(err);
          this.loading.set(false);
        }
      });
  }

  loadRoutines(): void {
    this.loading.set(true);
    this.failure.set(null);
    this.api
      .list(this.filterOrganizationId(), this.page(), 25)
      .pipe(
        takeUntilDestroyed(this.destroy),
        finalize(() => this.loading.set(false))
      )
      .subscribe({
        next: (data) => this.routines.set(data),
        error: (err: ApiFailure) => this.failure.set(err)
      });
  }

  filterByOrganization(orgId: string): void {
    this.filterOrganizationId.set(orgId);
    this.page.set(1);
    this.loadRoutines();
  }

  changePage(nextPage: number): void {
    this.page.set(nextPage);
    this.loadRoutines();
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
    this.api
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
    if (!email || !orgId || this.busy()) return;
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
      reports: this.selectedReports().map((report_type) => ({ report_type, filters: {} })),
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
    this.previewOpen.set(true);
    this.previewLoading.set(true);
    this.previewData.set(null);
    this.failure.set(null);
    this.api
      .preview(routine.id)
      .pipe(
        takeUntilDestroyed(this.destroy),
        finalize(() => this.previewLoading.set(false))
      )
      .subscribe({
        next: (data) => this.previewData.set(data),
        error: (err: ApiFailure) => {
          this.previewOpen.set(false);
          this.failure.set(err);
        }
      });
  }

  closePreview(): void {
    this.previewOpen.set(false);
  }

  downloadPreviewAttachment(att: PreviewAttachment): void {
    const raw = atob(att.content_base64);
    const bytes = new Uint8Array(raw.length);
    for (let i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
    const blob = new Blob([bytes], { type: att.media_type });
    this.triggerDownload(blob, att.filename);
  }

  requestRun(routine: ReportScheduleRoutine, testSend: boolean): void {
    this.confirmRunRoutine.set(routine);
    this.confirmTestSend.set(testSend);
  }

  dismissRunConfirm(): void {
    if (!this.busy()) this.confirmRunRoutine.set(null);
  }

  confirmRun(): void {
    const routine = this.confirmRunRoutine();
    if (!routine || this.busy()) return;
    const requestId =
      typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
        ? crypto.randomUUID()
        : '00000000-0000-4000-8000-000000000001';
    this.busy.set(true);
    this.failure.set(null);
    this.api
      .run(routine.id, requestId, this.confirmTestSend())
      .pipe(
        takeUntilDestroyed(this.destroy),
        finalize(() => this.busy.set(false))
      )
      .subscribe({
        next: () => {
          this.confirmRunRoutine.set(null);
          this.feedback.set(
            this.i18n.t(
              this.confirmTestSend() ? 'reportSchedules.testQueued' : 'reportSchedules.runQueued'
            )
          );
          this.loadRoutines();
        },
        error: (err: ApiFailure) => {
          this.confirmRunRoutine.set(null);
          this.failure.set(err);
        }
      });
  }

  openHistory(routine: ReportScheduleRoutine): void {
    this.historyRoutine.set(routine);
    this.historyPage.set(1);
    this.loadHistory();
  }

  closeHistory(): void {
    this.historyRoutine.set(null);
    this.historyData.set(null);
  }

  changeHistoryPage(nextPage: number): void {
    this.historyPage.set(nextPage);
    this.loadHistory();
  }

  loadHistory(): void {
    const routine = this.historyRoutine();
    if (!routine) return;
    this.historyLoading.set(true);
    this.api
      .occurrences(routine.id, this.historyPage(), 25)
      .pipe(
        takeUntilDestroyed(this.destroy),
        finalize(() => this.historyLoading.set(false))
      )
      .subscribe({
        next: (data) => this.historyData.set(data),
        error: (err: ApiFailure) => this.failure.set(err)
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

  weekdayLabel(day: number): string {
    return this.i18n.t(WEEKDAY_KEYS[day]);
  }

  reportLabel(type: ReportScheduleType): string {
    return this.i18n.t(
      type === 'workorder_consolidated' ? 'reports.type.workorder' : 'reports.type.oqc'
    );
  }

  formatDateTime(value: string | null): string {
    if (!value) return this.i18n.t('common.notAvailable');
    return this.i18n.formatDate(value, { dateStyle: 'short', timeStyle: 'short' });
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
