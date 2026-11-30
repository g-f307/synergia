import { Component, inject, signal } from '@angular/core';
import { NavigationEnd, Router, RouterLink } from '@angular/router';
import { filter } from 'rxjs';

import { RouteContextService } from '../core/route-context.service';
import { isUuidSegment } from '../shared/i18n/display-context';
import { I18nService } from '../shared/i18n/i18n.service';
import { TranslationKey } from '../shared/i18n/i18n.models';

interface Crumb { label: TranslationKey | string; translated: boolean; route?: string; isUuid?: boolean; }

@Component({
  selector: 'syn-breadcrumbs',
  imports: [RouterLink],
  template: `@if (crumbs().length > 1) {<nav [attr.aria-label]="i18n.t('accessibility.breadcrumb')"><ol><li><a routerLink="/profile">{{ i18n.t('navigation.home') }}</a></li>@for (crumb of crumbs(); track crumb.label) {@if (label(crumb); as text) {<li>@if (crumb.route) {<a [routerLink]="crumb.route">{{ text }}</a>} @else {<span aria-current="page">{{ text }}</span>}</li>}}</ol></nav>}`,
  styles: [':host{display:block}ol{display:flex;flex-wrap:wrap;gap:var(--syn-space-2);list-style:none;margin:0;padding:0}li{color:var(--syn-text-secondary);font-size:13px}a{color:inherit;text-decoration:none}a:hover{color: var(--syn-link);text-decoration:underline}li+li::before{color:var(--syn-text-secondary);content:"›";margin-right:var(--syn-space-2)}']
})
export class BreadcrumbsComponent {
  readonly i18n = inject(I18nService);
  private readonly routeContext = inject(RouteContextService);
  private readonly router = inject(Router);
  readonly crumbs = signal<Crumb[]>(this.fromUrl(this.router.url));
  constructor() { this.router.events.pipe(filter((event) => event instanceof NavigationEnd)).subscribe((event) => this.crumbs.set(this.fromUrl(event.urlAfterRedirects))); }
  label(crumb: Crumb): string | null {
    if (crumb.translated) return this.i18n.t(crumb.label as TranslationKey);
    if (crumb.isUuid) return this.routeContext.detailLabel();
    return crumb.label;
  }
  private fromUrl(url: string): Crumb[] {
    if (url.split('?')[0] === '/imports/new') return [];
    const labels: Record<string, TranslationKey> = { profile: 'navigation.profile', admin: 'navigation.admin', dashboard: 'navigation.dashboard', imports: 'navigation.imports', executions: 'navigation.executions', search: 'navigation.search', workorders: 'navigation.workorders', lots: 'navigation.lots', serials: 'navigation.serials', 'pending-items': 'navigation.pending', reports: 'navigation.reports', notifications: 'navigation.notifications', 'notification-templates': 'notificationAdmin.title' };
    const parts = url.split('?')[0].split('/').filter(Boolean);
    return parts.map((part, index) => {
      const translated = part in labels;
      return {
        label: translated ? labels[part] : part,
        translated,
        isUuid: !translated && isUuidSegment(part),
        route: index < parts.length - 1 ? `/${parts.slice(0, index + 1).join('/')}` : undefined
      };
    });
  }
}
