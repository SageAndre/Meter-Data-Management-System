// Response shapes of the endpoints the screens use. (The API returns plain objects for these today; when
// it gains response models, these come from the generated schema instead.)
export interface Me {
  user: { id: string; display_name: string; email: string };
  organization: { id: string; name: string; time_zone: string };
  permissions: string[];
  default_perspective?: { perspective: Perspective; source: "role" | "default" };
}
export type Perspective = "operations" | "technical" | "management";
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
  gateway_count: number | null; communication_state: CommState;
  reporting_profile_id: string | null; reporting_profile_name: string | null; reporting_profile_source: ProfileSource | null;
  reporting_profile_basis: string | null; expected_seconds: number | null; offline_after_seconds: number | null;
  delayed_from: string | null; offline_from: string | null;
}

export type CommState = "online" | "delayed" | "offline" | "unknown";
export type ProfileSource = "meter" | "meter_model" | "organization";
export type Communication = {
  state: CommState; last_uplink_at: string | null; last_uplink_basis: string | null;
  delayed_from: string | null; offline_from: string | null;
  profile: { id: string; name: string; source: ProfileSource; basis: string; expected_seconds: number; offline_after_seconds: number } | null;
};
export type ReportingProfile = {
  id: string; shared: boolean; code: string; name: string; expected_seconds: number; offline_after_seconds: number;
  basis: string; note: string | null; active: boolean; created_at: string; meters: number;
};
export type ProfileAssignment = {
  id: string; scope: ProfileSource; reporting_profile_id: string; profile_name: string; basis: string; reason: string | null;
  valid_from: string; meter_model_id: string | null; meter_model: string | null; meter_id: string | null;
  meter_number: string | null; set_by: string | null;
};
export type ReportingSettings = {
  profiles: ReportingProfile[]; assignments: ProfileAssignment[];
  meter_models: { id: string; model_code: string; manufacturer: string }[];
  meters_by_state: Record<CommState, number>; meters_without_profile: number;
};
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
  type: "meter" | "device_identity" | "client" | "site" | "registration" | "gateway";
  id: string;
  label: string;
  detail: string | null;
  matched_on: string[];
  meter_id: string | null;
  integration_id: string | null;
};

export type ClientCategory = { id: string; code: string; name: string; display_order: number; active: boolean; clients: number };

export type ClientRow = {
  id: string; name: string; customer_type: string; reference: string | null; status: string;
  category_id: string | null; category: string | null; sites: number; meters_installed: number;
  meters_online: number; meters_delayed: number; meters_offline: number; meters_unknown: number; meters_with_alarms: number;
};

export type LatestReading = { register: string; value: string; unit: string; measured_at: string; quality_status: string; raw_message_id?: string | null };
export type LatestMeasurement = { type: string; category: string; value: string | null; unit: string | null; measured_at: string; raw_message_id?: string | null };
export type UsageValue = { value: string | null; unit: string; status: string; lower_bound: boolean; coverage: string; flags: string[] } | null;

export type ClientMeter = {
  meter_id: string; meter_number: string; serial: string; site_id: string; site_name: string;
  measurement_point_id: string; measurement_point_name: string; purpose: string; installation_uncertain: boolean;
  last_uplink_at: string | null; last_uplink_basis: string | null; best_gateway: string | null;
  rssi: number | null; snr: string | null; gateway_count: number | null; online: boolean; offline_since: string | null; communication: Communication;
  clock_check_failed: boolean | null; last_reading_suspect: boolean | null; last_uplink_not_decoded: boolean;
  active_alarms: string[]; usage_today: UsageValue; usage_month_to_date: UsageValue;
  last_readings: LatestReading[]; latest_measurements: LatestMeasurement[];
};

export type ClientDetail = {
  client: { id: string; name: string; customer_type: string; reference: string | null; status: string; created_at: string;
    category_id: string | null; category: string | null };
  sites: { id: string; name: string; address: string | null; since: string; measurement_points: number }[];
  meters: ClientMeter[];
};

export type SiteListRow = { line: number; site: string; place: string; meter_number: string; bulk: boolean; model: string; firmware: string;
  notes: string[]; known: { meter_id: string; model: string; client: string | null; site: string | null; point: string | null; installed: boolean } | null };
export type SiteListResult = { counts: Record<"sites_added" | "places_added" | "meters_registered" | "installed" | "already_there" | "place_only" | "refused", number>;
  rows: { site: string; place: string; meter_number: string; outcome: "installed" | "already_there" | "place_only" | "refused"; reason: string | null; at: string | null }[] };

export type DailyUsage = { day: string; value: string | null; approximate?: string | null; unit: string; status: string; lower_bound: boolean; flags: string[]; partial_day: boolean };

export type StockState = "in_stock" | "unplaced" | "installed" | "retired";
export type StockLocation = { id: string; name: string; kind: "store" | "vehicle" | "person" | "other"; active: boolean; meters: number; supplies: number };
export type StockMeters = { counts: Record<StockState, number>; total: number; meters: { meter_id: string; meter_number: string | null; serial: string; model: string;
  state: StockState; location_id: string | null; location: string | null; moved_at: string | null; removed_at: string | null; reference: string | null; note: string | null }[] };
export type SupplyRow = { id: string; name: string; unit: string; reorder_at: string | null; active: boolean; on_hand: string; low: boolean };
export type SupplyDetail = SupplyRow & { places: { id: string; name: string; on_hand: string }[];
  movements: { id: string; action: string; quantity: string; location: string; reference: string | null; note: string | null; recorded_at: string; recorded_by: string | null }[] };

export type MeterOverview = {
  stock: { state: StockState; location: string | null; note: string | null } | null;
  meter: MeterRow;
  communication: Communication & { last_received_at?: string; uplink_at?: string; uplink_at_basis?: string; gateway_ref?: string | null;
    rssi?: number | null; snr?: string | null; gateway_count?: number; raw_message_id?: string; fport?: number | null; frequency_hz?: number | null };
  installation: { installation_id: string; measurement_point_id: string; measurement_point: string; purpose: string; site_id: string; site: string;
    address: string | null; client_id: string; client: string; installed_earliest: string; installed_latest: string; uncertain: boolean;
    location: InstallationLocation | null } | null;
  alarms: { code: string; occurred_at: string }[];
  /** Every alarm or state the meter ever reported, as it stands now. */
  events?: { code: string; state: "raised" | "cleared" | "momentary"; occurred_at: string; since: string | null }[];
  usage_month?: { value: string | null; approximate: string | null; unit: string; status: string; lower_bound: boolean } | null;
  base_map?: BaseMap | null;
  last_readings: LatestReading[];
  latest_measurements: LatestMeasurement[];
  daily_usage: DailyUsage[];
  exceptions: ExceptionRow[];
};

export type HistoryBy = { name: string | null; kind: string; recorded_at: string } | null;
export type HistoryEvent = {
  at: string; kind: string; by?: HistoryBy;
  meter_number?: string; comm_model?: string; technology?: string; link_basis?: string; superseded?: boolean; correction?: boolean;
  namespace?: string; value?: string; client?: string | null; site?: string; measurement_point?: string;
  earliest?: string; latest?: string; reported?: string | null; reason?: string | null; action?: string; entity?: string;
  client_id?: string | null; exception_id?: string; exception_type?: string; severity?: Severity;
  title?: string; place?: string | null; latitude?: string; longitude?: string; captured_by?: string; capture_method?: string; accuracy_m?: string | null;
};

export type TimelineMessage = {
  id: string; received_at: string; fport: number | null; frame_counter: number | null; payload_status: string; payload_length: number | null;
  decoding: string | null; correlation: string | null; is_representative: boolean | null; gateways: number;
  values: { kind: "reading" | "measurement" | "event"; name: string; value: string | null; unit: string | null; quality: string | null }[];
  /** Only when asked for with detail. */
  payload_hex?: string | null; fields?: { name: string; value: unknown; unit: string | null; evidence_basis: string }[];
};

export type NetworkView = {
  days: number;
  daily?: ReceptionDay[];
  gateways: { gateway_ref: string; receptions: number; last_received_at: string; avg_rssi: string | null; avg_snr: string | null;
    latest_rssi: number | null; latest_snr: string | null; min_rssi: number | null; max_rssi: number | null }[];
  uplinks: { id: string; received_at: string; fport: number | null; frame_counter: number | null; transmission_id: string | null;
    correlation: string | null; is_representative: boolean | null; receptions: { gateway_ref: string; rssi: number | null; snr: string | null; frequency_hz: number | null;
      gateway_time: string | null; channel: number | null }[] }[];
};

// Exceptions (W3).
export type Severity = "critical" | "warning" | "information";
export type ExceptionStatus = "open" | "acknowledged" | "resolved" | "dismissed";
export type ExceptionCategory = "communication" | "data_processing" | "data_quality" | "asset_operations";
export type ExceptionRow = {
  id: string; type_code: string; category: ExceptionCategory; severity: Severity; subject_kind: string; subject_key: string;
  status: ExceptionStatus; reason: string; first_detected_at: string; last_seen_at: string; occurrence_count: number;
  acknowledged_at: string | null; closed_at: string | null; closed_by_kind: "user" | "system" | null;
  meter_id: string | null; meter_number: string | null; customer_id: string | null; customer_name: string | null; site_name: string | null;
  meter_register_id: string | null; integration_id: string | null; integration_name: string | null;
  external_device_ref: string | null; fport: number | null; suppress_until: string | null; previous_exception_id: string | null;
};
export type ExceptionDetail = ExceptionRow & {
  evidence: Record<string, unknown>; clearing_evidence: Record<string, unknown> | null; close_reason: string | null;
  acknowledged_by: string | null; closed_by: string | null;
  history: { at: string; action: string; actor_kind: "user" | "system"; actor: string | null; reason: string | null; evidence: Record<string, unknown> | null }[];
  occurrences: { id: string; evidence_key: string; ref_kind: string | null; ref_id: string | null; observed_at: string | null; detail: Record<string, unknown>; recorded_at: string }[];
  earlier: { id: string; status: ExceptionStatus; first_detected_at: string; closed_at: string | null }[];
};
export type ExceptionSummary = {
  active: number; by_severity: Record<Severity, number>; by_category: Record<ExceptionCategory, number>;
  last_detection_at: string | null; detector_errors: { type_code: string; error: string; started_at: string }[];
};
export type ExceptionType = {
  code: string; category: ExceptionCategory; kind: "condition" | "event"; subject_kind: string; description: string;
  default_severity: Severity; auto_resolve_default: boolean; set_from: string | null; set_by: string | null; active: number;
  effective: { enabled: boolean; severity: Severity; auto_resolve: boolean; parameters: Record<string, unknown> };
};

// Gateway view (W5).
export type GatewayRow = { gateway_ref: string; receptions: number; meters: number; unresolved_receptions: number;
  last_received_at: string; avg_rssi: string | null; avg_snr: string | null; place: GatewayPlaceFacts | null };
export type GatewayPlaceFacts = Omit<InstallationLocation, "id"> & { name: string | null };
export type GatewayDetail = {
  place: (GatewayPlaceFacts & { id: string }) | null; earlier_places: (GatewayPlaceFacts & { id: string })[];
  gateway_ref: string; days: number; receptions: number;
  meters: { meter_id: string | null; meter_number: string | null; customer_id: string | null; customer_name: string | null; receptions: number;
    last_received_at: string; avg_rssi: string | null; avg_snr: string | null; latest_rssi: number | null; latest_snr: string | null }[];
  daily: { day: string; receptions: number; meters: number; avg_rssi: string | null; avg_snr: string | null }[];
  recent: { raw_message_id: string; received_at: string; rssi: number | null; snr: string | null; meter_id: string | null;
    meter_number: string | null; external_device_ref: string; fport: number | null }[];
};
export type ReceptionDay = { day: string; uplinks: number; receptions: number; gateways: number; avg_best_rssi: string | null; avg_best_snr: string | null };

// W6 home pages.
export type StateCounts = { installed: number; online: number; delayed: number; offline: number; unknown: number; registered: number };
export type HomeExceptions = {
  active: number; focus: ExceptionCategory[]; focus_active: number;
  by_severity: Record<Severity, number>; by_category: Record<ExceptionCategory, number>;
  by_age: { under_1_day: number; days_1_to_7: number; over_7_days: number };
  top: { id: string; type_code: string; category: ExceptionCategory; severity: Severity; status: ExceptionStatus; reason: string;
    detected_at: string; meter_id: string | null; meter_number: string | null }[];
};
export type ClientAttention = { id: string; name: string; meters_installed: number; meters_online: number; meters_delayed: number;
  meters_offline: number; meters_unknown: number };
export type HomeMessages = { received: number; resolved: number; not_resolved: number; decoded: number; decoded_with_warnings: number;
  not_decoded: number; gateways: number; last_received_at: string | null };
export type ClientFigures = {
  id: string; name: string; meters_installed: number;
  usage_month_to_date: { start: string; end: string; unit: string; value: string | null; status: string; lower_bound: boolean;
    points: { measurement_point_id: string; name: string; value: string | null; status: string }[] };
  reconciliation: null | { template: string; run_id: string; period_start: string; period_end: string; unit: string;
    upstream_total: string | null; downstream_total: string | null; difference: string | null; difference_percent: string | null;
    tolerance_percent: string | null; assessment: string; finalized_at: string };
};
export type HomeBody = {
  perspective: Perspective; default: { perspective: Perspective; source: "role" | "default" };
  states: StateCounts; exceptions: HomeExceptions;
  clients_needing_attention?: ClientAttention[]; messages?: HomeMessages; clients?: ClientFigures[];
};
export type RolePerspective = { code: string; name: string; platform: boolean; perspective: Perspective | null; set_at: string | null };

// A4 decoder workbench.
export type DecoderStatus = "draft" | "tested" | "approved" | "withdrawn" | "retired";
export type DecoderRow = { id: string; key: string; name: string; platform: boolean; payload_protocol_key: string; manufacturer: string;
  versions: number; latest_version: string | null; latest_status: DecoderStatus | null; active_assignments: number };
export type DecoderVersionRow = { id: string; version: string; status: DecoderStatus; content_sha256: string; authored_by_name: string | null;
  tested_at: string | null; approved_by_name: string | null; approved_at: string | null; retired_at: string | null };
export type DecoderTestCase = { id: string; vector_id: string; revision: number; source_kind: string; status: "draft" | "frozen";
  description: string | null; fport: number | null; payload_hex: string | null };
export type DecoderSuite = { id: string; suite_revision: number; status: "draft" | "frozen"; frozen_at: string | null; case_ids: string[] };
export type DecoderAssignment = { id: string; scope: string; version: string; decoder_version_id: string; meter_model_key: string;
  meter_model: string | null; selector_key: string; valid_from: string; valid_to: string | null; reason: string | null };
export type DecoderDefinition = { id: string; key: string; name: string; platform: boolean; payload_protocol_key: string;
  description: string | null; manufacturer_id: string; manufacturer: string };
export type DecoderDetail = { definition: DecoderDefinition; versions: DecoderVersionRow[]; test_cases: DecoderTestCase[];
  suites: DecoderSuite[]; newest_frozen_suite_id: string | null; assignments: DecoderAssignment[] };
export type ValidationIssue = { severity: "error" | "warning"; rule: string; path: string; message: string };
export type DecoderRun = { id: string; suite_id: string; suite_revision: number; engine_version: string; run_at: string;
  outcome: "passed" | "failed"; current_content: boolean; cases: number; passed_cases: number };
export type InferredOutput = { frame_id: string; output_from: string; register_code: string | null; reason: string | null;
  approved_by_name: string | null; approved_at: string | null };
export type DecoderVersionDetail = {
  version: DecoderVersionRow & { decoder_definition_id: string; document: Record<string, unknown>; status_reason: string | null };
  definition: DecoderDefinition; issues: ValidationIssue[]; runs: DecoderRun[]; inferred_register_outputs: InferredOutput[];
  newest_frozen_suite_id: string | null; you_are_author: boolean;
};
export type Observation = { kind: string; measurement_type: string; register_code: string | null; value: unknown; unit: string | null;
  source_field: string; evidence_basis: string; warnings: string[] };
export type TrialResult = { source: "typed" | "raw_message"; fport: number; payload_hex: string;
  output: { outcome: string; selection: { frame_id: string | null }; fields: DecodedField[]; observations: Observation[]; warnings: string[] } };
export type RunResult = { id: string; outcome: "passed" | "failed"; suite_revision: number;
  results: { test_case_id: string; passed: boolean; differences: { path: string; expected: unknown; actual: unknown }[] | null }[] };

// N2: coordinates captured for an installation.
export type InstallationLocation = { id: string; latitude: string; longitude: string; captured_at: string; captured_by: string;
  capture_method: "device" | "manual" | "network_server"; accuracy_m: string | null };

// A5: a site's metering layout at a time.
export type LayoutInstallation = { id: string; meter_position_id: string; meter_id: string; meter_number: string | null; serial: string;
  installed_earliest: string; installed_latest: string; removed_earliest: string | null; removed_latest: string | null;
  reported_installed: string | null; reported_removed: string | null; removal_reason: string | null; corrects_id: string | null;
  recorded_at: string; possibly_there: boolean; definitely_there: boolean; location: InstallationLocation | null };
export type LayoutPosition = { id: string; channel: string; description: string | null; installation: LayoutInstallation | null;
  history: LayoutInstallation[] };
export type LayoutPoint = { id: string; name: string; purpose: string; is_third_party: boolean; created_at: string; positions: LayoutPosition[] };
export type LayoutRelationship = { id: string; upstream_point_id: string; upstream: string; upstream_elsewhere: boolean;
  downstream_point_id: string; downstream: string; downstream_elsewhere: boolean; since: string; until: string | null;
  relationship: "supplies" | "partial"; flow_direction: "forward" | "bidirectional"; basis: string; basis_reference: string | null;
  cycle_exception_ref: string | null };
export type SiteLayout = {
  site: { id: string; name: string; address: string | null; latitude: string | null; longitude: string | null; boundary: Corner[] | null; created_at: string };
  at: string;
  clients: { id: string; client_id: string; client: string; since: string; until: string | null; current: boolean }[];
  points: LayoutPoint[];
  relationships: LayoutRelationship[];
};
export type InstallableMeter = { meter_id: string; meter_number: string; serial: string; model: string; custody_since: string;
  last_installation_end: string | null };

// A7: utility bills and figures.
export type FigureKind = "billed_reading" | "billed_volume" | "manual_reading";
export type UtilityFigure = { id: string; kind: FigureKind; value: string; unit: string; reading_at: string | null;
  period_start: string | null; period_end: string | null; source: "bill" | "manual" | "photo"; document_id: string | null;
  bill_reference: string | null; document_kind: string | null; media_type: string | null; meter_identifier_as_printed: string | null;
  note: string | null; status: "entered" | "verified" | "superseded"; entered_at: string; entered_by_name: string | null;
  entered_by_me: boolean; verified_at: string | null; verified_by_name: string | null; corrects_id: string | null;
  correction_reason: string | null; superseded_by: string | null; can_verify: boolean };
export type PointFigures = { point: { id: string; name: string; purpose: string; is_third_party: boolean; site_id: string; site: string;
  client_id: string | null; client: string | null };
  figures: UtilityFigure[]; can_enter: boolean; can_verify: boolean };
export type UtilityDocument = { id: string; document_kind: string; bill_reference: string | null; media_type: string; size_bytes: number;
  sha256: string; uploaded_at: string; uploaded_by_name: string | null; figures: number };
export type FigureUsage = { value: string | null; unit: string; status: string; coverage: string; method: string | null;
  actual_start: string | null; actual_end: string | null; figures_used: string[]; flags: string[] };

// N3: the map.
export type MapMeter = { installation_id: string; meter_id: string; meter_number: string | null; serial: string; model_id: string; model: string;
  client_id: string; client: string; site_id: string; site: string; address: string | null; measurement_point: string;
  installed_earliest: string; installed_latest: string; communication_state: CommState; last_uplink_at: string | null;
  open_exceptions: number; location: InstallationLocation | null };
export type BaseMap = { tile_url: string; attribution: string; max_zoom: number };
export type Corner = [number, number];    // latitude, longitude
export type MapGateway = Omit<GatewayRow, "last_received_at"> & { last_received_at: string | null };
export type MapSite = { id: string; name: string; address: string | null; latitude: string | null; longitude: string | null; boundary: Corner[] | null;
  client_id: string; client: string; meters: number };
export type MapInfrastructure = { gateways: MapGateway[]; sites: MapSite[] };
// R1: readings and consumption.
export type ConsumptionValue = { value: string | null; approximate: string | null; unit: string; status: string; lower_bound: boolean; coverage: string;
  flags: string[]; readings_used: number };
export type ConsumptionPoint = { id: string; name: string; purpose: string; is_third_party: boolean; site_id: string; site: string; client_id: string; client: string };
export type ConsumptionList = { first: string; last: string; start: string; end: string; total: number; page: number; page_size: number;
  points: (ConsumptionPoint & { usage: ConsumptionValue; previous: ConsumptionValue })[] };
export type PointConsumption = { point: ConsumptionPoint; first: string; last: string; usage: ConsumptionValue;
  segments: { installation_id: string; meter_id: string; meter_number: string | null; start: string; end: string; value: string | null; approximate: string | null;
    readings_used: number; flags: string[] }[];
  daily: (ConsumptionValue & { day: string; partial_day: boolean })[] | null };
export type ReadingRow = { id: string; measured_at: string; measured_at_basis: string; received_at: string; value: string; unit: string; quality_status: string;
  meter_id: string; meter_number: string | null; serial: string; register: string; raw_message_id: string; client_id: string | null; client: string | null;
  site: string | null; point: string | null };

// R2: field jobs.
export type JobKind = "install" | "replace" | "remove" | "inspect" | "repair" | "read" | "other";
export type FieldJob = { id: string; number: number; kind: JobKind; title: string; instructions: string | null; priority: "normal" | "urgent"; due_on: string | null;
  assigned_to: string | null; status: "open" | "started" | "done" | "cancelled"; finished_at: string | null; outcome: string | null; created_at: string; created_by: string | null;
  site_id: string; site: string; address: string | null; client_id: string | null; client: string | null; point_id: string | null; point: string | null;
  meter_id: string | null; meter_number: string | null; exception_id: string | null; overdue: boolean | null };
export type FieldJobDetail = FieldJob & { history: { id: string; at: string; action: string; detail: { text?: string } & Record<string, unknown>; actor: string | null }[] };

export type MapMeters = { meters: MapMeter[]; base_map: BaseMap | null };
export interface ImportFile {
  id: string; file_name: string; status: "registered" | "processing" | "complete" | "partially_rejected" | "failed"; format: string;
  byte_size: number; sha256: string; uploaded_at: string; uploaded_by_name: string | null; integration_id: string | null;
  integration_name: string | null; records_total: number | null; records_accepted: number; records_duplicate: number;
  records_rejected: number; records_pending: number; running: boolean;
}
export interface ImportDetail {
  import: ImportFile;
  message_outcomes: { resolution: string; decoding: string; messages: number }[];
  rejection_reasons: { reason: string; records: number }[];
}
export interface ImportRecord {
  id: string; record_number: number; outcome: string; error: string | null; decided_at: string | null; delivery_id: string | null;
  byte_size: number; line_start: string; raw_message_id: string | null;
}

// History uploads.
export type UploadDevice = { ref: string; name: string | null; kind_id: string; outcome: "waiting" | "created" | "matched" | "problem";
  problem: string | null; meter_id: string | null; meter_number: string | null };
export type UploadFile = { id: string; file_name: string; byte_size: number; uploaded_at: string; uploaded_by_name: string | null;
  records_total: number; records_unreadable: number; accepted: number; duplicates: number; rejected: number; pending: number;
  first_at: string; last_at: string; status: "needs_model" | "queued" | "processing" | "waiting" | "done"; devices: UploadDevice[] };
export type DeviceKind = { id: string; source_group: string; device_prefix: string; digits_only: boolean; meter_model_id: string | null;
  model: string | null; manufacturer: string | null; devices: number; samples: { name: string | null; ref: string; serial: string }[];
  first_at: string | null; decoded_from: string | null };
export type Uploads = { files: UploadFile[]; kinds: DeviceKind[]; totals: { meters: number; gateways: number } };

// Meter portal.
export type HourDay = { day: string; hours: (string | null)[] };
export type HourlyUsage = { first: string; last: string;
  reported: { unit: string | null; evidence: string[]; days: HourDay[] } | null;
  unplaced: { raw_message_id: string; received_at: string; values: (number | string | null)[]; unit: string | null; duration: string | null; evidence_basis: string | null }[];
  calculated: { unit: string; days: HourDay[] } | null };
export type MeterTrends = { days: number; series: { type: string; unit: string | null; points: { day: string; value: string; measured_at: string }[] }[] };
export type FreePosition = { position_id: string; channel: string; point_id: string; point: string; site_id: string; site: string; address: string | null;
  client_id: string; client: string };
export type MeterFile = { id: string; title: string; media_type: string; size_bytes: number; uploaded_at: string; uploaded_by: string | null;
  site: string | null; measurement_point: string | null };
export type ExportKind = "readings" | "measurements" | "messages" | "daily-usage";
