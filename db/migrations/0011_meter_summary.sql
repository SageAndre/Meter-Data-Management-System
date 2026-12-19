-- Client view stage, step 2 (design v0.1 §7, CV-P7, CV-P8): organization time zone, client-view
-- policies (CV-Q defaults pending confirmation), last uplink, per-client meter summary and client overview.
-- Usage today / month to date is added to the summary in step 4 (usage calculation).

-- ---------------------------------------------------------------------------
-- CV-P7: the organization time zone is for calendar boundaries and display only, never for meter clocks.
-- ---------------------------------------------------------------------------
INSERT INTO tenancy.permission (code) VALUES ('organization.manage');

CREATE FUNCTION tenancy.check_time_zone() RETURNS trigger
  LANGUAGE plpgsql AS $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_timezone_names WHERE name = NEW.default_time_zone) THEN
    RAISE EXCEPTION 'unknown_time_zone: % is not an IANA time zone name', NEW.default_time_zone
      USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER organization_time_zone BEFORE INSERT OR UPDATE OF default_time_zone ON tenancy.organization
  FOR EACH ROW EXECUTE FUNCTION tenancy.check_time_zone();

CREATE FUNCTION tenancy.set_time_zone(p_zone text) RETURNS void
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, tenancy AS $$
DECLARE v_org uuid := tenancy.current_org(); v_old text;
BEGIN
  IF v_org IS NULL OR NOT tenancy.has_permission('organization.manage') THEN
    RAISE EXCEPTION 'permission_denied: organization.manage required' USING ERRCODE = 'insufficient_privilege';
  END IF;
  SELECT default_time_zone INTO v_old FROM tenancy.organization WHERE id = v_org FOR UPDATE;
  UPDATE tenancy.organization SET default_time_zone = p_zone WHERE id = v_org;
  PERFORM audit.write('set_time_zone', 'tenancy', 'organization', v_org,
                      jsonb_build_object('from', v_old, 'to', p_zone), NULL, v_org);
END $$;
ALTER FUNCTION tenancy.set_time_zone(text) OWNER TO mdms_definer;
REVOKE ALL ON FUNCTION tenancy.set_time_zone(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION tenancy.set_time_zone(text) TO mdms_app;
GRANT UPDATE (default_time_zone) ON tenancy.organization TO mdms_definer;

-- ---------------------------------------------------------------------------
-- Client-view policies. Platform defaults (organization_id NULL) are the CV-Q1..Q6 proposed defaults,
-- pending the product owner's confirmation (decision register U-CV). An organization's own active
-- version overrides individual keys.
-- ---------------------------------------------------------------------------
ALTER TABLE catalog.policy DROP CONSTRAINT policy_policy_type_check;
ALTER TABLE catalog.policy ADD CONSTRAINT policy_policy_type_check CHECK (policy_type IN (
  'transmission_correlation','identity_resolution','clock_validity','delivery_delay','reading_creation',
  'session_lifetime','meter_summary','usage','reconciliation'));

WITH p AS (
  INSERT INTO catalog.policy (organization_id, policy_type, code) VALUES
    (NULL, 'meter_summary', 'default'), (NULL, 'usage', 'default'), (NULL, 'reconciliation', 'default')
  RETURNING id, policy_type)
INSERT INTO catalog.policy_version (policy_id, version, parameters, valid_during, status)
SELECT p.id, 1, CASE p.policy_type
    WHEN 'meter_summary' THEN '{"signal": "best_reception", "pending": "CV-Q3"}'::jsonb
    WHEN 'usage' THEN '{"include_suspect": true, "boundary_tolerance": "PT2H", "missing_uplink_tolerance": "PT26H",
                       "pending": ["CV-Q1", "CV-Q5"]}'::jsonb
    WHEN 'reconciliation' THEN '{"allow_proration": true, "tolerance_percent": {"utility_vs_bulk": "2", "bulk_vs_zones": "5"},
                                "finalize": "any_permitted_user", "pending": ["CV-Q2", "CV-Q4", "CV-Q6"]}'::jsonb
  END, tstzrange('2026-01-01', NULL), 'active'
FROM p;

-- The parameters in force for the current organization at a time: platform default, overridden key by key
-- by the organization's own active version.
CREATE FUNCTION client.policy_parameters(p_type text, p_at timestamptz DEFAULT now()) RETURNS jsonb
  LANGUAGE sql STABLE SET search_path = pg_catalog, catalog AS $$
  SELECT coalesce((SELECT v.parameters FROM catalog.policy p JOIN catalog.policy_version v ON v.policy_id = p.id
                    WHERE p.organization_id IS NULL AND p.policy_type = p_type AND p.code = 'default'
                      AND v.status = 'active' AND v.valid_during @> p_at), '{}'::jsonb)
      || coalesce((SELECT v.parameters FROM catalog.policy p JOIN catalog.policy_version v ON v.policy_id = p.id
                    WHERE p.organization_id = (SELECT tenancy.current_org()) AND p.policy_type = p_type
                      AND p.code = 'default' AND v.status = 'active' AND v.valid_during @> p_at), '{}'::jsonb)
$$;
GRANT EXECUTE ON FUNCTION client.policy_parameters(text, timestamptz) TO mdms_app, mdms_readonly;

-- ---------------------------------------------------------------------------
-- Last uplink per meter (§7.2). Uplink time is the earliest gateway time, else received time: never the
-- meter clock, so a wrong meter clock cannot make a meter look online or offline (D-41).
-- ---------------------------------------------------------------------------
CREATE VIEW client.meter_last_uplink WITH (security_invoker = true) AS
SELECT DISTINCT ON (r.meter_id)
       r.organization_id, r.meter_id, m.id AS raw_message_id, m.received_at,
       coalesce(g.first_gateway_time, m.received_at) AS uplink_at,
       CASE WHEN g.first_gateway_time IS NOT NULL THEN 'gateway_time' ELSE 'received_time' END AS uplink_at_basis,
       m.fport, m.payload_status, best.gateway_ref, best.rssi, best.snr, coalesce(g.gateway_count, 0) AS gateway_count
  FROM ingest.message_resolution r
  JOIN ingest.raw_message m ON m.organization_id = r.organization_id AND m.id = r.raw_message_id
                           AND m.received_at = r.raw_message_received_at
  LEFT JOIN LATERAL (
    SELECT min(gr.gateway_time) AS first_gateway_time, count(*) AS gateway_count
      FROM ingest.gateway_reception gr
     WHERE gr.raw_message_id = m.id AND gr.raw_message_received_at = m.received_at) g ON true
  LEFT JOIN LATERAL (
    SELECT gr.gateway_ref, gr.rssi, gr.snr
      FROM ingest.gateway_reception gr
     WHERE gr.raw_message_id = m.id AND gr.raw_message_received_at = m.received_at
     ORDER BY gr.snr DESC NULLS LAST, gr.rssi DESC NULLS LAST, gr.gateway_ref
     LIMIT 1) best ON true
 WHERE r.outcome = 'resolved' AND r.superseded_by IS NULL AND r.meter_id IS NOT NULL
 ORDER BY r.meter_id, coalesce(g.first_gateway_time, m.received_at) DESC, m.received_at DESC;

-- ---------------------------------------------------------------------------
-- Meter summary: one row per meter installed at a client now (§7.2).
-- ---------------------------------------------------------------------------
CREATE VIEW client.meter_summary WITH (security_invoker = true) AS
SELECT a.organization_id, a.customer_id, a.site_id, s.name AS site_name, a.measurement_point_id,
       mp.name AS measurement_point_name, mp.purpose, a.installation_id, a.meter_id,
       mt.manufacturer_serial_as_printed AS serial, cu.meter_number,
       NOT (a.definite_during @> now()) AS installation_uncertain,
       u.uplink_at AS last_uplink_at, u.uplink_at_basis AS last_uplink_basis, u.gateway_ref AS best_gateway,
       u.rssi, u.snr, u.gateway_count,
       coalesce(u.uplink_at >= now() - interval '24 hours', false) AS online,          -- D-41: rolling 24 h
       CASE WHEN u.uplink_at IS NULL OR u.uplink_at < now() - interval '24 hours' THEN u.uplink_at END AS offline_since,
       lr.clock_quality = 'deviation_exceeds_policy' AS clock_check_failed,
       lr.quality_status = 'suspect' AS last_reading_suspect,
       lr.measured_at AS last_reading_at,
       coalesce(al.active_alarms, '{}') AS active_alarms,
       (u.raw_message_id IS NOT NULL AND u.payload_status = 'normal' AND NOT EXISTS (
          SELECT 1 FROM decoding.decoded_message d
           WHERE d.raw_message_id = u.raw_message_id AND d.raw_message_received_at = u.received_at AND d.is_current))
         AS last_uplink_not_decoded
  FROM client.meter_assignment a
  JOIN client.site s ON s.id = a.site_id
  JOIN client.measurement_point mp ON mp.id = a.measurement_point_id
  JOIN registry.meter mt ON mt.id = a.meter_id
  LEFT JOIN registry.meter_custody cu ON cu.meter_id = a.meter_id AND cu.organization_id = a.organization_id
                                     AND cu.valid_during @> now()
  LEFT JOIN client.meter_last_uplink u ON u.meter_id = a.meter_id
  LEFT JOIN LATERAL (
    SELECT r.clock_quality, r.quality_status, r.measured_at
      FROM observation.meter_reading r
     WHERE r.meter_id = a.meter_id AND r.superseded_by IS NULL
     ORDER BY r.received_at DESC, r.measured_at DESC
     LIMIT 1) lr ON true
  LEFT JOIN LATERAL (
    SELECT array_agg(code ORDER BY code) AS active_alarms
      FROM (SELECT DISTINCT ON (e.event_type_id) e.state, t.code
              FROM observation.meter_event e JOIN catalog.measurement_type t ON t.id = e.event_type_id
             WHERE e.meter_id = a.meter_id AND e.superseded_by IS NULL AND e.state IN ('raised','cleared')
             ORDER BY e.event_type_id, e.occurred_at DESC, e.received_at DESC) last_state
     WHERE state = 'raised') al ON true
 WHERE a.possible_during @> now() AND a.site_owned_during @> now();

-- ---------------------------------------------------------------------------
-- Client overview (§7.1). Reconciliation result and data-quality issues are added in step 6.
-- ---------------------------------------------------------------------------
CREATE VIEW client.client_overview WITH (security_invoker = true) AS
SELECT c.organization_id, c.id AS customer_id, c.name, c.customer_type, c.reference, c.status,
       (SELECT count(*) FROM client.customer_site cs WHERE cs.customer_id = c.id AND cs.valid_during @> now()) AS sites,
       (SELECT count(*) FROM client.customer_site cs JOIN client.measurement_point mp ON mp.site_id = cs.site_id
         WHERE cs.customer_id = c.id AND cs.valid_during @> now()) AS measurement_points,
       count(ms.meter_id) AS meters_installed,
       count(ms.meter_id) FILTER (WHERE ms.online) AS meters_online,
       count(ms.meter_id) FILTER (WHERE NOT ms.online) AS meters_offline,
       count(ms.meter_id) FILTER (WHERE cardinality(ms.active_alarms) > 0) AS meters_with_alarms
  FROM client.customer c
  LEFT JOIN client.meter_summary ms ON ms.customer_id = c.id
 GROUP BY c.organization_id, c.id;

GRANT SELECT ON client.meter_last_uplink, client.meter_summary, client.client_overview TO mdms_app, mdms_readonly;
