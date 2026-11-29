export interface TokenResponse {
  access_token: string;
  token_type: 'Bearer';
  expires_in: number;
  session_id: string;
}

export interface EffectivePermission {
  key: string;
  organizations: string[] | null;
}

export interface AppearancePreferences {
  density: 'comfortable' | 'compact';
  font_scale: 'small' | 'normal' | 'large';
}

export interface UserProfile {
  id: string;
  status: string;
  display_name: string;
  emails: Array<{
    email: string;
    is_primary: boolean;
    is_verified: boolean;
    verification_status?: 'unverified' | 'legacy_admin_attested' | 'verified_by_provider';
    verified_at?: string | null;
    legacy_attested_at?: string | null;
  }>;
  locale: 'pt-BR' | 'en-US' | 'es-ES';
  timezone: string;
  notifications: { email: boolean; in_app: boolean };
  appearance: AppearancePreferences;
  avatar: { media_type: string; size_bytes: number; sha256: string; url: string } | null;
  permissions: EffectivePermission[];
  version: number;
}

export type SessionState = 'anonymous' | 'loading' | 'authenticated' | 'expired' | 'unavailable';

export interface ActiveSession {
  id: string;
  current: boolean;
  device: string;
  created_at: string;
  last_used_at: string;
  expires_at: string;
}
