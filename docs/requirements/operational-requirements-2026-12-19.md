# Operational Requirements and Fit-Gap (2026-12-19)

Status: **requirements recorded; gaps and questions awaiting Sage's answers.** Nothing in the relational model has been changed. Proposals below are not decisions.

## 0. Design stance (Sage, 2026-12-19)

Clients are of any kind: a school, an industrial site, a warehouse, a residential estate with a main bulk meter and zones feeding each house, and kinds not yet seen. **The system must not be designed around any one client type**, just as it must not be designed around one meter supplier. Client type is data (a label), never a branch in the logic. Metering layouts are arbitrary: any number of levels (utility supply → bulk → zone → sub-zone → house), any number of meters per level, changing over time. Reconciliation works the same way at every level of every layout. The school and residential cases below are examples, not the design.

## 1. Requirements as stated

| ID | Requirement (Sage, 2026-12-19) |
|---|---|
| OR-01 | Create users in the system. |
| OR-02 | See all my clients as a whole (client list / overview). |
| OR-03 | Open a client and see the meters assigned to that client, with a summary per meter. |
| OR-04 | Per-meter summary: serial number, RSSI, SNR, usage, status. A meter that sent today is online. Basic information for every meter of the client. |
| OR-05 | Reconciliation per client, choosing what to compare. |
| OR-06 | Client with a bulk meter (example: a school; equally an industrial site, warehouse or residential estate): compare usage through our bulk meter with the water utility's supply meter (main use). Zonal meters confirm the water reached the points where they are placed (bulk vs zonal). |
| OR-08 | Usage is plotted by the meter's own timestamp (Family A calls it `DateSSE`: the time the meter is counting on), meaning "usage up to this time". Gateway times (when each gateway heard the packet, with its RSSI/SNR) are a separate record. |
| OR-07 | Client with only a domestic zonal (small) meter (example: a single household): calculate usage from that meter alone, without the upstream bulk meter. |

### Glossary (Sage's terms)

| Term | Meaning | Model term |
|---|---|---|
| Client | A customer of the operating company (school, residential household) | `customer` (not a tenant/organization) |
| Supplier (in reconciliation) | The water utility that supplies the client, not the meter manufacturer | Not modelled yet (G3) |
| Bulk meter | Our meter at the client's inlet, downstream of the utility meter | `measurement_point` purpose `bulk_supply` |
| Zonal meter / domestic zonal meter | Our smaller meter at a building, zone or household | `measurement_point` purpose `customer_consumption` or `check`; not the model's `zone` table |

## 2. Fit against relational model v0.3.1

| Req | Covered by | Fit | Stage today |
|---|---|---|---|
| OR-01 | app_user, membership, role, permission, membership_role, audit_log | Covered for operating-company staff. Client-portal users not modelled (G7). | 1a |
| OR-02 | customer, service_account, service_agreement | Covered. | 1c |
| OR-03 | customer → service_agreement → service_point → service_point_measurement → measurement_point → meter_position → meter_installation → meter | Path exists, but only meters linked to a client service point appear (G2). | 1b + 1c |
| OR-04 serial | meter.manufacturer_serial_as_printed | Covered | 1a |
| OR-04 RSSI/SNR | gateway_reception (per gateway per uplink) | Data covered; display rule for several gateways and projection column missing (G6) | 1a |
| OR-04 usage | meter_reading → consumption_interval | Needs a defined period (G6); consumption_interval is 1d | 1a/1d |
| OR-04 status / online | meter_current_state.communication_condition, last_reading_at | Field exists; "online" rule not defined (G6) | 1b |
| OR-05 | — | **Not modelled** (G5) | — |
| OR-06 bulk vs utility | measurement_point purposes exist; utility meter and its data source not modelled | **Gap** (G3, G4, G5) | — |
| OR-06 bulk vs zonal | dma + dma_boundary_measurement could express inflow vs consumers | Partial; no simple upstream/downstream relation between a client's meters (G4) | 1d |
| OR-07 zonal only | readings of one measurement point | Covered once usage is defined | 1b |

## 3. Gaps

| ID | Gap | Option (proposal only) |
|---|---|---|
| G1 | **Staging.** The client view needs customers (1c), installations (1b) and usage intervals (1d). Stage 1a has none of these. | Decide whether the client view moves earlier in the stage plan. |
| G2 | **Which meters belong to a client.** A meter shows under a client only through a service point of that client. Bulk and zonal meters that are not billing points need a `service_point_measurement` link with role `sub_meter` or `check`. | Use existing roles, plus a role for the utility supply meter; or link measurement points to the customer directly. |
| G3 | **Utility (supplier) meter.** Not our meter, probably no radio, data comes from utility bills or manual reads. The registry requires a model and serial; a bill gives a volume over a period, not a register reading. | A third-party meter in the registry with the utility as owner, plus manual readings; and/or a new "utility billed volume" record (period, volume, bill reference, evidence). |
| G4 | **Metering hierarchy (central gap).** No generic record that one measurement point feeds others (utility → bulk → zones → houses, any depth, any client type). DMA boundaries cover utility networks; the full network graph is deferred. | One generic, effective-dated "feeds" relationship between measurement points, forming a tree of any depth per client, so layouts change without losing history. Reconciliation then means: compare any point with what feeds it, or with the sum of what it feeds. |
| G5 | **Reconciliation.** Must work identically for every client type and every level. No reconciliation definition (which points on each side) or run (period, values, difference, data quality, frozen result). | `reconciliation_template` (per client: upstream side, downstream side, method) and `reconciliation_run` (period, inputs with source readings/estimates, totals, difference, % loss, data-quality flags, immutable once issued). Kept in analytics, separate from decoding. |
| G6 | **Meter summary rules.** "Online" = sent today: tenant-local calendar day, or within the last 24 h? Which RSSI/SNR when several gateways heard the last uplink (best, or per gateway)? Usage over which period (today, this month, since install)? Last RSSI/SNR is not on any projection. | Policy-versioned communication-condition rule; add last signal values to `communication_device_current_state` (rebuildable projection). |
| G7 | **Client-portal users.** If clients (e.g. the school) log in to see their own meters, users need access scoped to one customer, which the model does not have. | Customer-scoped membership, if wanted. |

## 3a. Timestamps (OR-08) checked against the samples

| Time | Source | Use |
|---|---|---|
| Meter time | Inside the payload, set by the meter's clock (Family A `DateSSE`, Family B a date-time text) | Proposed: the time axis for usage plots ("usage up to this time"), after the checks below |
| Gateway time | Each gateway that heard the packet, with RSSI/SNR | Online status, signal quality, checking the meter clock, matching duplicates |
| Received time | When the MDMS received the delivery | Evidence and audit |

Findings from the sample files that refine OR-08 (proposal TS-P1, not yet a decision):
1. **The rule must be generic:** "the meter's own timestamp", whatever the supplier calls it. Each decoder definition marks which field is meter time. Family B has no `DateSSE` and some Family A frames (fPort 59) carry no meter time at all.
2. **Local time, not UTC:** Family A `DateSSE` and Family B times are local time (UTC+2) written as if UTC. Before plotting they are converted with the clock convention (DF-U3), so usage lands on the right day.
3. **"Up to this time" fits the data:** Family A daily frames (v6) carry 23:59:59 on 302 of 324 frames, i.e. usage up to the end of that day.
4. **Meter clocks can be wrong:** one new meter's clock is about 77 days behind. Plotting by its meter time would put today's usage 77 days in the past. Proposed: when meter time fails the clock check, the reading is flagged and shown on gateway time, marked as such; never silently.
5. **Frames with no meter time** need a stated convention (DF-U4).

## 4. Questions for Sage

1. Do clients themselves log in (G7), or only your staff?
2. How do you get the utility meter's figures today: utility bill, manual read, photo? Is the utility meter ever on our network (G3)?
3. "Online" = a message during today (local calendar day) or within the last 24 hours? Usage period on the summary (G6)?
4. Should the client view and reconciliation move earlier in the stage plan (G1)?
5. Is one generic "feeds" tree between measurement points (any depth, any client type, effective-dated) the right foundation for reconciliation, rather than DMAs (G4)?

## 5. Design input for the client view and reconciliation stage (Sage, 2026-12-19)

The metering hierarchy (D-42) must support real bulk-to-zonal reconciliation, not only a visual parent-child view. Keep:
- totalizer differences;
- unit conversions;
- tolerance for missing uplinks;
- discrepancies between upstream and downstream consumption.

The logical design for that stage is drafted only after Sage asks for it, and must not change the approved Stage 1a architecture.
