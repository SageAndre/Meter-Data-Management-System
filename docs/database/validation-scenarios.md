# Validation Scenarios for Relational Model v0.3

Each scenario is walked through the tables in [relational-model.md](relational-model.md). All names, identifiers and values are illustrative. Times are UTC.

---

## Scenario A: Physical meter lifecycle

**Story:** Organization X receives a meter with an integrated LoRaWAN module, stocks it, installs it at a school, removes it, returns it to stock, and reinstalls it at a clinic.

| Step | What happens | Rows written |
|---|---|---|
| A1. Receive | Delivery D-100 arrives from supplier party "Supplier S" with a delivery file listing serial and DevEUI. | `meter_delivery` (supplier_party_id = S). `meter_delivery_item` (outcome accepted). `meter` M1 (model WM-15, serial 000125). `meter_register` R1 (from the model's `cumulative_volume` register; composite FK guarantees it is WM-15's register). Because WM-15 has `integrated_comm_model_id`: `communication_device` C1, `device_identity` (namespace lorawan_dev_eui, value from file), `meter_communication_link` M1↔C1 (`factory_integrated`). `meter_custody` (org X, meter_number MTR-1001). `meter_ownership` (owner party = X's party). `meter_status_history` (inventory: received → in_stock). `audit_log`. |
| A2. Stock | Put away in warehouse WH1. | `inventory_movement` (put_away, to WH1). `meter_current_state` (in_stock, WH1). |
| A3. Install | Issued to installer, installed at the school's primary position. | `inventory_movement` (issue_to_installer). `meter_installation` I1 (M1 → position P1 at measurement point MP-SCH, valid from 2027-01-10 08:30, certainty exact). `installation_register_value` (R1 initial 0.012). Status history (installed). Projection updated. |
| A4. Readings | Uplinks arrive via the tenant's network server. | `integration_delivery` → `raw_message` → `message_resolution` (C1 → M1, resolved) → `decoded_message` → `meter_reading` (R1). `reading_attribution` (custody X, installation I1, MP-SCH, within_installation, high). |
| A5. Remove | Meter removed on 2027-03-02. The removal date on the job card is only known to the day. | `meter_installation` I1 closed: a new recorded version with `valid_during` upper bound 2027-03-02, `removed_certainty = day`, `corrects_id` = I1's previous version. `installation_register_value` (R1 final 214.880). `inventory_movement` (return_from_field, to WH1). Status history (removed → in_stock). |
| A6. Reinstall | Installed at the clinic on 2027-03-20. | `meter_installation` I2 (M1 → position P7 at MP-CLN). The meter EXCLUDE passes because I1's range ended before I2 starts. Readings from now on are attributed to I2. |

**Checks**
- The meter never had two installations at once (EXCLUDE on current rows).
- The communication link didn't change; nobody re-registered the radio.
- School history stays with MP-SCH through I1. Clinic history starts at I2. Nothing was overwritten.
- A reading measured on 2027-03-02 (the day-certain removal date) gets attribution confidence `medium` with basis `within_installation`. The policy may also send it for review.

---

## Scenario B: Communication reassignment

**Story:** Plug-in LoRaWAN module C7 (`plug_in_module`, field serviceable) is moved from meter A (MTR-2001) to meter B (MTR-2002) at T1 = 2027-04-10 09:00. Two hours later an old message from C7 arrives.

| Step | What happens | Rows written |
|---|---|---|
| B1. Before | C7 linked to A since 2027-01-05. | `meter_communication_link` L1 (A↔C7, `field_fitted`). |
| B2. Move | Technician moves C7 to B at 09:00. | L1 closed at T1 (new recorded version). L2 (B↔C7, from T1). The device EXCLUDE passes because the ranges don't overlap. Device identities stay on C7; no re-registration. |
| B3a. Old message with gateway time | Delivered 11:00 by a network server replay. Gateway time says 08:40, trusted. | `integration_delivery`, `raw_message`, `gateway_reception` (gateway_time 08:40). `message_resolution`: event_time 08:40, basis gateway_time, quality trusted. Window 08:40 ± gateway tolerance lies wholly inside L1 → resolved to **A**. Readings are created for A's register. |
| B3b. Old message without trustworthy time | Delivered 11:00 with no device clock and no gateway time; only received time. | `message_resolution`: event_time 11:00, basis received_time, quality uncertain. Window = 11:00 minus `max_delivery_delay` (policy, e.g. 6 h) to 11:00 = 05:00–11:00. It contains T1, so the outcome is **ambiguous**. No readings are created. The message waits for review. |
| B4. Review | An operator sees the frame counter is lower than the last counter seen on B since T1 and decides it belongs to A. | New `message_resolution` (basis manual_decision, resolved to A) superseding the ambiguous one. Decoding then creates readings for A. `audit_log`. |
| B5. Redelivery | The same 11:00 message is delivered again at 11:05. | `message_dedup_key` already holds it. A new `integration_delivery` with `transport_redelivery` points at the same raw message. No new resolution, no new readings. |

**Checks**
- The old message was never attributed to B, in either case.
- B3a needs no human. B3b is held instead of guessed.
- Every delivery and gateway observation is kept.

---

## Scenario C: Monthly consumption release

**Story:** Organization X releases January 2027 consumption for measurement point MP-SCH (service point SP-001, agreement with School A). There are missing readings and a clock anomaly. An estimate is requested and approved, the month is released, and later a decoder correction is published.

Policies in force: `boundary_tolerance` v1 (a boundary reading must fall within ±6 h of the boundary), `clock_validity` v1 (measured time more than 48 h from received time = clock anomaly), `estimation_limit` v1 (estimate up to 7 missing days, by average daily use).

| Step | What happens | Rows written |
|---|---|---|
| C1. Period | January opens. | `consumption_period` 2027-01 (tenant local calendar month, Africa/Gaborone). |
| C2. Start reading | Reading 2026-12-31 23:00 local, 1,250.000 m³. Within tolerance. | Existing `meter_reading`. |
| C3. Clock anomaly | A message received 2027-01-15 has device time 2000-01-01. | `meter_reading` kept with `measured_at_quality = uncertain`. `data_quality_result` (rule clock_validity, policy v1, fail). Excluded from calculations, never deleted. |
| C4. Missing end | No messages from 29 to 31 January, so there is no end reading within tolerance of the boundary. | Calculation finds no valid end. |
| C5. Request estimate | Analyst requests an estimate: 3 missing days, average daily use 2.4 m³ from the last valid reading on 28 Jan (1,318.100 m³). Proposed end value 1,325.300 m³. | `estimation_request` (reason missing_reading, method average_daily_use, proposed_value 1,325.300, policy estimation_limit v1, status requested). |
| C6. Approve | A supervisor (a different user) approves it. | `estimation_request` status approved, decided_by, decided_at. `meter_reading` (source estimated, value 1,325.300, measured_at 2027-01-31 24:00 local, estimation_request_id set). `audit_log`. |
| C7. Release | January is released. | `consumption_release` R1 (release_number 1, policy versions listed, engine version). `consumption_release_item` (MP-SCH, R1 register, SP-001, agreement, start 1,250.000, end 1,325.300, volume 75.300 m³, method mixed). `consumption_release_item_source` rows pinning the exact start and estimated end reading rows. Period status released. |
| C8. Decoder correction | Decoder v1.0.1 is published, fixing a fPort 2 scaling error that affected readings from 20 to 28 January. Historical messages are reprocessed. | New `decoded_message` rows (`is_current` moves to v1.0.1). New `meter_reading` rows; old ones get `superseded_by`. **R1 and its items don't change**: they hold values and pin the old reading rows. |
| C9. Impact | The release engine re-evaluates January: the corrected 28 Jan reading changes the estimate basis, and the volume would be 74.900 m³. | `release_impact` (cause decoder_reprocessing, new_volume 74.900, difference −0.400, status open). Nothing changes until someone decides. |
| C10. Decision | Billing lead accepts the correction. | `release_impact` accepted_for_correction. New `estimation_request` for the end value using the corrected basis, approved. `consumption_release` R2 (release_number 2, supersedes R1); R1 status superseded. R1 remains readable exactly as released. |

**Checks**
- The anomalous reading was kept and flagged, never used or deleted.
- The estimate was a recorded decision with requester and approver.
- The decoder correction did not silently change the released result. R1 is unchanged, the difference was surfaced, and R2 was an explicit new release.
- The tolerance, clock and estimation rules came from policy versions recorded on the release, not from constraints.

---

## Scenario D: Tenant transfer

**Story:** Meter M5 (custody Organization A, meter number A-0505, installed at A's measurement point MP-A9) is transferred to Organization B effective T = 2027-06-01 00:00. B takes the communication device onto its own network server. On 2027-06-02 a message measured on 2027-05-29 arrives through B's integration.

Transfer terms: `late_message_policy = handover_to_previous`, `history_sharing = none`.

| Step | What happens | Rows written |
|---|---|---|
| D1. Transfer | Transfer is recorded and executed. | `meter_transfer` (A → B, effective T, terms). A's `meter_custody` closed at T; B's opened from T (meter_number B-7731). `meter_ownership` changes only if the legal owner changes. A's installation closed (removed for transfer), and B creates its own installation later. A's `integration_registration` for the DevEUI closed at T; B's opened from T. `audit_log` in both tenants. No existing rows re-labelled. No `data_access_grant` created (history_sharing none). |
| D2. Late message arrives | Device-buffered message, device clock trusted, measured 2027-05-29 14:00, delivered 2027-06-02 via B's integration. | In tenant **B**: `integration_delivery`, `raw_message`, `gateway_reception`. **Source organization = B** (B's integration received it). |
| D3. Resolve | Event time 2027-05-29 14:00 (device_clock, trusted). Link C ↔ M5 covers that time. | B: `message_resolution` resolved to M5. B: `decoded_message`, `meter_reading` (**data controller = B**). B: `reading_attribution` with custody_id = **A's custody**, basis `other_custodian_period`, installation NULL. B's reports exclude it because it isn't in B's custody. |
| D4. Handover | Terms say hand over. | Platform: `tenant_handover` (A ← B, source raw message, transfer). In tenant **A**: an `integration_delivery` on A's `tenant_handover` integration, carrying the exact payload and naming B and the source message. A: `raw_message`, `message_resolution` (resolved to M5 at 2027-05-29 14:00, within A's link history), `decoded_message`, `meter_reading`, `reading_attribution` (custody A, installation at MP-A9, within_installation). |
| D5. Access checks | Who can see what. | B can't read A's history before T (no grant). A can't read B's data after T. A sees its handover copy; B sees its received original. Both can read the `meter_transfer`, the custody rows and the `tenant_handover` record. Neither tenant's RLS exposes the other's readings. |
| D6. Release impact | A had already released May. | A: `release_impact` (cause late_message) on A's May release item for MP-A9. A decides whether to issue a superseding release. |

**Checks**
- Evidence ownership: B owns what it received. A owns its explicit copy, with provenance back to B.
- Attribution: the measurement is attributed to A's custody period and A's installation, not to B.
- Access: the transfer granted no unrestricted history to either side. All cross-tenant movement went through recorded transfer terms and a handover record.
- If the device clock had been untrusted and the uncertainty window had crossed T, D3 would have produced `ambiguous`, and nothing would be handed over until review.
