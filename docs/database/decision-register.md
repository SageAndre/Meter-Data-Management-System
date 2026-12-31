# Decision Register

Status meanings:
- **Approved:** stated or accepted by the product owner. Only these are business rules.
- **Proposed:** in the current draft, awaiting approval. Not a business rule yet.
- **Deferred:** consciously postponed, with the point where it returns.
- **Rejected:** considered and replaced; kept so the reasoning isn't lost.
- **Unresolved:** needs evidence or a stakeholder decision, named below.

Last updated: 2026-12-31 (up to D-93; D-88 and D-89 unused).

This register is the authoritative record of product-owner decisions. Recommendations from discussion are not decisions until recorded here as approved.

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
| D-08 | Start with plain PostgreSQL; partitioning or TimescaleDB chosen later from real volume. **Amended for Stage 1a by D-27 / PS-P3 (2026-12-19):** D-08 remains the general architectural preference; D-27 and PS-P3 establish monthly native PostgreSQL partitioning for the specified Stage 1a evidence and observation tables. This does not authorize TimescaleDB. | v0.1 review; amended 2026-12-19 |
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
| D-27 | Stage 1a Physical Database Specification v0.2 approved, including all amendments in the v0.2 amendment register (C-01..C-04, S-01..S-05 with S-02 r2 and S-04 r2, R-01..R-10 with R-02 r2) and PS-P1..PS-P6 as amended. Does not by itself authorize SQL migrations, implementation or deployment. | Product owner, 2026-12-19 ("I approve of this") |
| D-28 | DF-A1: amends decoding spec v1.0 §4.3. A decimal result that would need rounding, or falls outside 19 integer / 9 fractional digits, is rejected (presence invalid, exact string kept in evidence), never rounded. | Product owner, 2026-12-19 (approval of v0.2 §14) |
| D-29 | Duplicate receptions (answers U-01), **only for profiles where duplicate-reception correlation is enabled (per D-13); there is no universal deduplication**: identical packets within 60 s with matching meter identity, frame counter (same epoch) and payload are duplicate receptions. All arrivals and gateway receptions are kept; nothing is deleted. | Product owner answers, 2026-12-19 (Q1) |
| D-30 | Probable duplicates (answers U-09): kept and flagged; uncertain evidence is never silently discarded or suppressed. | Product owner answers, 2026-12-19 (Q2) |
| D-31 | Late messages (answers U-06): default max delivery delay 2 h, configurable per network, held in a versioned policy so past decisions stay explainable. | Product owner answers, 2026-12-19 (Q3) |
| D-32 | Serial normalization (answers U-08): trim surrounding spaces, remove permitted formatting spaces, upper-case, keep leading zeros; remove other characters only where the model's serial format explicitly allows. | Product owner answers, 2026-12-19 (Q4) |
| D-33 | Registration (answers U-07): operating organization (custody) required; legal owner optional; operator and owner are distinct, and a change of operator implies no change of ownership. | Product owner answers, 2026-12-19 (Q5) |
| D-34 | Network-server adapters (answers U-11): a separate adapter per network-server envelope format (e.g. ChirpStack v3, v4); network-specific parsing stays out of core ingestion and the decoding engine. | Product owner answers, 2026-12-19 (Q6) |
| D-35 | Clock conventions (answers DF-U3): **no universal assumption.** Conventions are established per meter or model (UTC, local, other); unknown clocks stay `unknown_unverified` until verified. Africa/Gaborone is the default display/reporting zone for Botswana organizations only. | Product owner answers, 2026-12-19 (Q7) |
| D-36 | Clock check (answers DF-U7): initial configurable deviation threshold 48 h, comparing meter time (after its convention) with a trusted reference. | Product owner answers, 2026-12-19 (Q8) |
| D-37 | Time placement (approves TS-P1 with refinement): valid meter time first; if invalid or beyond policy, gateway time; if unavailable, trustworthy network time; otherwise received time with an uncertainty flag. Every fallback is marked; never a silent substitution. | Product owner answers, 2026-12-19 (Q9) |
| D-38 | Decoder approval (answers DF-U6): a user with decoder-approver permission, not the author, approves, referencing a passing test run. | Product owner answers, 2026-12-19 (Q10) |
| D-39 | Users (answers OR-Q1): staff only for now; authorization designed so client accounts can be added later without restructuring tenancy. | Product owner answers, 2026-12-19 (Q11) |
| D-40 | Utility meter figures (answers OR-Q2): three sources: utility bill (primary for reconciliation: reading, billing period, meter identifier, units, bill reference), manual reading (value, date/time, source), photograph (supporting evidence; OCR may suggest, a person verifies). Original document, entered value, recorder, time and corrections all kept. | Product owner answers, 2026-12-19 (Q12) |
| D-41 | Online status and meter summary (answers OR-Q3): online = reported within a rolling 24 h; summary shows today's and month-to-date usage with calendar boundaries in the organization's time zone. | Product owner answers, 2026-12-19 (Q13, Q14) |
| D-42 | Metering hierarchy (answers OR-Q5): record which meter feeds which, any depth, effective-dated, with flow direction and history; circular relationships prevented unless a documented physical arrangement requires one. **Design input (Sage, 2026-12-19):** must support real bulk-to-zonal reconciliation, not only a visual hierarchy: keep totalizer differences, unit conversions, missing-uplink tolerance, and upstream vs downstream discrepancies. | Product owner answers, 2026-12-19 (Q15) |
| D-43 | Stage order (answers OR-Q4): client view and reconciliation are a distinct stage immediately after Stage 1a, built on Stage 1a's registration, ingestion, resolution, decoding and reading evidence. | Product owner answers, 2026-12-19 (Q16) |
| D-44 | Evidence levels: what the manufacturer documents, what is inferred from observed packets, and what is experimentally verified are distinct and never interchangeable. No manufacturer-specific definitions are invented. | Product owner answers, 2026-12-19 |
| D-45 | DF-A2 approved: decoding spec v1.0 replaces the single field `verification` with an evidence basis (`documented`, `inferred`, `experimentally_verified`, `unverified`), with citations. Only documented or experimentally verified fields feed register readings by default; inferred fields need explicit per-field approval. | Product owner, 2026-12-19 ("I approve") |
| D-46 | Stage 1a implementation authorized, per the approved physical spec v0.2 (D-27) and decoding spec (D-26, D-28, D-45). Delivered through pull requests. Deployment to production not authorized. | Product owner, 2026-12-19 ("I approve") |
| D-47 | Drafting the client view and reconciliation logical design authorized (design only, for review). | Product owner, 2026-12-19 ("I approve") |
| D-48 | Network-server codec agreement is classified as **inferred**, not experimentally verified (amends DF-A2). It establishes implementation agreement only; both decoders could share a wrong assumption. Evidence is classified per field. Inferred fields feed register readings only after product-owner approval per field. Experimental verification needs independent evidence (reference meter, controlled testing, or another independently established measurement). Codec agreement never implies manufacturer documentation. | Product owner, 2026-12-19 ("I agree with your recommendation: Option 1 — Inferred") |
| D-49 | Client view and reconciliation logical design v0.1 approved, proposals CV-P1..CV-P12, and its build authorized in the CV-P12 order through pull requests. Questions CV-Q1..CV-Q6 stay open; until answered they are built as organization settings with the proposed defaults (see U-CV below). | Product owner, 2026-12-19 ("Approved, continue") |
| D-50 | A usage or reconciliation value with no finite decimal (e.g. after interpolation, or a percentage) is kept as an exact fraction `n/d` and flagged `inexact_decimal`, never rounded. Usage `minimum_coverage` defaults to 0.9 (below it, usage is `partial`). | Product owner, 2026-12-19 ("Approved and merged" on PR 8, in reply to the message asking about both choices) |
| D-51 | Staff sign in with OIDC, preferably Microsoft Entra ID if staff accounts are in Microsoft 365. No application-managed passwords. | Product owner, 2026-12-19 (UI-Q1) |
| D-52 | The first network integration is the network server used by the first deployment; its product and version are confirmed before its adapter is finalized. | Product owner, 2026-12-19 (UI-Q2) |
| D-53 | Bill photographs and documents live in private S3-compatible object storage; PostgreSQL keeps metadata, references and hashes only. | Product owner, 2026-12-19 (UI-Q3) |
| D-54 | English only for the initial release; localization stays architecturally possible. | Product owner, 2026-12-19 (UI-Q4) |
| D-55 | Plain professional interface first, built on reusable design tokens and components so branding can be added later. | Product owner, 2026-12-19 (UI-Q5) |
| D-56 | Screen order: staff workflow and decoder visibility first, then client installation, summaries and reconciliation in the same end-to-end workflow. Customer portal and client accounts deferred. Acceptance target: the end-to-end staff workflow. | Product owner, 2026-12-19 (UI-Q6) |
| D-57 | No in-house staff yet: the product is sold to customer organizations that use Microsoft 365, and sign-in must be a seamless Microsoft integration. Microsoft Entra ID is the default sign-in. | Product owner, 2026-12-19 ("the idea is to sell the product to an organization that utilizes Microsoft 365 and it will be a seamless integration") |
| D-58 | An invited user is bound to their identity-provider subject on first sign-in by matching the invited email, only when the ID token vouches for the email (`email_verified` true, or a provider configured as trusted, such as a tenant-specific Entra issuer using `preferred_username`). An email already bound to another subject is refused (`identity_conflict`), never rebound. No self-registration. (was A2-P1) | Product owner, 2026-12-19 ("Approved and merged" on PR 14) |
| D-59 | One person has one identity per provider: inviting an email that already exists reuses that user, so one person can belong to several organizations and chooses one at sign-in. (was A2-P2) | Product owner, 2026-12-19 ("Approved and merged" on PR 14) |
| D-60 | Sign-out ends all of the user's sessions (UI-P2); switching organization ends only the current one. Sessions last 8 hours by default (database cap 24 hours). (was A2-P3) | Product owner, 2026-12-19 ("Approved and merged" on PR 14) |
| D-61 | Role changes and ending memberships only through audited functions that check `user.manage`; nobody can remove their own `user.manage` or end their own membership. (was A2-P4) | Product owner, 2026-12-19 ("Approved and merged" on PR 14) |
| D-62 | One multi-tenant Entra app registration serves all customers. Each organization registers the Entra tenant(s) it trusts (`organization_identity_provider`); an organization admits only identities from its registered providers, enforced in `open_session`. Tokens from unregistered tenants are refused; disabling a provider ends its sessions in that organization. A new customer's first tenant is registered at onboarding. (was A2-P5) | Product owner, 2026-12-19 ("Approved and merged" on PR 14) |
| D-63 | Exceptions are stored records with category, type, severity, subject, reason, evidence, detection times and status; never deleted, closed ones never reopened (a recurrence is a new exception linked to the previous one), one open or acknowledged exception per type and subject, every change kept as history and audited. (EX-P3, EX-P4, EX-P7) | Product owner, 2026-12-22 ("Yes, Approved" on the exceptions design v0.1) |
| D-64 | OW-Q2: three severities (information, warning, critical) with a default per type, changeable per organization; condition exceptions resolve automatically only on positive clearing evidence, which is recorded, and organizations can switch this off per type; event exceptions are closed by a person with a reason, except after successful reprocessing; nothing closes because time passed. (EX-P1, EX-P2) | Product owner, 2026-12-22 ("Yes, Approved") |
| D-65 | EX-Q1: dismissing suppresses the same type for that subject only when the person sets a date; no default suppression. | Product owner, 2026-12-22 ("Yes, Approved": proposed answer) |
| D-66 | EX-Q2: `meter_without_installation` is raised after a 7-day grace period from custody start (organization parameter). | Product owner, 2026-12-22 ("Yes, Approved": proposed answer) |
| D-67 | EX-Q3: decoding failures and unsupported payloads are grouped per meter (and fPort) while open, each message an occurrence. | Product owner, 2026-12-22 ("Yes, Approved": proposed answer) |
| D-68 | EX-Q4: no assignment to named persons in W3; acknowledging is enough for now. Detection by database functions run by a periodic command or on request, the ten W3 types as listed in the design, `exception.manage` to act on exceptions, `organization.manage` for type settings. (EX-P5, EX-P6, EX-P8, EX-P9) | Product owner, 2026-12-22 ("Yes, Approved") |
| D-69 | OW-Q1: the default reporting profile is 24 h expected, offline after 72 h (platform profile `daily-24h-72h`, basis `product_owner_decision`). Replaces the provisional default U-OW1 from now on; the provisional profile and each organization's provisional period are kept, closed, so earlier states stay explainable. Organizations may still choose other profiles. | Product owner, 2026-12-22 ("Yes, I Agree" to keeping 24 h / 72 h) |
| D-70 | OW-Q5: the management home page shows meters by communication state, open exceptions by category, severity and age, and per client the usage this month and the losses from its latest final reconciliation. | Product owner, 2026-12-22 (chose "Yes, with proposed figures" for W6) |
| D-71 | CW-P1: Each organization has its own client categories, seeded Domestic and Business, editable; a client has at most one category, separate from its free type label. | Product owner, 2026-12-22 ("yes to all" on the open proposals) |
| D-72 | CW-P2: A client's monitored meters are those installed now at one of its current sites; uninstalled meters are not attributed to a client. | Product owner, 2026-12-22 ("yes to all" on the open proposals) |
| D-73 | CW-P3: One meter profile with overview, history, messages, network and details, reached from the meter list or from a client. | Product owner, 2026-12-22 ("yes to all" on the open proposals) |
| D-74 | W2-P1: Communication state Online/Delayed/Offline/Unknown from the last uplink and the reporting profile that applies (meter, then model, then organization), replacing D-41's 24 h online rule; profile intervals immutable, assignments effective-dated and only closed. | Product owner, 2026-12-22 ("yes to all" on the open proposals) |
| D-75 | W6-P1: Each organization may give any role a default starting point (operations, technical, management); it is never a permission. When a user's roles name different ones, operations comes first, then technical, then management; without any, operations. A user may keep another starting point on their own device. | Product owner, 2026-12-22 ("yes to all" on the open proposals) |
| D-76 | W6-P2: A client's usage on the management page is the sum over its top-level measured points: points with an installed meter and no current upstream point that is also measured for that client. Meters fed by another measured meter are never added to it. Status is the weakest of the parts. | Product owner, 2026-12-22 ("yes to all" on the open proposals) |
| D-77 | A4-P1: D-48's per-field approval is given by the person who approves the version (decoder.approve, never the author), one inferred register output at a time with a reason, recorded in `catalog.decoder_field_approval` for that exact content. The database refuses approval of a version until every inferred register output has one from that approver. The author's `inferred_source_approval` mark in the document stays a request, not the approval. | Product owner, 2026-12-22 ("yes to all" on the open proposals) |
| D-78 | A5-P1: A new measurement point gets its `primary` meter position at once, so a meter can be installed straight away; further positions are added only for a point with more than one meter. | Product owner, 2026-12-22 ("yes to all" on the open proposals) |
| D-79 | A7-P1: Bills and photos are accepted only as PDF, JPEG, PNG or WebP, recognised from their first bytes, up to 15 MB each; the same file is kept once per organization. | Product owner, 2026-12-22 ("yes to all" on the open proposals) |
| D-80 | A7-P2: Documents are read only through the API after its tenant check: streamed from local storage, or by a presigned S3 link that lives 60 seconds. | Product owner, 2026-12-22 ("yes to all" on the open proposals) |
| D-81 | Reconciliation covers three comparisons: the utility's supply meter against our bulk meter installed right after it (the bulk meter being the more accurate side); the utility's bill against a bill the MDMS works out for the same period, in volume and in money; and our bulk meter against the zone meters downstream. The bill comparison needs tariffs as data first. | Product owner, 2026-12-22 (explained in the thread; chose "Volumes and money") |
| D-82 | The menu is organised by operational responsibility, not by module: Dashboard; Map directly under it; Business operations (Customers & Accounts, Metering Operations, later Inventory & Supplies and Field Operations); Data & performance (later); Monitoring & technical (Exceptions & Investigations, Communications, Technical Management); System (User & Access Management, Configuration). Meters are a register inside Metering Operations. Sites sit under Customers & Accounts. Sections appear only once they work. | Product owner, 2026-12-22 (navigation discussion, "sites are fine under Customers & Accounts, lets build now") |
| D-83 | Coordinates are entered at installation and belong to the installation record: latitude, longitude, when, by whom, how (device position or entered by hand), accuracy when known. A moved meter gets new coordinates with its new installation and the earlier ones stay. Meter, service and gateway locations are different things. | Product owner, 2026-12-22 (navigation and map discussion) |
| D-84 | The map is a first-class section directly under Dashboard. It starts with installed meters and is designed to take in wider infrastructure: gateways, site boundaries, later other assets, each as its own layer. | Product owner, 2026-12-22 (navigation and map discussion) |
| D-85 | The sections left out of the first menu are built next: Readings & Consumption, Field Operations, Inventory & Supplies. Each is listed once it works; sites stay under Customers & Accounts (D-82). | Product owner, 2026-12-23 (asked why they were missing from the menu) |
| D-86 | Each meter's total volume is its register reading: Family A protocol 6 on fPorts 60 and 61 in litres, Family B fPort 2 `total_flow` in m³ (the product owner states that bulk meters count in m³). This is the per-field approval of inferred fields (D-48, D-77) for the example definitions 0.2.1 and 0.1.1; the fields stay `inferred`, so their readings are marked `suspect`. | Product owner, 2026-12-23 ("Yes, bulk meters count in m3") |
| D-87 | The application has an upload section: exported JSON history files are added there, and the meters, their messages and readings, and the gateways fill in from them. | Product owner, 2026-12-23 (uploader request) |
| D-90 | The section called Customers & Accounts (D-82) is called Clients, and the screens say client everywhere. A client has sites and each site has its meters, and the client's page shows them that way. | Product owner, 2026-12-23 ("change Customers and Accounts to Clients") |
| D-91 | Letters in front of a meter's printed number are not part of it: the meter number is the digits, leading zeros kept (1 to 8 letters followed by 6 to 20 digits, as network-server device names show it). A meter number written that way, in a site list, a search or a device name in the development setup, means the meter numbered by its digits. Same rule as the history uploader's device names (digits only). `mdms/meter_numbers.py`; no prefix or supplier is named in code. | Product owner, 2026-12-23 ("correct the meter numbers to the 12 digits, and when it sees [the prefix] know what it means") |
| D-92 | Reprocessing (decoding spec §9) decodes stored messages again with the decoder version assigned to the meter's model **at the time of the run**, not at the message's time: assignments keep saying which version applied when, and a new version is assigned from now. The new decoding is made current with the run's batch id and the time the version was chosen at; the replaced decoding's observations are marked superseded (`observation.supersede_decoding`), and the new observations are stored as for a live message. Times, clock conventions, the meter match and duplicate correlation are the message's own. Messages without a payload or a meter match are left alone. Needs `decoder.assign`; audited per run. No released consumption exists yet, so `release_impact` does not arise. `mdms/intake/reprocess.py`, migration 0031. | Product owner, 2026-12-23 ("load the D-86 decoder and reprocess the history") |
| D-93 | Meter status views are worked out per meter, not over the whole message history: `client.last_uplink(org, meter)` reads the meter's resolved messages most recently received first and keeps the latest uplink time (earliest gateway time, else received time; never the meter clock, D-41), stopping once a message was received more than a day before the latest uplink time found. So a message whose gateway clock was more than a day ahead can be missed; otherwise the result equals the 0011 rule. `meter_last_uplink`, `meter_communication` and `meter_summary` use it; same columns, and the same results on the development data. Indexes for the meter's latest messages and latest reading. Partitioned tables get no planner statistics from autovacuum: `python -m mdms.db.statistics` (owner) refreshes them and should run after large imports, uploads or reprocessing and on a schedule. Migration 0032. | Product owner, 2026-12-23 ("yes go ahead with the fix", after screens took over 30 s) |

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
| P-30 | Device clock convention recorded per communication device model, with per-device override. | analysis F6 |
| DF-P7 | Family A manufacturer workbook (origin confirmed 2026-12-22) is manufacturer documentation: its fields are `documented` per field with a sheet locator; conflicts with the data are kept in field notes and raised with the manufacturer. | decoding/family-a-workbook-review.md |
| DF-P8 | Family A protocol 6 on fPorts 60/61 stays `inferred` until the manufacturer confirms the protocol 5 layout; then the midnight (fPort 60) and live (fPort 61) totalisers become register readings in litres. **Approved per field on 2026-12-23 (D-86); the evidence level stays `inferred`.** | decoding/family-a-workbook-review.md |
| DF-P9 | Family A fPort 60/61 daily usage values are never used as usage (the meter stores 8 of 10 mantissa bits, so values of 256 or more wrap); daily usage comes from totaliser differences. | decoding/family-a-workbook-review.md |
| HU-P1..P4 | History uploads: a kind of device (application + first six DevEUI characters) gets its meter model once; a meter already on another model keeps it; custody reaches back to the first message; an empty gateway place is filled from the network server. | design/history-uploads-v0.1.md |
| U-CV | Defaults pending CV-Q1..CV-Q6, built as settings: suspect readings included and flagged (Q1); utility bills may be prorated, marked (Q2); summary signal = best gateway of the last uplink (Q3); tolerances 2 % utility vs bulk, 5 % bulk vs zones (Q4); missing-uplink limit 26 h (Q5); any user with the permission may finalize (Q6). Not business rules until confirmed. | client-view-reconciliation-v0.1.md §12 |
| CL-P1 | A client's sites and meters can be loaded from a Word or CSV list. The file only proposes rows, which a person checks and changes before saving. Each listed number becomes both meter number and serial; a meter already in custody under it is used, never registered twice, and never moved from where it is installed. Loading again only adds what is missing. | mdms/api/site_list.py |
| CL-P2 | A list without installation dates is saved with one day given by the person, "in place since", as the start of every installation (or the start of custody when later), with that wording kept as the reported date. | mdms/api/site_list.py |
| CL-P3 | A listed meter not marked bulk gets a measurement point with purpose `zone`; one marked bulk gets `bulk_supply`. Which point feeds which is not taken from the list. | mdms/api/site_list.py |
| MP-P1 | Every meter opens on a page of its own (the meter portal) instead of beside the list, for staff. It brings together status, usage per day and hour, alarms, measurements, connectivity, place, photos, history and what staff can do. Which alarms and measurements it shows comes from the decoder definition, never from the supplier. | Asked for by the product owner, 2026-12-23; the design is proposed |
| MP-P2 | Usage per hour comes from two sources, shown apart: the hourly values a meter sends, and the rise of its register between readings at most two hours apart. Neither feeds consumption. An hour that isn't established is never guessed. | Proposed with the meter portal |
| MP-P3 | Photos and documents belong to the meter and stay with it when it moves, under the rules of D-79 and D-80. Taking one off needs a reason; the file and the record are kept. Adding, taking off and moving need `installation.manage`. | Proposed with the meter portal |
| DF-A3 | An interval series may be anchored to the last midnight on the meter's clock before reception (`midnight_before_reception`) and may say its order (`earliest_first`, `latest_first`). See the decoding format, §15. | Proposed; no published definition uses it |

## Deferred

| ID | Topic | Returns at |
|---|---|---|
| F-01 | Hydraulic network graph | After stage 1d |
| F-02 | Alarms, prepaid, commands, tariffs | Later phases |
| F-03 | Native partitioning vs TimescaleDB | When measured ingestion volume is known |
| F-04 | Multiple communication channels per meter in practice | When a real dual-radio meter appears |
| F-05 | Cross-tenant transmission correlation (two tenants' network servers hearing one device) | Only if a real deployment needs it |
| F-06 | Reconciliation screens (A8) and the tariff and bill design that comparison 2 of D-81 needs. The database and calculation from client view step 6 stay as built. | When the product owner has real utility bills and the tariff sheet (deferred 2026-12-22; numbered F-05 until 2026-12-31, a number already in use) |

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
| U-02 | Default late-message policy in transfers | Stage 1d | Commercial decision; contract templates with customers | `handover_to_previous`, `history_sharing = none` |
| U-03 | Who may authorize and approve estimates; must they differ from the requester? | Stage 1c | Customer billing governance and regulator rules | Separate roles; requester can't approve |
| U-04 | Monthly period boundary: calendar month or configurable read day | Stage 1c | Customers' billing cycles | Tenant local calendar month |
| U-05 | Do rejected delivery items get a registry meter? | Stage 1b | Procurement process | Yes, so the rejection traces to a serial |
| U-10 | Is a platform signature on sealed envelopes needed, or is a content hash enough? | Stage 1d | Legal or contractual requirement for evidence | Hash plus signature |
| DF-U1 | Units for Family A credit, hourly and daily values and Family B flows/totals (Family A totalisers: litres, manufacturer workbook, 2026-12-22; Family B total volume: m³, D-86) | Before unit-bearing readings | Manufacturer documentation or reference-meter comparison | Unknown; values kept unitless |
| DF-U2 | Family A: largely answered by the manufacturer workbook (fPort 60 = midnight report, 61 = live report; packed counters; daily values, whose order and 8-bit wrap conflict with the workbook, see DF-P9). Still open: protocol 6 layout (DF-P8), fPort 225 protocol 7, fPort 119 protocol 6, fPort 37 29-byte frame | Before those fields feed readings | Manufacturer confirmation | Inferred or unverified |
| DF-U4 | Which midnight the Family A fPort 59 values end at (hour order documented: element 0 = hour before midnight, going backward) | Before interval readings | Manufacturer documentation | Intervals unanchored. Evidence from one real meter (2026-12-23, inferred): the 24 values cover the local day before arrival, and on 6 of 6 days that could be compared hour by hour they run backwards from midnight (mean error 1.1% of the day, against 5.7% forwards). The manufacturer's packet definitions (project files, sheet 59) say the same: the log starts at the hour before midnight and goes backwards. That documents the order; that the midnight is the last one before arrival still rests on the samples. DF-A3 would let a definition say it |
| DF-U5 | Family B check-byte algorithm | Before checksum enforcement | Manufacturer documentation | Kept as unverified bytes |
| U-MAP | Which base map provider the product uses in production | Before customers use the map | OpenStreetMap's public tiles warn commercial services that access may be withdrawn; choose a provider with a service agreement, or host tiles | OpenStreetMap public tiles, for development and light use |

## Open items by stage (2026-12-19)

| Stage | Still open | What answers it |
|---|---|---|
| **Stage 1a** (registration, ingestion, resolution, decoding, readings) | None. Implementation authorized (D-46). | — |
| Stage 1a go-live data | DF-U1 units, DF-U2 field meanings, DF-U4 fPort 59 hours, DF-U5 check byte; clock conventions per model (D-35) | Manufacturer documentation, or field verification. Until then the affected fields stay unverified and don't feed readings. |
| **Client view and reconciliation stage** (D-43) | Its logical design: which parts of 1b/1c it pulls forward (sites, measurement points, installations, customers), the feeds relation (D-42), utility figures (D-40), online and summary rules (D-41) | A logical design draft for that stage, for review |
| Stage 1b | U-05 rejected delivery items | Procurement process |
| Stage 1c | U-03 estimate approval roles, U-04 period boundary | Billing governance |
| Stage 1d | U-02 late-message policy in transfers, U-10 envelope signature | Commercial and legal |

|---|---|---|
