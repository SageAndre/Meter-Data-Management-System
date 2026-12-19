-- Registry (platform-owned asset facts), tenant links, clock conventions and decoder assignments.
-- Spec §4.2 (clock_convention, decoder_assignment), §4.3, §4.4.

CREATE TABLE registry.meter (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  model_id uuid NOT NULL REFERENCES catalog.meter_model(id),
  manufacturer_serial_as_printed text NOT NULL,
  manufacturer_serial_normalized text NOT NULL,
  registered_via text NOT NULL CHECK (registered_via IN ('manual','registration_file')),
  registration_reference text NULL,
  import_record_id uuid NULL,
  registered_by_organization_id uuid NOT NULL REFERENCES tenancy.organization(id),
  registered_by_user_id uuid NULL REFERENCES tenancy.app_user(id),
  registered_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (model_id, manufacturer_serial_normalized),
  UNIQUE (id, model_id)
);
CREATE TRIGGER meter_immutable BEFORE UPDATE ON registry.meter
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only();

CREATE TABLE registry.meter_register (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  meter_id uuid NOT NULL,
  meter_model_id uuid NOT NULL,
  meter_model_register_id uuid NOT NULL,
  multiplier ops.exact_decimal NOT NULL DEFAULT 1,
  valid_during ops.period NOT NULL,
  UNIQUE (id, meter_id),
  FOREIGN KEY (meter_id, meter_model_id) REFERENCES registry.meter(id, model_id),
  FOREIGN KEY (meter_model_register_id, meter_model_id) REFERENCES catalog.meter_model_register(id, meter_model_id)
);
CREATE TRIGGER meter_register_close BEFORE UPDATE ON registry.meter_register
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only('valid_during');
CREATE TRIGGER meter_register_close_once BEFORE UPDATE ON registry.meter_register
  FOR EACH ROW EXECUTE FUNCTION ops.close_period_once();

CREATE TABLE registry.communication_device (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  comm_model_id uuid NOT NULL,
  manufacturer_id uuid NOT NULL,
  manufacturer_serial_normalized text NULL,
  registered_at timestamptz NOT NULL DEFAULT now(),
  registered_by_organization_id uuid NOT NULL REFERENCES tenancy.organization(id),
  UNIQUE (id, manufacturer_id),
  FOREIGN KEY (comm_model_id, manufacturer_id) REFERENCES catalog.communication_device_model(id, manufacturer_id)
);
CREATE TRIGGER communication_device_immutable BEFORE UPDATE ON registry.communication_device
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only();

CREATE TABLE registry.communication_device_firmware (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  communication_device_id uuid NOT NULL REFERENCES registry.communication_device(id),
  firmware_version text NULL,
  payload_format_version text NULL,
  basis text NOT NULL CHECK (basis IN ('factory','reported_by_device','field_update')),
  valid_during ops.period NOT NULL,
  recorded_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (communication_device_id, valid_during WITHOUT OVERLAPS)
);
CREATE TRIGGER firmware_close BEFORE UPDATE ON registry.communication_device_firmware
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only('valid_during');
CREATE TRIGGER firmware_close_once BEFORE UPDATE ON registry.communication_device_firmware
  FOR EACH ROW EXECUTE FUNCTION ops.close_period_once();

-- S-02 r2: four-way scope with real FKs and a generated non-null scope key.
CREATE TABLE registry.device_identity (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  communication_device_id uuid NOT NULL REFERENCES registry.communication_device(id),
  namespace_id uuid NOT NULL,
  uniqueness_scope text NOT NULL,
  global_scope boolean NOT NULL DEFAULT false,
  scope_manufacturer_id uuid NULL REFERENCES catalog.manufacturer(id),
  scope_integration_id uuid NULL REFERENCES ingest.integration(id),
  scope_organization_id uuid NULL REFERENCES tenancy.organization(id),
  scope_key uuid NOT NULL GENERATED ALWAYS AS (
    CASE WHEN global_scope THEN '00000000-0000-0000-0000-000000000000'::uuid
         ELSE coalesce(scope_manufacturer_id, scope_integration_id, scope_organization_id) END) STORED,
  identity_value text NOT NULL,
  valid_during ops.period NOT NULL,
  FOREIGN KEY (namespace_id, uniqueness_scope) REFERENCES catalog.identity_namespace(id, uniqueness_scope),
  FOREIGN KEY (communication_device_id, scope_manufacturer_id) REFERENCES registry.communication_device(id, manufacturer_id),
  CHECK (num_nonnulls(scope_manufacturer_id, scope_integration_id, scope_organization_id)
         + (CASE WHEN global_scope THEN 1 ELSE 0 END) = 1),
  CHECK ((uniqueness_scope = 'global') = global_scope),
  CHECK ((uniqueness_scope = 'manufacturer') = (scope_manufacturer_id IS NOT NULL)),
  CHECK ((uniqueness_scope = 'integration') = (scope_integration_id IS NOT NULL)),
  CHECK ((uniqueness_scope = 'organization') = (scope_organization_id IS NOT NULL)),
  EXCLUDE USING gist (namespace_id WITH =, scope_key WITH =, identity_value WITH =, valid_during WITH &&)
);
CREATE INDEX device_identity_lookup ON registry.device_identity (namespace_id, identity_value);
CREATE TRIGGER device_identity_close BEFORE UPDATE ON registry.device_identity
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only('valid_during');
CREATE TRIGGER device_identity_close_once BEFORE UPDATE ON registry.device_identity
  FOR EACH ROW EXECUTE FUNCTION ops.close_period_once();

-- A namespace's scope is authoritative and cannot change while identities reference it.
CREATE FUNCTION catalog.namespace_scope_guard() RETURNS trigger
  LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.uniqueness_scope <> OLD.uniqueness_scope
     AND EXISTS (SELECT 1 FROM registry.device_identity WHERE namespace_id = OLD.id) THEN
    RAISE EXCEPTION 'identity_namespace: scope cannot change while referenced' USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER namespace_scope_guard BEFORE UPDATE ON catalog.identity_namespace
  FOR EACH ROW EXECUTE FUNCTION catalog.namespace_scope_guard();

CREATE TABLE registry.meter_custody (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  organization_id uuid NOT NULL REFERENCES tenancy.organization(id),
  meter_id uuid NOT NULL REFERENCES registry.meter(id),
  meter_number text NOT NULL,
  valid_during ops.period NOT NULL,
  transfer_id uuid NULL,                     -- Stage 1d
  UNIQUE (organization_id, id),
  UNIQUE (meter_id, valid_during WITHOUT OVERLAPS),
  UNIQUE (organization_id, meter_number, valid_during WITHOUT OVERLAPS)
);
CREATE TRIGGER custody_close BEFORE UPDATE ON registry.meter_custody
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only('valid_during');
CREATE TRIGGER custody_close_once BEFORE UPDATE ON registry.meter_custody
  FOR EACH ROW EXECUTE FUNCTION ops.close_period_once();

-- Tenant evidence: which device served which meter, as observed by this tenant (§4.4).
CREATE TABLE registry.meter_communication_link (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  organization_id uuid NOT NULL REFERENCES tenancy.organization(id),
  meter_id uuid NOT NULL REFERENCES registry.meter(id),
  communication_device_id uuid NOT NULL REFERENCES registry.communication_device(id),
  channel text NOT NULL DEFAULT 'primary',
  link_basis text NOT NULL CHECK (link_basis IN ('factory_integrated','field_fitted','manual_assertion')),
  valid_during ops.period NOT NULL,
  recorded_at timestamptz NOT NULL DEFAULT now(),
  corrects_id uuid NULL REFERENCES registry.meter_communication_link(id),
  superseded_by uuid NULL REFERENCES registry.meter_communication_link(id),
  UNIQUE (organization_id, id),
  EXCLUDE USING gist (organization_id WITH =, communication_device_id WITH =, valid_during WITH &&) WHERE (superseded_by IS NULL),
  EXCLUDE USING gist (organization_id WITH =, meter_id WITH =, channel WITH =, valid_during WITH &&) WHERE (superseded_by IS NULL)
);
CREATE TRIGGER link_supersede_only BEFORE UPDATE ON registry.meter_communication_link
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only('superseded_by', 'valid_during');
CREATE TRIGGER link_supersede_once BEFORE UPDATE ON registry.meter_communication_link
  FOR EACH ROW EXECUTE FUNCTION ops.set_once('superseded_by');
CREATE TRIGGER link_close_once BEFORE UPDATE ON registry.meter_communication_link
  FOR EACH ROW EXECUTE FUNCTION ops.close_period_once();

-- Clock conventions (PS-P4, S-03). D-35: no universal assumption.
CREATE TABLE catalog.clock_convention (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  organization_id uuid NULL REFERENCES tenancy.organization(id),
  scope text NOT NULL CHECK (scope IN ('meter_model','meter','communication_device_model','communication_device')),
  meter_model_id uuid NULL REFERENCES catalog.meter_model(id),
  meter_id uuid NULL REFERENCES registry.meter(id),
  communication_device_model_id uuid NULL REFERENCES catalog.communication_device_model(id),
  communication_device_id uuid NULL REFERENCES registry.communication_device(id),
  scope_key uuid NOT NULL GENERATED ALWAYS AS
    (coalesce(meter_model_id, meter_id, communication_device_model_id, communication_device_id)) STORED,
  org_key uuid NOT NULL GENERATED ALWAYS AS
    (coalesce(organization_id, '00000000-0000-0000-0000-000000000000'::uuid)) STORED,
  clock_source text NOT NULL CHECK (clock_source IN ('meter','communication_device')),
  convention text NOT NULL CHECK (convention IN ('utc','fixed_offset','named_zone','unknown_unverified')),
  utc_offset interval NULL,
  time_zone text NULL,
  basis text NOT NULL CHECK (basis IN ('documented','inferred','assumed')),
  basis_note text NULL,
  valid_during ops.period NOT NULL,
  created_by uuid NULL REFERENCES tenancy.app_user(id),
  CHECK (num_nonnulls(meter_model_id, meter_id, communication_device_model_id, communication_device_id) = 1),
  CHECK ((scope = 'meter_model') = (meter_model_id IS NOT NULL)),
  CHECK ((scope = 'meter') = (meter_id IS NOT NULL)),
  CHECK ((scope = 'communication_device_model') = (communication_device_model_id IS NOT NULL)),
  CHECK ((scope = 'communication_device') = (communication_device_id IS NOT NULL)),
  CHECK ((scope IN ('meter','meter_model')) = (clock_source = 'meter')),
  CHECK (convention <> 'fixed_offset' OR utc_offset IS NOT NULL),
  CHECK (convention <> 'named_zone' OR time_zone IS NOT NULL),
  EXCLUDE USING gist (scope WITH =, scope_key WITH =, org_key WITH =, clock_source WITH =, valid_during WITH &&)
);

-- Resolution rule (S-03): chain by clock source; tenant row beats platform row at the same level.
CREATE FUNCTION catalog.resolve_clock_convention(p_org uuid, p_clock_source text, p_meter uuid, p_device uuid, p_at timestamptz)
  RETURNS catalog.clock_convention
  LANGUAGE sql STABLE AS $$
  SELECT c.* FROM catalog.clock_convention c
   WHERE c.valid_during @> p_at
     AND (c.organization_id IS NULL OR c.organization_id = p_org)
     AND c.clock_source = p_clock_source
     AND (   (p_clock_source = 'meter' AND (c.meter_id = p_meter
              OR c.meter_model_id = (SELECT model_id FROM registry.meter WHERE id = p_meter)))
          OR (p_clock_source = 'communication_device' AND (c.communication_device_id = p_device
              OR c.communication_device_model_id = (SELECT comm_model_id FROM registry.communication_device WHERE id = p_device))))
   ORDER BY CASE WHEN c.scope IN ('meter','communication_device') THEN 0 ELSE 1 END,
            CASE WHEN c.organization_id IS NOT NULL THEN 0 ELSE 1 END
   LIMIT 1;
$$;

-- Decoder assignments (§4.2, PS-P2, S-04 r2).
CREATE TABLE catalog.decoder_assignment (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  scope text NOT NULL CHECK (scope IN ('platform','tenant')),
  organization_id uuid NULL REFERENCES tenancy.organization(id),
  meter_id uuid NULL REFERENCES registry.meter(id),
  meter_model_key text NOT NULL DEFAULT '*',
  comm_model_key text NOT NULL DEFAULT '*',
  application_protocol_key text NOT NULL DEFAULT '*',
  protocol_version_key text NOT NULL DEFAULT '*',
  selector_key text NOT NULL DEFAULT '*',
  firmware_key text NOT NULL DEFAULT '*',
  decoder_version_id uuid NOT NULL REFERENCES catalog.decoder_version(id),
  valid_during ops.period NOT NULL,
  specificity integer NOT NULL GENERATED ALWAYS AS (
    (meter_model_key <> '*')::int + (comm_model_key <> '*')::int + (application_protocol_key <> '*')::int
    + (protocol_version_key <> '*')::int + (selector_key <> '*')::int + (firmware_key <> '*')::int) STORED,
  scope_key text NOT NULL GENERATED ALWAYS AS (
    scope || '|' || coalesce(organization_id::text, '-') || '|' || coalesce(meter_id::text, '-') || '|' ||
    meter_model_key || '|' || comm_model_key || '|' || application_protocol_key || '|' ||
    protocol_version_key || '|' || selector_key || '|' || firmware_key) STORED,
  reason text NULL,
  created_by uuid NULL REFERENCES tenancy.app_user(id),
  CHECK ((scope = 'tenant') = (organization_id IS NOT NULL)),
  EXCLUDE USING gist (scope_key WITH =, valid_during WITH &&)
);
CREATE INDEX decoder_assignment_lookup ON catalog.decoder_assignment (meter_model_key, selector_key);

CREATE FUNCTION catalog.assignment_guard() RETURNS trigger
  LANGUAGE plpgsql AS $$
DECLARE v catalog.decoder_version; v_newest uuid;
BEGIN
  IF TG_OP = 'UPDATE' THEN
    -- Only closing the period is allowed; rollback is a new assignment.
    IF (to_jsonb(NEW) - 'valid_during') IS DISTINCT FROM (to_jsonb(OLD) - 'valid_during') THEN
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
CREATE TRIGGER assignment_guard BEFORE INSERT OR UPDATE ON catalog.decoder_assignment
  FOR EACH ROW EXECUTE FUNCTION catalog.assignment_guard();
CREATE TRIGGER assignment_close_once BEFORE UPDATE ON catalog.decoder_assignment
  FOR EACH ROW EXECUTE FUNCTION ops.close_period_once();

-- Retiring an approved version requires that no assignment is open after the transaction.
CREATE FUNCTION catalog.retire_check() RETURNS trigger
  LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.status = 'retired' AND EXISTS (
       SELECT 1 FROM catalog.decoder_assignment a
        WHERE a.decoder_version_id = NEW.id AND upper_inf(a.valid_during)) THEN
    RAISE EXCEPTION 'decoder_version: open assignments must end before retirement' USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER decoder_version_retire_check AFTER UPDATE ON catalog.decoder_version
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION catalog.retire_check();

-- ---------------------------------------------------------------------------
-- Registration functions (S-01, S-02 r2). The only write path into registry tables for mdms_app.
-- ---------------------------------------------------------------------------

CREATE FUNCTION registry.normalize_serial(p_serial text, p_rule jsonb) RETURNS text
  LANGUAGE plpgsql IMMUTABLE AS $$
DECLARE s text := p_serial; ch text;
BEGIN
  IF coalesce((p_rule->>'trim')::boolean, true) THEN s := btrim(s); END IF;
  IF coalesce((p_rule->>'remove_spaces')::boolean, true) THEN s := replace(s, ' ', ''); END IF;
  FOREACH ch IN ARRAY regexp_split_to_array(coalesce(p_rule->>'remove_chars', ''), '') LOOP
    IF ch <> '' THEN s := replace(s, ch, ''); END IF;
  END LOOP;
  IF coalesce((p_rule->>'upper')::boolean, true) THEN s := upper(s); END IF;
  RETURN s;   -- leading zeros are never removed (D-32)
END $$;

CREATE FUNCTION registry.normalize_identity(p_value text, p_normalization text) RETURNS text
  LANGUAGE sql IMMUTABLE
  RETURN CASE p_normalization
           WHEN 'upper_hex' THEN upper(regexp_replace(p_value, '[^0-9A-Fa-f]', '', 'g'))
           WHEN 'digits' THEN regexp_replace(p_value, '[^0-9]', '', 'g')
           ELSE btrim(p_value) END;

-- Adds identities to a device. p_identities: [{"namespace": code, "value": text, "scope_ref": uuid?}]
CREATE FUNCTION registry.add_identities(p_device uuid, p_identities jsonb, p_from timestamptz)
  RETURNS void
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, registry, catalog AS $$
DECLARE e jsonb; ns catalog.identity_namespace; d registry.communication_device; v_ref uuid;
BEGIN
  SELECT * INTO d FROM registry.communication_device WHERE id = p_device;
  FOR e IN SELECT * FROM jsonb_array_elements(coalesce(p_identities, '[]'::jsonb)) LOOP
    SELECT * INTO ns FROM catalog.identity_namespace WHERE code = e->>'namespace';
    IF ns.id IS NULL THEN RAISE EXCEPTION 'unknown identity namespace %', e->>'namespace'; END IF;
    v_ref := nullif(e->>'scope_ref', '')::uuid;
    INSERT INTO registry.device_identity (communication_device_id, namespace_id, uniqueness_scope, global_scope,
                                          scope_manufacturer_id, scope_integration_id, scope_organization_id,
                                          identity_value, valid_during)
    VALUES (p_device, ns.id, ns.uniqueness_scope, ns.uniqueness_scope = 'global',
            CASE WHEN ns.uniqueness_scope = 'manufacturer' THEN d.manufacturer_id END,
            CASE WHEN ns.uniqueness_scope = 'integration' THEN v_ref END,
            CASE WHEN ns.uniqueness_scope = 'organization' THEN tenancy.current_org() END,
            registry.normalize_identity(e->>'value', ns.normalization),
            tstzrange(p_from, NULL));
  END LOOP;
END $$;
REVOKE EXECUTE ON FUNCTION registry.add_identities(uuid, jsonb, timestamptz) FROM PUBLIC;

-- Returns {"outcome": "registered"|"duplicate_own"|"refused", "meter_id": uuid|null, "message": text}.
-- Refusals return instead of raising so the audit entry and support alert are kept (S-01).
CREATE FUNCTION registry.register_meter(
    p_model_id uuid, p_serial_as_printed text, p_meter_number text,
    p_custody_from timestamptz DEFAULT now(),
    p_registered_via text DEFAULT 'manual', p_registration_reference text DEFAULT NULL,
    p_import_record_id uuid DEFAULT NULL,
    p_device_serial text DEFAULT NULL, p_identities jsonb DEFAULT '[]')
  RETURNS jsonb
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, registry, catalog, tenancy AS $$
DECLARE
  v_org uuid := tenancy.current_org();
  v_user uuid := tenancy.current_user_id();
  m catalog.meter_model;
  v_norm text;
  v_existing uuid;
  v_meter uuid;
  v_device uuid;
  v_cm catalog.communication_device_model;
BEGIN
  IF v_org IS NULL OR v_user IS NULL OR NOT tenancy.has_permission('meter.register') THEN
    RAISE EXCEPTION 'not_allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  SELECT * INTO m FROM catalog.meter_model WHERE id = p_model_id AND (organization_id IS NULL OR organization_id = v_org);
  IF m.id IS NULL THEN
    RAISE EXCEPTION 'model_not_available' USING ERRCODE = 'insufficient_privilege';
  END IF;
  v_norm := registry.normalize_serial(p_serial_as_printed, m.serial_normalization_rule);
  IF m.serial_format_pattern IS NOT NULL AND v_norm !~ m.serial_format_pattern THEN
    RAISE EXCEPTION 'serial_format_invalid' USING ERRCODE = 'check_violation';
  END IF;

  SELECT id INTO v_existing FROM registry.meter WHERE model_id = m.id AND manufacturer_serial_normalized = v_norm;
  IF v_existing IS NOT NULL THEN
    IF EXISTS (SELECT 1 FROM registry.meter_custody c
                WHERE c.meter_id = v_existing AND c.organization_id = v_org AND c.valid_during @> now()) THEN
      PERFORM audit.write('meter.register.duplicate_own', 'registry', 'meter', v_existing, NULL);
      RETURN jsonb_build_object('outcome', 'duplicate_own', 'meter_id', v_existing,
                                'message', 'This meter is already registered by your organization.');
    END IF;
    PERFORM audit.write('meter.register.refused', 'registry', 'meter', NULL,
                        jsonb_build_object('model_id', m.id, 'reason', 'registered_elsewhere'));
    INSERT INTO audit.support_alert (alert_type, detail)
    VALUES ('duplicate_registration_attempt',
            jsonb_build_object('requesting_organization', v_org, 'existing_meter', v_existing, 'model_id', m.id));
    RETURN jsonb_build_object('outcome', 'refused', 'meter_id', NULL,
                              'message', 'This serial can''t be registered. Contact support or request a transfer.');
  END IF;

  INSERT INTO registry.meter (model_id, manufacturer_serial_as_printed, manufacturer_serial_normalized,
                              registered_via, registration_reference, import_record_id,
                              registered_by_organization_id, registered_by_user_id)
  VALUES (m.id, p_serial_as_printed, v_norm, p_registered_via, p_registration_reference, p_import_record_id, v_org, v_user)
  RETURNING id INTO v_meter;

  INSERT INTO registry.meter_register (meter_id, meter_model_id, meter_model_register_id, valid_during)
  SELECT v_meter, m.id, r.id, tstzrange(p_custody_from, NULL)
    FROM catalog.meter_model_register r WHERE r.meter_model_id = m.id;

  INSERT INTO registry.meter_custody (organization_id, meter_id, meter_number, valid_during)
  VALUES (v_org, v_meter, p_meter_number, tstzrange(p_custody_from, NULL));

  IF m.integrated_comm_model_id IS NOT NULL THEN
    SELECT * INTO v_cm FROM catalog.communication_device_model WHERE id = m.integrated_comm_model_id;
    INSERT INTO registry.communication_device (comm_model_id, manufacturer_id, manufacturer_serial_normalized,
                                               registered_by_organization_id)
    VALUES (v_cm.id, v_cm.manufacturer_id, p_device_serial, v_org)
    RETURNING id INTO v_device;
    PERFORM registry.add_identities(v_device, p_identities, p_custody_from);
    INSERT INTO registry.meter_communication_link (organization_id, meter_id, communication_device_id, link_basis, valid_during)
    VALUES (v_org, v_meter, v_device, 'factory_integrated', tstzrange(p_custody_from, NULL));
  END IF;

  PERFORM audit.write('meter.register', 'registry', 'meter', v_meter,
                      jsonb_build_object('model_id', m.id, 'serial', v_norm, 'device_id', v_device));
  RETURN jsonb_build_object('outcome', 'registered', 'meter_id', v_meter, 'device_id', v_device, 'message', NULL);
END $$;

CREATE FUNCTION registry.register_communication_device(p_comm_model_id uuid, p_serial text, p_identities jsonb,
                                                       p_from timestamptz DEFAULT now())
  RETURNS uuid
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, registry, catalog, tenancy AS $$
DECLARE v_org uuid := tenancy.current_org(); cm catalog.communication_device_model; v_device uuid;
BEGIN
  IF v_org IS NULL OR NOT tenancy.has_permission('meter.register') THEN
    RAISE EXCEPTION 'not_allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  SELECT * INTO cm FROM catalog.communication_device_model
   WHERE id = p_comm_model_id AND (organization_id IS NULL OR organization_id = v_org);
  IF cm.id IS NULL THEN RAISE EXCEPTION 'model_not_available' USING ERRCODE = 'insufficient_privilege'; END IF;
  INSERT INTO registry.communication_device (comm_model_id, manufacturer_id, manufacturer_serial_normalized, registered_by_organization_id)
  VALUES (cm.id, cm.manufacturer_id, p_serial, v_org) RETURNING id INTO v_device;
  PERFORM registry.add_identities(v_device, p_identities, p_from);
  PERFORM audit.write('device.register', 'registry', 'communication_device', v_device, jsonb_build_object('model', cm.id));
  RETURN v_device;
END $$;

-- Link within the tenant's custody (§7 link function).
CREATE FUNCTION registry.link_meter_device(p_meter uuid, p_device uuid, p_basis text, p_valid_during tstzrange,
                                           p_channel text DEFAULT 'primary')
  RETURNS uuid
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, registry, tenancy AS $$
DECLARE v_org uuid := tenancy.current_org(); v_link uuid;
BEGIN
  IF v_org IS NULL OR NOT tenancy.has_permission('device.link') THEN
    RAISE EXCEPTION 'not_allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM registry.meter_custody c
                  WHERE c.meter_id = p_meter AND c.organization_id = v_org AND c.valid_during @> p_valid_during) THEN
    RAISE EXCEPTION 'link_outside_custody' USING ERRCODE = 'check_violation';
  END IF;
  -- The physical device must not be linked in another tenant over the same period.
  IF EXISTS (SELECT 1 FROM registry.meter_communication_link l
              WHERE l.communication_device_id = p_device AND l.organization_id <> v_org
                AND l.superseded_by IS NULL AND l.valid_during && p_valid_during) THEN
    RAISE EXCEPTION 'device_linked_elsewhere' USING ERRCODE = 'check_violation';
  END IF;
  INSERT INTO registry.meter_communication_link (organization_id, meter_id, communication_device_id, channel, link_basis, valid_during)
  VALUES (v_org, p_meter, p_device, p_channel, p_basis, p_valid_during) RETURNING id INTO v_link;
  PERFORM audit.write('link.create', 'registry', 'meter_communication_link', v_link,
                      jsonb_build_object('meter', p_meter, 'device', p_device, 'period', p_valid_during::text));
  RETURN v_link;
END $$;
