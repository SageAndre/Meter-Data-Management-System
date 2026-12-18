# Relational Model v0.3 (draft for review)

Status: **draft v0.3**. Logical design only: no SQL, no migrations. Column lists show the important columns; every table also has the standard columns in section 2.

Companion documents:
- [decision-register.md](decision-register.md): approved, proposed, deferred and unresolved decisions
- [validation-scenarios.md](validation-scenarios.md): scenarios A to D walked through this model
- [implementation-stages.md](implementation-stages.md): revised staged implementation plan

## 1. What changed from v0.2

v0.3 keeps v0.2's foundations: composite tenant keys and RLS, effective dating with exclusion constraints, immutable published decoder versions, raw evidence kept separate from interpretation, and the meter as the source identity of a reading. Changes are focused corrections.

| # | Requirement | v0.3 change |
|---|---|---|
| M1 | Meters vs communication devices | New `communication_device_model`, `communication_device` and effective-dated `meter_communication_link`. Device identities (DevEUI, IMEI...) move from the meter to the communication device. Integrated devices are created and linked automatically when a delivery is received. |
| M2 | Measurement point | New `measurement_point`, independent of `service_point`. `meter_position` now belongs to a measurement point. `service_point_measurement` links them over time when there is a commercial relationship. |
| M3 | Source, control, attribution, access | Four separate concepts: source organization (on evidence), data controller (the tenant that holds the derived records), measurement attribution (`reading_attribution` names custody and installation), historical access (`data_access_grant`). Transfers create no implicit access. Late messages for a previous custodian's period go to them through an explicit `tenant_handover`. |
| M4 | Repeats and redelivery | Every delivery is kept (`integration_delivery`), every gateway observation is kept (`gateway_reception`), and one `raw_message` exists per distinct device transmission. `message_repeat_classification` separates device retransmission, repeated measurement and uncertain repeat. Transport redelivery is recorded on the delivery. The 60-second rule is a versioned policy applied only where enabled. |
| M5 | Historical identity resolution | `message_resolution` resolves a message at its best-quality event time through effective-dated links. Inside the uncertainty window of a link change the outcome is `ambiguous`, never "current meter". |
| M6 | Monthly consumption | New `consumption_period`, `estimation_request`, `consumption_release`, `consumption_release_item`, `consumption_release_item_source`, `release_impact`. Tolerances and limits live in versioned `policy` / `policy_version`, not in constraints. |
| M7 | Partitioning | Section 7 settles partition keys, composite primary keys, deduplication and foreign keys before any SQL. |
| M8 | Decoder assignment | Assignments are keyed on the communication device model and protocol version, with explicit scope (platform or tenant) and a computed non-null scope key. Fixed precedence; tenant definitions are usable only by their tenant. |
| I1 | Structured parties | New `party` and `party_role`. Manufacturer, supplier, asset owner and tenant are all parties. No free-text supplier or owner names. |
| I2 | Model and register consistency | Composite foreign keys force a meter's registers to belong to the meter's model. |
| I3 | Reproducible test suites | New `decoder_test_suite`, `decoder_test_suite_case`, `decoder_test_result`. Frozen suites; runs record suite, decoder version and engine version. |
| I4 | File-import provenance | New `import_file` and `import_record`. Each imported record becomes a delivery that points back to its file and line. |
| I5 | Receiving vs stock | `meter_delivery` and `meter_delivery_item` record receiving and acceptance. `inventory_movement` records physical stock movement only. |
| I6 | Uncertain dates and corrections | Installations carry date certainty and a recorded-time range. Corrections add a new version instead of editing. |
| I7 | Tenant isolation | Section 8 defines rules for users, workers and platform administrators, plus `support_access_grant`. |
| I8 | Current-status projections | `meter_current_state` and `communication_device_current_state` are rebuildable projections, never the source of truth. |
| I9 | Integration vs serviceability | `communication_device_model` records physical integration (integrated, plug-in module, external) separately from field serviceability. |

## 2. Conventions

| Convention | Rule |
|---|---|
| Primary keys | UUIDv7 `id`. High-volume partitioned tables use `(id, partition_key)` (section 7). |
| Tenant boundary | Tenant-owned tables have `organization_id NOT NULL`. References between tenant rows use composite keys `(organization_id, x_id)`. |
| Catalog rows | Shared catalog tables use `organization_id NULL` for platform entries and a value for a tenant's private entries. |
| Effective dating | `valid_during tstzrange` with `EXCLUDE USING gist` against overlaps. |
| Corrections | Tables that can be corrected carry `recorded_during tstzrange`. A correction closes the old row's recorded range and inserts a new row with `corrects_id` and `correction_reason`. Exclusion constraints apply only to currently recorded rows. |
| Time | `timestamptz` in UTC. Each time column has a stated meaning. Where accuracy varies, a `*_basis` or `*_quality` column records it. |
| No hard deletes | No DELETE grant on history or evidence tables for application roles. |
| Standard columns | `created_at`, `created_by`, `updated_at`, `updated_by`. |
| Code lists | Small lookup tables, so new values need no schema change. |
| Policies | Thresholds, windows, tolerances and limits are `policy_version` parameters, never CHECK constraints. Every calculation records the policy versions it used. |

## 3. Relationship diagrams

### 3.1 Parties, assets and communications

```mermaid
erDiagram
    PARTY ||--o{ PARTY_ROLE : plays
    PARTY ||--o| ORGANIZATION : "is tenant"
    PARTY ||--o| MANUFACTURER : "is manufacturer"
    MANUFACTURER ||--o{ METER_MODEL : makes
    MANUFACTURER ||--o{ COMMUNICATION_DEVICE_MODEL : makes
    METER_MODEL ||--o{ METER_MODEL_REGISTER : defines
    METER_MODEL ||--o{ METER : "instance of"
    METER ||--o{ METER_REGISTER : has
    METER_MODEL_REGISTER ||--o{ METER_REGISTER : "template for"
    COMMUNICATION_DEVICE_MODEL ||--o{ COMMUNICATION_DEVICE : "instance of"
    COMMUNICATION_DEVICE ||--o{ DEVICE_IDENTITY : "identified by"
    METER ||--o{ METER_COMMUNICATION_LINK : "linked over time"
    COMMUNICATION_DEVICE ||--o{ METER_COMMUNICATION_LINK : "linked over time"
    METER ||--o{ METER_OWNERSHIP : "owned over time"
    PARTY ||--o{ METER_OWNERSHIP : owns
    METER ||--o{ METER_CUSTODY : "custody over time"
    ORGANIZATION ||--o{ METER_CUSTODY : holds
    METER_DELIVERY ||--o{ METER_DELIVERY_ITEM : contains
    METER ||--o| METER_DELIVERY_ITEM : "received as"
    METER ||--o{ INVENTORY_MOVEMENT : moves
```

### 3.2 Measurement, deployment and commercial

```mermaid
erDiagram
    SITE ||--o{ MEASUREMENT_POINT : contains
    SITE ||--o{ SERVICE_POINT : contains
    MEASUREMENT_POINT ||--o{ METER_POSITION : has
    METER_POSITION ||--o{ METER_INSTALLATION : "over time"
    METER ||--o{ METER_INSTALLATION : "over time"
    SERVICE_POINT ||--o{ SERVICE_POINT_MEASUREMENT : "measured by"
    MEASUREMENT_POINT ||--o{ SERVICE_POINT_MEASUREMENT : measures
    CUSTOMER ||--o{ SERVICE_ACCOUNT : holds
    SERVICE_ACCOUNT ||--o{ SERVICE_AGREEMENT : covers
    SERVICE_POINT ||--o{ SERVICE_AGREEMENT : "over time"
    DMA ||--o{ DMA_BOUNDARY_MEASUREMENT : bounded
    MEASUREMENT_POINT ||--o{ DMA_BOUNDARY_MEASUREMENT : "counts as"
```

### 3.3 Data pipeline, decoding and release

```mermaid
erDiagram
    INTEGRATION ||--o{ INTEGRATION_DELIVERY : receives
    IMPORT_FILE ||--o{ IMPORT_RECORD : contains
    IMPORT_RECORD ||--o| INTEGRATION_DELIVERY : "delivered as"
    RAW_MESSAGE ||--o{ INTEGRATION_DELIVERY : "delivered by"
    RAW_MESSAGE ||--o{ GATEWAY_RECEPTION : "heard by"
    RAW_MESSAGE ||--o{ MESSAGE_REPEAT_CLASSIFICATION : classified
    RAW_MESSAGE ||--o{ MESSAGE_RESOLUTION : "resolved by"
    METER_COMMUNICATION_LINK ||--o{ MESSAGE_RESOLUTION : via
    RAW_MESSAGE ||--o{ DECODED_MESSAGE : "decoded as"
    DECODER_VERSION ||--o{ DECODED_MESSAGE : produced
    DECODER_DEFINITION ||--o{ DECODER_VERSION : versions
    DECODER_VERSION ||--o{ DECODER_FRAME : frames
    DECODER_VERSION ||--o{ DECODER_ASSIGNMENT : "assigned via"
    DECODER_TEST_SUITE ||--o{ DECODER_TEST_RUN : "run as"
    DECODER_VERSION ||--o{ DECODER_TEST_RUN : tested
    DECODED_MESSAGE ||--o{ METER_READING : yields
    METER_REGISTER ||--o{ METER_READING : "read from"
    METER_READING ||--o{ READING_ATTRIBUTION : attributed
    CONSUMPTION_PERIOD ||--o{ CONSUMPTION_RELEASE : released
    CONSUMPTION_RELEASE ||--o{ CONSUMPTION_RELEASE_ITEM : contains
    CONSUMPTION_RELEASE_ITEM ||--o{ CONSUMPTION_RELEASE_ITEM_SOURCE : "based on"
    METER_READING ||--o{ CONSUMPTION_RELEASE_ITEM_SOURCE : "used by"
    ESTIMATION_REQUEST ||--o| METER_READING : "approved as"
    POLICY ||--o{ POLICY_VERSION : versions
```

## 4. Tables

Tables unchanged from v0.2 are listed briefly. New or changed tables state the business need they serve.

### A. Organization, access and parties

| Table | Key columns | Constraints and notes |
|---|---|---|
| party **(new)** | id, organization_id NULL, party_kind (company, public_body, person), legal_name, registration_number | **Need:** manufacturers, suppliers, asset owners and tenants are all real-world parties. One structure replaces free-text names. NULL organization_id = platform-known party (e.g. a manufacturer). |
| party_role **(new)** | party_id, role (manufacturer, supplier, asset_owner, network_operator, installer), valid_during | **Need:** one party can be both manufacturer and supplier, or become a supplier later. |
| organization | id, party_id, name, organization_type, status | Changed: a tenant is a party, so a tenant can own assets as a party. UNIQUE (party_id). |
| app_user, membership, role, permission, role_permission, membership_role | as v0.2 | |
| support_access_grant **(new)** | id, organization_id, platform_user_id, reason, scope, valid_during, approved_by | **Need:** platform staff must not see tenant data by default (section 8). A time-boxed grant approved by the tenant is the only way in. |
| audit_log | as v0.2 | Append-only. Records actor kind (user, worker, platform_admin). |

### B. Sites, measurement points and service points

| Table | Key columns | Constraints and notes |
|---|---|---|
| site, zone, dma | as v0.2 | |
| measurement_point **(new)** | id, organization_id, site_id NULL, code, purpose (customer_consumption, bulk_supply, dma_boundary, network_monitoring, check, irrigation), location, status | **Need:** water is measured at places that have no customer or account (bulk inlets, DMA boundaries, monitoring points). Consumption, quality and releases attach here. UNIQUE (organization_id, code). |
| meter_position | id, organization_id, measurement_point_id, position_role (primary, check, parallel), status | Changed: belongs to a measurement point. Still the physical slot only. |
| service_point | id, organization_id, site_id, reference_number, service_type, status | Unchanged meaning: the commercial supply point. Can exist without metering. |
| service_point_measurement **(new)** | id, organization_id, service_point_id, measurement_point_id, role (billing, sub_meter, check), valid_during | **Need:** links the commercial supply point to where it is measured, over time. EXCLUDE overlapping `billing` links per service point. |
| service_point_zone, service_point_dma | as v0.2 | |
| dma_boundary_measurement | id, organization_id, dma_id, measurement_point_id, direction, valid_during | Changed: references the measurement point instead of the meter position. |
| network_node, network_connection | as v0.2 | Designed, not built (deferred). |

### C. Customer and service

customer, service_account, service_agreement: as v0.2. Agreements reference the service point; consumption reaches them through `service_point_measurement`.

### D. Asset catalog and physical meters

| Table | Key columns | Constraints and notes |
|---|---|---|
| manufacturer | id, party_id, organization_id NULL, status | Changed: a catalog profile of a party with the manufacturer role. |
| meter_model | id, organization_id NULL, manufacturer_id, model_code, integrated_comm_model_id NULL | Changed: `integrated_comm_model_id` names the communication module built into this model, so receiving can create and link it automatically. UNIQUE (manufacturer_id, model_code). UNIQUE (id, ...) for composite FKs. |
| meter_model_register | id, meter_model_id, register_code, measurement_type_id, unit, digits, decimals, rollover_value, flow_direction | UNIQUE (meter_model_id, register_code). UNIQUE (id, meter_model_id) for the composite FK below. |
| capability, meter_model_capability, meter_capability_override | as v0.2 | |
| meter | id, model_id, manufacturer_serial | Physical asset only. `model_id` cannot change after creation (a wrong model is corrected by a recorded correction, which re-creates registers). UNIQUE (model_id, manufacturer_serial). UNIQUE (id, model_id). Status moved to history and projection. |
| meter_register | id, meter_id, meter_model_id, meter_model_register_id, multiplier, valid_during | Changed: FK (meter_id, meter_model_id) → meter (id, model_id) **and** FK (meter_model_register_id, meter_model_id) → meter_model_register (id, meter_model_id). A register can only come from the meter's own model. |
| meter_ownership | id, meter_id, owner_party_id, valid_during, transfer_reference | Changed: owner is a party. EXCLUDE overlap per meter. |
| meter_custody | id, organization_id, meter_id, meter_number, valid_during, transfer_id NULL | As v0.2. EXCLUDE overlap per meter; EXCLUDE (organization_id, meter_number) overlap. |
| meter_status_history | as v0.2 | Physical lifecycle only. |

### D2. Receiving and stock

| Table | Key columns | Constraints and notes |
|---|---|---|
| meter_delivery | id, organization_id, supplier_party_id, purchase_reference, delivered_at, received_by | Changed: supplier is a party. A receiving event, not a stock movement. |
| meter_delivery_item **(new)** | id, organization_id, delivery_id, meter_id, outcome (accepted, rejected, returned_to_supplier), inspection_note | **Need:** acceptance and rejection are commercial facts about a delivery, separate from where a meter physically is. UNIQUE (meter_id): a meter is received once. |
| stock_location | as v0.2 | |
| inventory_movement | id, organization_id, meter_id, movement_type (put_away, transfer, issue_to_installer, return_from_field, write_off), from_location_id NULL, to_location_id NULL, occurred_at, related_installation_id NULL | Changed: physical moves only. Acceptance creates the first `put_away` movement in the same transaction. |

### E. Communication devices and identities

| Table | Key columns | Constraints and notes |
|---|---|---|
| communication_device_model **(new)** | id, organization_id NULL, manufacturer_id, model_code, technology (lorawan, nb_iot, lte_m, wmbus...), physical_integration (integrated, plug_in_module, external), field_serviceable (bool), identity_namespaces | **Need:** the radio, not the meter, sends payloads and carries the DevEUI or IMEI. `physical_integration` says how it is attached. `field_serviceable` says whether it can be replaced or repaired independently of the meter. An integrated module may still be serviceable, and an external one may not be. |
| communication_device **(new)** | id, comm_model_id, manufacturer_serial NULL, firmware_version | **Need:** a module can move between meters, fail, or be replaced while the meter stays. |
| meter_communication_link **(new)** | id, recorded_by_organization_id, meter_id, communication_device_id, channel (primary, secondary), link_basis (factory_integrated, field_fitted, external_attached), valid_during, valid_from_certainty, recorded_during, corrects_id NULL | **Need:** the effective-dated fact of which device reported for which meter. EXCLUDE (communication_device_id, valid_during &&) and EXCLUDE (meter_id, channel, valid_during &&), current rows only. An asset-registry fact, not tenant data: readable by every tenant that has or had custody of the meter, so a tenant can resolve a late message against link history from before its own custody. |
| identity_namespace | as v0.2 | Now attached to communication device models. |
| device_identity | id, communication_device_id, namespace_id, scope_ref_id, identity_value, valid_during | Changed: belongs to the communication device. EXCLUDE (namespace_id, scope_ref_id, identity_value, valid_during &&). |
| integration, integration_registration | as v0.2, plus integration_type `tenant_handover` | `integration_registration` references `device_identity`. A `tenant_handover` integration has no external endpoint; it receives handover copies only. |

**Routine workflow:** receiving a meter whose model has an integrated communication model creates the meter, the communication device, its identities (from the delivery file) and a `factory_integrated` link in one transaction. Nobody registers devices meter by meter. Field-fitted and external devices are linked when installed.

### F. Installation

| Table | Key columns | Constraints and notes |
|---|---|---|
| meter_installation | id, organization_id, meter_id, meter_position_id, valid_during, installed_certainty (exact, day, estimated, unknown), removed_certainty, evidence_source, recorded_during, corrects_id NULL, correction_reason | Changed: date certainty and correction versioning. EXCLUDE per meter and per position, current rows only. |
| installation_register_value | as v0.2 | |

### G. Ingestion evidence

| Table | Key columns | Constraints and notes |
|---|---|---|
| import_file **(new)** | id, organization_id, integration_id, file_name, sha256, byte_size, storage_uri, format, uploaded_by, uploaded_at, parser_policy_version_id | **Need:** imported data must be traceable to the exact file. The file itself is kept in object storage. UNIQUE (integration_id, sha256) prevents silent double import. |
| import_record **(new)** | id, organization_id, import_file_id, record_number, raw_record, outcome (accepted, rejected, duplicate), error | **Need:** every line of a file is accounted for, including rejected ones. UNIQUE (import_file_id, record_number). |
| integration_delivery **(new)** | id, received_at, organization_id, integration_id, transport_message_id, envelope (jsonb or bytea, exactly as received), import_record_id NULL, raw_message_id, raw_message_received_at, delivery_class (first, transport_redelivery) | **Need:** keep every delivery exactly as received, including redeliveries from the network server or broker. Partitioned. |
| raw_message | id, received_at, organization_id, integration_id, external_device_ref, fport, payload (bytea), frame_counter NULL, transmitted_at NULL, network_time NULL, payload_sha256 | Changed: one row per distinct device transmission. `received_at` = first delivery. Source organization = `organization_id` (the integration owner). Partitioned. |
| message_dedup_key **(new)** | integration_id, dedup_key, raw_message_id, raw_message_received_at | **Need:** a global uniqueness guarantee that partitioned tables cannot give (section 7). PK (integration_id, dedup_key). The key is the transport message id where the integration provides one, else device ref + frame counter + payload hash. |
| gateway_reception **(new)** | id, raw_message_id, raw_message_received_at, organization_id, gateway_ref, gateway_time NULL, rssi, snr, channel, delivery_id | **Need:** each gateway that heard the uplink is an observation in its own right, used for radio health and for time quality. Partitioned. |
| message_repeat_classification **(new)** | id, organization_id, raw_message_id, raw_message_received_at, related_raw_message_id, classification (device_retransmission, repeated_measurement, uncertain_repeat, distinct), policy_version_id, basis (jsonb), classified_at, superseded_by NULL | **Need:** "same content again" has different meanings that change consumption. See rules below. |
| message_resolution **(new)** | id, organization_id, raw_message_id, raw_message_received_at, communication_device_id NULL, link_id NULL, meter_id NULL, event_time, event_time_basis (device_clock, gateway_time, network_time, received_time), event_time_quality (trusted, probable, uncertain), outcome (resolved, ambiguous, unresolved), policy_version_id, resolved_at, superseded_by NULL | **Need:** which meter produced a message is decided from history, not from today's links. Replaces v0.2's `raw_message.resolved_meter_id`. |

**Repeat classification rules**
- **Transport redelivery:** the same delivery arrives again (same transport message id, or same dedup key). It is stored as an `integration_delivery` with `delivery_class = transport_redelivery` pointing at the existing raw message. No new raw message.
- **Device retransmission:** the device sent the same uplink again (for example a confirmed-uplink retry with the same frame counter, or a profile-defined repeat). A separate raw message, classified `device_retransmission`, produces no new readings.
- **Repeated measurement:** a different transmission carries a measurement already held (for example overlapping interval profiles). Readings are linked as repeats instead of duplicated.
- **Uncertain repeat:** the evidence can't decide. Kept and flagged for review; it doesn't count twice.
- **60-second rule:** for profiles where the `repeat_matching` policy is enabled, the same device, identical payload and a received-time gap of 60 seconds or less (the policy parameter) is classified `device_retransmission`. Outside the window, or in profiles where it is not enabled, identical content is `uncertain_repeat` unless another rule decides. The policy is attached per decoder definition or protocol profile.

**Resolution rules**
- The event time is the best available: device clock if its quality is trusted, else earliest gateway time, else network time, else received time.
- The uncertainty window is the event time widened by the `identity_resolution` policy for that basis (e.g. received_time only → `max_delivery_delay`).
- If the device has exactly one link covering the whole window, the outcome is `resolved` to that link's meter. If a link change falls inside the window, the outcome is `ambiguous` and the message is held for review. It is never assigned to the newer meter by default.
- Re-resolution, such as after a link correction, adds a row and supersedes the old one.

### H. Decoding catalog

| Table | Key columns | Constraints and notes |
|---|---|---|
| measurement_type, decoder_definition, decoder_version, decoder_frame, decoder_frame_output | as v0.2 | `decoder_definition.organization_id NULL` = shared, set = tenant-private. Published versions are immutable. |
| decoder_test_case | id, decoder_definition_id, selector, payload_hex, expected_output, source_note, status (draft, frozen) | Changed: frozen cases cannot change. A correction is a new case. |
| decoder_test_suite **(new)** | id, decoder_definition_id, suite_version, status (draft, frozen), frozen_at | **Need:** "tested" must mean a known, reproducible set of cases. UNIQUE (decoder_definition_id, suite_version). |
| decoder_test_suite_case **(new)** | suite_id, test_case_id | PK both. Only frozen cases join a frozen suite. |
| decoder_test_run | id, decoder_version_id, suite_id, engine_version, run_at, outcome (passed, failed) | Changed: names the suite and engine version. |
| decoder_test_result **(new)** | run_id, test_case_id, passed, actual_output, difference | Per case result. |
| decoder_assignment | id, scope (platform, tenant), organization_id NULL, comm_model_id, protocol_version_key, meter_model_key, meter_id NULL, decoder_version_id, valid_during, scope_key (computed, NOT NULL) | Redesigned (M8). `protocol_version_key` and `meter_model_key` use `'*'` for "any", never NULL. `scope_key` = scope + organization + comm model + protocol key + meter model key + meter. EXCLUDE (scope_key, valid_during &&). |

**Assignment rules**
- A platform assignment can reference only shared definitions. A tenant assignment can reference shared definitions or that tenant's own definitions. A tenant definition is never visible to, or assignable by, another tenant.
- The referenced version must be `published`, with a passing run of the definition's latest frozen suite.
- **Precedence** (first match wins): tenant + meter → tenant + exact protocol + exact meter model → tenant + exact protocol → tenant + any protocol → platform + exact protocol + exact meter model → platform + exact protocol → platform + any protocol.
- `decoded_message.selection_basis` records which precedence level matched.

### I. Meter data

| Table | Key columns | Constraints and notes |
|---|---|---|
| decoded_message | id, received_at, organization_id, raw_message_id, decoder_version_id, selection_basis, decoded_at, outcome, output, evidence, is_current | As v0.2. Partitioned by the raw message's received_at. |
| meter_reading | id, received_at, organization_id, meter_id, meter_register_id, decoded_message_id NULL, estimation_request_id NULL, measured_at, measured_at_basis, measured_at_quality, value, unit, source (reported, manual, estimated), quality_status, superseded_by NULL, repeat_of_reading_id NULL | Changed: time quality, estimation link, repeat link. Rows are never updated except `superseded_by`. Partitioned by received_at. |
| reading_attribution | id, organization_id, meter_reading_id, reading_received_at, custody_id, installation_id NULL, measurement_point_id NULL, basis (within_installation, late_upload_after_removal, other_custodian_period, clock_suspect, manual_decision), confidence, attributed_at, superseded_by NULL | Changed: names the custody period (M3) and measurement point. `installation_id` is only set for the tenant's own installations. |
| measurement, meter_event | as v0.2, plus received_at partition key | |
| consumption_interval, consumption_interval_source | as v0.2 | Analytics intervals. Not used for releases. |
| data_quality_result | as v0.2 | Records `policy_version_id`. |

### J. Monthly consumption and release

| Table | Key columns | Constraints and notes |
|---|---|---|
| policy **(new)** | id, organization_id NULL, policy_type (boundary_tolerance, estimation_limit, repeat_matching, identity_resolution, clock_validity...), code | **Need:** operational rules change over time and differ per tenant or profile. |
| policy_version **(new)** | id, policy_id, version, parameters (jsonb, schema-validated), valid_during, status (draft, active, retired) | Immutable once active. Every calculation records the version it used. EXCLUDE overlapping active versions per policy. |
| consumption_period **(new)** | id, organization_id, label (e.g. 2027-01), period (tstzrange, built from the tenant's local calendar), time_zone, status (open, closing, released) | **Need:** a monthly window that consumption is reported against. UNIQUE (organization_id, label). |
| estimation_request **(new)** | id, organization_id, consumption_period_id, measurement_point_id, meter_register_id, reason (missing_reading, clock_anomaly, meter_fault), method, proposed_value, proposed_at_time, policy_version_id, status (requested, approved, rejected, withdrawn), requested_by, decided_by, decided_at, decision_note | **Need:** estimates are decisions with an approver, not silent calculations. Approval creates one `meter_reading` with `source = estimated`. |
| consumption_release **(new)** | id, organization_id, consumption_period_id, release_number, status (released, superseded), released_at, released_by, supersedes_release_id NULL, engine_version, policy_versions (jsonb list of ids) | **Need:** the immutable record of what was officially released. UNIQUE (consumption_period_id, release_number). No updates except `status` to `superseded` when a later release supersedes it. |
| consumption_release_item **(new)** | id, organization_id, release_id, measurement_point_id, meter_register_id, service_point_id NULL, service_agreement_id NULL, start_value, end_value, volume, unit, method (actual, estimated, mixed), quality_class | **Need:** the released numbers themselves, stored as values, so later reprocessing can't change them. Immutable. |
| consumption_release_item_source **(new)** | release_item_id, meter_reading_id, reading_received_at, role (start, end, estimate) | Pins the exact reading rows used. |
| release_impact **(new)** | id, organization_id, release_item_id, cause (decoder_reprocessing, attribution_change, installation_correction, late_message), detected_at, new_volume, difference, status (open, accepted_for_correction, dismissed), decided_by | **Need:** when later evidence would change a released number, someone has to see and decide. A correction is a new release that supersedes, never an edit. |

### K. Current-status projections

| Table | Key columns | Notes |
|---|---|---|
| meter_current_state **(new)** | meter_id (PK), organization_id, inventory_status, operational_status, current_installation_id, current_comm_device_id, stock_location_id, last_reading_at, communication_condition, projected_from_event_at | **Need:** fast "where is it now and is it reporting" queries without scanning history. |
| communication_device_current_state **(new)** | communication_device_id (PK), organization_id, current_meter_id, service_status, last_message_at, last_gateway_ref | Same need, for devices. |

Projections are written in the same transaction as the history row that changes them (except `communication_condition`, `last_*`, which the analytics worker updates). They can be truncated and rebuilt from history at any time. Reports about the past always read history, never projections.

### L. Later phases (listed only)

alarm, tariff, prepaid_account, credit_transaction, payment, command_request, command_attempt.

## 5. Data ownership, attribution and access (M3)

| Concept | Meaning | Where it lives |
|---|---|---|
| Source organization | The tenant whose integration received the evidence | `raw_message.organization_id`, `integration_delivery.organization_id` |
| Data controller | The tenant that holds the derived records (decoded messages, readings) | The derived rows' `organization_id`, always equal to the source organization |
| Measurement attribution | Which custody period, installation and measurement point a reading belongs to | `reading_attribution.custody_id`, `installation_id`, `measurement_point_id` |
| Historical access | Who else may read records for a meter and a data period | `data_access_grant` |

| Table | Key columns | Notes |
|---|---|---|
| meter_transfer **(new)** | id, meter_id, from_organization_id, to_organization_id, effective_at, agreement_reference, late_message_policy (handover_to_previous, retain_with_receiver), history_sharing (none, summary, full) | **Need:** a transfer is a business event with terms. It closes and opens custody and records what each side may see. Visible to both parties. |
| tenant_handover **(new)** | id, meter_transfer_id, from_organization_id, to_organization_id, source_raw_message_id, source_received_at, target_delivery_id, handed_over_at | **Need:** a late message that belongs to the previous custodian's period is passed to them explicitly, with provenance, instead of being re-labelled or shared by a silent cross-tenant reference. Visible to both parties. |
| data_access_grant **(new)** | id, grantor_organization_id, grantee_organization_id, meter_id, data_period (tstzrange), access_level (read_summary, read_full), valid_during, basis (transfer, contract, regulator), meter_transfer_id NULL, approved_by | **Need:** cross-tenant visibility only through explicit, time-boxed, audited grants. |

Rules:
- A transfer never re-labels existing rows. Each tenant keeps its own evidence and derived records.
- `meter_custody`, `meter_transfer` and `meter_communication_link` rows are readable by both parties to the transfer, so either side can see whose period a timestamp falls in and which meter a device served. These are physical and custody facts, not measurement data. All other rows follow tenant RLS.
- RLS lets a tenant read a row when it is the row's `organization_id`, or when an active `data_access_grant` covers the meter and the row's measured period.
- A late message is always stored by the receiving tenant (source organization). If resolution puts its event time inside the previous custodian's period, the receiver's `reading_attribution` records that custody with basis `other_custodian_period` and no installation. The receiver's own reports exclude it.
- With `handover_to_previous` (proposed default), the platform creates a `tenant_handover` and delivers a copy to the previous custodian through its `tenant_handover` integration. The previous custodian decodes and attributes it to its own installation, entirely within its tenant. The copy names the source tenant and message, so the evidence chain stays complete.
- With `retain_with_receiver`, nothing is copied. The previous custodian sees it only if the transfer terms created a grant.
- `history_sharing` decides whether the new custodian gets a grant over the previous period. The default is `none`.

## 6. Database constraints versus transactional business rules

### 6.1 Enforced by the database

| Rule | Mechanism |
|---|---|
| Tenant references can't cross tenants | Composite FKs `(organization_id, id)` |
| Tenant reads isolated | RLS on `organization_id` plus grant predicate |
| A register belongs to the meter's model | Composite FKs on `meter_register` |
| A meter is in one place at a time; one meter per position | EXCLUDE on current `meter_installation` rows |
| A device links to one meter at a time; one device per meter channel | EXCLUDE on current `meter_communication_link` rows |
| Custody and ownership don't overlap; meter numbers unique per tenant at a time | EXCLUDE on `meter_custody`, `meter_ownership` |
| Identities unique within namespace and scope | EXCLUDE on `device_identity`, `integration_registration` |
| No ambiguous decoder assignment | EXCLUDE on `decoder_assignment.scope_key` |
| A meter is received once; a file imported once per integration | UNIQUE on `meter_delivery_item.meter_id`, `import_file (integration_id, sha256)` |
| A transmission is stored once | PK on `message_dedup_key` |
| One current decoding per raw message | Partial unique index on `decoded_message (raw_message_id) WHERE is_current` |
| Evidence and history are never deleted | No DELETE grant for application roles |
| Published versions, frozen suites, active policies, releases and release items are immutable | Trigger that rejects UPDATE except the allowed status transition |

### 6.2 Enforced in transactions (application services)

| Rule | Why not a constraint |
|---|---|
| Receiving an integrated meter creates device, identities and link | Multi-table workflow |
| Acceptance creates the first stock movement | Workflow |
| Installation needs the meter in stock, issued, or in a removal transaction; removal returns it to a location | State-machine across tables |
| An integrated, non-serviceable device link ends only when the meter is retired or replaced | Depends on model attributes and lifecycle |
| A decoder version can be published only with a passing run of the latest frozen suite | Depends on other rows' history |
| Assignment scope rules (platform → shared only; tenant → shared or own) | Cross-catalog check (could become a trigger) |
| Repeat classification, the 60-second rule, identity resolution | Policy-driven, versioned |
| Boundary tolerance, estimation limits, clock validity | Versioned policies |
| Estimate approval by an authorized role; estimates create readings | Workflow with permissions |
| Release snapshots values; release impact detection | Workflow |
| Transfers close/open custody and create grants per the transfer terms; late-message handover | Workflow |
| Corrections close the old recorded range and insert the new row; downstream re-attribution | Workflow |
| Projections updated with the history change | Same transaction, rebuildable |

## 7. Partitioning, uniqueness and foreign keys (M7)

1. **Which tables:** only high-volume evidence and data tables are partition-ready: `integration_delivery`, `raw_message`, `gateway_reception`, `decoded_message`, `meter_reading`, `measurement`, `meter_event`. Everything else is a normal table.
2. **Partition key is received time, not measured time.** Device clocks can be wrong by years. Partitioning by measured time would scatter bad rows into odd partitions and fail for missing partitions. Received time is set by us and always valid. Queries by measured time use indexes on `(meter_register_id, measured_at)`.
3. **Composite primary keys:** PostgreSQL requires a partitioned table's primary key and unique constraints to include the partition key. These tables use PK `(id, received_at)`.
4. **Foreign keys to partitioned tables** must reference the full key. Child rows therefore carry the parent's partition key (`raw_message_received_at`, `reading_received_at`). This is why those columns appear above.
5. **Global uniqueness** (deduplication) can't be enforced inside a partitioned table. `message_dedup_key` is a normal table whose PK gives the guarantee. The insert into it and the raw message happen in one transaction.
6. **Exclusion constraints** are only used on non-partitioned tables, so no partitioning limit applies to them.
7. **Day one:** Q4 stands (start with plain PostgreSQL). Keys are partition-ready from the start, so turning on native partitioning or TimescaleDB later changes no foreign keys.
8. **RLS** works on partitioned tables; policies are defined on the parent.

## 8. Tenant isolation for users, workers and administrators (I7)

| Actor | Rule |
|---|---|
| Users | Act in one organization per request through a membership. The API sets the tenant context; RLS applies. Permissions come from membership roles. |
| Tenant workers (decoding, attribution, quality, releases) | Run per job with one tenant context set. Same RLS as users. No bypass. |
| Ingestion router | A dedicated database role that can insert deliveries, raw messages, dedup keys and gateway receptions, and read integrations, registrations and identities. It sets the tenant from the receiving integration. It can't read readings or customers. |
| Platform catalog administrators | Edit shared catalog rows (`organization_id NULL`). No access to tenant rows. |
| Platform support staff | No tenant access by default. Access only through an approved, time-boxed `support_access_grant`, audited. |
| Migrations and operations | Run as the owner role outside the application. Never used by the API or workers. |
