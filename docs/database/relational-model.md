# Relational Model v0.2 (draft for review)

Status: **draft v0.2**. This is the logical table design: tables, keys, relationships and constraints. It is not SQL yet. Column lists show the important columns only; every table also gets the standard columns in section 1.

## Changes from v0.1

| # | Area | Change |
|---|---|---|
| 1 | Meter ownership | Ownership and tenant custody are effective-dated records (`meter_ownership`, `meter_custody`), so transfers keep history. |
| 2 | Device identity | Identity namespaces (`identity_namespace`) define uniqueness per identity type. Messages are resolved inside their integration context. |
| 3 | Decoder selection | `decoder_assignment` replaces `meter_model_decoder`, pins a published version, blocks ambiguous active mappings and follows a fixed selection order. |
| 4 | Registers | `meter_model_register` and `meter_register` give registers identity, units, precision and rollover rules. Readings reference a register, not a string. |
| 5 | Network | `parent_position_id` removed. Hydraulic relationships move to `network_node`, `network_connection` and `dma_boundary_measurement`. |
| 6 | Decoder testing | `decoder_test_run` records which immutable version was tested and the result. |
| 7 | Consumption provenance | `consumption_interval_source` replaces `source_reading_ids`. |
| 8 | Frame definitions | `decoder_frame` holds selector, length rules and a validated layout. Output mappings are relational (`decoder_frame_output`). |
| 9 | Reading attribution | Readings keep measured, transmitted and received times plus the basis of the measured time. `reading_attribution` records installation attribution with basis and confidence. |
| 10 | Scope | Design scope (this doc) is separated from staged implementation scope (section 7). |

Open questions Q1 to Q4 from v0.1 are now decided (section 6).

## 1. Conventions that apply to every table

| Convention | Rule |
|---|---|
| Primary keys | `id` UUID (time-ordered, UUIDv7). Never a business value such as a DevEUI or serial number. |
| Tenant boundary | Every tenant-owned table has `organization_id NOT NULL`. |
| Same-tenant references | Foreign keys between tenant tables are composite `(organization_id, x_id)`, so a row can never point at another organization's row. |
| Tenant isolation | Shared schema plus PostgreSQL Row-Level Security on `organization_id`, as a second line of defence behind the application. |
| Catalog rows | Shared catalog tables have `organization_id NULL` for platform entries, or a value for an organization's private entries (decision Q1). |
| History | Effective-dated rows use `valid_during tstzrange`. Overlaps are blocked with `EXCLUDE USING gist` constraints. |
| No hard deletes | Operational records are closed, retired or superseded, never deleted through normal workflows. |
| Standard columns | `created_at`, `created_by`, `updated_at`, `updated_by`. |
| Timestamps | `timestamptz`, stored in UTC. Measured, transmitted and received times are separate columns. |
| Code lists | Small code lists (`*_type`, `*_status`) are lookup tables, so new values need no schema change. |

## 2. Table groups at a glance

| # | Group | Tables |
|---|---|---|
| A | Organization & Access | organization, app_user, membership, role, permission, role_permission, membership_role, audit_log |
| B | Geography & Service Points | site, zone, dma, service_point, meter_position, service_point_zone, service_point_dma |
| B2 | Hydraulic network | network_node, network_connection, dma_boundary_measurement |
| C | Customer & Service | customer, service_account, service_agreement |
| D | Asset & Inventory | manufacturer, meter_model, meter_model_register, capability, meter_model_capability, meter, meter_register, meter_ownership, meter_custody, meter_capability_override, meter_delivery, stock_location, inventory_movement, meter_status_history |
| E | Installation & Identity | meter_installation, installation_register_value, identity_namespace, device_identity |
| F | Integration | integration, integration_registration |
| G | Decoding catalog | measurement_type, decoder_definition, decoder_version, decoder_frame, decoder_frame_output, decoder_test_case, decoder_test_run, decoder_assignment |
| H | Meter data | raw_message, decoded_message, meter_reading, reading_attribution, measurement, meter_event, consumption_interval, consumption_interval_source, data_quality_result |
| I | Later phases | alarm, tariff, prepaid_account, credit_transaction, payment, command_request, command_attempt |

## 3. Core relationships

```mermaid
erDiagram
    ORGANIZATION ||--o{ SITE : manages
    ORGANIZATION ||--o{ METER_CUSTODY : "holds over time"
    METER ||--o{ METER_CUSTODY : "custody over time"
    METER ||--o{ METER_OWNERSHIP : "owned over time"
    SITE ||--o{ SERVICE_POINT : contains
    SERVICE_POINT ||--o{ METER_POSITION : has
    METER_POSITION ||--o{ METER_INSTALLATION : "over time"
    METER ||--o{ METER_INSTALLATION : "over time"
    CUSTOMER ||--o{ SERVICE_ACCOUNT : holds
    SERVICE_ACCOUNT ||--o{ SERVICE_AGREEMENT : covers
    SERVICE_POINT ||--o{ SERVICE_AGREEMENT : "over time"
    MANUFACTURER ||--o{ METER_MODEL : makes
    METER_MODEL ||--o{ METER_MODEL_REGISTER : defines
    METER_MODEL ||--o{ METER : "instance of"
    METER ||--o{ METER_REGISTER : has
    METER ||--o{ DEVICE_IDENTITY : "identified by"
    IDENTITY_NAMESPACE ||--o{ DEVICE_IDENTITY : scopes
    INTEGRATION ||--o{ INTEGRATION_REGISTRATION : hosts
    DEVICE_IDENTITY ||--o{ INTEGRATION_REGISTRATION : "registered as"
    MANUFACTURER ||--o{ DECODER_DEFINITION : publishes
    DECODER_DEFINITION ||--o{ DECODER_VERSION : versions
    DECODER_VERSION ||--o{ DECODER_FRAME : "frames (fPort...)"
    DECODER_VERSION ||--o{ DECODER_ASSIGNMENT : "assigned via"
    METER_MODEL ||--o{ DECODER_ASSIGNMENT : uses
    INTEGRATION ||--o{ RAW_MESSAGE : receives
    RAW_MESSAGE ||--o{ DECODED_MESSAGE : "decoded as"
    DECODER_VERSION ||--o{ DECODED_MESSAGE : produced
    DECODED_MESSAGE ||--o{ METER_READING : yields
    METER_REGISTER ||--o{ METER_READING : "read from"
    METER_READING ||--o{ READING_ATTRIBUTION : "attributed by"
    METER_INSTALLATION ||--o{ READING_ATTRIBUTION : "attributed to"
```

## 4. Tables

### A. Organization & Access

| Table | Key columns | Constraints and notes |
|---|---|---|
| organization | id, name, organization_type, status | Root of the tenant boundary. |
| app_user | id, email, display_name, identity_provider_subject, status | Platform-level. Identity comes from the OIDC provider. |
| membership | id, organization_id, user_id, status, valid_during | UNIQUE (organization_id, user_id). |
| role | id, organization_id NULL, code, name | NULL = platform-defined role. |
| permission | id, code | e.g. `meter.install`, `decoder.publish`. |
| role_permission | role_id, permission_id | PK (role_id, permission_id). |
| membership_role | membership_id, role_id, site_id NULL | Optional site scope. |
| audit_log | id, organization_id, actor_user_id, action, entity_type, entity_id, before, after, occurred_at | Append-only. |

### B. Geography & Service Points

| Table | Key columns | Constraints and notes |
|---|---|---|
| site | id, organization_id, code, name, site_type, location, status | UNIQUE (organization_id, code). |
| zone | id, organization_id, code, name | UNIQUE (organization_id, code). |
| dma | id, organization_id, code, name | Independent of sites. |
| service_point | id, organization_id, site_id, reference_number, service_type, location, status | UNIQUE (organization_id, reference_number). Can exist with no meter and no customer. |
| meter_position | id, organization_id, service_point_id, position_role (primary, check, parallel...), network_node_id NULL, status | **Physical installation location only.** It says where a meter sits, not how water flows. |
| service_point_zone | organization_id, service_point_id, zone_id, valid_during | EXCLUDE overlapping periods per (service_point, zone). |
| service_point_dma | organization_id, service_point_id, dma_id, valid_during | Consumer membership of a DMA. Boundary meters are in `dma_boundary_measurement`. |

### B2. Hydraulic network (designed now, built later)

| Table | Key columns | Constraints and notes |
|---|---|---|
| network_node | id, organization_id, node_type (source, reservoir, bulk_inlet, junction, zone_inlet, service_connection), name, location | A point in the distribution network. |
| network_connection | id, organization_id, from_node_id, to_node_id, connection_type, valid_during | Directed edge. A graph, not a tree, so two bulk meters feeding one DMA is valid. |
| dma_boundary_measurement | id, organization_id, dma_id, meter_position_id, direction (inflow, outflow), sign, valid_during | Which positions count toward DMA inflow and outflow. EXCLUDE overlapping periods per (dma, meter_position). |

### C. Customer & Service

| Table | Key columns | Constraints and notes |
|---|---|---|
| customer | id, organization_id, customer_reference, customer_type, name, contact (jsonb), status | UNIQUE (organization_id, customer_reference). |
| service_account | id, organization_id, account_number, holder_customer_id, payment_mode (prepaid, postpaid), status | UNIQUE (organization_id, account_number). |
| service_agreement | id, organization_id, customer_id, service_account_id, service_point_id, valid_during, status | EXCLUDE overlapping active agreements per service_point. |

### D. Asset & Inventory

| Table | Key columns | Constraints and notes |
|---|---|---|
| manufacturer | id, organization_id NULL, name, status | Shared catalog (Q1). |
| meter_model | id, organization_id NULL, manufacturer_id, model_code, name, nominal_diameter | UNIQUE (manufacturer_id, model_code). |
| meter_model_register | id, meter_model_id, register_code, measurement_type_id, unit, digits, decimals, rollover_value, flow_direction (forward, reverse, net) | Register template for the model. UNIQUE (meter_model_id, register_code). Rollover is detected from `rollover_value`, not vendor logic. |
| capability | id, code | e.g. `cumulative_volume`, `interval_profile`, `battery`, `leak_flag`, `valve_control`, `prepaid`. |
| meter_model_capability | meter_model_id, capability_id | Declared by the model. |
| meter | id, model_id, manufacturer_serial, firmware_version, inventory_status, operational_status, received_at, delivery_id | **The physical asset.** UNIQUE (model_id, manufacturer_serial). Visibility comes through custody (below). Internal id is never the DevEUI. |
| meter_register | id, meter_id, meter_model_register_id, multiplier, valid_during | Register instance on one meter. Allows a per-meter multiplier or a register added by configuration. |
| meter_ownership | id, meter_id, owner_organization_id NULL, owner_party_name NULL, valid_during, transfer_reference | Legal asset owner over time. EXCLUDE overlapping periods per meter. One of owner_organization_id or owner_party_name is set. |
| meter_custody | id, organization_id, meter_id, meter_number, custody_role (operator, custodian), valid_during, transfer_reference | **The tenant that operates the meter over time.** EXCLUDE overlapping custody per meter. EXCLUDE (organization_id, meter_number, valid_during &&): meter numbers are unique per organization at any time. RLS on meter data follows custody. |
| meter_capability_override | organization_id, meter_id, capability_id, enabled, valid_during | Per-device deviations. |
| meter_delivery | id, organization_id, supplier_name, delivery_reference, delivered_at | A batch of purchased meters. |
| stock_location | id, organization_id, name, location_type | |
| inventory_movement | id, organization_id, meter_id, movement_type, from_location_id, to_location_id, occurred_at | Append-only. |
| meter_status_history | id, organization_id, meter_id, status_kind (inventory, operational), from_status, to_status, reason, occurred_at | Physical lifecycle only. Communication condition is derived from data, never stored here. |

Ownership transfer: close the current `meter_custody` (and `meter_ownership` if the owner changes) and open new ones, with a transfer reference in the audit log. The previous organization keeps access to the data from its custody period. The new one sees data from its own period onward, unless a transfer explicitly shares history.

### E. Installation & Identity

| Table | Key columns | Constraints and notes |
|---|---|---|
| meter_installation | id, organization_id, meter_id, meter_position_id, valid_during, removal_reason, status | EXCLUDE (meter_id, valid_during &&): one place at a time. EXCLUDE (meter_position_id, valid_during &&): one meter per position at a time. |
| installation_register_value | id, organization_id, installation_id, meter_register_id, value_kind (initial, final), value, recorded_at, source (field, photo, reading) | Initial and final values per register, not one number per installation. UNIQUE (installation_id, meter_register_id, value_kind). |
| identity_namespace | id, code, identity_type, uniqueness_scope (global, manufacturer, integration, organization), format_pattern | Defines where an identity must be unique. Examples: `lorawan_dev_eui` = global (EUI-64), `imei` = global, `iccid` = global, `vendor_device_ref` = manufacturer, `platform_device_id` = integration. |
| device_identity | id, organization_id, meter_id, namespace_id, scope_ref_id NULL, identity_value, valid_during | `scope_ref_id` names the manufacturer, integration or organization when the namespace needs it. EXCLUDE (namespace_id, scope_ref_id, identity_value, valid_during &&). |

### F. Integration

| Table | Key columns | Constraints and notes |
|---|---|---|
| integration | id, organization_id, integration_type (chirpstack, the_things_stack, mqtt, http_webhook, vendor_api, file_import, manual), name, config (jsonb), secret_ref, status | Secrets are referenced, never stored in plain text. Manual reads use a `manual` integration so they follow the same pipeline. |
| integration_registration | id, organization_id, integration_id, device_identity_id, external_device_ref, valid_during | How a device is known inside one integration. EXCLUDE (integration_id, external_device_ref, valid_during &&). |

**Message resolution order:** (1) match `external_device_ref` in the message's own integration via `integration_registration`, valid at received time; (2) otherwise match `device_identity` in the namespace the integration declares; (3) otherwise the raw message stays `unresolved` and is kept for later resolution. A match is never made across organizations.

### G. Decoding catalog (the configurable engine)

Hierarchy: Manufacturer → Decoder Definition → Decoder Version → Frame Definition, with Meter Models linked to versions through Decoder Assignment. A definition belongs to a manufacturer rather than one model because several models often share one payload format.

| Table | Key columns | Constraints and notes |
|---|---|---|
| measurement_type | id, code, value_kind (numeric, boolean, text, enum), canonical_unit, category (register, interval, event, status, diagnostic) | The MDMS's own vocabulary. No vendor field names. |
| decoder_definition | id, organization_id NULL, manufacturer_id, name, protocol (lorawan, nb_iot...), description | One logical payload format. |
| decoder_version | id, decoder_definition_id, version, protocol_version, status (draft, validated, published, retired), spec_hash, published_at, published_by | UNIQUE (decoder_definition_id, version). Immutable once published: no updates to it, its frames or its outputs. |
| decoder_frame | id, decoder_version_id, selector (fPort plus optional discriminator such as first byte), length_rule (exact, min, max), layout (jsonb) | One row per frame type. `layout`: field offsets and lengths (byte or bit), data types, byte order, scaling and transformations, conditional rules, repeated groups. Validated against a JSON Schema before a version can move to `validated`. UNIQUE (decoder_version_id, selector). |
| decoder_frame_output | id, decoder_frame_id, field_key, measurement_type_id, register_code NULL, output_kind (reading, measurement, event) | Maps a decoded field to MDMS vocabulary, with real foreign keys. |
| decoder_test_case | id, decoder_definition_id, selector, payload_hex, expected_output (jsonb), source_note | Real sample payloads with expected results. Reusable across versions. |
| decoder_test_run | id, decoder_version_id, decoder_test_case_id, run_at, passed, actual_output (jsonb), difference (jsonb), engine_version | Which immutable version was tested and its result. A version can be published only if its latest run of every test case passed. |
| decoder_assignment | id, organization_id NULL, meter_model_id, meter_id NULL, protocol_version NULL, decoder_version_id, valid_during | Pins a **published version**. EXCLUDE (meter_model_id, meter_id, protocol_version, valid_during &&) with NULLs treated as values, so two active assignments for the same key are impossible. |

**Deterministic decoder selection**, first match wins: (1) assignment for this meter; (2) assignment for the meter's model and its reported or recorded protocol version; (3) assignment for the model with no protocol version. Within that version the frame is chosen by selector. No match or no frame means `decoded_message.outcome = no_decoder` or `no_frame`, and the raw message waits for reprocessing. `decoded_message` records which rule selected the version.

### H. Meter data

| Table | Key columns | Constraints and notes |
|---|---|---|
| raw_message | id, organization_id, integration_id, received_at, transmitted_at NULL, source_message_id, external_device_ref, fport, payload (bytea), network_metadata (jsonb), resolved_meter_id NULL, resolution_status | Append-only. UNIQUE (integration_id, source_message_id) for deduplication. Partitioned by received_at. Hex is derived from payload, so it can't drift. |
| decoded_message | id, organization_id, raw_message_id, decoder_version_id NULL, selection_basis, decoded_at, outcome (ok, partial, failed, no_decoder, no_frame), output (jsonb), evidence (jsonb: per field offset, raw hex, transformation, result), is_current | Reprocessing adds a row and moves `is_current`. It never overwrites an earlier interpretation. |
| meter_reading | id, organization_id, meter_id, meter_register_id, decoded_message_id NULL, measured_at, measured_at_basis (device_clock, profile_offset, network_time, received_time), transmitted_at, received_at, value, unit, source (reported, manual, estimated), quality_status, superseded_by NULL | The meter is the source identity. No installation column. |
| reading_attribution | id, organization_id, meter_reading_id, installation_id NULL, basis (within_installation, late_upload_after_removal, clock_suspect, manual_decision), confidence (high, medium, low, unresolved), attributed_at, superseded_by NULL | Records which installation a reading belongs to, and why. A late upload after removal is attributed by measured time with its basis recorded. A suspect clock gives `unresolved` rather than a silent guess. |
| measurement | id, organization_id, meter_id, decoded_message_id, measurement_type_id, measured_at, measured_at_basis, value_numeric, value_text | Battery, temperature, signal and other non-register values. |
| meter_event | id, organization_id, meter_id, decoded_message_id, event_type, state (raised, cleared, momentary), occurred_at, received_at | What the device reported. Not an alarm. |
| consumption_interval | id, organization_id, meter_id, meter_register_id, installation_id, period (tstzrange), volume, unit, method (reported_profile, register_difference, estimated), quality_status | Never spans two installations. |
| consumption_interval_source | consumption_interval_id, meter_reading_id, reading_measured_at, role (start, end, profile_value) | Real referential integrity to source readings. `reading_measured_at` is carried because the readings table is partitioned by time. |
| data_quality_result | id, organization_id, subject_type, subject_id, rule_code, rule_version, outcome (pass, warn, fail), details (jsonb), evaluated_at | Flags stay with the data. Nothing is dropped. |

### I. Later phases (listed only)

`alarm`, `tariff`, `prepaid_account`, `credit_transaction` (immutable ledger), `payment`, `command_request`, `command_attempt` (requested → authorized → submitted → acknowledged → confirmed / failed / expired / indeterminate).

## 5. How the invariants map to constraints

| Invariant | Enforced by |
|---|---|
| Tenant boundary | organization_id NOT NULL, composite FKs, RLS, custody-based visibility for meters |
| Meter number unique per organization | EXCLUDE on meter_custody (organization_id, meter_number, valid_during) |
| Ownership history kept | meter_ownership and meter_custody effective-dated, no overlaps |
| No overlapping installations | EXCLUDE on meter_installation |
| History not deleted | No DELETE grant on history tables for the app role |
| Identity uniqueness | EXCLUDE per namespace and scope on device_identity and integration_registration |
| Raw traceable | raw_message append-only, integration_id + source_message_id |
| Decoder reproducible | published decoder_version immutable, decoded_message names version and selection basis |
| Decoder not ambiguous | EXCLUDE on decoder_assignment |
| Separate timestamps | measured_at, transmitted_at, received_at, plus measured_at_basis |
| Attribution explicit | reading_attribution with basis and confidence |
| Derived provenance | consumption_interval_source, method, quality_status |
| Replacement keeps history | readings tied to meter and register, installation by attribution |

## 6. Decisions on v0.1 open questions (agreed 2026-12-18)

| # | Question | Decision |
|---|---|---|
| Q1 | Shared manufacturer catalog? | Yes. Shared platform catalog, with optional organization-specific entries. |
| Q2 | Globally unique device identities? | Not universally. Uniqueness depends on identity type and namespace. Messages are resolved within their integration context. |
| Q3 | Store installation on readings? | The meter stays the source identity. Installation attribution is recorded separately with provenance (`reading_attribution`). |
| Q4 | TimescaleDB or PostgreSQL? | Start with PostgreSQL. Choose native partitioning or TimescaleDB later, based on expected ingestion volume and query needs. |

## 7. Design scope vs implementation scope (proposal)

Everything above is the **design scope**, so later stages don't force a redesign. Implementation is staged so the first meter is processed early.

| Stage | Builds | Done when |
|---|---|---|
| 1a. First meter end to end | organization, app_user, membership, role (minimal), audit_log; manufacturer, meter_model, meter_model_register, measurement_type; meter, meter_register, meter_custody; identity_namespace, device_identity; integration, integration_registration; decoder catalog with test runs and assignment; raw_message, decoded_message, meter_reading, measurement, meter_event | A real sample payload is received, resolved to a meter, decoded by a published definition with evidence, and visible as history. |
| 1b. Deployment | site, service_point, meter_position, meter_installation, installation_register_value, reading_attribution, inventory tables, meter_ownership | A meter can be bought, stocked, installed, replaced, and its readings attributed to service points. |
| 1c. Service & quality | customer, service_account, service_agreement, zone and DMA memberships, consumption_interval and sources, data_quality_result | Consumption per service point with quality flags, attributed to customers by period. |
| Later | network_node, network_connection, dma_boundary_measurement, alarms, prepaid, commands, tariffs | Designed above, built when needed. |
