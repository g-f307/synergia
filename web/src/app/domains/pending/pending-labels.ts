import { PRIORITY_LABEL_KEYS, PRIORITY_ORDER } from '../../shared/i18n/business-labels';
import { TranslationKey } from '../../shared/i18n/i18n.models';

export { PRIORITY_ORDER };

export const PENDING_PRIORITY_KEYS: Record<string, TranslationKey> = {
  ...PRIORITY_LABEL_KEYS
};

export const PENDING_STATUS_KEYS: Record<string, TranslationKey> = {
  open: 'pending.status.open',
  resolved: 'pending.status.resolved',
  cancelled: 'pending.status.cancelled'
};
