# Validation Scenarios for Relational Model v0.3.1

Each scenario is walked through [relational-model.md](relational-model.md). Names, identifiers and values are illustrative. Times are UTC unless marked local; tenant time zone is Africa/Gaborone (UTC+2).

Each scenario lists: records created or updated, temporal and identity rules, database constraints, transactional rules, expected result, failure and ambiguity handling, and evidence that history is preserved.

---

## Scenario A: Physical meter lifecycle with uncertain timing

**Story:** Organization X receives meter M1 (integrated LoRaWAN module), stocks it, installs it at a school, removes it, returns it to stock and installs it at a clinic. The removal date is known only to the day. The clinic installation date is known only to a range.

**Correction of v0.3's 2 March contradiction.** v0.3 stored the removal as a range ending at 2027-03-02 (an instant, midnight) labelled "day certainty", then attributed a reading taken during 2 March to the school installation with medium confidence. That was contradictory: if the range ended at midnight, the reading came after removal; if the date was only known to the day, the system could not know either way. v0.3.1 stores the whole day as the removal uncertainty interval and refuses a definitive answer inside it.

### Records

| Step | Records |
|---|---|
| A1 Receive | Registry: `meter` M1 (model WM-15, serial as printed "000125", normalized "000125"), `meter_register` R1, `communication_device` C1, `device_identity` (DevEUI), `meter_custody` (X, MTR-1001). Tenant X: `meter_delivery`, `meter_delivery_item` (accepted), `meter_communication_link` L1 (M1↔C1, factory_integrated), `meter_status_history`, `audit_log`. |
| A2 Stock | `inventory_movement` (put_away WH1), `meter_current_state`. |
| A3 Install | `meter_installation` I1 at MP-SCH: reported_installed "2027-01-10 08:30" (job card with time), installed_earliest = installed_latest = 2027-01-10 06:30Z. `installation_register_value` (initial). |
| A4 Remove | New version of I1 (`corrects_id` → previous version): reported_removed "2 March" (job card, date only), removed_earliest 2027-03-01 22:00Z, removed_latest 2027-03-02 22:00Z (local midnight to midnight). `installation_register_value` (final 214.880). `inventory_movement` (return_from_field WH1). |
| A5 Reinstall | `meter_installation` I2 at MP-CLN: reported_installed "between 18 and 20 March", installed_earliest 2027-03-17 22:00Z, installed_latest 2027-03-20 22:00Z. |
| A6 Attribution | `reading_attribution` per reading, with `reading_attribution_candidate` rows where uncertain (table below). |
| A7 Correction | A timestamped removal photo shows 2027-03-02 09:15 local. New I1 version: removed_earliest = removed_latest = 2027-03-02 07:15Z, report_source photo, correction_reason. Affected readings get superseding attributions. |

### What the system can establish (before the photo)

| Reading (measured, trusted clock ±5 min) | Outcome | Why |
|---|---|---|
| 2027-03-01 18:00Z | **definite**, I1 | Inside I1's definite span `[01-10 06:30Z, 03-01 22:00Z)` |
| 2027-03-02 05:00Z | **uncertain**: candidates I1 (installed) and not_installed | Inside the removal uncertainty interval |
| 2027-03-02 12:00Z | **uncertain**: candidates I1 and not_installed | Same |
| 2027-03-10 12:00Z | **not_installed** | Outside every possible span (meter in stock) |
| 2027-03-19 12:00Z | **uncertain**: candidates I2 and not_installed | Inside I2's installation uncertainty interval |
| 2027-03-25 12:00Z | **definite**, I2 | Inside I2's definite span `[03-20 22:00Z, ∞)` |

### After the photo correction (A7)

| Reading | New outcome | Old attribution |
|---|---|---|
| 2027-03-02 05:00Z | **definite**, I1 (before 07:15Z) | superseded, still readable |
| 2027-03-02 12:00Z | **not_installed** (after 07:15Z) | superseded, still readable |

### Rules, constraints, results

| Aspect | Detail |
|---|---|
| Temporal rules | Bounds semantics (model §5). Date-only reports become local-day intervals. A reading's interval must lie wholly in a definite span for a definite answer. |
| Identity rules | Readings tie to M1 via C1 through link L1 (own_link, unchanged throughout). |
| Database constraints | UNIQUE (model, normalized serial); EXCLUDE on definite spans per meter and per position (I1's definite span ends 03-01 22:00Z, I2's starts 03-20 22:00Z: no overlap); EXCLUDE on links; composite tenant FKs. |
| Transactional rules | Installing requires the meter in stock or issued. Possible spans of I1 `[.., 03-02 22:00Z)` and I2 `[03-17 22:00Z, ..)` don't overlap, so the ordering check passes trivially. Re-attribution after correction. |
| Expected result | No reading inside an uncertainty interval is attributed definitively. Readings outside are attributed only where their own time is trusted. |
| Failure / ambiguity | Uncertain readings are visible as such with their candidates. Releases treat them per policy (exclude, or request an estimate). If a reading's clock were untrusted, outcome `unresolved`. |
| Historical integrity | The original "2 March" report, the recorded time, the bounds and the later photo correction all remain. Superseded attributions remain. If the school's March consumption had been released, `release_impact` is raised; the release isn't edited. |

---

## Scenario B: Communication-device reassignment

**Story:** Plug-in module C7 moves from meter A (MTR-2001) to meter B (MTR-2002), both in tenant X, at T1 = 2027-04-10 07:00Z (exact, from the technician's app). Messages from C7 arrive later.

### Records

| Step | Records |
|---|---|
| B1 Before | Tenant X: link L1 (A↔C7, field_fitted, from 2027-01-05). |
| B2 Move | New version of L1 closing it at T1; new link L2 (B↔C7, from T1). Registry identities stay on C7. |
| B3a Late message, trusted gateway time | Delivered 09:00Z by network server replay. `integration_delivery` d1, `raw_message` r1, `gateway_reception` (gateway_time 06:40Z). `message_resolution`: event interval 06:40Z ± 1 s, basis gateway_time → wholly inside L1 → **resolved to A** (own_link L1). Decoding and readings for A. |
| B3b Late message, received time only | Delivered 09:00Z, no device or gateway time. `message_resolution`: interval [03:00Z, 09:00Z] (`max_delivery_delay` 6 h, policy) contains T1 → **ambiguous**. Decoding runs only with assignments not needing the meter model; otherwise `pending_resolution`. No readings. |
| B4 Investigation | Frame counter 3,118 is below every counter seen from C7 since T1 (first after T1 was 3,140). Operator records a manual resolution to A citing that evidence. New `message_resolution` (manual, superseding). Readings for A. |

### Rules, constraints, results

| Aspect | Detail |
|---|---|
| Temporal rules | Event-time interval from the best time basis; ambiguity if a link change falls inside. |
| Identity rules | Resolution uses links valid during the event interval, never the current link. |
| Database constraints | EXCLUDE on links per device and per meter channel (L1 ends at T1, L2 starts at T1). Composite FKs from resolution to link. |
| Transactional rules | Resolution steps (model §7 step 2). Manual resolution requires permission and a recorded reason. |
| Expected result | The late message is attributed to A (B3a automatically, B3b after investigation), never to B by default. |
| Failure / ambiguity | B3b stays ambiguous until someone decides; evidence is kept and visible in an investigation queue. |
| Historical integrity | L1 is closed, not edited or reopened. Every delivery, gateway observation and superseded resolution remains. |

---

## Scenario C: Consumption release and correction

**Story:** Tenant X releases January 2027 for MP-SCH (register R1). Readings are missing for 29 to 31 January and one message has a clock anomaly. An estimate is authorized, calculated and approved; the month is released; a later decoder correction changes the interpretation of some source evidence.

Policies: `boundary_tolerance` v1 (±6 h), `clock_validity` v1 (device time > 48 h from received time = anomaly), `estimation_limit` v1 (up to 7 days, average daily use over the previous 14 days).

### Records

| Step | Records |
|---|---|
| C1 Period | `consumption_period` 2027-01 (local calendar month). |
| C2 Start | Electronic `meter_reading` 2026-12-31 21:00Z (23:00 local), 1,250.000 m³. Within tolerance of the boundary 2026-12-31 22:00Z. |
| C3 Clock anomaly | Raw message received 2027-01-15 with device time 2000-01-01. `meter_reading` with measured_at_basis device_clock, quality untrusted; `data_quality_result` (clock_validity v1, fail). Not used. |
| C4 Missing end | No readings after 2027-01-28 06:00Z (1,318.100 m³). No end within tolerance. |
| C5 Request | `estimation_request` (reason missing_reading, status requested) → supervisor authorizes (status authorized). |
| C6 Calculate | `consumption_estimate` E1: estimate_period [2027-01-28 06:00Z, 2027-01-31 22:00Z), estimated_volume 8.840 m³ (3.68 days × 2.40 m³/day), method average_daily_use, policy estimation_limit v1, status calculated. `consumption_estimate_input`: baseline readings, plus the anomalous reading as `excluded_anomaly`. Request status calculated. |
| C7 Approve | A different user approves. E1 status approved; request approved. No `meter_reading` is created. |
| C8 Release | `consumption_release` R1. `consumption_release_item`: start 1,250.000 (actual), actual volume to 28 Jan 68.100, estimated 8.840, total 76.940 m³, basis mixed. `consumption_release_item_source`: start reading, 28 Jan reading, E1. Policy and engine versions on R1. |
| C9 Decoder correction | Decoder v1.0.1 published (fPort 2 scaling fix) with a passing run of the frozen suite. Messages 20 to 28 January reprocessed: new `decoded_message` rows (is_current moves), new readings; old readings get `superseded_by`. The 28 Jan reading becomes 1,317.700 m³. |
| C10 Impact | Re-evaluation: actual volume 67.700, and the estimate basis changes. `release_impact` (cause decoder_reprocessing, difference shown, status open). R1 and E1 unchanged. |
| C11 Controlled correction | Billing lead accepts. New estimation request → new estimate E2 (calculated from corrected readings, approved) → `consumption_release` R2 superseding R1. R1 status superseded, readable exactly as released. |

### Rules, constraints, results

| Aspect | Detail |
|---|---|
| Temporal rules | Boundaries in tenant local time; readings judged by measured interval and quality; estimates cover a period and have no measured time. |
| Identity rules | Readings tie to M1 and R1; release items to MP-SCH, SP-001 and the agreement in force. |
| Database constraints | Reading electronic xor manual; release source reading xor estimate; immutability triggers on approved estimates, releases and items; one current decoding per raw message. |
| Transactional rules | Request → authorize → calculate → approve, with separate approver (U-03 assumption). Release snapshots values. Impact detection after reprocessing. |
| Expected result | The released 76.940 m³ remains reproducible from R1's pinned sources and recorded versions. The correction appears only as R2 after a decision. |
| Failure / ambiguity | If the gap exceeded 7 days, the estimation policy refuses the calculation and the request stays open. A rejected estimate leaves the item unreleasable until handled. |
| Historical integrity | The anomalous reading, superseded readings, both decodings, E1, E2, R1 and R2 all remain. No observation was fabricated. |

---

## Scenario D: Tenant transfer

**Story:** Meter M5 transfers from Organization A to Organization B. The effective time is agreed as 2027-06-01 local, known to the day. B moves the communication device C5 to its own network server. Late messages arrive through B.

### Records

| Step | Records |
|---|---|
| D1 Draft and seal | Bridge: `meter_transfer` v1: from A, to B, effective_reported "1 June 2027", effective_earliest 2027-05-31 22:00Z, effective_latest 2027-06-01 22:00Z, late_message_policy handover_to_previous, history_sharing none. Content: M5 registry identity and normalized serial; C5 and DevEUI; A's links for C5 over the last 12 months as values with source ids; A's registration (integration id, external ref, closing time); firmware periods. Both approvals; content_sha256; signature; status sealed. |
| D2 Execute | Registry: A's `meter_custody` closed at effective_earliest; B's opened at effective_latest. Registry custody periods don't overlap; the transfer day itself is covered by the envelope's uncertainty. Tenant A: its link and installation closed; its `integration_registration` closed. Tenant B: new link (from effective_latest), new registration. `audit_log` in both. No grant created. |
| D3 Late message 1 | Through B, device clock trusted, measured 2027-05-29 12:00Z. Tenant B: delivery, raw message, gateway receptions (source organization B). Resolution step 3: interval wholly before effective_earliest and covered by the envelope → resolved to M5, basis handover_envelope. B: decoded message, reading (controller B), attribution outcome `other_custodian_period`, custody A, no installation. Excluded from B's own consumption. |
| D4 Handover | Policy handover_to_previous → bridge: `data_access_grant` (B → A, purpose late_message_handover, data_period up to effective_earliest, access_mode copy, record_scope raw_evidence) and `evidence_share` (source B's raw message, content hash). Tenant A: delivery on A's `tenant_handover` integration (original received_at kept, evidence_share_id set), raw message, own_link resolution to M5, decoded message, reading, definite attribution to A's installation. A: `release_impact` if May was released. |
| D5 Late message 2 | Through B, received time only, 2027-06-01 08:00Z. Interval [02:00Z, 08:00Z] lies inside the envelope's effective uncertainty → **unresolved**. Kept in B for investigation. Nothing handed over. |
| D6 Access | A can't read B's evidence after the transfer; B can't read A's evidence before it. Each reads the envelope. B sees registry rows for M5 now; A no longer does. A dispute later would need a `view` grant with purpose billing_dispute. |

### Rules, constraints, results

| Aspect | Detail |
|---|---|
| Temporal rules | Effective time is an interval; messages inside it can't be assigned to either custodian without more evidence. |
| Identity rules | M5 keeps one registry identity throughout. B resolves pre-transfer messages from the sealed envelope, never from A's rows. |
| Database constraints | Composite tenant FKs everywhere except bridge tables; FK from `evidence_share` to the source raw message; EXCLUDE on registry custody; immutability of the sealed envelope; RLS with grants. |
| Transactional rules | Both approvals before sealing; registration closing; handover per terms; purpose-bound reads audited. |
| Expected result | Asset identity is consistent; each tenant's evidence keeps its source; attribution names A's period; neither tenant gains unrestricted history through custody. |
| Failure / ambiguity | Messages inside the effective uncertainty or outside envelope coverage stay unresolved. If the envelope needs correcting, v2 supersedes v1; v1 stays. |
| Historical integrity | A's closed registration and links are untouched. B's original and A's copy both exist, linked by the evidence share and hash. |

---

## Scenario E: Cross-integration duplicate transmissions

**Story:** Tenant X receives uplinks from device C9 (meter M9) through two integrations: its own ChirpStack server (I-CS) and a roaming feed from a partner network (I-RM). Both sometimes forward the same radio transmission. The `transmission_correlation` policy for C9's profile is v2.

### Records

| Step | Records |
|---|---|
| E1 Same transmission, two servers | d1 via I-CS at 10:00:01.2Z and d2 via I-RM at 10:00:03.9Z. Raw messages r1, r2: same DevEUI, frame counter 1,201, same payload hash. `gateway_reception`: r1 heard by GW-1, GW-2; r2 by GW-2 with the same fine timestamp. |
| E1 correlation | `physical_transmission` T1 (counter 1,201, epoch 3). `transmission_observation`: r1 confirmed, representative; r2 confirmed (rule: same counter and epoch, same payload, shared gateway with identical fine timestamp). Both decoded. Readings only from r1. |
| E2 Transport redelivery | d3 via I-CS, same transport message id as d1. `integration_delivery` d3 with `redelivery_of_delivery_id` = d1; raw message r3; observation r3 confirmed in T1 (rule: transport redelivery). No readings. |
| E3 Probable, no gateway overlap | r4 via I-RM, counter 1,202, same payload as r5 via I-CS 40 s earlier; gateways differ; fine timestamps absent. Rule gives `probable`. Policy v2 for this profile doesn't let probable suppress → readings from both. `measurement_repeat` on the duplicate reading (same register, same measured time, same value): probable. Register-based consumption is unaffected (same value at same time adds nothing). |
| E4 Uncertain, vendor API without counters | r6 via a vendor API integration with no counter or gateway data, payload equal to r1, 3 minutes later. Correlation `uncertain`. No suppression. Its reading is classified `uncertain` repeat. If its values were interval volumes, they would be held from release calculations until reviewed. |
| E5 Counter reset, legitimate reading | Weeks later C9 resets; counter 12 in epoch 4, payload identical to a counter-12 message in epoch 3 (zero consumption, same register value). The rule considers it, rejects it (different epoch, outside window): observation `rejected` with rationale. Readings created normally. |
| E6 Hourly identical payloads | Consecutive counters 1,300, 1,301 with identical payloads (no consumption overnight). Different counters in the same epoch → no candidate correlation. Readings created for each. |

### Rules, constraints, results

| Aspect | Detail |
|---|---|
| Temporal rules | Correlation windows and counter epochs come from the profile policy; `received_at` per delivery is kept. |
| Identity rules | All messages resolve to C9 → M9 via own links; correlation happens after resolution within one tenant. |
| Database constraints | Every delivery and raw message has its own key; one representative per transmission; immutable evidence; no DELETE. |
| Transactional rules | Profile-configured rules; per-device advisory lock; suppression only for confirmed (or probable where allowed). |
| Expected result | One set of readings per physical transmission where established; legitimate repeats of identical content are never suppressed. |
| Failure / ambiguity | Uncertain correlations and repeats are visible for review and never silently suppress or double count. A wrong correlation is fixed by a superseding observation, and readings follow. |
| Historical integrity | d1, d2, d3, all raw messages, all gateway receptions and every correlation decision with its evidence remain. |
