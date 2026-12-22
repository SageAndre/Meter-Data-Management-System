-- N4 (D-84): wider infrastructure on the map. Where a gateway is installed is not where any meter is, and a
-- site's boundary is not a meter's position: each has its own record.

-- Append-only like installation_location: a new row replaces the one it names, with a reason. A gateway is
-- known by its network-server reference, as in ingest.gateway_reception; the name is the organization's own.
CREATE TABLE client.gateway_place (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  organization_id uuid NOT NULL REFERENCES tenancy.organization(id),
  gateway_ref text NOT NULL CHECK (length(trim(gateway_ref)) > 0),
  name text NULL CHECK (length(trim(name)) > 0),
  latitude numeric(9,6) NOT NULL CHECK (latitude BETWEEN -90 AND 90),
  longitude numeric(9,6) NOT NULL CHECK (longitude BETWEEN -180 AND 180),
  captured_at timestamptz NOT NULL,
  captured_by text NOT NULL CHECK (length(trim(captured_by)) > 0),
  capture_method text NOT NULL CHECK (capture_method IN ('device', 'manual')),
  accuracy_m numeric(8,1) NULL CHECK (accuracy_m >= 0),
  replaces_id uuid NULL,
  replace_reason text NULL,
  recorded_at timestamptz NOT NULL DEFAULT now(),
  recorded_by uuid NULL REFERENCES tenancy.app_user(id),
  UNIQUE (organization_id, gateway_ref, id),
  FOREIGN KEY (organization_id, gateway_ref, replaces_id) REFERENCES client.gateway_place(organization_id, gateway_ref, id),
  CONSTRAINT gateway_place_replaced_once UNIQUE (replaces_id),
  CONSTRAINT gateway_place_reason CHECK ((replaces_id IS NULL) = (replace_reason IS NULL)),
  CONSTRAINT gateway_place_not_null_island CHECK (latitude <> 0 OR longitude <> 0),
  CONSTRAINT gateway_place_not_future CHECK (captured_at <= recorded_at + interval '10 minutes')
);
CREATE UNIQUE INDEX gateway_place_first ON client.gateway_place (organization_id, gateway_ref) WHERE replaces_id IS NULL;

CREATE VIEW client.gateway_current_place WITH (security_invoker = true) AS
SELECT g.* FROM client.gateway_place g
 WHERE NOT EXISTS (SELECT 1 FROM client.gateway_place n WHERE n.replaces_id = g.id);

GRANT SELECT ON client.gateway_place, client.gateway_current_place TO mdms_app, mdms_readonly;
GRANT INSERT ON client.gateway_place TO mdms_app;
SELECT ops.enable_rls('client.gateway_place');
CREATE POLICY tenant_read ON client.gateway_place FOR SELECT USING (organization_id = (SELECT tenancy.current_org()));
CREATE POLICY tenant_insert ON client.gateway_place FOR INSERT
  WITH CHECK (organization_id = (SELECT tenancy.current_org()) AND tenancy.has_permission('integration.manage'));

-- A site's boundary: its corners in order as [[latitude, longitude], ...], not repeating the first.
CREATE FUNCTION client.is_boundary(p jsonb) RETURNS boolean LANGUAGE plpgsql IMMUTABLE AS $$
DECLARE c jsonb;
BEGIN
  IF p IS NULL THEN RETURN true; END IF;
  IF jsonb_typeof(p) <> 'array' THEN RETURN false; END IF;
  IF jsonb_array_length(p) NOT BETWEEN 3 AND 500 THEN RETURN false; END IF;
  FOR c IN SELECT * FROM jsonb_array_elements(p) LOOP
    IF jsonb_typeof(c) <> 'array' THEN RETURN false; END IF;
    IF jsonb_array_length(c) <> 2 OR jsonb_typeof(c->0) <> 'number'
       OR jsonb_typeof(c->1) <> 'number' THEN RETURN false; END IF;
    IF (c->>0)::numeric NOT BETWEEN -90 AND 90 OR (c->>1)::numeric NOT BETWEEN -180 AND 180 THEN RETURN false; END IF;
  END LOOP;
  RETURN true;
END $$;
ALTER TABLE client.site ADD COLUMN boundary jsonb NULL CONSTRAINT site_boundary_valid CHECK (client.is_boundary(boundary));
DROP TRIGGER site_update ON client.site;
CREATE TRIGGER site_update BEFORE UPDATE ON client.site
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only('name', 'address', 'latitude', 'longitude', 'boundary');
