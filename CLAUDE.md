# CLAUDE.md

Working notes for Claude and contributors on this repository. Claude keeps this file up to date as decisions are made. Treat it as the source of truth for scope, principles and agreed decisions.

## What this is

A commercial, multi-tenant **Meter Data Management System (MDMS)** for smart water meters.

The operating company buys meters from manufacturers and deploys them. We are **not** the manufacturer: the MDMS must manage the full operational lifecycle of meters without assuming we can change firmware, radio hardware or manufacturer-controlled configuration.

The product must never feel designed around one supplier's meters.

## Status

- **Phase:** Stage 1a implementation (authorized 2026-12-19, D-46).
- **Approved:** Relational model v0.3.1 is logically approved (2026-12-18). This authorizes only the Stage 1a physical database specification. No SQL migrations, implementation or deployment.
- **Approved:** Decoding Definition Format Specification v1.0 including DF-P1 (2026-12-19, D-26): decoder frames live in the immutable version JSON, no decoder_frame tables in Stage 1a.
- **Approved:** Stage 1a Physical Database Specification v0.2 with all amendments (2026-12-19, D-27), and DF-A1 (D-28): decimals that need rounding are rejected, never rounded. This does not by itself authorize SQL migrations or implementation.
- **Decided 2026-12-19 (D-29..D-44):** Sage answered all open product questions: duplicates, late messages, serials, ownership, adapters, clock conventions per meter/model (no universal zone), time fallback order, decoder approval, staff-only users, utility figures, online = rolling 24 h, feeds hierarchy, client view as the stage right after 1a, and three distinct evidence levels.
- **Decided 2026-12-19 (D-48):** agreement with a network-server codec counts as **inferred**, per field; inferred fields feed register readings only after per-field product-owner approval. The example definitions therefore feed no register readings yet.
- **Approved 2026-12-19:** DF-A2 evidence levels (D-45); **Stage 1a implementation authorized (D-46)**, delivered through pull requests, no production deployment; client view and reconciliation logical design may be drafted (D-47).
- **Approved 2026-12-19 (D-49):** client view and reconciliation design v0.1 (CV-P1..P12); build authorized in CV-P12 order, one PR per step. CV-Q1..Q6 open, built as settings with proposed defaults.
- **Current work:** client view build. Steps 1 (clients, sites, measurement points, installations), 2 (meter summary, client overview), 3 (feeds hierarchy), 4 (usage calculation), 5 (utility figures) and 6 (reconciliation) built: the client view stage is complete in code. All merged (PRs 5 to 10). Manufacturer documentation still needed for DF-U1/U2/U4/U5.
- **Merged:** PR 1 (database), PR 3 (decoding engine and intake), PR 4 (client view design). Stage 1a code is complete on `main`.
- **Next (chosen 2026-12-19):** API and admin screens. Plan v0.1 merged (`docs/design/api-and-admin-ui-plan-v0.1.md`), questions answered (D-51..D-56: OIDC/Entra, no passwords; private S3 storage; English first; plain tokens-based UI; staff and decoder screens first). Building starts on Sage's go-ahead. The relational work has covered plan step 1 (domain model).
- **API stage:** A1 skeleton merged (PR 13); answers D-51..D-56 merged (PR 12). A2 sign-in merged (PR 14): Microsoft Entra by default with each customer organization trusting its own tenant (D-57; sign-in rules D-58..D-62). U1 front-end skeleton merged (PR 15). A3+U2 (meters, integrations, message explorer) merged (PR 16).
- **Operational workspace (2026-12-22):** patterns from the organization's existing system reviewed with Sage (guide kept in project files, not the repo: it names suppliers). Agreed: one application, three starting points (operations, technical, management). Plan v0.1 (`docs/design/operational-workspace-plan-v0.1.md`, OW-P1..P10, OW-Q1..Q6): four communication states with reporting profiles replacing D-41's 24 h rule, exceptions as stored records, unified search, meter page with history, gateway view. Build order W1..W6, then A4..A8. Plan merged (PR 17); W1 (layout and unified search) merged (PR 18). Client workspace and meter profile merged (PR 19; CW-P1..P3 proposed). W2 (communication states with reporting profiles, W2-P1) merged (PR 20); its 24 h expected / 72 h offline default was provisional (U-OW1) until Sage confirmed it (D-69, OW-Q1). W3 exceptions design approved (D-63..D-68: OW-Q2 and EX-Q1..Q4 answered as proposed); W3 built and merged (PR 22). W4 (meter page: exceptions tab, exceptions and client links in history) merged (PR 24). W5 (technical investigation: gateway view, reception history, gateway links, readings link to their message) merged (PR 25). W6 (starting points: home pages per perspective, default per role, W6-P1/P2; OW-Q5 answered as D-70) merged (PR 26). A4+U3 decoder workbench (A4-P1 per-field approval) merged (PR 27). A5 sites, layouts and installations on screen (A5-P1) merged (PR 28); it also covered the plan's A6. A7 utility bills and figures with private document storage (A7-P1, A7-P2) merged (PR 29). Reconciliation is deferred (F-06, 2026-12-22): A8 screens and the tariff and bill design wait until Sage has real utility bills and the tariff sheet; D-81 records what reconciliation must compare. Start it only when Sage asks. Sage approved all ten open proposals of this stage (CW-P1..P3, W2-P1, W6-P1/P2, A4-P1, A5-P1, A7-P1/P2) as D-71..D-80 (2026-12-22). OW-Q3, OW-Q6 open.
- **Navigation and map (2026-12-22):** menu by operational responsibility (D-82). N1 menu, breadcrumbs, account menu merged (PR 33). N2 coordinates on the installation record (D-83) merged (PR 34). N3 map of installed meters (D-84) merged (PR 35); the production base map provider is open (U-MAP). N4 gateway places and site boundaries as map layers merged (PR 36). Sage authorized building and merging this work without step approvals (2026-12-23). Sage then asked for the remaining sections (D-85, 2026-12-23): R1 Readings & Consumption merged (PR 37); R2 Field Operations merged (PR 38); R3 Inventory & Supplies merged (PR 39). Reports is not built and not listed.
- **History import (2026-12-22, PR 32):** Family A decoder 0.2.0 rebuilt from the manufacturer's packet definition workbook (2026-12-22, held in project files, not the repo): fields documented per field, checked against the sample histories; conflicts and proposals DF-P7..P9 in `docs/decoding/family-a-workbook-review.md`, awaiting review. Uplink history import agreed 2026-12-22 (`docs/design/history-import-plan-v0.1.md`, steps I1..I4): I1 (distil exported histories into network-server envelopes) and I2 (development setup: catalog, decoders approved and assigned, v3 and v4 integrations, 159 meters with registrations moving to v4 on 2026-10-19) built. I3 (import API, worker and command; migration 0024) and I4 (import screen under Integrations) built; the sample history imported into `mdms_dev` with the decoders as they are (Sage chose to go ahead without the Family A protocol 6 totalisers, DF-P8). The totalisers were approved on 2026-12-23 (D-86).
- **History uploads (2026-12-23):** Upload data under Metering Operations (D-87, `docs/design/history-uploads-v0.1.md`, HU-P1..P4 proposed): JSON history files fill in meters, messages, readings and gateways; migration 0030. Built on PR 32, whose commits it contains. Total volumes are register readings (D-86): example definitions 0.2.1 (Family A) and 0.1.1 (Family B).
- **Meter portal (2026-12-23):** Sage asked for a full page per meter like the existing system's. Built for staff, merged (PR 40; MP-P1..P3 and DF-A3 proposed). Left out: cost, credit, tokens, sales, forecast, valve commands, customer sign-in.
- **Clients (2026-12-23, D-90):** the section Customers & Accounts is now Clients; a client page shows its sites with the meters at each; sites and meters can be loaded from a Word or CSV list. Merged (PR 41; CL-P1..P3 proposed).
- **Meter numbers, reprocessing, speed (merged 2026-12-31, PRs 45 and 46):** a meter number written with letters in front is read as its digits (D-91); stored messages can be decoded again with the version assigned now (D-92, migration 0031); screens no longer read the whole message history to show a meter's state (D-93, migration 0032). The processing worker is split into one class per step, with no change in behaviour.

## Working rules

- Work one step at a time. Draft, wait for approval, then proceed. Do not jump ahead.
- Update this file whenever a decision is made or the plan changes.

## Plan

1. **Finalize the domain model (v1.1):** entities, relationships, business rules, lifecycle states, open decisions.
2. **Logical database model:** keys, cardinalities, uniqueness namespaces, effective dating, tenant isolation.
3. **Decoding definition format and ingestion contract:** proven against real sample payloads.
4. **Phase 1 implementation:** starts only after steps 1 to 3 are approved.

## Design documents

- `docs/database/relational-model.md`: logical relational model v0.3.1 (tables, diagrams, temporal uncertainty, tenant integrity, handover envelope, correlation, decoder selection, constraints vs business rules).
- `docs/database/decision-register.md`: approved, proposed, deferred and unresolved decisions. **Keep this current.**
- `docs/database/stage-1a-physical-spec-v0.2.md`: Stage 1a physical database specification v0.2 (approved 2026-12-19): PostgreSQL 18, verified tenant context, keys and constraints, partition compliance, immutability, traceability to v0.1.
- `docs/database/stage-1a-physical-spec.md`: v0.1, superseded.
- `docs/database/stage-1a-physical-spec-v0.2-amendments.md`: v0.2 amendment register from Sage's review: finding, section, assessment, correction, impact, status.
- `docs/database/validation-scenarios.md`: scenarios A to E walked through the model.
- `docs/database/implementation-stages.md`: stages 1a to 1d, Stage 1a acceptance criteria and dependencies.
- `docs/analysis/sample-payloads-2026-12-18.md`: findings from three real device histories (sample files live in project files, not the repo).
- `docs/design/client-view-reconciliation-v0.1.md`: client view and reconciliation logical design v0.1 (approved, D-49): clients, sites, measurement points, feeds hierarchy, utility figures, usage calculation, meter summary, reconciliation templates and runs. Proposals CV-P1..P12, questions CV-Q1..Q6.
- `docs/design/api-and-admin-ui-plan-v0.1.md`: API and admin screens plan v0.1 (merged; answers D-51..D-56 in §10): architecture, sign-in, API areas, screens, build order, questions UI-Q1..Q6.
- `docs/design/operational-workspace-plan-v0.1.md`: operational workspace plan v0.1 (merged, PR 17): perspectives, layout, search, communication states, meter health, exceptions, meter page, gateway view, revised build order W1..W6.
- `docs/design/exceptions-design-v0.1.md`: exceptions database design v0.1 for W3 (approved 2026-12-22, D-63..D-68): tables, lifecycle, detection, types, enforced invariants; proposed answer to OW-Q2 (EX-P1, EX-P2), questions EX-Q1..Q4.
- `docs/design/history-import-plan-v0.1.md`: uplink history import plan v0.1 (agreed 2026-12-22): distil, development setup, import API and worker, import screen (I1..I4); the v3-to-v4 network-server change found in the histories.
- `docs/design/history-uploads-v0.1.md`: the upload section: what a file fills in, rules, limits, proposals HU-P1..P4.
- `docs/requirements/operational-requirements-2026-12-19.md`: Sage's operational requirements (users, clients, meter summary, reconciliation), glossary, fit-gap against v0.3.1, open questions.
- `docs/decoding/family-a-workbook-review.md`: Family A decoder 0.2.0 from the manufacturer workbook: coverage, data checks, workbook/data conflicts W1..W8, proposals DF-P7..P9, questions for the manufacturer.
- `docs/decoding/decoding-definition-format-v1.0.md`: decoding definition format spec v1.0 (approved 2026-12-19), amended by DF-A1 and DF-A2 (§14, evidence basis), with JSON Schemas (`schema/`), two example supplier definitions (`examples/`), worked decoded outputs (`examples/worked/`) and test vectors (`test-vectors/`). Examples use anonymized "Family A/B" names.

## Code layout and commands

- `db/migrations/NNNN_*.sql`: ordered SQL migrations (append-only once merged). Apply with `python -m mdms.db.migrate <dsn>`.
- `tests/db/`: database tests (tenant isolation, registration, ingest, decoder lifecycle, observations). They need PostgreSQL 18: `MDMS_TEST_ADMIN_DSN=postgresql://postgres:dev@127.0.0.1:55432/postgres pytest -q`.
- `docs/database/stage-1a-implementation-notes.md`: where the implementation is stricter than or refines the approved spec.
- `mdms/decoding/`: the generic decoding engine (no supplier code): validation, field operations, selection, decoded output, timestamp normalization, test-vector runs. Notes: `docs/decoding/engine-implementation-notes.md`. Packaged schemas in `mdms/decoding/schema/` must stay identical to `docs/decoding/schema/` (a test checks).
- `tests/decoding/`: engine tests, no database needed: `pytest -q tests/decoding`. Set `MDMS_SAMPLE_DIR` to a folder with the real sample histories to also decode every sample record locally.
- `mdms/intake/`: network-server adapters (`adapters.py`, one class per format on `NetworkServerAdapter`: ChirpStack v3, v4; a new format is a new class) and the processing worker (resolution, duplicate correlation, decoding, observations). The worker is one class per step, each in its own file: `MeterResolver` (`meter_resolver.py`), `DuplicateCorrelator` (`duplicate_correlator.py`), `MessageDecoder` (`message_decoder.py`), `ObservationRecorder` (`observation_recorder.py`), run in order by `MessageProcessor` (`processing.py`); what they share is in `message.py`. Reprocessing uses the same classes. Notes: `docs/database/stage-1a-intake-notes.md`. Tests in `tests/db/test_intake.py`.
- `mdms/intake/distill.py`: I1, exported uplink histories (MongoDB Extended JSON) to JSON Lines envelopes per device and ChirpStack version, removing only what the version does not define (`python -m mdms.intake.distill SOURCE OUTPUT`; output stays out of the repo). Tests in `tests/intake/test_distill.py` (synthetic).
- `db/migrations/0010_clients.sql`: schema `client` (client view step 1): customers (client type is a label), sites, customer_site periods, measurement points, positions, meter installations with uncertainty bounds and database-enforced no-overlap and custody. Notes: `docs/design/client-view-implementation-notes.md`. Tests in `tests/db/test_clients.py`.
- `db/migrations/0011_meter_summary.sql`: organization time zone (validated, `tenancy.set_time_zone`), client-view policies with CV-Q defaults (`client.policy_parameters`), views `client.meter_last_uplink`, `client.meter_summary`, `client.client_overview`. Tests in `tests/db/test_meter_summary.py`. The shared constructed decoder fixture lives in `tests/db/conftest.py`.
- `db/migrations/0012_hierarchy.sql`: feeds hierarchy `client.point_relationship` (effective-dated, database-enforced no cycles unless documented), `client.downstream_points`. Tests in `tests/db/test_hierarchy.py`.
- `mdms/client/usage.py` and `db/migrations/0013_units.sql`: `UsageCalculator` (many points and periods at once, reading what they need once; `usage()` for a single one), usage for a measurement point over a period (exact fractions, segments per installation, nearest/interpolated/open boundaries, rollover, exact unit factors, coverage and status), and the meter summary with usage today and month to date. Tests in `tests/db/test_usage.py` and `tests/decoding/test_usage_rules.py`.
- `db/migrations/0014_utility_figures.sql` and `mdms/client/utility.py`: utility documents, figures (author from session, second-person verification, corrections supersede), OCR suggestions kept apart, and usage from figures. Tests in `tests/db/test_utility_figures.py`.
- `db/migrations/0015_reconciliation.sql` and `mdms/client/reconciliation.py`: versioned reconciliation templates, runs with stored inputs and evidence, exact totals, tolerance assessment, finalize rules (CV-P4, CV-Q6) and supersession. Tests in `tests/db/test_reconciliation.py`.
- `mdms/api/`: the HTTP API (FastAPI), thin over the database: per-request verified session as `mdms_app`, database refusal codes passed to clients, refuses privileged login roles. Run `uvicorn mdms.api.app:create_app --factory` with `MDMS_DATABASE_URL`. Notes: `docs/design/api-implementation-notes.md`. Tests in `tests/api/` (need PostgreSQL 18 like `tests/db/`).
- `mdms/api/auth.py`, `oidc.py`, `users.py` and `db/migrations/0016_auth.sql`: sign-in (OIDC code flow with PKCE; Entra multi-tenant by default, organizations trust their own tenants in `tenancy.organization_identity_provider`; invited users bound on first sign-in), organization choice, sign-out, CSRF double submit, dev login behind `MDMS_DEV_LOGIN`, users and roles API through audited `user.manage` functions. Tests in `tests/api/test_auth.py` with a stand-in provider.
- `mdms/api/registry.py`, `messages.py` and `db/migrations/0017_integrations.sql`: catalog reads, meters (list, detail, register), integrations and device registrations (`integration.manage`, audited, no secrets in config), message explorer with the full evidence chain. Tests in `tests/api/test_registry.py`.
- `db/migrations/0031_reprocessing.sql`, `mdms/intake/reprocess.py`: D-92 reprocessing, stored messages decoded again with the version assigned now (`python -m mdms.intake.reprocess --user PROVIDER:SUBJECT [--meter-model ID]`; resumable, audited, needs `decoder.assign`). Tests in `tests/db/test_reprocess.py`.
- `db/migrations/0032_status_view_performance.sql`, `0033_last_uplink_by_meter.sql`, `mdms/db/statistics.py`: D-93 meter status views worked out per meter (`client.last_uplink`; since 0033 only for the meter asked for), indexes for the latest message and reading; `python -m mdms.db.statistics DSN` refreshes statistics on partitioned tables (run after large imports, uploads or reprocessing). Tests in `tests/db/test_meter_summary.py`.
- `mdms/client/latest.py`: `LatestValues`, the latest reading per register and latest measurement per type of a set of meters (client page, meter overview); finds the latest row before looking up its message. Tests in `tests/db/test_meter_summary.py`.
- `mdms/meter_numbers.py`: D-91, a meter number written with letters in front of it means the meter numbered by its digits; used by the site list reader and save, search and the development setup. Tests in `tests/decoding/test_meter_numbers.py`.
- `scripts/dev_history_setup.py`: I2, development only: platform catalog, decoders from the example definitions (tested, approved by a second dev user, assigned), one integration per envelope format and the meters of a distilled history with their registrations. Tests in `tests/intake/test_dev_history_setup.py`.
- `db/migrations/0024_history_import.sql`, `mdms/intake/imports.py`, `mdms/api/imports.py`: I3 uplink history import: files of envelopes registered with an integration, kept privately, one import record per line, recorded through `ingest.record_delivery` and processed by the worker (accepted, duplicate or rejected with a reason; resumable). Command `python -m mdms.intake.imports`; API `/api/imports`; screen `frontend/src/screens/Imports.tsx` at `/integrations/imports` (I4). Tests in `tests/db/test_history_import.py`, `tests/api/test_imports.py` and `frontend/src/test/imports.test.tsx`.
- `db/migrations/0030_history_uploads.sql`, `mdms/intake/uploads.py`, `mdms/api/uploads.py`, `frontend/src/screens/Uploads.tsx`: upload section (`/api/uploads`, `/uploads`): stores files, asks the model per kind of device, finds or registers meters, processes messages, fills empty gateway places; `POST /api/catalog/meter-models`. Development catalog without sample files: `python scripts/dev_history_setup.py --catalog-only`. Tests in `tests/db/test_history_uploads.py`, `tests/api/test_uploads.py` and `frontend/src/test/uploads.test.tsx`.
- `frontend/`: admin UI (Vite, React, TypeScript): design tokens, English message catalog, client generated from the OpenAPI document (`npm run api:types`), sign-in, organization choice, shell, users, sign-in settings, meters, integrations, messages with byte-level decoding evidence. `npm run dev` (proxies `/api` to :8000), `npm test`, `npm run build`. Local data: `scripts/dev_seed.py`. Notes in `docs/design/api-implementation-notes.md` (U1).
- `mdms/api/search.py`, `frontend/src/components/workspace.tsx`, `frontend/src/screens/Search.tsx`: W1 unified search (typed results, `GET /api/search`) and list beside detail with list state in the address. Tests in `tests/api/test_search.py` and `frontend/src/test/workspace.test.tsx`.
- `mdms/api/clients.py`, `mdms/api/meter_profile.py`, `db/migrations/0018_client_workspace.sql`, `frontend/src/screens/Clients.tsx`, `MeterProfile.tsx`, `components/UsageChart.tsx`: client categories, clients with installed meters, meter profile (overview with daily usage, history, messages, network, details). Tests in `tests/api/test_clients.py` and `frontend/src/test/clients.test.tsx`.
- `db/migrations/0019_communication_states.sql`, `mdms/api/communication.py`, `frontend/src/components/CommState.tsx`, `frontend/src/screens/ReportingProfiles.tsx`: W2 reporting profiles and assignments, four communication states with evidence, state filter, settings. Tests in `tests/db/test_communication_states.py`, `tests/api/test_communication.py`, `frontend/src/test/communication.test.tsx`.
- `db/migrations/0020_exceptions.sql`, `mdms/exceptions/detect.py`, `mdms/api/exceptions.py`, `frontend/src/screens/Exceptions.tsx`: W3 exceptions: types and per-organization settings, exceptions with history and occurrences, ten detectors (`ops.detect`, run by `python -m mdms.exceptions.detect` as `mdms_detector`, or `POST /api/exceptions/detect`), acknowledge/resolve/dismiss, worklist and settings screens. Tests in `tests/db/test_exceptions.py`, `tests/api/test_exceptions.py`, `frontend/src/test/exceptions.test.tsx`.
- `mdms/api/gateways.py`, `frontend/src/screens/Gateways.tsx`, `frontend/src/components/DailyLine.tsx`: W5 gateway view (`GET /api/gateways`, `/api/gateways/{ref}`), meter reception history, gateways in search. Tests in `tests/api/test_gateways.py` and `frontend/src/test/gateways.test.tsx`.
- `db/migrations/0022_perspectives.sql`, `mdms/api/home.py`, `frontend/src/screens/Home.tsx`: W6 starting points (`GET /api/home?perspective=`, role defaults `tenancy.role_perspective` via `tenancy.set_role_perspective`). Tests in `tests/api/test_home.py` and `frontend/src/test/home.test.tsx`.
- `db/migrations/0023_decoder_workbench.sql`, `mdms/api/decoders.py`, `frontend/src/screens/Decoders.tsx`: A4 decoder workbench (definitions, versions, try, test runs, lifecycle, per-field approval of inferred register outputs, assignments). Tests in `tests/api/test_decoders.py` and `frontend/src/test/decoders.test.tsx`.
- `mdms/api/layouts.py`, `frontend/src/screens/SiteLayout.tsx`: A5 sites, measurement points, feeds tree at a chosen time, install, remove and correct meters (database refusals passed on in plain words). Tests in `tests/api/test_layouts.py` and `frontend/src/test/sitelayout.test.tsx`.
- `mdms/storage.py`, `mdms/api/utility.py`, `frontend/src/screens/UtilityFigures.tsx`: A7 documents in private storage (`MDMS_STORAGE=file:///dir` or `s3://bucket/prefix`, SigV4 signing without an SDK), bill upload checked by content, figures with second-person check and corrections, usage from figures. Tests in `tests/api/test_utility.py`, `tests/decoding/test_storage.py`, `frontend/src/test/figures.test.tsx`.
- `frontend/src/nav.ts`, `frontend/src/screens/Shell.tsx`: N1 the menu definition (groups, sections, tabs, permissions) and shell. A new screen is added in `nav.ts`. Tests in `frontend/src/test/app.test.tsx`.
- `db/migrations/0025_installation_locations.sql`, `mdms/api/layouts.py` (`Location`), `frontend/src/components/Location.tsx`: N2 coordinates per installation, append-only with reasons, carried over by corrections. Tests in `tests/api/test_layouts.py`.
- `mdms/api/geo.py`, `frontend/src/screens/MapScreen.tsx`, `frontend/src/components/MeterMap.tsx`: N3 map of installed meters (filters, grouping, meters without coordinates; base map from `MDMS_MAP_TILE_URL`). Tests in `tests/api/test_map.py` and `frontend/src/test/map.test.tsx`.
- `db/migrations/0026_gateway_places_site_boundaries.sql`, `frontend/src/components/GatewayPlace.tsx`, `MapCards.tsx`: N4 gateway names and places (append-only with reasons, `POST /api/gateways/{ref}/place`), site boundaries (`PATCH /api/sites/{id}`), and both as map layers (`GET /api/map/infrastructure`). Tests in `tests/api/test_gateways.py`, `tests/api/test_map.py`, `frontend/src/test/map.test.tsx`.
- `mdms/api/consumption.py`, `frontend/src/screens/Consumption.tsx`: R1 consumption per measurement point over a period with the period before, how it was worked out, and the readings list (`GET /api/consumption`, `/api/consumption/{point}`, `/api/readings`). Tests in `tests/api/test_consumption.py` and `frontend/src/test/consumption.test.tsx`.
- `db/migrations/0027_field_jobs.sql`, `mdms/api/fieldwork.py`, `frontend/src/screens/FieldJobs.tsx`: R2 field jobs (`/api/field-jobs`): open, change, start, finish or cancel with an outcome, notes, history. Needs `installation.manage`; never changes an installation. Tests in `tests/api/test_fieldwork.py` and `frontend/src/test/fieldjobs.test.tsx`.
- `db/migrations/0028_stock.sql`, `mdms/api/stock.py`, `frontend/src/screens/Stock.tsx`: R3 places, meter movements (put in a place, retired; installed always comes from the installation record, view `ops.meter_stock`), supplies counted per place that never go below zero (`/api/stock/...`). Movements are append-only. Needs `meter.register`. Tests in `tests/api/test_stock.py` and `frontend/src/test/stock.test.tsx`.
- `mdms/client/site_list.py` (reads a list, no database), `mdms/api/site_list.py`, `frontend/src/screens/SiteList.tsx`: load a client's sites and meters from a list (`POST /api/clients/{id}/site-list/read` proposes, `POST /api/clients/{id}/site-list` saves). Needs `client.manage`, `meter.register` and `installation.manage`. Tests in `tests/decoding/test_site_list.py`, `tests/api/test_site_list.py`, `frontend/src/test/sitelist.test.tsx`.
- `db/migrations/0029_meter_files.sql`, `mdms/api/meter_portal.py`, `mdms/client/hourly.py`, `frontend/src/screens/MeterPortal.tsx`, `MeterActions.tsx`, `components/HourGrid.tsx`: meter portal: usage per hour, trends, event log, move in one step, photos and files, CSV export. Tests in `tests/api/test_meter_portal.py`, `tests/decoding/test_hourly_rules.py`, `frontend/src/test/meterportal.test.tsx`.
- Never commit the real sample payload files (gateway names and locations) or clients' own lists; tests use synthetic data.

## Core principles

| Principle | Meaning |
|---|---|
| Vendor independence | No manufacturer-specific logic in the codebase |
| Multi-tenancy | Organizations have logically isolated data |
| Protocol independence | LoRaWAN, NB-IoT, cellular etc. use common interfaces |
| Raw data preservation | Original payloads and metadata are always retained |
| Historical integrity | Readings and installation records are never overwritten |
| Modular architecture | Modular monolith first, with clear module boundaries |
| Auditability | Important changes and remote commands are traceable |
| Security | Tenant-scoped permissions |
| Extensibility | New manufacturers are supported without redesigning the core |

**Rule (Sage, 2026-12-19):** the MDMS is not designed around any one client type either. Clients may be schools, industrial sites, warehouses, residential estates or anything else; client type is data, and metering layouts (utility → bulk → zones → houses) can have any depth.

**Rule (Sage, 2026-12-19, D-44):** manufacturer-documented, inferred-from-packets and experimentally verified knowledge are distinct evidence levels and never interchangeable. Never invent manufacturer definitions.

**Rule:** the MDMS never uses a manufacturer's payload format as its internal data model. Everything is translated into a common representation.

## Decision: configurable decoding engine (agreed 2026-12-18)

- Decoding instructions are **data, not code**. Nothing supplier-specific is hardcoded.
- Manufacturers, meter models, protocol versions and **fPort-specific decoding definitions** are registered through the administration interface. For example, supplier A defines fPort 1, 2 and 3 its own way, and supplier B has its own definitions.
- One generic engine interprets these definitions against incoming raw payload bytes and produces normalized measurements.
- Every result preserves the original hex payload, byte offsets and decoding evidence.
- Definitions are version-controlled, testable against sample payloads, and reusable for historical reprocessing (Raw Message 1:N Decoded Message, each decoded result names its decoder version).
- **Decoding and analytics are separate.** The decoder decides what the payload contains. Other modules decide what the values mean operationally.

## Domain model baseline (v1.0, to be finalized in step 1)

Core relationship paths:

- Organization → Site → Service Point → Meter Position → Meter Installation → Meter
- Organization → Customer → Service Agreement → Service Point
- Customer → Service Account → Service Agreement
- Manufacturer → Meter Model (capabilities) → Meter
- Meter → Device Identity → Integration Registration
- Integration → Raw Message → Decoded Message → Readings / Measurements / Events
- Service Account → Prepaid Account → Credit Transactions
- Meter → Command Request → Command Attempts

Key rules:

- A meter's internal ID is never its DevEUI. Device identities (DevEUI, IMEI, ICCID, ...) are modelled separately and effective-dated.
- Installations, service agreements, and zone/DMA memberships are effective-dated. A meter cannot have overlapping installations.
- A meter replacement creates a new installation. Service point history continues.
- The physical lifecycle (Inventory → Assigned → Installed → Active → Removed → Inventory/Retired) is separate from the communication condition.
- Meter timestamps and ingestion timestamps are stored separately.
- Suspicious or invalid readings are kept with their validation results, never dropped.
- Prepaid transactions are an immutable ledger. Corrections are new entries.
- A command accepted by an integration does not prove the meter executed it.

## Decisions: relational model review (agreed 2026-12-18)

- Shared platform catalog for manufacturers, models and decoder definitions, with optional organization-specific entries.
- Device identity uniqueness depends on identity type and namespace, not platform-wide. Messages are resolved within their integration context.
- The meter is the source identity of a reading. Installation attribution is recorded separately with basis and confidence.
- Start with plain PostgreSQL. Choose partitioning or TimescaleDB later from real volume and query needs.
- Meter ownership and tenant custody are effective-dated, so transfers keep history.
- Published decoder versions are immutable. Decoder selection is deterministic, and ambiguous active mappings are blocked.
- Physical meter positions are separate from the hydraulic network model.
- Design scope is comprehensive. Implementation is staged.
- v0.3 instructions (approved): meters and communication devices separate; measurement points independent of service points; source/control/attribution/access distinct; repeat classifications separated; late messages never attributed to a newly assigned meter; monthly releases immutable with policies versioned. Full list in the decision register.

## Decisions: v0.3.1 corrections (approved brief, 2026-12-18)

- Uncertain installation/removal times use earliest/latest bounds; readings inside uncertainty never get definitive attribution; reported dates are kept as reported.
- Composite tenant FKs kept; asset registry facts separate from tenant evidence; custody (past or present) is not access permission; cross-tenant evidence moves only explicitly, with source provenance.
- Handover uses an immutable, verifiable envelope; closed registrations and historical links are never rewritten; unresolvable messages stay unresolved.
- Delivery identity, transmission correlation and repeated measurement are separate; correlations are confirmed/probable/uncertain/rejected with evidence; no universal dedup rule.
- Observations and estimates are separate; no artificial observation for an estimate; `received_at` only for received evidence.
- Decoder selection considers meter model, comm model, protocol/version, selector, firmware and tenant override; equal-specificity conflicts are ambiguous.
- Stage 1a registers assets without procurement or stock.
- A proposal in the design is not a business rule until approved. See the decision register.

## Proposed stack (not final)

Python + FastAPI, PostgreSQL (TimescaleDB if appropriate), Redis + Celery, MQTT (e.g. EMQX), React + TypeScript, OIDC auth, S3-compatible storage, Docker, OpenAPI. No Kubernetes or microservices at the start.

## Phase 1 completion criterion

We can purchase a meter, register it, assign it to a site, receive its readings, decode them, and view its history without losing the underlying evidence. Prepaid, billing integrations, advanced analytics and remote commands come later.
