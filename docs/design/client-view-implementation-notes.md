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
