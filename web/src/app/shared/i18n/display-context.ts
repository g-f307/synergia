import { sourceDisplayLabel } from './business-labels';
import { I18nService } from './i18n.service';

export interface ExecutionDisplayContext {
  source_code?: string | null;
  source_name?: string | null;
  file_name?: string | null;
  file_count?: number | null;
  started_at?: string | null;
}

export interface DuplicateOriginContext {
  execution_id: string;
  started_at?: string | null;
  submitted_by_display_name?: string | null;
  status: string;
  outcome?: string | null;
}

export interface ExecutionContextLike {
  source?: string | null;
  file_count?: number | null;
  started_at?: string | null;
  display_context?: ExecutionDisplayContext | null;
}

export const UUID_SEGMENT_PATTERN =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function isUuidSegment(value: string | null | undefined): boolean {
  return !!value && UUID_SEGMENT_PATTERN.test(value.trim());
}

export function executionFileLabel(
  i18n: I18nService,
  context: ExecutionDisplayContext | null | undefined,
  fallbackFileCount?: number | null
): string {
  const count = Math.max(Number(context?.file_count ?? fallbackFileCount ?? 0) || 0, 0);
  if (count > 1) {
    return i18n.plural(count, {
      one: 'displayContext.filesCount.one',
      other: 'displayContext.filesCount.other'
    });
  }
  const safeName = context?.file_name?.trim();
  if (count === 1 && safeName) return safeName;
  return i18n.t('displayContext.fileUnavailable');
}

export function executionContextSummary(
  i18n: I18nService,
  sourceItem: ExecutionContextLike | null | undefined,
  includeDate = true
): string {
  const ctx = sourceItem?.display_context;
  const source = sourceDisplayLabel(
    i18n,
    ctx?.source_name ?? ctx?.source_code ?? sourceItem?.source,
    true
  );
  const files = executionFileLabel(i18n, ctx, sourceItem?.file_count);
  const startedAt = ctx?.started_at ?? sourceItem?.started_at;
  const parts = [source, files];
  if (includeDate && startedAt) {
    parts.push(i18n.formatTableDateTime(startedAt));
  }
  return parts.join(' • ');
}

export function actorDisplayName(
  i18n: I18nService,
  displayName: string | null | undefined
): string {
  const trimmed = displayName?.trim();
  return trimmed || i18n.t('displayContext.userUnavailable');
}
