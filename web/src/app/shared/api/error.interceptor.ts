import { HttpErrorResponse, HttpInterceptorFn } from '@angular/common/http';
import { inject } from '@angular/core';
import { catchError, from, mergeMap, of, throwError } from 'rxjs';

import { apiErrorLabelKey } from '../i18n/business-labels';
import { I18nService } from '../i18n/i18n.service';
import { ApiErrorKind, ApiFailure } from './api-error';

const kinds: Record<number, ApiErrorKind> = { 401: 'unauthorized', 403: 'forbidden', 404: 'not-found', 409: 'conflict', 422: 'validation', 429: 'rate-limited' };

export const apiErrorInterceptor: HttpInterceptorFn = (request, next) => {
  const i18n = inject(I18nService);
  const failureFor = (error: HttpErrorResponse): ApiFailure => {
    const body = typeof error.error === 'object' && error.error ? error.error : {};
    const status = error.status;
    const rawDetails = typeof body.error?.details === 'object' && body.error.details ? body.error.details : {};
    const details: Record<string, unknown> = Object.fromEntries(
      ['execution_id', 'duplicate_of_execution_id', 'retry_after_seconds']
        .filter((key) => typeof rawDetails[key] === 'string' || typeof rawDetails[key] === 'number')
        .map((key) => [key, rawDetails[key]])
    );
    if (typeof rawDetails['duplicate_of'] === 'object' && rawDetails['duplicate_of'] !== null) {
      const origin = rawDetails['duplicate_of'] as Record<string, unknown>;
      if (typeof origin['execution_id'] === 'string' && typeof origin['status'] === 'string') {
        details['duplicate_of'] = {
          execution_id: origin['execution_id'],
          started_at: typeof origin['started_at'] === 'string' ? origin['started_at'] : null,
          submitted_by_display_name: typeof origin['submitted_by_display_name'] === 'string' ? origin['submitted_by_display_name'] : null,
          status: origin['status'],
          outcome: typeof origin['outcome'] === 'string' ? origin['outcome'] : null
        };
      }
    }
    const code = String(body.error?.code ?? body.code ?? 'unexpected_error');
    const mappedMessageKey = apiErrorLabelKey(code);
    const failure: ApiFailure = {
      kind: kinds[status] ?? (status === 0 || status >= 500 ? 'unavailable' : 'internal'),
      status,
      code,
      message: i18n.t(mappedMessageKey ?? (status >= 500 || status === 0 ? 'error.unavailable' : 'error.generic')),
      correlationId: error.headers.get('x-correlation-id') ?? body.correlation_id ?? null,
      fields: Array.isArray(body.error?.fields) ? body.error.fields : [],
      details
    };
    return failure;
  };
  return next(request).pipe(catchError((error: HttpErrorResponse) => {
    // Download requests receive even JSON errors as Blob. Read only bounded JSON
    // errors, retaining the same safe message and structured-details allowlist.
    if (error.error instanceof Blob && error.error.size <= 65536 && /(?:application\/json|\+json)/i.test(error.error.type)) {
      return from(error.error.text()).pipe(
        catchError(() => of('')),
        mergeMap((text) => {
          let body: unknown = {};
          try { body = JSON.parse(text); } catch { /* malformed JSON uses the safe fallback */ }
          return throwError(() => failureFor(new HttpErrorResponse({ error: body, status: error.status, headers: error.headers })));
        })
      );
    }
    return throwError(() => failureFor(error));
  }));
};
