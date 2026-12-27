-- Fast reads: the screens must not get slower as message history grows.
--
-- The last uplink of a meter was found by building the last uplink of every meter from every message, reception
-- by reception. A list of meters could make PostgreSQL do that once per meter, so the time grew with meters times
-- messages: the dashboard, the clients, the meters list and the map all wait for it. Here each resolution keeps
-- its message's uplink time, indexed per meter, and the views read one index entry per meter.
--
-- No answer changes: the uplink time is still the earliest gateway time, else the received time (D-41), and it is
-- worked out by the database from the stored receptions, never given by a caller.
--
-- (0031 belongs to the reprocessing work; the two do not depend on each other and apply in either order.)

-- ---------------------------------------------------------------------------
-- 1. The uplink time, kept on the resolution. A message's receptions are written with the message and never
--    change, so neither does this.
-- ---------------------------------------------------------------------------
ALTER TABLE ingest.message_resolution
  ADD COLUMN uplink_at timestamptz NULL,
  ADD COLUMN uplink_at_basis text NULL CHECK (uplink_at_basis IN ('gateway_time', 'received_time'));
COMMENT ON COLUMN ingest.message_resolution.uplink_at IS
  'When the message was sent as the network heard it: earliest gateway time, else received time. Set by the database; never the meter clock.';

CREATE FUNCTION ingest.set_uplink_time() RETURNS trigger
  LANGUAGE plpgsql SET search_path = pg_catalog, ingest AS $$
DECLARE v_first timestamptz;
BEGIN
  SELECT min(g.gateway_time) INTO v_first FROM ingest.gateway_reception g
   WHERE g.raw_message_id = NEW.raw_message_id AND g.raw_message_received_at = NEW.raw_message_received_at;
  NEW.uplink_at := coalesce(v_first, NEW.raw_message_received_at);
  NEW.uplink_at_basis := CASE WHEN v_first IS NULL THEN 'received_time' ELSE 'gateway_time' END;
  RETURN NEW;
END $$;
CREATE TRIGGER message_resolution_uplink_time BEFORE INSERT ON ingest.message_resolution
  FOR EACH ROW EXECUTE FUNCTION ingest.set_uplink_time();

-- Existing rows. The guards that keep resolutions unchanged are off for this statement only, in this transaction.
ALTER TABLE ingest.message_resolution DISABLE TRIGGER USER;
UPDATE ingest.message_resolution r
   SET uplink_at = coalesce(g.first_at, r.raw_message_received_at),
       uplink_at_basis = CASE WHEN g.first_at IS NULL THEN 'received_time' ELSE 'gateway_time' END
  FROM ingest.message_resolution x
  LEFT JOIN (SELECT raw_message_id, raw_message_received_at, min(gateway_time) AS first_at
               FROM ingest.gateway_reception GROUP BY 1, 2) g
         ON g.raw_message_id = x.raw_message_id AND g.raw_message_received_at = x.raw_message_received_at
 WHERE x.id = r.id;
ALTER TABLE ingest.message_resolution ENABLE TRIGGER USER;
ALTER TABLE ingest.message_resolution ALTER COLUMN uplink_at SET NOT NULL, ALTER COLUMN uplink_at_basis SET NOT NULL;

-- ---------------------------------------------------------------------------
-- 2. Indexes for "the latest of a meter" and "the latest messages".
-- ---------------------------------------------------------------------------
CREATE INDEX message_resolution_last_uplink ON ingest.message_resolution
  (organization_id, meter_id, uplink_at DESC, raw_message_received_at DESC)
  WHERE superseded_by IS NULL AND outcome = 'resolved';
CREATE INDEX raw_message_newest ON ingest.raw_message (organization_id, received_at DESC, id DESC);
CREATE INDEX meter_reading_last_received ON observation.meter_reading
  (organization_id, meter_id, received_at DESC, measured_at DESC) WHERE superseded_by IS NULL;
CREATE INDEX meter_event_last ON observation.meter_event
  (organization_id, meter_id, event_type_id, occurred_at DESC, received_at DESC) WHERE superseded_by IS NULL;

-- ---------------------------------------------------------------------------
-- 3. The last uplink per organization and meter, one index lookup each. The meters are the ones the
--    organization has or had in custody; a message only ever resolves to such a meter.
-- ---------------------------------------------------------------------------
CREATE OR REPLACE VIEW client.meter_last_uplink WITH (security_invoker = true) AS
SELECT c.organization_id, c.meter_id, m.id AS raw_message_id, m.received_at, r.uplink_at, r.uplink_at_basis,
       m.fport, m.payload_status, best.gateway_ref, best.rssi, best.snr, n.gateway_count
  FROM registry.meter_custody c
  CROSS JOIN LATERAL (
    SELECT x.raw_message_id, x.raw_message_received_at, x.uplink_at, x.uplink_at_basis
      FROM ingest.message_resolution x
     WHERE x.organization_id = c.organization_id AND x.meter_id = c.meter_id
       AND x.outcome = 'resolved' AND x.superseded_by IS NULL
     ORDER BY x.uplink_at DESC, x.raw_message_received_at DESC
     LIMIT 1) r
  JOIN ingest.raw_message m ON m.organization_id = c.organization_id AND m.id = r.raw_message_id
                           AND m.received_at = r.raw_message_received_at
  CROSS JOIN LATERAL (
    SELECT count(*) AS gateway_count FROM ingest.gateway_reception gr
     WHERE gr.raw_message_id = r.raw_message_id AND gr.raw_message_received_at = r.raw_message_received_at) n
  LEFT JOIN LATERAL (
    SELECT gr.gateway_ref, gr.rssi, gr.snr
      FROM ingest.gateway_reception gr
     WHERE gr.raw_message_id = r.raw_message_id AND gr.raw_message_received_at = r.raw_message_received_at
     ORDER BY gr.snr DESC NULLS LAST, gr.rssi DESC NULLS LAST, gr.gateway_ref
     LIMIT 1) best ON true
 -- A meter that left and came back has several custody rows: only the latest one gives a row here.
 WHERE NOT EXISTS (SELECT 1 FROM registry.meter_custody later
                    WHERE later.organization_id = c.organization_id AND later.meter_id = c.meter_id
                      AND lower(later.valid_during) > lower(c.valid_during));
