-- A4: per-field approval of inferred register outputs (D-48, DF-A2).
--
-- A register reading fed by an inferred field must carry `inferred_source_approval` in the version
-- document (the engine and validator refuse it otherwise). That mark is written by the author. D-48
-- asks for approval per field, so the person approving the version now also confirms each such
-- output one by one, with a reason, before the version can become approved. The database enforces it.

-- The register outputs of a document that are fed by an inferred field.
CREATE FUNCTION catalog.inferred_register_outputs(p_document jsonb)
  RETURNS TABLE (frame_id text, output_from text, register_code text)
  LANGUAGE sql IMMUTABLE SET search_path = pg_catalog AS $$
  SELECT f->>'id', o->>'from', o->>'register_code'
    FROM jsonb_array_elements(coalesce(p_document->'frames', '[]')) f,
         jsonb_array_elements(coalesce(f->'outputs', '[]')) o
   WHERE o->>'kind' = 'register_reading'
     AND EXISTS (SELECT 1 FROM jsonb_array_elements(coalesce(f->'fields', '[]')) fld
                  WHERE fld->>'name' = o->>'from' AND fld->>'evidence_basis' = 'inferred')
$$;

CREATE TABLE catalog.decoder_field_approval (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  decoder_version_id uuid NOT NULL,
  content_sha256 ops.sha256 NOT NULL,
  frame_id text NOT NULL,
  output_from text NOT NULL,
  register_code text NULL,
  reason text NOT NULL CHECK (length(btrim(reason)) > 0),
  approved_by uuid NOT NULL REFERENCES tenancy.app_user(id),
  approved_at timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (decoder_version_id, content_sha256) REFERENCES catalog.decoder_version(id, content_sha256),
  UNIQUE NULLS NOT DISTINCT (decoder_version_id, frame_id, output_from, register_code)
);
CREATE TRIGGER field_approval_immutable BEFORE UPDATE ON catalog.decoder_field_approval
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only();
CREATE TRIGGER refuse_delete BEFORE DELETE ON catalog.decoder_field_approval
  FOR EACH ROW EXECUTE FUNCTION ops.refuse_delete();
CREATE TRIGGER refuse_truncate BEFORE TRUNCATE ON catalog.decoder_field_approval
  FOR EACH STATEMENT EXECUTE FUNCTION ops.refuse_delete();

SELECT ops.enable_rls('catalog.decoder_field_approval');
CREATE POLICY via_version ON catalog.decoder_field_approval
  USING (EXISTS (SELECT 1 FROM catalog.decoder_version v WHERE v.id = decoder_version_id));
GRANT SELECT ON catalog.decoder_field_approval TO mdms_app, mdms_readonly;
GRANT SELECT, INSERT ON catalog.decoder_field_approval TO mdms_definer;

-- Approve one inferred register output of a tested version. Same rules as approving the version:
-- decoder.approve, not the author, the definition is this organization's (or platform with
-- catalog.platform). Audited.
CREATE FUNCTION catalog.approve_inferred_field(p_version uuid, p_frame text, p_from text, p_reason text)
  RETURNS uuid
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, catalog, tenancy AS $$
DECLARE v catalog.decoder_version; d catalog.decoder_definition; v_user uuid := tenancy.current_user_id();
        v_register text; v_id uuid;
BEGIN
  SELECT * INTO v FROM catalog.decoder_version WHERE id = p_version;
  IF NOT FOUND THEN RAISE EXCEPTION 'not_found' USING ERRCODE = 'no_data_found'; END IF;
  SELECT * INTO d FROM catalog.decoder_definition WHERE id = v.decoder_definition_id;
  IF v_user IS NULL OR NOT tenancy.has_permission('decoder.approve')
     OR (d.organization_id IS NOT NULL AND d.organization_id IS DISTINCT FROM tenancy.current_org())
     OR (d.organization_id IS NULL AND NOT tenancy.has_permission('catalog.platform')) THEN
    RAISE EXCEPTION 'not_allowed: decoder.approve required' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF v.authored_by IS NOT DISTINCT FROM v_user THEN
    RAISE EXCEPTION 'not_allowed: approver must not be the author' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF v.status <> 'tested' THEN
    RAISE EXCEPTION 'not_tested: fields are approved on a tested version';
  END IF;
  IF p_reason IS NULL OR btrim(p_reason) = '' THEN
    RAISE EXCEPTION 'reason_required' USING ERRCODE = 'check_violation';
  END IF;
  SELECT o.register_code INTO v_register FROM catalog.inferred_register_outputs(v.document) o
   WHERE o.frame_id = p_frame AND o.output_from = p_from;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'not_an_inferred_register_output: %/%', p_frame, p_from USING ERRCODE = 'check_violation';
  END IF;
  INSERT INTO catalog.decoder_field_approval (decoder_version_id, content_sha256, frame_id, output_from, register_code,
                                              reason, approved_by)
  VALUES (v.id, v.content_sha256, p_frame, p_from, v_register, btrim(p_reason), v_user)
  RETURNING id INTO v_id;
  PERFORM audit.write('decoder_version.approve_field', 'catalog', 'decoder_version', v.id,
                      jsonb_build_object('frame', p_frame, 'from', p_from, 'register', v_register), p_reason);
  RETURN v_id;
END $$;
ALTER FUNCTION catalog.approve_inferred_field(uuid, text, text, text) OWNER TO mdms_definer;
REVOKE ALL ON FUNCTION catalog.approve_inferred_field(uuid, text, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION catalog.approve_inferred_field(uuid, text, text, text) TO mdms_app;

-- A version becomes approved only when the same approver has approved every inferred register
-- output of exactly this content.
CREATE FUNCTION catalog.inferred_fields_approved() RETURNS trigger
  LANGUAGE plpgsql SET search_path = pg_catalog, catalog AS $$
DECLARE v_missing text;
BEGIN
  IF NEW.status = 'approved' AND OLD.status IS DISTINCT FROM 'approved' THEN
    SELECT string_agg(o.frame_id || '/' || o.output_from, ', ') INTO v_missing
      FROM catalog.inferred_register_outputs(NEW.document) o
     WHERE NOT EXISTS (SELECT 1 FROM catalog.decoder_field_approval a
                        WHERE a.decoder_version_id = NEW.id AND a.content_sha256 = NEW.content_sha256
                          AND a.frame_id = o.frame_id AND a.output_from = o.output_from
                          AND a.approved_by = NEW.approved_by);
    IF v_missing IS NOT NULL THEN
      RAISE EXCEPTION 'inferred_fields_not_approved: %', v_missing USING ERRCODE = 'check_violation';
    END IF;
  END IF;
  RETURN NEW;
END $$;
ALTER FUNCTION catalog.inferred_fields_approved() OWNER TO mdms_definer;
CREATE TRIGGER decoder_version_inferred_fields BEFORE UPDATE ON catalog.decoder_version
  FOR EACH ROW EXECUTE FUNCTION catalog.inferred_fields_approved();
GRANT EXECUTE ON FUNCTION catalog.inferred_register_outputs(jsonb) TO mdms_app, mdms_readonly, mdms_definer;

-- Fix: ending an assignment was refused. In a BEFORE UPDATE trigger the generated columns
-- (specificity, scope_key) are not yet computed in NEW, so comparing whole rows always differed.
-- Compare the stored columns only; closing the period stays the one change allowed.
CREATE OR REPLACE FUNCTION catalog.assignment_guard() RETURNS trigger
  LANGUAGE plpgsql AS $$
DECLARE v catalog.decoder_version; v_newest uuid;
BEGIN
  IF TG_OP = 'UPDATE' THEN
    IF (to_jsonb(NEW) - 'valid_during' - 'specificity' - 'scope_key')
       IS DISTINCT FROM (to_jsonb(OLD) - 'valid_during' - 'specificity' - 'scope_key') THEN
      RAISE EXCEPTION 'immutable_row: decoder_assignment' USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
  END IF;
  SELECT * INTO v FROM catalog.decoder_version WHERE id = NEW.decoder_version_id;
  IF v.status <> 'approved' THEN
    RAISE EXCEPTION 'decoder_assignment: version must be approved' USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  v_newest := catalog.newest_frozen_suite(v.decoder_definition_id);
  IF NOT EXISTS (SELECT 1 FROM catalog.decoder_version_suite_qualification q
                  WHERE q.decoder_version_id = v.id AND q.suite_id = v_newest AND q.outcome = 'qualified') THEN
    RAISE EXCEPTION 'decoder_assignment: version is not qualified against the newest frozen suite'
      USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  RETURN NEW;
END $$;
