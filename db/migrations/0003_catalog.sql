-- Catalog: manufacturers, models, vocabulary, namespaces, policies, decoders and their tests. Spec §4.2.
-- Decoder assignments and clock conventions reference registry rows and are created in 0005.

CREATE TABLE catalog.manufacturer (
  id uuid PRIMARY KEY DEFAULT uuidv7() CHECK (id <> ops.global_sentinel()),
  party_id uuid NOT NULL REFERENCES tenancy.party(id),
  organization_id uuid NULL REFERENCES tenancy.organization(id),
  status text NOT NULL DEFAULT 'active' CHECK (status IN ('active','retired')),
  UNIQUE NULLS NOT DISTINCT (party_id, organization_id)
);

CREATE TABLE catalog.measurement_type (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  code text NOT NULL UNIQUE,
  value_kind text NOT NULL CHECK (value_kind IN ('numeric','boolean','text','enum')),
  canonical_unit text NULL,
  category text NOT NULL CHECK (category IN ('register','interval','event','status','diagnostic','signal')),
  UNIQUE (id, value_kind),
  UNIQUE (id, category)
);

CREATE TABLE catalog.capability (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  code text NOT NULL UNIQUE,
  description text NULL
);

CREATE TABLE catalog.communication_device_model (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  organization_id uuid NULL REFERENCES tenancy.organization(id),
  manufacturer_id uuid NOT NULL REFERENCES catalog.manufacturer(id),
  model_code text NOT NULL,
  technology text NOT NULL CHECK (technology IN ('lorawan','nb_iot','lte_m','wmbus','other')),
  physical_integration text NOT NULL CHECK (physical_integration IN ('integrated','plug_in_module','external')),
  field_serviceable boolean NOT NULL,
  application_protocols text[] NOT NULL DEFAULT '{}',
  UNIQUE (manufacturer_id, model_code),
  UNIQUE (id, manufacturer_id)
);

CREATE TABLE catalog.meter_model (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  organization_id uuid NULL REFERENCES tenancy.organization(id),
  manufacturer_id uuid NOT NULL REFERENCES catalog.manufacturer(id),
  model_code text NOT NULL,
  integrated_comm_model_id uuid NULL REFERENCES catalog.communication_device_model(id),
  serial_format_pattern text NULL,
  -- D-32: {"trim": true, "remove_spaces": true, "upper": true, "remove_chars": ""}; leading zeros always kept
  serial_normalization_rule jsonb NOT NULL DEFAULT '{"trim": true, "remove_spaces": true, "upper": true, "remove_chars": ""}',
  UNIQUE (manufacturer_id, model_code)
);

CREATE TABLE catalog.meter_model_capability (
  meter_model_id uuid NOT NULL REFERENCES catalog.meter_model(id),
  capability_id uuid NOT NULL REFERENCES catalog.capability(id),
  PRIMARY KEY (meter_model_id, capability_id)
);

CREATE TABLE catalog.meter_model_register (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  meter_model_id uuid NOT NULL REFERENCES catalog.meter_model(id),
  register_code text NOT NULL,
  measurement_type_id uuid NOT NULL REFERENCES catalog.measurement_type(id),
  unit text NOT NULL,
  digits integer NULL,
  decimals integer NULL CHECK (decimals IS NULL OR decimals BETWEEN 0 AND 9),
  rollover_value ops.exact_decimal NULL,
  flow_direction text NOT NULL DEFAULT 'forward' CHECK (flow_direction IN ('forward','reverse','net','none')),
  UNIQUE (meter_model_id, register_code),
  UNIQUE (id, meter_model_id)
);

CREATE TABLE catalog.identity_namespace (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  code text NOT NULL UNIQUE,
  identity_type text NOT NULL,
  uniqueness_scope text NOT NULL CHECK (uniqueness_scope IN ('global','manufacturer','integration','organization')),
  format_pattern text NULL,
  normalization text NOT NULL DEFAULT 'none' CHECK (normalization IN ('upper_hex','digits','none')),
  UNIQUE (id, uniqueness_scope)
);

CREATE TABLE catalog.policy (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  organization_id uuid NULL REFERENCES tenancy.organization(id),
  policy_type text NOT NULL CHECK (policy_type IN ('transmission_correlation','identity_resolution','clock_validity',
                                                    'delivery_delay','reading_creation','session_lifetime')),
  code text NOT NULL,
  UNIQUE NULLS NOT DISTINCT (organization_id, policy_type, code)
);

CREATE TABLE catalog.policy_version (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  policy_id uuid NOT NULL REFERENCES catalog.policy(id),
  version integer NOT NULL,
  parameters jsonb NOT NULL,
  valid_during ops.period NOT NULL,
  status text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','active','retired')),
  approved_by uuid NULL REFERENCES tenancy.app_user(id),
  approved_at timestamptz NULL,
  UNIQUE (policy_id, version),
  EXCLUDE USING gist (policy_id WITH =, valid_during WITH &&) WHERE (status = 'active')
);

CREATE FUNCTION catalog.policy_version_guard() RETURNS trigger
  LANGUAGE plpgsql AS $$
BEGIN
  IF OLD.status = 'retired' THEN
    RAISE EXCEPTION 'immutable_row: retired policy version' USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  IF OLD.status = 'active' THEN
    IF NEW.status <> 'retired' OR (to_jsonb(OLD) - 'status') IS DISTINCT FROM (to_jsonb(NEW) - 'status') THEN
      RAISE EXCEPTION 'immutable_row: active policy version may only be retired' USING ERRCODE = 'integrity_constraint_violation';
    END IF;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER policy_version_guard BEFORE UPDATE ON catalog.policy_version
  FOR EACH ROW EXECUTE FUNCTION catalog.policy_version_guard();

-- ---------------------------------------------------------------------------
-- Decoding catalog (DF-P1: frames, fields and outputs live in the version document).
-- ---------------------------------------------------------------------------

CREATE TABLE catalog.decoder_definition (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  organization_id uuid NULL REFERENCES tenancy.organization(id),
  key text NOT NULL,
  name text NOT NULL,
  manufacturer_id uuid NOT NULL REFERENCES catalog.manufacturer(id),
  payload_protocol_key text NOT NULL,
  description text NULL,
  created_by uuid NULL REFERENCES tenancy.app_user(id),
  UNIQUE NULLS NOT DISTINCT (organization_id, key)
);

CREATE TABLE catalog.decoder_version (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  decoder_definition_id uuid NOT NULL REFERENCES catalog.decoder_definition(id),
  version text NOT NULL CHECK (version ~ '^[0-9]+\.[0-9]+\.[0-9]+$'),
  format_version text NOT NULL DEFAULT '1.0',
  document jsonb NOT NULL,
  content_sha256 ops.sha256 NOT NULL DEFAULT decode(repeat('00', 32), 'hex'),   -- always recomputed by trigger
  status text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','tested','approved','withdrawn','retired')),
  authored_by uuid NULL REFERENCES tenancy.app_user(id),
  tested_at timestamptz NULL,
  approved_run_id uuid NULL,
  approved_content_sha256 ops.sha256 NULL,
  approved_by uuid NULL REFERENCES tenancy.app_user(id),
  approved_at timestamptz NULL,
  retired_at timestamptz NULL,
  status_reason text NULL,
  UNIQUE (decoder_definition_id, version),
  UNIQUE (decoder_definition_id, content_sha256),
  UNIQUE (id, content_sha256),
  CHECK (status <> 'approved' OR (approved_by IS NOT NULL AND approved_run_id IS NOT NULL
                                  AND approved_at IS NOT NULL AND approved_content_sha256 = content_sha256
                                  AND approved_by IS DISTINCT FROM authored_by))
);

CREATE TABLE catalog.decoder_test_case (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  decoder_definition_id uuid NOT NULL REFERENCES catalog.decoder_definition(id),
  vector_id text NOT NULL,
  revision integer NOT NULL,
  vector jsonb NOT NULL,
  source_kind text NOT NULL CHECK (source_kind IN ('sample_record','document','constructed')),
  status text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','frozen')),
  UNIQUE (decoder_definition_id, vector_id, revision)
);

CREATE TABLE catalog.decoder_test_suite (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  decoder_definition_id uuid NOT NULL REFERENCES catalog.decoder_definition(id),
  suite_revision integer NOT NULL,
  status text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','frozen')),
  frozen_at timestamptz NULL,
  CHECK ((status = 'frozen') = (frozen_at IS NOT NULL)),
  UNIQUE (decoder_definition_id, suite_revision),
  UNIQUE (id, suite_revision)
);

CREATE TABLE catalog.decoder_test_suite_case (
  suite_id uuid NOT NULL REFERENCES catalog.decoder_test_suite(id),
  test_case_id uuid NOT NULL REFERENCES catalog.decoder_test_case(id),
  PRIMARY KEY (suite_id, test_case_id)
);

CREATE TABLE catalog.decoder_test_run (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  decoder_version_id uuid NOT NULL,
  content_sha256 ops.sha256 NOT NULL,
  suite_id uuid NOT NULL,
  suite_revision integer NOT NULL,
  engine_version text NOT NULL,
  run_at timestamptz NOT NULL DEFAULT now(),
  outcome text NOT NULL CHECK (outcome IN ('passed','failed')),
  UNIQUE (id, decoder_version_id, content_sha256),
  UNIQUE (id, decoder_version_id, content_sha256, suite_id),
  FOREIGN KEY (decoder_version_id, content_sha256) REFERENCES catalog.decoder_version(id, content_sha256),
  FOREIGN KEY (suite_id, suite_revision) REFERENCES catalog.decoder_test_suite(id, suite_revision)
);

ALTER TABLE catalog.decoder_version
  ADD FOREIGN KEY (approved_run_id, id, approved_content_sha256)
  REFERENCES catalog.decoder_test_run(id, decoder_version_id, content_sha256);

CREATE TABLE catalog.decoder_test_result (
  run_id uuid NOT NULL REFERENCES catalog.decoder_test_run(id),
  test_case_id uuid NOT NULL REFERENCES catalog.decoder_test_case(id),
  passed boolean NOT NULL,
  actual jsonb NULL,
  difference jsonb NULL,
  PRIMARY KEY (run_id, test_case_id)
);

CREATE TABLE catalog.decoder_version_suite_qualification (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  decoder_version_id uuid NOT NULL,
  content_sha256 ops.sha256 NOT NULL,
  suite_id uuid NOT NULL,
  suite_revision integer NOT NULL,
  test_run_id uuid NOT NULL,
  outcome text NOT NULL CHECK (outcome IN ('qualified','failed')),
  qualified_at timestamptz NOT NULL DEFAULT now(),
  recorded_by uuid NULL REFERENCES tenancy.app_user(id),
  FOREIGN KEY (test_run_id, decoder_version_id, content_sha256, suite_id)
    REFERENCES catalog.decoder_test_run(id, decoder_version_id, content_sha256, suite_id),
  FOREIGN KEY (suite_id, suite_revision) REFERENCES catalog.decoder_test_suite(id, suite_revision)
);
CREATE UNIQUE INDEX qualification_one_per_suite ON catalog.decoder_version_suite_qualification (decoder_version_id, suite_id)
  WHERE outcome = 'qualified';

-- Append-only and frozen objects (§8).
CREATE TRIGGER test_run_immutable BEFORE UPDATE ON catalog.decoder_test_run
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only();
CREATE TRIGGER test_result_immutable BEFORE UPDATE ON catalog.decoder_test_result
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only();
CREATE TRIGGER qualification_immutable BEFORE UPDATE ON catalog.decoder_version_suite_qualification
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only();

CREATE FUNCTION catalog.frozen_guard() RETURNS trigger
  LANGUAGE plpgsql AS $$
BEGIN
  IF OLD.status = 'frozen' THEN
    RAISE EXCEPTION 'immutable_row: frozen %', TG_TABLE_NAME USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER test_case_frozen BEFORE UPDATE ON catalog.decoder_test_case
  FOR EACH ROW EXECUTE FUNCTION catalog.frozen_guard();
CREATE TRIGGER test_suite_frozen BEFORE UPDATE ON catalog.decoder_test_suite
  FOR EACH ROW EXECUTE FUNCTION catalog.frozen_guard();

-- Only frozen cases, and only while the suite is a draft, of the same definition.
CREATE FUNCTION catalog.suite_case_guard() RETURNS trigger
  LANGUAGE plpgsql AS $$
DECLARE s catalog.decoder_test_suite; c catalog.decoder_test_case;
BEGIN
  SELECT * INTO s FROM catalog.decoder_test_suite WHERE id = coalesce(NEW.suite_id, OLD.suite_id);
  IF s.status = 'frozen' THEN
    RAISE EXCEPTION 'immutable_row: suite is frozen' USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  IF TG_OP = 'INSERT' THEN
    SELECT * INTO c FROM catalog.decoder_test_case WHERE id = NEW.test_case_id;
    IF c.status <> 'frozen' OR c.decoder_definition_id <> s.decoder_definition_id THEN
      RAISE EXCEPTION 'suite_case: only frozen cases of the same definition' USING ERRCODE = 'integrity_constraint_violation';
    END IF;
  END IF;
  RETURN coalesce(NEW, OLD);
END $$;
CREATE TRIGGER suite_case_guard BEFORE INSERT OR UPDATE OR DELETE ON catalog.decoder_test_suite_case
  FOR EACH ROW EXECUTE FUNCTION catalog.suite_case_guard();

-- Newest frozen suite of a definition.
CREATE FUNCTION catalog.newest_frozen_suite(p_definition uuid) RETURNS uuid
  LANGUAGE sql STABLE
  RETURN (SELECT id FROM catalog.decoder_test_suite
           WHERE decoder_definition_id = p_definition AND status = 'frozen'
           ORDER BY suite_revision DESC LIMIT 1);

-- Content hash and lifecycle (S-04 r2).
CREATE FUNCTION catalog.decoder_version_guard() RETURNS trigger
  LANGUAGE plpgsql AS $$
DECLARE
  v_newest uuid;
  v_ok boolean;
BEGIN
  IF TG_OP = 'INSERT' THEN
    IF NEW.status <> 'draft' THEN
      RAISE EXCEPTION 'decoder_version: new versions start as draft' USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    NEW.content_sha256 := sha256(convert_to(NEW.document::text, 'UTF8'));
    RETURN NEW;
  END IF;

  -- UPDATE
  IF OLD.status = 'draft' AND NEW.status = 'draft' THEN
    NEW.content_sha256 := sha256(convert_to(NEW.document::text, 'UTF8'));
    RETURN NEW;
  END IF;
  IF NEW.document IS DISTINCT FROM OLD.document OR NEW.content_sha256 IS DISTINCT FROM OLD.content_sha256
     OR NEW.decoder_definition_id <> OLD.decoder_definition_id OR NEW.version <> OLD.version
     OR NEW.authored_by IS DISTINCT FROM OLD.authored_by THEN
    RAISE EXCEPTION 'immutable_row: decoder content is frozen from tested' USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  IF NEW.status = OLD.status THEN
    IF (to_jsonb(NEW) - 'status_reason') IS DISTINCT FROM (to_jsonb(OLD) - 'status_reason') THEN
      RAISE EXCEPTION 'immutable_row: decoder_version' USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
  END IF;

  v_newest := catalog.newest_frozen_suite(OLD.decoder_definition_id);
  CASE
    WHEN OLD.status = 'draft' AND NEW.status = 'tested' THEN
      SELECT EXISTS (SELECT 1 FROM catalog.decoder_test_run r
                      WHERE r.decoder_version_id = OLD.id AND r.content_sha256 = OLD.content_sha256
                        AND r.suite_id = v_newest AND r.outcome = 'passed') INTO v_ok;
      IF v_newest IS NULL OR NOT v_ok THEN
        RAISE EXCEPTION 'decoder_version: tested requires a passing run of the newest frozen suite on this content'
          USING ERRCODE = 'integrity_constraint_violation';
      END IF;
      NEW.tested_at := coalesce(NEW.tested_at, now());
    WHEN OLD.status = 'tested' AND NEW.status = 'approved' THEN
      SELECT EXISTS (SELECT 1 FROM catalog.decoder_test_run r
                      WHERE r.id = NEW.approved_run_id AND r.decoder_version_id = OLD.id
                        AND r.content_sha256 = OLD.content_sha256 AND r.outcome = 'passed') INTO v_ok;
      IF NOT v_ok THEN
        RAISE EXCEPTION 'decoder_version: approval must reference a passing run of this content'
          USING ERRCODE = 'integrity_constraint_violation';
      END IF;
    WHEN OLD.status IN ('draft','tested') AND NEW.status = 'withdrawn' THEN
      NULL;
    WHEN OLD.status = 'approved' AND NEW.status = 'retired' THEN
      NEW.retired_at := coalesce(NEW.retired_at, now());
    ELSE
      RAISE EXCEPTION 'decoder_version: transition % -> % not allowed', OLD.status, NEW.status
        USING ERRCODE = 'integrity_constraint_violation';
  END CASE;
  RETURN NEW;
END $$;
CREATE TRIGGER decoder_version_guard BEFORE INSERT OR UPDATE ON catalog.decoder_version
  FOR EACH ROW EXECUTE FUNCTION catalog.decoder_version_guard();

-- Transition function used by the application (S-04 r2).
CREATE FUNCTION catalog.transition_version(p_version uuid, p_to text, p_run uuid DEFAULT NULL, p_reason text DEFAULT NULL)
  RETURNS void
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, catalog, tenancy AS $$
DECLARE v catalog.decoder_version; v_user uuid := tenancy.current_user_id(); v_def catalog.decoder_definition;
BEGIN
  SELECT * INTO v FROM catalog.decoder_version WHERE id = p_version FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'not_found'; END IF;
  SELECT * INTO v_def FROM catalog.decoder_definition WHERE id = v.decoder_definition_id;
  IF v_user IS NULL OR (v_def.organization_id IS NOT NULL AND v_def.organization_id <> tenancy.current_org()) THEN
    RAISE EXCEPTION 'not_allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF v_def.organization_id IS NULL AND p_to IN ('approved','retired') AND NOT tenancy.has_permission('catalog.platform') THEN
    RAISE EXCEPTION 'not_allowed: platform decoder' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF p_to = 'approved' THEN
    IF NOT tenancy.has_permission('decoder.approve') THEN
      RAISE EXCEPTION 'not_allowed: decoder.approve required' USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF v.authored_by IS NOT DISTINCT FROM v_user THEN
      RAISE EXCEPTION 'not_allowed: approver must not be the author' USING ERRCODE = 'insufficient_privilege';
    END IF;
    UPDATE catalog.decoder_version
       SET status = 'approved', approved_run_id = p_run, approved_content_sha256 = v.content_sha256,
           approved_by = v_user, approved_at = now(), status_reason = p_reason
     WHERE id = p_version;
    INSERT INTO catalog.decoder_version_suite_qualification
      (decoder_version_id, content_sha256, suite_id, suite_revision, test_run_id, outcome, recorded_by)
    SELECT v.id, v.content_sha256, r.suite_id, r.suite_revision, r.id, 'qualified', v_user
      FROM catalog.decoder_test_run r WHERE r.id = p_run
    ON CONFLICT DO NOTHING;
  ELSIF p_to IN ('tested','withdrawn','retired') THEN
    IF p_to = 'tested' AND NOT tenancy.has_permission('decoder.author') THEN
      RAISE EXCEPTION 'not_allowed: decoder.author required' USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF p_to = 'retired' THEN
      IF NOT tenancy.has_permission('decoder.approve') THEN
        RAISE EXCEPTION 'not_allowed: decoder.approve required' USING ERRCODE = 'insufficient_privilege';
      END IF;
    END IF;
    UPDATE catalog.decoder_version SET status = p_to, status_reason = p_reason WHERE id = p_version;
  ELSE
    RAISE EXCEPTION 'unknown status %', p_to;
  END IF;
  PERFORM audit.write('decoder_version.' || p_to, 'catalog', 'decoder_version', p_version,
                      jsonb_build_object('run', p_run), p_reason);
END $$;

-- Qualification against a newer suite, without changing approval evidence (S-04 r2).
CREATE FUNCTION catalog.record_qualification(p_version uuid, p_run uuid)
  RETURNS text
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, catalog, tenancy AS $$
DECLARE r catalog.decoder_test_run; v catalog.decoder_version; v_outcome text;
BEGIN
  SELECT * INTO v FROM catalog.decoder_version WHERE id = p_version;
  SELECT * INTO r FROM catalog.decoder_test_run WHERE id = p_run AND decoder_version_id = p_version
                                                AND content_sha256 = v.content_sha256;
  IF r.id IS NULL OR v.status <> 'approved' THEN
    RAISE EXCEPTION 'qualification: run must belong to this approved version and content';
  END IF;
  IF tenancy.current_user_id() IS NULL OR NOT tenancy.has_permission('decoder.approve') THEN
    RAISE EXCEPTION 'not_allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  v_outcome := CASE WHEN r.outcome = 'passed' THEN 'qualified' ELSE 'failed' END;
  INSERT INTO catalog.decoder_version_suite_qualification
    (decoder_version_id, content_sha256, suite_id, suite_revision, test_run_id, outcome, recorded_by)
  VALUES (v.id, v.content_sha256, r.suite_id, r.suite_revision, r.id, v_outcome, tenancy.current_user_id())
  ON CONFLICT DO NOTHING;
  RETURN v_outcome;
END $$;
