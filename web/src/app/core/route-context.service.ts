import { Injectable, signal } from '@angular/core';

@Injectable({ providedIn: 'root' })
export class RouteContextService {
  readonly detailLabel = signal<string | null>(null);

  setDetail(label: string | null | undefined): void {
    const trimmed = label?.trim();
    this.detailLabel.set(trimmed || null);
  }

  clear(): void {
    this.detailLabel.set(null);
  }
}
