import { Component, DestroyRef, HostListener, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';

import { RouteContextService } from '../../core/route-context.service';
import { ApiFailure } from '../../shared/api/api-error';
import { permissionDisplayLabel } from '../../shared/i18n/business-labels';
import { I18nService } from '../../shared/i18n/i18n.service';
import { TranslationKey } from '../../shared/i18n/i18n.models';
import { AdminUser, EffectivePermission, EmailVerificationStatus, UserEmail, UserEmailWrite } from './admin.models';
import { AdminService } from './admin.service';
import { adminFailureKey } from './admin-ui';
import { AdminAssociationPanelComponent } from './admin-association-panel.component';

@Component({
  selector: 'syn-admin-user-editor',
  imports: [AdminAssociationPanelComponent, FormsModule, RouterLink],
  templateUrl: './admin-user-editor.component.html',
  styleUrls: ['./admin.component.css', './admin-user-editor.component.css'],
  host: { class: 'admin-route' }
})
export class AdminUserEditorComponent {
  readonly i18n = inject(I18nService);
  private readonly api = inject(AdminService);
  private readonly route = inject(ActivatedRoute);
  private readonly router = inject(Router);
  private readonly routeContext = inject(RouteContextService);
  private readonly destroyRef = inject(DestroyRef);
  readonly id = this.route.snapshot.paramMap.get('userId');
  readonly loading = signal(!!this.id);
  readonly busy = signal(false);
  readonly user = signal<AdminUser | null>(null);
  readonly failure = signal<ApiFailure | null>(null);
  readonly formError = signal<TranslationKey | null>(null);
  readonly effective = signal<EffectivePermission[]>([]);
  readonly effectiveLoading = signal(false);
  readonly effectiveFailure = signal<ApiFailure | null>(null);
  readonly activeSection = signal<'details' | 'associations'>('details');
  readonly lifecycleAction = signal<'block' | 'unblock' | 'deactivate' | 'reactivate' | null>(null);
  readonly lifecycleError = signal<TranslationKey | null>(null);
  displayName = '';
  status: 'pending' | 'active' = 'active';
  emails: UserEmail[] = [{ email: '', is_primary: true, is_verified: false, verification_status: 'unverified' }];
  reason = '';
  lifecycleReason = '';
  private originalEmails = new Map<string, UserEmail>();

  constructor() {
    this.destroyRef.onDestroy(() => this.routeContext.clear());
    if (this.id) this.reload();
  }

  reload(): void {
    if (!this.id) return;
    this.loading.set(true);
    this.failure.set(null);
    this.api.user(this.id).pipe(takeUntilDestroyed(this.destroyRef)).subscribe({
      next: (user) => { this.accept(user); this.loading.set(false); this.loadEffective(); },
      error: (failure: ApiFailure) => { this.failure.set(failure); this.loading.set(false); }
    });
  }

  addEmail(): void {
    if (this.emails.length < 20) this.emails.push({ email: '', is_primary: false, is_verified: false, verification_status: 'unverified' });
  }
  removeEmail(index: number): void {
    if (this.emails.length <= 1) return;
    const wasPrimary = this.emails[index].is_primary;
    this.emails.splice(index, 1);
    if (wasPrimary) this.setPrimary(0);
  }
  setPrimary(index: number): void { this.emails.forEach((item, position) => item.is_primary = position === index); }

  save(event: Event): void {
    event.preventDefault();
    this.formError.set(null); this.failure.set(null);
    if (!this.valid()) return;
    const emails: UserEmailWrite[] = this.emails.map((item) => ({ email: item.email.trim(), is_primary: item.is_primary }));
    this.busy.set(true);
    const request = this.id && this.user()
      ? this.api.updateUser(this.id, { version: this.user()!.version, display_name: this.displayName.trim(), emails, reason: this.reason.trim() })
      : this.api.createUser({ display_name: this.displayName.trim(), status: this.status, emails, reason: this.reason.trim() });
    request.pipe(takeUntilDestroyed(this.destroyRef)).subscribe({
      next: (user) => {
        this.busy.set(false);
        this.reason = '';
        if (this.id) this.accept(user);
        else void this.router.navigate(['/admin/users', user.id]);
      },
      error: (failure: ApiFailure) => { this.busy.set(false); this.failure.set(failure); }
    });
  }

  changeStatus(action: 'block' | 'unblock' | 'deactivate' | 'reactivate'): void {
    if (!this.id || !this.user() || this.busy()) return;
    this.formError.set(null); this.failure.set(null);
    if (this.reason.trim().length < 3) { this.formError.set('adminUi.reasonRequired'); return; }
    this.busy.set(true);
    this.api.changeUserStatus(this.id, action, this.user()!.version, this.reason.trim()).pipe(takeUntilDestroyed(this.destroyRef)).subscribe({
      next: (user) => { this.accept(user); this.reason = ''; this.busy.set(false); this.closeLifecycle(); },
      error: (failure: ApiFailure) => { this.busy.set(false); this.failure.set(failure); }
    });
  }

  openLifecycle(action: 'block' | 'unblock' | 'deactivate' | 'reactivate'): void {
    this.lifecycleAction.set(action);
    this.lifecycleReason = '';
    this.lifecycleError.set(null);
  }
  closeLifecycle(): void {
    if (this.busy()) return;
    this.lifecycleAction.set(null);
    this.lifecycleReason = '';
    this.lifecycleError.set(null);
  }
  submitLifecycle(event: Event): void {
    event.preventDefault();
    const action = this.lifecycleAction();
    if (!action || this.busy()) return;
    if (this.lifecycleReason.trim().length < 3) {
      this.lifecycleError.set('adminUi.reasonRequired');
      return;
    }
    this.reason = this.lifecycleReason.trim();
    this.changeStatus(action);
  }

  @HostListener('document:keydown.escape')
  closeLifecycleOnEscape(): void { this.closeLifecycle(); }

  failureKey(): TranslationKey {
    if (this.failure()?.code === 'email_verification_read_only') return 'adminUi.emailVerificationReadOnly';
    return adminFailureKey(this.failure());
  }
  effectiveFailureKey(): TranslationKey { return adminFailureKey(this.effectiveFailure()); }
  formErrorMessage(): string { return this.i18n.t(this.formError() ?? 'adminUi.error'); }
  verificationStatus(item: UserEmail): EmailVerificationStatus {
    const prior = this.originalEmails.get(item.email.trim().toLowerCase());
    if (!prior) return 'unverified';
    return prior.verification_status ?? (prior.is_verified ? 'legacy_admin_attested' : 'unverified');
  }
  legacyAttestedAt(item: UserEmail): string | null {
    const prior = this.originalEmails.get(item.email.trim().toLowerCase());
    if (!prior || this.verificationStatus(item) !== 'legacy_admin_attested') return null;
    return prior.legacy_attested_at ?? null;
  }
  verificationLabel(status: EmailVerificationStatus): string {
    const keys: Record<EmailVerificationStatus, TranslationKey> = {
      unverified: 'adminUi.emailStatus.unverified',
      legacy_admin_attested: 'adminUi.emailStatus.legacyAdminAttested',
      verified_by_provider: 'adminUi.emailStatus.verifiedByProvider',
    };
    return this.i18n.t(keys[status]);
  }
  statusLabel(status: AdminUser['status']): string {
    const keys = { pending: 'userStatus.pending', active: 'userStatus.active', blocked: 'userStatus.blocked', inactive: 'userStatus.inactive' } as const;
    return this.i18n.t(keys[status]);
  }
  permissionLabel(permissionKey: string): string {
    return permissionDisplayLabel(this.i18n, permissionKey);
  }
  loadEffective(): void {
    if (!this.id) return;
    this.effectiveLoading.set(true); this.effectiveFailure.set(null);
    this.api.effectivePermissions(this.id).pipe(takeUntilDestroyed(this.destroyRef)).subscribe({
      next: (result) => { this.effective.set(result.permissions); this.effectiveLoading.set(false); },
      error: (failure: ApiFailure) => { this.effectiveFailure.set(failure); this.effectiveLoading.set(false); }
    });
  }
  sourceLabel(source: EffectivePermission['source']): string {
    const keys = { direct: 'adminUi.direct', role: 'adminUi.viaRole', group: 'adminUi.viaGroup' } as const;
    return this.i18n.t(keys[source]);
  }
  private accept(user: AdminUser): void {
    this.user.set(user);
    this.routeContext.setDetail(user.display_name);
    this.displayName = user.display_name;
    this.originalEmails = new Map(
      user.emails.map((email) => [email.email.trim().toLowerCase(), { ...email }])
    );
    this.emails = user.emails.map((email) => ({ ...email }));
  }
  private valid(): boolean {
    if (!this.displayName.trim() || !this.emails.length || this.emails.some((item) => !item.email.trim())) {
      this.formError.set('adminUi.required'); return false;
    }
    if (this.reason.trim().length < 3) { this.formError.set('adminUi.reasonRequired'); return false; }
    const normalized = this.emails.map((item) => item.email.trim().toLowerCase());
    if (new Set(normalized).size !== normalized.length) { this.formError.set('adminUi.duplicateEmail'); return false; }
    return true;
  }
}
