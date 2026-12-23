-- R3 Inventory & Supplies (D-85): where meters that are not installed are kept, and how many of each supply there are.
-- Movements are never changed: a wrong one is put right by another. Installed meters are not in stock, and that is
-- read from the installation record, so stock never says something different about the same meter.
CREATE TABLE ops.stock_location (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  organization_id uuid NOT NULL REFERENCES tenancy.organization(id),
  name text NOT NULL CHECK (length(trim(name)) > 0),
  kind text NOT NULL DEFAULT 'store' CHECK (kind IN ('store', 'vehicle', 'person', 'other')),
  active boolean NOT NULL DEFAULT true,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (organization_id, id),
  CONSTRAINT stock_location_name UNIQUE (organization_id, name)
);
CREATE TRIGGER stock_location_update BEFORE UPDATE ON ops.stock_location
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only('name', 'kind', 'active');

-- Meters, one by one ---------------------------------------------------------------------------------------
CREATE TABLE ops.meter_movement (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  organization_id uuid NOT NULL REFERENCES tenancy.organization(id),
  meter_id uuid NOT NULL REFERENCES registry.meter(id),
  action text NOT NULL CHECK (action IN ('placed', 'retired')),
  location_id uuid NULL,                                        -- where the meter is after it
  moved_at timestamptz NOT NULL,
  reference text NULL,                                          -- delivery note, order or job number
  note text NULL,
  recorded_at timestamptz NOT NULL DEFAULT now(),
  recorded_by uuid NULL REFERENCES tenancy.app_user(id),
  FOREIGN KEY (organization_id, location_id) REFERENCES ops.stock_location(organization_id, id),
  CHECK ((action = 'placed') = (location_id IS NOT NULL)),
  CONSTRAINT retired_needs_reason CHECK (action <> 'retired' OR length(trim(note)) > 0)
);
CREATE INDEX meter_movement_latest ON ops.meter_movement (organization_id, meter_id, moved_at DESC, id DESC);

CREATE FUNCTION ops.meter_movement_new() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE last ops.meter_movement;
BEGIN
  PERFORM pg_advisory_xact_lock(hashtextextended('meter_movement:' || NEW.meter_id, 0));
  IF NEW.moved_at > now() + interval '10 minutes' THEN
    RAISE EXCEPTION 'moved_in_future: a movement cannot be in the future' USING ERRCODE = 'check_violation';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM registry.meter_custody c WHERE c.meter_id = NEW.meter_id
                    AND c.organization_id = NEW.organization_id AND c.valid_during @> NEW.moved_at) THEN
    RAISE EXCEPTION 'meter_not_held: the meter was not in the organization''s custody then' USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  SELECT * INTO last FROM ops.meter_movement m WHERE m.organization_id = NEW.organization_id AND m.meter_id = NEW.meter_id
   ORDER BY m.moved_at DESC, m.id DESC LIMIT 1;
  IF last.action = 'retired' THEN
    RAISE EXCEPTION 'meter_retired: a retired meter does not move again' USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  IF last.moved_at > NEW.moved_at THEN
    RAISE EXCEPTION 'moved_before_last: a later movement is already recorded' USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  -- Anywhere the meter may still have been installed at that time, or was installed after it.
  IF EXISTS (SELECT 1 FROM client.meter_installation i WHERE i.meter_id = NEW.meter_id AND i.superseded_by IS NULL
                AND (upper_inf(i.occupancy) OR upper(i.occupancy) > NEW.moved_at)) THEN
    RAISE EXCEPTION 'meter_installed: record the removal first' USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  IF NEW.location_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM ops.stock_location l WHERE l.id = NEW.location_id AND l.active) THEN
    RAISE EXCEPTION 'location_closed: that place is no longer used' USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER meter_movement_new BEFORE INSERT ON ops.meter_movement FOR EACH ROW EXECUTE FUNCTION ops.meter_movement_new();
CREATE TRIGGER meter_movement_immutable BEFORE UPDATE ON ops.meter_movement FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only();

-- A retired meter is not installed again. (Correcting an installation from before it was retired stays possible.)
CREATE FUNCTION client.refuse_retired_meter() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  PERFORM pg_advisory_xact_lock(hashtextextended('meter_movement:' || NEW.meter_id, 0));
  IF EXISTS (SELECT 1 FROM ops.meter_movement m WHERE m.organization_id = NEW.organization_id AND m.meter_id = NEW.meter_id
                AND m.action = 'retired' AND (NEW.removed_latest IS NULL OR NEW.removed_latest > m.moved_at)) THEN
    RAISE EXCEPTION 'meter_retired: a retired meter cannot be installed' USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER meter_installation_not_retired BEFORE INSERT ON client.meter_installation
  FOR EACH ROW EXECUTE FUNCTION client.refuse_retired_meter();

-- Where each meter in custody is now. A meter removed from a site is 'unplaced' until someone says where it went.
CREATE VIEW ops.meter_stock WITH (security_invoker = true) AS
SELECT c.organization_id, c.meter_id, c.meter_number, m.moved_at, m.reference, m.note,
       CASE WHEN m.action = 'retired' THEN 'retired'
            WHEN i.meter_id IS NOT NULL AND (upper_inf(i.occupancy) OR upper(i.occupancy) > now()) THEN 'installed'
            WHEN m.action = 'placed' AND (i.meter_id IS NULL OR m.moved_at >= upper(i.occupancy)) THEN 'in_stock'
            ELSE 'unplaced' END AS state,
       CASE WHEN m.action = 'placed' AND (i.meter_id IS NULL OR (NOT upper_inf(i.occupancy) AND m.moved_at >= upper(i.occupancy)))
            THEN m.location_id END AS location_id,
       CASE WHEN NOT upper_inf(i.occupancy) THEN upper(i.occupancy) END AS removed_at
  FROM registry.meter_custody c
  LEFT JOIN LATERAL (SELECT * FROM ops.meter_movement x WHERE x.organization_id = c.organization_id AND x.meter_id = c.meter_id
                      ORDER BY x.moved_at DESC, x.id DESC LIMIT 1) m ON true
  LEFT JOIN LATERAL (SELECT x.meter_id, x.occupancy FROM client.meter_installation x
                      WHERE x.organization_id = c.organization_id AND x.meter_id = c.meter_id AND x.superseded_by IS NULL
                      ORDER BY upper_inf(x.occupancy) DESC, upper(x.occupancy) DESC LIMIT 1) i ON true
 WHERE c.valid_during @> now();

-- Supplies, counted ----------------------------------------------------------------------------------------
CREATE TABLE ops.supply_item (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  organization_id uuid NOT NULL REFERENCES tenancy.organization(id),
  name text NOT NULL CHECK (length(trim(name)) > 0),
  unit text NOT NULL CHECK (length(trim(unit)) > 0),            -- pieces, metres, rolls: the organization's own word
  reorder_at ops.exact_decimal NULL CHECK (reorder_at >= 0),
  active boolean NOT NULL DEFAULT true,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (organization_id, id),
  CONSTRAINT supply_item_name UNIQUE (organization_id, name)
);
CREATE TRIGGER supply_item_update BEFORE UPDATE ON ops.supply_item
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only('name', 'reorder_at', 'active');

CREATE TABLE ops.supply_movement (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  organization_id uuid NOT NULL REFERENCES tenancy.organization(id),
  item_id uuid NOT NULL,
  location_id uuid NOT NULL,
  action text NOT NULL CHECK (action IN ('received', 'used', 'moved', 'counted')),
  quantity ops.exact_decimal NOT NULL,                          -- what it adds to, or takes from, that place
  transfer_id uuid NULL,                                        -- both halves of one move carry the same
  reference text NULL,
  note text NULL,
  recorded_at timestamptz NOT NULL DEFAULT now(),
  recorded_by uuid NULL REFERENCES tenancy.app_user(id),
  FOREIGN KEY (organization_id, item_id) REFERENCES ops.supply_item(organization_id, id),
  FOREIGN KEY (organization_id, location_id) REFERENCES ops.stock_location(organization_id, id),
  CHECK ((action = 'moved') = (transfer_id IS NOT NULL)),
  CHECK (CASE action WHEN 'received' THEN quantity > 0 WHEN 'used' THEN quantity < 0 WHEN 'moved' THEN quantity <> 0 ELSE true END)
);
CREATE INDEX ON ops.supply_movement (organization_id, item_id, location_id);

-- What a place holds of an item. Locks the item, so nobody else changes it until this transaction ends.
CREATE FUNCTION ops.supply_on_hand(p_item uuid, p_location uuid) RETURNS numeric LANGUAGE plpgsql AS $$
BEGIN
  PERFORM pg_advisory_xact_lock(hashtextextended('supply:' || p_item, 0));
  RETURN (SELECT coalesce(sum(quantity), 0) FROM ops.supply_movement WHERE item_id = p_item AND location_id = p_location);
END $$;

CREATE FUNCTION ops.supply_movement_new() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF ops.supply_on_hand(NEW.item_id, NEW.location_id) + NEW.quantity < 0 THEN
    RAISE EXCEPTION 'not_enough_supply: that place does not hold so many' USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  IF NEW.quantity > 0 AND NOT EXISTS (SELECT 1 FROM ops.stock_location l WHERE l.id = NEW.location_id AND l.active) THEN
    RAISE EXCEPTION 'location_closed: that place is no longer used' USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER supply_movement_new BEFORE INSERT ON ops.supply_movement FOR EACH ROW EXECUTE FUNCTION ops.supply_movement_new();
CREATE TRIGGER supply_movement_immutable BEFORE UPDATE ON ops.supply_movement FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only();

GRANT SELECT ON ops.stock_location, ops.meter_movement, ops.meter_stock, ops.supply_item, ops.supply_movement TO mdms_app, mdms_readonly;
GRANT INSERT ON ops.stock_location, ops.meter_movement, ops.supply_item, ops.supply_movement TO mdms_app;
GRANT UPDATE ON ops.stock_location, ops.supply_item TO mdms_app;
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['ops.stock_location', 'ops.meter_movement', 'ops.supply_item', 'ops.supply_movement'] LOOP
    PERFORM ops.enable_rls(t::regclass);
    EXECUTE format('CREATE POLICY tenant_read ON %s FOR SELECT USING (organization_id = (SELECT tenancy.current_org()))', t);
    EXECUTE format('CREATE POLICY tenant_insert ON %s FOR INSERT WITH CHECK (organization_id = (SELECT tenancy.current_org()) '
                   'AND tenancy.has_permission(''meter.register''))', t);
  END LOOP;
  FOREACH t IN ARRAY ARRAY['ops.stock_location', 'ops.supply_item'] LOOP
    EXECUTE format('CREATE POLICY tenant_update ON %s FOR UPDATE USING (organization_id = (SELECT tenancy.current_org()) '
                   'AND tenancy.has_permission(''meter.register'')) WITH CHECK (organization_id = (SELECT tenancy.current_org()))', t);
  END LOOP;
END $$;
