-- Stage 1a foundation: extensions, schemas, roles, shared domains and triggers.
-- Spec: docs/database/stage-1a-physical-spec-v0.2.md §1, §2.1, §3, §8.

CREATE EXTENSION IF NOT EXISTS btree_gist;

-- Roles (§2.1). Cluster-level; created only if missing so the migration is re-runnable per database.
DO $$
DECLARE r text;
BEGIN
  FOREACH r IN ARRAY ARRAY['mdms_definer','mdms_auth','mdms_app','mdms_ingest','mdms_readonly'] LOOP
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
      EXECUTE format('CREATE ROLE %I NOLOGIN', r);
    END IF;
  END LOOP;
END $$;
-- Definer functions must see across tenants to check invariants; they never take tenant from arguments.
ALTER ROLE mdms_definer BYPASSRLS;
ALTER ROLE mdms_app NOBYPASSRLS;
ALTER ROLE mdms_ingest NOBYPASSRLS;
ALTER ROLE mdms_auth NOBYPASSRLS;
ALTER ROLE mdms_readonly NOBYPASSRLS;
-- Token hygiene (C-02): never log bound parameters for roles that handle session tokens.
ALTER ROLE mdms_auth SET log_parameter_max_length = 0;
ALTER ROLE mdms_app SET log_parameter_max_length = 0;
ALTER ROLE mdms_auth SET log_parameter_max_length_on_error = 0;
ALTER ROLE mdms_app SET log_parameter_max_length_on_error = 0;

CREATE SCHEMA tenancy;
CREATE SCHEMA catalog;
CREATE SCHEMA registry;
CREATE SCHEMA ingest;
CREATE SCHEMA decoding;
CREATE SCHEMA observation;
CREATE SCHEMA audit;
CREATE SCHEMA ops;

REVOKE ALL ON SCHEMA tenancy, catalog, registry, ingest, decoding, observation, audit, ops FROM PUBLIC;

-- Reserved global scope sentinel (§3.3).
CREATE FUNCTION ops.global_sentinel() RETURNS uuid
  LANGUAGE sql IMMUTABLE PARALLEL SAFE
  RETURN '00000000-0000-0000-0000-000000000000'::uuid;

-- Shared domains.
CREATE DOMAIN ops.period AS tstzrange
  CHECK (VALUE IS NULL OR (NOT isempty(VALUE) AND lower(VALUE) IS NOT NULL AND NOT lower_inf(VALUE)));

CREATE DOMAIN ops.sha256 AS bytea
  CHECK (VALUE IS NULL OR octet_length(VALUE) = 32);

-- Exact decimal (§3.4, R-02 r2, DF-A1): unconstrained numeric never rounds; the range check rejects.
CREATE DOMAIN ops.exact_decimal AS numeric
  CHECK (VALUE IS NULL OR (abs(VALUE) < 1e19 AND scale(trim_scale(VALUE)) <= 9));

-- Generic immutability trigger (§8): TG_ARGV lists the only columns that may change.
-- With no arguments, no update is allowed at all.
CREATE FUNCTION ops.allow_update_only() RETURNS trigger
  LANGUAGE plpgsql AS $$
DECLARE
  allowed text[] := TG_ARGV;
  o jsonb := to_jsonb(OLD);
  n jsonb := to_jsonb(NEW);
  c text;
BEGIN
  IF allowed IS NOT NULL THEN
    FOREACH c IN ARRAY allowed LOOP
      o := o - c; n := n - c;
    END LOOP;
  END IF;
  IF o IS DISTINCT FROM n THEN
    RAISE EXCEPTION 'immutable_row: % allows changes only to %', TG_TABLE_SCHEMA || '.' || TG_TABLE_NAME,
      coalesce(array_to_string(allowed, ', '), '(nothing)')
      USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  RETURN NEW;
END $$;

-- A column listed here may be set once, from NULL to a value (e.g. superseded_by, revoked_at).
CREATE FUNCTION ops.set_once() RETURNS trigger
  LANGUAGE plpgsql AS $$
DECLARE c text; ov jsonb; nv jsonb;
BEGIN
  FOREACH c IN ARRAY TG_ARGV LOOP
    ov := to_jsonb(OLD) -> c; nv := to_jsonb(NEW) -> c;
    IF ov IS DISTINCT FROM nv AND ov IS NOT NULL AND ov <> 'null'::jsonb THEN
      RAISE EXCEPTION 'set_once: %.% already set', TG_TABLE_NAME, c
        USING ERRCODE = 'integrity_constraint_violation';
    END IF;
  END LOOP;
  RETURN NEW;
END $$;

-- An effective period may only be closed once: lower bound fixed, upper bound from open to a value.
CREATE FUNCTION ops.close_period_once() RETURNS trigger
  LANGUAGE plpgsql AS $$
DECLARE c text := coalesce(TG_ARGV[0], 'valid_during'); o tstzrange; n tstzrange;
BEGIN
  o := (to_jsonb(OLD) ->> c)::tstzrange;
  n := (to_jsonb(NEW) ->> c)::tstzrange;
  IF o IS DISTINCT FROM n THEN
    IF NOT upper_inf(o) OR lower(o) IS DISTINCT FROM lower(n) OR upper_inf(n) THEN
      RAISE EXCEPTION 'period_change: %.% may only be closed once (open upper bound to a value)', TG_TABLE_NAME, c
        USING ERRCODE = 'integrity_constraint_violation';
    END IF;
  END IF;
  RETURN NEW;
END $$;
