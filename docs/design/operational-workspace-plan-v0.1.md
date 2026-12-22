# Operational workspace plan v0.1

Status: **draft for product-owner review** (2026-12-22). Nothing here is a business rule until approved (see the decision register). Proposals are numbered OW-P1..P10, questions OW-Q1..Q6.

## 1. Purpose and origin

On 2026-12-22 the product owner shared a look-and-feel guide of the organization's existing smart meter system and asked which of its operational patterns are worth bringing into the MDMS. This plan records what was agreed in that discussion, turns it into proposals, and changes the remaining screen build order.

The guide itself is kept in project files, not in the repository, because it names suppliers and a customer organization. Nothing from it is copied as branding: names, crests and flags become per-organization branding later.

Agreed in discussion (product owner, 2026-12-22):

- Bring over proven operational patterns, not a new interface invented from scratch.
- Adopt: list beside detail, meter health at a glance, day-by-day message timeline, usage charts, gateway view, one search box, exception lists. Later: live raw log, map.
- Replace the rolling 24 h online rule (D-41) with expected-window states.
- Gateway view and exception lists deserve more weight than first proposed.
- Add meter history, the raw-message-to-reading chain from the meter, and consumption release history.
- One application serving operations, technical staff and management, with different starting points ("agreed").

## 2. Principles carried over

- Never let a label replace the evidence behind it: every status shows the timestamp or record it was derived from.
- Missing data is not poor health. "No battery reading" is never shown as "battery low".
- Actual, estimated, incomplete and unreleased consumption are always distinguishable.
- Problems come to staff (exception lists) rather than staff searching thousands of meters.
- Vendor independence: menus, filters and lists come from the catalog, never from supplier names.

## 3. Users and starting points (OW-P1)

One application, three working perspectives:

| Perspective | Typical work | Starting point |
|---|---|---|
| Operations | Meters, installations, clients, everyday exceptions | Open exceptions in the communication and asset categories, then the client list |
| Technical | Communication, raw messages, decoding, gateways, data quality | Open exceptions in the processing and data quality categories, then the message explorer |
| Management | Performance, consumption, network health, outstanding problems | Overview: meters by communication state, open exceptions by category, severity and age |

A perspective is a starting page and a default level of detail, not a permission. Permissions stay as they are. Each role names a default perspective, and a user can switch perspective from the shell. Technical detail (bytes, decoder versions) stays one click away for everyone allowed to read messages.

## 4. Workspace layout and style (OW-P2)

- **List beside detail.** Lists (meters, clients, messages, integrations, exceptions) sit on the left, and the selected record opens beside them. Filters, sorting, page and selected record live in the address, so back, refresh and shared links return to the same place.
- **One visual style.** The card style from the existing system, with its blue kept for the main navigation so it feels familiar. The colours go into the existing design tokens. There is no second "shell" style.
- **One format** for dates and times (organization time zone, for example `21 Dec 2026, 14:05`), volumes (litres or m³ with thousands separators) and, later, money.
- **Risky actions** (when remote commands arrive) are kept apart from everyday buttons, coloured as risky, and confirmed.
- **No secrets on screen.** Credentials are never displayed, only reset.

## 5. Unified search (OW-P3)

One search box in the shell. `GET /api/search?q=` returns typed results, grouped by entity type:

| Input looks like | Matches | Result type |
|---|---|---|
| Hex identifier, with or without separators | Device identities in any namespace (DevEUI, IMEI, ...) | Device identity, leading to its meter now and in the past |
| Meter number or serial (normalized as already done for registration) | Meters in custody | Meter |
| Client name | Customers | Client |
| Site name or address text | Sites | Site |
| Network-server reference | Integration registrations | Registration |

Results are tenant-scoped through the existing row-level security. When an input matches more than one type (a number that is both a meter number and part of a serial), every match is shown under its type, never silently picked.

## 6. Communication state (OW-P4, replaces D-41's online rule)

**States:**

- **Online:** the last received uplink is within the expected reporting window.
- **Delayed:** no uplink within the expected window, but still within the offline threshold.
- **Offline:** the time since the last uplink exceeds the offline threshold.
- **Unknown:** not enough information: no reporting profile applies, or the meter has never reported.

**Reporting profile.** A new catalog object, platform-wide or organization-specific, with:
- `expected_interval`: how often the meter should report.
- `offline_after`: when silence becomes Offline. It must be at least the expected interval. The gap between the two is the grace period.

**Which profile applies** is resolved in this order, the most specific first:
1. Meter override.
2. Meter model default.
3. Organization default.
4. None, which gives Unknown.

Assignments are effective-dated, so a past state can be explained with the profile that applied then.

**Evidence.** The state is computed at read time from the last received uplink. `received_at` is ingestion evidence, not the meter's clock. Every display shows the state, the last received time and the profile used. The state is never stored as a replacement for those facts.

**Usage boundaries in D-41 are unchanged:** today and month to date stay calendar boundaries in the organization's time zone. `client.meter_summary` is replaced in a new migration so that its `online` flag becomes the four-state value; merged migrations are not edited.

## 7. Meter health at a glance (OW-P5)

The meter list and meter overview show:
- communication state and last received time
- signal: best gateway, RSSI, SNR, and gateway count for the last uplink
- battery, when a decoded field provides it
- last reading and its quality
- active alarms
- open exceptions

Each value shows "no data" when absent, distinct from a poor value. Battery and signal are judged against thresholds only when a policy defines them; until then the raw value is shown without a verdict.

## 8. Exceptions (OW-P6)

An exception is a stored, actionable operational problem, not a coloured indicator.

**Record:**
- category, type and severity
- subject: meter, device identity, raw message or installation
- reason, in plain words
- evidence: references to the records that triggered it, plus a snapshot of the values
- first detected, last seen and occurrence count
- status

**Status:** open, acknowledged, resolved or dismissed. Resolving or dismissing records who did it, when, and why. An exception can also resolve automatically when its condition clears, with the clearing evidence recorded.

**Rules:**
- There is at most one open exception per type and subject. A repeat updates last seen and the count.
- Exceptions are never deleted. Status changes are kept as history rows and audited.
- Severity has a default per type and can be changed per organization.
- Detectors are database functions run by a periodic command (`python -m mdms.exceptions.detect`). The intake worker raises processing exceptions as it goes. A scheduler such as Celery can run the command later.

**Types, and whether they can be detected with today's data:**

| Category | Type | Detectable now? | Source |
|---|---|---|---|
| Communication | Meter not reporting | Yes, once profiles exist | Communication state Offline |
| Communication | Unexpected communication gap | Yes | Gap between consecutive uplinks above the offline threshold, even if the meter is back |
| Communication | Unrecognised device | Yes | Resolution outcome `unresolved` |
| Data processing | Decoding failure | Yes | Decoding outcome other than decoded or decoded with warnings |
| Data processing | Unsupported payload version | Yes | No frame or ambiguous decoder |
| Data processing | Invalid or incomplete reading | Yes | Reading quality suspect or rejected; decoded with warnings |
| Data quality | Out-of-order reading | Yes | Meter time going backwards, or the register falling without a rollover |
| Data quality | Possible duplicate measurement | Yes | Repeat classifications and transmission correlations that are probable or uncertain |
| Data quality | Suspicious consumption change | Needs a rule (OW-Q3) | Usage against the meter's own history |
| Asset operations | Meter without an active installation | Yes | Custody without a current installation |
| Asset operations | Identity conflict | Yes | Resolution ambiguous; sign-in identity conflicts stay in the audit log |
| Asset operations | Unresolved meter handover | Later (Stage 1d) | Handover envelopes |

## 9. Meter page (OW-P7)

The meter page uses tabs instead of one long scroll:

1. **Overview:** health (section 7), and a basic usage chart for the last 14 days. Days with no or partial coverage are shown as incomplete, never as zero. Estimated and unreleased values get their own marking once Stage 1c exists.
2. **History:** one chronological timeline of everything recorded about the meter:
   - registration
   - custody periods
   - installations, removals and replacements, with uncertainty bounds and the dates as reported
   - the client and measurement point at each installation
   - device links and identity changes
   - who recorded each event, and when

   Each event opens its detail. Reported time and recorded time are both shown.
3. **Messages:** a day-by-day timeline in the organization's time zone, with time, fPort, a short summary of decoded values, and correlation (duplicate) status. Each message opens the full chain (OW-P8).
4. **Network:** the gateway view (OW-P9).
5. **Exceptions:** open and past exceptions for this meter.
6. **Details:** registers, identities, custody and model.

## 10. Raw message to reading (OW-P8)

From any reading, measurement, event or message on the meter page, one click reaches the chain the message explorer already shows (PR 16):

1. **Incoming evidence:** payload, fPort, device identity, delivery envelope, timestamps, and every gateway reception.
2. **Interpretation:** decoder definition and version, selected frame, and extracted fields with byte ranges and evidence level (D-44).
3. **MDMS processing:** the readings, measurements and events created, their quality and clock checks, and the consumption they contribute to.

Reprocessed messages show every decoding, current and superseded.

## 11. Gateway view (OW-P9)

This uses the receptions already stored in `ingest.gateway_reception`.

**Per meter:**
- each gateway that heard it, with its reference
- last reception time
- receptions in a chosen period
- average and latest RSSI and SNR
- reception history as a list and a chart

**Per uplink:** every gateway that heard the same transmission, with its own RSSI, SNR, frequency and time. This also includes receptions grouped by transmission correlation, which helps when investigating duplicates.

**Per gateway:** the meters it hears, reception counts and signal over time.

A gateway is identified by its network-server reference. Gateway names, locations and an asset register for gateways come with the map and location work.

## 12. Consumption release history (OW-P10)

Release history depends on Stage 1c (consumption periods, estimates, releases), which is not built yet. When it is, a staff member can open a released period, see the readings and estimates behind each figure, and see whether it was later corrected. Until then, usage is shown as provisional and labelled so.

## 13. Revised build order

Each row is one pull request, opened only after the previous one merges.

| # | Pull request | Contains |
|---|---|---|
| W1 | Workspace layout and search | Style tokens from the existing system, list beside detail with state in the address, unified search API and box |
| W2 | Communication state and meter health | Migration: reporting profiles and assignments, four-state function, `client.meter_summary` replaced; health in the meter list and overview; profile settings |
| W3 | Exceptions | Migration: exception record, history and type catalog; detectors for the "detectable now" types; worklist, acknowledge, resolve and dismiss with a reason |
| W4 | Meter page | Tabs, history timeline, basic 14-day usage chart |
| W5 | Technical investigation | Day-by-day message timeline per meter, gateway view (per meter, per uplink, per gateway), links from observations to the message chain |
| W6 | Starting points | Default perspective per role, operations, technical and management home pages |
| then | A4+U3 to A8+U7 | Decoder workbench, clients, layouts and installations, utility figures, reconciliation, as planned in api-and-admin-ui-plan-v0.1, built in the new layout |
| later | Analytics and more | Heatmaps and advanced charts; release history (after Stage 1c); map (after location management); live raw log; notifications and remote operations |

The acceptance target is unchanged: the end-to-end staff workflow from the API plan.

## 14. Questions for the product owner

- **OW-Q1 Default reporting profile.** What expected interval and offline threshold should apply when nothing more specific is set? Proposed default: Unknown until a profile is set, with a suggested organization default of 24 h expected and 72 h offline. Intervals read from the sample histories would be marked as inferred.
- **OW-Q2 Exception severities.** Proposed: three levels (information, warning, critical), with a default per type. Is automatic resolution acceptable when a condition clears, or must a person always close an exception?
- **OW-Q3 Suspicious consumption.** What counts as suspicious? For example, a day above a multiple of the meter's 30-day median, or any flow during hours the client marks as closed. This can wait until W3 is in use.
- **OW-Q4 Decoder workbench timing.** Should the workbench (A4) stay after W1 to W6, or come earlier because decoder approvals block register readings (D-48)?
- **OW-Q5 Management overview.** *Answered 2026-12-22 (D-70): states, exceptions by category, severity and age, usage this month and latest reconciliation losses by client.* Which figures matter most on the management home page beyond communication states and open exceptions? For example, consumption totals or reconciliation losses by client.
- **OW-Q6 Battery and signal thresholds.** Should these be policies per meter model, so health can show "low" and "weak" verdicts, or should raw values be shown only for now?
