import { HttpClient, HttpParams } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';

import { environment } from '../../../environments/environment';
import { OrganizationOption } from './import.models';

export type GmesCollectionState =
  | 'queued'
  | 'collecting_rpa'
  | 'collecting_api'
  | 'reconciling'
  | 'processing'
  | 'awaiting_authentication'
  | 'incomplete'
  | 'completed'
  | 'completed_with_errors'
  | 'validation_failed'
  | 'cancelled';

export type GmesRpaState = 'pending' | 'done' | 'failed' | 'awaiting_authentication' | 'skipped';
export type GmesApiState = 'pending' | 'done' | 'failed' | 'disabled' | 'skipped';

export interface GmesSourceOrganization {
  organization_id: string;
  organization_name: string;
  applicable: boolean;
  note?: string | null;
}

export interface GmesConfiguration {
  rpa_enabled: boolean;
  api_enabled: boolean;
  available: boolean;
  primary_channel: 'rpa';
  complementary_channel: 'api';
  reason?: string | null;
  organizations: OrganizationOption[];
}

export interface GmesUnit {
  channel: 'rpa' | 'api';
  unit_key: string;
  external_organization: string;
  from_date: string;
  to_date: string;
  state: 'pending' | 'done' | 'failed' | 'awaiting_authentication';
  attempts: number;
  row_count: number | null;
  error_code: string | null;
  duration_ms: number;
}

export interface GmesReconciliationSummary {
  schema_version: string;
  primary_channel: string;
  complementary_channel: string;
  technical_coverage: {
    rpa_available: boolean;
    api_available: boolean;
    hybrid_complete: boolean;
  };
  oqc_coverage: {
    total_rpa_lots: number;
    distinct_rpa_workorders: number;
    decision_breakdown: Record<string, number>;
    rpa_only_workorders: number;
  };
  api_coverage: {
    total_api_workorders: number;
    matched_with_rpa: number;
    api_only_without_oqc_lot: number;
  };
  conflicts: {
    oqc_rslt_masked_by_api: number;
    test_lots_null_in_api: number;
  };
}

export interface GmesCollection {
  id: string;
  organization_id: string;
  executor: string;
  from_date: string;
  to_date: string;
  state: GmesCollectionState;
  rpa_state: GmesRpaState;
  api_state: GmesApiState;
  source_organizations: string[];
  reconciliation_summary: GmesReconciliationSummary | null;
  execution_id: string | null;
  error_code: string | null;
  replay_of: string | null;
  accepted: number;
  rejected: number;
  duplicates: number;
  units_expected: number;
  units_done: number;
  units_failed: number;
  units: GmesUnit[];
  created_at: string;
  updated_at: string;
  finished_at: string | null;
}

export interface GmesSyncStatus {
  organization_id: string;
  configured: boolean;
  enabled: boolean;
  can_manage: boolean;
  timezone: string;
  daily_time: string;
  revision: number;
  next_run_at: string | null;
  error_code: string | null;
  window_from: string;
  window_to: string;
  last_collection: GmesCollection | null;
  last_published_collection_id: string | null;
  last_published_execution_id: string | null;
  last_published_at: string | null;
}

export interface GmesProductionFact {
  external_organization: string;
  schedule_group_name: string | null;
  wip_line_code: string | null;
  workorder_id: string | null;
  workorder_number: string;
  model_name: string | null;
  suffix_name: string | null;
  wo_qty: string | null;
  plan_qty: string | null;
  finish_qty: string | null;
  complete_qty: string | null;
  wo_result_qty: string | null;
  oqc_rslt_raw: string | null;
  oqc_ok_qty: string | null;
  oqc_hold_qty: string | null;
  oqc_ng_qty: string | null;
  oqc_rework_qty: string | null;
  wms_transfer_qty: string | null;
  erp_transfer_qty: string | null;
  reconciliation_status: 'matched_rpa' | 'api_only_no_oqc_lot' | 'oqc_rslt_masked_conflict';
}

export interface GmesProductionFactPage {
  items: GmesProductionFact[];
  total: number;
  page: number;
  page_size: number;
}

@Injectable({ providedIn: 'root' })
export class GmesService {
  private readonly http = inject(HttpClient);
  private readonly base = `${environment.apiUrl}/integrations/gmes-oqc`;

  configuration() {
    return this.http.get<GmesConfiguration>(`${this.base}/configuration`);
  }
  sourceOrganizations(refresh = false) {
    return this.http.get<GmesSourceOrganization[]>(`${this.base}/source-organizations`, {
      params: refresh ? new HttpParams().set('refresh', 'true') : undefined,
    });
  }
  syncOrganizations() {
    return this.http.get<OrganizationOption[]>(`${this.base}/synchronizations/organizations`);
  }
  syncStatus(id: string) {
    return this.http.get<GmesSyncStatus>(`${this.base}/synchronizations/${encodeURIComponent(id)}`);
  }
  configureSync(id: string, settings: { enabled: boolean; timezone: string; daily_time: string }) {
    return this.http.put<GmesSyncStatus>(`${this.base}/synchronizations/${encodeURIComponent(id)}`, settings);
  }
  runSync(id: string) {
    return this.http.post<GmesCollection>(`${this.base}/synchronizations/${encodeURIComponent(id)}/run`, {});
  }
  triggerRpa(organizationId: string, fromDate?: string, toDate?: string) {
    return this.http.post<GmesCollection>(`${this.base}/rpa/trigger`, {
      organization_id: organizationId,
      ...(fromDate ? { from_date: fromDate } : {}),
      ...(toDate ? { to_date: toDate } : {}),
    });
  }
  listCollections(limit = 25, offset = 0) {
    return this.http.get<GmesCollection[]>(`${this.base}/collections`, {
      params: new HttpParams().set('limit', limit).set('offset', offset),
    });
  }
  getCollection(id: string) {
    return this.http.get<GmesCollection>(`${this.base}/collections/${encodeURIComponent(id)}`);
  }
  productionFacts(id: string, page = 1, pageSize = 50, matchedOnly = true) {
    return this.http.get<GmesProductionFactPage>(
      `${this.base}/collections/${encodeURIComponent(id)}/production-facts`,
      {
        params: new HttpParams()
          .set('page', page)
          .set('page_size', pageSize)
          .set('matched_only', matchedOnly),
      }
    );
  }
  cancel(id: string) {
    return this.http.post<GmesCollection>(`${this.base}/collections/${encodeURIComponent(id)}/cancel`, {});
  }
  resume(id: string) {
    return this.http.post<GmesCollection>(`${this.base}/collections/${encodeURIComponent(id)}/resume`, {});
  }
  replay(id: string, idempotencyKey: string) {
    return this.http.post<GmesCollection>(`${this.base}/collections/${encodeURIComponent(id)}/replay`, {
      idempotency_key: idempotencyKey,
    });
  }
}
