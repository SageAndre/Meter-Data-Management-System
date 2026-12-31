-- One meter's last uplink without working out every meter's (follows 0032, D-93). The view's meter_id came out of
-- client.last_uplink, so a query for one meter ran that function for every meter and then kept one row. Taken from
-- the custody row instead, the meter is known before the function runs. Same columns, same rows.
CREATE OR REPLACE VIEW client.meter_last_uplink WITH (security_invoker = true) AS
SELECT cu.organization_id, cu.meter_id, u.raw_message_id, u.received_at, u.uplink_at, u.uplink_at_basis,
       u.fport, u.payload_status, u.gateway_ref, u.rssi, u.snr, u.gateway_count
  FROM (SELECT DISTINCT c.organization_id, c.meter_id FROM registry.meter_custody c) cu
  CROSS JOIN LATERAL client.last_uplink(cu.organization_id, cu.meter_id) u;

-- At most one row, not the 1,000 PostgreSQL assumes for a function: with that guess the planner prepared the meter
-- list and summary for a million rows.
ALTER FUNCTION client.last_uplink(uuid, uuid) ROWS 1;
