# Client View and Reconciliation: Logical Design v0.1

Status: **approved 2026-12-19 (D-49)**; CV-Q1..CV-Q6 still open, built as settings with the proposed defaults. Originally drafted under D-47. Design only: no SQL, no migrations, no code. Nothing here is a decision until approved; proposals are numbered CV-P1 to CV-P12 and questions CV-Q1 to CV-Q6 (§12). It builds on the approved Stage 1a architecture and does not change it.

## 1. What this stage must do

| Source | Requirement |
|---|---|
| OR-02 | See all clients as a whole. |
| OR-03, OR-04 | Open a client and see its meters, each with serial, RSSI, SNR, usage and status. |
| D-41 | Online = reported within a rolling 24 h. Summary usage = today and month to date, calendar boundaries in the organization's time zone. |
| OR-05, OR-06, OR-07 | Reconcile per client, choosing what to compare: utility supply meter vs our bulk meter, bulk vs zonal meters, any levels; or usage from a single domestic meter with nothing upstream. |
| OR-08, D-37 | Usage is placed by the meter's own time ("usage up to this time"), with marked fallbacks. |
| D-40 | Utility figures come from bills (primary), manual readings or photographs (supporting; OCR only suggests). Originals, entered values, who, when and corrections are kept. |
| D-42 | A "feeds" hierarchy of any depth, effective-dated, with flow direction and history, no cycles unless a documented physical arrangement needs one. Real reconciliation: totaliser differences, unit conversions, tolerance for missing uplinks, upstream vs downstream discrepancies. |
| D-39 | Staff users only, designed so client accounts can be added later without restructuring tenancy. |
| Rule | Client type is data, never a branch in the logic. Layouts have any depth. |

## 2. Principles

1. **One mechanism for every client type.** A school, warehouse, factory, estate or single house differ only in data: how many measurement points, how they feed each other, and which comparisons are saved.
2. **The hierarchy is physical and historical.** Who feeds whom is recorded with validity periods. A change of layout closes the old relationship and opens a new one, so past reconciliations still explain themselves.
3. **Usage is derived from evidence, never typed in.** Every usage figure names the readings (or utility figures) it came from, the method and the policy version.
4. **Gaps are visible.** Missing uplinks, suspect readings, meter-clock fallbacks, rollovers, meter replacements and unit conversions are reported with the result, never hidden inside a number.
5. **A finalized reconciliation is frozen.** Later corrections create a new run that supersedes it; the old one is kept.
6. **The database enforces the invariants** that protect attribution, hierarchy integrity and tenant isolation (no cycles, no overlapping installations, frozen runs), not application checks alone.

## 3. Entities brought in from relational model v0.3.1

Stage 1a has meters, devices, readings and evidence, but no clients or places. This stage brings in the smallest part of the approved v0.3.1 model that the client view needs, unchanged in meaning:

| Entity (v0.3.1) | Used for |
|---|---|
| `customer` | The client. Client type is a label (`customer_type`, free vocabulary per organization). |
| `site` | A place belonging to a client (a school campus, a warehouse, an estate). |
| `measurement_point` | A metering location at a site, independent of which meter is there. Purpose is data: `utility_supply`, `bulk_supply`, `zone`, `unit`, `check`, or others the organization adds. |
| `meter_position`, `meter_installation` | Which meter is at which measurement point over time, with earliest/latest bounds for uncertain install and removal times. |
| `reading_attribution` | Which measurement point a reading counts for (definite only when the reading lies outside any installation uncertainty). |

Billing entities (`service_point`, `service_account`, `service_agreement`) are **not** needed for the client view or reconciliation and stay in their later stage.

**CV-P1:** client ownership of places is effective-dated: `customer_site (customer_id, site_id, valid_during)`. A site can move to another client without rewriting history. A meter appears under a client when it is installed at a measurement point of one of the client's sites at the time in question.

## 4. Metering hierarchy (D-42)

**CV-P2:** one generic relationship between measurement points:

| Column | Meaning |
|---|---|
| `upstream_point_id`, `downstream_point_id` | Water passes the upstream point before the downstream point. |
| `valid_during` | Effective period. Closed, never edited, when the layout changes. |
| `flow_direction` | `forward` (normal), `bidirectional` (reverse flow possible). |
| `relationship` | `supplies` (all downstream water passed upstream) or `partial` (the downstream point receives part of its water elsewhere). |
| `basis`, `documented_by` | How the relationship is known (site survey, drawing, installer statement) and the person who recorded it. |
| `cycle_exception_ref` | Set only when a documented physical arrangement (for example a ring main) requires a loop; otherwise loops are refused. |

Invariants enforced by the database:
- No relationship from a point to itself; no overlapping duplicates of the same pair.
- **No cycles** in the relationships valid at any instant, unless every relationship in the cycle carries a `cycle_exception_ref`. Checked by a trigger with a bounded recursive walk at insert and when a period changes.
- Both points belong to the same organization (composite tenant keys).
- Points may belong to different sites or clients (a utility supply point can feed several clients' bulk meters).

The tree is any depth: utility supply → bulk → zone → house, or utility → house, or a single house with nothing above it.

## 5. Utility figures (D-40)

The utility's meter is usually not on our network. Its figures enter as documents and values.

**CV-P3:** the utility supply meter is a `measurement_point` with purpose `utility_supply`, optionally with a third-party meter in the registry (owner = the utility party) when its serial is known. Figures attach to the measurement point, so reconciliation needs no special case for "not our meter".

| Entity | Content |
|---|---|
| `utility_document` | The original file (bill PDF, photograph) in object storage: SHA-256, size, type, uploaded by, uploaded at, utility party, bill reference. Immutable. |
| `utility_figure` | `measurement_point_id`, `kind` (`billed_reading`, `billed_volume`, `manual_reading`), meter identifier as printed on the bill, reading value or period volume, unit as printed, period (for billed volumes) or reading time, `source` (`bill`, `manual`, `photo`), document reference, entered by, entered at, `status` (`entered`, `verified`, `superseded`), verified by. |
| `utility_figure_suggestion` | Values an OCR step suggests from a document. Never used in calculations until a person enters or confirms them as a `utility_figure`. |

Corrections are new figures that supersede the old one, with a reason. **CV-P4:** a figure used in a finalized reconciliation must be `verified` by a person other than the one who entered it.

## 6. Usage calculation

Usage for a measurement point over a period is computed, not stored as an editable value.

### 6.1 From our meters' register readings

1. Take the measurement point's installations overlapping the period. Each installation contributes its own meter's register readings (a replacement splits the period into segments; the old meter's last reading and the new meter's first reading are never subtracted from each other).
2. Use readings attributed definitively to the point, placed by D-37 time. Readings whose time is a fallback (gateway, network or received time) are used but marked.
3. **Boundary values (CV-P5):** a period boundary takes the reading nearest the boundary within a tolerance (policy, default 2 h); if none is close enough, the value is interpolated linearly between the readings either side, exactly (no rounding, DF-A1), and marked `interpolated`. If there is no reading on one side, the segment is `open` and the usage is reported as a lower bound.
4. **Totaliser difference:** end value − start value per segment, summed over segments. A decrease is a **rollover** when the register has a `rollover_value` and the drop is consistent with it (difference + rollover); otherwise it is flagged `register_decreased` and the segment is excluded from totals until reviewed.
5. **Multipliers and units:** register multipliers are applied exactly. Values are converted to the reconciliation's unit with exact factors from a unit table (e.g. L → m³ = 0.001). A conversion that cannot be exact is refused, not rounded.
6. **Suspect readings** (e.g. unit taken from register configuration, inferred sources approved per field) are included and the result inherits the flag. **CV-Q1** asks whether suspect readings should instead be excluded by default.

### 6.2 From utility figures

- Two `billed_reading` figures: difference of the readings (same rollover and unit rules).
- A `billed_volume` for a period that differs from the reconciliation period is prorated by time, marked `prorated`. **CV-Q2** asks whether proration is acceptable or periods must match the bill exactly.

### 6.3 Quality of a usage figure

Every figure carries: `coverage` (share of the period with readings no further apart than the missing-uplink tolerance), the number of readings used, boundary methods (`nearest`, `interpolated`, `open`), clock fallbacks, rollovers, replacements, conversions and suspect inputs. Overall status: `complete`, `complete_with_flags`, `partial` (open segment or coverage below policy), `insufficient` (no usable readings).

**Missing-uplink tolerance (CV-P6):** a policy value (default: readings at most 26 h apart for daily-reporting meters) defines when a gap reduces coverage. Missing uplinks do not stop a reconciliation: totaliser differences still give the exact volume between the readings that exist, and the gap only limits how precisely the volume can be placed in time.

## 7. Client overview and meter summary (OR-02 to OR-04, D-41)

### 7.1 Client list

Per client: name, type, number of sites and measurement points, meters installed now, meters online / offline now, last reconciliation result and date, open data-quality issues.

### 7.2 Meter summary (per meter installed at the client now)

| Field | Rule |
|---|---|
| Serial | `manufacturer_serial_as_printed`. |
| Measurement point / site | From the current installation. |
| Last uplink | Latest resolved raw message for the meter: gateway time (earliest reception), else received time. |
| RSSI, SNR | From the last uplink's **best reception** (highest SNR, then RSSI), plus how many gateways heard it. **CV-Q3** asks whether to show all gateways instead. |
| Online | A resolved uplink within the last 24 h (rolling, D-41), by gateway or received time, **not** meter time (a wrong meter clock must not make a meter look online or offline). |
| Usage today, month to date | §6 usage with calendar boundaries in the organization's time zone (D-41), with its quality status. |
| Status | Communication (online, offline since), plus latest flags: clock check failed, alarm events raised and not cleared, suspect readings, no decoder assigned. |

**CV-P7:** the organization gets a `time_zone` setting (e.g. Africa/Gaborone) used only for calendar boundaries and display. It is never used to interpret meter clocks, which keep their own conventions (D-35).

**CV-P8:** the summary is computed by database views first; a maintained projection (`meter_current_state` from v0.3.1) is added only when volume requires it.

## 8. Reconciliation (OR-05 to OR-07)

### 8.1 Templates: what to compare

**CV-P9:** a `reconciliation_template` per client, chosen by staff:

| Field | Meaning |
|---|---|
| `customer_id`, `name` | e.g. "Utility vs bulk", "Bulk vs zones", "Block C". |
| `upstream_points` | One or more measurement points (normally one). |
| `downstream_points` | One or more measurement points, from any level. |
| `unit` | Unit for the result (e.g. m³). |
| `tolerance_percent` | Accepted difference before the result is flagged. |
| `policy_version_id` | Usage rules (§6) used by runs of this template. |

When staff pick an upstream point, the template suggests its downstream points from the hierarchy valid at that time; staff may add or remove any point. Templates are versioned: a change creates a new version, and runs record the version they used.

The three shapes Sage described are the same mechanism:

| Case | Upstream | Downstream | Output |
|---|---|---|---|
| School, warehouse or factory: utility vs bulk | utility supply point | our bulk point | difference between the utility's figure and our bulk meter |
| Same client: bulk vs zones | bulk point | zone points | water that reached the zones vs water that entered |
| Residential estate, any depth | any point (e.g. a zone) | the points it feeds (e.g. houses) | the same comparison at that level |
| Single household with only a domestic meter | none | the household point | usage only (no comparison) |

### 8.2 Runs: the result

**CV-P10:** a `reconciliation_run` for a template version and a period:

- Inputs: one row per measurement point with its usage figure, the readings or utility figures used (ids), boundary methods, coverage and flags.
- Totals: upstream total, downstream total, **difference** = upstream − downstream, **difference %** of upstream, tolerance check: `within_tolerance`, `exceeds_tolerance`, or `not_assessable` (when any input is `insufficient`, or partial beyond policy).
- Explanation: the flags that limit confidence (missing uplinks, interpolated boundaries, clock fallbacks, rollovers, replacements, prorated bills, suspect readings) listed per input.
- Status: `draft` (recomputable) → `final` (frozen, with who finalized it and when). A final run is immutable; recalculation creates a new run that supersedes it, with a reason. Released figures are never changed in place.

A negative difference (downstream more than upstream) is reported as such and flagged `downstream_exceeds_upstream`; it usually means a missing relationship, a meter fault or a unit error, and the system never adjusts it away.

## 9. Access (D-39)

Staff permissions, added to the Stage 1a permission set: `client.view`, `client.manage` (clients, sites, points, hierarchy), `installation.manage`, `utility_figure.enter`, `utility_figure.verify`, `reconciliation.run`, `reconciliation.finalize`. All tables are tenant evidence with the Stage 1a RLS pattern.

**CV-P11:** client accounts later get a membership scoped to one customer, adding a customer filter to the client-view policies. Nothing in this design assumes staff-only, so no restructuring is needed.

## 10. Invariants enforced by the database

| Invariant | Mechanism |
|---|---|
| A meter is installed at one measurement point at a time; a point holds one meter per channel at a time | Exclusion constraints on installation periods (v0.3.1). |
| Hierarchy has no cycles unless documented | Trigger with bounded recursive check (§4). |
| Client, site, point, installation, figure and run rows belong to one organization | Composite tenant keys and RLS. |
| Utility documents and final runs are immutable | Update guards (Stage 1a pattern). |
| A figure in a final run is verified by someone other than its author | Check at finalization (definer function). |
| Run inputs reference existing readings or figures | Composite foreign keys. |

## 11. Stage scope

**In:** clients, sites, measurement points, installations and attribution, hierarchy, utility documents and figures, usage calculation, meter summary, reconciliation templates and runs, the related permissions and audit.

**Not in:** billing (service accounts, agreements, tariffs), prepaid, estimates for missing periods (v0.3.1 `estimation_request`), DMA and network analysis, client-portal logins, alerts and notifications.

**CV-P12:** implementation order inside the stage: (1) clients, sites, points, installations; (2) meter summary; (3) hierarchy; (4) usage calculation; (5) utility figures; (6) reconciliation. Each step is a pull request with tests.

## 12. For your review

**Proposals:** CV-P1 to CV-P12 above.

**Questions:**

| ID | Question |
|---|---|
| CV-Q1 | Should suspect readings be included in usage and reconciliation (flagged), as proposed, or excluded by default? |
| CV-Q2 | May a utility billed volume be prorated to a reconciliation period, or must reconciliation periods match bill periods? |
| CV-Q3 | Meter summary signal: best gateway of the last uplink (proposed) or every gateway that heard it? |
| CV-Q4 | Default tolerance for "within tolerance" between utility and bulk, and between bulk and zones (e.g. 2 % and 5 %)? |
| CV-Q5 | Missing-uplink tolerance: is 26 h right for daily-reporting meters, and what for hourly ones? |
| CV-Q6 | Who may finalize a reconciliation: any user with the permission, or a second person (as for decoder approval)? |
