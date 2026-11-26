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
  id: string; organization_id: string; from_date: string; to_date: string; state: NfpState;
  organizations: string[] | null; execution_id: string | null; error_code: string | null;
  replay_of: string | null; accepted: number; rejected: number; duplicates: number;
  units_expected: number; units_done: number; units_empty: number; units_failed: number;
  units: NfpUnit[]; created_at: string; updated_at: string; finished_at: string | null;
}
export interface NfpConfiguration { available: boolean; reason?: string | null; max_days: number; organizations: OrganizationOption[]; }
export interface NfpRequest { organization_id: string; from_date: string; to_date: string; idempotency_key: string; }
export interface NfpBucket { plant: string; target_id: string; demand_id: string | null; workorder_number: string | null; production_line: string | null; day: string; quantity: string | null; origins: { organization: string; position: number; version: string }[]; }
export interface NfpBucketPage { items: NfpBucket[]; total: number; page: number; page_size: number; }

@Injectable({ providedIn: 'root' })
export class NfpService {
  private readonly http = inject(HttpClient);
  private readonly base = `${environment.apiUrl}/integrations/nfp`;
  configuration() { return this.http.get<NfpConfiguration>(`${this.base}/configuration`); }
  create(request: NfpRequest) { return this.http.post<NfpCollection>(`${this.base}/collections`, request); }
  get(id: string) { return this.http.get<NfpCollection>(`${this.base}/collections/${encodeURIComponent(id)}`); }
  list(page = 1) { return this.http.get<NfpCollection[]>(`${this.base}/collections`, { params: new HttpParams().set('page', page) }); }
  resume(id: string) { return this.http.post<NfpCollection>(`${this.base}/collections/${encodeURIComponent(id)}/resume`, {}); }
  replay(id: string, key: string) { return this.http.post<NfpCollection>(`${this.base}/collections/${encodeURIComponent(id)}/replay`, { idempotency_key: key }); }
  buckets(id: string, page = 1) { return this.http.get<NfpBucketPage>(`${this.base}/collections/${encodeURIComponent(id)}/buckets`, { params: new HttpParams().set('page', page).set('page_size', 20) }); }
}
