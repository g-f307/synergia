import { TestBed } from '@angular/core/testing';

import { ThemeService } from './theme.service';

describe('ThemeService and shared contrast tokens (#199)', () => {
  afterEach(() => {
    delete document.documentElement.dataset['theme'];
  });

  it('toggles between light and dark themes on the document root', () => {
    document.documentElement.dataset['theme'] = 'light';
    const service = TestBed.inject(ThemeService);
    expect(service.active()).toBe('light');
    expect(document.documentElement.dataset['theme']).toBe('light');

    service.toggle();
    expect(service.active()).toBe('dark');
    expect(document.documentElement.dataset['theme']).toBe('dark');

    service.toggle();
    expect(service.active()).toBe('light');
    expect(document.documentElement.dataset['theme']).toBe('light');
  });
});
