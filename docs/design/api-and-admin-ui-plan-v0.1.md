# API and Admin Screens: Plan v0.1

Status: **v0.1 merged 2026-12-19; questions UI-Q1..Q6 answered by the product owner the same day (D-51..D-56, §10)**. Building starts on the product owner's go-ahead. Chosen by the product owner on 2026-12-19 as the next stage ("API and admin screens"). Proposals are numbered UI-P1.., questions UI-Q1...

## 1. Purpose

Everything built so far (Stage 1a and the client view stage) is reachable only from code and SQL. This stage gives staff a way to use it: an HTTP API and admin screens for registering meters, managing decoder definitions, watching messages arrive with their evidence, setting up clients and their metering layouts, entering utility figures and running reconciliations.

**Done when:** a staff user can sign in, register a meter, attach a decoder definition, see an uplink arrive and decode with its evidence, install the meter at a client's measurement point, see it in the client's meter summary, and run, check and finalize a reconciliation, all from the screens.

## 2. Principles

| Principle | Meaning here |
|---|---|
| The database stays the guard | The API is thin. Tenant isolation, permissions, immutability and the invariants stay in PostgreSQL (RLS, constraints, triggers, definer functions). The API never re-implements a rule the database enforces, and never connects as a role that bypasses RLS. |
| One request, one verified session | Each request runs in one transaction as `mdms_app` with the caller's session token (`app.session_token`), exactly as the tests do. |
| Data-driven, never supplier- or client-specific | No screen or endpoint branches on a manufacturer, model, fPort or client type. Decoder definitions are edited as data (JSON documents validated against the approved schemas). |
| Evidence is always one click away | Any number on a screen links to how it was obtained: raw payload hex, decoded fields with byte offsets, timestamp normalization, usage segments, figures used. |
| No rounding in the UI either | Values are shown as the exact text the API returns; values kept as fractions (D-50) show the fraction with an approximate decimal clearly labelled for display. |
| Proposals are not rules | Screens expose the CV-Q settings as editable organization policies rather than baking in the defaults. |

## 3. Architecture (UI-P1)

- **API:** Python, FastAPI, under `mdms/api/`, one module per area (auth, catalog, registry, intake, client, reconciliation). OpenAPI generated from the code. Pydantic models for requests and responses; exact values travel as strings, never floats.
- **Database access:** psycopg 3 connection pool. Per request: `BEGIN; SET LOCAL ROLE mdms_app; set_config('app.session_token', ...)`; commit on success. Database errors map to HTTP: permission → 403, constraint/guard → 409 or 422 with the database's error code (for example `verifier_is_author`) so the screen can explain it.
- **Ingest endpoint:** a separate, narrow route running as `mdms_ingest` (only `record_delivery`), for network-server webhooks. Processing stays the existing worker (`mdms.intake.processing`), run by a background task queue later; first version processes synchronously after recording.
- **Screens:** React + TypeScript (Vite), served by the API on the same origin. A typed client generated from the OpenAPI spec. Plain, accessible components; no design system decision needed yet.
- **Repository layout:** `mdms/api/` (Python), `web/` (front end), `tests/api/` (API tests against PostgreSQL 18, like `tests/db/`), front-end tests in `web/`.
- **Local run:** `docker compose up` with PostgreSQL 18, the API and a local identity provider (UI-Q1) so anyone can try it.

## 4. Sign-in and sessions (UI-P2)

- Staff sign in with **OIDC** (the proposed stack). After the identity provider returns, the API (as `mdms_auth`) calls `tenancy.open_session(user, organization)`; the session token goes in an `HttpOnly`, `Secure`, `SameSite=Strict` cookie. The token never reaches JavaScript.
- A user in several organizations picks one; switching opens a new session. Sign-out calls `tenancy.revoke_sessions`.
- Users are invited with `tenancy.invite_user` (staff only, D-39). Roles and permissions are edited on an admin screen.
- CSRF protection on every state-changing request.
- For local development only, a dev sign-in that skips OIDC, disabled unless an explicit environment flag is set.

## 5. API areas (UI-P3)

| Area | Main operations | Backed by |
|---|---|---|
| Auth and users | sign in/out, choose organization, me, invite user, roles, memberships | `tenancy.*` functions and tables |
| Organization settings | time zone, client-view policies (CV-Q settings) | `tenancy.set_time_zone`, `catalog.policy*`, `client.policy_parameters` |
| Catalog | manufacturers, communication and meter models, registers, measurement types, identity namespaces, unit conversions | `catalog.*` (platform rows need `catalog.platform`) |
| Decoder definitions | definitions, versions (JSON document validated by the engine), test cases and suites, run tests against vectors and stored raw messages, transitions (tested, approved, retired), assignments, clock conventions, per-field approvals for inferred outputs (D-48) | `catalog.decoder_*`, `catalog.transition_version`, `mdms.decoding` |
| Meters | register a meter (and its identities), list and search, meter detail with custody, device links and registers | `registry.register_meter` and related functions |
| Integrations | integrations, registrations, webhook endpoint for network servers | `ingest.integration*`, `ingest.record_delivery` |
| Messages and evidence | message list per meter or integration, one message with receptions, resolution, correlation, decoded output (fields, offsets, evidence), observations created | `ingest.*`, `decoding.*`, `observation.*` |
| Clients | clients, sites, client–site periods, measurement points, positions, installations (with corrections), meter assignment | `client.*` (step 1) |
| Client view | client overview, meter summary with usage today and month to date | `client.client_overview`, `meter_summary_with_usage` |
| Hierarchy | relationships per site or point, downstream tree at a date, close a relationship | `client.point_relationship`, `client.downstream_points` |
| Usage | usage for a point and period, with full evidence | `mdms.client.usage`, `mdms.client.utility` |
| Utility figures | upload document (UI-Q3), enter, verify, correct; suggestions listed separately | `client.utility_*` |
| Reconciliation | templates and versions, suggest downstream, compute run, run detail, finalize, supersede | `mdms.client.reconciliation` |

Lists are paginated with stable cursors; every list is filtered by the database's RLS, never by API code alone.

## 6. Screens (UI-P4)

1. **Sign-in and organization picker.**
2. **Clients overview:** every client with type, sites, meters installed, online and offline, alarms (OR-02).
3. **Client detail:** its meters with serial, RSSI, SNR, usage today and month to date, status and flags (OR-03/04); tabs for sites, measurement points, hierarchy and reconciliation.
4. **Site and metering layout editor:** measurement points, positions, the feeds hierarchy as a tree at a chosen date; adding a relationship shows the database's loop refusal in plain words.
5. **Installations:** install, remove, correct (with uncertainty bounds and reported text), history per point and per meter.
6. **Meters registry:** register, search, meter detail with custody, identities, device links, last uplink and evidence.
7. **Message explorer:** an uplink from raw hex to decoded fields (byte offsets highlighted in the hex), timestamp normalization, resolution and duplicate correlation, observations created.
8. **Decoder workbench:** edit a definition version as JSON with schema validation, run it against test vectors and stored raw messages, see the decoded output side by side with the hex, submit for testing and approval (approver is a second person), assign to models and fPorts, approve inferred fields one by one (D-48). Evidence levels (D-44) are shown on every field.
9. **Integrations:** integrations, registrations, webhook URL and secret, delivery counts and recent failures.
10. **Utility figures:** upload a bill or photo, enter figures beside the document, verification queue for a second person, corrections with reason.
11. **Reconciliation:** templates (pick upstream, accept or edit suggested downstream points), compute a run, run detail with each input's evidence and flags, finalize, supersede with reason, history.
12. **Settings:** organization time zone, client-view policies (the CV-Q settings), users and roles.

## 7. Build order (UI-P5): one pull request each

| # | Pull request | Depends on |
|---|---|---|
| A1 | API skeleton: app, config, pool, per-request session, error mapping, health check, OpenAPI, test harness | — |
| A2 | Sign-in: OIDC flow, sessions in cookies, CSRF, organization picker, dev sign-in, users and roles API | A1, UI-Q1 |
| U1 | Front-end skeleton: Vite app, generated client, sign-in, layout, navigation | A2 |
| A3+U2 | Meters, integrations and the message explorer (read and register) | U1 |
| A4+U3 | Decoder workbench (definitions, versions, tests, approval, assignments, field approvals) | A3+U2 |
| A5+U4 | Clients overview, client detail with meter summary and usage | U1 |
| A6+U5 | Sites, measurement points, hierarchy editor, installations | A5+U4 |
| A7+U6 | Utility figures (needs document storage, UI-Q3) | A6+U5 |
| A8+U7 | Reconciliation screens, settings screen | A7+U6 |

Each PR ships with API tests against PostgreSQL 18 and front-end tests for its screens. No production deployment (D-46 still applies) unless authorized separately.

## 8. Out of scope

Client portal logins (CV-P11 later), billing and prepaid, alerts and notifications, mobile apps, production hosting and operations, live MQTT intake (webhook first).

## 9. Questions for the product owner

| ID | Question |
|---|---|
| UI-Q1 | Which identity provider will staff sign in with (for example Microsoft Entra ID, Google Workspace, Keycloak, Auth0)? For local development I'd use Keycloak in Docker. |
| UI-Q2 | Which network server(s) will push to the webhook first (ChirpStack v4 is what the samples show)? |
| UI-Q3 | Where should bill and photo files live: S3-compatible storage (AWS S3, or MinIO when self-hosted)? I'd use MinIO locally either way. |
| UI-Q4 | Languages: English only for now? |
| UI-Q5 | Is a branded look needed now (logo, colours), or plain until later? |
| UI-Q6 | Should the build start with the client screens (A5) before the decoder workbench (A4), if operations staff are the first users? |

## 10. Answers (product owner, 2026-12-19)

| ID | Answer | Effect on the plan |
|---|---|---|
| UI-Q1 (D-51) | OIDC, preferably Microsoft Entra ID if staff accounts are managed through Microsoft 365. No application-managed passwords. | Sign-in is generic OIDC with Entra ID as the first configured provider; any OIDC provider can be configured instead, so the open Microsoft 365 check does not block. No password storage anywhere. Local development uses Keycloak in Docker. |
| UI-Q2 (D-52) | The network server used by the first deployment; its exact product and version are to be confirmed before the adapter is finalized. | The webhook accepts the existing ChirpStack v3 and v4 adapters now. The first deployment's adapter is confirmed (or added) once product and version are known. |
| UI-Q3 (D-53) | Private S3-compatible object storage. PostgreSQL stores metadata, references and hashes, not the image binaries. | Matches `client.utility_document` (storage key + SHA-256). Uploads go to a private bucket through the API; files are served through short-lived signed URLs after a permission check. MinIO locally. |
| UI-Q4 (D-54) | English only for the initial release, localization kept possible architecturally. | All screen text goes through a message catalog from the start; dates, numbers and units are formatted through one locale layer. Only English is shipped. |
| UI-Q5 (D-55) | Plain professional interface initially, with reusable design tokens and components so branding can come later. | A small token set (colour, type, spacing) and shared components; no hard-coded colours in screens. |
| UI-Q6 (D-56) | Staff workflow and decoder visibility first; client installation, summaries and reconciliation follow as part of the same end-to-end workflow. Customer portal and client accounts stay deferred. | The build order in §7 stands: sign-in, meters and message explorer, decoder workbench, then clients, layouts and installations, utility figures and reconciliation. |

**Acceptance target (unchanged, confirmed):** an end-to-end staff workflow on screen: register a meter, receive and decode its data, install it at a client, see its readings in the summary and finalize a reconciliation.
