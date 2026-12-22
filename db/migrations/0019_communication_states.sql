-- W2: communication states (operational workspace plan v0.1, OW-P4), replacing D-41's rolling 24 h online rule.
--
-- A meter is Online, Delayed, Offline or Unknown, judged at read time from its last uplink against the
-- reporting profile that applies to it. The state is never stored in place of the evidence: every reader
-- gets the last uplink time, its basis and the profile used alongside the state.
--
-- PROVISIONAL DEFAULT (OW-Q1 not yet answered by the product owner): every organization starts with a
-- default assignment to the platform profile "24 h expected, 72 h offline", marked basis
-- 'provisional_default'. Organizations can change it; a confirmed answer changes only data, not schema.
--
-- Usage boundaries (today, month to date) are unchanged: calendar days in the organization's time zone.

-- ---------------------------------------------------------------------------
-- 1. Reporting profiles: how often a meter should report and when silence becomes Offline.
--    Platform rows (organization_id NULL) are shared; organizations may add their own. The intervals of a
--    profile never change once created, so a past state can always be explained by the profile used:
--    a different interval is a new profile.
-- ---------------------------------------------------------------------------
CREATE TABLE catalog.reporting_profile (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  organization_id uuid NULL REFERENCES tenancy.organization(id),
  code text NOT NULL CHECK (code ~ '^[a-z0-9][a-z0-9_-]{0,63}$'),
  name text NOT NULL CHECK (length(trim(name)) > 0),
  expected_interval interval NOT NULL CHECK (expected_interval > interval '0'),
  offline_after interval NOT NULL,
  -- Where the intervals come from (D-44: evidence levels are never interchangeable).
  basis text NOT NULL DEFAULT 'configured'
    CHECK (basis IN ('provisional_default', 'configured', 'inferred', 'manufacturer_documented', 'experimentally_verified')),
  note text NULL,
  active boolean NOT NULL DEFAULT true,
  created_at timestamptz NOT NULL DEFAULT now(),
  CHECK (offline_after >= expected_interval),
  UNIQUE NULLS NOT DISTINCT (organization_id, code)
);
CREATE TRIGGER reporting_profile_update BEFORE UPDATE ON catalog.reporting_profile
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only('name', 'note', 'active');

SELECT ops.enable_rls('catalog.reporting_profile');
CREATE POLICY catalog_read ON catalog.reporting_profile FOR SELECT
  USING (organization_id IS NULL OR organization_id = (SELECT tenancy.current_org()));
CREATE POLICY catalog_write ON catalog.reporting_profile FOR INSERT
  WITH CHECK ((organization_id = (SELECT tenancy.current_org()) AND tenancy.has_permission('catalog.manage'))
              OR (organization_id IS NULL AND tenancy.has_permission('catalog.platform')));
CREATE POLICY catalog_update ON catalog.reporting_profile FOR UPDATE
  USING ((organization_id = (SELECT tenancy.current_org()) AND tenancy.has_permission('catalog.manage'))
         OR (organization_id IS NULL AND tenancy.has_permission('catalog.platform')));
GRANT SELECT, INSERT, UPDATE ON catalog.reporting_profile TO mdms_app;
GRANT SELECT ON catalog.reporting_profile TO mdms_readonly, mdms_definer;

INSERT INTO catalog.reporting_profile (organization_id, code, name, expected_interval, offline_after, basis, note)
VALUES (NULL, 'default-24h-72h', 'Daily reporting (24 h expected, offline after 72 h)', interval '24 hours',
        interval '72 hours', 'provisional_default',
        'Provisional default pending the product owner''s answer to OW-Q1. Not derived from any manufacturer documentation.');

-- ---------------------------------------------------------------------------
-- 2. Which profile applies: effective-dated assignments, most specific first
--    (meter, then meter model, then organization; none gives Unknown).
-- ---------------------------------------------------------------------------
CREATE TABLE client.reporting_profile_assignment (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  organization_id uuid NOT NULL REFERENCES tenancy.organization(id),
  scope text NOT NULL CHECK (scope IN ('organization', 'meter_model', 'meter')),
  meter_model_id uuid NULL REFERENCES catalog.meter_model(id),
  meter_id uuid NULL REFERENCES registry.meter(id),
  reporting_profile_id uuid NOT NULL REFERENCES catalog.reporting_profile(id),
  valid_during tstzrange NOT NULL DEFAULT tstzrange(now(), NULL),
  basis text NOT NULL DEFAULT 'configured' CHECK (basis IN ('provisional_default', 'configured')),
  reason text NULL,
  created_by uuid NULL REFERENCES tenancy.app_user(id),
  created_at timestamptz NOT NULL DEFAULT now(),
  CHECK ((scope = 'organization' AND meter_model_id IS NULL AND meter_id IS NULL)
      OR (scope = 'meter_model' AND meter_model_id IS NOT NULL AND meter_id IS NULL)
      OR (scope = 'meter' AND meter_id IS NOT NULL AND meter_model_id IS NULL)),
  CHECK (NOT isempty(valid_during) AND lower(valid_during) IS NOT NULL),
  -- One profile at a time for each target.
  EXCLUDE USING gist (organization_id WITH =, scope WITH =, (coalesce(meter_id, meter_model_id, organization_id)) WITH =,
                      valid_during WITH &&)
);
CREATE INDEX ON client.reporting_profile_assignment (organization_id, scope, coalesce(meter_id, meter_model_id, organization_id));

-- An assignment may only be closed (its end set once); its start, target and profile never change.
CREATE FUNCTION client.reporting_assignment_guard() RETURNS trigger
  LANGUAGE plpgsql SET search_path = pg_catalog, client, catalog, registry AS $$
BEGIN
  IF TG_OP = 'UPDATE' THEN
    IF lower(NEW.valid_during) IS DISTINCT FROM lower(OLD.valid_during) OR upper(OLD.valid_during) IS NOT NULL
       OR upper(NEW.valid_during) IS NULL THEN
      RAISE EXCEPTION 'assignment_closed_or_start_changed' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
  END IF;
  -- Profile must be shared or the organization's own.
  IF NOT EXISTS (SELECT 1 FROM catalog.reporting_profile p
                  WHERE p.id = NEW.reporting_profile_id AND p.active
                    AND (p.organization_id IS NULL OR p.organization_id = NEW.organization_id)) THEN
    RAISE EXCEPTION 'reporting_profile_not_available' USING ERRCODE = 'foreign_key_violation';
  END IF;
  -- A meter override only for a meter in the organization's custody.
  IF NEW.scope = 'meter' AND NOT EXISTS (
       SELECT 1 FROM registry.meter_custody c
        WHERE c.meter_id = NEW.meter_id AND c.organization_id = NEW.organization_id AND c.valid_during && NEW.valid_during) THEN
    RAISE EXCEPTION 'meter_not_in_custody' USING ERRCODE = 'foreign_key_violation';
  END IF;
  IF NEW.scope = 'meter_model' AND NOT EXISTS (
       SELECT 1 FROM catalog.meter_model m
        WHERE m.id = NEW.meter_model_id AND (m.organization_id IS NULL OR m.organization_id = NEW.organization_id)) THEN
    RAISE EXCEPTION 'meter_model_not_available' USING ERRCODE = 'foreign_key_violation';
  END IF;
  RETURN NEW;
END $$;
ALTER FUNCTION client.reporting_assignment_guard() OWNER TO mdms_definer;
CREATE TRIGGER reporting_assignment_insert BEFORE INSERT ON client.reporting_profile_assignment
  FOR EACH ROW EXECUTE FUNCTION client.reporting_assignment_guard();
CREATE TRIGGER reporting_assignment_update BEFORE UPDATE ON client.reporting_profile_assignment
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only('valid_during');
CREATE TRIGGER reporting_assignment_close BEFORE UPDATE ON client.reporting_profile_assignment
  FOR EACH ROW EXECUTE FUNCTION client.reporting_assignment_guard();

SELECT ops.enable_rls('client.reporting_profile_assignment');
CREATE POLICY tenant_read ON client.reporting_profile_assignment FOR SELECT
  USING (organization_id = (SELECT tenancy.current_org()));
CREATE POLICY tenant_insert ON client.reporting_profile_assignment FOR INSERT
  WITH CHECK (organization_id = (SELECT tenancy.current_org()) AND tenancy.has_permission('catalog.manage'));
CREATE POLICY tenant_update ON client.reporting_profile_assignment FOR UPDATE
  USING (organization_id = (SELECT tenancy.current_org()) AND tenancy.has_permission('catalog.manage'))
  WITH CHECK (organization_id = (SELECT tenancy.current_org()));
GRANT SELECT, INSERT, UPDATE ON client.reporting_profile_assignment TO mdms_app;
GRANT SELECT ON client.reporting_profile_assignment TO mdms_readonly;
GRANT SELECT, INSERT ON client.reporting_profile_assignment TO mdms_definer;

-- Every organization starts on the provisional platform default; it may choose another at any time.
CREATE FUNCTION client.seed_default_reporting_profile() RETURNS trigger
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, client, catalog AS $$
BEGIN
  INSERT INTO client.reporting_profile_assignment (organization_id, scope, reporting_profile_id, valid_during, basis, reason)
  SELECT NEW.id, 'organization', p.id, tstzrange(NEW.created_at, NULL), 'provisional_default',
         'Provisional default pending OW-Q1'
    FROM catalog.reporting_profile p WHERE p.organization_id IS NULL AND p.code = 'default-24h-72h';
  RETURN NEW;
END $$;
ALTER FUNCTION client.seed_default_reporting_profile() OWNER TO mdms_definer;
CREATE TRIGGER organization_default_reporting_profile AFTER INSERT ON tenancy.organization
  FOR EACH ROW EXECUTE FUNCTION client.seed_default_reporting_profile();

-- Existing organizations: from their creation, so their history is judged by the same default.
INSERT INTO client.reporting_profile_assignment (organization_id, scope, reporting_profile_id, valid_during, basis, reason)
SELECT o.id, 'organization', p.id, tstzrange(o.created_at, NULL), 'provisional_default', 'Provisional default pending OW-Q1'
  FROM tenancy.organization o
  CROSS JOIN catalog.reporting_profile p
 WHERE p.organization_id IS NULL AND p.code = 'default-24h-72h';

-- The profile that applies to a meter at a moment, for the caller's organization.
CREATE FUNCTION client.reporting_profile_at(p_meter uuid, p_at timestamptz DEFAULT now())
  RETURNS TABLE (reporting_profile_id uuid, code text, name text, expected_interval interval, offline_after interval,
                 profile_basis text, source text, assignment_id uuid, assignment_basis text)
  LANGUAGE sql STABLE SET search_path = pg_catalog, client, catalog, registry, tenancy AS $$
  SELECT p.id, p.code, p.name, p.expected_interval, p.offline_after, p.basis, a.scope, a.id, a.basis
    FROM client.reporting_profile_assignment a
    JOIN catalog.reporting_profile p ON p.id = a.reporting_profile_id
   WHERE a.organization_id = (SELECT tenancy.current_org())
     AND a.valid_during @> p_at
     AND ((a.scope = 'meter' AND a.meter_id = p_meter)
       OR (a.scope = 'meter_model' AND a.meter_model_id = (SELECT m.model_id FROM registry.meter m WHERE m.id = p_meter))
       OR a.scope = 'organization')
   ORDER BY CASE a.scope WHEN 'meter' THEN 1 WHEN 'meter_model' THEN 2 ELSE 3 END
   LIMIT 1
$$;
GRANT EXECUTE ON FUNCTION client.reporting_profile_at(uuid, timestamptz) TO mdms_app, mdms_readonly;

-- The four states. Unknown when no profile applies or the meter has never reported.
CREATE FUNCTION client.communication_state(p_last timestamptz, p_expected interval, p_offline interval,
                                           p_at timestamptz DEFAULT now())
  RETURNS text LANGUAGE sql IMMUTABLE AS $$
  SELECT CASE
           WHEN p_last IS NULL OR p_expected IS NULL OR p_offline IS NULL THEN 'unknown'
           WHEN p_at - p_last <= p_expected THEN 'online'
           WHEN p_at - p_last <= p_offline THEN 'delayed'
           ELSE 'offline'
         END
$$;
GRANT EXECUTE ON FUNCTION client.communication_state(timestamptz, interval, interval, timestamptz) TO mdms_app, mdms_readonly;

-- ---------------------------------------------------------------------------
-- 3. Communication per meter in the caller's custody now: the state with the evidence behind it.
-- ---------------------------------------------------------------------------
CREATE VIEW client.meter_communication WITH (security_invoker = true) AS
SELECT c.organization_id, c.meter_id,
       u.uplink_at AS last_uplink_at, u.uplink_at_basis AS last_uplink_basis, u.received_at AS last_received_at,
       u.raw_message_id AS last_raw_message_id, u.gateway_ref AS best_gateway, u.rssi, u.snr, u.gateway_count,
       rp.reporting_profile_id, rp.code AS reporting_profile_code, rp.name AS reporting_profile_name,
       rp.expected_interval, rp.offline_after, rp.profile_basis AS reporting_profile_basis,
       rp.source AS reporting_profile_source, rp.assignment_basis,
       client.communication_state(u.uplink_at, rp.expected_interval, rp.offline_after) AS communication_state,
       u.uplink_at + rp.expected_interval AS delayed_from,
       u.uplink_at + rp.offline_after AS offline_from
  FROM registry.meter_custody c
  LEFT JOIN client.meter_last_uplink u ON u.meter_id = c.meter_id
  LEFT JOIN LATERAL client.reporting_profile_at(c.meter_id, now()) rp ON true
 WHERE c.valid_during @> now() AND c.organization_id = (SELECT tenancy.current_org());
GRANT SELECT ON client.meter_communication TO mdms_app, mdms_readonly;

-- ---------------------------------------------------------------------------
-- 4. Meter summary and client overview follow the four states (views replaced; columns only added).
--    online       = state is Online
--    offline_since = last uplink whenever the meter is not Online (as before)
-- ---------------------------------------------------------------------------
CREATE OR REPLACE VIEW client.meter_summary WITH (security_invoker = true) AS
SELECT a.organization_id, a.customer_id, a.site_id, s.name AS site_name, a.measurement_point_id,
       mp.name AS measurement_point_name, mp.purpose, a.installation_id, a.meter_id,
       mt.manufacturer_serial_as_printed AS serial, cu.meter_number,
       NOT (a.definite_during @> now()) AS installation_uncertain,
       u.uplink_at AS last_uplink_at, u.uplink_at_basis AS last_uplink_basis, u.gateway_ref AS best_gateway,
       u.rssi, u.snr, u.gateway_count,
       st.state = 'online' AS online,
       CASE WHEN st.state <> 'online' THEN u.uplink_at END AS offline_since,
       lr.clock_quality = 'deviation_exceeds_policy' AS clock_check_failed,
       lr.quality_status = 'suspect' AS last_reading_suspect,
       lr.measured_at AS last_reading_at,
       coalesce(al.active_alarms, '{}') AS active_alarms,
       (u.raw_message_id IS NOT NULL AND u.payload_status = 'normal' AND NOT EXISTS (
          SELECT 1 FROM decoding.decoded_message d
           WHERE d.raw_message_id = u.raw_message_id AND d.raw_message_received_at = u.received_at AND d.is_current))
         AS last_uplink_not_decoded,
       st.state AS communication_state,
       rp.reporting_profile_id, rp.name AS reporting_profile_name, rp.source AS reporting_profile_source,
       rp.profile_basis AS reporting_profile_basis, rp.expected_interval, rp.offline_after
  FROM client.meter_assignment a
  JOIN client.site s ON s.id = a.site_id
  JOIN client.measurement_point mp ON mp.id = a.measurement_point_id
  JOIN registry.meter mt ON mt.id = a.meter_id
  LEFT JOIN registry.meter_custody cu ON cu.meter_id = a.meter_id AND cu.organization_id = a.organization_id
                                     AND cu.valid_during @> now()
  LEFT JOIN client.meter_last_uplink u ON u.meter_id = a.meter_id
  LEFT JOIN LATERAL client.reporting_profile_at(a.meter_id, now()) rp ON true
  CROSS JOIN LATERAL (SELECT client.communication_state(u.uplink_at, rp.expected_interval, rp.offline_after) AS state) st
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

CREATE OR REPLACE VIEW client.client_overview WITH (security_invoker = true) AS
SELECT c.organization_id, c.id AS customer_id, c.name, c.customer_type, c.reference, c.status,
       (SELECT count(*) FROM client.customer_site cs WHERE cs.customer_id = c.id AND cs.valid_during @> now()) AS sites,
       (SELECT count(*) FROM client.customer_site cs JOIN client.measurement_point mp ON mp.site_id = cs.site_id
         WHERE cs.customer_id = c.id AND cs.valid_during @> now()) AS measurement_points,
       count(ms.meter_id) AS meters_installed,
       count(ms.meter_id) FILTER (WHERE ms.communication_state = 'online') AS meters_online,
       count(ms.meter_id) FILTER (WHERE ms.communication_state = 'offline') AS meters_offline,
       count(ms.meter_id) FILTER (WHERE cardinality(ms.active_alarms) > 0) AS meters_with_alarms,
       count(ms.meter_id) FILTER (WHERE ms.communication_state = 'delayed') AS meters_delayed,
       count(ms.meter_id) FILTER (WHERE ms.communication_state = 'unknown') AS meters_unknown
  FROM client.customer c
  LEFT JOIN client.meter_summary ms ON ms.customer_id = c.id
 GROUP BY c.organization_id, c.id;
