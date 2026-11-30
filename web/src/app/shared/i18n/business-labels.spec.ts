import { TestBed } from '@angular/core/testing';

import {
  API_ERROR_CODE_KEYS,
  BUSINESS_RULE_KEYS,
  DIVERGENCE_CODE_KEYS,
  PERMISSION_LABEL_KEYS,
  PRIORITY_ORDER,
  PROCESSING_STATUS_KEYS,
  ROLE_LABEL_KEYS,
  apiErrorLabelKey,
  businessRuleLabel,
  classificationStateLabel,
  dataQualityLabel,
  divergenceCodeLabel,
  freeTextDisplay,
  permissionDisplayLabel,
  priorityLabel,
  processingStatusLabel,
  reportBucketDisplay,
  roleDisplayLabel,
  sortPriorityEntries,
  sourceDisplayLabel
} from './business-labels';
import { I18nService } from './i18n.service';

describe('Issue 203 shared business labels, pluralization, and Intl dates', () => {
  let i18n: I18nService;

  beforeEach(() => {
    TestBed.configureTestingModule({});
    i18n = TestBed.inject(I18nService);
    i18n.configure('pt-BR', 'America/Manaus');
  });

  it('translates all known priorities and orders by fixed severity, never alphabetically', () => {
    expect(PRIORITY_ORDER).toEqual(['critical', 'high', 'normal', 'low', 'not_informed']);
    const unordered = {
      low: 4,
      not_informed: 1,
      normal: 7,
      critical: 2,
      high: 5
    };
    expect(sortPriorityEntries(unordered).map(([key]) => key)).toEqual([
      'critical',
      'high',
      'normal',
      'low',
      'not_informed'
    ]);

    expect(priorityLabel(i18n, 'critical')).toBe('Crítica');
    expect(priorityLabel(i18n, 'high')).toBe('Alta');
    expect(priorityLabel(i18n, 'normal')).toBe('Normal');
    expect(priorityLabel(i18n, 'low')).toBe('Baixa');
    expect(priorityLabel(i18n, 'not_informed')).toBe('Não informada');
    expect(priorityLabel(i18n, null)).toBe('Não informada');
    expect(priorityLabel(i18n, 'custom_unknown_code')).toBe('Tipo não reconhecido');

    i18n.configure('en-US', 'UTC');
    expect(priorityLabel(i18n, 'critical')).toBe('Critical');
    expect(priorityLabel(i18n, 'not_informed')).toBe('Not informed');
    expect(priorityLabel(i18n, 'custom_unknown_code')).toBe('Unrecognized type');
  });

  it('translates processing statuses, data quality, and business rules without leaking raw codes', () => {
    for (const code of Object.keys(PROCESSING_STATUS_KEYS)) {
      const label = processingStatusLabel(i18n, code);
      expect(label).not.toBe(code);
      expect(label.length).toBeGreaterThan(0);
    }
    expect(processingStatusLabel(i18n, 'consolidated')).toBe('Processamento consolidado');
    expect(processingStatusLabel(i18n, 'duplicate')).toBe('Arquivo já processado');
    expect(processingStatusLabel(i18n, 'unknown_status_xyz')).toBe('Tipo não reconhecido');
    expect(processingStatusLabel(i18n, '')).toBe('Não informado');

    for (const code of Object.keys(BUSINESS_RULE_KEYS)) {
      const label = businessRuleLabel(i18n, code);
      expect(label).not.toBe(code);
      expect(label.length).toBeGreaterThan(0);
    }
    expect(businessRuleLabel(i18n, 'oqc_hold')).toBe('Retenção OQC ativa');
    expect(businessRuleLabel(i18n, 'unknown_rule_999')).toBe('Tipo não reconhecido');
    expect(dataQualityLabel(i18n, 'partial')).toBe('Dados parciais');
    expect(dataQualityLabel(i18n, 'mystery')).toBe('Tipo não reconhecido');

    expect(classificationStateLabel(i18n, 'active')).toBe('Ativa');
    expect(classificationStateLabel(i18n, 'closed')).toBe('Encerrada');
    expect(classificationStateLabel(i18n, 'unknown_state')).toBe('Tipo não reconhecido');
    expect(classificationStateLabel(i18n, null)).toBe('Não informado');
    expect(processingStatusLabel(i18n, 'closed')).toBe('Encerrada');

    i18n.configure('en-US', 'UTC');
    expect(classificationStateLabel(i18n, 'active')).toBe('Active');
    expect(classificationStateLabel(i18n, 'closed')).toBe('Closed');
    expect(classificationStateLabel(i18n, 'unknown_state')).toBe('Unrecognized type');
    i18n.configure('pt-BR', 'America/Manaus');
  });

  it('ignores inherited Object.prototype keys such as constructor and toString across all label catalogs', () => {
    for (const protoKey of ['constructor', 'toString', 'valueOf', 'hasOwnProperty', '__proto__']) {
      expect(roleDisplayLabel(i18n, protoKey)).toBe(protoKey);
      expect(permissionDisplayLabel(i18n, protoKey)).toBe('Tipo não reconhecido');
      expect(permissionDisplayLabel(i18n, protoKey, 'Descrição customizada')).toBe('Descrição customizada');
      expect(priorityLabel(i18n, protoKey)).toBe('Tipo não reconhecido');
      expect(processingStatusLabel(i18n, protoKey)).toBe('Tipo não reconhecido');
      expect(classificationStateLabel(i18n, protoKey)).toBe('Tipo não reconhecido');
      expect(dataQualityLabel(i18n, protoKey)).toBe('Tipo não reconhecido');
      expect(businessRuleLabel(i18n, protoKey)).toBe('Tipo não reconhecido');
      expect(divergenceCodeLabel(i18n, protoKey)).toBe('Tipo não reconhecido');
      expect(apiErrorLabelKey(protoKey)).toBeNull();
    }
  });

  it('preserves free-text fields verbatim without content-based translation or trimming', () => {
    const samples = [
      'Administracao pendente de confirmacao no lote 42',
      'oqc_pending',
      'ship_block',
      '  oqc_pending  ',
      '  observacao com espacos  ',
      'open',
      'failed',
      'rework',
      'Rework',
      'aging',
      'pending',
      'not_informed'
    ];
    for (const sample of samples) {
      expect(freeTextDisplay(i18n, sample)).toBe(sample);
    }
    expect(freeTextDisplay(i18n, '')).toBe('Não informado');
    expect(freeTextDisplay(i18n, '   ')).toBe('Não informado');
    expect(freeTextDisplay(i18n, null)).toBe('Não informado');

    // Report grouping buckets translate only the backend NULL sentinel "not_informed"
    expect(reportBucketDisplay(i18n, 'not_informed')).toBe('Não informado');
    expect(reportBucketDisplay(i18n, 'oqc_pending')).toBe('oqc_pending');
    expect(reportBucketDisplay(i18n, 'ship_block')).toBe('ship_block');
    expect(reportBucketDisplay(i18n, '  motivo livre  ')).toBe('  motivo livre  ');

    const customPermissionDescription = 'Operacao customizada sem acento do cliente';
    expect(permissionDisplayLabel(i18n, 'custom.client.action', customPermissionDescription)).toBe(
      customPermissionDescription
    );
    expect(roleDisplayLabel(i18n, 'papel_customizado', 'Papel customizado sem acento')).toBe(
      'Papel customizado sem acento'
    );
  });

  it('translates validation and divergence codes via dedicated catalog with safe unknown fallback', () => {
    for (const code of Object.keys(DIVERGENCE_CODE_KEYS)) {
      const label = divergenceCodeLabel(i18n, code);
      expect(label).not.toBe(code);
      expect(label.length).toBeGreaterThan(0);
    }
    expect(divergenceCodeLabel(i18n, 'invalid_header')).toBe('Cabeçalho vazio ou inválido.');
    expect(divergenceCodeLabel(i18n, 'missing_column')).toBe('Coluna ou aba obrigatória ausente no contrato recebido.');
    expect(divergenceCodeLabel(i18n, 'invalid_value')).toBe('Valor inválido no campo indicado.');
    expect(divergenceCodeLabel(i18n, 'unknown_divergence_999')).toBe('Tipo não reconhecido');
    expect(divergenceCodeLabel(i18n, '')).toBe('Não informado');

    i18n.configure('en-US', 'UTC');
    expect(divergenceCodeLabel(i18n, 'invalid_header')).toBe('Empty or invalid header.');
    expect(divergenceCodeLabel(i18n, 'missing_column')).toBe('Required column or worksheet missing from the received contract.');
    expect(divergenceCodeLabel(i18n, 'invalid_value')).toBe('Invalid value in the indicated field.');
    expect(divergenceCodeLabel(i18n, 'unknown_divergence_999')).toBe('Unrecognized type');
  });

  it('translates all reserved permissions, system roles, neutral sources, and API error codes', () => {
    for (const key of Object.keys(PERMISSION_LABEL_KEYS)) {
      expect(permissionDisplayLabel(i18n, key)).not.toBe(key);
    }
    for (const key of Object.keys(ROLE_LABEL_KEYS)) {
      expect(roleDisplayLabel(i18n, key)).not.toBe(key);
    }
    for (const code of Object.keys(API_ERROR_CODE_KEYS)) {
      expect(apiErrorLabelKey(code)).not.toBeNull();
    }
    expect(apiErrorLabelKey('unmapped_error_code')).toBeNull();

    expect(sourceDisplayLabel(i18n, 'N-FP', true)).toBe('Fonte N-FP');
    expect(sourceDisplayLabel(i18n, '', true)).toBe('Fonte não informada');
    i18n.configure('en-US', 'UTC');
    expect(sourceDisplayLabel(i18n, 'N-FP', true)).toBe('Source N-FP');
    expect(permissionDisplayLabel(i18n, 'access.admin')).toBe('Manage identity and access');
    expect(roleDisplayLabel(i18n, 'admin')).toBe('Administrator');
  });

  it('pluralizes 0, 1, and 2 correctly in pt-BR, en-US, and es-ES and exposes es-ES partial coverage', () => {
    expect(i18n.localeCoverage('pt-BR')).toBe('complete');
    expect(i18n.localeCoverage('en-US')).toBe('complete');
    expect(i18n.localeCoverage('es-ES')).toBe('partial');

    expect(i18n.plural(0, { zero: 'queries.total.zero', one: 'queries.total.one', other: 'queries.total.other' })).toBe('Nenhum resultado');
    expect(i18n.plural(1, { zero: 'queries.total.zero', one: 'queries.total.one', other: 'queries.total.other' })).toBe('1 resultado');
    expect(i18n.plural(2, { zero: 'queries.total.zero', one: 'queries.total.one', other: 'queries.total.other' })).toBe('2 resultados');

    expect(i18n.plural(0, { zero: 'notifications.unreadSummary.zero', one: 'notifications.unreadSummary.one', other: 'notifications.unreadSummary.other' })).toBe('Nenhuma notificação não lida');
    expect(i18n.plural(1, { zero: 'notifications.unreadSummary.zero', one: 'notifications.unreadSummary.one', other: 'notifications.unreadSummary.other' })).toBe('1 notificação não lida');
    expect(i18n.plural(2, { zero: 'notifications.unreadSummary.zero', one: 'notifications.unreadSummary.one', other: 'notifications.unreadSummary.other' })).toBe('2 notificações não lidas');

    i18n.configure('en-US', 'UTC');
    expect(i18n.plural(0, { zero: 'queries.total.zero', one: 'queries.total.one', other: 'queries.total.other' })).toBe('No results');
    expect(i18n.plural(1, { zero: 'queries.total.zero', one: 'queries.total.one', other: 'queries.total.other' })).toBe('1 result');
    expect(i18n.plural(2, { zero: 'queries.total.zero', one: 'queries.total.one', other: 'queries.total.other' })).toBe('2 results');

    i18n.configure('es-ES', 'America/Manaus');
    expect(i18n.plural(0, { zero: 'feedback.total.zero', one: 'feedback.total.one', other: 'feedback.total.other' })).toBe('Ningún registro');
    expect(i18n.plural(1, { zero: 'feedback.total.zero', one: 'feedback.total.one', other: 'feedback.total.other' })).toBe('1 registro');
    expect(i18n.plural(2, { zero: 'feedback.total.zero', one: 'feedback.total.one', other: 'feedback.total.other' })).toBe('2 registros');
  });

  it('formats shared table and detail dates consistently across America/Manaus and UTC after profile change', () => {
    const instant = '2026-11-29T18:30:45Z';
    expect(i18n.toIsoDateTime(instant)).toBe('2026-11-29T18:30:45Z');

    i18n.configure('pt-BR', 'America/Manaus');
    const manausTable = i18n.formatTableDateTime(instant);
    const manausDetail = i18n.formatDetailDateTime(instant);
    expect(manausTable).toContain('29/11/2026');
    expect(manausTable).toContain('14:30');
    expect(manausTable).not.toContain(':45');
    expect(manausDetail).toContain('29/11/2026');
    expect(manausDetail).toContain('14:30:45');

    i18n.configure('en-US', 'UTC');
    const utcTable = i18n.formatTableDateTime(instant);
    const utcDetail = i18n.formatDetailDateTime(instant);
    expect(utcTable).toContain('11/29/2026');
    expect(utcDetail).toContain(':45');
    expect(utcTable).not.toBe(manausTable);
  });
});
