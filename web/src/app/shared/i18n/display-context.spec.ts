import { TestBed } from '@angular/core/testing';

import { RouteContextService } from '../../core/route-context.service';
import {
  actorDisplayName,
  executionContextSummary,
  executionFileLabel,
  isUuidSegment
} from './display-context';
import { I18nService } from './i18n.service';

describe('Issue 204 display context formatters and RouteContextService', () => {
  let i18n: I18nService;
  let routeContext: RouteContextService;

  beforeEach(() => {
    TestBed.configureTestingModule({});
    i18n = TestBed.inject(I18nService);
    routeContext = TestBed.inject(RouteContextService);
    i18n.configure('pt-BR', 'America/Manaus');
  });

  it('formats single, multiple, and unavailable execution file names without inventing names', () => {
    expect(executionFileLabel(i18n, { file_count: 1, file_name: 'lote_01.csv' })).toBe('lote_01.csv');
    expect(executionFileLabel(i18n, { file_count: 3, file_name: 'first.csv' })).toBe('3 arquivos');
    expect(executionFileLabel(i18n, { file_count: 0, file_name: null })).toBe('Arquivo não disponível');
    expect(executionFileLabel(i18n, { file_count: 1, file_name: null })).toBe('Arquivo não disponível');

    i18n.configure('en-US', 'UTC');
    expect(executionFileLabel(i18n, { file_count: 3, file_name: null })).toBe('3 files');
    expect(executionFileLabel(i18n, { file_count: 0, file_name: null })).toBe('File unavailable');
  });

  it('builds readable Source • file(s) • date/time context with legacy fallback', () => {
    const summary = executionContextSummary(i18n, {
      source: 'N-FP',
      file_count: 1,
      started_at: '2026-11-29T18:30:00Z',
      display_context: {
        source_code: 'N-FP',
        source_name: 'N-FP',
        file_name: 'planilha.xlsx',
        file_count: 1,
        started_at: '2026-11-29T18:30:00Z'
      }
    });
    expect(summary).toContain('Fonte N-FP • planilha.xlsx • ');
    expect(summary).toContain('29/11/2026');

    const legacy = executionContextSummary(
      i18n,
      { source: 'OWM', file_count: 2, started_at: '2026-11-29T18:30:00Z' },
      false
    );
    expect(legacy).toBe('Fonte OWM • 2 arquivos');
  });

  it('formats actor display names with safe unavailable fallback and detects UUID segments', () => {
    expect(actorDisplayName(i18n, 'Ana Operadora')).toBe('Ana Operadora');
    expect(actorDisplayName(i18n, null)).toBe('Usuário não disponível');
    expect(actorDisplayName(i18n, '   ')).toBe('Usuário não disponível');

    i18n.configure('en-US', 'UTC');
    expect(actorDisplayName(i18n, null)).toBe('User unavailable');

    expect(isUuidSegment('12345678-1234-4000-8000-000000000001')).toBeTrue();
    expect(isUuidSegment('WO-001')).toBeFalse();
    expect(isUuidSegment('Ana Operadora')).toBeFalse();

    routeContext.setDetail('Ana Operadora');
    expect(routeContext.detailLabel()).toBe('Ana Operadora');
    routeContext.clear();
    expect(routeContext.detailLabel()).toBeNull();
  });
});
