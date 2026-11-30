import type { ExecutionAggregate, ExecutionOutcome } from '../../shared/api/execution-contract.models';
import type { ExecutionDisplayContext } from '../../shared/i18n/display-context';
export { EXECUTION_OUTCOMES } from '../../shared/api/execution-contract.models';
export type { ExecutionAggregate, ExecutionOutcome, ExecutionOutcomeCounts } from '../../shared/api/execution-contract.models';
export type { ExecutionDisplayContext } from '../../shared/i18n/display-context';

export interface Pagination { page: number; page_size: number; total: number; pages: number; }
export interface Page<T> { items: T[]; pagination: Pagination; sort: string; }
export interface ExecutionCatalogPage extends Page<ExecutionCatalogItem> { generated_at: string; }
export interface ExecutionCatalogItem { execution_id: string; organization_id: string|null; status: string; outcome: ExecutionOutcome; lifecycle: 'active'|'completed'|'partial'|'failed'; attempt: number; source: string|null; file_types: string[]; file_count: number; rows_read: number; error_count: number; warning_count: number; started_at: string; finished_at: string|null; display_context?: ExecutionDisplayContext|null; }
export interface ExecutionScopeFilters { organizationId?: string; status?: string; lifecycle?: string; outcome?: ExecutionOutcome; source?: string; fileType?: string; dateFrom?: string; dateTo?: string; executionId?: string; }
export interface ExecutionCatalogFilters extends ExecutionScopeFilters { page: number; pageSize: number; sort: 'oldest'|'newest'; }
export interface ExecutionFrame { page: ExecutionCatalogPage; summary: ExecutionAggregate; }
export interface StateEvent { ref_id?: string; from_state: string | null; to_state: string; reason: string; state_version: number; occurred_at: string; }
export interface ExecutionCounts { files: number; files_received: number; files_accepted: number; files_rejected: number; rows_read: number; valid_records: number; rejected_records: number; normalized_records: number; workorders: number; lots: number; serials: number; classifications: number; pending_items: number; errors: number; warnings: number; }
export interface Execution { execution_id: string; status: string; outcome: ExecutionOutcome; lifecycle: 'active'|'completed'|'partial'|'failed'|null; attempt: number; source: string|null; reprocessed_from_execution_id: string|null; started_at: string; finished_at: string|null; failure_reason: string|null; pipeline_version: string; rule_catalog_version: string; state_version: number; state_history: StateEvent[]; counts: ExecutionCounts; display_context?: ExecutionDisplayContext|null; }
export interface Divergence { id: number; ref_id?: string; source: string; severity: string; code: string; scope: string; workorder_number: string|null; reason: string; occurred_at: string; }
export interface Classification { classification_id: string; ref_id?: string; workorder_number: string; lot_number: string|null; serial_number: string|null; rule_id: string; state: string; justification: string; data_quality: string; priority: string; classified_at: string; }
export interface PendingItem { id: number; ref_id?: string; workorder_number: string; lot_number: string|null; serial_number: string|null; category: string; reason: string|null; status: string; priority: string|null; responsible_area: string|null; created_at: string; }
export interface Evidence { evidence_id: number; ref_id?: string; safe_name: string; media_type: string|null; size_bytes: number|null; sha256: string; available: boolean; }
export interface ReprocessResult { execution_id: string; status: string; attempt: number; reprocessed_from_execution_id: string; previous_execution_id: string; idempotent_replay: boolean; }
export type ExecutionTab = 'summary'|'history'|'divergences'|'classifications'|'pending'|'evidences';
