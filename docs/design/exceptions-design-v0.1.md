# Exceptions design v0.1 (W3)

Status: **draft for product-owner review** (2026-12-22). Nothing here is approved. It expands OW-P6 of the operational workspace plan into a database design so that W3 can be built once approved. Proposals are numbered EX-P1..P9, questions EX-Q1..Q4. The answer to OW-Q2 in §2 is **a proposal, not the product owner's answer**.

No migrations or code accompany this document.

## 1. What an exception is

An exception is a stored, actionable operational problem about one subject (a meter, a device identity, an integration, a raw message or an installation). It has a reason in plain words, the evidence behind it, a severity, when it was first and last detected, and a resolution status. It is not a coloured indicator computed on screen: it exists as a record, it has a history, and it is never deleted.

Exceptions sit beside the evidence, never in place of it. Detecting or closing an exception changes no reading, message, decoding or installation.

## 2. Proposed answer to OW-Q2 (not approved)

**EX-P1 Severities.** Three levels: `information`, `warning`, `critical`. Each type has a default (§6). An organization can change the severity per type; the severity in force at detection is stored on the exception, so a later change does not rewrite old records.

**EX-P2 Automatic resolution, by kind of exception.**
- A **condition** exception describes a state that is either true now or not (a meter is Offline, a meter has no installation). It may resolve automatically when the condition clears, but only on positive evidence that it cleared (for example the new uplink that ended the silence), and that evidence is recorded on the exception. An organization can switch automatic resolution off per type, so that a person must always close it.
- An **event** exception describes something that happened (a payload failed to decode, a register went backwards). The event stays true forever, so it never resolves by itself. A person resolves it (the cause was dealt with) or dismisses it (not a problem). The one automatic exception: if every message it refers to is later reprocessed with a successful result, it resolves with the new decoding as its evidence.
- Nothing resolves because time passed or because data stopped arriving.

## 3. Tables (EX-P3)

All tables carry `organization_id`, use row-level security like the rest of the schema, and use composite tenant keys where they reference tenant rows.

**`catalog.exception_type`** (platform catalog, read by all organizations)

| Column | Meaning |
|---|---|
| `code` | e.g. `meter_not_reporting`, primary key |
| `category` | `communication`, `data_processing`, `data_quality`, `asset_operations` |
| `kind` | `condition` or `event` (§2) |
| `subject_kind` | what the exception is about: `meter`, `meter_register`, `device_identity`, `integration_device`, `installation` |
| `default_severity` | §2 |
| `auto_resolve_default` | true for condition types, false for event types |
| `parameters_default` | jsonb, e.g. a grace period |
| `description` | plain words, shown in the worklist help |

**`ops.exception_type_setting`** (per organization, effective-dated)
`organization_id`, `type_code`, `enabled`, `severity`, `auto_resolve`, `parameters`, `valid_during`. One row at a time per type (exclusion constraint). A change closes the current row and starts a new one, as with reporting profiles.

**`ops.exception`**

| Column | Meaning |
|---|---|
| `id`, `organization_id`, `type_code` | |
| `category`, `severity` | copied at detection |
| `subject_kind`, `subject_key` | `subject_key` is the canonical key used for "one open exception per subject", e.g. the meter id, or meter id + register code |
| `meter_id`, `meter_register_id`, `device_identity_id`, `integration_id`, `external_device_ref`, `installation_id` | the subject's references, nullable per kind |
| `reason` | plain words, written by the detector, e.g. "No uplink for 3 days 4 h; offline after 72 h (Daily reporting)" |
| `evidence` | jsonb snapshot of the values that triggered it: times, profile, outcomes, counts |
| `evidence_refs` | references to the triggering records (raw message id and received time, reading id, resolution id), the most recent 50 for grouped events |
| `first_detected_at`, `last_seen_at`, `occurrence_count` | |
| `status` | `open`, `acknowledged`, `resolved`, `dismissed` |
| `closed_at`, `closed_by_kind` (`user` or `system`), `closed_by_user_id`, `close_reason`, `clearing_evidence` | set once, when it closes |
| `suppress_until` | only on dismissed exceptions (§4) |
| `previous_exception_id` | the earlier closed exception for the same type and subject, if any |
| `detector_run_id` | the run that first raised it |

**`ops.exception_event`** (insert only): `exception_id`, `at`, `action` (`detected`, `recurred`, `acknowledged`, `severity_changed`, `resolved`, `auto_resolved`, `dismissed`), `actor_kind`, `actor_user_id`, `reason`, `evidence`. Every change to an exception writes one row here and an audit entry.

**`ops.detector_run`**: `organization_id`, `type_code`, `started_at`, `finished_at`, `checked_from`, `checked_to` (the evidence window, by received time), `subjects_checked`, `raised`, `recurred`, `auto_resolved`, `error`. This records that a check actually ran, so "no exception" can be told apart from "never checked", the same distinction as missing data versus poor health.

## 4. Lifecycle rules (EX-P4)

- **States.** `open` → `acknowledged` (someone is on it) → `resolved` or `dismissed`. `open` can go straight to `resolved` or `dismissed`. Closed is final.
- **One open exception per type and subject** (open or acknowledged). A repeat while open updates `last_seen_at`, adds to `occurrence_count` and appends to `evidence_refs`; it writes a `recurred` history row.
- **Never reopened.** If the problem comes back after closure, a new exception is raised with `previous_exception_id` pointing to the closed one. Closed records keep exactly what was known when they closed.
- **Closing by a person** needs a reason (database check). Dismissing may set `suppress_until`; until then the detector records occurrences on the dismissed exception's history without raising a new one. Default suppression: none (EX-Q1).
- **Automatic closing** writes `closed_by_kind = 'system'` and the clearing evidence (§2).
- **Never deleted.** No DELETE grant for any application role, and a trigger refuses DELETE for everyone else. Columns other than `last_seen_at`, `occurrence_count`, `evidence_refs`, `severity` and the closing fields cannot change (the existing `ops.allow_update_only` guard), and closing fields can be set only once.

## 5. Detection (EX-P5)

- Each type has one detector, a database function `ops.detect_<type>(window)` running as the definer role for the caller's organization. It reads only evidence (messages, resolutions, decodings, observations, installations, communication state) and writes only `ops.exception`, `ops.exception_event` and `ops.detector_run`.
- A periodic command, `python -m mdms.exceptions.detect`, runs every enabled detector for every organization under a system session (actor kind `system`, audited as such). Each run continues from where the previous successful run for that type stopped (`checked_to`), by received time, so late messages are still checked and nothing is checked twice. Running it twice in a row raises nothing new.
- Condition detectors evaluate the current state of every subject in custody and also look for clearing evidence on open exceptions of that type.
- Detection time (`first_detected_at`) is when the run found it. The times of the evidence are kept in `evidence`. Neither replaces the other.
- Later, the intake worker can call the processing detectors right after decoding, and a scheduler (Celery) can run the command. Neither changes the tables.

## 6. Types in W3 (EX-P6)

Detectable with today's data. Severities and automatic resolution are the proposed defaults.

| Type | Category | Kind | Subject | Detected when | Default severity | Closes |
|---|---|---|---|---|---|---|
| `meter_not_reporting` | Communication | condition | meter | Communication state is Offline under the profile that applies (W2). Not raised for Unknown. | warning | Automatically on the next uplink (its raw message is the clearing evidence), or by a person |
| `communication_gap` | Communication | event | meter | Two consecutive uplinks further apart than the offline threshold that applied then, even if the meter is back. One exception per gap. | information | By a person |
| `unrecognised_device` | Communication | condition | integration + external device reference | Messages with resolution outcome `unresolved` or `outside_custody` | warning | Automatically when that device's messages are re-resolved to a meter, or by a person |
| `identity_conflict` | Asset operations | condition | integration + external device reference | Resolution outcome `ambiguous` | critical | Automatically when re-resolution is no longer ambiguous, or by a person |
| `decoding_failure` | Data processing | event | meter | Decoding outcome `payload_invalid` or `engine_error`, grouped per meter while open | warning | By a person, or automatically when every referenced message is reprocessed successfully |
| `unsupported_payload` | Data processing | event | meter + fPort | Decoding outcome `no_frame`, `ambiguous_decoder` or `ambiguous_frame` | warning | As `decoding_failure` |
| `invalid_reading` | Data processing | event | meter register | Reading quality `suspect` or `rejected`, or decoded with warnings | information | By a person |
| `out_of_order_reading` | Data quality | event | meter register | Meter time going backwards, or the register value falling without a rollover | warning | By a person |
| `possible_duplicate` | Data quality | event | meter | Transmission correlation or measurement repeat with status `probable` or `uncertain` | information | By a person, or automatically when every referenced classification is superseded by `confirmed` or `rejected` |
| `meter_without_installation` | Asset operations | condition | meter | In custody with no current installation for longer than a grace period (parameter, proposed 7 days) | information | Automatically when an installation starts, or by a person |

Not in W3: `suspicious_consumption` (needs the OW-Q3 rule), `unresolved_handover` (Stage 1d), battery and signal verdicts (OW-Q6).

## 7. What the database enforces (EX-P7)

- Tenant isolation by row-level security on every table, and composite tenant keys to subjects.
- At most one open or acknowledged exception per organization, type and subject key (partial unique index).
- Valid status changes only, closing fields set once, a reason on every closure by a person (trigger and checks).
- No deletion of exceptions, their history or detector runs.
- History rows are insert only.
- Severity and category on the exception are the ones in force at detection.

## 8. Permissions, API and screens (EX-P8, EX-P9)

- Reading exceptions: any member of the organization. Acknowledging, resolving and dismissing: a new permission `exception.manage`. Changing type settings: `organization.manage`.
- API: `GET /api/exceptions` (filters: category, type, severity, status, subject, age; sorted by severity then age), `GET /api/exceptions/{id}` (record, history, evidence links), `POST .../acknowledge|resolve|dismiss` (reason required for the last two), `GET/PUT /api/exception-types` (organization settings), and open exceptions on the meter profile and client meter rows.
- Screens: an exceptions worklist beside its detail (W1 layout), counts by category and severity for the management starting point (W6), and open exceptions on the meter overview. Every exception links to its evidence: the message, decoding, reading or installation behind it.

## 9. Questions

- **OW-Q2** (product owner): accept EX-P1 and EX-P2, or require a person to close every exception?
- **EX-Q1** Should dismissing suppress the same type for that subject for a default period (for example 7 days), or only when the person sets one?
- **EX-Q2** Grace period before `meter_without_installation`: 7 days after custody starts?
- **EX-Q3** Group decoding failures per meter (proposed, keeps the worklist short) or raise one per message?
- **EX-Q4** Should an exception be assignable to a named person in W3, or is acknowledging enough for now?
