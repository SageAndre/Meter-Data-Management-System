# API implementation notes

Where the API build refines the plan (`api-and-admin-ui-plan-v0.1.md`). Step numbers follow §7.

## A1: skeleton (`mdms/api/`)

1. **App factory** `mdms.api.app:create_app` (run with `uvicorn mdms.api.app:create_app --factory`). Settings come from the environment: `MDMS_DATABASE_URL` (required), `MDMS_DB_POOL_MIN`, `MDMS_DB_POOL_MAX`.
2. **Login role:** the API connects as its own login role that is a member of `mdms_app`, `mdms_auth`, `mdms_ingest` and `mdms_readonly`, and is neither superuser nor `BYPASSRLS`. The app refuses to start otherwise, so row-level security can never be bypassed by a misconfigured deployment. Example (passwords are set by operations, never committed):
   `CREATE ROLE mdms_api LOGIN PASSWORD '...' NOSUPERUSER NOBYPASSRLS; GRANT mdms_app, mdms_auth, mdms_ingest, mdms_readonly TO mdms_api; GRANT CONNECT ON DATABASE mdms TO mdms_api;`
3. **One request, one verified session:** `tenant_tx` opens a transaction, `SET LOCAL ROLE mdms_app`, sets `app.session_token` from the session cookie, and returns 401 when there is no cookie (`not_signed_in`) or the database does not verify it (`session_invalid`). The API never filters by tenant itself.
4. **Refusals keep the database's code:** guards raise `code: explanation`; the API returns it as `{"error": code, "message": ...}` with 403 (permission), 422 (shape and check violations), 409 (integrity, exclusion and guard refusals), so screens can explain a refusal such as `verifier_is_author` or `hierarchy_cycle` in plain words. Unexpected database errors return 500 with no internals.
5. **Endpoints in A1:** `GET /api/health` (no tenant data), `GET /api/me` (user, organization, time zone, permissions held), OpenAPI at `/api/openapi.json`, docs at `/api/docs`.
6. **Response headers:** request id, `nosniff`, `no-referrer`, `no-store`.
7. **Tests** (`tests/api/`) reuse the database world from `tests/db` and connect as a dedicated non-privileged login role, the same way production will.
