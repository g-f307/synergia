import { IMPORT_ISSUE_KEYS } from '../../domains/imports/import-issue-labels';
import { TranslationKey } from './i18n.models';
import { I18nService } from './i18n.service';

export const PRIORITY_ORDER = ['critical', 'high', 'normal', 'low', 'not_informed'] as const;
export type BusinessPriority = typeof PRIORITY_ORDER[number];

export const PRIORITY_LABEL_KEYS: Record<BusinessPriority, TranslationKey> = {
  critical: 'pending.priority.critical',
  high: 'pending.priority.high',
  normal: 'pending.priority.normal',
  low: 'pending.priority.low',
  not_informed: 'pending.priority.notInformed'
};

export const PROCESSING_STATUS_KEYS: Record<string, TranslationKey> = {
  pending: 'business.processing.pending',
  validated: 'business.processing.validated',
  consolidated: 'business.processing.consolidated',
  failed: 'business.processing.failed',
  approved: 'business.processing.approved',
  partially_approved: 'business.processing.partiallyApproved',
  rejected: 'business.processing.rejected',
  not_applicable: 'business.processing.notApplicable',
  complete: 'business.processing.complete',
  partial: 'business.processing.partial',
  missing: 'business.processing.missing',
  open: 'pending.status.open',
  resolved: 'pending.status.resolved',
  cancelled: 'pending.status.cancelled',
  active: 'executions.outcome.active',
  closed: 'business.classificationState.closed',
  completed: 'executions.status.completed',
  completed_with_errors: 'executions.status.completed_with_errors',
  duplicate: 'executions.status.duplicate',
  skipped_duplicate: 'executions.outcome.skipped_duplicate',
  validation_failed: 'executions.status.validation_failed',
  validating: 'executions.status.validating',
  normalizing: 'executions.status.normalizing',
  consolidating: 'executions.status.consolidating',
  applying_rules: 'executions.status.applying_rules',
  reprocessing: 'executions.status.reprocessing'
};

export const CLASSIFICATION_STATE_KEYS: Record<string, TranslationKey> = {
  active: 'business.classificationState.active',
  closed: 'business.classificationState.closed'
};

export const DATA_QUALITY_KEYS: Record<string, TranslationKey> = {
  complete: 'business.dataQuality.complete',
  partial: 'business.dataQuality.partial',
  insufficient: 'business.dataQuality.insufficient',
  missing: 'business.dataQuality.missing'
};

export const BUSINESS_RULE_KEYS: Record<string, TranslationKey> = {
  oqc_pass: 'business.rule.oqc_pass',
  oqc_pending: 'business.rule.oqc_pending',
  oqc_hold: 'business.rule.oqc_hold',
  long_term_hold: 'business.rule.long_term_hold',
  rework: 'business.rule.rework',
  ship_block: 'business.rule.ship_block',
  pre_release_pending: 'business.rule.pre_release_pending',
  post_release_hold: 'business.rule.post_release_hold',
  aging: 'business.rule.aging',
  container_impact: 'business.rule.container_impact',
  missing_reason: 'business.rule.missing_reason',
  source_divergence: 'business.rule.source_divergence',
  relationship_divergence: 'business.rule.relationship_divergence',
  conflicting_relationship: 'business.rule.conflicting_relationship',
  ambiguous_relationship: 'business.rule.ambiguous_relationship',
  not_informed: 'common.notInformed'
};

export const PERMISSION_LABEL_KEYS: Record<string, TranslationKey> = {
  'dashboard.read': 'permissions.label.dashboard.read',
  'execution.read': 'permissions.label.execution.read',
  'business.read': 'permissions.label.business.read',
  'pending.read': 'permissions.label.pending.read',
  'import.create': 'permissions.label.import.create',
  'import.read': 'permissions.label.import.read',
  'artifact.read': 'permissions.label.artifact.read',
  'execution.reprocess': 'permissions.label.execution.reprocess',
  'audit.read': 'permissions.label.audit.read',
  'audit.export': 'permissions.label.audit.export',
  'artifact.export': 'permissions.label.artifact.export',
  'report.export': 'permissions.label.report.export',
  'report.generate': 'permissions.label.report.generate',
  'report.read': 'permissions.label.report.read',
  'report.cancel': 'permissions.label.report.cancel',
  'access.admin': 'permissions.label.access.admin',
  'session.revoke.any': 'permissions.label.session.revoke.any',
  'session.revoke.own': 'permissions.label.session.revoke.own',
  'notification.read': 'permissions.label.notification.read',
  'approval.read': 'permissions.label.approval.read',
  'approval.submit': 'permissions.label.approval.submit',
  'approval.assign': 'permissions.label.approval.assign',
  'approval.decide': 'permissions.label.approval.decide',
  'feedback.triage': 'permissions.label.feedback.triage',
  'ai.assistance.read': 'permissions.label.ai.assistance.read',
  'ai.assistance.generate': 'permissions.label.ai.assistance.generate'
};

export const ROLE_LABEL_KEYS: Record<string, TranslationKey> = {
  admin: 'roles.label.admin',
  gestor: 'roles.label.gestor',
  analista: 'roles.label.analista',
  operador: 'roles.label.operador',
  consulta: 'roles.label.consulta'
};

export const API_ERROR_CODE_KEYS: Record<string, TranslationKey> = {
  access_denied: 'error.code.accessDenied',
  invalid_access_token: 'error.code.invalidSession',
  invalid_refresh_token: 'error.code.invalidSession',
  session_not_found: 'error.code.invalidSession',
  origin_not_allowed: 'error.code.originNotAllowed',
  resource_not_found: 'error.code.resourceNotFound',
  access_resource_not_found: 'error.code.resourceNotFound',
  access_version_conflict: 'error.code.versionConflict',
  last_active_admin: 'error.code.lastActiveAdmin',
  email_verification_read_only: 'error.code.emailVerificationReadOnly',
  duplicate_file: 'error.code.duplicateFile',
  invalid_period: 'error.code.invalidPeriod',
  ambiguous_workorder: 'error.code.ambiguousWorkorder',
  audit_size_limit: 'error.code.auditSizeLimit',
  ai_assistance_timeout: 'error.code.aiAssistanceTimeout'
};

function normalizedCode(value: string | null | undefined): string {
  return (value ?? '').trim().toLowerCase();
}

function ownValue<T>(record: Record<string, T>, key: string): T | undefined {
  return Object.prototype.hasOwnProperty.call(record, key) ? record[key] : undefined;
}

export function priorityLabelKey(value: string | null | undefined): TranslationKey {
  const code = normalizedCode(value);
  if (!code) return 'pending.priority.notInformed';
  return ownValue(PRIORITY_LABEL_KEYS, code) ?? 'common.unknownType';
}

export function priorityLabel(i18n: I18nService, value: string | null | undefined): string {
  return i18n.t(priorityLabelKey(value));
}

export function priorityRank(value: string): number {
  const index = PRIORITY_ORDER.indexOf(normalizedCode(value) as BusinessPriority);
  return index >= 0 ? index : PRIORITY_ORDER.length;
}

export function sortPriorityEntries<T>(record: Record<string, T> | undefined): Array<[string, T]> {
  return Object.entries(record ?? {}).sort(([left], [right]) => {
    const rankDiff = priorityRank(left) - priorityRank(right);
    return rankDiff !== 0 ? rankDiff : left.localeCompare(right);
  });
}

export function processingStatusLabelKey(value: string | null | undefined): TranslationKey {
  const code = normalizedCode(value);
  if (!code) return 'common.notInformed';
  return ownValue(PROCESSING_STATUS_KEYS, code) ?? 'common.unknownType';
}

export function processingStatusLabel(i18n: I18nService, value: string | null | undefined): string {
  return i18n.t(processingStatusLabelKey(value));
}

export function classificationStateLabelKey(value: string | null | undefined): TranslationKey {
  const code = normalizedCode(value);
  if (!code) return 'common.notInformed';
  return ownValue(CLASSIFICATION_STATE_KEYS, code) ?? 'common.unknownType';
}

export function classificationStateLabel(i18n: I18nService, value: string | null | undefined): string {
  return i18n.t(classificationStateLabelKey(value));
}

export function dataQualityLabel(i18n: I18nService, value: string | null | undefined): string {
  const code = normalizedCode(value);
  if (!code) return i18n.t('common.notInformed');
  return i18n.t(ownValue(DATA_QUALITY_KEYS, code) ?? 'common.unknownType');
}

export function businessRuleLabelKey(value: string | null | undefined): TranslationKey {
  const code = normalizedCode(value);
  if (!code) return 'common.notInformed';
  return ownValue(BUSINESS_RULE_KEYS, code) ?? 'common.unknownType';
}

export function businessRuleLabel(i18n: I18nService, value: string | null | undefined): string {
  return i18n.t(businessRuleLabelKey(value));
}

export const DIVERGENCE_CODE_KEYS: Record<string, TranslationKey> = {
  ...IMPORT_ISSUE_KEYS,
  invalid_value: 'imports.issueReason.invalid_value',
  source_divergence: 'business.rule.source_divergence',
  relationship_divergence: 'business.rule.relationship_divergence',
  conflicting_relationship: 'business.rule.conflicting_relationship',
  ambiguous_relationship: 'business.rule.ambiguous_relationship'
};

export function divergenceCodeLabelKey(value: string | null | undefined): TranslationKey {
  const code = normalizedCode(value);
  if (!code) return 'common.notInformed';
  return ownValue(DIVERGENCE_CODE_KEYS, code) ?? 'common.unknownType';
}

export function divergenceCodeLabel(i18n: I18nService, value: string | null | undefined): string {
  return i18n.t(divergenceCodeLabelKey(value));
}

/**
 * Preserves arbitrary free-text fields verbatim (including whitespace and text
 * that happens to match technical codes such as "oqc_pending" or "ship_block").
 * Only null, undefined, or whitespace-only values fall back to emptyKey.
 */
export function freeTextDisplay(
  i18n: I18nService,
  value: string | null | undefined,
  emptyKey: TranslationKey = 'common.notInformed'
): string {
  if (value == null || value.trim().length === 0) return i18n.t(emptyKey);
  return value;
}

/**
 * Formats report grouping keys (`by_reason`, `by_organization`) where the
 * backend substitutes SQL NULL with the sentinel "not_informed". Any other
 * value is preserved verbatim without content-based translation or trimming.
 */
export function reportBucketDisplay(i18n: I18nService, bucketKey: string): string {
  if (bucketKey === 'not_informed') return i18n.t('common.notInformed');
  return freeTextDisplay(i18n, bucketKey);
}

export function sourceDisplayLabel(
  i18n: I18nService,
  value: string | null | undefined,
  includePrefix = false
): string {
  const trimmed = (value ?? '').trim();
  if (!trimmed) return i18n.t('executions.scope.noSource');
  return includePrefix ? i18n.t('common.sourceWithCode', { code: trimmed }) : trimmed;
}

export function permissionDisplayLabel(
  i18n: I18nService,
  permissionKey: string | null | undefined,
  fallbackDescription?: string | null
): string {
  const code = normalizedCode(permissionKey);
  if (!code) return i18n.t('common.notInformed');
  const key = ownValue(PERMISSION_LABEL_KEYS, code);
  if (key) return i18n.t(key);
  const description = fallbackDescription?.trim();
  return description || i18n.t('common.unknownType');
}

export function roleDisplayLabel(
  i18n: I18nService,
  roleKey: string | null | undefined,
  fallbackName?: string | null
): string {
  const code = normalizedCode(roleKey);
  if (!code) return i18n.t('common.notInformed');
  const key = ownValue(ROLE_LABEL_KEYS, code);
  if (key) return i18n.t(key);
  return fallbackName?.trim() || (roleKey ?? '').trim() || i18n.t('common.unknownType');
}

export function apiErrorLabelKey(code: string | null | undefined): TranslationKey | null {
  const normalized = normalizedCode(code);
  return normalized ? (ownValue(API_ERROR_CODE_KEYS, normalized) ?? null) : null;
}
