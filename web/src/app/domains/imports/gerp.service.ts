import { HttpClient, HttpParams } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';

import { environment } from '../../../environments/environment';
import { OrganizationOption } from './import.models';

export type GerpRunState =
  | 'queued'
  | 'collecting'
  | 'publishing'
  | 'completed'
  | 'failed'
  | 'cancelled';

export interface GerpRunSummary {
  id: string;
  organization_id: string;
  trigger_type: 'scheduled' | 'manual';
  scheduled_day: string;
  from_date: string;
  to_date: string;
  responsibilities: string[];
  state: GerpRunState;
  stage: string;
  progress_percent: number;
  current_organization: string | null;
  completed_organizations: number;
  total_organizations: number;
  attempts: number;
  error_code: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  updated_at: string;
  result_status: 'com_holds' | 'sem_holds' | null;
  total_records: number | null;
}

export interface GerpSyncStatus {
  organization_id: string;
  enabled: boolean;
  timezone: string;
  daily_time: string;
  lookback_days: number;
  responsibilities: string[];
  next_run_at: string | null;
  updated_at: string | null;
  can_manage: boolean;
  can_read_holds: boolean;
  active_run: GerpRunSummary | null;
  latest_run: GerpRunSummary | null;
  recent_runs: GerpRunSummary[];
}

export interface GerpHoldRecord {
  organizacao: string;
  dados: Record<string, string>;
}

export interface GerpOrganizationSummary {
  organizacao: string;
  total_registros: number;
  sha256_tsv: string;
  hold_conferido: string | null;
}

export interface GerpWipCheckDocument {
  schema_version: string;
  status: 'com_holds' | 'sem_holds';
  filtros: {
    receipt_date_inicio: string;
    receipt_date_fim: string;
    outgoing_status: string;
  };
  organizacoes: GerpOrganizationSummary[];
  total_registros: number;
  holds: GerpHoldRecord[];
}

export interface GerpWipCheckResponse extends GerpRunSummary {
  result: GerpWipCheckDocument | null;
  page: number;
  page_size: number;
}

export interface GerpSchedulePayload {
  organization_id: string;
  enabled: boolean;
  timezone: string;
  daily_time: string;
  lookback_days: number;
  responsibilities: string[];
}

@Injectable({ providedIn: 'root' })
export class GerpService {
  private readonly http = inject(HttpClient);
  private readonly base = `${environment.apiUrl}/integrations/gerp`;

  organizations(): Observable<OrganizationOption[]> {
    return this.http.get<OrganizationOption[]>(`${this.base}/organizations`);
  }

  syncStatus(organizationId: string): Observable<GerpSyncStatus> {
    const params = new HttpParams().set('organization_id', organizationId);
    return this.http.get<GerpSyncStatus>(`${this.base}/sync`, { params });
  }

  configureSync(payload: GerpSchedulePayload): Observable<GerpSyncStatus> {
    return this.http.put<GerpSyncStatus>(`${this.base}/sync`, payload);
  }

  runNow(organizationId: string): Observable<GerpSyncStatus> {
    return this.http.post<GerpSyncStatus>(`${this.base}/sync/run`, {
      organization_id: organizationId
    });
  }

  cancelRun(organizationId: string): Observable<GerpSyncStatus> {
    return this.http.post<GerpSyncStatus>(`${this.base}/sync/cancel`, {
      organization_id: organizationId
    });
  }

  wipCheck(
    organizationId: string,
    runId?: string,
    page = 1,
    pageSize = 25
  ): Observable<GerpWipCheckResponse> {
    let params = new HttpParams()
      .set('organization_id', organizationId)
      .set('page', String(page))
      .set('page_size', String(pageSize));
    if (runId) params = params.set('run_id', runId);
    return this.http.get<GerpWipCheckResponse>(`${this.base}/wip-check`, { params });
  }
}
