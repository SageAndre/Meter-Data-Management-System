# Relational Model v0.3.1 (draft for logical approval)

Status: **draft v0.3.1**. This is a targeted correction of the accepted v0.3 baseline. Logical design only: no SQL, no migrations. Column lists show the important columns; every table also has the standard columns in section 2.

Companion documents:
- [decision-register.md](decision-register.md): approved, proposed, deferred, rejected and unresolved decisions
- [validation-scenarios.md](validation-scenarios.md): scenarios A to E
- [implementation-stages.md](implementation-stages.md): stages, Stage 1a acceptance criteria and dependencies

## 1. What changed from v0.3

| # | Correction | v0.3.1 change |
|---|---|---|
| C1 | Temporal uncertainty | Installations record `installed_earliest/latest` and `removed_earliest/latest` with defined semantics, the date as originally reported, and correction versions. A reading inside an uncertainty interval gets no definitive attribution (`reading_attribution.outcome = uncertain` with candidates). Section 5. |
| C2 | Tenant integrity | Tables are classified as **asset registry** (platform-owned, narrow visibility) or **tenant evidence** (tenant-owned, composite FKs). `meter_communication_link` is tenant evidence again; v0.3's "past custodians can read link history" is withdrawn. Cross-tenant access uses purpose- and period-bound `data_access_grant`; cross-tenant evidence moves only through `evidence_share` with source provenance. Section 6. |
| C3 | Handover identity | `meter_transfer` becomes a sealed, versioned, hash-verified handover envelope carrying identities, association history, registrations, times with certainty, parties and authorization. Late messages resolve against own links or the envelope, never by reopening registrations. Section 7. |
| C4 | Delivery vs transmission | `raw_message` is now per delivery (no ingestion-time transmission identity). New `physical_transmission` and `transmission_observation` carry confirmed, probable, uncertain or rejected correlations with evidence. `message_dedup_key` and `message_repeat_classification` are removed; repeated measurements move to `measurement_repeat`. Section 8. |
| C5 | Observations vs estimates | `meter_reading` holds actual observations only (electronic or manual). New `manual_reading_submission` and `consumption_estimate` (+ inputs). Release sources reference a reading or an estimate. `received_at` is only for externally received evidence; `recorded_at` everywhere. Section 9. |
| C6 | Decoder selection | Assignment criteria: meter model, communication model, application protocol and version, selector (fPort), firmware or payload-format version, tenant override. Specificity-based precedence; equal-specificity conflicts produce `ambiguous_decoder`. Firmware history kept for reproducible selection. Section 10. |
| C7 | Stage 1a bootstrap | Controlled registration without procurement or stock: registration provenance on the meter, normalized serials, custody as minimum context. See implementation-stages.md. |

## 2. Conventions

| Convention | Rule |
|---|---|
| Primary keys | UUIDv7 `id`. Partition-ready tables use `(id, partition_key)` (section 11). |
| Tenant evidence | `organization_id NOT NULL`; references between tenant rows use composite keys `(organization_id, x_id)`. |
| Asset registry | Platform-owned physical identity facts. No `organization_id`. Read only through the visibility rules in section 6. |
| Catalog rows | `organization_id NULL` = shared platform entry; set = tenant-private entry. |
| Effective dating | `valid_during tstzrange` with `EXCLUDE USING gist` against overlaps, where times are certain. Uncertain times use bounds (section 5). |
| Corrections | `recorded_during tstzrange`, `corrects_id`, `correction_reason`. The old version stays; constraints apply to current versions only. |
| Time columns | `received_at`: when the MDMS received external evidence; only on received evidence and rows copied from it. `recorded_at`: when a row was entered into the MDMS; on every row. `measured_at` (+ bounds): when the source says the measurement happened. Never fabricate one from another. |
| No hard deletes | No DELETE grant on history, registry or evidence tables for application roles. |
| Standard columns | `recorded_at`, `recorded_by`, `updated_at`, `updated_by`. |
| Policies | Windows, tolerances, limits and matching rules are `policy_version` parameters, never CHECK constraints. Calculations record the versions they used. |

## 3. Relationship diagrams

### 3.1 Registry, assets and communications

```mermaid
erDiagram
    PARTY ||--o{ PARTY_ROLE : plays
    PARTY ||--o| ORGANIZATION : "is tenant"
    PARTY ||--o| MANUFACTURER : "is manufacturer"
    MANUFACTURER ||--o{ METER_MODEL : makes
    MANUFACTURER ||--o{ COMMUNICATION_DEVICE_MODEL : makes
    METER_MODEL ||--o{ METER_MODEL_REGISTER : defines
    METER_MODEL ||--o{ METER : "instance of (registry)"
    METER ||--o{ METER_REGISTER : has
    COMMUNICATION_DEVICE_MODEL ||--o{ COMMUNICATION_DEVICE : "instance of (registry)"
    COMMUNICATION_DEVICE ||--o{ DEVICE_IDENTITY : "identified by (registry)"
    COMMUNICATION_DEVICE ||--o{ COMMUNICATION_DEVICE_FIRMWARE : "firmware over time"
    ORGANIZATION ||--o{ METER_CUSTODY : holds
    METER ||--o{ METER_CUSTODY : "custody over time"
    METER ||--o{ METER_OWNERSHIP : "owned over time"
    METER ||--o{ METER_COMMUNICATION_LINK : "tenant-recorded link"
    COMMUNICATION_DEVICE ||--o{ METER_COMMUNICATION_LINK : "tenant-recorded link"
    METER ||--o{ METER_TRANSFER : "handover envelope"
```

### 3.2 Deployment, measurement and commercial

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
```

### 3.3 Evidence, correlation, decoding and readings

```mermaid
erDiagram
    INTEGRATION ||--o{ INTEGRATION_DELIVERY : receives
    IMPORT_FILE ||--o{ IMPORT_RECORD : contains
    IMPORT_RECORD ||--o| INTEGRATION_DELIVERY : "delivered as"
    EVIDENCE_SHARE ||--o| INTEGRATION_DELIVERY : "copy delivered as"
    INTEGRATION_DELIVERY ||--o{ RAW_MESSAGE : contains
    RAW_MESSAGE ||--o{ GATEWAY_RECEPTION : "heard by"
    PHYSICAL_TRANSMISSION ||--o{ TRANSMISSION_OBSERVATION : "observed as"
    RAW_MESSAGE ||--o{ TRANSMISSION_OBSERVATION : correlates
    RAW_MESSAGE ||--o{ MESSAGE_RESOLUTION : "resolved by"
    METER_COMMUNICATION_LINK ||--o{ MESSAGE_RESOLUTION : "own link"
    METER_TRANSFER ||--o{ MESSAGE_RESOLUTION : "handover envelope"
    RAW_MESSAGE ||--o{ DECODED_MESSAGE : "decoded as"
    DECODER_VERSION ||--o{ DECODED_MESSAGE : produced
    DECODER_VERSION ||--o{ DECODER_ASSIGNMENT : "assigned via"
    DECODED_MESSAGE ||--o{ METER_READING : "electronic observation"
    MANUAL_READING_SUBMISSION ||--o| METER_READING : "approved observation"
    METER_REGISTER ||--o{ METER_READING : "read from"
    METER_READING ||--o{ MEASUREMENT_REPEAT : classified
    METER_READING ||--o{ READING_ATTRIBUTION : attributed
    READING_ATTRIBUTION ||--o{ READING_ATTRIBUTION_CANDIDATE : "possible installations"
```

### 3.4 Estimation and release

```mermaid
erDiagram
    CONSUMPTION_PERIOD ||--o{ ESTIMATION_REQUEST : "requested for"
    ESTIMATION_REQUEST ||--o| CONSUMPTION_ESTIMATE : authorizes
    CONSUMPTION_ESTIMATE ||--o{ CONSUMPTION_ESTIMATE_INPUT : "calculated from"
    METER_READING ||--o{ CONSUMPTION_ESTIMATE_INPUT : "input to"
    CONSUMPTION_PERIOD ||--o{ CONSUMPTION_RELEASE : released
    CONSUMPTION_RELEASE ||--o{ CONSUMPTION_RELEASE_ITEM : contains
    CONSUMPTION_RELEASE_ITEM ||--o{ CONSUMPTION_RELEASE_ITEM_SOURCE : "based on"
    METER_READING ||--o{ CONSUMPTION_RELEASE_ITEM_SOURCE : "actual source"
    CONSUMPTION_ESTIMATE ||--o{ CONSUMPTION_RELEASE_ITEM_SOURCE : "estimated source"
    CONSUMPTION_RELEASE_ITEM ||--o{ RELEASE_IMPACT : "affected by"
    POLICY ||--o{ POLICY_VERSION : versions
```

## 4. Tables

`Class` column: **R** = asset registry (platform-owned), **T** = tenant evidence, **C** = catalog (shared or tenant-private), **B** = bridge (explicit cross-tenant record, section 6). Tables unchanged from v0.3 are listed briefly.

### A. Organization, access and parties

| Table | Class | Key columns | Notes |
|---|---|---|---|
| party, party_role | C | as v0.3 | |
| organization | — | as v0.3 | |
| app_user, membership, role, permission, role_permission, membership_role | T | as v0.3 | |
| support_access_grant | B | as v0.3 | |
| audit_log | T | as v0.3 | |

### B. Sites, measurement points, service points, customers

site, zone, dma, measurement_point, meter_position, service_point, service_point_measurement, service_point_zone, service_point_dma, dma_boundary_measurement, customer, service_account, service_agreement: **T**, as v0.3. network_node, network_connection: deferred.

### C. Catalog and registry

| Table | Class | Key columns | Notes |
|---|---|---|---|
| manufacturer, capability, meter_model_capability, meter_model_register | C | as v0.3 | |
| meter_model | C | as v0.3, plus serial_format_pattern, serial_normalization_rule | **Changed (C7):** how serials of this model are normalized for duplicate detection (e.g. trim, upper-case, keep leading zeros). |
| meter | **R** | id, model_id, manufacturer_serial_as_printed, manufacturer_serial_normalized, registered_via (manual, registration_file, delivery), registration_reference, registered_by_organization_id, registered_at | **Changed (C2, C7):** a registry fact: one physical meter. UNIQUE (model_id, manufacturer_serial_normalized). The registering organization is provenance, not ownership. |
| meter_register | R | as v0.3 (composite FKs to meter and model register) | |
| communication_device_model | C | as v0.3, plus application_protocols (list) | |
| communication_device | **R** | id, comm_model_id, manufacturer_serial_normalized NULL, registered_at | One physical radio module. |
| communication_device_firmware **(new)** | R | id, communication_device_id, firmware_version, payload_format_version NULL, valid_during, basis (factory, reported_by_device, field_update), recorded_at | **Need (C6):** decoder selection depends on firmware or payload-format version at the event time, not today's. Without history, reprocessing would choose the wrong decoder. EXCLUDE overlap per device. |
| identity_namespace | C | as v0.3 | |
| device_identity | **R** | as v0.3 (belongs to communication device) | Factory or registry identifiers (DevEUI, IMEI). EXCLUDE per namespace and scope. |
| meter_custody | **R** | as v0.3 | Which tenant operates the meter over time. |
| meter_ownership | R | as v0.3 | Legal owner (a party) over time. |

### D. Tenant deployment evidence

| Table | Class | Key columns | Notes |
|---|---|---|---|
| meter_communication_link | **T** | id, organization_id, meter_id, communication_device_id, channel, link_basis, valid_during, recorded_during, corrects_id | **Changed (C2):** tenant evidence of what the tenant observed or did. Readable only by the recording tenant (plus grants). Its periods must fall within that tenant's custody. EXCLUDE per device and per meter channel, current versions only, **within the tenant**. Cross-tenant non-overlap of the physical device is checked against the registry at transfer time (section 7). |
| meter_installation | T | id, organization_id, meter_id, meter_position_id, installed_earliest, installed_latest, removed_earliest NULL, removed_latest NULL, reported_installed (text), reported_removed (text), report_source (job_card, photo, customer, system), definite_span (computed), possible_span (computed), recorded_during, corrects_id, correction_reason | **Changed (C1):** see section 5. |
| installation_register_value | T | as v0.3 | |
| meter_delivery, meter_delivery_item, stock_location, inventory_movement, meter_status_history | T | as v0.3 | Stage 1b. |

### E. Ingestion evidence and correlation

| Table | Class | Key columns | Notes |
|---|---|---|---|
| import_file, import_record | T | as v0.3 | Stage 1a (registration files and payload files). |
| integration, integration_registration | T | as v0.3 | A closed registration is never reopened. |
| integration_delivery | T | id, received_at, organization_id, integration_id, transport_message_id NULL, envelope (exactly as received), envelope_sha256, import_record_id NULL, evidence_share_id NULL, redelivery_of_delivery_id NULL, redelivery_of_received_at NULL | **Changed (C4):** the immutable unit of receipt. Every delivery is kept. `redelivery_of_delivery_id` is set only when the same integration repeats the same transport message id (a deterministic fact); otherwise it stays NULL. |
| raw_message | T | id, received_at, organization_id, delivery_id, ordinal, integration_id, external_device_ref, fport, payload (bytea), payload_sha256, frame_counter NULL, device_time NULL, network_time NULL | **Changed (C4):** one per uplink **within a delivery**. No transmission identity is assigned at ingestion. UNIQUE (delivery_id, received_at, ordinal). |
| gateway_reception | T | as v0.3 | Independent observations per raw message. |
| physical_transmission **(new)** | T | id, organization_id, communication_device_id NULL, frame_counter NULL, counter_epoch NULL, earliest_gateway_time NULL, status (open, settled), established_at | **Need (C4):** a hypothesis that several raw messages are one radio transmission. It exists only when a correlation rule proposes one. |
| transmission_observation **(new)** | T | id, organization_id, physical_transmission_id, raw_message_id, raw_message_received_at, correlation_status (confirmed, probable, uncertain, rejected), rule_code, policy_version_id, evidence (jsonb: matched fields, gateway overlap, time delta, counter epoch), is_representative, decided_by (rule or user), recorded_at, superseded_by NULL | **Need (C4):** records each member, its status and why. Superseded, never edited. Partial unique index: one representative per transmission among current rows. |
| message_resolution | T | id, organization_id, raw_message_id, raw_message_received_at, resolution_basis (own_link, handover_envelope, manual), link_id NULL, meter_transfer_id NULL, meter_id NULL, event_time, event_time_earliest, event_time_latest, event_time_basis, outcome (resolved, ambiguous, unresolved, outside_custody), policy_version_id, recorded_at, superseded_by NULL | **Changed (C3):** resolves against the tenant's own links or a sealed handover envelope, never against another tenant's rows. |

### F. Decoding catalog

| Table | Class | Key columns | Notes |
|---|---|---|---|
| measurement_type, decoder_definition, decoder_version, decoder_frame, decoder_frame_output, decoder_test_case, decoder_test_suite, decoder_test_suite_case, decoder_test_run, decoder_test_result | C | as v0.3 | Published versions and frozen suites immutable. |
| decoder_assignment | C | id, scope (platform, tenant), organization_id NULL, meter_id NULL, meter_model_key, comm_model_key, application_protocol_key, protocol_version_key, selector_key, firmware_key, decoder_version_id, valid_during, specificity (computed), scope_key (computed, NOT NULL) | **Changed (C6):** see section 10. Every `*_key` is a value or `'*'`, never NULL. EXCLUDE (scope_key, valid_during &&) blocks exact duplicates. |
| decoded_message | T | as v0.3, plus outcome values `ambiguous_decoder`, `pending_resolution`; `selection_candidates` (jsonb) when ambiguous | |

### G. Observations and attribution

| Table | Class | Key columns | Notes |
|---|---|---|---|
| meter_reading | T | id, recorded_at, organization_id, meter_id, meter_register_id, observation_kind (electronic, manual), decoded_message_id NULL, decoded_received_at NULL, manual_submission_id NULL, measured_at, measured_earliest, measured_latest, measured_at_basis, received_at NULL, value, unit, quality_status, superseded_by NULL | **Changed (C5):** actual observations only. CHECK: electronic ⇒ decoded_message_id set and manual_submission_id NULL; manual ⇒ the reverse. `received_at` is copied from the raw message for electronic readings and NULL for manual ones. Partitioned by `recorded_at`. No estimated readings. |
| manual_reading_submission **(new)** | T | id, recorded_at, organization_id, meter_id, meter_register_id, submitted_value, observed_at_reported (text), observed_earliest, observed_latest, channel (field_app, office, customer_portal, phone), submitted_by, evidence_uri, evidence_sha256, review_status (submitted, approved, rejected), reviewed_by, reviewed_at, review_note | **Need (C5):** manual evidence has a submitter, entry time, supporting evidence and a review. It is never "received" by an integration. Approval creates one `meter_reading` (manual). Rejected submissions stay. |
| measurement, meter_event | T | as v0.3, partitioned by `recorded_at` | |
| measurement_repeat **(new, replaces message_repeat_classification)** | T | id, organization_id, meter_reading_id, reading_recorded_at, repeat_of_reading_id, repeat_of_recorded_at, status (confirmed, probable, uncertain, rejected), rule_code, policy_version_id, evidence, recorded_at, superseded_by NULL | **Need (C4):** a different transmission can carry a measurement already held (overlapping profiles, a manual read of the same value). Classified at the reading level, separate from transmission correlation. |
| reading_attribution | T | id, organization_id, meter_reading_id, reading_recorded_at, custody_id, outcome (definite, uncertain, not_installed, other_custodian_period, unresolved), installation_id NULL, measurement_point_id NULL, basis, policy_version_id, recorded_at, superseded_by NULL | **Changed (C1):** `installation_id` only when `definite`. |
| reading_attribution_candidate **(new)** | T | attribution_id, installation_id NULL, possibility (installed, not_installed) | **Need (C1):** an uncertain attribution must say which outcomes remain possible, with real FKs, instead of choosing one. |
| consumption_interval, consumption_interval_source, data_quality_result | T | as v0.3 | |

### H. Estimation and release

| Table | Class | Key columns | Notes |
|---|---|---|---|
| policy, policy_version, consumption_period | C / T | as v0.3 | |
| estimation_request | T | id, organization_id, consumption_period_id, measurement_point_id, meter_register_id, reason, requested_by, requested_at, status (requested, authorized, calculated, approved, rejected, withdrawn), authorized_by, authorized_at, decided_by, decided_at, decision_note | **Changed (C5):** workflow and authorization only. It no longer holds values or creates readings. |
| consumption_estimate **(new)** | T | id, recorded_at, organization_id, estimation_request_id, measurement_point_id, meter_register_id, estimate_period (tstzrange), estimated_volume, unit, method, policy_version_id, engine_version, calculated_at, status (calculated, approved, rejected, superseded) | **Need (C5):** the calculated substitute for missing or unreliable evidence. It is a volume over a period, not a register observation. Immutable once approved. |
| consumption_estimate_input **(new)** | T | estimate_id, meter_reading_id, reading_recorded_at, role (baseline_start, baseline_end, excluded_anomaly) | Exact readings the estimate was calculated from, including excluded ones and why. |
| consumption_release | T | as v0.3 | Immutable except status to `superseded`. |
| consumption_release_item | T | as v0.3, with basis (actual, manual, estimated, mixed) | Values snapshotted. |
| consumption_release_item_source | T | release_item_id, meter_reading_id NULL, reading_recorded_at NULL, consumption_estimate_id NULL, role (start, end, estimate) | **Changed (C5):** exactly one of reading or estimate (CHECK). |
| release_impact | T | as v0.3 | |

### I. Cross-tenant bridge

| Table | Class | Key columns | Notes |
|---|---|---|---|
| meter_transfer | **B** | see section 7 | Sealed handover envelope. |
| data_access_grant | **B** | id, grantor_organization_id, grantee_organization_id, meter_id, data_period (tstzrange), purpose (late_message_handover, operational_continuity, billing_dispute, regulatory, support), access_mode (view, copy), record_scope (readings, events, raw_evidence, installations), valid_during, basis, meter_transfer_id NULL, approved_by_grantor | **Changed (C2):** bound to purpose, data period and record scope. |
| evidence_share **(new, replaces tenant_handover)** | **B** | id, data_access_grant_id, source_organization_id, source_raw_message_id, source_received_at, target_organization_id, content_sha256, shared_at, shared_by | **Need (C2):** each concrete movement of evidence across a tenant boundary, with source provenance and a hash to verify the copy. FK (source_organization_id, source_raw_message_id, source_received_at) → raw_message keeps the source side tenant-consistent. The target's copy references (target_organization_id, id). |

### J. Projections

meter_current_state, communication_device_current_state: as v0.3 (tenant-scoped, rebuildable).

## 5. Temporal uncertainty (C1)

**Semantics of bounds:** the true installation instant lies in `[installed_earliest, installed_latest]`. The true removal instant lies in `[removed_earliest, removed_latest]`. Equal bounds mean the time is known exactly. NULL removal bounds mean not removed.

| Derived span | Definition | Meaning |
|---|---|---|
| definite_span | `[installed_latest, removed_earliest)` | The meter was certainly installed here. Empty if the bounds overlap. |
| possible_span | `[installed_earliest, removed_latest)` | The meter may have been installed here. |
| uncertainty intervals | `[installed_earliest, installed_latest)` and `[removed_earliest, removed_latest)` | Installed or not is unknown. |

**Reported vs recorded:** `reported_installed` / `reported_removed` keep the value exactly as reported (e.g. "2 March", "week of 15 March"). Bounds are derived from it in the tenant's time zone (a date becomes local midnight to next local midnight). `recorded_at` is when it was entered. Nothing converts a reported date into a precise time.

**Attribution rule:** a reading's own time is an interval `[measured_earliest, measured_latest]` from its time basis and quality.
- Wholly inside one installation's `definite_span` → `definite`, with that installation.
- Wholly outside every `possible_span` of the meter → `not_installed`.
- Anything else (touching an uncertainty interval) → `uncertain`, with a candidate row for each installation it could belong to and a `not_installed` candidate where that is possible.
- Unknown or untrusted reading time → `unresolved`.

**Corrections:** better evidence (a timestamped photo, a signed job card) creates a new installation version with narrower bounds and `corrects_id`. Affected readings get new attribution rows that supersede the old ones. Released consumption is not changed; `release_impact` is raised.

**Constraints:** EXCLUDE (meter_id, definite_span &&) and EXCLUDE (meter_position_id, definite_span &&) on current versions. Possible spans may overlap only in a consistent order (previous `removed_earliest` ≤ next `installed_latest`); that is a transactional check, because uncertainty can legitimately overlap.

## 6. Tenant integrity and historical visibility (C2)

| Class | Examples | Owned by | Who can read |
|---|---|---|---|
| Asset registry | meter, meter_register, communication_device, communication_device_firmware, device_identity, meter_custody, meter_ownership | Platform | A tenant reads registry rows of meters and devices **currently** in its custody. It reads its **own** custody rows, past and present. It doesn't read other tenants' custody periods, except the counterparty and effective time shown on a transfer it is party to. The ingestion router reads identities through a lookup function, not table access. |
| Catalog | models, decoder definitions, policies | Platform or tenant | Shared rows: all tenants. Private rows: owning tenant. |
| Tenant evidence | links, installations, deliveries, raw messages, readings, releases | One tenant | Owning tenant; others only through a grant. |
| Bridge | meter_transfer, data_access_grant, evidence_share, support_access_grant | Platform, naming both parties | Each named party reads the row. Neither gains access to the other's evidence from it. |

**Historical custody is not permission.** Having held a meter doesn't let a tenant read that meter's later evidence, and current custody doesn't let a tenant read earlier evidence. Both need a grant.

**Grants** carry purpose, data period, record scope, access mode and validity. Two access modes:
- `copy`: evidence is copied into the grantee's tenant through `evidence_share` and an integration delivery on the grantee's `tenant_handover` integration. The copy keeps the original `received_at`, gets its own `recorded_at`, and carries `evidence_share_id`. The grantee then works on it entirely within its own tenant, with normal composite keys.
- `view`: read-only access to grantor rows, for disputes, regulators and support. No copies, no derived records in the grantee's tenant.

**Enforcement:**
- **RLS** (database): a row is visible when `organization_id = current_setting('app.org')`, or when a `view` grant exists with grantee = current org, grantor = row org, matching meter and record scope, row `measured_at` inside `data_period`, `purpose = current_setting('app.purpose')`, and now inside `valid_during`.
- **Application:** sets `app.org` from the authenticated membership and `app.purpose` from the endpoint (e.g. the dispute screen sets `billing_dispute`). It checks role permissions to use a purpose. It writes every cross-tenant read to `audit_log`.
- Composite tenant FKs are never relaxed. The only cross-tenant FKs are on bridge tables, which name both organizations explicitly.

## 7. Handover envelope and late-message resolution (C3)

`meter_transfer` is the handover envelope. Drafts can be edited; a sealed envelope is immutable. A correction is a new version with `supersedes_id`.

| Column group | Content |
|---|---|
| Header | id, version, supersedes_id NULL, status (draft, sealed, superseded), meter_id, from_organization_id, to_organization_id |
| Effective time | effective_earliest, effective_latest, effective_reported (text), certainty |
| Terms | late_message_policy (handover_to_previous, retain_with_receiver), history_sharing (none, summary, full) |
| Authorization | approved_by_from, approved_at_from, approved_by_to, approved_at_to, agreement_reference, evidence_uris (with sha256) |
| Content (jsonb, canonical) | physical meter (registry id, model, normalized serial); communication devices and identities; association history (each relevant link as values: device, period, basis, recorded version, source link id); registrations (source integration id, external refs, network server kind, valid period with its closing time); firmware periods |
| Verification | content_sha256 over the canonical content, sealed_at, platform signature |

The association history is a snapshot of values made at sealing, with source ids as provenance. The receiving tenant can use it to resolve messages without reading the transferring tenant's rows.

**Late-message resolution** (in whichever tenant received the message):
1. Compute the event-time interval from the best time basis (device clock if trusted, else earliest gateway time, else network time, else received time widened by `max_delivery_delay`).
2. If the interval lies wholly within the tenant's own custody: resolve against its own links (`own_link`). A link change inside the interval → `ambiguous`.
3. If it lies wholly outside the tenant's custody and wholly inside the period a sealed envelope covers: resolve against the envelope's association history (`handover_envelope`). The outcome is `resolved` to the meter in the envelope, with attribution `other_custodian_period`.
4. If it crosses `[effective_earliest, effective_latest]`, or no sealed envelope covers it, or the envelope's history doesn't cover the device at that time → `unresolved`, kept for investigation.
5. Never reopen a closed registration, extend a link, or edit an envelope to make a message fit.
6. With `handover_to_previous`, a resolved message for the previous custodian's period creates a `copy` grant use and an `evidence_share` to the previous custodian.

## 8. Delivery identity, transmission correlation and repeats (C4)

| Level | What it is | Where | Certainty |
|---|---|---|---|
| 1. Delivery identity | One receipt from one integration | `integration_delivery` | Always certain. Redelivery is recorded only for the same integration plus the same transport message id. |
| 2. Transmission correlation | Several raw messages believed to be one radio transmission | `physical_transmission`, `transmission_observation` | confirmed, probable, uncertain, rejected |
| 3. Repeated measurement | Several readings carrying the same measurement | `measurement_repeat` | confirmed, probable, uncertain, rejected |

**Correlation rules** are versioned per protocol profile in the `transmission_correlation` policy. Examples of evidence: same device identity, same frame counter within the same counter epoch, same payload hash, overlapping gateways with the same fine timestamp, time delta. The 60-second rule (U-01) is one configurable rule, enabled only for the profiles that use it.

- **Frame-counter resets:** a counter that drops back near zero starts a new `counter_epoch` for the device. Matches only happen within one epoch and inside the policy time window, so the same counter value weeks apart is never correlated.
- **Multiple network servers:** messages from different integrations of the same tenant are correlated by the rules above, never merged at delivery level.
- **Never discard:** every delivery, raw message and gateway reception is kept, whatever the correlation.
- **Downstream suppression:** every raw message is decoded. Readings are created only from the representative of a `confirmed` transmission (or `probable`, where the profile's policy allows) and from uncorrelated messages. Readings already created before a correlation was confirmed are excluded downstream via `measurement_repeat`, not deleted.
- **Not suppressed:** `uncertain` correlations never suppress. Register readings are naturally safe (the same register value at the same time adds no consumption). Interval values from uncertain repeats are flagged and held from release calculations until resolved.

## 9. Observations, estimates and timestamps (C5)

| Record | What it is | Times |
|---|---|---|
| meter_reading (electronic) | Register observation decoded from received evidence | measured_at (+ bounds, basis), received_at (from raw message), recorded_at |
| manual_reading_submission | Submitted manual evidence under review | observed_at_reported, observed bounds, recorded_at (entry). No received_at. |
| meter_reading (manual) | Approved manual observation | measured_at = observed bounds' best value, with the bounds, recorded_at (approval). No received_at. |
| consumption_estimate | Calculated substitute volume over a period | estimate_period, calculated_at, recorded_at. No measured_at, no received_at. |
| estimation_request | Authorization and workflow | requested_at, authorized_at, decided_at |
| consumption_release_item | Official released value with basis | release's released_at |

No estimate is stored as a reading. A release item's `basis` says whether it rests on actual, manual, estimated or mixed evidence, and its sources point at the exact readings or estimates.

## 10. Decoder selection (C6)

Identity resolution and payload interpretation are separate steps. Resolution decides which meter and device sent a message. Selection then builds its inputs from the message and from history at the event time:

| Input | Source |
|---|---|
| Meter model | Resolved meter (registry) |
| Communication model | Resolved device (registry) |
| Application protocol and version | Communication model or meter model declarations |
| Selector | fPort plus optional discriminator |
| Firmware / payload-format version | `communication_device_firmware` valid at event time, or a version carried in the payload |
| Tenant | Receiving tenant |

**Precedence:**
1. Tenant scope beats platform scope.
2. Within a scope, an assignment for this specific meter beats any other.
3. Otherwise the highest `specificity` wins (the number of non-`'*'` criteria among meter model, communication model, application protocol, protocol version, selector and firmware).
4. Two or more matches with equal precedence → `ambiguous_decoder`. Nothing is decoded; the candidates are stored for an administrator to resolve by adding a more specific assignment or retiring one.

If a needed input is unknown (for example the meter model, because resolution is `ambiguous`), assignments that require it can't match. If only such assignments exist, the outcome is `pending_resolution`.

**Guardrails:** published versions are immutable, with frozen test suites and reproducible runs (as v0.3). Assignment creation warns when it would create an equal-precedence overlap. Reprocessing with a new version creates new decoded messages and readings. Released consumption is untouched; differences raise `release_impact`.

## 11. Partitioning, uniqueness and foreign keys

| Table | Partition key | Primary key |
|---|---|---|
| integration_delivery, raw_message, gateway_reception | received_at | (id, received_at) |
| decoded_message | raw message's received_at | (id, received_at) |
| meter_reading, measurement, meter_event, manual_reading_submission, consumption_estimate | recorded_at | (id, recorded_at) |

- Received time and recorded time are always set by the MDMS, unlike device time. v0.3's "readings by received time" is replaced by `recorded_at`, because manual readings and estimates are never received.
- Child rows carry the parent's partition key for foreign keys (`raw_message_received_at`, `reading_recorded_at`).
- v0.3's `message_dedup_key` is removed. Nothing has to be globally unique at ingestion, because every delivery is kept and correlation happens afterwards. Correlation for one device is serialized with a per-device advisory lock so that concurrent deliveries can't both be chosen as representative.
- Exclusion constraints stay on non-partitioned tables only.
- Start on plain PostgreSQL with partition-ready keys (D-08).

## 12. Database constraints versus transactional rules

### 12.1 Database

| Rule | Mechanism |
|---|---|
| Tenant references stay within a tenant | Composite FKs; only bridge tables name two organizations |
| Tenant reads isolated; view grants bound to purpose and period | RLS (section 6) |
| One physical meter per model and normalized serial | UNIQUE on meter |
| Registers belong to the meter's model | Composite FKs on meter_register |
| Identities unique within namespace and scope | EXCLUDE on device_identity, integration_registration |
| No overlapping custody, ownership, firmware periods | EXCLUDE |
| Certain installation periods don't overlap per meter or position | EXCLUDE on definite_span |
| Links don't overlap per device or meter channel within a tenant | EXCLUDE on current link versions |
| Reading is electronic xor manual; release source is reading xor estimate | CHECK |
| One representative per transmission | Partial unique index on current observations |
| One current decoding per raw message | Partial unique index |
| No exact duplicate decoder assignment | EXCLUDE on scope_key |
| Sealed envelopes, published decoders, frozen suites, active policies, approved estimates, releases and items immutable | Trigger rejecting UPDATE except allowed status transitions |
| Evidence and history never deleted | No DELETE grant |

### 12.2 Transactional / application

| Rule | Reason |
|---|---|
| Serial normalization and duplicate warning before registration | Model-specific rule data |
| Link periods within the tenant's custody; physical device not linked in two tenants at once (checked against registry at link and transfer time) | Crosses registry and tenant tables |
| Uncertain installation ordering consistent | Uncertainty can overlap legitimately |
| Attribution outcome from interval logic; re-attribution after corrections | Policy and interval reasoning |
| Late-message resolution steps 1 to 6; evidence share on handover | Workflow across bridge tables |
| Envelope content assembled, hashed and signed at sealing; both approvals required | Workflow |
| Correlation rules, counter epochs, suppression decisions | Policy-driven per profile |
| Manual submission review; estimate authorization → calculation → approval with separate approver (U-03) | Workflow with permissions |
| Decoder precedence and ambiguity; assignment overlap warning | Evaluation over candidates |
| Release snapshots, impact detection, superseding releases | Workflow |
| Purpose selection and audit of cross-tenant reads | Application context |
| Projections updated with history; rebuildable | Same transaction |
