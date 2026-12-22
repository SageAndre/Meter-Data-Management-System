-- N2 (D-83): where a meter is physically installed belongs to the installation, not to the meter. Moving a
-- meter creates a new installation with its own coordinates; the earlier ones stay with the earlier record.
-- Rows are never changed. Better coordinates are a new row that names the one it replaces, with a reason.
-- (0024 is the uplink history import, on its own branch.)

CREATE TABLE client.installation_location (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  organization_id uuid NOT NULL,
  installation_id uuid NOT NULL,
  latitude numeric(9,6) NOT NULL CHECK (latitude BETWEEN -90 AND 90),
  longitude numeric(9,6) NOT NULL CHECK (longitude BETWEEN -180 AND 180),
  captured_at timestamptz NOT NULL,
  captured_by text NOT NULL CHECK (length(trim(captured_by)) > 0),      -- the technician, who may have no account here
  capture_method text NOT NULL CHECK (capture_method IN ('device', 'manual')),
  accuracy_m numeric(8,1) NULL CHECK (accuracy_m >= 0),                 -- radius in metres; null = not known
  replaces_id uuid NULL,
  replace_reason text NULL,
  carried_from_id uuid NULL,                                            -- kept when the installation record is corrected
  recorded_at timestamptz NOT NULL DEFAULT now(),
  recorded_by uuid NULL REFERENCES tenancy.app_user(id),
  UNIQUE (organization_id, id),
  UNIQUE (installation_id, id),
  FOREIGN KEY (organization_id, installation_id) REFERENCES client.meter_installation(organization_id, id),
  CONSTRAINT installation_location_replaces_fk FOREIGN KEY (installation_id, replaces_id)
    REFERENCES client.installation_location(installation_id, id),       -- only a location of the same installation
  FOREIGN KEY (organization_id, carried_from_id) REFERENCES client.installation_location(organization_id, id),
  -- One unbroken chain per installation: one first location, each replaced at most once.
  CONSTRAINT installation_location_replaced_once UNIQUE (replaces_id),
  CONSTRAINT installation_location_reason CHECK ((replaces_id IS NULL) = (replace_reason IS NULL)),
  CONSTRAINT installation_location_not_null_island CHECK (latitude <> 0 OR longitude <> 0),
  CONSTRAINT installation_location_not_future CHECK (captured_at <= recorded_at + interval '10 minutes')
);
CREATE UNIQUE INDEX installation_location_first ON client.installation_location (installation_id) WHERE replaces_id IS NULL;

-- The location that stands now for each installation.
CREATE VIEW client.installation_current_location WITH (security_invoker = true) AS
SELECT l.* FROM client.installation_location l
 WHERE NOT EXISTS (SELECT 1 FROM client.installation_location n WHERE n.replaces_id = l.id);

-- Correcting an installation record (its dates, or which meter it was) does not move the place: the new
-- row starts with the location the old one had.
CREATE FUNCTION client.carry_installation_location() RETURNS trigger
  LANGUAGE plpgsql SET search_path = pg_catalog, client AS $$
BEGIN
  INSERT INTO client.installation_location (organization_id, installation_id, latitude, longitude, captured_at,
         captured_by, capture_method, accuracy_m, carried_from_id, recorded_by)
  SELECT NEW.organization_id, NEW.id, l.latitude, l.longitude, l.captured_at, l.captured_by, l.capture_method,
         l.accuracy_m, l.id, l.recorded_by
    FROM client.installation_current_location l WHERE l.installation_id = NEW.corrects_id;
  RETURN NULL;
END $$;
CREATE TRIGGER meter_installation_carry_location AFTER INSERT ON client.meter_installation
  FOR EACH ROW WHEN (NEW.corrects_id IS NOT NULL) EXECUTE FUNCTION client.carry_installation_location();

GRANT SELECT ON client.installation_location, client.installation_current_location TO mdms_app, mdms_readonly;
GRANT INSERT ON client.installation_location TO mdms_app;                -- no UPDATE or DELETE for anyone at run time
SELECT ops.enable_rls('client.installation_location');
CREATE POLICY tenant_read ON client.installation_location FOR SELECT
  USING (organization_id = (SELECT tenancy.current_org()));
CREATE POLICY tenant_insert ON client.installation_location FOR INSERT
  WITH CHECK (organization_id = (SELECT tenancy.current_org()) AND tenancy.has_permission('installation.manage'));
