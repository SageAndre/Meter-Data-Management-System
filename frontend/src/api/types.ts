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

export interface MeterModel {
  id: string; model_code: string; platform: boolean; manufacturer: string; serial_format_pattern: string | null;
  comm_model: string | null; technology: string | null;
  registers: { code: string; unit: string; decimals: number; measurement_type: string }[];
}
export interface Namespace { code: string; identity_type: string; uniqueness_scope: string; format_pattern: string | null; normalization: string }
export interface MeterRow {
  id: string; meter_number: string; serial: string; model: string; manufacturer: string; custody_since: string;
  last_uplink_at: string | null; last_uplink_basis: string | null; rssi: number | null; snr: string | null;
  best_gateway: string | null; identities: { namespace: string; value: string }[];
}
export interface MeterDetail {
  meter: MeterRow;
  registers: { id: string; code: string; unit: string; decimals: number; measurement_type: string; multiplier: string; valid_from: string; valid_until: string | null }[];
  custody: { meter_number: string; valid_from: string; valid_until: string | null }[];
  devices: { link_id: string; channel: string; link_basis: string; valid_from: string; valid_until: string | null; device_id: string;
             comm_model: string; technology: string;
             identities: { id: string; namespace: string; value: string; valid_from: string; valid_until: string | null }[] }[];
  recent_readings: { measured_at: string; measured_at_basis: string; clock_quality: string; received_at: string; value: string;
                     unit: string; quality_status: string; register: string; raw_message_id: string }[];
}
export type RegisterOutcome = { outcome: "registered" | "duplicate_own" | "refused"; meter_id: string | null; message: string | null };
export interface Integration {
  id: string; name: string; integration_type: string; status: "active" | "paused" | "retired"; config: Record<string, unknown>;
  has_secret: boolean; max_delivery_delay_seconds: number; open_registrations: number; last_delivery_at: string | null;
}
export interface Registration {
  id: string; external_device_ref: string; valid_from: string; valid_until: string | null; closed_reason: string | null;
  namespace: string; identity_value: string; device_id: string; meter_number: string | null;
}
export interface MessageRow {
  id: string; received_at: string; integration_id: string; integration: string; external_device_ref: string; fport: number | null;
  payload_status: string; payload_length: number | null; payload_hex: string | null; frame_counter: number | null; gateways: number;
  first_gateway_time: string | null; resolution: string | null; meter_id: string | null; meter_number: string | null;
  decoding: string | null; correlation: string | null;
}
export interface DecodedField {
  name: string; presence: string; value: unknown; byte_range: [number, number] | null; bit_range: [number, number] | null;
  raw_hex: string | null; unit: string | null; evidence_basis: string; warnings: string[];
}
export interface MessageDetail {
  message: MessageRow & { ordinal: number; integration_type: string; payload_sha256: string | null; network_time: string | null;
    confirmed_uplink: boolean | null; adapter_version: string; adapter_note: string | null; delivery_id: string;
    envelope_format: string; parse_status: string; envelope_json: unknown; envelope_sha256: string; transport_message_id: string | null };
  receptions: { gateway_ref: string; gateway_time: string | null; rssi: number | null; snr: string | null; frequency_hz: number | null; data_rate: string | null; channel: number | null }[];
  correlation: { physical_transmission_id: string; correlation_status: string; rule_code: string; evidence: unknown; is_representative: boolean; members: number; superseded: boolean }[];
  resolutions: { id: string; outcome: string; reason: string | null; resolution_basis: string; meter_id: string | null; meter_number: string | null;
    event_time: string | null; event_time_basis: string | null; recorded_at: string; superseded: boolean }[];
  decodings: { id: string; outcome: string; is_current: boolean; decoded_at: string; engine_version: string; frame_id: string | null;
    output: { outcome?: string; fields?: DecodedField[]; observations?: unknown[]; warnings?: unknown[] } & Record<string, unknown>;
    selection: unknown; decoder_version: string | null; decoder_key: string | null; decoder_name: string | null }[];
  observations: {
    readings: { output_ref: string; register: string; value: string; unit: string; measured_at: string; measured_at_basis: string; clock_quality: string; quality_status: string; superseded: boolean }[];
    measurements: { output_ref: string; measurement_type: string; value: string; unit: string | null; measured_at: string; measured_at_basis: string; superseded: boolean }[];
    events: { output_ref: string; event_type: string; state: string; occurred_at: string; occurred_at_basis: string; superseded: boolean }[];
  };
}

export type SearchResult = {
  type: "meter" | "device_identity" | "client" | "site" | "registration";
  id: string;
  label: string;
  detail: string | null;
  matched_on: string[];
  meter_id: string | null;
  integration_id: string | null;
};
