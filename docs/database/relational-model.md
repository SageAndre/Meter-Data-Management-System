# Relational Model v0.1 (draft for review)

Status: **draft**. This is the logical table design: tables, keys, relationships and constraints. It is not SQL yet. Column lists show the important columns only; every table also gets the standard columns below.

## 1. Conventions that apply to every table

| Convention | Rule |
|---|---|
| Primary keys | `id` UUID (time-ordered, UUIDv7). Never a business value such as a DevEUI or serial number. |
| Tenant boundary | Every tenant-owned table has `organization_id NOT NULL`. |
| Same-tenant references | Foreign keys between tenant tables are composite `(organization_id, x_id)`, so a row can never point at another organization's row (INV-01, INV-13). |
| Tenant isolation | Shared schema plus PostgreSQL Row-Level Security on `organization_id`, as a second line of defence behind the application. |
| History | Effective-dated rows use a `valid_during tstzrange` column. Overlaps are blocked with `EXCLUDE USING gist` constraints. |
| No hard deletes | Operational records are closed, retired or superseded, never deleted through normal workflows (INV-04). |
| Standard columns | `created_at`, `created_by`, `updated_at`, `updated_by`. |
| Timestamps | `timestamptz` everywhere, stored in UTC. Device time and ingestion time are separate columns (INV-08). |
| Catalog tables | Small code lists (`*_type`, `*_status`) are lookup tables, so new values need no schema change. |

## 2. Table groups at a glance

| # | Group | Tables | Phase |
|---|---|---|---|
| A | Organization & Access | organization, app_user, membership, role, permission, role_permission, membership_role, audit_log | 1 |
| B | Geography & Network | site, zone, dma, service_point, meter_position, service_point_zone, service_point_dma | 1 |
| C | Customer & Service | customer, service_account, service_agreement | 1 |
| D | Asset & Inventory | manufacturer, meter_model, capability, meter_model_capability, meter, meter_capability_override, meter_delivery, stock_location, inventory_movement, meter_status_history | 1 |
| E | Installation & Identity | meter_installation, device_identity | 1 |
| F | Integration | integration, integration_registration | 1 |
| G | Decoding catalog | measurement_type, decoder_definition, decoder_version, decoder_frame, decoder_test_case, meter_model_decoder | 1 |
| H | Meter data | raw_message, decoded_message, meter_reading, measurement, meter_event, consumption_interval, data_quality_result | 1 |
| I | Operations & Commercial | alarm, tariff, prepaid_account, credit_transaction, payment, command_request, command_attempt | later |

## 3. Core relationships

```mermaid
erDiagram
    ORGANIZATION ||--o{ SITE : manages
    ORGANIZATION ||--o{ CUSTOMER : serves
    ORGANIZATION ||--o{ METER : holds
    ORGANIZATION ||--o{ INTEGRATION : configures
    SITE ||--o{ SERVICE_POINT : contains
    SERVICE_POINT ||--o{ METER_POSITION : has
    METER_POSITION ||--o{ METER_INSTALLATION : "over time"
    METER ||--o{ METER_INSTALLATION : "over time"
    CUSTOMER ||--o{ SERVICE_ACCOUNT : holds
    SERVICE_ACCOUNT ||--o{ SERVICE_AGREEMENT : covers
    CUSTOMER ||--o{ SERVICE_AGREEMENT : party
    SERVICE_POINT ||--o{ SERVICE_AGREEMENT : "over time"
    MANUFACTURER ||--o{ METER_MODEL : makes
    METER_MODEL ||--o{ METER : "instance of"
    METER ||--o{ DEVICE_IDENTITY : "identified by"
    DEVICE_IDENTITY ||--o{ INTEGRATION_REGISTRATION : "registered in"
    INTEGRATION ||--o{ INTEGRATION_REGISTRATION : hosts
    INTEGRATION ||--o{ RAW_MESSAGE : receives
    RAW_MESSAGE ||--o{ DECODED_MESSAGE : "decoded as"
    DECODER_VERSION ||--o{ DECODED_MESSAGE : produced
    DECODED_MESSAGE ||--o{ METER_READING : yields
    DECODED_MESSAGE ||--o{ MEASUREMENT : yields
    DECODED_MESSAGE ||--o{ METER_EVENT : yields
```

## 4. Tables

### A. Organization & Access

| Table | Key columns | Constraints and notes |
|---|---|---|
| organization | id, name, organization_type, status | Root of the tenant boundary. |
| app_user | id, email, display_name, identity_provider_subject, status | Platform-level, not tenant-owned. Identity comes from the OIDC provider. |
| membership | id, organization_id, user_id, status, valid_during | UNIQUE (organization_id, user_id). A user reaches an organization only through a membership. |
| role | id, organization_id NULL, code, name | NULL organization_id = platform-defined role. |
| permission | id, code | e.g. `meter.install`, `decoder.publish`. |
| role_permission | role_id, permission_id | PK (role_id, permission_id). |
| membership_role | membership_id, role_id, site_id NULL | Optional site scope for a role. |
| audit_log | id, organization_id, actor_user_id, action, entity_type, entity_id, before, after, occurred_at | Append-only. Covers INV-10. |

### B. Geography & Network

| Table | Key columns | Constraints and notes |
|---|---|---|
| site | id, organization_id, code, name, site_type, location (geometry), status | UNIQUE (organization_id, code). |
| zone | id, organization_id, code, name | UNIQUE (organization_id, code). |
| dma | id, organization_id, code, name | Independent of sites: a DMA can span sites. |
| service_point | id, organization_id, site_id, reference_number, service_type, location, status | UNIQUE (organization_id, reference_number). Can exist with no meter and no customer. |
| meter_position | id, organization_id, service_point_id, position_role (primary, check, bulk, sub, irrigation...), parent_position_id NULL, status | The slot a meter fills. `parent_position_id` expresses bulk → downstream metering. |
| service_point_zone | organization_id, service_point_id, zone_id, valid_during | EXCLUDE overlapping periods for the same (service_point, zone). |
| service_point_dma | organization_id, service_point_id, dma_id, flow_role (inflow, outflow, consumer), valid_during | EXCLUDE overlapping periods for the same (service_point, dma). |

### C. Customer & Service

| Table | Key columns | Constraints and notes |
|---|---|---|
| customer | id, organization_id, customer_reference, customer_type, name, contact (jsonb), status | UNIQUE (organization_id, customer_reference). |
| service_account | id, organization_id, account_number, holder_customer_id, payment_mode (prepaid, postpaid), status | UNIQUE (organization_id, account_number). Prepaid is an attribute, not a separate model (decision 10). |
| service_agreement | id, organization_id, customer_id, service_account_id, service_point_id, valid_during, status | EXCLUDE overlapping active agreements on the same service_point. Moving out closes the range; nothing is deleted. |

### D. Asset & Inventory

| Table | Key columns | Constraints and notes |
|---|---|---|
| manufacturer | id, organization_id NULL, name, status | See open question Q1 (shared catalog). |
| meter_model | id, manufacturer_id, model_code, name, nominal_diameter, register_unit, register_digits, register_decimals | UNIQUE (manufacturer_id, model_code). Register digits let analytics detect rollover without vendor logic. |
| capability | id, code | e.g. `cumulative_volume`, `interval_profile`, `battery`, `leak_flag`, `valve_control`, `prepaid`, `lorawan`, `nb_iot`. |
| meter_model_capability | meter_model_id, capability_id | What the model declares. |
| meter | id, organization_id, meter_number, model_id, manufacturer_serial, asset_owner_organization_id, inventory_status, operational_status, firmware_version, received_at, delivery_id | UNIQUE (organization_id, meter_number). UNIQUE (model_id, manufacturer_serial). Internal id is never the DevEUI. |
| meter_capability_override | organization_id, meter_id, capability_id, enabled, valid_during | Per-device deviations from the model. |
| meter_delivery | id, organization_id, supplier_name, delivery_reference, delivered_at | A batch of purchased meters. |
| stock_location | id, organization_id, name, location_type (warehouse, vehicle, workshop) | |
| inventory_movement | id, organization_id, meter_id, movement_type, from_location_id, to_location_id, occurred_at | Append-only stock history. |
| meter_status_history | id, organization_id, meter_id, status_kind (inventory, operational), from_status, to_status, reason, occurred_at | Physical lifecycle trail. Communication condition is **not** stored here (INV-12). |

### E. Installation & Identity

| Table | Key columns | Constraints and notes |
|---|---|---|
| meter_installation | id, organization_id, meter_id, meter_position_id, valid_during, initial_register_value, final_register_value, register_unit, removal_reason, status | EXCLUDE (meter_id WITH =, valid_during WITH &&): one place at a time (INV-03). EXCLUDE (meter_position_id WITH =, valid_during WITH &&): one meter per position at a time. Several meters on one service point = several positions. |
| device_identity | id, organization_id, meter_id, identity_type (dev_eui, imei, iccid, manufacturer_ref, external_id), identity_value, valid_during | EXCLUDE (identity_type WITH =, identity_value WITH =, valid_during WITH &&) **across all organizations**, so an incoming uplink resolves to exactly one meter. See Q2. |

### F. Integration

| Table | Key columns | Constraints and notes |
|---|---|---|
| integration | id, organization_id, integration_type (chirpstack, the_things_stack, mqtt, http_webhook, vendor_api, file_import, manual), name, config (jsonb), secret_ref, status | Secrets are referenced, never stored in plain text. Manual field reads come in through a `manual` integration, so they follow the same pipeline. |
| integration_registration | id, organization_id, device_identity_id, integration_id, external_device_ref, valid_during | Covers moving devices between network servers. |

### G. Decoding catalog (the configurable engine)

| Table | Key columns | Constraints and notes |
|---|---|---|
| measurement_type | id, code, value_kind (numeric, boolean, text, enum), canonical_unit, category (register, interval, event, status, diagnostic) | The MDMS's own vocabulary, e.g. `cumulative_volume`, `battery_voltage`, `leak_indicator`. Decoders map onto it. No vendor field names here. |
| decoder_definition | id, organization_id NULL, manufacturer_id, name, protocol (lorawan, nb_iot...), description | One logical decoder, e.g. "Vendor X LoRaWAN payload". |
| decoder_version | id, decoder_definition_id, version, protocol_version, status (draft, published, retired), spec_hash, published_at, published_by | Immutable once published. Corrections are a new version. UNIQUE (decoder_definition_id, version). |
| decoder_frame | id, decoder_version_id, fport, discriminator (optional match rule, e.g. first byte), layout (jsonb) | One row per fPort/frame type. `layout` holds the field list (offset, length, type, endianness, scale, measurement_type, enum map). Its exact format is step 3. |
| decoder_test_case | id, decoder_definition_id, fport, payload_hex, expected_output (jsonb), source_note | A version can only be published if all test cases pass. |
| meter_model_decoder | id, meter_model_id, decoder_definition_id, firmware_range, valid_during, priority | Chooses the decoder by model and firmware/protocol version. |

### H. Meter data

| Table | Key columns | Constraints and notes |
|---|---|---|
| raw_message | id, organization_id, integration_id, received_at, device_time NULL, source_message_id, identity_type, identity_value, fport, payload (bytea), network_metadata (jsonb: gateways, RSSI, SNR, frame counter), resolved_meter_id NULL, processing_status | Append-only, never edited (INV-06). UNIQUE (integration_id, source_message_id) for deduplication. Partitioned by received_at. Hex is derived from payload, so it can't drift. |
| decoded_message | id, organization_id, raw_message_id, decoder_version_id, decoded_at, outcome (ok, partial, failed), output (jsonb), evidence (jsonb: per field offset, raw hex, scale, result), is_current | 1:N per raw message for reprocessing (INV-07). Partial unique index: one `is_current` per raw_message. |
| meter_reading | id, organization_id, meter_id, decoded_message_id NULL, register_code, measured_at, ingested_at, value, unit, source (reported, manual, estimated), quality_status, superseded_by NULL | Register values only. Partitioned or hypertable on measured_at. Service point is found through the installation valid at measured_at (see Q3). |
| measurement | id, organization_id, meter_id, decoded_message_id, measurement_type_id, measured_at, value_numeric, value_text | Battery, temperature, signal and other non-register values. |
| meter_event | id, organization_id, meter_id, decoded_message_id, event_type, state (raised, cleared, momentary), occurred_at, reported_at | What the device said. Not an alarm. |
| consumption_interval | id, organization_id, meter_id, installation_id, period (tstzrange), volume, unit, method (reported_profile, register_difference, estimated), source_reading_ids, quality_status | Derived data keeps provenance (INV-09). Never spans two installations. |
| data_quality_result | id, organization_id, subject_type, subject_id, rule_code, rule_version, outcome (pass, warn, fail), details (jsonb), evaluated_at | Flags stay with the data. Nothing is dropped. |

### I. Later phases (listed only, designed later)

`alarm` (operational condition with open/acknowledged/closed lifecycle, owned by analytics), `tariff`, `prepaid_account`, `credit_transaction` (immutable ledger, INV-11), `payment`, `command_request`, `command_attempt` (requested → authorized → submitted → acknowledged → confirmed / failed / expired / indeterminate).

## 5. How the invariants map to constraints

| Invariant | Enforced by |
|---|---|
| INV-01, INV-13 tenant boundary | organization_id NOT NULL, composite FKs, RLS |
| INV-02 meter number unique | UNIQUE (organization_id, meter_number) |
| INV-03 no overlapping installations | EXCLUDE on meter_installation |
| INV-04 history not deleted | No DELETE grant on history tables for the app role |
| INV-06 raw traceable | raw_message append-only, integration_id + source_message_id |
| INV-07 decoder version | decoded_message.decoder_version_id NOT NULL, published versions immutable |
| INV-08 separate timestamps | measured_at / device_time vs received_at / ingested_at |
| INV-09 derived provenance | consumption_interval.method, source_reading_ids, quality_status |
| INV-12 comms vs physical | communication condition derived from data, never written to meter status |
| INV-14 replacement keeps history | readings tied to meter, service point via installation period |

## 6. Open questions for review

| # | Question | Recommendation |
|---|---|---|
| Q1 | Are manufacturers, meter models and decoder definitions a shared platform catalog, or owned per organization? | Shared platform catalog (NULL organization_id), maintained by us. An organization can add private entries. One decoder then serves every customer who buys that meter. |
| Q2 | Should device identities (e.g. DevEUI) be unique across the whole platform? | Yes, within their validity period. Otherwise an uplink can't be routed to one meter. |
| Q3 | Should a reading store the service point/installation it belongs to, or should that always be derived? | Store `meter_id` only as the truth, and derive the service point from installation periods. Add a cached installation_id later only if performance needs it. |
| Q4 | TimescaleDB hypertables or native PostgreSQL partitioning for raw messages and readings? | Decide in step 4. The logical design works with either. |
