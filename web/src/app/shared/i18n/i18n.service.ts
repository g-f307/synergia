import { Injectable, signal } from '@angular/core';

import enUS from './catalogs/en-US.json';
import esES from './catalogs/es-ES.json';
import ptBR from './catalogs/pt-BR.json';
import { SupportedLocale, TranslationKey, TranslationParameters, isSupportedLocale } from './i18n.models';

const DEFAULT_LOCALE: SupportedLocale = 'pt-BR';
const DEFAULT_TIMEZONE = 'America/Manaus';
const catalogs: Record<SupportedLocale, Record<TranslationKey, string>> = {
  'pt-BR': ptBR,
  'en-US': enUS,
  'es-ES': { ...ptBR, ...esES }
};

export interface PluralTranslationKeys {
  zero?: TranslationKey;
  one: TranslationKey;
  other: TranslationKey;
}

@Injectable({ providedIn: 'root' })
export class I18nService {
  readonly locale = signal<SupportedLocale>(DEFAULT_LOCALE);
  readonly timezone = signal(DEFAULT_TIMEZONE);

  configure(locale: string | null | undefined, timezone?: string | null): void {
    this.locale.set(isSupportedLocale(locale) ? locale : DEFAULT_LOCALE);
    this.timezone.set(timezone?.trim() || DEFAULT_TIMEZONE);
    document.documentElement.lang = this.locale();
  }

  localeCoverage(locale: SupportedLocale = this.locale()): 'complete' | 'partial' {
    return locale === 'es-ES' ? 'partial' : 'complete';
  }

  t(key: TranslationKey, parameters: TranslationParameters = {}): string {
    const template = catalogs[this.locale()][key] ?? catalogs[DEFAULT_LOCALE][key];
    return Object.entries(parameters).reduce(
      (message, [name, value]) => message.replaceAll(`{${name}}`, String(value)),
      template
    );
  }

  plural(count: number, keys: PluralTranslationKeys, parameters: TranslationParameters = {}): string {
    const safeCount = Number.isFinite(count) ? count : 0;
    const key = safeCount === 0 && keys.zero
      ? keys.zero
      : new Intl.PluralRules(this.locale()).select(safeCount) === 'one'
        ? keys.one
        : keys.other;
    return this.t(key, { count: this.formatNumber(safeCount), ...parameters });
  }

  formatDate(value: string | number | Date, options: Intl.DateTimeFormatOptions = {}): string {
    return new Intl.DateTimeFormat(this.locale(), {
      dateStyle: 'medium',
      timeZone: this.timezone(),
      ...options
    }).format(new Date(value));
  }

  formatDateOnly(value: string | number | Date | null | undefined): string {
    const parsed = this.parseDate(value);
    if (!parsed) return this.t('common.notAvailable');
    return new Intl.DateTimeFormat(this.locale(), {
      day: '2-digit',
      month: '2-digit',
      year: 'numeric',
      timeZone: this.timezone()
    }).format(parsed);
  }

  formatTableDateTime(value: string | number | Date | null | undefined): string {
    const parsed = this.parseDate(value);
    if (!parsed) return this.t('common.notAvailable');
    return new Intl.DateTimeFormat(this.locale(), {
      day: '2-digit',
      month: '2-digit',
      year: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
      timeZone: this.timezone()
    }).format(parsed);
  }

  formatDetailDateTime(value: string | number | Date | null | undefined, includeSeconds = true): string {
    const parsed = this.parseDate(value);
    if (!parsed) return this.t('common.notAvailable');
    return new Intl.DateTimeFormat(this.locale(), {
      day: '2-digit',
      month: '2-digit',
      year: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
      ...(includeSeconds ? { second: '2-digit' } : {}),
      timeZone: this.timezone()
    }).format(parsed);
  }

  formatTimeOnly(value: string | number | Date | null | undefined, includeSeconds = true): string {
    const parsed = this.parseDate(value);
    if (!parsed) return this.t('common.notAvailable');
    return new Intl.DateTimeFormat(this.locale(), {
      hour: '2-digit',
      minute: '2-digit',
      ...(includeSeconds ? { second: '2-digit' } : {}),
      timeZone: this.timezone()
    }).format(parsed);
  }

  toIsoDateTime(value: string | number | Date | null | undefined): string | null {
    const parsed = this.parseDate(value);
    return parsed ? parsed.toISOString().replace(/\.000Z$/, 'Z') : null;
  }

  formatNumber(value: number, options: Intl.NumberFormatOptions = {}): string {
    return new Intl.NumberFormat(this.locale(), options).format(value);
  }

  formatQuantity(value: number | null | undefined): string {
    return value == null
      ? this.t('common.notAvailable')
      : this.formatNumber(value, { maximumFractionDigits: 3 });
  }

  private parseDate(value: string | number | Date | null | undefined): Date | null {
    if (value == null || value === '') return null;
    const parsed = value instanceof Date ? value : new Date(value);
    return Number.isNaN(parsed.getTime()) ? null : parsed;
  }
}
