-- Client workspace and meter profile (2026-12-22, product owner's choice "Yes, clients and meter profile").
--
-- 1. Client categories. Staff group clients as Domestic (residential) or Business (malls, schools, ...).
--    A category sits above the free client type label. Categories belong to each organization, so it can
--    rename them or add its own: the product is not built around one kind of client.
-- 2. Meter history from the audit trail, readable only through a function that limits it to one meter
--    in the caller's custody (the audit log itself stays insert-only for the application role).

-- ---------------------------------------------------------------------------
-- 1. Client categories
-- ---------------------------------------------------------------------------
CREATE TABLE client.customer_category (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  organization_id uuid NOT NULL REFERENCES tenancy.organization(id),
  code text NOT NULL CHECK (code ~ '^[a-z0-9][a-z0-9_-]{0,63}$'),
  name text NOT NULL CHECK (length(trim(name)) > 0),
  display_order integer NOT NULL DEFAULT 100,
  active boolean NOT NULL DEFAULT true,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (organization_id, id),
  UNIQUE (organization_id, code)
);
CREATE TRIGGER customer_category_update BEFORE UPDATE ON client.customer_category
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only('name', 'display_order', 'active');

SELECT ops.enable_rls('client.customer_category');
CREATE POLICY tenant_read ON client.customer_category FOR SELECT
  USING (organization_id = (SELECT tenancy.current_org()));
CREATE POLICY tenant_insert ON client.customer_category FOR INSERT
  WITH CHECK (organization_id = (SELECT tenancy.current_org()) AND tenancy.has_permission('client.manage'));
CREATE POLICY tenant_update ON client.customer_category FOR UPDATE
  USING (organization_id = (SELECT tenancy.current_org()) AND tenancy.has_permission('client.manage'))
  WITH CHECK (organization_id = (SELECT tenancy.current_org()));
GRANT SELECT, INSERT, UPDATE ON client.customer_category TO mdms_app;
GRANT SELECT ON client.customer_category TO mdms_readonly, mdms_definer;

-- Every organization starts with Domestic and Business; it may rename them, hide them or add more.
CREATE FUNCTION client.seed_default_categories() RETURNS trigger
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, client AS $$
BEGIN
  INSERT INTO client.customer_category (organization_id, code, name, display_order)
  VALUES (NEW.id, 'domestic', 'Domestic', 10), (NEW.id, 'business', 'Business', 20)
  ON CONFLICT DO NOTHING;
  RETURN NEW;
END $$;
ALTER FUNCTION client.seed_default_categories() OWNER TO mdms_definer;
GRANT INSERT ON client.customer_category TO mdms_definer;
CREATE TRIGGER organization_default_categories AFTER INSERT ON tenancy.organization
  FOR EACH ROW EXECUTE FUNCTION client.seed_default_categories();

INSERT INTO client.customer_category (organization_id, code, name, display_order)
SELECT o.id, d.code, d.name, d.ord
  FROM tenancy.organization o
  CROSS JOIN (VALUES ('domestic', 'Domestic', 10), ('business', 'Business', 20)) AS d(code, name, ord)
ON CONFLICT DO NOTHING;

-- A client may have a category (existing clients have none until someone sets it).
ALTER TABLE client.customer ADD COLUMN category_id uuid NULL;
ALTER TABLE client.customer ADD FOREIGN KEY (organization_id, category_id)
  REFERENCES client.customer_category (organization_id, id);
DROP TRIGGER customer_update ON client.customer;
CREATE TRIGGER customer_update BEFORE UPDATE ON client.customer
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only('name', 'customer_type', 'reference', 'status', 'category_id');

-- ---------------------------------------------------------------------------
-- 2. Meter history from the audit trail
-- ---------------------------------------------------------------------------
-- Audit entries about one meter and the records that hang off it (its communication links, devices,
-- identities and installations), with who recorded them. Only for a meter in the caller's custody now,
-- and only entries of the caller's organization: custody in the past is not access (v0.3.1).
CREATE FUNCTION client.meter_audit(p_meter uuid)
  RETURNS TABLE (recorded_at timestamptz, occurred_at timestamptz, action text, entity_table text, entity_id uuid,
                 actor_kind text, actor_name text, after jsonb, reason text)
  LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, audit, registry, client, tenancy AS $$
DECLARE v_org uuid := tenancy.current_org();
BEGIN
  IF v_org IS NULL THEN
    RAISE EXCEPTION 'no_session' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM registry.meter_custody c
                  WHERE c.meter_id = p_meter AND c.organization_id = v_org AND c.valid_during @> now()) THEN
    RAISE EXCEPTION 'not_found' USING ERRCODE = 'no_data_found';
  END IF;
  RETURN QUERY
  WITH related AS (
    SELECT p_meter AS id
    UNION SELECT l.id FROM registry.meter_communication_link l WHERE l.meter_id = p_meter
    UNION SELECT l.communication_device_id FROM registry.meter_communication_link l WHERE l.meter_id = p_meter
    UNION SELECT di.id FROM registry.device_identity di
            JOIN registry.meter_communication_link l ON l.communication_device_id = di.communication_device_id
           WHERE l.meter_id = p_meter
    UNION SELECT i.id FROM client.meter_installation i WHERE i.meter_id = p_meter AND i.organization_id = v_org
  )
  SELECT a.recorded_at, a.occurred_at, a.action, a.entity_table, a.entity_id, a.actor_kind,
         u.display_name, a.after, a.reason
    FROM audit.audit_log a
    LEFT JOIN tenancy.app_user u ON u.id = a.actor_user_id
   WHERE a.organization_id = v_org AND a.entity_id IN (SELECT id FROM related)
   ORDER BY a.recorded_at DESC
   LIMIT 500;
END $$;
ALTER FUNCTION client.meter_audit(uuid) OWNER TO mdms_definer;
REVOKE EXECUTE ON FUNCTION client.meter_audit(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION client.meter_audit(uuid) TO mdms_app;
