# Decision Register

Status meanings:
- **Approved:** stated or accepted by the product owner. Only these are business rules.
- **Proposed:** in the current draft, awaiting approval. Not a business rule yet.
- **Deferred:** consciously postponed, with the point where it returns.
- **Rejected:** considered and replaced; kept so the reasoning isn't lost.
- **Unresolved:** needs evidence or a stakeholder decision, named below.

Last updated: 2026-12-18 (v0.3.1 approved; sample payload analysis).

## Approved

| ID | Decision | Source |
|---|---|---|
| D-01 | Decoding instructions are data, not code. Manufacturers, models, protocol versions and fPort definitions are registered through administration. | Foundation |
| D-02 | Decoding results keep original hex, byte offsets and evidence. Definitions are versioned, testable and reusable for reprocessing. | Foundation |
| D-03 | Decoding is separate from analytics. | Foundation |
| D-04 | Modular monolith first. Python, PostgreSQL. | Foundation |
| D-05 | Shared platform catalog with optional organization-specific entries. | v0.1 review |
| D-06 | Identity uniqueness depends on identity type and namespace. | v0.1 review |
| D-07 | The meter is the source identity of a reading; installation attribution is separate, with provenance. | v0.1 review |
| D-08 | Start with plain PostgreSQL; partitioning or TimescaleDB chosen later from real volume. | v0.1 review |
| D-09 | Effective-dated ownership and custody; immutable published decoder versions; deterministic decoder selection; positions separate from the hydraulic network; staged implementation. | v0.2 review |
| D-10 | Physical meters and communication devices are separate, with effective-dated associations. | v0.3 brief |
| D-11 | Measurement points independent of service points and meter positions. | v0.3 brief |
| D-12 | Source organization, data control, measurement attribution and historical access are distinct. | v0.3 brief |
| D-13 | Every delivery and gateway observation is kept. The 60-second rule applies only to applicable profiles. | v0.3 brief |
| D-14 | Late messages are never silently attributed to a newly assigned meter. | v0.3 brief |
| D-15 | Monthly periods, immutable releases, release items, estimation requests; calculation rules as versioned policies. | v0.3 brief |
| D-16 | v0.3 is the accepted baseline; v0.3.1 is a targeted correction, not a redesign. | v0.3.1 brief |
| D-17 | Uncertain installation and removal times use explicit earliest and latest bounds. Readings inside uncertainty get no definitive attribution. Reported dates are never converted to precise times. | v0.3.1 brief §1 |
| D-18 | Composite tenant FKs are kept. Registry facts are distinguished from tenant evidence. Custody, past or present, is not access permission. Cross-tenant references are explicit and keep source provenance. | v0.3.1 brief §2 |
| D-19 | Handover uses an immutable, verifiable envelope. Closed registrations and historical associations are never rewritten. Unresolvable messages stay unresolved. | v0.3.1 brief §3 |
| D-20 | Delivery identity, transmission correlation and repeated measurement are separate. Correlations are confirmed, probable, uncertain or rejected, with evidence. No universal deduplication rule. | v0.3.1 brief §4 |
| D-21 | Observations and estimates are separate. No artificial observation for an estimate. `received_at` only for received evidence. | v0.3.1 brief §5 |
| D-22 | Decoder selection considers meter model, communication model, protocol and version, selector, firmware, tenant override. Equal-specificity conflicts are ambiguous. | v0.3.1 brief §6 |
| D-23 | Stage 1a registers assets without procurement, warehouse, stock or reservation functionality. | v0.3.1 brief §7 |
| D-24 | Logical approval authorizes only the Stage 1a physical database specification. No migrations, implementation or deployment. | v0.3.1 brief |
| D-25 | Relational model v0.3.1 is logically approved. | Product owner, 2026-12-18 |
| D-26 | Decoding Definition Format Specification v1.0 approved, including DF-P1 (frames, fields and outputs live in the immutable decoder version JSON; no `decoder_frame` / `decoder_frame_output` tables in Stage 1a, amending v0.3.1) and the spec's content DF-P2..DF-P6. Authorizes the Stage 1a physical database specification; no engine, SQL or migrations. | Product owner decision card, 2026-12-19 |

## Proposed (awaiting approval)

| ID | Proposal | Where |
|---|---|---|
| P-01 | Device identities belong to the communication device. | Model §4C |
| P-02 | Receiving a meter whose model has an integrated module creates and links the device automatically (Stage 1b; in 1a, registration does the same). | Model §4C, stages |
| P-03 | Physical integration and field serviceability are separate attributes of the communication model. | Model §4C |
| P-06 | Decoder precedence: tenant before platform, meter-specific first, then highest specificity, ties ambiguous. | Model §10 |
| P-07 | Frozen, versioned test suites; publication needs a passing run of the latest frozen suite. | Model §4F |
| P-11 | Corrections use `recorded_during` + `corrects_id`. | Model §2 |
| P-12 | Releases snapshot values and pin sources; changes raise `release_impact`; corrections are superseding releases. | Model §4H |
| P-13 | Rebuildable projections, never the source of truth. | Model §4J |
| P-14 | Platform staff need an approved, time-boxed support grant to see tenant data. | Model §4A |
| P-16 | Bound semantics: definite span `[installed_latest, removed_earliest)`, possible span `[installed_earliest, removed_latest)`; EXCLUDE on definite spans; candidate rows for uncertain attribution. | Model §5 |
| P-17 | Registry visibility: current custodian sees registry rows; each tenant sees its own custody periods; transfer counterparties see each other only on the envelope. | Model §6 |
| P-18 | Grant access modes `copy` (via `evidence_share`) and `view` (RLS with purpose and data period). | Model §6 |
| P-19 | `meter_transfer` is the handover envelope (merged, not a separate table), sealed with content hash and platform signature. | Model §7 |
| P-20 | `raw_message` per delivery uplink; correlation via `physical_transmission` + `transmission_observation`; per-device advisory lock. | Model §8 |
| P-21 | Uncertain correlations never suppress readings; interval values from uncertain repeats are held from release calculations. | Model §8 |
| P-22 | `consumption_estimate` is a volume over a period, not a boundary register value. | Model §4H |
| P-23 | Derived tables partitioned by `recorded_at`; evidence tables by `received_at`. | Model §11 |
| P-24 | Firmware history (`communication_device_firmware`) for reproducible decoder selection. | Model §4C |
| P-25 | Stage plan 1a to 1d with the 1a acceptance criteria. | implementation-stages.md |
| P-26 | U-01 answer from samples: confirmed-uplink profiles, same device + frame counter + epoch + payload within 60 s = confirmed device retransmission. | analysis F4 |
| P-27 | U-06 answer: starting `max_delivery_delay` 2 h for ChirpStack integrations. | analysis F7 |
| P-28 | U-08 answer: trim and upper-case serials, keep leading zeros; in-payload meter address is its own namespace. | analysis F8 |
| P-29 | U-09 answer: probable correlations don't suppress readings for the sample profiles. | analysis F10 |
| P-30 | Device clock convention recorded per communication device model, with per-device override. | analysis F6 |
| TS-P1 | Usage is plotted on the meter's own timestamp (any supplier's meter-time field), converted by the clock convention; if it fails the clock check the reading is flagged and shown on gateway time, marked. Gateway time drives online status and signal quality. | Sage 2026-12-19 (OR-08), refined from samples |
| P-31 | Integration types per network-server envelope format (`chirpstack_v3`, `chirpstack_v4`). | analysis F1 |
| DF-A1 | Amends approved decoding spec §4.3: a decimal result that would need rounding, or falls outside the storage range (19 integer / 9 fractional digits), is rejected (presence invalid, exact string kept in evidence), not rounded half-even. | stage-1a v0.2 amendments R-02 r2 |
| PS-P1 | Enumerations as `text` + CHECK rather than PostgreSQL enum types. | stage-1a-physical-spec §1 |
| PS-P2 | decoder_version status draft/tested/approved/retired; active and superseded derived from assignments. | stage-1a-physical-spec §4.2 |
| PS-P3 | Evidence and observation tables monthly range-partitioned from the first migration (departs from plain-first D-08 for these tables only). | stage-1a-physical-spec §5 |
| PS-P4 | New `clock_convention` table (meter model, meter, comm model, comm device scopes). | stage-1a-physical-spec §4.2 |
| PS-P5 | Payloads over 512 bytes kept in the delivery, raw message marked oversize, not decoded. | stage-1a-physical-spec §4.5 |
| PS-P6 | PostgreSQL 18 minimum; database schemas per module; UUIDv7 keys. | stage-1a-physical-spec §1 |

## Deferred

| ID | Topic | Returns at |
|---|---|---|
| F-01 | Hydraulic network graph | After stage 1d |
| F-02 | Alarms, prepaid, commands, tariffs | Later phases |
| F-03 | Native partitioning vs TimescaleDB | When measured ingestion volume is known |
| F-04 | Multiple communication channels per meter in practice | When a real dual-radio meter appears |
| F-05 | Cross-tenant transmission correlation (two tenants' network servers hearing one device) | Only if a real deployment needs it |

## Rejected

| ID | Was | Replaced by | Why |
|---|---|---|---|
| R-01 | v0.3 P-04: one `raw_message` per transmission with a dedup key at ingestion | D-20, P-20 | A definitive transmission identity can't always be known at ingestion. |
| R-02 | v0.3: `message_dedup_key` global uniqueness table | Correlation after ingestion | Nothing needs rejecting at ingestion once every delivery is kept. |
| R-03 | v0.3: `meter_communication_link` readable by every past custodian | D-18, envelope snapshot | Made asset history too widely visible. |
| R-04 | v0.3: estimates stored as `meter_reading` with `source = estimated` | D-21, `consumption_estimate` | An estimate is not an observation. |
| R-05 | v0.3 P-06: decoder assignment keyed only on communication model | D-22 | The communication model doesn't necessarily determine the payload format. |
| R-06 | v0.3: readings partitioned by `received_at` | P-23 | Manual readings are never received. |
| R-07 | v0.3: `tenant_handover` table | `evidence_share` under a grant | One controlled mechanism for every cross-tenant evidence movement. |
| R-08 | v0.3: `valid_during` + "certainty" label on installations | D-17, P-16 | A label can't stop false certainty; bounds can. |
| R-09 | v0.1: partitioning by measured time | Received or recorded time | Device clocks can be wrong. |

## Unresolved

| ID | Question | Needed before | Evidence or decision needed | Working assumption |
|---|---|---|---|---|
| U-01 | Exact definition of the agreed 60-second rule: which profiles, which fields must match, and does it give `confirmed` or `probable`? | Stage 1a | The source review document, plus sample payloads showing real retransmissions per vendor | Same device, identical payload, ≤ 60 s apart → `probable` device retransmission, only for enabled profiles |
| U-02 | Default late-message policy in transfers | Stage 1d | Commercial decision; contract templates with customers | `handover_to_previous`, `history_sharing = none` |
| U-03 | Who may authorize and approve estimates; must they differ from the requester? | Stage 1c | Customer billing governance and regulator rules | Separate roles; requester can't approve |
| U-04 | Monthly period boundary: calendar month or configurable read day | Stage 1c | Customers' billing cycles | Tenant local calendar month |
| U-05 | Do rejected delivery items get a registry meter? | Stage 1b | Procurement process | Yes, so the rejection traces to a serial |
| U-06 | Starting `max_delivery_delay` per integration type | Stage 1a | Measured delivery delays from sample data and network server replay behaviour | Policy parameter, set from samples |
| U-07 | Is legal ownership required at registration, or only custody? | Stage 1a | Business decision on what a customer must provide when meters are registered | Custody required; ownership recorded when known |
| U-08 | Which serial normalization rules apply per manufacturer | Stage 1a | Serial formats from the sample meters' labels and delivery files | Trim and upper-case; keep leading zeros |
| U-09 | May `probable` correlations suppress readings for some profiles? | Stage 1a | Vendor behaviour in sample payloads | Only where a profile policy says so |
| U-10 | Is a platform signature on sealed envelopes needed, or is a content hash enough? | Stage 1d | Legal or contractual requirement for evidence | Hash plus signature |
| U-11 | Is code per network-server envelope format (ChirpStack v3, v4, TTS) acceptable, given decoding of meter payloads stays data-driven? | Stage 1a | Product owner decision | Yes: envelope formats are network infrastructure, not meter suppliers |
| DF-U1 | Units for Family A totalisers, credit, hourly values and Family B flows/totals | Before unit-bearing readings | Manufacturer documentation or reference-meter comparison | Unknown; values kept unitless |
| DF-U2 | Meaning of Family A `daily_delta_b`, fPort 60 vs 61, packed counters | Before those fields feed readings | Manufacturer documentation | Unverified |
| DF-U3 | Device clock convention: local time UTC+2 as `fixed_offset +02:00` or `named_zone Africa/Gaborone` | Stage 1a | Product owner decision; manufacturer/installer confirmation | `fixed_offset +02:00`, basis inferred |
| DF-U4 | Which hours Family A fPort 59 values cover | Before interval readings | Manufacturer documentation | Intervals unanchored |
| DF-U5 | Family B check-byte algorithm | Before checksum enforcement | Manufacturer documentation | Kept as unverified bytes |
| DF-U6 | Roles that may approve decoder versions and tenant overrides | Stage 1a | Product owner decision | Separate approver role |
| DF-U7 | Clock-validity threshold | Stage 1a | Policy decision | 48 h (example only) |
| OR-Q1 | Do clients log in to see their own meters (customer-scoped access)? | Stage 1a roles | Product owner decision | Staff only |
| OR-Q2 | Source of utility supply-meter figures (bill, manual read, telemetry) and how to model them | Reconciliation | Product owner; sample utility bill | Unknown |
| OR-Q3 | "Online" rule (local calendar day vs last 24 h), signal display rule, usage period on meter summary | Client view | Product owner decision | Unknown |
| OR-Q4 | Move client view and reconciliation earlier in the stage plan? | Stage plan | Product owner decision | Unchanged |
| OR-Q5 | Generic any-depth "feeds" tree between measurement points (any client type) vs DMA as the basis for reconciliation | Reconciliation | Product owner decision | Unknown |
