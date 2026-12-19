# Stage 1a Physical Database Specification v0.2 (draft for approval)

Status: **approved 2026-12-19 (D-27), with DF-A1 (D-28).** Does not by itself authorize SQL, migrations or deployment. Supersedes [v0.1](stage-1a-physical-spec.md). Every change from v0.1 is traced to the [amendment register](stage-1a-physical-spec-v0.2-amendments.md) (§13).

This is a specification only. It contains no SQL, migrations or deployment, and authorizes none.

Authority:
- D-24/D-25: relational model v0.3.1.
- D-26: decoding spec v1.0, including DF-P1.
- Sage's review of v0.1 and the stated positions in amendment register §7.

Items not yet formally approved are listed in §14.

**Scope:** the Stage 1a tables of [implementation-stages.md](implementation-stages.md), with these adjustments:
- No `decoder_frame` / `decoder_frame_output` (DF-P1).
- Added: `clock_convention`, `tenancy.db_session`, `decoder_version_suite_qualification`.

## 1. Platform baseline

| Item | Choice | Ref |
|---|---|---|
| Database | PostgreSQL 18, minimum minor 18.1 or the latest 18.x at implementation, whichever is newer | PS-P6 |
| Extensions | `btree_gist` only. Hashes use built-in `sha256(bytea)`; keys use built-in `uuidv7()`. No pgcrypto, no TimescaleDB in 1a. | PS-P6, D-08 |
| Identifiers | `uuid` DEFAULT `uuidv7()`. Never a business identity. The all-zero UUID is reserved as the global scope sentinel and forbidden as an entity id (§3). | S-02 r2 |
| Instants | `timestamptz`. Server and sessions in UTC. | |
| Periods | `tstzrange` with `[)` bounds; CK `NOT isempty(p) AND lower(p) IS NOT NULL` | |
| Exact numbers | Unconstrained `numeric` with range CHECKs that reject, never round (§3.4) | R-02 r2 |
| Payloads and envelopes | `bytea` for the original bytes; `sha256` stored as `bytea` with CK `octet_length = 32` | C-03, C-04 |
| Documents | `jsonb`, validated against the JSON Schemas in `docs/decoding/schema/` before insert | |
| Enumerations | `text` + CHECK list | PS-P1 |
| Database schemas | `tenancy`, `catalog`, `registry`, `ingest`, `decoding`, `observation`, `audit` | PS-P6 |
| NULLs in keys | Every UQ that has a nullable column states `NULLS NOT DISTINCT` or is redesigned so the column is NOT NULL. Every EX uses only NOT NULL columns. | S-02 |

## 2. Security model

### 2.1 Roles

| Role | Login | Purpose and rights |
|---|---|---|
| `mdms_owner` | Migrations only | Owns tables. Never used at runtime. |
| `mdms_definer` | No | Owns the SECURITY DEFINER functions (§2.4). Holds only the table privileges those functions need. |
| `mdms_auth` | Yes | Authentication service. EXECUTE on `tenancy.open_session`, `tenancy.revoke_sessions`. No table access. |
| `mdms_app` | Yes | API and workers. Explicit per-table grants (§2.5). Owns nothing; no BYPASSRLS; not superuser. No DELETE anywhere in this spec. |
| `mdms_ingest` | Yes | Adapters. INSERT on integration_delivery, raw_message, gateway_reception. EXECUTE on `ingest.lookup_registration`. No SELECT on tenant or registry tables. |
| `mdms_readonly` | Yes | Later. SELECT under RLS. |

### 2.2 Verified tenant context (C-02)

- **`tenancy.db_session`** (non-partitioned):
  - Columns: token_hash bytea PK (SHA-256 of a 256-bit random token), user_id, organization_id, membership_id, purpose ('own' in 1a), issued_at, expires_at, revoked_at NULL, revoked_reason NULL.
  - Composite FK (organization_id, membership_id) → membership.
  - CK expires_at > issued_at, with a maximum lifetime set by policy.
- **`tenancy.open_session(user_id, organization_id, purpose)`**:
  - Executable by `mdms_auth` only.
  - Verifies the user is active and the membership is active now, then inserts the row.
  - Returns the raw token **once**. Only the hash is stored.
- **`tenancy.current_org()`** is STABLE SECURITY DEFINER with a fixed search_path:
  - It reads `current_setting('app.session_token', true)`, hashes it, and returns organization_id only if the session is unexpired, unrevoked, and its membership and user are still active.
  - It **fails closed**: any missing value, mismatch or error returns NULL.
  - `tenancy.current_user_id()` follows the same pattern.
- **Every RLS policy** uses `tenancy.current_org()`. No policy reads a plain `app.org` setting, so setting one has no effect.
- **Write isolation:** WITH CHECK `organization_id = tenancy.current_org()` on every tenant table.
- **Token handling:**
  - It is passed in memory and never in URLs.
  - It is set per transaction with `set_config('app.session_token', $1, true)` (transaction-local, a bound parameter, never interpolated).
  - It is excluded from application logs. `mdms_auth` and `mdms_app` run with `log_parameter_max_length = 0` and `log_statement` not set to `all`.
- **Revocation:** `tenancy.revoke_sessions(user_id | membership_id)` runs in the same transaction as logout, membership end or user disable.
- **Pooling:**
  - Context exists only inside a transaction.
  - The pool runs `DISCARD ALL` on checkout.
  - The application never reuses a token across transactions for different tenants.
- **Workers:** each job opens its own short-lived session for exactly one organization.

### 2.3 RLS per class

| Class | Read | Write |
|---|---|---|
| Tenant evidence (T) | `organization_id = current_org()` | WITH CHECK the same |
| Catalog (C) | `organization_id IS NULL OR organization_id = current_org()` | Tenant rows: own organization. Platform rows: only through definer functions with the platform-catalog permission. |
| Registry (R) | Meters and devices whose custody includes `current_org()` now; own custody rows, past and present | Only through definer functions (§2.4) |

FORCE ROW LEVEL SECURITY is set on every table with tenant or registry data.

### 2.4 Function catalogue (R-06)

All functions below are SECURITY DEFINER, owned by `mdms_definer`, with `SET search_path = pg_catalog, <own schema>`, EXECUTE revoked from PUBLIC, and granted only as listed. None takes the caller's organization or user as an argument; each takes them from `current_org()` / `current_user_id()`.

| Function | Granted to | Invariants checked |
|---|---|---|
| tenancy.open_session | mdms_auth | Active user and membership |
| tenancy.revoke_sessions | mdms_auth, mdms_app (own sessions only) | |
| tenancy.current_org / current_user_id | all runtime roles | Fail closed |
| registry.register_meter | mdms_app | S-01 list (§4.3) |
| registry.register_communication_device | mdms_app | Model visible; identities per S-02 |
| registry.link_meter_device | mdms_app | Custody covers the period; no overlap |
| ingest.lookup_registration(integration_id, external_device_ref, at) | mdms_ingest | Returns registration id or nothing |
| observation.supersede_resolution | mdms_app (worker) | S-05 atomic supersession |
| decoding.transition_version | mdms_app | S-04 transition table |

### 2.5 Grant matrix (R-07)

Grants by `mdms_app` (S select, I insert, U update of listed columns only; nothing else):

| Schema.table | Grant |
|---|---|
| tenancy.organization, party, app_user, role, permission, role_permission | S. Tenant administrators insert users and memberships via functions. |
| tenancy.membership, membership_role | S, I; U (valid_during upper bound, status) |
| audit.audit_log | I only |
| catalog.* tenant-owned rows | S, I. U only where §8 allows (status columns). |
| registry.* | S. Writes via functions. |
| registry.meter_communication_link | S. Writes via function. |
| ingest.integration, integration_registration, import_file, import_record | S, I; U (status and counts per §8) |
| ingest.integration_delivery, raw_message, gateway_reception | S |
| ingest.physical_transmission, transmission_observation, message_resolution | S, I; U (superseded_by, status) |
| decoding.decoded_message | S, I; U (is_current) |
| observation.* | S, I; U (superseded_by) via function |

`mdms_ingest` has INSERT only on the three evidence tables. Its deliveries are tagged with the integration's organization, checked by a WITH CHECK policy that uses the integration's own credential mapping, not the session context.

## 3. Common patterns

### 3.1 Tenant keys

Every tenant table has `organization_id uuid NOT NULL` and UQ (organization_id, id), or (organization_id, id, partition key) when partitioned. Children reference parents with composite FKs. The only tables naming two organizations are Stage 1d bridges.

### 3.2 Effective dating and corrections

- `valid_during` uses `WITHOUT OVERLAPS` keys where unconditional, and EX where restricted to current versions.
- Corrections are new rows with `corrects_id` / `superseded_by`. Content is never updated.

### 3.3 Reserved values

- Global scope sentinel: `00000000-0000-0000-0000-000000000000`.
- CK id ≠ sentinel on organization, manufacturer, integration (S-02 r2).

### 3.4 Numeric values (R-02 r2)

- Observation values are unconstrained `numeric` with CK `abs(v) < 1e19 AND scale(trim_scale(v)) <= 9`.
- That gives at most 19 integer digits and 9 fractional digits, so 28 digits of total precision, ignoring leading integer zeros and trailing fractional zeros.
- Inserts never round. Out-of-range values are rejected by the engine before insert (presence `invalid`, warning `precision_exceeded` / `range_exceeded`, exact decimal string kept in evidence), and by the CHECK as a backstop.
- This replaces decoding spec §4.3's round-half-even behaviour (DF-A1, pending).

## 4. Tables

Notation: **PK**, **FK** (→), **UQ**, **EX** (exclusion or WITHOUT OVERLAPS), **CK**. `id uuid`, `*_id uuid`, `*_at timestamptz` unless stated.

### 4.1 Tenancy and audit

| Table | Columns | Keys and constraints |
|---|---|---|
| party | id, organization_id NULL, party_kind (company, public_body, person), legal_name, registration_number NULL, created_at | PK id |
| organization | id, party_id, name, status (active, suspended, closed), default_time_zone (IANA), created_at | PK id. UQ party_id. CK id ≠ sentinel. Time zone is for display and reported dates only. |
| app_user | id, identity_provider, identity_provider_subject, email, display_name, status (invited, active, disabled), created_at | PK id. UQ (identity_provider, identity_provider_subject). OIDC only; no passwords. |
| membership | id, organization_id, user_id, status (invited, active, suspended, ended), valid_during | PK id. UQ (organization_id, id). EX (organization_id, user_id, valid_during WITHOUT OVERLAPS). |
| role | id, organization_id NULL, code, name | PK id. UQ NULLS NOT DISTINCT (organization_id, code). |
| permission | id, code | PK id. UQ code. Seeds include `user.manage`, `meter.register`, `decoder.author`, `decoder.approve`, `catalog.platform`. |
| role_permission | role_id, permission_id | PK both |
| membership_role | organization_id, membership_id, role_id | PK (membership_id, role_id). Composite FK (organization_id, membership_id) → membership. Site scope deferred to 1b. |
| db_session | see §2.2 | |
| audit_log | id, recorded_at, occurred_at, organization_id NULL, actor_user_id NULL, actor_kind (user, system, integration), action, entity_schema, entity_table, entity_id, before jsonb NULL, after jsonb NULL, reason NULL, request_id | PK (id, recorded_at). Partitioned by recorded_at (R-01). INSERT only. |

### 4.2 Catalog

| Table | Columns | Keys and constraints |
|---|---|---|
| manufacturer | id, party_id, organization_id NULL, status | PK id. UQ NULLS NOT DISTINCT (party_id, organization_id). CK id ≠ sentinel. |
| measurement_type | id, code, value_kind (numeric, boolean, text, enum), canonical_unit NULL, category (register, interval, event, status, diagnostic, signal) | PK id. UQ code. UQ (id, value_kind). UQ (id, category). |
| capability | id, code, description | PK id. UQ code. |
| meter_model_capability | meter_model_id, capability_id | PK both |
| communication_device_model | id, organization_id NULL, manufacturer_id, model_code, technology (lorawan, nb_iot, lte_m, wmbus, other), physical_integration (integrated, plug_in_module, external), field_serviceable bool, application_protocols text[] | PK id. UQ (manufacturer_id, model_code). UQ (id, manufacturer_id). |
| meter_model | id, organization_id NULL, manufacturer_id, model_code, integrated_comm_model_id NULL, serial_format_pattern NULL, serial_normalization_rule jsonb | PK id. UQ (manufacturer_id, model_code). |
| meter_model_register | id, meter_model_id, register_code, measurement_type_id, unit, digits NULL, decimals NULL, rollover_value numeric NULL, flow_direction (forward, reverse, net, none) | PK id. UQ (meter_model_id, register_code). UQ (id, meter_model_id). CK decimals ≤ 9. |
| identity_namespace | id, code, identity_type, uniqueness_scope (global, manufacturer, integration, organization), format_pattern, normalization (upper_hex, digits, none) | PK id. UQ code. UQ (id, uniqueness_scope). Scope can't change while referenced (trigger). |
| policy | id, organization_id NULL, policy_type (transmission_correlation, identity_resolution, clock_validity, delivery_delay, reading_creation, session_lifetime), code | PK id. UQ NULLS NOT DISTINCT (organization_id, policy_type, code). |
| policy_version | id, policy_id, version int, parameters jsonb, valid_during, status (draft, active, retired), approved_by NULL, approved_at NULL | PK id. UQ (policy_id, version). EX (policy_id, valid_during) WHERE status = 'active'. |
| clock_convention | id, organization_id NULL, scope (meter_model, meter, communication_device_model, communication_device), meter_model_id NULL, meter_id NULL, communication_device_model_id NULL, communication_device_id NULL, scope_key (generated, NOT NULL), clock_source (meter, communication_device), convention (utc, fixed_offset, named_zone, unknown_unverified), utc_offset interval NULL, time_zone NULL, basis (documented, inferred, assumed), basis_note, valid_during, created_by | PK id. CK exactly one target column, matching scope. CK scope ∈ (meter, meter_model) ⇒ clock_source = meter; otherwise communication_device. CK fixed_offset ⇒ utc_offset; named_zone ⇒ time_zone. Generated `org_key` = coalesce(organization_id, sentinel). EX (scope, scope_key, org_key, clock_source, valid_during). |

**Clock convention resolution (S-03).** The timestamp's `clock_source` from the decoder output selects the chain:

| clock_source | Precedence (first match at the reference time wins; a tenant row beats a platform row at the same level) |
|---|---|
| meter | meter → meter model → `unknown_unverified` |
| communication_device | communication device → communication device model → `unknown_unverified` |
| unknown | `unknown_unverified` |

A chain never borrows the other source's convention. The applied row id is recorded in `output.timestamps[].normalization`.

**Decoding catalog** (DF-P1: frames live in the version document).

| Table | Columns | Keys and constraints |
|---|---|---|
| decoder_definition | id, organization_id NULL, key, name, manufacturer_id, payload_protocol_key, description, created_by | PK id. UQ NULLS NOT DISTINCT (organization_id, key). |
| decoder_version | id, decoder_definition_id, version (semver), format_version, document jsonb, content_sha256, status (draft, tested, approved, withdrawn, retired), authored_by, tested_at NULL, approved_run_id NULL, approved_content_sha256 NULL, approved_by NULL, approved_at NULL, retired_at NULL, status_reason NULL | PK id. UQ (decoder_definition_id, version). UQ (decoder_definition_id, content_sha256). UQ (id, content_sha256). CK content_sha256 = sha256 of the canonical document bytes (computed by the definer function). CK approved ⇒ approved_by ≠ authored_by, approved_content_sha256 = content_sha256, approved_run_id set. Composite FK (approved_run_id, id, approved_content_sha256) → decoder_test_run (id, decoder_version_id, content_sha256). |
| decoder_test_case | id, decoder_definition_id, vector_id, revision int, vector jsonb, source_kind (sample_record, document, constructed), status (draft, frozen) | PK id. UQ (decoder_definition_id, vector_id, revision). |
| decoder_test_suite | id, decoder_definition_id, suite_revision int, status (draft, frozen), frozen_at NULL | PK id. UQ (decoder_definition_id, suite_revision). UQ (id, suite_revision). |
| decoder_test_suite_case | suite_id, test_case_id | PK both. Trigger: only frozen cases, and only while the suite is draft. |
| decoder_test_run | id, decoder_version_id, content_sha256, suite_id, suite_revision, engine_version, run_at, outcome (passed, failed) | PK id. UQ (id, decoder_version_id, content_sha256). UQ (id, decoder_version_id, content_sha256, suite_id). Composite FK (decoder_version_id, content_sha256) → decoder_version (id, content_sha256). Composite FK (suite_id, suite_revision) → decoder_test_suite, which must be frozen. |
| decoder_test_result | run_id, test_case_id, passed bool, actual jsonb, difference jsonb NULL | PK (run_id, test_case_id) |
| decoder_version_suite_qualification | id, decoder_version_id, content_sha256, suite_id, suite_revision, test_run_id, outcome (qualified, failed), qualified_at, recorded_by | PK id. Composite FK (test_run_id, decoder_version_id, content_sha256, suite_id) → decoder_test_run. Partial UQ (decoder_version_id, suite_id) WHERE outcome = 'qualified'. Append-only. |
| decoder_assignment | id, scope (platform, tenant), organization_id NULL, meter_id NULL, meter_model_key, comm_model_key, application_protocol_key, protocol_version_key, selector_key, firmware_key, decoder_version_id, valid_during, specificity (generated), scope_key (generated, NOT NULL), reason, created_by | PK id. CK each `*_key` NOT NULL (`'*'` = any). EX (scope_key, valid_during). Trigger on INSERT: version is `approved` **and** has a `qualified` row for the newest frozen suite of its definition. |

**Version transitions (S-04 r2)**, enforced by `decoding.transition_version`:

| From | To | Condition |
|---|---|---|
| draft | tested | A passing run on this exact content against the definition's newest frozen suite; content frozen from here |
| draft | withdrawn | Author |
| tested | approved | Approver ≠ author, `decoder.approve`; names the passing run; creates the qualification row |
| tested | withdrawn | Rejected; changes go into a new version |
| approved | retired | Reason given; no current assignments remain after the transaction |
| withdrawn, retired | — | Terminal |

"Active" and "superseded" are derived from assignments (PS-P2). Existing assignments are never invalidated by a newer suite.

### 4.3 Registry

| Table | Columns | Keys and constraints |
|---|---|---|
| meter | id, model_id, manufacturer_serial_as_printed, manufacturer_serial_normalized, registered_via (manual, registration_file), registration_reference NULL, import_record_id NULL, registered_by_organization_id, registered_by_user_id, registered_at | PK id. UQ (model_id, manufacturer_serial_normalized). UQ (id, model_id). |
| meter_register | id, meter_id, meter_model_id, meter_model_register_id, multiplier numeric DEFAULT 1, valid_during | PK id. UQ (id, meter_id). FK (meter_id, meter_model_id) → meter (id, model_id). FK (meter_model_register_id, meter_model_id) → meter_model_register (id, meter_model_id). |
| communication_device | id, comm_model_id, manufacturer_id, manufacturer_serial_normalized NULL, registered_at, registered_by_organization_id | PK id. FK (comm_model_id, manufacturer_id) → communication_device_model (id, manufacturer_id). UQ (id, manufacturer_id). |
| communication_device_firmware | id, communication_device_id, firmware_version NULL, payload_format_version NULL, basis (factory, reported_by_device, field_update), valid_during, recorded_at | PK id. EX (communication_device_id, valid_during WITHOUT OVERLAPS). |
| device_identity | see S-02 r2: id, communication_device_id, namespace_id, uniqueness_scope, global_scope, scope_manufacturer_id NULL, scope_integration_id NULL, scope_organization_id NULL, scope_key (generated), identity_value, valid_during | PK id. FK (namespace_id, uniqueness_scope) → identity_namespace. CK exactly one scope, matching uniqueness_scope. FK (communication_device_id, scope_manufacturer_id) → communication_device (id, manufacturer_id) when manufacturer-scoped. EX (namespace_id, scope_key, identity_value, valid_during), all NOT NULL. |
| meter_custody | id, organization_id, meter_id, meter_number, valid_during, transfer_id NULL | PK id. EX (meter_id, valid_during). EX (organization_id, meter_number, valid_during). |

**`registry.register_meter` (S-01)**, in one transaction:
1. The caller comes from the verified session.
2. Requires `meter.register` via an active membership.
3. The model must be visible to the organization.
4. Normalizes the serial by the model rule.
5. On a UQ conflict, it refuses. If the caller's organization holds custody, it returns that meter's id. Otherwise it returns only "this serial can't be registered; contact support or request a transfer", revealing no id, serial, custodian or period. It writes an audit entry and a support alert.
6. Creates a meter_register for each model register.
7. Creates custody, rejected if it overlaps.
8. For integrated models, creates the device, its identities (S-02 r2) and a `factory_integrated` link.
9. Writes the audit_log row.

All of this commits together or not at all.

### 4.4 Tenant links

| Table | Columns | Keys and constraints |
|---|---|---|
| meter_communication_link | id, organization_id, meter_id, communication_device_id, channel DEFAULT 'primary', link_basis (factory_integrated, field_fitted, manual_assertion), valid_during, recorded_at, corrects_id NULL, superseded_by NULL | PK id. UQ (organization_id, id). EX (organization_id, communication_device_id, valid_during) WHERE superseded_by IS NULL. EX (organization_id, meter_id, channel, valid_during) WHERE superseded_by IS NULL. Within custody: checked by the link function. |

### 4.5 Ingestion and correlation

| Table | Columns | Keys and constraints |
|---|---|---|
| integration | id, organization_id, integration_type (chirpstack_v3, chirpstack_v4, mqtt_generic, http_webhook, file_import, manual), name, config jsonb (no secrets), secret_ref NULL, max_delivery_delay interval, status | PK id. UQ (organization_id, id). CK id ≠ sentinel. |
| integration_registration | id, organization_id, integration_id, device_identity_id, external_device_ref, valid_during, closed_reason NULL | PK id. Composite FK (organization_id, integration_id). EX (integration_id, external_device_ref, valid_during). Closed rows never reopened. |
| import_file | id, organization_id, integration_id NULL, purpose (meter_registration, payload_history), file_name, sha256, byte_size, storage_uri, format, uploaded_by, uploaded_at, status (registered, processing, complete, partially_rejected, failed), records_total NULL, records_accepted NULL, records_rejected NULL, records_duplicate NULL | PK id. UQ (organization_id, purpose, sha256). |
| import_record | id, organization_id, import_file_id, record_number int, raw_record bytea, raw_encoding, outcome (pending, accepted, rejected, duplicate), error NULL, created_entity_id NULL, decided_at NULL | PK id. UQ (import_file_id, record_number). Composite FK (organization_id, import_file_id). |
| integration_delivery | id, received_at, organization_id, integration_id, transport_message_id NULL, envelope_raw bytea NOT NULL, envelope_sha256, envelope_format, envelope_json jsonb NULL, parse_status (ok, not_json, malformed), import_record_id NULL, redelivery_of_delivery_id NULL, redelivery_of_received_at NULL | PK (id, received_at). UQ (organization_id, id, received_at). CK envelope_sha256 = sha256(envelope_raw). CK parse_status = ok ⇒ envelope_json set. Partitioned by received_at. |
| raw_message | id, received_at, organization_id, delivery_id, ordinal smallint, integration_id, external_device_ref, fport int NULL, payload_status (normal, empty, oversize, unavailable, malformed), payload_length int NULL, payload bytea NULL, payload_sha256 NULL, frame_counter bigint NULL, network_time NULL, confirmed_uplink bool NULL, adapter_version, adapter_note NULL | PK (id, received_at). UQ (organization_id, id, received_at). UQ (delivery_id, received_at, ordinal). Composite FK (organization_id, delivery_id, received_at) → integration_delivery (organization_id, id, received_at): the shared received_at is **enforced by this FK**. CKs per C-04: normal ⇒ payload set, length = octet_length(payload) between 1 and 512, sha set; empty ⇒ payload = '\x', length 0, sha = sha256(''); oversize ⇒ payload NULL, length > 512, sha set (computed over the full bytes from the envelope); unavailable / malformed ⇒ payload NULL. Partitioned by received_at. |
| gateway_reception | id, raw_message_received_at, raw_message_id, organization_id, gateway_ref, gateway_time NULL, rssi smallint NULL, snr numeric NULL, frequency_hz bigint NULL, data_rate NULL, channel int NULL | PK (id, raw_message_received_at). Composite FK (organization_id, raw_message_id, raw_message_received_at) → raw_message. Partitioned by raw_message_received_at. No gateway location columns. |
| physical_transmission | id, organization_id, communication_device_id NULL, frame_counter bigint NULL, counter_epoch int NULL, earliest_gateway_time NULL, status (open, settled), established_at | PK id. UQ (organization_id, id). Not partitioned. Per-device advisory lock while correlating. |
| transmission_observation | id, organization_id, physical_transmission_id, raw_message_id, raw_message_received_at, correlation_status (confirmed, probable, uncertain, rejected), rule_code, policy_version_id, evidence jsonb, is_representative bool, decided_by (rule, user), decided_by_user_id NULL, recorded_at, superseded_by NULL | PK id. Composite FKs to physical_transmission and raw_message. Partial UQ (physical_transmission_id) WHERE is_representative AND superseded_by IS NULL. Partial UQ (physical_transmission_id, raw_message_id, raw_message_received_at) WHERE superseded_by IS NULL. Not partitioned. |
| message_resolution | id, organization_id, raw_message_id, raw_message_received_at, resolution_basis (own_link, manual), registration_id NULL, link_id NULL, meter_id NULL, communication_device_id NULL, event_time NULL, event_time_earliest NULL, event_time_latest NULL, event_time_basis (device_clock, gateway_time, network_time, received_time_widened), outcome (resolved, ambiguous, unresolved, outside_custody), reason NULL, policy_version_id, recorded_at, superseded_by NULL | PK id. UQ (organization_id, id, meter_id). Composite FK → raw_message. Partial UQ (raw_message_id, raw_message_received_at) WHERE superseded_by IS NULL. CK outcome = resolved ⇔ meter_id set. Not partitioned. |

### 4.6 Decoding results

| Table | Columns | Keys and constraints |
|---|---|---|
| decoded_message | id, raw_message_received_at, organization_id, raw_message_id, message_resolution_id NULL, decoder_version_id NULL, content_sha256 NULL, engine_version, frame_id NULL, outcome (decoded, decoded_with_warnings, no_frame, ambiguous_decoder, ambiguous_frame, pending_resolution, payload_invalid, engine_error), output jsonb, selection jsonb, decoded_at, is_current bool, reprocess_batch_id NULL | PK (id, raw_message_received_at). UQ (organization_id, id, raw_message_received_at). Composite FK (organization_id, raw_message_id, raw_message_received_at) → raw_message. Composite FK (decoder_version_id, content_sha256) → decoder_version (id, content_sha256). **Partial UQ (raw_message_id, raw_message_received_at) WHERE is_current.** `output` validated against `decoded-output.schema.json`; `selection` validated against `decoding-selection.schema.json` (R-05, to be written with v0.2 approval). Partitioned by raw_message_received_at. |

### 4.7 Observations

The common columns of meter_reading, measurement and meter_event:
- id, recorded_at, organization_id, meter_id.
- message_resolution_id, decoded_message_id, decoded_received_at, output_ref.
- received_at, superseded_by NULL.

Keys:
- PK (id, recorded_at).
- Composite FK (organization_id, message_resolution_id, meter_id) → message_resolution (S-05).
- Composite FK (organization_id, decoded_message_id, decoded_received_at) → decoded_message.
- All three are partitioned by recorded_at.

Triggers:
- The resolution must be current with outcome `resolved`.
- The decoded message must be current, for the same raw message as the resolution, and carry that resolution's id.
- `output_ref` must exist in `output.observations`.

Supersession goes only through `observation.supersede_resolution`. A deferred constraint trigger checks at commit that no current observation references a superseded resolution.

| Table | Specific columns | Specific constraints |
|---|---|---|
| meter_reading | meter_register_id, observation_kind ('electronic' in 1a), measured_at, measured_earliest, measured_latest, measured_at_basis (meter_clock, gateway_time, network_time, received_time), clock_quality (ok, convention_unknown, deviation_exceeds_policy, not_applicable), value numeric, unit, quality_status (accepted, suspect, rejected) | Composite FK (meter_register_id, meter_id) → meter_register (id, meter_id). CK measured_earliest ≤ measured_at ≤ measured_latest. CK numeric range (§3.4). |
| measurement | measurement_type_id, value_kind, measured_at, measured_earliest, measured_latest, measured_at_basis, clock_quality, value_numeric NULL, value_text NULL, value_bool NULL, unit NULL | Composite FK (measurement_type_id, value_kind) → measurement_type (R-03). CK numeric ⇒ only value_numeric; boolean ⇒ only value_bool; text/enum ⇒ only value_text. CK numeric range (§3.4). |
| meter_event | event_type_id, event_category ('event'), state (raised, cleared, momentary), occurred_at, occurred_at_basis | Composite FK (event_type_id, event_category) → measurement_type (id, category) (R-04). CK event_category = 'event'. |
| measurement_repeat (R-10) | id, recorded_at, organization_id, meter_reading_id, reading_recorded_at, repeat_of_reading_id, repeat_of_recorded_at, status (confirmed, probable, uncertain, rejected), rule_code, policy_version_id, evidence jsonb, superseded_by NULL | PK (id, recorded_at). Composite FKs (organization_id, meter_reading_id, reading_recorded_at) and (organization_id, repeat_of_reading_id, repeat_of_recorded_at) → meter_reading. CK the two readings differ. Partitioned by recorded_at. |

## 5. Partitioning (PS-P3 with the C-01 conditions)

**Binding rule:** every PK, UNIQUE (including partial) and EXCLUDE on a partitioned table includes all partition-key columns. A uniqueness rule that can't meet this lives on a non-partitioned table. The same applies to every future partitioned table.

| Table | Partition key (monthly range) | Uniqueness | Complies |
|---|---|---|---|
| integration_delivery | received_at | PK (id, received_at); UQ (organization_id, id, received_at) | Yes |
| raw_message | received_at | PK (id, received_at); UQ (organization_id, id, received_at); UQ (delivery_id, received_at, ordinal) | Yes. Shared time enforced by composite FK. |
| gateway_reception | raw_message_received_at | PK (id, raw_message_received_at) | Yes |
| decoded_message | raw_message_received_at | PK; UQ (organization_id, id, raw_message_received_at); partial UQ (raw_message_id, raw_message_received_at) WHERE is_current | Yes. Every decoding shares its raw message's partition. Fallback if ever repartitioned: a non-partitioned current-decoding pointer table. |
| meter_reading, measurement, meter_event, measurement_repeat | recorded_at | PK (id, recorded_at) only | Yes |
| audit_log | recorded_at | PK (id, recorded_at) | Yes |

- No EXCLUDE constraint is defined on any partitioned table.
- Non-partitioned tables hold every global uniqueness rule: resolution, correlation, registry, catalog and sessions.

**Partition operations (R-08):**
- Partitions are created three months ahead by a scheduled job.
- A daily check alerts on missing future partitions.
- A DEFAULT partition exists as a safety net. If it holds rows, partition creation for that range is blocked, and recovery follows amendment register §7 R-08: create a standalone table; in one transaction move the rows out of DEFAULT; attach; verify counts and hashes; record in audit_log.
- Detaching or dropping a partition is never automatic.

## 6. Indexes (beyond keys)

| Table | Index | Serves |
|---|---|---|
| raw_message | (organization_id, integration_id, external_device_ref, received_at) | Resolution, device history |
| raw_message | (organization_id, payload_sha256, received_at) | Correlation candidates |
| gateway_reception | (organization_id, gateway_ref, raw_message_received_at) | Gateway health, signal per meter |
| message_resolution | (organization_id, meter_id, event_time) WHERE superseded_by IS NULL | Messages per meter |
| decoded_message | the partial UQ (raw_message_id, raw_message_received_at) WHERE is_current, as in §4.6 | Current decoding |
| meter_reading | (organization_id, meter_register_id, measured_at) WHERE superseded_by IS NULL | Usage by meter time |
| measurement | (organization_id, meter_id, measurement_type_id, measured_at) WHERE superseded_by IS NULL | Trends |
| decoder_assignment | GiST (valid_during); btree (meter_model_key, selector_key) | Selection |
| device_identity | (namespace_id, identity_value) | Conflict checks, lookup |
| db_session | (user_id) WHERE revoked_at IS NULL | Revocation |

## 7. Database versus application enforcement

| Rule | Where |
|---|---|
| Tenant references stay within a tenant | Composite FKs |
| Tenant isolation, read and write | RLS on verified `current_org()`, FORCE, WITH CHECK |
| Session validity, fail closed | `current_org()` |
| One meter per model and normalized serial; registers from the meter's model | UQ, composite FKs |
| Identity uniqueness per namespace and scope; scope authoritative from namespace | EX, composite FK, CK |
| No overlap of custody, firmware, current links, memberships, registrations, conventions | EX / WITHOUT OVERLAPS |
| One current decoding, resolution, representative | Partial UQ |
| Observation meter = resolved meter; register of that meter | Composite FKs, trigger |
| Decoder approval tied to exact content and run; approver ≠ author | Composite FK, CK |
| New assignment needs approval and newest-suite qualification | Trigger |
| Version transitions | Definer function and trigger |
| Numeric range, no rounding | CK, engine |
| Envelope hash over raw bytes | CK |
| Payload status consistency | CK |
| Serial normalization, duplicate refusal without disclosure | register_meter |
| Link within custody | link function |
| Correlation, counter epochs, suppression | Policy-driven worker |
| Resolution with max delivery delay | Worker |
| Decoder selection and ambiguity; timestamp normalization | Engine and generic step |

## 8. Immutability and deletion

| Object | Allowed after creation |
|---|---|
| integration_delivery, raw_message, gateway_reception, audit_log, db_session (except revoked_*), decoder_test_run, decoder_test_result, decoder_version_suite_qualification | Nothing |
| decoded_message | `is_current` only |
| import_file | status and counts until final; then nothing |
| import_record | outcome, error, created_entity_id and decided_at, once, from `pending` |
| decoder_version | Content and hash: nothing from `tested`. Status and approval or retirement columns: per the transition table. |
| frozen test cases and suites | Nothing |
| policy_version (active) | Status to retired |
| observations, transmission_observation, message_resolution, links | superseded_by only |
| integration_registration | Close once (upper bound from open, closed_reason); never reopened |
| Effective-dated rows | Close an open period once, audited |

These rules are enforced by BEFORE UPDATE triggers. There is no DELETE grant for runtime roles. Only `mdms_owner` can remove test data, outside the application, and the DEFAULT-partition recovery of §5 is done as `mdms_owner`.

## 9. Import processing (R-09)

1. Register the file: compute its hash, apply UQ (organization, purpose, sha256) so a duplicate file is refused, and set status `registered`.
2. Split it into import_record rows (`pending`) in one transaction, with counts set.
3. Process each record in its own transaction, keyed by (import_file_id, record_number). A retry skips records that are already decided.
4. The file reaches `complete`, `partially_rejected` or `failed`, with counts. Re-import of the same file is refused; a corrected file is a new file.

Payload-history imports create deliveries on the `file_import` integration, with `import_record_id` set.

## 10. Stage 1a acceptance criteria mapping

| # | Criterion | Supported by |
|---|---|---|
| 1 | Registration, duplicates refused with reason | meter UQ, device_identity EX, register_meter, import_record |
| 2 | Real payloads kept as delivered, with receptions | envelope_raw + hash, raw_message, gateway_reception |
| 3 | Resolution at event time or ambiguous/unresolved | integration_registration, links, message_resolution |
| 4 | Decoded by selected approved decoder, with evidence | decoder_assignment (approval + qualification), decoded_message |
| 5 | Readings history with measured, received, recorded times | observation tables |
| 6 | Duplicates correlated, legitimate repeats kept | physical_transmission, transmission_observation, measurement_repeat |
| 7 | Late message not attributed to a newly linked meter | message_resolution, S-05 FKs |
| 8 | Reprocessing never changes earlier results | is_current, superseded_by, §8 |
| 9 | No manufacturer-specific code | Catalog rows and decoder documents only |
| 10 | Tenant isolation, **including the adversarial tests**: read B; insert with B's id; set `app.org`; expired or revoked token; pooled connection reuse; worker outside its organization; suspended membership with live token | §2 |

## 11. Open decisions and Stage 1a

None of the open questions blocks the physical design:
- U-01, U-06, U-08, U-09, U-11, DF-U3, DF-U6 and TS-P1 are policy, configuration or seed data.
- U-07 concerns ownership, which is not in 1a.
- OR-Q1..Q5 affect later stages, unless the client view moves into 1a.

## 12. Not in this specification

The following are not in this specification: SQL, migration ordering, seed data values, the decoding-selection JSON Schema file (R-05, written after approval), and anything from Stages 1b to 1d.

## 13. Traceability to v0.1

| v0.1 section | v0.2 change | Amendment |
|---|---|---|
| §1 | Minimum minor version; sentinel; NULL rule; numeric rule | PS-P6, S-02, R-02 |
| §2 | Verified session context, role split, function catalogue, grant matrix | C-02, R-06, R-07 |
| §4.1 | db_session; audit_log keyed on recorded_at | C-02, R-01 |
| §4.2 | Clock precedence; decoder transitions; approval FK; qualification table; NULLS NOT DISTINCT | S-03, S-04, S-02 |
| §4.3 | Four-FK identity scope; device manufacturer; register_meter invariants | S-02, S-01 |
| §4.5 | envelope_raw / json; payload_status; full correlation and resolution definitions; import status | C-03, C-04, R-10, R-09 |
| §4.6 | Partial UQ stated once; selection schema; resolution link | C-01, R-05, S-05 |
| §4.7 | Resolution FK; register FK; value_kind; event type FK; numeric CK; measurement_repeat in full | S-05, R-03, R-04, R-02, R-10 |
| §5 | Binding rule, inventory, partition operations | C-01, PS-P3, R-08 |
| §6 | decoded_message index matches §4.6 | C-01 |
| §8 | Updated list | C-02..C-04, S-04 |

## 14. Approval record

All items below were approved by the product owner on 2026-12-19 (D-27, D-28).

### Items as they stood before approval

| Item | State |
|---|---|
| C-01, PS-P3 (with conditions), S-02 r2, S-04 r2 | Accepted in Sage's text; to be recorded on confirmation |
| R-02 r2 | New; needs approval |
| DF-A1 (rejection instead of rounding; amends approved decoding spec §4.3) | Needs explicit approval |
| All other amendments and PS-P1, P2, P4, P5, P6 | Approved in substance; the decision column of Sage's table was empty, so confirmation is needed |
