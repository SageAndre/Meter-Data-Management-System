-- Integrations and device registrations at an integration (API plan step A3).
--
-- Before this migration any signed-in user could create integrations and registrations (tenant isolation
-- only). Writes now need integration.manage, enforced by row-level security, and the API goes through
-- audited functions that also refuse secrets in configuration and devices the organization cannot see.

-- ---------------------------------------------------------------------------
-- Row-level security: read within the tenant, write with integration.manage.
-- ---------------------------------------------------------------------------
DROP POLICY tenant_isolation ON ingest.integration;
CREATE POLICY integration_read ON ingest.integration FOR SELECT
  USING (organization_id = (SELECT tenancy.current_org()));
CREATE POLICY integration_insert ON ingest.integration FOR INSERT
  WITH CHECK (organization_id = (SELECT tenancy.current_org()) AND tenancy.has_permission('integration.manage'));
CREATE POLICY integration_update ON ingest.integration FOR UPDATE
  USING (organization_id = (SELECT tenancy.current_org()) AND tenancy.has_permission('integration.manage'))
  WITH CHECK (organization_id = (SELECT tenancy.current_org()));

DROP POLICY tenant_isolation ON ingest.integration_registration;
CREATE POLICY registration_read ON ingest.integration_registration FOR SELECT
  USING (organization_id = (SELECT tenancy.current_org()));
CREATE POLICY registration_insert ON ingest.integration_registration FOR INSERT
  WITH CHECK (organization_id = (SELECT tenancy.current_org()) AND tenancy.has_permission('integration.manage'));
CREATE POLICY registration_update ON ingest.integration_registration FOR UPDATE
  USING (organization_id = (SELECT tenancy.current_org()) AND tenancy.has_permission('integration.manage'))
  WITH CHECK (organization_id = (SELECT tenancy.current_org()));

-- Configuration never holds secrets (they live behind secret_ref). Keys that name a secret are refused.
CREATE FUNCTION ingest.config_has_secret(p_config jsonb) RETURNS boolean
  LANGUAGE sql IMMUTABLE
  RETURN EXISTS (SELECT 1 FROM jsonb_each(coalesce(p_config, '{}'::jsonb)) e
                  WHERE e.key ~* '(password|passwd|secret|token|api[_-]?key|private[_-]?key|credential)');
ALTER TABLE ingest.integration ADD CONSTRAINT integration_config_no_secrets CHECK (NOT ingest.config_has_secret(config));

-- ---------------------------------------------------------------------------
-- Audited functions for the API.
-- ---------------------------------------------------------------------------
CREATE FUNCTION ingest.create_integration(p_type text, p_name text, p_config jsonb DEFAULT '{}',
                                          p_max_delivery_delay interval DEFAULT interval '2 hours')
  RETURNS uuid
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, ingest, tenancy AS $$
DECLARE v_org uuid := tenancy.current_org(); v_id uuid;
BEGIN
  IF v_org IS NULL OR NOT tenancy.has_permission('integration.manage') THEN
    RAISE EXCEPTION 'not_allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF ingest.config_has_secret(p_config) THEN
    RAISE EXCEPTION 'secret_in_config: store secrets behind a secret reference, never in configuration'
      USING ERRCODE = 'check_violation';
  END IF;
  IF p_max_delivery_delay IS NULL OR p_max_delivery_delay < interval '0' OR p_max_delivery_delay > interval '7 days' THEN
    RAISE EXCEPTION 'invalid_delivery_delay: between 0 and 7 days' USING ERRCODE = 'check_violation';
  END IF;
  INSERT INTO ingest.integration (organization_id, integration_type, name, config, max_delivery_delay)
  VALUES (v_org, p_type, btrim(p_name), coalesce(p_config, '{}'), p_max_delivery_delay) RETURNING id INTO v_id;
  PERFORM audit.write('integration.create', 'ingest', 'integration', v_id,
                      jsonb_build_object('type', p_type, 'name', p_name, 'config', p_config));
  RETURN v_id;
END $$;

CREATE FUNCTION ingest.set_integration_status(p_integration uuid, p_status text, p_reason text)
  RETURNS void
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, ingest, tenancy AS $$
DECLARE v_old text;
BEGIN
  IF tenancy.current_org() IS NULL OR NOT tenancy.has_permission('integration.manage') THEN
    RAISE EXCEPTION 'not_allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  SELECT status INTO v_old FROM ingest.integration WHERE id = p_integration AND organization_id = tenancy.current_org()
   FOR UPDATE;
  IF v_old IS NULL THEN
    RAISE EXCEPTION 'not_found' USING ERRCODE = 'no_data_found';
  END IF;
  IF v_old = 'retired' THEN
    RAISE EXCEPTION 'integration_retired: a retired integration cannot change' USING ERRCODE = 'check_violation';
  END IF;
  UPDATE ingest.integration SET status = p_status WHERE id = p_integration;
  PERFORM audit.write('integration.status', 'ingest', 'integration', p_integration,
                      jsonb_build_object('from', v_old, 'to', p_status), p_reason);
END $$;

-- Registers a device identity under the reference the network server uses for it (for LoRaWAN, the
-- DevEUI). The device must be one the organization registered or has linked to a meter now.
CREATE FUNCTION ingest.register_device(p_integration uuid, p_device_identity uuid, p_external_ref text,
                                       p_from timestamptz DEFAULT now())
  RETURNS uuid
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, ingest, registry, tenancy AS $$
DECLARE v_org uuid := tenancy.current_org(); v_status text; v_device uuid; v_id uuid;
BEGIN
  IF v_org IS NULL OR NOT tenancy.has_permission('integration.manage') THEN
    RAISE EXCEPTION 'not_allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  SELECT status INTO v_status FROM ingest.integration WHERE id = p_integration AND organization_id = v_org;
  IF v_status IS NULL THEN
    RAISE EXCEPTION 'not_found' USING ERRCODE = 'no_data_found';
  END IF;
  IF v_status = 'retired' THEN
    RAISE EXCEPTION 'integration_retired: a retired integration cannot change' USING ERRCODE = 'check_violation';
  END IF;
  SELECT communication_device_id INTO v_device FROM registry.device_identity
   WHERE id = p_device_identity AND valid_during @> coalesce(p_from, now());
  IF v_device IS NULL OR NOT (
       EXISTS (SELECT 1 FROM registry.communication_device d WHERE d.id = v_device AND d.registered_by_organization_id = v_org)
       OR EXISTS (SELECT 1 FROM registry.meter_communication_link l
                   WHERE l.communication_device_id = v_device AND l.organization_id = v_org
                     AND l.superseded_by IS NULL AND l.valid_during @> coalesce(p_from, now()))) THEN
    RAISE EXCEPTION 'device_not_available: the identity is not on a device of this organization'
      USING ERRCODE = 'check_violation';
  END IF;
  IF p_external_ref IS NULL OR btrim(p_external_ref) = '' THEN
    RAISE EXCEPTION 'external_ref_required' USING ERRCODE = 'check_violation';
  END IF;
  INSERT INTO ingest.integration_registration (organization_id, integration_id, device_identity_id, external_device_ref, valid_during)
  VALUES (v_org, p_integration, p_device_identity, btrim(p_external_ref), tstzrange(coalesce(p_from, now()), NULL))
  RETURNING id INTO v_id;
  PERFORM audit.write('integration.register_device', 'ingest', 'integration_registration', v_id,
                      jsonb_build_object('integration', p_integration, 'identity', p_device_identity, 'external_ref', p_external_ref));
  RETURN v_id;
END $$;

-- Closes a registration from a time on (never rewritten: the period ends, the row stays).
CREATE FUNCTION ingest.close_registration(p_registration uuid, p_at timestamptz, p_reason text)
  RETURNS void
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, ingest, tenancy AS $$
DECLARE r ingest.integration_registration;
BEGIN
  IF tenancy.current_org() IS NULL OR NOT tenancy.has_permission('integration.manage') THEN
    RAISE EXCEPTION 'not_allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF p_reason IS NULL OR btrim(p_reason) = '' THEN
    RAISE EXCEPTION 'reason_required' USING ERRCODE = 'check_violation';
  END IF;
  SELECT * INTO r FROM ingest.integration_registration
   WHERE id = p_registration AND organization_id = tenancy.current_org() FOR UPDATE;
  IF r.id IS NULL THEN
    RAISE EXCEPTION 'not_found' USING ERRCODE = 'no_data_found';
  END IF;
  IF NOT upper_inf(r.valid_during) THEN
    RAISE EXCEPTION 'registration_closed: already closed' USING ERRCODE = 'check_violation';
  END IF;
  IF coalesce(p_at, now()) <= lower(r.valid_during) THEN
    RAISE EXCEPTION 'close_before_start: the end must be after the start' USING ERRCODE = 'check_violation';
  END IF;
  UPDATE ingest.integration_registration
     SET valid_during = tstzrange(lower(valid_during), coalesce(p_at, now())), closed_reason = p_reason
   WHERE id = p_registration;
  PERFORM audit.write('integration.close_registration', 'ingest', 'integration_registration', p_registration,
                      jsonb_build_object('at', coalesce(p_at, now())), p_reason);
END $$;

DO $$
DECLARE f text;
BEGIN
  FOREACH f IN ARRAY ARRAY['ingest.create_integration(text,text,jsonb,interval)',
                           'ingest.set_integration_status(uuid,text,text)',
                           'ingest.register_device(uuid,uuid,text,timestamptz)',
                           'ingest.close_registration(uuid,timestamptz,text)'] LOOP
    EXECUTE format('ALTER FUNCTION %s OWNER TO mdms_definer', f);
    EXECUTE format('REVOKE ALL ON FUNCTION %s FROM PUBLIC', f);
    EXECUTE format('GRANT EXECUTE ON FUNCTION %s TO mdms_app', f);
  END LOOP;
END $$;
GRANT EXECUTE ON FUNCTION ingest.config_has_secret(jsonb) TO mdms_app, mdms_definer;
