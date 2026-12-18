# Decision Register

Status meanings: **Approved** = agreed by the product owner. **Proposed** = in the current draft, awaiting approval. **Deferred** = consciously postponed, with the stage when it returns. **Unresolved** = needs a decision before the stage named.

Last updated: 2026-12-18 (relational model v0.3).

## Approved

| ID | Decision | Source |
|---|---|---|
| D-01 | Decoding instructions are data, not code. Manufacturers, models, protocol versions and fPort definitions are registered through administration. | Foundation, 2026-12-18 |
| D-02 | Decoding results keep original hex, byte offsets and evidence. Definitions are versioned, testable and reusable for reprocessing. | Foundation |
| D-03 | Decoding is separate from analytics. | Foundation |
| D-04 | Modular monolith first. Python, PostgreSQL. | Foundation |
| D-05 | Shared platform catalog with optional organization-specific entries. | v0.1 review, Q1 |
| D-06 | Identity uniqueness depends on identity type and namespace. Messages are resolved within their integration context. | v0.1 review, Q2 |
| D-07 | The meter is the source identity of a reading. Installation attribution is recorded separately with provenance. | v0.1 review, Q3 |
| D-08 | Start with plain PostgreSQL. Partitioning or TimescaleDB is chosen later from real volume and query needs. | v0.1 review, Q4 |
| D-09 | Effective-dated ownership and custody. Published decoder versions immutable. Deterministic decoder selection. Positions separate from the hydraulic network. Staged implementation. | v0.2 review |
| D-10 | Physical meters and communication devices are separate, linked by effective-dated associations. | v0.3 instructions, M1 |
| D-11 | Measurement points exist independently of service points and meter positions. | v0.3 instructions, M2 |
| D-12 | Source organization, data control, measurement attribution and historical access are distinct. Transfers don't reassign data or grant unrestricted history. | v0.3 instructions, M3 |
| D-13 | Transport redelivery, device retransmission, repeated measurement and uncertain repeat are separate classifications. Every message and gateway observation is kept. The 60-second rule applies only to applicable profiles. | v0.3 instructions, M4 |
| D-14 | Late messages are never silently attributed to a newly assigned meter. | v0.3 instructions, M5 |
| D-15 | Monthly periods, immutable releases, release items and estimation requests. Calculation rules are versioned policies. | v0.3 instructions, M6 |
| D-16 | No SQL, migrations or feature code until the model is approved. | v0.3 instructions |

## Proposed (in v0.3, awaiting approval)

| ID | Decision | Where |
|---|---|---|
| P-01 | Device identities belong to the communication device, not the meter. | Model §4E |
| P-02 | Receiving a meter whose model has an integrated communication module creates and links the device automatically. | Model §4E |
| P-03 | Physical integration (integrated, plug-in, external) and field serviceability are separate attributes of the communication device model. | Model §4E |
| P-04 | One raw message per distinct transmission; every delivery kept in `integration_delivery`; global dedup via `message_dedup_key`. | Model §4G, §7 |
| P-05 | Resolution uses the best event time (device clock → gateway time → network time → received time) and returns `ambiguous` when a link change falls inside the uncertainty window. | Model §4G |
| P-06 | Decoder assignments keyed on communication device model + protocol version, with optional meter-model qualifier. Seven-level precedence, tenant before platform. | Model §4H |
| P-07 | Test suites are frozen and versioned. Publication needs a passing run of the latest frozen suite. | Model §4H |
| P-08 | Derived records live with the source organization (the receiving tenant). Cross-tenant visibility only through `data_access_grant`. | Model §5 |
| P-09 | A meter transfer is a record with terms: late-message policy and history sharing. Late messages for the previous custodian's period are passed on by explicit `tenant_handover` copy, never by cross-tenant reference. | Model §5 |
| P-10 | Partition-ready tables are partitioned by received time, never measured time. PK (id, received_at). | Model §7 |
| P-11 | Corrections use a recorded-time range and `corrects_id`, not edits. | Model §2 |
| P-12 | Releases store values (snapshots) and pin source readings. Later changes raise `release_impact`; corrections are superseding releases. | Model §4J |
| P-13 | Projections (`meter_current_state`, `communication_device_current_state`) are rebuildable and never the source of truth. | Model §4K |
| P-14 | Platform staff have no tenant access by default; only via approved, time-boxed support grants. | Model §8 |
| P-15 | Revised staged plan (1a to 1d). | implementation-stages.md |

## Deferred

| ID | Topic | Returns at |
|---|---|---|
| F-01 | Hydraulic network graph (`network_node`, `network_connection`) | After stage 1d |
| F-02 | Alarms, prepaid, commands, tariffs | Later phases |
| F-03 | Native partitioning vs TimescaleDB choice | When measured ingestion volume is known |
| F-04 | Multiple communication channels per meter in practice (schema allows `secondary`) | When a real dual-radio meter appears |

## Unresolved (need a decision)

| ID | Question | Needed before | Current assumption |
|---|---|---|---|
| U-01 | Exact definition of the agreed 60-second rule. | Stage 1a | Same device, identical payload, received within 60 s → device retransmission, only where the profile enables it. Needs confirming against the source review. |
| U-02 | Default late-message policy for transfers: hand over to previous custodian, or retain with receiver? | Stage 1d | Hand over (copy with provenance). New custodian gets no history grant unless the terms say so. |
| U-03 | Who may approve estimates, and must the approver differ from the requester? | Stage 1c | Separate approver role; requester can't approve own request. |
| U-04 | Monthly period boundaries: tenant local midnight on the 1st, or a configurable read day? | Stage 1c | Tenant local calendar month, configurable per tenant later. |
| U-05 | Do rejected delivery items get a meter record? | Stage 1b | Yes, so the rejection is traceable to a serial; they never enter stock. |
| U-06 | Default `max_delivery_delay` for received-time-only resolution. | Stage 1a | Policy parameter. Starting value to be set from sample data. |
| U-07 | Whether `meter_number` is assigned at receiving or at first custody. | Stage 1b | At custody creation, which happens at receiving for our own purchases. |
