# Stage 1a Physical Database Specification v0.1 (draft for review)

Status: **superseded by [v0.2](stage-1a-physical-spec-v0.2.md)** (returned for targeted revision 2026-12-19). Kept for traceability. Authorized by D-24/D-25 (relational model v0.3.1) and D-26 (decoding spec v1.0, including DF-P1).

This is a specification. It contains no SQL, no migrations and no deployment. Proposals made here are marked **PS-Pn** and are not decisions until approved (§12).

Scope: the Stage 1a tables in [implementation-stages.md](implementation-stages.md), with two adjustments:
- `decoder_frame` / `decoder_frame_output` are removed (DF-P1).
- One table is added for clock conventions (PS-P4).

Stage 1a covers controlled registration of meters and communication devices, then receiving, correlating, resolving and decoding real payloads into readings with full evidence. There are no sites, installations, customers, procurement or stock.

## 1. Platform baseline

| Item | Choice | Why |
|---|---|---|
| Database | PostgreSQL 18 | Built-in `uuidv7()`, temporal `WITHOUT OVERLAPS` keys, `sha256()`, mature RLS. Released 2025-09-25. |
| Extensions | `btree_gist` only | Exclusion constraints that combine equality with range overlap. No TimescaleDB in 1a (D-08). |
| Identifiers | `uuid`, defaulting to `uuidv7()` | Time-ordered, so index locality is good. Safe to generate in the application or the database. Never a business identity (DevEUI and serials live in their own columns). |
| Instants | `timestamptz` everywhere | Device times as represented are kept inside the decoded output, never in a naive timestamp column. |
| Periods | `tstzrange`, `[)` bounds, CHECK not empty and lower bound not null | One convention for every effective-dated table. An open upper bound means current. |
| Exact numbers | `numeric` (no float) | Register values and scaled decimals must be exact (decoding spec: 28-digit decimals). |
| Payloads | `bytea` plus `sha256` (`bytea`, 32 bytes) | Original bytes kept. The hash supports correlation and verification. |
| Documents | `jsonb`, validated against the JSON Schemas in `docs/decoding/schema/` before insert | Decoder versions, decoded output, envelopes. |
| Enumerations | `text` + CHECK list (PS-P1) | Values can be added by a migration without enum-type rewrites. Values are listed per column below. |
| Database schemas | `tenancy`, `catalog`, `registry`, `ingest`, `decoding`, `observation`, `audit` | Mirrors the module boundaries of the modular monolith. |
| Time zone | Server and sessions run in UTC | Local times are a presentation concern. Clock conventions are data (§4.3). |

## 2. Roles, access and row-level security

| Database role | Used by | Rights |
|---|---|---|
| `mdms_owner` | Migrations only | Owns all objects. Never used by the application. |
| `mdms_app` | API and workers | SELECT/INSERT on all tables. UPDATE only where §8 allows. **No DELETE** on registry, evidence or history tables. Subject to RLS (`FORCE ROW LEVEL SECURITY` on every tenant table). |
| `mdms_ingest` | Integration adapters | INSERT into `ingest.integration_delivery`, `raw_message`, `gateway_reception`. Identity lookup only through a SECURITY DEFINER function that returns the matching registration for (integration, external_device_ref, time). It cannot read the registry tables directly. |
| `mdms_readonly` | Support and reporting, later | SELECT under RLS. |

**Session context** (set by the application per transaction): `app.org` (organization id from the authenticated membership), `app.user`, and `app.purpose` (reserved for Stage 1d grants; in 1a the only value is `own`).

| Class (v0.3.1 §6) | RLS rule in Stage 1a |
|---|---|
| Tenant evidence (T) | `organization_id = app.org` |
| Catalog (C) | Read: `organization_id IS NULL OR organization_id = app.org`. Write to platform rows (`organization_id IS NULL`) only with a platform-catalog permission, checked by the application and by a policy on `app.platform_admin`. |
| Registry (R) | Read: rows of meters and devices in the tenant's current custody, plus the tenant's own custody rows, past and present. Written through registration functions that create registry and custody rows in one transaction. |

Grants, evidence sharing and cross-tenant views come in Stage 1d. The 1a policies are written so that 1d adds grant conditions without changing the tenant conditions.

## 3. Common column patterns

| Pattern | Columns | Rule |
|---|---|---|
| Tenant key | `organization_id uuid NOT NULL` | Every tenant table has UNIQUE (organization_id, id), so children reference (organization_id, parent_id) with composite FKs. Children can't point across tenants. |
| Effective dating | `valid_during tstzrange NOT NULL` | Non-overlap by `WITHOUT OVERLAPS` key, or by EXCLUDE where a condition (current versions only) applies. |
| Bitemporal correction | `recorded_at timestamptz NOT NULL DEFAULT now()`, `corrects_id` or `superseded_by` | A correction is a new row. The old row is marked superseded, never edited in content. |
| Partition-ready evidence | PK (id, received_at) or (id, recorded_at) | Children carry the parent's time column for the FK (`raw_message_received_at`, `reading_recorded_at`). |
| Provenance | `created_by uuid` (app_user), with an `audit_log` entry | Registry and catalog changes. Evidence rows are provenance in themselves. |

## 4. Tables

Notation: **PK** primary key, **FK** foreign key (→), **UQ** unique, **EX** exclusion or `WITHOUT OVERLAPS`, **CK** check. Types are omitted where obvious (`id uuid`, `*_at timestamptz`, `*_id uuid`).

### 4.1 Tenancy and audit (`tenancy`, `audit`)

| Table | Columns | Keys and constraints |
|---|---|---|
| party | id, organization_id NULL, party_kind (company, public_body, person), legal_name text, registration_number text NULL, created_at | PK id. NULL organization_id = platform-known party (for example a manufacturer). |
| organization | id, party_id, name, status (active, suspended, closed), default_time_zone text (IANA name), created_at | PK id. UQ party_id. FK party. `default_time_zone` is for display and reported dates only, never for decoding. |
| app_user | id, identity_provider, identity_provider_subject, email, display_name, status (invited, active, disabled), created_at | PK id. UQ (identity_provider, identity_provider_subject). Platform-level. Authentication is by OIDC; no passwords are stored. |
| membership | id, organization_id, user_id, status (invited, active, suspended, ended), valid_during | PK id. UQ (organization_id, id). FK user. EX (organization_id, user_id, valid_during WITHOUT OVERLAPS). |
| role | id, organization_id NULL, code, name | PK id. UQ (coalesce(organization_id, platform), code). NULL = platform role. |
| permission | id, code (e.g. `meter.register`, `decoder.approve`, `user.manage`) | PK id. UQ code. |
| role_permission | role_id, permission_id | PK both. |
| membership_role | organization_id, membership_id, role_id | PK (membership_id, role_id). Composite FK (organization_id, membership_id) → membership. The site scope from v0.3 is deferred to 1b (no sites in 1a). |
| audit_log | id, occurred_at, organization_id NULL, actor_user_id NULL, actor_kind (user, system, integration), action, entity_schema, entity_table, entity_id, before jsonb NULL, after jsonb NULL, reason text NULL, request_id | PK (id, occurred_at). Append-only: INSERT only for `mdms_app`. |

Creating users (OR-01): an administrator with `user.manage` invites a user, which creates an `app_user` and a `membership`, and assigns roles. The first sign-in through OIDC binds the provider subject.

### 4.2 Catalog (`catalog`)

| Table | Columns | Keys and constraints |
|---|---|---|
| manufacturer | id, party_id, organization_id NULL, status (active, retired) | PK id. FK party. UQ (party_id, coalesce(organization_id)). |
| measurement_type | id, code, value_kind (numeric, boolean, text, enum), canonical_unit text NULL, category (register, interval, event, status, diagnostic, signal) | PK id. UQ code. The MDMS's own vocabulary. Decoder output mappings must name a code from here. |
| capability, meter_model_capability | as v0.3 | |
| communication_device_model | id, organization_id NULL, manufacturer_id, model_code, technology (lorawan, nb_iot, lte_m, wmbus, other), physical_integration (integrated, plug_in_module, external), field_serviceable bool, application_protocols text[] | PK id. UQ (manufacturer_id, model_code). |
| meter_model | id, organization_id NULL, manufacturer_id, model_code, integrated_comm_model_id NULL, serial_format_pattern text NULL, serial_normalization_rule jsonb (trim, case, keep_leading_zeros, strip_chars) | PK id. UQ (manufacturer_id, model_code). UQ (id, ...) for composite FKs. `serial_normalization_rule` is data (P-28/U-08), never code. |
| meter_model_register | id, meter_model_id, register_code, measurement_type_id, unit text, digits int NULL, decimals int NULL, rollover_value numeric NULL, flow_direction (forward, reverse, net, none) | PK id. UQ (meter_model_id, register_code). UQ (id, meter_model_id). |
| identity_namespace | id, code, identity_type, uniqueness_scope (global, manufacturer, integration, organization), format_pattern text, normalization (upper_hex, digits, none) | PK id. UQ code. Seed rows: `lorawan_dev_eui`, `imei`, `iccid`, `vendor_device_ref`, `payload_meter_address` (P-28: an in-payload address is its own namespace). |
| policy | id, organization_id NULL, policy_type (transmission_correlation, identity_resolution, clock_validity, delivery_delay, reading_creation), code | PK id. UQ (coalesce(organization_id), policy_type, code). |
| policy_version | id, policy_id, version int, parameters jsonb (validated per policy_type), valid_during, status (draft, active, retired), approved_by NULL, approved_at NULL | PK id. UQ (policy_id, version). EX (policy_id, valid_during) among `active` rows. Immutable once active (§8). |
| clock_convention **(new, PS-P4)** | id, organization_id NULL, scope (meter_model, meter, communication_device_model, communication_device), meter_model_id / meter_id / communication_device_model_id / communication_device_id (exactly one, CK), clock_source (meter, communication_device), convention (utc, fixed_offset, named_zone, unknown_unverified), utc_offset interval NULL, time_zone text NULL (IANA), basis (documented, inferred, assumed), basis_note, valid_during, created_by | PK id. CK: fixed_offset ⇒ utc_offset set; named_zone ⇒ time_zone set. EX one convention per (scope target, clock_source, organization scope) per period. Implements decoding spec §7.2 and P-30. DF-U3's answer is a row here, not a schema change. |

**Decoding catalog.** DF-P1 applies: frames, fields and outputs live inside the version document.

| Table | Columns | Keys and constraints |
|---|---|---|
| decoder_definition | id, organization_id NULL, key text, name, manufacturer_id, payload_protocol_key text, description, created_by | PK id. UQ (coalesce(organization_id), key). |
| decoder_version | id, decoder_definition_id, version text (semver), format_version text ('1.0'), document jsonb, content_sha256 bytea, status (draft, tested, approved, retired) (PS-P2), authored_by, tested_run_id NULL, approved_by NULL, approved_at NULL, retired_at NULL, retire_reason NULL | PK id. UQ (decoder_definition_id, version). UQ (decoder_definition_id, content_sha256). CK approved_by ≠ authored_by. CK the document validates against `decoder-definition.schema.json` (application check at insert, recorded in an audit entry). From `tested` on, document and hash are immutable (§8). |
| decoder_assignment | as v0.3.1 §4F: id, scope (platform, tenant), organization_id NULL, meter_id NULL, meter_model_key, comm_model_key, application_protocol_key, protocol_version_key, selector_key, firmware_key, decoder_version_id, valid_during, specificity (generated), scope_key (generated, NOT NULL), reason, created_by | PK id. EX (scope_key, valid_during). CK every `*_key` NOT NULL (`'*'` = any). CK the referenced version is `approved`. Rollback = a new row (§9 of decoding spec). |
| decoder_test_case | id, decoder_definition_id, vector_id text, revision int, vector jsonb (validated against `test-vector.schema.json`), source_kind (sample_record, document, constructed), status (draft, frozen) | PK id. UQ (decoder_definition_id, vector_id, revision). |
| decoder_test_suite, decoder_test_suite_case | as v0.3 | Frozen suites immutable. |
| decoder_test_run | id, decoder_version_id, content_sha256, suite_id, engine_version, run_at, outcome (passed, failed) | PK id. |
| decoder_test_result | run_id, test_case_id, passed bool, actual jsonb, difference jsonb NULL | PK (run_id, test_case_id). |

"Active" and "superseded" (decoding spec §9) are derived from assignments, not stored as status (PS-P2).

### 4.3 Registry (`registry`)

| Table | Columns | Keys and constraints |
|---|---|---|
| meter | id, model_id, manufacturer_serial_as_printed, manufacturer_serial_normalized, registered_via (manual, registration_file), registration_reference text NULL, import_record_id NULL, registered_by_organization_id, registered_by_user_id, registered_at | PK id. UQ (model_id, manufacturer_serial_normalized). UQ (id, model_id). |
| meter_register | id, meter_id, meter_model_id, meter_model_register_id, multiplier numeric DEFAULT 1, valid_during | PK id. FK (meter_id, meter_model_id) → meter (id, model_id). FK (meter_model_register_id, meter_model_id) → meter_model_register (id, meter_model_id). |
| communication_device | id, comm_model_id, manufacturer_serial_normalized NULL, registered_at, registered_by_organization_id | PK id. |
| communication_device_firmware | id, communication_device_id, firmware_version text NULL, payload_format_version text NULL, basis (factory, reported_by_device, field_update), valid_during, recorded_at | PK id. EX (communication_device_id, valid_during WITHOUT OVERLAPS). |
| device_identity | id, communication_device_id, namespace_id, scope_ref_id uuid NULL, identity_value text (normalized per namespace), valid_during | PK id. EX (namespace_id, coalesce(scope_ref_id), identity_value, valid_during). |
| meter_custody | id, organization_id, meter_id, meter_number text, valid_during, transfer_id NULL (Stage 1d) | PK id. EX (meter_id, valid_during). EX (organization_id, meter_number, valid_during). |

**Registration** (one transaction, through a function): normalize the serial with the model rule, refuse on UQ conflict and return the existing meter id, create `meter` + `meter_register` rows from the model's registers + `meter_custody`. For integrated models, also create the `communication_device`, its `device_identity` rows and a `factory_integrated` link. An identity conflict refuses the whole registration. Registration files go through `import_file` / `import_record`, with one outcome per line.

### 4.4 Tenant links (`registry`, class T)

| Table | Columns | Keys and constraints |
|---|---|---|
| meter_communication_link | id, organization_id, meter_id, communication_device_id, channel text DEFAULT 'primary', link_basis (factory_integrated, field_fitted, manual_assertion), valid_during, recorded_at, corrects_id NULL, superseded_by NULL | PK id. EX (organization_id, communication_device_id, valid_during) and EX (organization_id, meter_id, channel, valid_during), both among current rows (`superseded_by IS NULL`). Period within the tenant's custody: transactional check. |

### 4.5 Ingestion and correlation (`ingest`)

| Table | Columns | Keys and constraints |
|---|---|---|
| integration | id, organization_id, integration_type (chirpstack_v3, chirpstack_v4, mqtt_generic, http_webhook, file_import, manual) (P-31, U-11), name, config jsonb (no secrets), secret_ref text NULL, max_delivery_delay interval (U-06), status | PK id. UQ (organization_id, id). |
| integration_registration | id, organization_id, integration_id, device_identity_id, external_device_ref text, valid_during, closed_reason NULL | PK id. Composite FK (organization_id, integration_id). EX (integration_id, external_device_ref, valid_during). A closed registration is never reopened (§8). |
| import_file | id, organization_id, integration_id NULL, purpose (meter_registration, payload_history), file_name, sha256, byte_size, storage_uri, format, uploaded_by, uploaded_at, parser_policy_version_id NULL | PK id. UQ (organization_id, purpose, sha256) refuses silent double import. |
| import_record | id, organization_id, import_file_id, record_number int, raw_record text, outcome (accepted, rejected, duplicate), error text NULL, created_entity_id NULL | PK id. UQ (import_file_id, record_number). |
| integration_delivery | id, received_at, organization_id, integration_id, transport_message_id text NULL, envelope jsonb (exactly as received; `bytea` if not JSON), envelope_format, envelope_sha256, import_record_id NULL, redelivery_of_delivery_id NULL, redelivery_of_received_at NULL | PK (id, received_at). UQ (organization_id, id, received_at). |
| raw_message | id, received_at, organization_id, delivery_id, ordinal smallint, integration_id, external_device_ref text, fport int NULL, payload bytea, payload_sha256, frame_counter bigint NULL, network_time NULL, confirmed_uplink bool NULL, adapter_version text | PK (id, received_at). UQ (delivery_id, received_at, ordinal). Composite FK (organization_id, delivery_id, received_at) → integration_delivery. CK octet_length(payload) ≤ 512 (decoding spec limit; longer payloads are stored in the delivery and the raw message is marked by the adapter as `oversize`, PS-P5). |
| gateway_reception | id, raw_message_id, raw_message_received_at, organization_id, gateway_ref text, gateway_time NULL, rssi smallint NULL, snr numeric(5,2) NULL, frequency_hz bigint NULL, data_rate text NULL, channel int NULL | PK (id, raw_message_received_at). Composite FK → raw_message. Gateway location is not copied out of the envelope. |
| physical_transmission | as v0.3.1 §4E | PK id. Per-device advisory lock while correlating (v0.3.1 §11). |
| transmission_observation | as v0.3.1 §4E | Partial UQ (physical_transmission_id) WHERE is_representative AND superseded_by IS NULL. |
| message_resolution | as v0.3.1 §4E, with resolution_basis limited to (own_link, manual) in 1a | Partial UQ (raw_message_id, raw_message_received_at) WHERE superseded_by IS NULL. |

### 4.6 Decoding results (`decoding`)

| Table | Columns | Keys and constraints |
|---|---|---|
| decoded_message | id, raw_message_received_at, organization_id, raw_message_id, decoder_version_id NULL, content_sha256 NULL, engine_version, frame_id text NULL, outcome (decoded, decoded_with_warnings, no_frame, ambiguous_decoder, ambiguous_frame, pending_resolution, payload_invalid, engine_error), output jsonb (validated against `decoded-output.schema.json`), selection jsonb, decoded_at, is_current bool, reprocess_batch_id NULL | PK (id, raw_message_received_at). Composite FK → raw_message. Partial UQ (raw_message_id, raw_message_received_at) WHERE is_current. Rows are never edited except moving `is_current` on reprocessing. |

### 4.7 Observations (`observation`)

| Table | Columns | Keys and constraints |
|---|---|---|
| meter_reading | id, recorded_at, organization_id, meter_id, meter_register_id, observation_kind ('electronic' only in 1a), decoded_message_id, decoded_received_at, output_ref text (path of the observation in the decoded output), measured_at, measured_earliest, measured_latest, measured_at_basis (meter_clock, gateway_time, network_time, received_time) (TS-P1), clock_quality (ok, convention_unknown, deviation_exceeds_policy, not_applicable), received_at, value numeric, unit text, quality_status (accepted, suspect, rejected), superseded_by NULL | PK (id, recorded_at). Composite FK → decoded_message. FK meter_register (meter_id must match: CK through a composite FK on (meter_register_id, meter_id)). CK earliest ≤ measured_at ≤ latest. |
| measurement | id, recorded_at, organization_id, meter_id, decoded_message_id, decoded_received_at, output_ref, measurement_type_id, measured_at, measured_earliest, measured_latest, measured_at_basis, clock_quality, value_numeric NULL, value_text NULL, value_bool NULL, unit text NULL, superseded_by NULL | PK (id, recorded_at). CK exactly one value column set. Battery, temperature, flow, signal and other non-register values. |
| meter_event | id, recorded_at, organization_id, meter_id, decoded_message_id, decoded_received_at, output_ref, event_type text (from measurement_type category event), state (raised, cleared, momentary), occurred_at, occurred_at_basis, received_at, superseded_by NULL | PK (id, recorded_at). |
| measurement_repeat | as v0.3.1 §4G | |

**Time columns and TS-P1.** `measured_at_basis` records which clock placed the value. This supports TS-P1 (plot by meter time, fall back to gateway time when the clock check fails) without making it a constraint, so the rule stays policy (`reading_creation`, `clock_validity`) until approved. The raw device time as represented, the applied convention and the deviation are kept in `decoded_message.output.timestamps[]`.

## 5. Partitioning

Following D-08 (plain PostgreSQL first, decide on real volume), **evidence tables are created as ordinary tables with partition-ready keys** in 1a:
- `integration_delivery`, `raw_message` and `gateway_reception` are keyed on `received_at`.
- `decoded_message` is keyed on the raw message's `received_at`.
- `meter_reading`, `measurement`, `meter_event` and `audit_log` are keyed on `recorded_at`.

Sample volume for scale: the busiest sample device produced about 11,000 uplinks a year. 10,000 such devices would be about 110 million raw messages a year, which a plain table can hold but which makes partition maintenance attractive. **PS-P3:** create these tables as monthly range-partitioned tables from the first migration instead, because converting a large live table later needs a rewrite. This is a decision for you.

## 6. Indexes (beyond keys)

| Table | Index | Serves |
|---|---|---|
| raw_message | (organization_id, integration_id, external_device_ref, received_at) | Resolution and per-device history |
| raw_message | (organization_id, payload_sha256, received_at) | Correlation candidates |
| gateway_reception | (raw_message_id, raw_message_received_at); (organization_id, gateway_ref, raw_message_received_at) | Signal per uplink; per-gateway health |
| message_resolution | (organization_id, meter_id, event_time) WHERE current | Messages per meter |
| decoded_message | partial on (raw_message_id) WHERE is_current | Current decoding |
| meter_reading | (organization_id, meter_register_id, measured_at) WHERE superseded_by IS NULL | Usage plots by meter time (TS-P1) |
| measurement | (organization_id, meter_id, measurement_type_id, measured_at) | Battery and other trends |
| decoder_assignment | GiST on valid_during, plus btree on (meter_model_key, selector_key) | Selection |
| device_identity | (namespace_id, identity_value) | Registration conflict checks |

## 7. Database versus application enforcement (Stage 1a subset of v0.3.1 §12)

| Rule | Where |
|---|---|
| Tenant references stay within a tenant | Composite FKs |
| Tenant isolation | RLS, FORCE on tenant tables |
| One meter per model and normalized serial | UQ |
| Registers from the meter's own model | Composite FKs |
| Identity unique per namespace and scope over time | EX |
| No overlapping custody, firmware, links (current), memberships, registrations | EX / WITHOUT OVERLAPS |
| One representative per transmission; one current decoding; one current resolution | Partial UQ |
| Approver differs from author | CK on decoder_version |
| Assignments point only at approved versions | Trigger |
| Serial normalization, duplicate warnings, registration transaction | Application function |
| Link within custody | Transactional check |
| Correlation, counter epochs, suppression (U-01, U-09) | Policy-driven worker |
| Resolution with `max_delivery_delay` (U-06) | Worker, integration setting |
| Decoder selection and ambiguity | Engine |
| Timestamp normalization and clock checks | Generic step, `clock_convention` + `clock_validity` policy |

## 8. Immutability and deletion

| Object | Allowed after creation |
|---|---|
| integration_delivery, raw_message, gateway_reception, decoded_message (except `is_current`), audit_log, import_file, import_record (except outcome while processing) | Nothing |
| decoder_version from `tested` | Status to `approved` / `retired` and the approval columns; document and hash never |
| frozen test cases and suites, test runs and results | Nothing |
| policy_version from `active` | Status to `retired` |
| meter_reading, measurement, meter_event, transmission_observation, message_resolution, links | Only `superseded_by` |
| integration_registration once closed | Nothing (never reopened) |
| Effective-dated rows | Closing an open period (upper bound from NULL to a value), with an audit entry |

Enforced by BEFORE UPDATE triggers that allow only the listed column changes, and by no DELETE grant for `mdms_app` on any table in this specification. Test data and tenants are removed only by `mdms_owner` outside the application.

## 9. Mapping to Stage 1a acceptance criteria

| # | Criterion | Supported by |
|---|---|---|
| 1 | Manual and file registration; duplicates refused with reason | meter UQ, device_identity EX, import_record outcome, registration function |
| 2 | Two manufacturers' real payloads kept as delivered, with gateway receptions | integration_delivery, raw_message, gateway_reception |
| 3 | Resolution at event time, or ambiguous/unresolved with reason | integration_registration, meter_communication_link, message_resolution |
| 4 | Decoded by the selected published decoder with evidence | decoder_assignment, decoder_version, decoded_message.output |
| 5 | Readings history with measured, received, recorded times | meter_reading, measurement |
| 6 | Duplicates correlated, legitimate repeats kept | physical_transmission, transmission_observation, measurement_repeat |
| 7 | Late message not attributed to a newly linked meter | message_resolution against link periods, max_delivery_delay |
| 8 | Reprocessing creates new results without changing old ones | decoded_message.is_current, superseded_by, §8 |
| 9 | No manufacturer-specific code | All supplier knowledge in catalog rows and decoder documents |
| 10 | Tenant isolation through API and SQL | RLS with FORCE, composite FKs, a second test tenant |

## 10. Changes against v0.3.1 and the stage plan

| Change | Basis |
|---|---|
| `decoder_frame`, `decoder_frame_output` not created | DF-P1, approved (D-26) |
| `decoder_version` holds `document` + `content_sha256`; status values from the decoding spec | D-26, PS-P2 |
| `clock_convention` added | Decoding spec §7.2, P-30, PS-P4 |
| `membership_role.site_id` deferred to 1b | No sites in 1a |
| `measured_at_basis` and `clock_quality` on observations | Decoding spec §7.3, TS-P1 |

## 11. Open decisions and their effect on Stage 1a

| ID | Question | Blocks the schema? |
|---|---|---|
| U-01 / P-26 | 60-second retransmission rule | No: policy data |
| U-06 / P-27 | Starting max delivery delay | No: integration setting |
| U-07 | Ownership required at registration | No: ownership is not in 1a |
| U-08 / P-28 | Serial normalization | No: model data |
| U-09 / P-29 | Probable correlations suppress readings | No: policy data |
| U-11 / P-31 | Adapter code per envelope format | No; affects the `integration_type` list |
| DF-U3 | Clock convention value | No: a `clock_convention` row |
| DF-U6 | Who approves decoders | No: roles and permissions data |
| TS-P1 | Usage on meter time with fallback | No: policy; the columns support either answer |
| OR-Q1..Q5 | Client login, utility meter, online rule, staging, metering hierarchy | No for 1a. They change later stages, unless the client view moves into 1a (OR-Q4). |

All of these must be answered before go-live configuration, not before the physical design.

## 12. Proposals in this document (need approval)

| ID | Proposal |
|---|---|
| PS-P1 | Enumerations as `text` + CHECK rather than PostgreSQL enum types |
| PS-P2 | decoder_version stores draft/tested/approved/retired; active and superseded derived from assignments |
| PS-P3 | Evidence and observation tables monthly range-partitioned from the first migration (instead of plain tables) |
| PS-P4 | New `clock_convention` table (meter model, meter, comm model, comm device scopes) |
| PS-P5 | Payloads over 512 bytes kept in the delivery, raw message marked oversize, not decoded |
| PS-P6 | PostgreSQL 18 as the minimum version; database schemas per module; UUIDv7 keys |
