-- Row-level security and grants. Spec §2.3 to §2.5. Policies use the verified session only (C-02).

-- Function ownership: definer functions run as mdms_definer (BYPASSRLS, no login).
DO $$
DECLARE f record;
BEGIN
  FOR f IN SELECT p.oid::regprocedure AS sig
             FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
            WHERE n.nspname IN ('tenancy','catalog','registry','ingest','decoding','observation','audit','ops')
              AND p.prosecdef LOOP
    EXECUTE format('ALTER FUNCTION %s OWNER TO mdms_definer', f.sig);
    EXECUTE format('REVOKE ALL ON FUNCTION %s FROM PUBLIC', f.sig);
  END LOOP;
END $$;

GRANT USAGE ON SCHEMA tenancy, catalog, registry, ingest, decoding, observation, audit, ops TO mdms_definer;
GRANT ALL ON ALL TABLES IN SCHEMA tenancy, catalog, registry, ingest, decoding, observation, audit TO mdms_definer;
REVOKE DELETE, TRUNCATE ON ALL TABLES IN SCHEMA tenancy, catalog, registry, ingest, decoding, observation, audit FROM mdms_definer;
GRANT DELETE ON catalog.decoder_test_suite_case TO mdms_definer;

-- Function grants (§2.4).
GRANT USAGE ON SCHEMA tenancy, ops TO mdms_auth, mdms_app, mdms_ingest, mdms_readonly;
GRANT EXECUTE ON FUNCTION tenancy.open_session(uuid, uuid, interval) TO mdms_auth;
GRANT EXECUTE ON FUNCTION tenancy.revoke_sessions(uuid, text) TO mdms_auth, mdms_app;
GRANT EXECUTE ON FUNCTION tenancy.verified_session(), tenancy.current_org(), tenancy.current_user_id(),
                          tenancy.has_permission(text) TO mdms_app, mdms_readonly, mdms_auth;
GRANT EXECUTE ON FUNCTION tenancy.invite_user(text, text, text, text[]) TO mdms_app;
GRANT EXECUTE ON FUNCTION audit.write(text, text, text, uuid, jsonb, text, uuid) TO mdms_app;

GRANT USAGE ON SCHEMA catalog, registry, ingest, decoding, observation, audit TO mdms_app, mdms_readonly;
GRANT USAGE ON SCHEMA ingest TO mdms_ingest;
GRANT EXECUTE ON FUNCTION registry.register_meter(uuid, text, text, timestamptz, text, text, uuid, text, jsonb),
                          registry.register_communication_device(uuid, text, jsonb, timestamptz),
                          registry.link_meter_device(uuid, uuid, text, tstzrange, text),
                          catalog.transition_version(uuid, text, uuid, text),
                          catalog.record_qualification(uuid, uuid),
                          observation.supersede_resolution(uuid, jsonb) TO mdms_app;
GRANT EXECUTE ON FUNCTION ingest.record_delivery(uuid, timestamptz, text, bytea, text, jsonb, text, jsonb, uuid),
                          ingest.lookup_registration(uuid, text, timestamptz) TO mdms_ingest;

-- Table grants for mdms_app (§2.5). No DELETE anywhere.
GRANT SELECT ON ALL TABLES IN SCHEMA tenancy, catalog, registry, ingest, decoding, observation TO mdms_app, mdms_readonly;
REVOKE SELECT ON tenancy.db_session FROM mdms_app, mdms_readonly;
GRANT INSERT, UPDATE ON tenancy.membership, tenancy.membership_role, tenancy.role, tenancy.role_permission TO mdms_app;
GRANT INSERT ON audit.audit_log TO mdms_app;
GRANT INSERT, UPDATE ON catalog.manufacturer, catalog.measurement_type, catalog.capability, catalog.meter_model_capability,
                        catalog.communication_device_model, catalog.meter_model, catalog.meter_model_register,
                        catalog.identity_namespace, catalog.policy, catalog.policy_version, catalog.clock_convention,
                        catalog.decoder_definition, catalog.decoder_version, catalog.decoder_test_case,
                        catalog.decoder_test_suite, catalog.decoder_test_run, catalog.decoder_test_result,
                        catalog.decoder_assignment TO mdms_app;
GRANT INSERT ON catalog.decoder_test_suite_case TO mdms_app;
GRANT INSERT, UPDATE ON ingest.integration, ingest.integration_registration, ingest.import_file, ingest.import_record,
                        ingest.physical_transmission, ingest.transmission_observation, ingest.message_resolution TO mdms_app;
GRANT INSERT, UPDATE ON decoding.decoded_message TO mdms_app;
GRANT INSERT ON observation.meter_reading, observation.measurement, observation.meter_event,
                observation.measurement_repeat TO mdms_app;
GRANT UPDATE (superseded_by) ON observation.measurement_repeat TO mdms_app;
GRANT EXECUTE ON FUNCTION decoding.make_current(uuid, timestamptz) TO mdms_app;
-- Registry tables: SELECT only; writes go through the registration functions.

-- ---------------------------------------------------------------------------
-- Row-level security.
-- ---------------------------------------------------------------------------
CREATE FUNCTION ops.enable_rls(p_table regclass) RETURNS void LANGUAGE plpgsql AS $$
BEGIN
  EXECUTE format('ALTER TABLE %s ENABLE ROW LEVEL SECURITY', p_table);
  EXECUTE format('ALTER TABLE %s FORCE ROW LEVEL SECURITY', p_table);
END $$;

-- Tenant evidence: organization_id = verified org, for read and write.
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY[
    'tenancy.membership', 'tenancy.membership_role',
    'registry.meter_communication_link', 'registry.meter_custody',
    'ingest.integration', 'ingest.integration_registration', 'ingest.import_file', 'ingest.import_record',
    'ingest.integration_delivery', 'ingest.raw_message', 'ingest.gateway_reception',
    'ingest.physical_transmission', 'ingest.transmission_observation', 'ingest.message_resolution',
    'decoding.decoded_message',
    'observation.meter_reading', 'observation.measurement', 'observation.meter_event', 'observation.measurement_repeat'] LOOP
    PERFORM ops.enable_rls(t::regclass);
    EXECUTE format('CREATE POLICY tenant_isolation ON %s USING (organization_id = (SELECT tenancy.current_org())) '
                   'WITH CHECK (organization_id = (SELECT tenancy.current_org()))', t);
  END LOOP;
END $$;

-- Organization: a tenant sees only itself.
SELECT ops.enable_rls('tenancy.organization');
CREATE POLICY own_org ON tenancy.organization USING (id = (SELECT tenancy.current_org())) WITH CHECK (false);

-- Users: visible when they have a membership in the current organization.
SELECT ops.enable_rls('tenancy.app_user');
CREATE POLICY org_users ON tenancy.app_user
  USING (EXISTS (SELECT 1 FROM tenancy.membership m WHERE m.user_id = app_user.id)) WITH CHECK (false);

-- Party: platform parties and own organization's parties.
SELECT ops.enable_rls('tenancy.party');
CREATE POLICY party_read ON tenancy.party
  USING (organization_id IS NULL OR organization_id = (SELECT tenancy.current_org()))
  WITH CHECK (organization_id = (SELECT tenancy.current_org()));

-- Roles: platform roles and own roles.
SELECT ops.enable_rls('tenancy.role');
CREATE POLICY role_read ON tenancy.role
  USING (organization_id IS NULL OR organization_id = (SELECT tenancy.current_org()))
  WITH CHECK (organization_id = (SELECT tenancy.current_org()));

-- Sessions: never readable by runtime roles (no grant); RLS as defence in depth.
SELECT ops.enable_rls('tenancy.db_session');

-- Audit: own organization only.
SELECT ops.enable_rls('audit.audit_log');
CREATE POLICY audit_own ON audit.audit_log
  USING (organization_id = (SELECT tenancy.current_org()))
  WITH CHECK (organization_id = (SELECT tenancy.current_org()));
SELECT ops.enable_rls('audit.support_alert');

-- Catalog: shared rows (organization_id NULL) readable by all; private rows by owner.
-- Writing platform rows needs the catalog.platform permission.
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY[
    'catalog.manufacturer', 'catalog.communication_device_model', 'catalog.meter_model', 'catalog.policy',
    'catalog.clock_convention', 'catalog.decoder_definition'] LOOP
    PERFORM ops.enable_rls(t::regclass);
    EXECUTE format('CREATE POLICY catalog_read ON %s FOR SELECT USING (organization_id IS NULL OR organization_id = (SELECT tenancy.current_org()))', t);
    EXECUTE format('CREATE POLICY catalog_write ON %s FOR INSERT WITH CHECK (organization_id = (SELECT tenancy.current_org()) '
                   'OR (organization_id IS NULL AND tenancy.has_permission(''catalog.platform'')))', t);
    EXECUTE format('CREATE POLICY catalog_update ON %s FOR UPDATE USING (organization_id = (SELECT tenancy.current_org()) '
                   'OR (organization_id IS NULL AND tenancy.has_permission(''catalog.platform'')))', t);
  END LOOP;
END $$;

-- Catalog children inherit visibility from their parent row.
SELECT ops.enable_rls('catalog.meter_model_register');
CREATE POLICY via_model ON catalog.meter_model_register
  USING (EXISTS (SELECT 1 FROM catalog.meter_model m WHERE m.id = meter_model_id));
SELECT ops.enable_rls('catalog.meter_model_capability');
CREATE POLICY via_model ON catalog.meter_model_capability
  USING (EXISTS (SELECT 1 FROM catalog.meter_model m WHERE m.id = meter_model_id));
SELECT ops.enable_rls('catalog.policy_version');
CREATE POLICY via_policy ON catalog.policy_version
  USING (EXISTS (SELECT 1 FROM catalog.policy p WHERE p.id = policy_id));
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['catalog.decoder_version','catalog.decoder_test_case','catalog.decoder_test_suite'] LOOP
    PERFORM ops.enable_rls(t::regclass);
    EXECUTE format('CREATE POLICY via_definition ON %s USING (EXISTS (SELECT 1 FROM catalog.decoder_definition d WHERE d.id = decoder_definition_id))', t);
  END LOOP;
END $$;
SELECT ops.enable_rls('catalog.decoder_test_run');
CREATE POLICY via_version ON catalog.decoder_test_run
  USING (EXISTS (SELECT 1 FROM catalog.decoder_version v WHERE v.id = decoder_version_id));
SELECT ops.enable_rls('catalog.decoder_test_result');
CREATE POLICY via_run ON catalog.decoder_test_result
  USING (EXISTS (SELECT 1 FROM catalog.decoder_test_run r WHERE r.id = run_id));
SELECT ops.enable_rls('catalog.decoder_test_suite_case');
CREATE POLICY via_suite ON catalog.decoder_test_suite_case
  USING (EXISTS (SELECT 1 FROM catalog.decoder_test_suite s WHERE s.id = suite_id));
SELECT ops.enable_rls('catalog.decoder_version_suite_qualification');
CREATE POLICY via_version ON catalog.decoder_version_suite_qualification
  USING (EXISTS (SELECT 1 FROM catalog.decoder_version v WHERE v.id = decoder_version_id));
SELECT ops.enable_rls('catalog.decoder_assignment');
CREATE POLICY assignment_read ON catalog.decoder_assignment FOR SELECT
  USING (organization_id IS NULL OR organization_id = (SELECT tenancy.current_org()));
CREATE POLICY assignment_write ON catalog.decoder_assignment FOR INSERT
  WITH CHECK ((organization_id = (SELECT tenancy.current_org()) AND tenancy.has_permission('decoder.assign'))
           OR (organization_id IS NULL AND tenancy.has_permission('catalog.platform')));
CREATE POLICY assignment_update ON catalog.decoder_assignment FOR UPDATE
  USING ((organization_id = (SELECT tenancy.current_org()) AND tenancy.has_permission('decoder.assign'))
      OR (organization_id IS NULL AND tenancy.has_permission('catalog.platform')));

-- Registry: meters and devices in the tenant's current custody (custody rows are tenant-filtered above).
SELECT ops.enable_rls('registry.meter');
CREATE POLICY in_custody ON registry.meter
  USING (EXISTS (SELECT 1 FROM registry.meter_custody c WHERE c.meter_id = meter.id AND c.valid_during @> now()));
SELECT ops.enable_rls('registry.meter_register');
CREATE POLICY via_meter ON registry.meter_register
  USING (EXISTS (SELECT 1 FROM registry.meter m WHERE m.id = meter_id));
SELECT ops.enable_rls('registry.communication_device');
CREATE POLICY linked_or_registered ON registry.communication_device
  USING (registered_by_organization_id = (SELECT tenancy.current_org())
      OR EXISTS (SELECT 1 FROM registry.meter_communication_link l
                  WHERE l.communication_device_id = communication_device.id AND l.superseded_by IS NULL
                    AND upper_inf(l.valid_during)));
SELECT ops.enable_rls('registry.communication_device_firmware');
CREATE POLICY via_device ON registry.communication_device_firmware
  USING (EXISTS (SELECT 1 FROM registry.communication_device d WHERE d.id = communication_device_id));
SELECT ops.enable_rls('registry.device_identity');
CREATE POLICY via_device ON registry.device_identity
  USING (EXISTS (SELECT 1 FROM registry.communication_device d WHERE d.id = communication_device_id));

-- Platform-wide vocabulary readable by everyone.
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['catalog.measurement_type','catalog.capability','catalog.identity_namespace','tenancy.permission',
                           'tenancy.role_permission'] LOOP
    PERFORM ops.enable_rls(t::regclass);
    EXECUTE format('CREATE POLICY shared_read ON %s FOR SELECT USING (true)', t);
    EXECUTE format('CREATE POLICY platform_write ON %s FOR INSERT WITH CHECK (tenancy.has_permission(''catalog.platform''))', t);
  END LOOP;
END $$;
