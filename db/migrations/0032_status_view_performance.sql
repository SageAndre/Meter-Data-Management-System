-- Status views without a scan of every message (D-93). client.meter_last_uplink worked out the last uplink
-- of every message ever received and then kept one per meter; the meter summary, client overview and meter
-- communication joined it, so every screen that shows a meter's state read the whole message history.
-- The last uplink is now worked out per meter by client.last_uplink, which reads only that meter's latest
-- messages. Same rule as before (0011): uplink time is the earliest gateway time, else the received time;
-- never the meter clock (D-41). Same columns, same results.

-- The meter's resolved messages, most recently received first.
CREATE INDEX message_resolution_meter_received ON ingest.message_resolution
  (organization_id, meter_id, raw_message_received_at DESC)
  WHERE superseded_by IS NULL AND outcome = 'resolved';

-- The meter's latest reading (meter summary).
CREATE INDEX meter_reading_latest ON observation.meter_reading (meter_id, received_at DESC, measured_at DESC)
  WHERE superseded_by IS NULL;

-- Last uplink of one meter in one organization. Messages are read most recently received first, keeping the
-- latest uplink time (ties: the later received). Reading stops once a message was received more than a day
-- before the latest uplink time found: an earlier message can only have a later uplink time if its gateway
-- clock was more than a day ahead. Not SECURITY DEFINER: the caller's row security applies, as in the view.
CREATE FUNCTION client.last_uplink(p_org uuid, p_meter uuid)
  RETURNS TABLE (organization_id uuid, meter_id uuid, raw_message_id uuid, received_at timestamptz,
                 uplink_at timestamptz, uplink_at_basis text, fport integer, payload_status text,
                 gateway_ref text, rssi smallint, snr numeric, gateway_count bigint)
  LANGUAGE plpgsql STABLE SET search_path = pg_catalog AS $$
DECLARE
  x record; g record;
  v_id uuid; v_received timestamptz; v_at timestamptz; v_first timestamptz; v_count bigint;
BEGIN
  FOR x IN
    SELECT r.raw_message_id AS id, r.raw_message_received_at AS received
      FROM ingest.message_resolution r
     WHERE r.organization_id = p_org AND r.meter_id = p_meter AND r.superseded_by IS NULL AND r.outcome = 'resolved'
     ORDER BY r.raw_message_received_at DESC
  LOOP
    EXIT WHEN v_at IS NOT NULL AND x.received + interval '1 day' < v_at;
    SELECT min(gr.gateway_time) AS first_time, count(*) AS n INTO g
      FROM ingest.gateway_reception gr
     WHERE gr.raw_message_id = x.id AND gr.raw_message_received_at = x.received;
    IF v_at IS NULL OR coalesce(g.first_time, x.received) > v_at
       OR (coalesce(g.first_time, x.received) = v_at AND x.received > v_received) THEN
      v_id := x.id; v_received := x.received; v_at := coalesce(g.first_time, x.received);
      v_first := g.first_time; v_count := g.n;
    END IF;
  END LOOP;
  IF v_id IS NULL THEN
    RETURN;
  END IF;
  RETURN QUERY
  SELECT m.organization_id, p_meter, m.id, m.received_at, v_at,
         CASE WHEN v_first IS NOT NULL THEN 'gateway_time' ELSE 'received_time' END,
         m.fport, m.payload_status, best.gateway_ref, best.rssi, best.snr, v_count
    FROM ingest.raw_message m
    LEFT JOIN LATERAL (
      SELECT gr.gateway_ref, gr.rssi, gr.snr
        FROM ingest.gateway_reception gr
       WHERE gr.raw_message_id = m.id AND gr.raw_message_received_at = m.received_at
       ORDER BY gr.snr DESC NULLS LAST, gr.rssi DESC NULLS LAST, gr.gateway_ref
       LIMIT 1) best ON true
   WHERE m.organization_id = p_org AND m.id = v_id AND m.received_at = v_received;
END
$$;
REVOKE EXECUTE ON FUNCTION client.last_uplink(uuid, uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION client.last_uplink(uuid, uuid) TO mdms_app, mdms_readonly, mdms_definer;

-- One row per meter that has been in an organization's custody and has a resolved message there.
CREATE OR REPLACE VIEW client.meter_last_uplink WITH (security_invoker = true) AS
SELECT u.*
  FROM (SELECT DISTINCT c.organization_id, c.meter_id FROM registry.meter_custody c) cu
  CROSS JOIN LATERAL client.last_uplink(cu.organization_id, cu.meter_id) u;

CREATE OR REPLACE VIEW client.meter_communication WITH (security_invoker = true) AS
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
  LEFT JOIN LATERAL client.last_uplink(c.organization_id, c.meter_id) u ON true
  LEFT JOIN LATERAL client.reporting_profile_at(c.meter_id, now()) rp ON true
 WHERE c.valid_during @> now() AND c.organization_id = (SELECT tenancy.current_org());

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
  LEFT JOIN LATERAL client.last_uplink(a.organization_id, a.meter_id) u ON true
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
