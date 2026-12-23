-- History uploads: a person adds exported uplink histories (JSON files) on screen; the meters, their messages
-- and the gateways that heard them are filled in from the files. The messages take the path 0024 made for
-- history files (ingest.import_file, one per envelope format). This migration keeps what the upload itself
-- said: which devices and gateways it holds, and which meter model a kind of device is.
-- Design: docs/design/history-uploads-v0.1.md.

CREATE TABLE ingest.history_upload (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  organization_id uuid NOT NULL REFERENCES tenancy.organization(id),
  file_name text NOT NULL CHECK (length(btrim(file_name)) > 0),
  sha256 ops.sha256 NOT NULL,
  byte_size bigint NOT NULL CHECK (byte_size > 0),
  storage_uri text NOT NULL,                       -- the file exactly as uploaded
  records_total integer NOT NULL CHECK (records_total > 0),
  records_unreadable integer NOT NULL DEFAULT 0 CHECK (records_unreadable >= 0),
  report jsonb NOT NULL DEFAULT '{}',              -- what reading it removed or could not read
  uploaded_by uuid NULL REFERENCES tenancy.app_user(id) DEFAULT tenancy.current_user_id(),
  uploaded_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (organization_id, id),
  UNIQUE (organization_id, sha256)
);

CREATE TABLE ingest.history_upload_part (
  organization_id uuid NOT NULL,
  upload_id uuid NOT NULL,
  import_file_id uuid NOT NULL,
  PRIMARY KEY (upload_id, import_file_id),
  FOREIGN KEY (organization_id, upload_id) REFERENCES ingest.history_upload(organization_id, id),
  FOREIGN KEY (organization_id, import_file_id) REFERENCES ingest.import_file(organization_id, id)
);

-- A kind of device: how the network server groups it (its application) and the first six characters of its
-- DevEUI (assigned to a maker). A person says once which meter model a kind is; later files need no question.
CREATE TABLE ingest.device_kind (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  organization_id uuid NOT NULL REFERENCES tenancy.organization(id),
  source_group text NOT NULL,
  device_prefix text NOT NULL CHECK (device_prefix ~ '^[0-9A-F]{6}$'),
  meter_model_id uuid NULL REFERENCES catalog.meter_model(id),
  digits_only boolean NOT NULL DEFAULT true,       -- the serial is the digits of the device name
  decided_by uuid NULL REFERENCES tenancy.app_user(id),
  decided_at timestamptz NULL,
  UNIQUE (organization_id, id),
  UNIQUE (organization_id, source_group, device_prefix),
  CHECK ((meter_model_id IS NULL) = (decided_at IS NULL))
);

CREATE TABLE ingest.history_upload_device (
  organization_id uuid NOT NULL,
  upload_id uuid NOT NULL,
  external_device_ref text NOT NULL,
  device_name text NULL,
  kind_id uuid NOT NULL,
  formats jsonb NOT NULL,                          -- per envelope format: messages, first and last time
  messages integer NOT NULL,
  first_at timestamptz NOT NULL,
  last_at timestamptz NOT NULL,
  meter_id uuid NULL REFERENCES registry.meter(id),
  outcome text NOT NULL DEFAULT 'waiting' CHECK (outcome IN ('waiting','created','matched','problem')),
  problem text NULL,
  PRIMARY KEY (upload_id, external_device_ref),
  FOREIGN KEY (organization_id, upload_id) REFERENCES ingest.history_upload(organization_id, id),
  FOREIGN KEY (organization_id, kind_id) REFERENCES ingest.device_kind(organization_id, id),
  CHECK (outcome <> 'problem' OR problem IS NOT NULL),   -- a matched meter can carry a note (another model)
  CHECK ((outcome IN ('created','matched')) = (meter_id IS NOT NULL))
);
CREATE INDEX history_upload_device_kind ON ingest.history_upload_device (kind_id);

CREATE TABLE ingest.history_upload_gateway (
  organization_id uuid NOT NULL,
  upload_id uuid NOT NULL,
  gateway_ref text NOT NULL,
  name text NULL,
  latitude numeric(9,6) NULL,
  longitude numeric(9,6) NULL,
  receptions integer NOT NULL,
  last_at timestamptz NOT NULL,
  PRIMARY KEY (upload_id, gateway_ref),
  FOREIGN KEY (organization_id, upload_id) REFERENCES ingest.history_upload(organization_id, id)
);

CREATE TRIGGER history_upload_immutable BEFORE UPDATE ON ingest.history_upload
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only();
CREATE TRIGGER history_upload_device_update BEFORE UPDATE ON ingest.history_upload_device
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only('meter_id', 'outcome', 'problem');
CREATE TRIGGER device_kind_update BEFORE UPDATE ON ingest.device_kind
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only('meter_model_id', 'digits_only', 'decided_by', 'decided_at');

DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['ingest.history_upload', 'ingest.history_upload_part', 'ingest.device_kind',
                           'ingest.history_upload_device', 'ingest.history_upload_gateway'] LOOP
    PERFORM ops.enable_rls(t::regclass);
    EXECUTE format('CREATE POLICY tenant_read ON %s FOR SELECT USING (organization_id = (SELECT tenancy.current_org()))', t);
    EXECUTE format('CREATE POLICY tenant_insert ON %s FOR INSERT WITH CHECK (organization_id = (SELECT tenancy.current_org()) '
                   'AND tenancy.has_permission(''import.run''))', t);
    EXECUTE format('GRANT SELECT, INSERT ON %s TO mdms_app', t);
    EXECUTE format('GRANT SELECT ON %s TO mdms_readonly', t);
  END LOOP;
END $$;
GRANT UPDATE ON ingest.history_upload_device, ingest.device_kind TO mdms_app;
CREATE POLICY tenant_update ON ingest.history_upload_device FOR UPDATE
  USING (organization_id = (SELECT tenancy.current_org()) AND tenancy.has_permission('import.run'))
  WITH CHECK (organization_id = (SELECT tenancy.current_org()));
CREATE POLICY tenant_update ON ingest.device_kind FOR UPDATE
  USING (organization_id = (SELECT tenancy.current_org()) AND tenancy.has_permission('meter.register'))
  WITH CHECK (organization_id = (SELECT tenancy.current_org()));

-- Duplicate correlation asks these two for every message. Without an index each message read every earlier one.
CREATE INDEX physical_transmission_lookup ON ingest.physical_transmission (communication_device_id, frame_counter);
CREATE INDEX transmission_observation_message ON ingest.transmission_observation (raw_message_id, raw_message_received_at)
  WHERE superseded_by IS NULL;

-- A gateway's place can come from the network server, as its messages report it. A person's entry stays above it:
-- an upload only fills in a gateway that has no place yet.
ALTER TABLE client.gateway_place DROP CONSTRAINT gateway_place_capture_method_check;
ALTER TABLE client.gateway_place ADD CONSTRAINT gateway_place_capture_method_check
  CHECK (capture_method IN ('device', 'manual', 'network_server'));

-- ---------------------------------------------------------------------------
-- A meter known here that turns out to have reported earlier than its records begin: the same facts are
-- recorded for the earlier period too, as new rows that end where the existing ones start. Nothing is changed.
-- Refused when another organization held the meter or the device then (the period constraints).
-- ---------------------------------------------------------------------------
CREATE FUNCTION registry.extend_meter_back(p_meter uuid, p_from timestamptz, p_reason text)
  RETURNS boolean
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, registry, ingest, tenancy AS $$
DECLARE v_org uuid := tenancy.current_org(); v_first timestamptz; v_dev uuid;
BEGIN
  IF v_org IS NULL OR NOT tenancy.has_permission('meter.register') OR NOT tenancy.has_permission('integration.manage') THEN
    RAISE EXCEPTION 'not_allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF p_reason IS NULL OR btrim(p_reason) = '' THEN
    RAISE EXCEPTION 'reason_required' USING ERRCODE = 'check_violation';
  END IF;
  SELECT min(lower(valid_during)) INTO v_first FROM registry.meter_custody
   WHERE meter_id = p_meter AND organization_id = v_org;
  IF v_first IS NULL THEN
    RAISE EXCEPTION 'not_found' USING ERRCODE = 'no_data_found';
  END IF;
  IF EXISTS (SELECT 1 FROM registry.meter_custody WHERE meter_id = p_meter AND organization_id <> v_org
                AND valid_during && tstzrange(p_from, greatest(v_first, p_from), '[]')) THEN
    RAISE EXCEPTION 'custody_elsewhere: the meter was held by another organization at that time' USING ERRCODE = 'check_violation';
  END IF;
  -- The device the meter has carried since its records here began.
  SELECT communication_device_id INTO v_dev FROM registry.meter_communication_link
   WHERE meter_id = p_meter AND organization_id = v_org AND superseded_by IS NULL
   ORDER BY lower(valid_during) LIMIT 1;

  INSERT INTO registry.meter_custody (organization_id, meter_id, meter_number, valid_during)
  SELECT v_org, p_meter, c.meter_number, tstzrange(p_from, lower(c.valid_during))
    FROM registry.meter_custody c WHERE c.meter_id = p_meter AND c.organization_id = v_org
     AND lower(c.valid_during) = v_first AND v_first > p_from;
  INSERT INTO registry.meter_register (meter_id, meter_model_id, meter_model_register_id, multiplier, valid_during)
  SELECT DISTINCT ON (r.meter_model_register_id) r.meter_id, r.meter_model_id, r.meter_model_register_id, r.multiplier,
         tstzrange(p_from, lower(r.valid_during))
    FROM registry.meter_register r
   WHERE r.meter_id = p_meter
     AND NOT EXISTS (SELECT 1 FROM registry.meter_register e WHERE e.meter_id = p_meter
                        AND e.meter_model_register_id = r.meter_model_register_id AND lower(e.valid_during) <= p_from)
   ORDER BY r.meter_model_register_id, lower(r.valid_during);
  IF v_dev IS NOT NULL THEN
    INSERT INTO registry.meter_communication_link (organization_id, meter_id, communication_device_id, channel, link_basis, valid_during)
    SELECT v_org, p_meter, v_dev, l.channel, l.link_basis, tstzrange(p_from, lower(l.valid_during))
      FROM registry.meter_communication_link l
     WHERE l.meter_id = p_meter AND l.communication_device_id = v_dev AND l.organization_id = v_org AND l.superseded_by IS NULL
       AND lower(l.valid_during) > p_from
     ORDER BY lower(l.valid_during) LIMIT 1;
    INSERT INTO registry.device_identity (communication_device_id, namespace_id, uniqueness_scope, global_scope,
                                          scope_manufacturer_id, scope_integration_id, scope_organization_id, identity_value, valid_during)
    SELECT DISTINCT ON (d.namespace_id) d.communication_device_id, d.namespace_id, d.uniqueness_scope, d.global_scope,
           d.scope_manufacturer_id, d.scope_integration_id, d.scope_organization_id, d.identity_value, tstzrange(p_from, lower(d.valid_during))
      FROM registry.device_identity d
     WHERE d.communication_device_id = v_dev
       AND NOT EXISTS (SELECT 1 FROM registry.device_identity e WHERE e.communication_device_id = v_dev
                          AND e.namespace_id = d.namespace_id AND lower(e.valid_during) <= p_from)
     ORDER BY d.namespace_id, lower(d.valid_during);
    INSERT INTO ingest.integration_registration (organization_id, integration_id, device_identity_id, external_device_ref, valid_during)
    SELECT DISTINCT ON (g.integration_id) v_org, g.integration_id,
           (SELECT e.id FROM registry.device_identity e WHERE e.communication_device_id = v_dev AND e.namespace_id = i.namespace_id
               AND e.identity_value = i.identity_value AND e.valid_during @> p_from),
           g.external_device_ref, tstzrange(p_from, lower(g.valid_during))
      FROM ingest.integration_registration g JOIN registry.device_identity i ON i.id = g.device_identity_id
     WHERE i.communication_device_id = v_dev AND g.organization_id = v_org
       AND NOT EXISTS (SELECT 1 FROM ingest.integration_registration e WHERE e.integration_id = g.integration_id
                          AND e.external_device_ref = g.external_device_ref AND lower(e.valid_during) <= p_from)
     ORDER BY g.integration_id, lower(g.valid_during);
  END IF;
  PERFORM audit.write('meter.extend_back', 'registry', 'meter', p_meter,
                      jsonb_build_object('from', p_from, 'records_began', v_first), p_reason);
  RETURN true;
END $$;

-- A listed meter whose radio address was not known yet gets it from the network server's messages.
CREATE FUNCTION registry.identify_meter_device(p_meter uuid, p_namespace text, p_value text)
  RETURNS void
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, registry, catalog, tenancy AS $$
DECLARE v_org uuid := tenancy.current_org(); l registry.meter_communication_link;
BEGIN
  IF v_org IS NULL OR NOT tenancy.has_permission('meter.register') THEN
    RAISE EXCEPTION 'not_allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  SELECT k.* INTO l FROM registry.meter_communication_link k
   WHERE k.meter_id = p_meter AND k.organization_id = v_org AND k.superseded_by IS NULL AND k.valid_during @> now()
   ORDER BY lower(k.valid_during) LIMIT 1;
  IF l.id IS NULL THEN
    RAISE EXCEPTION 'no_device: the meter has no radio device recorded' USING ERRCODE = 'check_violation';
  END IF;
  IF EXISTS (SELECT 1 FROM registry.device_identity d JOIN catalog.identity_namespace n ON n.id = d.namespace_id
              WHERE d.communication_device_id = l.communication_device_id AND n.code = p_namespace) THEN
    RAISE EXCEPTION 'identity_differs: the meter already has another address' USING ERRCODE = 'check_violation';
  END IF;
  PERFORM registry.add_identities(l.communication_device_id, jsonb_build_array(jsonb_build_object('namespace', p_namespace, 'value', p_value)),
                                  lower(l.valid_during));
  PERFORM audit.write('device.identify', 'registry', 'communication_device', l.communication_device_id,
                      jsonb_build_object('meter', p_meter, 'namespace', p_namespace, 'value', p_value));
END $$;

-- ---------------------------------------------------------------------------
-- A meter model of this organization, with its maker, radio and one volume register, so a new supplier's
-- meters can be registered without a change to the system.
-- ---------------------------------------------------------------------------
CREATE FUNCTION catalog.create_meter_model(p_manufacturer text, p_model text, p_technology text, p_unit text, p_decimals integer)
  RETURNS uuid
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, catalog, tenancy AS $$
DECLARE v_org uuid := tenancy.current_org(); v_party uuid; v_manu uuid; v_comm uuid; v_type uuid; v_id uuid;
BEGIN
  IF v_org IS NULL OR NOT tenancy.has_permission('catalog.manage') THEN
    RAISE EXCEPTION 'not_allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF coalesce(btrim(p_manufacturer), '') = '' OR coalesce(btrim(p_model), '') = '' THEN
    RAISE EXCEPTION 'name_required' USING ERRCODE = 'check_violation';
  END IF;
  IF p_unit IS NULL OR p_unit NOT IN ('L', 'm3') THEN
    RAISE EXCEPTION 'unit_not_supported: volume is counted in L or m3' USING ERRCODE = 'check_violation';
  END IF;
  -- A maker already known (shared, or this organization's own) is used again.
  SELECT m.id INTO v_manu FROM catalog.manufacturer m JOIN tenancy.party p ON p.id = m.party_id
   WHERE lower(p.legal_name) = lower(btrim(p_manufacturer)) AND (m.organization_id IS NULL OR m.organization_id = v_org)
   ORDER BY m.organization_id NULLS LAST LIMIT 1;
  IF v_manu IS NULL THEN
    INSERT INTO tenancy.party (organization_id, party_kind, legal_name) VALUES (v_org, 'company', btrim(p_manufacturer)) RETURNING id INTO v_party;
    INSERT INTO catalog.manufacturer (party_id, organization_id) VALUES (v_party, v_org) RETURNING id INTO v_manu;
  END IF;
  IF EXISTS (SELECT 1 FROM catalog.meter_model WHERE manufacturer_id = v_manu AND lower(model_code) = lower(btrim(p_model))) THEN
    RAISE EXCEPTION 'model_exists: this maker already has a model with that name' USING ERRCODE = 'unique_violation';
  END IF;
  INSERT INTO catalog.measurement_type (code, value_kind, canonical_unit, category)
  VALUES ('volume_forward', 'numeric', 'm3', 'register') ON CONFLICT (code) DO NOTHING;
  SELECT id INTO v_type FROM catalog.measurement_type WHERE code = 'volume_forward';
  INSERT INTO catalog.identity_namespace (code, identity_type, uniqueness_scope, normalization)
  VALUES ('lorawan_dev_eui', 'dev_eui', 'global', 'upper_hex') ON CONFLICT (code) DO NOTHING;
  INSERT INTO catalog.communication_device_model (organization_id, manufacturer_id, model_code, technology, physical_integration, field_serviceable)
  VALUES (v_org, v_manu, btrim(p_model) || ' radio', p_technology, 'integrated', false) RETURNING id INTO v_comm;
  INSERT INTO catalog.meter_model (organization_id, manufacturer_id, model_code, integrated_comm_model_id)
  VALUES (v_org, v_manu, btrim(p_model), v_comm) RETURNING id INTO v_id;
  INSERT INTO catalog.meter_model_register (meter_model_id, register_code, measurement_type_id, unit, decimals)
  VALUES (v_id, 'fwd', v_type, p_unit, p_decimals);
  PERFORM audit.write('meter_model.create', 'catalog', 'meter_model', v_id,
                      jsonb_build_object('manufacturer', p_manufacturer, 'model', p_model, 'unit', p_unit, 'technology', p_technology));
  RETURN v_id;
END $$;

DO $$
DECLARE f text;
BEGIN
  FOREACH f IN ARRAY ARRAY['registry.extend_meter_back(uuid,timestamptz,text)', 'registry.identify_meter_device(uuid,text,text)',
                           'catalog.create_meter_model(text,text,text,text,integer)'] LOOP
    EXECUTE format('ALTER FUNCTION %s OWNER TO mdms_definer', f);
    EXECUTE format('REVOKE ALL ON FUNCTION %s FROM PUBLIC', f);
    EXECUTE format('GRANT EXECUTE ON FUNCTION %s TO mdms_app', f);
  END LOOP;
END $$;
