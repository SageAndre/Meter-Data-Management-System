# Stage 1a Physical Database Specification: v0.2 Amendment Register

Status: **approved 2026-12-19 (D-27), integrated in [v0.2](stage-1a-physical-spec-v0.2.md).** Source: Sage's technical review of [v0.1](stage-1a-physical-spec.md), 2026-12-19, verdict "return v0.1 for targeted revision; do not proceed to migrations".

This register is the controlled revision. v0.2 of the specification will be produced only after these corrections are approved. Nothing here is a decision until it is approved, and no SQL or migrations are authorized.

The review had not checked the referenced v0.3.1 model, decoding spec v1.0 (D-26) or the stage plan. Each finding below was reconciled against them; the "Assessment" column says where that reconciliation changes the finding.

Columns:
- **Section:** where the finding applies in v0.1.
- **Assessment:** agree, or partly agree, with the reason.
- **Impact:** other tables and documents affected.
- **Status:** `proposed` means awaiting approval.

## 1. Critical findings (P0)

### C-01. Partitioning versus global uniqueness (§4.6, §5, §6)

**Assessment: agree with the rule. The named example is already compatible, but v0.1 is inconsistent about it.**

`decoded_message` is partitioned by the **raw message's** `received_at`, not by its own time (§4.6, v0.3.1 §11). Every decoding of one raw message, including all reprocessing, therefore lands in the same partition. §4.6 specifies the partial unique key as (raw_message_id, raw_message_received_at) WHERE is_current. That key includes the partition key, so PostgreSQL can enforce it on a partitioned table. §6, however, lists the index as (raw_message_id) only, which would not be enforceable. That inconsistency is a defect.

*Checked in a throwaway PostgreSQL 16 instance (same partitioning rules as 18), with no project schema:*
- A partial unique index on (raw_message_id, partition key) WHERE is_current was accepted, and it rejected a second current row.
- The same index without the partition key was refused ("unique constraint on partitioned table must include all partitioning columns").

**Proposed correction:**
1. Add a binding rule to v0.2: every PK, UNIQUE (including partial) and EXCLUDE on a partitioned table includes all partition-key columns. Any global uniqueness that can't meet this moves to a non-partitioned table.
2. Fix §6 to match §4.6.
3. Add an inventory table to v0.2 listing every uniqueness rule on a partitioned table and how it complies:

| Table (partition key) | Uniqueness | Complies |
|---|---|---|
| integration_delivery (received_at) | PK (id, received_at); UQ (organization_id, id, received_at) | Yes |
| raw_message (received_at) | PK (id, received_at); UQ (delivery_id, received_at, ordinal) | Yes. A raw message shares its delivery's received_at (CK). |
| gateway_reception (raw_message_received_at) | PK (id, raw_message_received_at) | Yes |
| decoded_message (raw_message_received_at) | PK (id, raw_message_received_at); partial UQ (raw_message_id, raw_message_received_at) WHERE is_current | Yes, by the shared partition key |
| meter_reading, measurement, meter_event (recorded_at) | PK (id, recorded_at) only. No global uniqueness is specified. | Yes. "One current observation per output" is handled through the current decoding (see S-05). |
| audit_log (see R-01) | PK (id, recorded_at) | Yes |

4. Keep the reviewer's **current-decoding pointer table** as the fallback, used only if decoded_message is ever partitioned by a key other than the raw message's received_at.

**Impact:** decoded_message, raw_message (CK that received_at equals the delivery's), §5, §6. No change to v0.3.1.
**Status:** proposed. PS-P3 is re-proposed with this rule (see §5 of this register).

### C-02. Tenant context is not a security boundary by itself (§2)

**Assessment: agree.** Any role can run `SET app.org = ...`, so RLS keyed on a plain setting trusts the role it is meant to restrict.

**Proposed correction:** a database-verified tenant context.
1. Add a new non-partitioned table, `tenancy.db_session`: token_hash (PK, SHA-256 of a 256-bit random token), user_id, membership_id, organization_id, issued_at, expires_at, revoked_at.
   - It is written only by a SECURITY DEFINER function, `tenancy.open_session(user, organization)`.
   - Only the authentication service role, `mdms_auth`, may execute that function.
   - The function verifies that the user is active and has an active membership in that organization at that moment.
2. The application sets only `app.session_token` per transaction (SET LOCAL).
3. Every RLS policy calls `tenancy.current_org()`. This is a STABLE SECURITY DEFINER function with a fixed `search_path`. It hashes the token, looks up an unexpired, unrevoked session whose membership is still active, and returns its organization. Otherwise it returns NULL, which shows no rows.
   - Changing `app.org` has no effect, because no policy reads it.
   - Changing the token without a valid token for another organization also yields nothing.
4. Writes are protected the same way: WITH CHECK policies require `organization_id = tenancy.current_org()`, so a row can't be inserted under another tenant's id.
5. Role hygiene:
   - `mdms_app` owns nothing, has no BYPASSRLS and is not a superuser.
   - FORCE RLS is set on every tenant table.
   - Grants are explicit per table (R-07).
   - SECURITY DEFINER functions are owned by a dedicated no-login role, have a fixed `search_path = pg_catalog, <schema>`, and have EXECUTE revoked from PUBLIC.
6. Pooling: context is only ever SET LOCAL inside a transaction, so it ends at commit or rollback. The pool runs `DISCARD ALL` on checkout. A request without a transaction gets no context.
7. Workers: each worker job opens a session for one organization through `mdms_auth`, scoped to that job, with a short expiry. Ingestion keeps its separate `mdms_ingest` role (§2), which has no read access to tenant tables.
8. Adversarial acceptance tests are added to Stage 1a criterion 10. Each must fail safe:
   - User A reads Organization B.
   - User A inserts a row with B's id.
   - User A sets `app.org` to B.
   - User A sets an expired or revoked token.
   - A pooled connection is reused after B's transaction.
   - A worker accesses an organization other than its job's.
   - A suspended membership with a still-unexpired token.

**Impact:** new table tenancy.db_session, new role mdms_auth, every RLS policy, implementation-stages.md criterion 10. v0.3.1 §6 enforcement text: `app.org` becomes "derived from a verified session", while `app.purpose` follows the same pattern in 1d.
**Status:** proposed.

### C-03. Envelopes are not preserved byte for byte (§4.5)

**Assessment: agree.** `jsonb` reorders keys, drops whitespace and duplicate keys, and normalizes numbers. v0.1's "exactly as received" was wrong. This also affects the approved principle "original payloads and metadata are always retained".

**Proposed correction:** integration_delivery gets these columns:

| Column | Purpose |
|---|---|
| envelope_raw (bytea NOT NULL) | The bytes as received |
| envelope_sha256 | Hash of envelope_raw |
| envelope_format | For example chirpstack_v4_json, or protobuf |
| envelope_json (jsonb NULL) | The parse, when the format is JSON, for processing |
| parse_status | ok, not_json or malformed. A malformed envelope is still stored. |

For file imports, `import_record.raw_record` becomes bytea plus its encoding. The original file stays in object storage with its SHA-256 (already in §4.5).

**Impact:**
- integration_delivery and import_record.
- Storage roughly doubles for JSON envelopes. Accepted for evidence; can be revisited with compression of envelope_raw (TOAST already compresses).
- Decoding spec §1 wording "store the complete original envelope" is unchanged.

**Status:** proposed.

### C-04. Oversized and missing payloads underspecified (§4.5, PS-P5)

**Assessment: agree.**

**Proposed correction:** raw_message gets these columns:

| Column | Meaning |
|---|---|
| payload_status | normal, oversize, empty, unavailable, malformed |
| payload_length (int NOT NULL when bytes are known) | |
| payload_sha256 | Over the full original bytes, also when oversize |
| payload (bytea NULL) | Set only when payload_status = normal or empty. Never truncated. |

CK constraints:
- normal ⇒ payload set and octet_length(payload) = payload_length ≤ 512.
- oversize ⇒ payload NULL and payload_length > 512.
- empty ⇒ payload_length = 0. The samples have 19 empty Family A payloads.
- unavailable and malformed ⇒ payload NULL, with an adapter note.

For oversize, the envelope (C-03) is the evidence source, and the engine records the outcome `payload_invalid` with a reason of `oversize`.

**Impact:** raw_message, decoded_message outcome reasons, decoding spec §4.3 (the limit is unchanged).
**Status:** proposed. Replaces PS-P5.

## 2. Structural and relational findings (P1)

### S-01. Registration invariants (§4.3)

**Assessment: agree.** One point needs care: when a meter already exists in another tenant's custody, the refusal must not reveal the other tenant or its data (v0.3.1 §6). It says "already registered; request a transfer", which is the Stage 1d route.

**Proposed correction:** `registry.register_meter(...)` is a SECURITY DEFINER function, the only write path for mdms_app into meter, meter_register, meter_custody and the integrated device rows. In one transaction it:
1. Takes the caller from `tenancy.current_org()` and the session user. It never takes caller or organization as arguments.
2. Checks the `meter.register` permission through an active membership.
3. Checks that the model is visible to the organization: platform-owned, or owned by this organization.
4. Normalizes the serial by the model rule, then checks UQ (model, normalized serial). On conflict it refuses with the existing id only if this organization holds custody, otherwise with "registered elsewhere".
5. Creates one meter_register row for each of the model's registers. Composite FKs enforce that they come from the same model.
6. Checks that the custody period does not overlap (EX).
7. Creates the integrated device and identities (S-02).
8. Writes the audit_log row.

Everything commits or rolls back together.

**Impact:** registry tables (writes only via functions), audit_log, permission seed rows.
**Status:** proposed.

### S-02. Identity scope enforcement and NULL handling (§4.3)

**Assessment: agree. This is a real defect.** In an exclusion constraint, NULL never equals NULL. v0.1's `coalesce(scope_ref_id)` named no replacement value, so two global DevEUIs with NULL scope would never conflict.

**Proposed correction:**
1. device_identity gets `uniqueness_scope` (copied from the namespace) and `scope_ref_id uuid NOT NULL`. For global scope, scope_ref_id is a fixed all-zero UUID, so there are no NULLs at all.

| uniqueness_scope | scope_ref_id must be |
|---|---|
| global | 00000000-0000-0000-0000-000000000000 |
| manufacturer | a manufacturer id (the device model's manufacturer) |
| integration | an integration id |
| organization | an organization id |

2. A composite FK (namespace_id, uniqueness_scope) → identity_namespace (id, uniqueness_scope) stops the scope being copied wrongly.
3. CK ties scope to the sentinel: global ⇔ the zero UUID.
4. A BEFORE INSERT trigger verifies that a non-global scope_ref_id exists in the matching table and, for manufacturer scope, equals the device model's manufacturer. A polymorphic FK isn't possible in plain SQL; the alternative is four nullable FK columns with an exactly-one CK, which v0.2 can use if you prefer pure FKs.
5. The EX becomes (namespace_id, scope_ref_id, identity_value, valid_during) with all columns NOT NULL.
6. The same NULL review is applied to every UQ and EX in v0.2, using NULLS NOT DISTINCT where NULL is meaningful. Examples: the role code per organization, catalog keys with `organization_id NULL`. The "coalesce(...)" shorthand in v0.1 §4.2 is replaced everywhere by explicit NULLS NOT DISTINCT.

**Impact:** device_identity, identity_namespace (UQ (id, uniqueness_scope)), role, manufacturer, policy, decoder_definition uniqueness.
**Status:** proposed.

### S-03. Clock convention precedence (§4.2, PS-P4)

**Assessment: agree that precedence is needed.** Decoding spec v1.0 §7.2 (approved) already separates conventions by **clock source**, which is also the reviewer's concern: a device convention must not apply to a meter timestamp. Separating by source makes the reviewer's single chain unnecessary.

**Proposed rule:** resolution uses the timestamp's `clock_source` from the decoder output, at the reference time.

| clock_source | Precedence (first match wins) |
|---|---|
| meter | 1. individual meter → 2. meter model → 3. `unknown_unverified` |
| communication_device | 1. individual communication device → 2. communication device model → 3. `unknown_unverified` |
| unknown | always `unknown_unverified`: no UTC candidate, flagged |

- At the same level, a tenant row beats a platform row.
- Two rows at the same level, tenant scope and time block each other by EX, so ambiguity can't arise.
- CK: scope meter or meter_model ⇒ clock_source = meter. Scope communication_device or communication_device_model ⇒ clock_source = communication_device.
- The fallback never borrows the other source's convention.
- The result records which row was applied (its id) in `output.timestamps[].normalization`, as v1.0 already requires.

The reviewer's order (meter, meter model, device, device model) is the same as this rule for meter timestamps. It differs only in that it would let a device convention fill a gap for a meter timestamp, which the approved spec rules out.

**Impact:** clock_convention CKs, decoding spec §7.2 (clarified, not changed).
**Status:** proposed.

### S-04. Decoder lifecycle transitions and test-run integrity (§4.2, PS-P2)

**Assessment: agree, with one conflict.** The reviewer's "tested → draft" conflicts with approved decoding spec §9: content is immutable from Tested. A tested version can't go back to editable.

**Proposed transitions:**

| From | To | Condition |
|---|---|---|
| draft | tested | A passing run exists for this version's exact content_sha256 against the definition's latest frozen suite |
| draft | withdrawn | Author abandons it |
| tested | approved | Approver ≠ author; holds `decoder.approve`; the approval names the passing run |
| tested | withdrawn | Rejected in review. Changes go into a **new version** copied from it, and the withdrawn one stays as the audit record. |
| approved | retired | With a reason. Existing assignments must end first, or end in the same transaction. |
| retired, withdrawn | none | Terminal |

Integrity:
1. Remove `tested_run_id`, which created the circular reference. Add two columns instead: `approved_run_id` NULL and `approved_content_sha256`.
2. Composite FK (approved_run_id, id, approved_content_sha256) → decoder_test_run (id, decoder_version_id, content_sha256). The approved run must belong to this version and this exact content.
3. CK: approved_content_sha256 = content_sha256.
4. Creation order: version (draft) → run (references version and hash) → status update. There is no cycle.
5. decoder_test_run gets `suite_revision`. Its FK goes to the frozen suite, which is immutable, so a later suite revision can't change what an earlier run meant.
6. A trigger enforces the transition table. Failed runs are kept, but can't satisfy the tested or approved conditions.
7. **Open question for you:** when a newer frozen suite exists, may an approved version still be newly assigned, or must it first pass the newest suite? Recommendation: it must pass the newest suite before a new assignment. Existing assignments are not affected.

**Impact:** decoder_version, decoder_test_run, decoder_assignment trigger, decoding spec §9 (adds `withdrawn`; to be recorded as a clarification).
**Status:** proposed.

### S-05. Observations bound to the authoritative resolution (§4.7)

**Assessment: agree.** This matches approved rule D-19/scenario B: a late message is never attributed to a newly linked meter.

**Proposed correction:**
1. message_resolution gets UQ (organization_id, id, meter_id). It stays non-partitioned (v0.3.1 §11 doesn't partition it).
2. meter_reading, measurement and meter_event get `message_resolution_id`.
3. Composite FK (organization_id, message_resolution_id, meter_id) → message_resolution. An observation's meter is the resolved meter, by FK, and can't be chosen independently.
4. A trigger requires the resolution to be current with outcome `resolved`, and the decoded message to be for the same raw message. This also enforces that an observation exists only for the current decoding.
5. Composite FK (meter_register_id, meter_id) → meter_register (id, meter_id). This adds UQ (id, meter_id) on meter_register, so a register of another meter is impossible.
6. A trigger checks that `output_ref` exists in decoded_message.output.observations.
7. When a resolution is superseded, the observations derived from it are superseded too, in the same transaction, by the re-resolution worker.

**Impact:** message_resolution, meter_register, all three observation tables, the re-resolution workflow.
**Status:** proposed.

## 3. Other design risks (P2)

| ID | Section | Correction | Impact | Status |
|---|---|---|---|---|
| R-01 | §4.1, §5 | audit_log uses `recorded_at` (when written) as its partition and PK column. `occurred_at` stays as the business time of the action. | audit_log | proposed |
| R-02 | §4.7 | meter_reading.value numeric(28,9) and measurement.value_numeric numeric(28,9). These match the decoding spec's 28-digit exact decimals. A value needing more scale is rejected by the engine with a warning, never rounded silently. | observations, decoding spec §4.3 | proposed |
| R-03 | §4.7 | measurement carries `value_kind`, copied from measurement_type via composite FK (measurement_type_id, value_kind). CK: numeric ⇒ value_numeric set; boolean ⇒ value_bool; text/enum ⇒ value_text. | measurement, measurement_type (UQ (id, value_kind)) | proposed |
| R-04 | §4.7 | meter_event.event_type becomes `event_type_id` with a composite FK → measurement_type (id, category) where category = event. | meter_event, measurement_type | proposed |
| R-05 | §4.6 | `decoded_message.selection` gets a JSON Schema (`decoding-selection.schema.json`): inputs used, assignment id and precedence basis, candidates with specificity on ambiguity, frame match details. Validated before insert. | new schema file in docs/decoding/schema | proposed |
| R-06 | §2, §4.3 | Function catalogue in v0.2: every SECURITY DEFINER function with owner role, fixed search_path, EXECUTE grantees, arguments and the invariants it checks. Covers register_meter, open_session, current_org and the identity lookup for mdms_ingest. | §2 | proposed |
| R-07 | §2 | Explicit grant matrix per role × table × privilege, replacing "SELECT/INSERT on all tables". Registry writes only via functions. | §2 | proposed |
| R-08 | §5 | If partitioned: partitions are created 3 months ahead by a scheduled job. A DEFAULT partition exists only as a safety net and is alerted on when non-empty. A missing-partition check runs daily. Detaching or dropping is never automatic. | §5 | proposed |
| R-09 | §4.5 | Import model: the file is registered once (UQ on hash). Each record is processed in its own transaction, keyed by (import_file_id, record_number), so a retry skips decided records. The file reaches a final status (complete, partially_rejected, failed) with counts. Re-import of the same file is refused; a corrected file is a new file. | import_file (status, counts), import_record | proposed |
| R-10 | §4.5, §4.7 | Full physical definitions in v0.2 for tables v0.1 listed as "as v0.3.1": measurement_repeat, physical_transmission, transmission_observation, message_resolution, capability, meter_model_capability, decoder_test_suite and decoder_test_suite_case. | v0.2 completeness | proposed |

## 4. PostgreSQL 18 baseline (PS-P6 clarification)

v0.2 will state:
- PostgreSQL 18, minimum minor version 18.1 or the latest minor at implementation time, whichever is newer.
- Built-in `sha256(bytea)` is used for hashes; no pgcrypto.
- Built-in `uuidv7()` is used for keys.
- `btree_gist` is the only extension.

## 5. Proposals PS-P1 to PS-P6 after review

| ID | Review position | Proposed v0.2 status |
|---|---|---|
| PS-P1 Text + CHECK enumerations | Approve | Ready to record as approved, on your confirmation |
| PS-P2 Derived active/superseded | Approve with amendment | Amended by S-04 |
| PS-P3 Monthly partitioning from day one | Revise | Re-proposed with the C-01 rule, the compliance inventory and R-08 |
| PS-P4 Clock convention table | Approve | Amended by S-03 |
| PS-P5 Oversize handling | Revise | Replaced by C-04 |
| PS-P6 PostgreSQL 18, schemas, UUIDv7 | Approve with clarification | Clarified in §4 above |

## 6. Questions for you

1. C-01: do you accept that the decoded_message rule already complies, because it shares the raw message's partition key, with the pointer table kept only as the fallback?
2. S-02: should the scope reference be one column with a trigger check, or four nullable FK columns with an exactly-one CK (pure FKs, more columns)?
3. S-04: must an approved decoder pass the newest frozen suite before a new assignment?

---

## 7. Revision 2 (2026-12-19): Sage's response and the correction round

Sage agreed with the direction of the register and asked for one correction round before v0.2. The decision column of Sage's approval table arrived empty. The positions below are taken from Sage's text, and **formal approval is pending until Sage confirms them**.

| Item | Sage's stated position | Result in this round |
|---|---|---|
| C-01 | Accept, with conditions: §6 matches §4.6 exactly; compliance inventory included; raw message / delivery time relation enforced by composite FK; binding rule for all future partitioned constraints | All four conditions written into v0.2 §5 |
| PS-P3 | Approve, subject to the C-01 conditions and R-08 | v0.2 §5 |
| S-02 | Four nullable FK columns with an exactly-one check, a generated non-null scope key, sentinel forbidden as a real id, and the namespace's scope authoritative | Revised below (S-02 r2) |
| S-04 | Newest-suite requirement accepted, with a separate qualification record that leaves the original approval evidence unchanged | Revised below (S-04 r2) |
| R-02 | Must be resolved before approval | Resolved below (R-02 r2) |
| C-02, C-03, C-04, S-01, S-05, R-08 | Additional conditions | Added below |
| Others (C-03, C-04, S-01, S-03, S-05, R-01, R-03..R-10, PS-P1, P2, P4, P5, P6) | Approved in substance ("I would approve most of the proposed corrections") | Incorporated in v0.2, awaiting formal confirmation |

### R-02 r2. Numeric precision without silent rounding

**Finding confirmed.** In a throwaway PostgreSQL 16 instance, `numeric(28,9)` silently rounded 1.0123456789 to 1.012345679. Sage was right: the column type itself rounds.

**Rule (proposed):**
1. **Storage type:** observation values (`meter_reading.value`, `measurement.value_numeric`) are **unconstrained `numeric`**. This type never rounds on insert and keeps the decoded representation, including trailing zeros.
2. **Supported range** (a CHECK constraint that rejects, never rounds):

   | Limit | Rule |
   |---|---|
   | Integer part | At most 19 digits: abs(value) < 10^19 |
   | Fractional part | At most 9 digits after trailing zeros are trimmed: scale(trim_scale(value)) ≤ 9 |
   | Total | At most 28 digits, implied by the two limits above |

   - "28 digits" here means **total precision**: digits before plus after the decimal point, ignoring leading integer zeros and trailing fractional zeros.
   - **Maximum scale** is defined separately as 9.
   - The same scratch instance confirmed that this CHECK rejects 1.0123456789 and 10^19, and keeps 1.123456789000 exactly.
3. **Engine arithmetic:** exact decimal with 28 significant digits, as in decoding spec §4.3. Any operation that would need rounding, or any result outside the storage range, is **rejected**:
   - The field's presence becomes `invalid`, with warning `precision_exceeded` or `range_exceeded`.
   - `value` becomes null.
   - The raw bytes, raw value and the exact intermediate decimal string are kept in the decoded output's evidence.
   - No observation is created from that field.
4. **Register ranges:**
   - Cumulative registers with large integer parts are covered: 19 integer digits far exceeds any realistic water register.
   - Values with small magnitudes but many decimals are covered up to 9 decimals. That is finer than 1 µL in m³, so it is enough for every unit in the samples.
   - A model whose register needs more scale must declare it, which needs a schema change. It is not silently accepted.

**Conflict with an approved document:** decoding spec v1.0 §4.3 (approved, D-26) says that when a result exceeds precision the engine rounds half-even and adds a `precision_rounded` warning. That rounding is visible, but it is still rounding. Rule 3 replaces it with rejection. This is proposed as **DF-A1, an amendment to the approved decoding spec**, and needs your explicit approval.

### S-02 r2. Identity scope with real foreign keys

device_identity columns:

| Column | Rule |
|---|---|
| namespace_id | FK to identity_namespace |
| uniqueness_scope | **Not selectable.** Filled by the composite FK (namespace_id, uniqueness_scope) → identity_namespace (id, uniqueness_scope). The insert path (registration function) always copies it from the namespace. A change to a namespace's scope is refused while identities reference it. |
| global_scope | boolean NOT NULL DEFAULT false |
| scope_manufacturer_id | NULL, FK to manufacturer |
| scope_integration_id | NULL, FK to integration |
| scope_organization_id | NULL, FK to organization |
| scope_key | uuid, generated: coalesce of the three FK columns, or the reserved global sentinel when global_scope. NOT NULL. |

CK constraints:
- Exactly one of the following is set: global_scope = true, scope_manufacturer_id, scope_integration_id, scope_organization_id.
- The one that is set matches uniqueness_scope: global ⇔ global_scope, manufacturer ⇔ scope_manufacturer_id, and so on.

For manufacturer scope, a composite FK (communication_device_id, scope_manufacturer_id) → communication_device's model manufacturer makes the scope equal the device's manufacturer. This needs `manufacturer_id` carried on communication_device, filled from its model by composite FK.

Exclusion: EX (namespace_id, scope_key, identity_value, valid_during). Every column is NOT NULL.

**Sentinel protection:**
- The reserved value is `00000000-0000-0000-0000-000000000000`.
- organization, manufacturer and integration have CK id ≠ the sentinel.
- `uuidv7()` can never produce it.

### S-04 r2. Approval evidence separate from suite qualification

- **decoder_version** keeps the original approval evidence, unchanged forever: approved_run_id, approved_content_sha256, approved_by, approved_at, with the composite FK to the run as in S-04.
- **decoder_version_suite_qualification** (new, non-partitioned). It is immutable and append-only.

  | Columns | Keys and constraints |
  |---|---|
  | id, decoder_version_id, content_sha256, suite_id, suite_revision, test_run_id, outcome (qualified, failed), qualified_at, recorded_by | Composite FK (test_run_id, decoder_version_id, content_sha256, suite_id) → decoder_test_run. Composite FK (suite_id, suite_revision) → frozen decoder_test_suite. UQ (decoder_version_id, suite_id) WHERE outcome = 'qualified'. |

  - The approval run also creates a qualification row for its suite.
- **New assignment rule:** a trigger on decoder_assignment INSERT requires a `qualified` row for the version against the **newest frozen suite** of its definition.
  - Existing assignments are unaffected when a newer suite is frozen.
  - A failed qualification blocks new assignments only.
  - Decoder content never changes.

### Additional conditions

| ID | Condition added |
|---|---|
| C-02 | `tenancy.open_session` returns the raw token **once**, to the `mdms_auth` caller only, and stores only its SHA-256. The token is carried in memory, never in a URL, and is excluded from application logs. Parameter logging is disabled for the session-opening call (`log_parameter_max_length = 0` for `mdms_auth`, `log_statement` not `all`). The application sets it with `set_config(..., true)`, not interpolated SQL. Revocation sets `revoked_at`; logout, membership end and user disable revoke all of the user's sessions in the same transaction. `current_org()` **fails closed**: any error, missing, expired, revoked or unverifiable token returns NULL, and every policy treats NULL as no access. A token is bound to one transaction's use by the application and never reused across tenants. |
| C-03 | `envelope_sha256 = sha256(envelope_raw)`. It is always computed over the received bytes, never over the parsed JSON. CK enforced in the database. |
| C-04 | An empty payload is a **zero-length bytea**, not NULL: payload_status = empty, payload = '\x', payload_length = 0, and payload_sha256 = the SHA-256 of empty input. |
| S-01 | A duplicate refusal for a meter held by another tenant reveals nothing: no meter id, serial echo, custodian, period or existence detail beyond "this serial can't be registered; contact support or request a transfer". The duplicate attempt is written to audit_log under the caller's tenant, and a platform-level alert row is created for support. |
| S-02 | The sentinel is forbidden as a real id (CK on organization, manufacturer, integration). |
| S-04 | Suite qualification as above. |
| S-05 | Superseding a resolution and superseding its derived observations happen in one transaction, inside the `observation.supersede_resolution(...)` function. A DEFERRABLE INITIALLY DEFERRED constraint trigger checks at commit that no current observation references a superseded resolution. |
| R-08 | If the DEFAULT partition holds any row: the daily check alerts, and partition creation for the affected range is blocked until recovery. **Recovery procedure:** create the missing partition as a standalone table; within one transaction move the matching rows out of DEFAULT into it (INSERT … SELECT, then DELETE from DEFAULT; mdms_owner only); attach it; verify row counts and hashes before and after; record the operation in audit_log. Evidence rows keep their ids and timestamps, so references stay valid. |
