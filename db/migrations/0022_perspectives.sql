-- W6: starting points. Each organization may name a default perspective (operations, technical or
-- management) for any role it uses, platform roles included. A perspective is a starting page and a
-- default level of detail, never a permission (OW-P1): nothing here grants or limits access.

CREATE TABLE tenancy.role_perspective (
  organization_id uuid NOT NULL REFERENCES tenancy.organization(id),
  role_id uuid NOT NULL REFERENCES tenancy.role(id),
  perspective text NOT NULL CHECK (perspective IN ('operations', 'technical', 'management')),
  set_by uuid NOT NULL REFERENCES tenancy.app_user(id),
  set_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (organization_id, role_id)
);

-- A role belongs to the platform or to the same organization; another organization's role never.
CREATE FUNCTION tenancy.role_perspective_guard() RETURNS trigger
  LANGUAGE plpgsql SET search_path = pg_catalog, tenancy AS $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM tenancy.role r WHERE r.id = NEW.role_id
                    AND (r.organization_id IS NULL OR r.organization_id = NEW.organization_id)) THEN
    RAISE EXCEPTION 'role_not_in_organization' USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
ALTER FUNCTION tenancy.role_perspective_guard() OWNER TO mdms_definer;
CREATE TRIGGER role_perspective_guard BEFORE INSERT OR UPDATE ON tenancy.role_perspective
  FOR EACH ROW EXECUTE FUNCTION tenancy.role_perspective_guard();

SELECT ops.enable_rls('tenancy.role_perspective');
CREATE POLICY own_role_perspectives ON tenancy.role_perspective
  USING (organization_id = (SELECT tenancy.current_org()));
GRANT SELECT ON tenancy.role_perspective TO mdms_app, mdms_readonly;
GRANT SELECT, INSERT, UPDATE, DELETE ON tenancy.role_perspective TO mdms_definer;

-- Set or clear (NULL) the default perspective of a role in the signed-in organization. Audited.
CREATE FUNCTION tenancy.set_role_perspective(p_role_code text, p_perspective text)
  RETURNS void
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, tenancy AS $$
DECLARE v_org uuid := tenancy.current_org(); v_role uuid; v_before text;
BEGIN
  IF v_org IS NULL OR NOT tenancy.has_permission('user.manage') THEN
    RAISE EXCEPTION 'not_allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  SELECT id INTO v_role FROM tenancy.role
   WHERE code = p_role_code AND (organization_id IS NULL OR organization_id = v_org)
   ORDER BY organization_id NULLS LAST LIMIT 1;
  IF v_role IS NULL THEN
    RAISE EXCEPTION 'unknown_role: %', p_role_code USING ERRCODE = 'no_data_found';
  END IF;
  SELECT perspective INTO v_before FROM tenancy.role_perspective WHERE organization_id = v_org AND role_id = v_role;
  IF p_perspective IS NULL THEN
    DELETE FROM tenancy.role_perspective WHERE organization_id = v_org AND role_id = v_role;
  ELSE
    INSERT INTO tenancy.role_perspective (organization_id, role_id, perspective, set_by)
    VALUES (v_org, v_role, p_perspective, tenancy.current_user_id())
    ON CONFLICT (organization_id, role_id)
      DO UPDATE SET perspective = EXCLUDED.perspective, set_by = EXCLUDED.set_by, set_at = now();
  END IF;
  PERFORM audit.write('role.set_perspective', 'tenancy', 'role', v_role,
                      jsonb_build_object('role', p_role_code, 'before', v_before, 'after', p_perspective));
END $$;

-- The signed-in user's default perspective: from their roles in this organization. When roles name
-- different perspectives, operations comes first, then technical, then management (W6-P1). Without
-- any, operations.
CREATE FUNCTION tenancy.my_default_perspective(OUT perspective text, OUT source text)
  LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, tenancy AS $$
  SELECT coalesce(x.perspective, 'operations'), CASE WHEN x.perspective IS NULL THEN 'default' ELSE 'role' END
    FROM (SELECT 1) one
    LEFT JOIN LATERAL (
      SELECT rp.perspective
        FROM tenancy.membership_role mr
        JOIN tenancy.role_perspective rp ON rp.role_id = mr.role_id AND rp.organization_id = mr.organization_id
       WHERE mr.membership_id = tenancy.current_membership_of(tenancy.current_user_id())
         AND mr.organization_id = tenancy.current_org()
       ORDER BY array_position(ARRAY['operations', 'technical', 'management'], rp.perspective)
       LIMIT 1) x ON true
$$;

DO $$
DECLARE f text;
BEGIN
  FOREACH f IN ARRAY ARRAY['tenancy.set_role_perspective(text,text)', 'tenancy.my_default_perspective()'] LOOP
    EXECUTE format('ALTER FUNCTION %s OWNER TO mdms_definer', f);
    EXECUTE format('REVOKE ALL ON FUNCTION %s FROM PUBLIC', f);
  END LOOP;
END $$;
GRANT EXECUTE ON FUNCTION tenancy.set_role_perspective(text, text), tenancy.my_default_perspective() TO mdms_app;
