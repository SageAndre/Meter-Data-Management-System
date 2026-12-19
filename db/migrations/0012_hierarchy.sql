-- Client view stage, step 3 (design v0.1 §4, CV-P2, D-42): the "feeds" hierarchy between measurement
-- points. Any depth, effective-dated, no cycles unless every relationship in the loop is documented.

CREATE TABLE client.point_relationship (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  organization_id uuid NOT NULL,
  upstream_point_id uuid NOT NULL,
  downstream_point_id uuid NOT NULL,
  valid_during ops.period NOT NULL,
  flow_direction text NOT NULL DEFAULT 'forward' CHECK (flow_direction IN ('forward','bidirectional')),
  relationship text NOT NULL DEFAULT 'supplies' CHECK (relationship IN ('supplies','partial')),
  basis text NOT NULL CHECK (basis ~ '^[a-z0-9][a-z0-9_-]{0,63}$'),   -- e.g. site_survey, drawing, installer_statement
  basis_reference text NULL,
  documented_by uuid NULL REFERENCES tenancy.app_user(id),
  cycle_exception_ref text NULL CHECK (cycle_exception_ref IS NULL OR length(trim(cycle_exception_ref)) > 0),
  recorded_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (organization_id, id),
  FOREIGN KEY (organization_id, upstream_point_id) REFERENCES client.measurement_point(organization_id, id),
  FOREIGN KEY (organization_id, downstream_point_id) REFERENCES client.measurement_point(organization_id, id),
  CHECK (upstream_point_id <> downstream_point_id),
  UNIQUE (upstream_point_id, downstream_point_id, valid_during WITHOUT OVERLAPS)
);
CREATE INDEX point_relationship_down ON client.point_relationship (downstream_point_id);
-- Layout changes close the period (once) and add a new row; nothing else changes.
CREATE TRIGGER point_relationship_close BEFORE UPDATE ON client.point_relationship
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only('valid_during');
CREATE TRIGGER point_relationship_close_once BEFORE UPDATE ON client.point_relationship
  FOR EACH ROW EXECUTE FUNCTION ops.close_period_once();

-- No cycles at any instant. A new edge u -> d closes a loop if d already reaches u through edges whose
-- periods, intersected along the path, still overlap the new edge's period. The loop is allowed only if
-- every edge in it, the new one included, carries a cycle_exception_ref. Closing a period only shrinks
-- it, so only inserts need the check. Serialised per organization so concurrent inserts can't race.
CREATE FUNCTION client.point_relationship_no_cycle() RETURNS trigger
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, client AS $$
DECLARE v_found boolean; v_limit_hit boolean;
BEGIN
  PERFORM pg_advisory_xact_lock(hashtextextended('client.point_relationship:' || NEW.organization_id::text, 0));
  WITH RECURSIVE walk(point_id, span, all_documented, path, depth) AS (
    SELECT r.downstream_point_id, r.valid_during * NEW.valid_during, r.cycle_exception_ref IS NOT NULL,
           ARRAY[NEW.downstream_point_id, r.downstream_point_id], 1
      FROM client.point_relationship r
     WHERE r.upstream_point_id = NEW.downstream_point_id AND r.valid_during && NEW.valid_during
    UNION ALL
    SELECT r.downstream_point_id, w.span * r.valid_during, w.all_documented AND r.cycle_exception_ref IS NOT NULL,
           w.path || r.downstream_point_id, w.depth + 1
      FROM walk w JOIN client.point_relationship r ON r.upstream_point_id = w.point_id
     WHERE r.valid_during && w.span AND r.downstream_point_id <> ALL (w.path)
       AND w.point_id <> NEW.upstream_point_id AND w.depth < 256
  )
  SELECT coalesce(bool_or(point_id = NEW.upstream_point_id AND (NEW.cycle_exception_ref IS NULL OR NOT all_documented)), false),
         coalesce(bool_or(depth >= 256), false)
    INTO v_found, v_limit_hit
    FROM walk;
  IF v_found THEN
    RAISE EXCEPTION 'hierarchy_cycle: this relationship would make water flow in a loop; a documented loop needs a cycle_exception_ref on every relationship in it'
      USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  IF v_limit_hit THEN
    RAISE EXCEPTION 'hierarchy_too_deep: more than 256 levels below this point' USING ERRCODE = 'program_limit_exceeded';
  END IF;
  RETURN NEW;
END $$;
ALTER FUNCTION client.point_relationship_no_cycle() OWNER TO mdms_definer;
CREATE TRIGGER point_relationship_no_cycle BEFORE INSERT ON client.point_relationship
  FOR EACH ROW EXECUTE FUNCTION client.point_relationship_no_cycle();

-- Everything below a point at an instant, with depth and the path from the root.
CREATE FUNCTION client.downstream_points(p_point uuid, p_at timestamptz DEFAULT now())
  RETURNS TABLE (point_id uuid, upstream_point_id uuid, depth integer, relationship text, flow_direction text, path uuid[])
  LANGUAGE sql STABLE SET search_path = pg_catalog, client AS $$
  WITH RECURSIVE t(downstream_point_id, upstream_point_id, depth, relationship, flow_direction, path) AS (
    SELECT r.downstream_point_id, r.upstream_point_id, 1, r.relationship, r.flow_direction,
           ARRAY[p_point, r.downstream_point_id]
      FROM client.point_relationship r
     WHERE r.upstream_point_id = p_point AND r.valid_during @> p_at
    UNION ALL
    SELECT r.downstream_point_id, r.upstream_point_id, t.depth + 1, r.relationship, r.flow_direction,
           t.path || r.downstream_point_id
      FROM t JOIN client.point_relationship r ON r.upstream_point_id = t.downstream_point_id
     WHERE r.valid_during @> p_at AND r.downstream_point_id <> ALL (t.path) AND t.depth < 256
  )
  SELECT * FROM t
$$;

GRANT SELECT, INSERT, UPDATE ON client.point_relationship TO mdms_app;
GRANT SELECT ON client.point_relationship TO mdms_readonly, mdms_definer;
GRANT EXECUTE ON FUNCTION client.downstream_points(uuid, timestamptz) TO mdms_app, mdms_readonly;
SELECT ops.enable_rls('client.point_relationship');
CREATE POLICY tenant_read ON client.point_relationship FOR SELECT USING (organization_id = (SELECT tenancy.current_org()));
CREATE POLICY tenant_insert ON client.point_relationship FOR INSERT
  WITH CHECK (organization_id = (SELECT tenancy.current_org()) AND tenancy.has_permission('client.manage'));
CREATE POLICY tenant_update ON client.point_relationship FOR UPDATE
  USING (organization_id = (SELECT tenancy.current_org()) AND tenancy.has_permission('client.manage'))
  WITH CHECK (organization_id = (SELECT tenancy.current_org()));
