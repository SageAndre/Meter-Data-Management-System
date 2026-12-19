// Response shapes of the endpoints the screens use. (The API returns plain objects for these today; when
// it gains response models, these come from the generated schema instead.)
export interface Me {
  user: { id: string; display_name: string; email: string };
  organization: { id: string; name: string; time_zone: string };
  permissions: string[];
}
export interface AuthConfig { oidc: boolean; provider: string | null; multi_tenant: boolean; dev_login: boolean }
export interface Organization { id: string; name: string }
export interface UserRow {
  id: string; display_name: string; email: string; status: "invited" | "active" | "disabled";
  member_since: string; roles: string[];
}
export interface Role { code: string; name: string; platform: boolean; permissions: string[] }
export interface IdentityProvider {
  id: string; provider_key: string; protocol: "entra" | "oidc"; issuer: string; display_name: string;
  status: "active" | "disabled"; created_at: string;
}
