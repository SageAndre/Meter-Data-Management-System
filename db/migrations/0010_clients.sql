-- Client view stage, step 1 (design v0.1, CV-P1, CV-P12): clients, sites, measurement points,
-- meter positions and meter installations. Entities as in relational model v0.3.1.
-- Client type is data (a label), never a branch in logic.

CREATE SCHEMA client;

INSERT INTO tenancy.permission (code) VALUES ('client.view'), ('client.manage'), ('installation.manage');

CREATE TABLE client.customer (
  id uuid PRIMARY KEY DEFAULT uuidv7() CHECK (id <> ops.global_sentinel()),
  organization_id uuid NOT NULL REFERENCES tenancy.organization(id),
  name text NOT NULL CHECK (length(trim(name)) > 0),
  customer_type text NOT NULL CHECK (customer_type ~ '^[a-z0-9][a-z0-9_-]{0,63}$'),   -- free vocabulary per organization
  reference text NULL,
  status text NOT NULL DEFAULT 'active' CHECK (status IN ('active','inactive')),
  created_at timestamptz NOT NULL DEFAULT now(),
  created_by uuid NULL REFERENCES tenancy.app_user(id),
  UNIQUE (organization_id, id),
  UNIQUE (organization_id, name)
);
CREATE TRIGGER customer_update BEFORE UPDATE ON client.customer
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only('name', 'customer_type', 'reference', 'status');

CREATE TABLE client.site (
  id uuid PRIMARY KEY DEFAULT uuidv7() CHECK (id <> ops.global_sentinel()),
  organization_id uuid NOT NULL REFERENCES tenancy.organization(id),
  name text NOT NULL CHECK (length(trim(name)) > 0),
  address text NULL,
  latitude numeric(9,6) NULL CHECK (latitude BETWEEN -90 AND 90),
  longitude numeric(9,6) NULL CHECK (longitude BETWEEN -180 AND 180),
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (organization_id, id)
);
CREATE TRIGGER site_update BEFORE UPDATE ON client.site
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only('name', 'address', 'latitude', 'longitude');

-- CV-P1: which client a site belongs to, over time. A site moves without rewriting history.
CREATE TABLE client.customer_site (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  organization_id uuid NOT NULL,
  customer_id uuid NOT NULL,
  site_id uuid NOT NULL,
  valid_during ops.period NOT NULL,
  recorded_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (organization_id, id),
  FOREIGN KEY (organization_id, customer_id) REFERENCES client.customer(organization_id, id),
  FOREIGN KEY (organization_id, site_id) REFERENCES client.site(organization_id, id),
  UNIQUE (site_id, valid_during WITHOUT OVERLAPS)               -- one client per site at a time
);
CREATE TRIGGER customer_site_close BEFORE UPDATE ON client.customer_site
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only('valid_during');
CREATE TRIGGER customer_site_close_once BEFORE UPDATE ON client.customer_site
  FOR EACH ROW EXECUTE FUNCTION ops.close_period_once();

-- A metering location, independent of which meter is there. Purpose is data.
CREATE TABLE client.measurement_point (
  id uuid PRIMARY KEY DEFAULT uuidv7() CHECK (id <> ops.global_sentinel()),
  organization_id uuid NOT NULL,
  site_id uuid NOT NULL,
  name text NOT NULL CHECK (length(trim(name)) > 0),
  purpose text NOT NULL CHECK (purpose ~ '^[a-z0-9][a-z0-9_-]{0,63}$'),  -- e.g. utility_supply, bulk_supply, zone, unit, check
  is_third_party boolean NOT NULL DEFAULT false,                       -- e.g. the utility's supply meter (CV-P3)
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (organization_id, id),
  UNIQUE (organization_id, site_id, name),
  FOREIGN KEY (organization_id, site_id) REFERENCES client.site(organization_id, id)
);
CREATE TRIGGER measurement_point_update BEFORE UPDATE ON client.measurement_point
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only('name', 'purpose');

CREATE TABLE client.meter_position (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  organization_id uuid NOT NULL,
  measurement_point_id uuid NOT NULL,
  channel text NOT NULL DEFAULT 'primary',
  description text NULL,
  UNIQUE (organization_id, id),
  UNIQUE (measurement_point_id, channel),
  FOREIGN KEY (organization_id, measurement_point_id) REFERENCES client.measurement_point(organization_id, id)
);
CREATE TRIGGER meter_position_update BEFORE UPDATE ON client.meter_position
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only('description');

-- Which meter is at which position over time. Uncertain times use earliest/latest bounds (v0.3.1);
-- reported dates are kept as reported. Corrections are new rows that supersede the old one.
CREATE TABLE client.meter_installation (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  organization_id uuid NOT NULL,
  meter_id uuid NOT NULL REFERENCES registry.meter(id),
  meter_position_id uuid NOT NULL,
  installed_earliest timestamptz NOT NULL,
  installed_latest timestamptz NOT NULL,
  removed_earliest timestamptz NULL,
  removed_latest timestamptz NULL,
  reported_installed text NULL,
  reported_removed text NULL,
  removal_reason text NULL,
  recorded_at timestamptz NOT NULL DEFAULT now(),
  recorded_by uuid NULL REFERENCES tenancy.app_user(id),
  corrects_id uuid NULL UNIQUE REFERENCES client.meter_installation(id),
  superseded_by uuid NULL REFERENCES client.meter_installation(id) DEFERRABLE INITIALLY DEFERRED,
  -- The widest span the meter may have been there: used for overlap protection.
  occupancy tstzrange NOT NULL GENERATED ALWAYS AS
    (tstzrange(installed_earliest, removed_latest, '[)')) STORED,
  UNIQUE (organization_id, id),
  FOREIGN KEY (organization_id, meter_position_id) REFERENCES client.meter_position(organization_id, id),
  CHECK (installed_earliest <= installed_latest),
  CHECK ((removed_earliest IS NULL) = (removed_latest IS NULL)),
  CHECK (removed_earliest IS NULL OR (removed_earliest <= removed_latest AND installed_latest <= removed_earliest)),
  -- A meter is in one position at a time; a position holds one meter at a time.
  EXCLUDE USING gist (meter_id WITH =, occupancy WITH &&) WHERE (superseded_by IS NULL),
  EXCLUDE USING gist (meter_position_id WITH =, occupancy WITH &&) WHERE (superseded_by IS NULL)
);
CREATE INDEX meter_installation_position ON client.meter_installation (meter_position_id, installed_earliest)
  WHERE superseded_by IS NULL;

-- Only removal (set once) and supersession may change.
CREATE FUNCTION client.installation_guard() RETURNS trigger
  LANGUAGE plpgsql AS $$
BEGIN
  IF (to_jsonb(OLD) - ARRAY['removed_earliest','removed_latest','reported_removed','removal_reason','superseded_by','occupancy'])
     IS DISTINCT FROM (to_jsonb(NEW) - ARRAY['removed_earliest','removed_latest','reported_removed','removal_reason','superseded_by','occupancy']) THEN
    RAISE EXCEPTION 'immutable_row: meter_installation allows only removal and supersession'
      USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  IF OLD.removed_earliest IS NOT NULL AND (NEW.removed_earliest, NEW.removed_latest, NEW.reported_removed, NEW.removal_reason)
       IS DISTINCT FROM (OLD.removed_earliest, OLD.removed_latest, OLD.reported_removed, OLD.removal_reason) THEN
    RAISE EXCEPTION 'removal_set_once: correct a recorded removal with a superseding installation row'
      USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  -- Supersession is set once, and only to the row that corrects this one. The sentinel is a
  -- transient marker inside correct_installation; the deferred foreign key rejects it at commit.
  IF OLD.superseded_by IS NOT NULL AND OLD.superseded_by <> ops.global_sentinel()
     AND NEW.superseded_by IS DISTINCT FROM OLD.superseded_by THEN
    RAISE EXCEPTION 'superseded_once' USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  IF NEW.superseded_by IS DISTINCT FROM OLD.superseded_by AND NEW.superseded_by <> ops.global_sentinel()
     AND NOT EXISTS (SELECT 1 FROM client.meter_installation r WHERE r.id = NEW.superseded_by AND r.corrects_id = OLD.id) THEN
    RAISE EXCEPTION 'superseded_by_must_correct: the superseding row must name this row in corrects_id'
      USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER meter_installation_guard BEFORE UPDATE ON client.meter_installation
  FOR EACH ROW EXECUTE FUNCTION client.installation_guard();

-- The meter must be in this organization's custody for the whole time it may have been installed.
CREATE FUNCTION client.installation_custody_check() RETURNS trigger
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, registry, client AS $$
BEGIN
  -- Custody rows may be adjacent (the meter left and came back); their union must cover the period.
  IF NEW.superseded_by IS NULL AND NOT coalesce((
       SELECT range_agg(c.valid_during) @> NEW.occupancy FROM registry.meter_custody c
        WHERE c.meter_id = NEW.meter_id AND c.organization_id = NEW.organization_id), false) THEN
    RAISE EXCEPTION 'meter_not_in_custody: the meter is not in this organization''s custody for the whole installation period'
      USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  RETURN NEW;
END $$;
ALTER FUNCTION client.installation_custody_check() OWNER TO mdms_definer;
CREATE CONSTRAINT TRIGGER meter_installation_custody AFTER INSERT OR UPDATE ON client.meter_installation
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION client.installation_custody_check();

-- Correct an installation atomically: the replacement row is inserted and the old one superseded.
CREATE FUNCTION client.correct_installation(p_old uuid, p_new jsonb) RETURNS uuid
  LANGUAGE plpgsql AS $$
DECLARE o client.meter_installation; v uuid;
BEGIN
  SELECT * INTO o FROM client.meter_installation WHERE id = p_old AND superseded_by IS NULL FOR UPDATE;
  IF o.id IS NULL THEN RAISE EXCEPTION 'installation_not_current'; END IF;
  UPDATE client.meter_installation SET superseded_by = ops.global_sentinel() WHERE id = p_old;
  INSERT INTO client.meter_installation (organization_id, meter_id, meter_position_id, installed_earliest,
      installed_latest, removed_earliest, removed_latest, reported_installed, reported_removed, removal_reason,
      recorded_by, corrects_id)
  VALUES (o.organization_id, coalesce((p_new->>'meter_id')::uuid, o.meter_id),
      coalesce((p_new->>'meter_position_id')::uuid, o.meter_position_id),
      coalesce((p_new->>'installed_earliest')::timestamptz, o.installed_earliest),
      coalesce((p_new->>'installed_latest')::timestamptz, o.installed_latest),
      CASE WHEN p_new ? 'removed_earliest' THEN (p_new->>'removed_earliest')::timestamptz ELSE o.removed_earliest END,
      CASE WHEN p_new ? 'removed_latest' THEN (p_new->>'removed_latest')::timestamptz ELSE o.removed_latest END,
      coalesce(p_new->>'reported_installed', o.reported_installed),
      CASE WHEN p_new ? 'reported_removed' THEN p_new->>'reported_removed' ELSE o.reported_removed END,
      CASE WHEN p_new ? 'removal_reason' THEN p_new->>'removal_reason' ELSE o.removal_reason END,
      tenancy.current_user_id(), p_old)
  RETURNING id INTO v;
  UPDATE client.meter_installation SET superseded_by = v WHERE id = p_old;
  RETURN v;
END $$;

-- Privileges and row-level security (Stage 1a pattern).
GRANT USAGE ON SCHEMA client TO mdms_app, mdms_readonly, mdms_definer;
GRANT SELECT ON ALL TABLES IN SCHEMA client TO mdms_app, mdms_readonly, mdms_definer;
GRANT INSERT, UPDATE ON client.customer, client.site, client.customer_site, client.measurement_point,
                        client.meter_position, client.meter_installation TO mdms_app;
GRANT EXECUTE ON FUNCTION client.correct_installation(uuid, jsonb) TO mdms_app;
GRANT SELECT ON registry.meter_custody TO mdms_definer;

DO $$
DECLARE t text; perm text;
BEGIN
  FOREACH t IN ARRAY ARRAY['client.customer','client.site','client.customer_site','client.measurement_point',
                           'client.meter_position','client.meter_installation'] LOOP
    perm := CASE WHEN t = 'client.meter_installation' THEN 'installation.manage' ELSE 'client.manage' END;
    PERFORM ops.enable_rls(t::regclass);
    EXECUTE format('CREATE POLICY tenant_read ON %s FOR SELECT USING (organization_id = (SELECT tenancy.current_org()))', t);
    EXECUTE format('CREATE POLICY tenant_insert ON %s FOR INSERT WITH CHECK (organization_id = (SELECT tenancy.current_org()) '
                   'AND tenancy.has_permission(%L))', t, perm);
    EXECUTE format('CREATE POLICY tenant_update ON %s FOR UPDATE USING (organization_id = (SELECT tenancy.current_org()) '
                   'AND tenancy.has_permission(%L)) WITH CHECK (organization_id = (SELECT tenancy.current_org()))', t, perm);
  END LOOP;
END $$;

-- Which client a meter belongs to at a time: installed at a measurement point of one of the
-- client's sites (CV-P1). Definite only where the time is outside installation uncertainty.
CREATE VIEW client.meter_assignment WITH (security_invoker = true) AS
SELECT i.organization_id, i.id AS installation_id, i.meter_id, mp.id AS measurement_point_id, mp.site_id,
       cs.customer_id, i.installed_earliest, i.installed_latest, i.removed_earliest, i.removed_latest,
       tstzrange(i.installed_latest, i.removed_earliest, '[)') AS definite_during,
       i.occupancy AS possible_during, cs.valid_during AS site_owned_during
  FROM client.meter_installation i
  JOIN client.meter_position p ON p.id = i.meter_position_id
  JOIN client.measurement_point mp ON mp.id = p.measurement_point_id
  JOIN client.customer_site cs ON cs.site_id = mp.site_id AND cs.valid_during && i.occupancy
 WHERE i.superseded_by IS NULL;
GRANT SELECT ON client.meter_assignment TO mdms_app, mdms_readonly;
