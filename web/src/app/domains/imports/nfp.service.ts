import { HttpClient, HttpParams } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';

import { environment } from '../../../environments/environment';
import { OrganizationOption } from './import.models';

export type NfpState = 'queued' | 'collecting' | 'processing' | 'incomplete' | 'completed' | 'completed_with_errors' | 'validation_failed';
export interface NfpUnit {
  external_organization: string; day: string; state: 'pending' | 'done' | 'failed';
  attempts: number; row_count: number | null; error_code: string | null; plan_version: string | null; duration_ms: number;
}
export interface NfpCollection {
  id: string; organization_id: string; executor?: string | null; from_date: string; to_date: string; state: NfpState;
  organizations: string[] | null; execution_id: string | null; error_code: string | null;
  replay_of: string | null; accepted: number; rejected: number; duplicates: number;
  units_expected: number; units_done: number; units_empty: number; units_failed: number;
  units: NfpUnit[]; created_at: string; updated_at: string; finished_at: string | null;
}
export interface NfpConfiguration { available: boolean; reason?: string | null; max_days: number; organizations: OrganizationOption[]; }
export interface NfpRequest { organization_id: string; from_date: string; to_date: string; idempotency_key: string; }
export interface NfpBucket { plant: string; target_id: string; demand_id: string | null; workorder_number: string | null; production_line: string | null; day: string; quantity: string | null; origins: { organization: string; position: number; version: string }[]; }
export interface NfpBucketPage { items: NfpBucket[]; total: number; page: number; page_size: number; }
export interface NfpSyncStatus {
  organization_id: string; enabled: boolean; timezone: string; daily_time: string;
  can_manage: boolean; from_date: string; to_date: string; expected_days: number;
  covered_days: number; fresh_days: number; coverage: 'complete' | 'partial' | 'stale';
  next_run_at: string | null; error_code: string | null; last_success_at: string | null;
  current_run: { id: string; state: string; from_date: string; to_date: string;
    completed_days: number; failed_days: number; pending_days: number } | null;
  days?: { day: string; refreshed_at: string | null; state: string; collection_id: string | null }[];
}

@Injectable({ providedIn: 'root' })
export class NfpService {
  private readonly http = inject(HttpClient);
  private readonly base = `${environment.apiUrl}/integrations/nfp`;
  sourceOrganizations() { return this.http.get<string[]>(`${this.base}/source-organizations`); }
  syncOrganizations() { return this.http.get<OrganizationOption[]>(`${this.base}/synchronizations/organizations`); }
  syncStatus(id: string) { return this.http.get<NfpSyncStatus>(`${this.base}/synchronizations/${encodeURIComponent(id)}`); }
  configureSync(id: string, settings: {enabled: boolean; timezone: string; daily_time: string}) {
    return this.http.put<NfpSyncStatus>(`${this.base}/synchronizations/${encodeURIComponent(id)}`, settings);
  }
  runSync(id: string) { return this.http.post<NfpSyncStatus>(`${this.base}/synchronizations/${encodeURIComponent(id)}/run`, {}); }
  triggerRpa(organizationId: string, idempotencyKey: string, referenceDate: string) {
    return this.http.post<{ collection_id: string; state: string }>(`${this.base}/rpa/trigger`, {
      organization_id: organizationId,
      idempotency_key: idempotencyKey,
      reference_date: referenceDate,
    });
  }
  configuration() { return this.http.get<NfpConfiguration>(`${this.base}/configuration`); }
  create(request: NfpRequest) { return this.http.post<NfpCollection>(`${this.base}/collections`, request); }
  get(id: string) { return this.http.get<NfpCollection>(`${this.base}/collections/${encodeURIComponent(id)}`); }
  list(page = 1) { return this.http.get<NfpCollection[]>(`${this.base}/collections`, { params: new HttpParams().set('page', page) }); }
  resume(id: string) { return this.http.post<NfpCollection>(`${this.base}/collections/${encodeURIComponent(id)}/resume`, {}); }
  replay(id: string, key: string) { return this.http.post<NfpCollection>(`${this.base}/collections/${encodeURIComponent(id)}/replay`, { idempotency_key: key }); }
  buckets(id: string, page = 1) { return this.http.get<NfpBucketPage>(`${this.base}/collections/${encodeURIComponent(id)}/buckets`, { params: new HttpParams().set('page', page).set('page_size', 20) }); }
}
