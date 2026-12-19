# Client view implementation notes

Where the build refines the approved design (D-49). Step numbers follow CV-P12.

## Step 1: clients, sites, measurement points, installations (`0010_clients.sql`)

1. **Client type is a label.** `client.customer.customer_type` is a lower-case slug chosen per organization (school, industrial, residential_estate, ...). No code branches on it.
2. **One client per site at a time.** `client.customer_site` is effective-dated with `UNIQUE (site_id, valid_during WITHOUT OVERLAPS)`. Moving a site closes the old period (once) and opens a new one; history is kept.
3. **Measurement point purpose is a label** (utility_supply, bulk_supply, zone, unit, ...). `is_third_party` marks meters the organization reads but does not own, such as the utility's supply meter (CV-P3).
4. **Installations carry uncertainty bounds** (relational model v0.3.1): `installed_earliest/latest`, `removed_earliest/latest`, reported text kept as reported. The possible span `[installed_earliest, removed_latest)` is a stored column `occupancy`; an open installation has an unbounded upper end (never `infinity`).
5. **No overlap is enforced on the possible span**, per meter and per position, by exclusion constraints on current rows. This is stricter than P-16 (which proposes the definite span): two installations whose uncertainty windows touch are rejected rather than both admitted. If a real case needs overlapping uncertainty, it comes back as a decision.
6. **Custody is checked by the database.** A deferred constraint trigger (definer) rejects an installation unless the organization's custody periods for the meter, together, cover its possible span. So another tenant's meter, or a meter installed before it was received, can never be installed.
7. **Rows are immutable except removal and supersession.** Removal is set once. A correction is a new row (`corrects_id`) that supersedes the old one (`superseded_by`), done atomically by `client.correct_installation(old, changes)`. `superseded_by` may only point at the row that corrects this one, and each row is corrected at most once.
8. **Permissions.** New permissions `client.view`, `client.manage` (clients, sites, points, positions) and `installation.manage` (installations). RLS uses the verified session as in Stage 1a. Deletes are not granted.
9. **`client.meter_assignment` view** answers which client a meter belonged to: definite span `[installed_latest, removed_earliest)` and possible span, joined to the site's client periods. Readings inside the uncertainty never get definite attribution (v0.3.1).

## Step 2: meter summary and client overview (`0011_meter_summary.sql`)

1. **Organization time zone (CV-P7)** reuses the existing `tenancy.organization.default_time_zone`. A trigger rejects names that are not IANA zones. It changes only through `tenancy.set_time_zone(zone)`, which needs the new `organization.manage` permission and writes an audit entry. It is never used for meter clocks (D-35).
2. **Client-view settings use the existing versioned policies** (`catalog.policy`, new types `meter_summary`, `usage`, `reconciliation`). Platform defaults are the CV-Q1..Q6 proposed defaults, each marked `pending` with its question. An organization's own active version overrides individual keys. `client.policy_parameters(type, at)` returns the values in force.
3. **Last uplink** (`client.meter_last_uplink`): the latest currently resolved message per meter, timed by its earliest gateway time, else its received time. Network time is not used here, as the design says. Best reception = highest SNR, then RSSI, then gateway name (stable tie-break), plus the number of gateways that heard it.
4. **Online** = last uplink within a rolling 24 h (D-41, fixed by decision, so not a setting). `offline_since` is the last uplink time when offline, empty if the meter never reported.
5. **Meter summary** (`client.meter_summary`) lists meters whose possible installation span contains now, at a site the client owns now, with `installation_uncertain` when now is inside installation or removal uncertainty. Status flags: clock check failed and suspect quality (both from the latest reading by received time), alarms raised and not yet cleared (latest raised/cleared state per event type), and `last_uplink_not_decoded` (a normal payload with no current decoding, e.g. no decoder assigned).
6. **Usage today and month to date** are not in the summary yet: they come with the usage calculation (step 4), so the summary never shows a usage figure computed by a different rule.
7. **Client overview** (`client.client_overview`): sites, measurement points, meters installed, online, offline and with alarms, per client now. Last reconciliation and open data-quality issues come with step 6.
8. All views are `security_invoker`, so tenant isolation is the underlying tables' row-level security (CV-P8: views first, projection only when volume needs it).

## Step 3: feeds hierarchy (`0012_hierarchy.sql`)

1. **One generic relationship** (`client.point_relationship`, CV-P2): upstream point, downstream point, effective period, flow direction (`forward`, `bidirectional`), relationship (`supplies`, `partial`), basis label with reference, who documented it, and an optional `cycle_exception_ref`.
2. **Any depth, across sites and clients, never across tenants:** composite tenant keys; a utility supply point may feed several clients' bulk meters.
3. **No self-links and no overlapping duplicates** of the same pair (check and `WITHOUT OVERLAPS`).
4. **No cycles at any instant.** A trigger walks downstream from the new edge's downstream point, carrying the intersection of periods along each path; reaching the upstream point while that intersection still overlaps the new edge's period is a loop. Edges whose periods never coexist do not form a loop. A loop is accepted only if every edge in it, the new one included, carries a `cycle_exception_ref`. The walk is bounded at 256 levels and serialised per organization with an advisory lock, so two concurrent inserts can't together create a loop.
5. **Layout changes** close the period (once) and add a new row; no other column changes. Closing only shrinks a period, so the cycle check runs on insert only.
6. **`client.downstream_points(point, at)`** returns everything below a point at an instant with depth, relationship and path; it terminates on documented loops. Reconciliation (step 6) uses it to pick levels.
7. Path enumeration is fine for tree-like water layouts. If very dense meshes appear, the check can move to a reachability walk without paths.

## Step 4: usage calculation (`mdms/client/usage.py`, `0013_units.sql`)

1. **Computed on demand in Python** with exact `Fraction` arithmetic, as the application role, so row-level security scopes it. Nothing is stored (§6: usage is computed, never an editable value).
2. **Segments per installation**; a replacement splits the period and two meters' readings are never subtracted from each other. Only readings in the definite span are used; rejected readings never; suspect readings per policy (CV-Q1 default: included and flagged).
3. **Which register:** the meter's register whose model register has `flow_direction = 'forward'`. No register, or more than one forward register, gives `register_ambiguous` and the segment is excluded. Reverse and net registers are not used yet.
4. **Boundaries (CV-P5):** nearest reading within `boundary_tolerance` (2 h), else linear interpolation, else `open` (lower bound). Readings up to 40 days outside the segment, within the installation, are searched for interpolation.
5. **Rollover:** a decrease counts as a rollover only if the register has a `rollover_value` and the implied consumption is under half of it. Any other decrease gives `register_decreased` and excludes the segment.
6. **No rounding, ever:** a result that is not a finite decimal of at most nine places (possible only after interpolation, e.g. a third of the way between readings) is returned as an exact fraction (`value_fraction`) with no decimal value and the flag `inexact_decimal`. **To confirm with the product owner:** the design says interpolation is exact, but does not say how to show a value that has no finite decimal.
7. **Units:** `catalog.unit_conversion` holds exact factors only (SI, US gallon, cubic foot), one direction per row; a missing direction (e.g. litres to US gallons, whose factor has no finite decimal) is refused (`unit_not_convertible`). Factors are plain `numeric` because some exact factors need more than nine places.
8. **Coverage and status (§6.3):** coverage is the share of the period between consecutive readings no further apart than `missing_uplink_tolerance` (CV-Q5 default 26 h). `minimum_coverage` defaults to 0.9 when the policy doesn't set it; **this default is mine, not from the design**. Status: `insufficient` (no value), `partial` (open boundary, coverage below policy, an excluded segment, or part of the period with no installation), `complete_with_flags`, `complete`.
9. **Meter summary with usage:** `meter_summary_with_usage(conn, customer_id)` adds usage today and month to date to each summary row, with calendar boundaries in the organization's time zone (D-41).

## Step 5: utility figures (`0014_utility_figures.sql`, `mdms/client/utility.py`)

1. **Documents:** `client.utility_document` keeps the storage key, SHA-256, size, media type, kind (bill, photo, other), utility party and bill reference. Immutable; the same file can't be registered twice in an organization. Object storage itself is not built yet: the bytes are expected under `storage_key`.
2. **Figures:** `client.utility_figure` with kind `billed_reading`, `billed_volume` or `manual_reading`, value and unit as printed, reading time or bill period, source and document. Billed figures must come from a bill; bills and photos must reference their document; volumes need a closed period, readings a time.
3. **Who entered it comes from the verified session**, never from the caller. Status moves only `entered → verified` (needs `utility_figure.verify`, and the verifier must be someone else: CV-P4 enforced at verification already, which is stricter than at finalization) and `→ superseded` (only by the row that corrects it). Values are not updatable columns at all.
4. **Corrections** go through `client.correct_utility_figure(old, changes, reason)`: a new `entered` figure (verified again) that supersedes the old one. A correction row that doesn't supersede what it names is refused at commit.
5. **OCR suggestions** (`client.utility_figure_suggestion`) are stored separately and never read by any calculation; a figure records the suggestion it came from.
6. **Usage from figures** (`utility_usage`): billed volumes first, prorated exactly by time across boundaries when `allow_proration` (CV-Q2 default: yes), else left out as `period_mismatch`; otherwise the readings nearest each boundary are subtracted and the actual dates reported (`period_differs` beyond the boundary tolerance). Unverified figures are used and flagged; finalized reconciliations (step 6) will require verification.

## Step 6: reconciliation (`0015_reconciliation.sql`, `mdms/client/reconciliation.py`)

1. **Templates** per client, **versioned**: a version (immutable) holds the unit, an optional tolerance and the upstream and downstream points; a point is on one side only. Changing a template is a new version; runs name the version. `suggest_downstream` offers the points directly fed by an upstream point in the hierarchy; staff may add or remove any.
2. **One mechanism for every shape:** utility vs bulk, bulk vs zones, any level of an estate, or a single point with no upstream (`usage_only`).
3. **Inputs:** a point with an installation in the period uses our meters' usage (step 4); otherwise its utility figures (step 5); otherwise `no_source`. Every input is stored with its full usage evidence; utility figures used are referenced by foreign key.
4. **Totals are exact.** Values with no finite decimal (often the percentage) are stored as `n/d` text, never rounded. Difference = upstream − downstream; a negative difference is flagged `downstream_exceeds_upstream` and never adjusted.
5. **Tolerance:** the version's own, else the policy default: `utility_vs_bulk` when an upstream point is third-party (the utility's meter), else `bulk_vs_zones` (CV-Q4 defaults 2 % and 5 %). Assessment: `within_tolerance`, `exceeds_tolerance`, `not_assessable` (any input partial or insufficient, no tolerance, or zero upstream with non-zero downstream), `usage_only`.
6. **Runs** are created as drafts by the session user (author from the session), inputs can be added only to your own draft, and results never change. `draft → final` needs `reconciliation.finalize`, refuses `not_assessable` runs and runs using any utility figure not verified by a second person (CV-P4), and, when the policy says `second_person` (CV-Q6; default: any permitted user), refuses the person who computed it. A final run is only ever superseded by a new run that names it, with a reason. The policy parameters in force are frozen into the run.
7. Readings used by meter inputs are recorded inside the stored usage evidence (segments, boundary methods, counts), not as foreign keys to the partitioned reading table; utility figures are foreign keys.
