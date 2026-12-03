import { HttpClient, HttpParams, HttpResponse } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';

import { environment } from '../../../environments/environment';
import { OrganizationOption } from '../imports/import.models';

export type ReportScheduleType = 'workorder_consolidated' | 'oqc_summary';
export type ReportScheduleFormat = 'csv' | 'json';
export type ReportScheduleFrequency = 'daily' | 'weekly';
export type ReportEmptyPolicy = 'skip' | 'send_empty';
export type ReportIncompletePolicy = 'block' | 'send_with_warning';

export interface ReportScheduleSelection {
  report_type: ReportScheduleType;
  filters: Record<string, unknown>;
}

export interface ReportScheduleDefinition {
  schema_version?: string;
  name: string;
  organization_id: string;
  enabled: boolean;
  timezone: string;
  daily_time: string;
  frequency: ReportScheduleFrequency;
  weekdays: number[];
  lookback_days: number;
  stale_after_hours: number;
  reports: ReportScheduleSelection[];
  export_format: ReportScheduleFormat;
  to: string[];
  cc: string[];
  empty_policy: ReportEmptyPolicy;
  incomplete_policy: ReportIncompletePolicy;
}

export interface ReportScheduleUpsertPayload extends Omit<ReportScheduleDefinition, 'schema_version'> {
  expected_revision?: number | null;
}

export interface ReportScheduleAttachment {
  report_version_id: string;
  report_type: ReportScheduleType;
  filename: string;
  media_type: string;
  size_bytes: number;
  sha256: string;
}

export interface ReportScheduleOccurrence {
  id: string;
  routine_id?: string;
  organization_id?: string;
  revision: number;
  trigger_type: 'manual' | 'scheduled';
  scheduled_at: string;
  period_start: string;
  period_end: string;
  state: string;
  failure_code: string | null;
  delivery_id: string | null;
  created_at?: string;
  updated_at: string;
  is_test?: boolean;
  attachments?: ReportScheduleAttachment[];
}

export interface ReportScheduleRoutine {
  id: string;
  organization_id: string;
  organization_name: string;
  organization_code: string;
  current_revision: number;
  next_run_at: string | null;
  created_at: string;
  updated_at: string;
  definition: ReportScheduleDefinition;
  latest_occurrence: ReportScheduleOccurrence | null;
}

export interface ReportSchedulePage {
  items: ReportScheduleRoutine[];
  total: number;
  page: number;
  page_size: number;
}

export interface ReportScheduleOccurrencePage {
  items: ReportScheduleOccurrence[];
  total: number;
  page: number;
  page_size: number;
}

export interface ReportScheduleOptions {
  organizations: OrganizationOption[];
  report_types: ReportScheduleType[];
  export_formats: ReportScheduleFormat[];
  empty_policies: ReportEmptyPolicy[];
  incomplete_policies: ReportIncompletePolicy[];
}

export interface AuthorizedRecipient {
  normalized_email: string;
  authorized_at: string;
}

export interface PreviewAttachment {
  report_type: ReportScheduleType;
  filename: string;
  media_type: string;
  size_bytes: number;
  sha256: string;
  content_base64: string;
}

export interface ReportSchedulePreview {
  preview_id: string;
  routine_id: string;
  revision: number;
  period_start: string;
  period_end: string;
  reference_at: string;
  subject: string;
  body: string;
  html: string;
  template_version: string;
  warnings: string[];
  to: string[];
  cc: string[];
  export_format: ReportScheduleFormat;
  attachments: PreviewAttachment[];
}

export interface ReportScheduleSaved {
  id: string;
  revision: number;
  organization_id: string;
  next_run_at: string | null;
}

@Injectable({ providedIn: 'root' })
export class ReportScheduleService {
  private readonly http = inject(HttpClient);
  private readonly base = `${environment.apiUrl}/reports/schedules`;

  options(): Observable<ReportScheduleOptions> {
    return this.http.get<ReportScheduleOptions>(`${this.base}/options`);
  }

  recipients(organizationId: string): Observable<AuthorizedRecipient[]> {
    return this.http.get<AuthorizedRecipient[]>(`${this.base}/recipients`, {
      params: new HttpParams().set('organization_id', organizationId)
    });
  }

  authorizeRecipient(organizationId: string, email: string): Observable<AuthorizedRecipient> {
    return this.http.post<AuthorizedRecipient>(`${this.base}/recipients`, {
      organization_id: organizationId,
      email
    });
  }

  revokeRecipient(organizationId: string, email: string): Observable<{ normalized_email: string; disabled_at: string }> {
    return this.http.post<{ normalized_email: string; disabled_at: string }>(`${this.base}/recipients/revoke`, {
      organization_id: organizationId,
      email
    });
  }

  list(organizationId = '', page = 1, pageSize = 25): Observable<ReportSchedulePage> {
    let params = new HttpParams().set('page', page).set('page_size', pageSize);
    if (organizationId) params = params.set('organization_id', organizationId);
    return this.http.get<ReportSchedulePage>(this.base, { params });
  }

  create(payload: ReportScheduleUpsertPayload): Observable<ReportScheduleSaved> {
    return this.http.post<ReportScheduleSaved>(this.base, payload);
  }

  update(routineId: string, payload: ReportScheduleUpsertPayload): Observable<ReportScheduleSaved> {
    return this.http.put<ReportScheduleSaved>(`${this.base}/${encodeURIComponent(routineId)}`, payload);
  }

  toggle(routineId: string, enabled: boolean, expectedRevision: number): Observable<ReportScheduleSaved> {
    return this.http.post<ReportScheduleSaved>(`${this.base}/${encodeURIComponent(routineId)}/toggle`, {
      enabled,
      expected_revision: expectedRevision
    });
  }

  preview(routineId: string, referenceAt?: string): Observable<ReportSchedulePreview> {
    return this.http.post<ReportSchedulePreview>(
      `${this.base}/${encodeURIComponent(routineId)}/preview`,
      referenceAt ? { reference_at: referenceAt } : {}
    );
  }

  run(
    routineId: string,
    requestId: string,
    testSend = false,
    referenceAt?: string,
    previewId?: string
  ): Observable<ReportScheduleOccurrence> {
    return this.http.post<ReportScheduleOccurrence>(`${this.base}/${encodeURIComponent(routineId)}/run`, {
      request_id: requestId,
      test_send: testSend,
      ...(referenceAt ? { reference_at: referenceAt } : {}),
      ...(previewId ? { preview_id: previewId } : {})
    });
  }

  occurrences(routineId: string, page = 1, pageSize = 25): Observable<ReportScheduleOccurrencePage> {
    return this.http.get<ReportScheduleOccurrencePage>(
      `${this.base}/${encodeURIComponent(routineId)}/occurrences`,
      { params: new HttpParams().set('page', page).set('page_size', pageSize) }
    );
  }

  downloadAttachment(
    routineId: string,
    occurrenceId: string,
    reportType: ReportScheduleType
  ): Observable<HttpResponse<Blob>> {
    return this.http.get(
      `${this.base}/${encodeURIComponent(routineId)}/occurrences/${encodeURIComponent(occurrenceId)}/attachments/${reportType}`,
      { responseType: 'blob', observe: 'response' }
    );
  }
}
