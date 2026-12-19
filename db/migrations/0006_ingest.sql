-- Ingestion evidence, correlation and resolution. Spec §4.5, C-03, C-04, R-09.

CREATE TABLE ingest.integration_registration (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  organization_id uuid NOT NULL,
  integration_id uuid NOT NULL,
  device_identity_id uuid NOT NULL REFERENCES registry.device_identity(id),
  external_device_ref text NOT NULL,
  valid_during ops.period NOT NULL,
  closed_reason text NULL,
  UNIQUE (organization_id, id),
  FOREIGN KEY (organization_id, integration_id) REFERENCES ingest.integration(organization_id, id),
  EXCLUDE USING gist (integration_id WITH =, external_device_ref WITH =, valid_during WITH &&)
);
CREATE TRIGGER registration_close BEFORE UPDATE ON ingest.integration_registration
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only('valid_during', 'closed_reason');
CREATE TRIGGER registration_close_once BEFORE UPDATE ON ingest.integration_registration
  FOR EACH ROW EXECUTE FUNCTION ops.close_period_once();

CREATE TABLE ingest.import_file (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  organization_id uuid NOT NULL REFERENCES tenancy.organization(id),
  integration_id uuid NULL,
  purpose text NOT NULL CHECK (purpose IN ('meter_registration','payload_history')),
  file_name text NOT NULL,
  sha256 ops.sha256 NOT NULL,
  byte_size bigint NOT NULL,
  storage_uri text NOT NULL,
  format text NOT NULL,
  uploaded_by uuid NULL REFERENCES tenancy.app_user(id),
  uploaded_at timestamptz NOT NULL DEFAULT now(),
  status text NOT NULL DEFAULT 'registered'
    CHECK (status IN ('registered','processing','complete','partially_rejected','failed')),
  records_total integer NULL,
  records_accepted integer NULL,
  records_rejected integer NULL,
  records_duplicate integer NULL,
  UNIQUE (organization_id, id),
  UNIQUE (organization_id, purpose, sha256),
  FOREIGN KEY (organization_id, integration_id) REFERENCES ingest.integration(organization_id, id)
);

CREATE FUNCTION ingest.import_file_guard() RETURNS trigger
  LANGUAGE plpgsql AS $$
BEGIN
  IF OLD.status IN ('complete','partially_rejected','failed') THEN
    RAISE EXCEPTION 'immutable_row: import file is final' USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  IF (to_jsonb(NEW) - ARRAY['status','records_total','records_accepted','records_rejected','records_duplicate'])
     IS DISTINCT FROM
     (to_jsonb(OLD) - ARRAY['status','records_total','records_accepted','records_rejected','records_duplicate']) THEN
    RAISE EXCEPTION 'immutable_row: import file' USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER import_file_guard BEFORE UPDATE ON ingest.import_file
  FOR EACH ROW EXECUTE FUNCTION ingest.import_file_guard();

CREATE TABLE ingest.import_record (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  organization_id uuid NOT NULL,
  import_file_id uuid NOT NULL,
  record_number integer NOT NULL,
  raw_record bytea NOT NULL,
  raw_encoding text NOT NULL DEFAULT 'utf-8',
  outcome text NOT NULL DEFAULT 'pending' CHECK (outcome IN ('pending','accepted','rejected','duplicate')),
  error text NULL,
  created_entity_id uuid NULL,
  decided_at timestamptz NULL,
  UNIQUE (organization_id, id),
  UNIQUE (import_file_id, record_number),
  FOREIGN KEY (organization_id, import_file_id) REFERENCES ingest.import_file(organization_id, id)
);

CREATE FUNCTION ingest.import_record_guard() RETURNS trigger
  LANGUAGE plpgsql AS $$
BEGIN
  IF OLD.outcome <> 'pending' THEN
    RAISE EXCEPTION 'immutable_row: import record already decided' USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  IF (to_jsonb(NEW) - ARRAY['outcome','error','created_entity_id','decided_at'])
     IS DISTINCT FROM (to_jsonb(OLD) - ARRAY['outcome','error','created_entity_id','decided_at']) THEN
    RAISE EXCEPTION 'immutable_row: import record' USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  NEW.decided_at := coalesce(NEW.decided_at, now());
  RETURN NEW;
END $$;
CREATE TRIGGER import_record_guard BEFORE UPDATE ON ingest.import_record
  FOR EACH ROW EXECUTE FUNCTION ingest.import_record_guard();

-- Deliveries keep the exact received bytes (C-03).
CREATE TABLE ingest.integration_delivery (
  id uuid NOT NULL DEFAULT uuidv7(),
  received_at timestamptz NOT NULL,
  organization_id uuid NOT NULL,
  integration_id uuid NOT NULL,
  transport_message_id text NULL,
  envelope_raw bytea NOT NULL,
  envelope_sha256 ops.sha256 NOT NULL,
  envelope_format text NOT NULL,
  envelope_json jsonb NULL,
  parse_status text NOT NULL CHECK (parse_status IN ('ok','not_json','malformed')),
  import_record_id uuid NULL,
  redelivery_of_delivery_id uuid NULL,
  redelivery_of_received_at timestamptz NULL,
  PRIMARY KEY (id, received_at),
  UNIQUE (organization_id, id, received_at),
  FOREIGN KEY (organization_id, integration_id) REFERENCES ingest.integration(organization_id, id),
  FOREIGN KEY (organization_id, import_record_id) REFERENCES ingest.import_record(organization_id, id),
  CHECK (envelope_sha256 = sha256(envelope_raw)),
  CHECK (parse_status <> 'ok' OR envelope_json IS NOT NULL),
  CHECK ((redelivery_of_delivery_id IS NULL) = (redelivery_of_received_at IS NULL))
) PARTITION BY RANGE (received_at);
CREATE TABLE ingest.integration_delivery_default PARTITION OF ingest.integration_delivery DEFAULT;
CREATE INDEX delivery_transport ON ingest.integration_delivery (integration_id, transport_message_id)
  WHERE transport_message_id IS NOT NULL;
CREATE TRIGGER delivery_immutable BEFORE UPDATE ON ingest.integration_delivery
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only();

-- Raw messages: one per uplink within a delivery (C-04 payload states).
CREATE TABLE ingest.raw_message (
  id uuid NOT NULL DEFAULT uuidv7(),
  received_at timestamptz NOT NULL,
  organization_id uuid NOT NULL,
  delivery_id uuid NOT NULL,
  ordinal smallint NOT NULL,
  integration_id uuid NOT NULL,
  external_device_ref text NOT NULL,
  fport integer NULL,
  payload_status text NOT NULL CHECK (payload_status IN ('normal','empty','oversize','unavailable','malformed')),
  payload_length integer NULL,
  payload bytea NULL,
  payload_sha256 ops.sha256 NULL,
  frame_counter bigint NULL,
  network_time timestamptz NULL,
  confirmed_uplink boolean NULL,
  adapter_version text NOT NULL,
  adapter_note text NULL,
  PRIMARY KEY (id, received_at),
  UNIQUE (organization_id, id, received_at),
  UNIQUE (delivery_id, received_at, ordinal),
  FOREIGN KEY (organization_id, delivery_id, received_at)
    REFERENCES ingest.integration_delivery(organization_id, id, received_at),
  CHECK (payload_status <> 'normal' OR (payload IS NOT NULL AND payload_length = octet_length(payload)
                                        AND payload_length BETWEEN 1 AND 512 AND payload_sha256 = sha256(payload))),
  CHECK (payload_status <> 'empty' OR (payload = '\x'::bytea AND payload_length = 0 AND payload_sha256 = sha256('\x'::bytea))),
  CHECK (payload_status <> 'oversize' OR (payload IS NULL AND payload_length > 512 AND payload_sha256 IS NOT NULL)),
  CHECK (payload_status NOT IN ('unavailable','malformed') OR payload IS NULL)
) PARTITION BY RANGE (received_at);
CREATE TABLE ingest.raw_message_default PARTITION OF ingest.raw_message DEFAULT;
CREATE INDEX raw_message_device ON ingest.raw_message (organization_id, integration_id, external_device_ref, received_at);
CREATE INDEX raw_message_payload ON ingest.raw_message (organization_id, payload_sha256, received_at);
CREATE TRIGGER raw_message_immutable BEFORE UPDATE ON ingest.raw_message
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only();

CREATE TABLE ingest.gateway_reception (
  id uuid NOT NULL DEFAULT uuidv7(),
  raw_message_received_at timestamptz NOT NULL,
  raw_message_id uuid NOT NULL,
  organization_id uuid NOT NULL,
  gateway_ref text NOT NULL,
  gateway_time timestamptz NULL,
  rssi smallint NULL,
  snr numeric NULL,
  frequency_hz bigint NULL,
  data_rate text NULL,
  channel integer NULL,
  PRIMARY KEY (id, raw_message_received_at),
  FOREIGN KEY (organization_id, raw_message_id, raw_message_received_at)
    REFERENCES ingest.raw_message(organization_id, id, received_at)
) PARTITION BY RANGE (raw_message_received_at);
CREATE TABLE ingest.gateway_reception_default PARTITION OF ingest.gateway_reception DEFAULT;
CREATE INDEX gateway_reception_msg ON ingest.gateway_reception (raw_message_id, raw_message_received_at);
CREATE INDEX gateway_reception_gw ON ingest.gateway_reception (organization_id, gateway_ref, raw_message_received_at);
CREATE TRIGGER gateway_reception_immutable BEFORE UPDATE ON ingest.gateway_reception
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only();

-- Correlation (§8 of v0.3.1). Not partitioned: holds global uniqueness rules.
CREATE TABLE ingest.physical_transmission (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  organization_id uuid NOT NULL REFERENCES tenancy.organization(id),
  communication_device_id uuid NULL REFERENCES registry.communication_device(id),
  frame_counter bigint NULL,
  counter_epoch integer NULL,
  earliest_gateway_time timestamptz NULL,
  status text NOT NULL DEFAULT 'open' CHECK (status IN ('open','settled')),
  established_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (organization_id, id)
);

CREATE TABLE ingest.transmission_observation (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  organization_id uuid NOT NULL,
  physical_transmission_id uuid NOT NULL,
  raw_message_id uuid NOT NULL,
  raw_message_received_at timestamptz NOT NULL,
  correlation_status text NOT NULL CHECK (correlation_status IN ('confirmed','probable','uncertain','rejected')),
  rule_code text NOT NULL,
  policy_version_id uuid NULL REFERENCES catalog.policy_version(id),
  evidence jsonb NOT NULL DEFAULT '{}',
  is_representative boolean NOT NULL DEFAULT false,
  decided_by text NOT NULL CHECK (decided_by IN ('rule','user')),
  decided_by_user_id uuid NULL REFERENCES tenancy.app_user(id),
  recorded_at timestamptz NOT NULL DEFAULT now(),
  superseded_by uuid NULL REFERENCES ingest.transmission_observation(id),
  FOREIGN KEY (organization_id, physical_transmission_id) REFERENCES ingest.physical_transmission(organization_id, id),
  FOREIGN KEY (organization_id, raw_message_id, raw_message_received_at)
    REFERENCES ingest.raw_message(organization_id, id, received_at)
);
CREATE UNIQUE INDEX transmission_one_representative ON ingest.transmission_observation (physical_transmission_id)
  WHERE is_representative AND superseded_by IS NULL;
CREATE UNIQUE INDEX transmission_member_current ON ingest.transmission_observation
  (physical_transmission_id, raw_message_id, raw_message_received_at) WHERE superseded_by IS NULL;
CREATE TRIGGER transmission_observation_supersede BEFORE UPDATE ON ingest.transmission_observation
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only('superseded_by');
CREATE TRIGGER transmission_observation_once BEFORE UPDATE ON ingest.transmission_observation
  FOR EACH ROW EXECUTE FUNCTION ops.set_once('superseded_by');
CREATE TRIGGER physical_transmission_status BEFORE UPDATE ON ingest.physical_transmission
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only('status', 'earliest_gateway_time');

CREATE TABLE ingest.message_resolution (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  organization_id uuid NOT NULL,
  raw_message_id uuid NOT NULL,
  raw_message_received_at timestamptz NOT NULL,
  resolution_basis text NOT NULL CHECK (resolution_basis IN ('own_link','manual')),
  registration_id uuid NULL,
  link_id uuid NULL,
  meter_id uuid NULL REFERENCES registry.meter(id),
  communication_device_id uuid NULL REFERENCES registry.communication_device(id),
  event_time timestamptz NULL,
  event_time_earliest timestamptz NULL,
  event_time_latest timestamptz NULL,
  event_time_basis text NULL CHECK (event_time_basis IN ('device_clock','gateway_time','network_time','received_time_widened')),
  outcome text NOT NULL CHECK (outcome IN ('resolved','ambiguous','unresolved','outside_custody')),
  reason text NULL,
  policy_version_id uuid NULL REFERENCES catalog.policy_version(id),
  recorded_at timestamptz NOT NULL DEFAULT now(),
  superseded_by uuid NULL REFERENCES ingest.message_resolution(id) DEFERRABLE INITIALLY DEFERRED,
  UNIQUE (organization_id, id),
  UNIQUE (organization_id, id, meter_id),
  FOREIGN KEY (organization_id, raw_message_id, raw_message_received_at)
    REFERENCES ingest.raw_message(organization_id, id, received_at),
  FOREIGN KEY (organization_id, registration_id) REFERENCES ingest.integration_registration(organization_id, id),
  FOREIGN KEY (organization_id, link_id) REFERENCES registry.meter_communication_link(organization_id, id),
  CHECK ((outcome = 'resolved') = (meter_id IS NOT NULL)),
  CHECK (event_time_earliest IS NULL OR event_time_latest IS NULL OR event_time_earliest <= event_time_latest)
);
CREATE UNIQUE INDEX message_resolution_current ON ingest.message_resolution (raw_message_id, raw_message_received_at)
  WHERE superseded_by IS NULL;
CREATE INDEX message_resolution_meter ON ingest.message_resolution (organization_id, meter_id, event_time)
  WHERE superseded_by IS NULL;
CREATE TRIGGER message_resolution_supersede BEFORE UPDATE ON ingest.message_resolution
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only('superseded_by');
CREATE TRIGGER message_resolution_once BEFORE UPDATE ON ingest.message_resolution
  FOR EACH ROW EXECUTE FUNCTION ops.set_once('superseded_by');

-- ---------------------------------------------------------------------------
-- Adapter entry point (mdms_ingest). Organization comes from the integration, never from the caller.
-- p_messages: [{ordinal, external_device_ref, fport, payload_status, payload_hex, payload_length,
--               payload_sha256_hex, frame_counter, network_time, confirmed_uplink, adapter_version,
--               adapter_note, receptions: [{gateway_ref, gateway_time, rssi, snr, frequency_hz, data_rate, channel}]}]
-- ---------------------------------------------------------------------------
CREATE FUNCTION ingest.record_delivery(
    p_integration_id uuid, p_received_at timestamptz, p_transport_message_id text,
    p_envelope_raw bytea, p_envelope_format text, p_envelope_json jsonb, p_parse_status text,
    p_messages jsonb, p_import_record_id uuid DEFAULT NULL)
  RETURNS uuid
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, ingest AS $$
DECLARE
  i ingest.integration;
  v_delivery uuid := uuidv7();
  v_prev_id uuid;
  v_prev_at timestamptz;
  m jsonb; g jsonb;
  v_msg uuid;
  v_payload bytea;
  v_status text;
BEGIN
  SELECT * INTO i FROM ingest.integration WHERE id = p_integration_id AND status = 'active';
  IF i.id IS NULL THEN RAISE EXCEPTION 'integration_not_active'; END IF;

  IF p_transport_message_id IS NOT NULL THEN
    SELECT id, received_at INTO v_prev_id, v_prev_at FROM ingest.integration_delivery
     WHERE integration_id = i.id AND transport_message_id = p_transport_message_id
     ORDER BY received_at LIMIT 1;
  END IF;

  INSERT INTO ingest.integration_delivery (id, received_at, organization_id, integration_id, transport_message_id,
      envelope_raw, envelope_sha256, envelope_format, envelope_json, parse_status, import_record_id,
      redelivery_of_delivery_id, redelivery_of_received_at)
  VALUES (v_delivery, p_received_at, i.organization_id, i.id, p_transport_message_id,
      p_envelope_raw, sha256(p_envelope_raw), p_envelope_format, p_envelope_json, p_parse_status, p_import_record_id,
      v_prev_id, v_prev_at);

  FOR m IN SELECT * FROM jsonb_array_elements(coalesce(p_messages, '[]'::jsonb)) LOOP
    v_status := m->>'payload_status';
    v_payload := CASE WHEN v_status IN ('normal','empty') THEN decode(coalesce(m->>'payload_hex', ''), 'hex') END;
    INSERT INTO ingest.raw_message (received_at, organization_id, delivery_id, ordinal, integration_id, external_device_ref,
        fport, payload_status, payload_length, payload, payload_sha256, frame_counter, network_time, confirmed_uplink,
        adapter_version, adapter_note)
    VALUES (p_received_at, i.organization_id, v_delivery, (m->>'ordinal')::smallint, i.id, m->>'external_device_ref',
        (m->>'fport')::integer, v_status,
        CASE WHEN v_payload IS NOT NULL THEN octet_length(v_payload) ELSE (m->>'payload_length')::integer END,
        v_payload,
        CASE WHEN v_payload IS NOT NULL THEN sha256(v_payload) ELSE decode(m->>'payload_sha256_hex', 'hex') END,
        (m->>'frame_counter')::bigint, (m->>'network_time')::timestamptz, (m->>'confirmed_uplink')::boolean,
        m->>'adapter_version', m->>'adapter_note')
    RETURNING id INTO v_msg;
    FOR g IN SELECT * FROM jsonb_array_elements(coalesce(m->'receptions', '[]'::jsonb)) LOOP
      INSERT INTO ingest.gateway_reception (raw_message_received_at, raw_message_id, organization_id, gateway_ref,
          gateway_time, rssi, snr, frequency_hz, data_rate, channel)
      VALUES (p_received_at, v_msg, i.organization_id, g->>'gateway_ref', (g->>'gateway_time')::timestamptz,
          (g->>'rssi')::smallint, (g->>'snr')::numeric, (g->>'frequency_hz')::bigint, g->>'data_rate', (g->>'channel')::integer);
    END LOOP;
  END LOOP;
  RETURN v_delivery;
END $$;

-- Identity lookup for adapters and the resolution worker; returns only what resolution needs.
CREATE FUNCTION ingest.lookup_registration(p_integration_id uuid, p_external_device_ref text, p_at timestamptz)
  RETURNS TABLE (registration_id uuid, organization_id uuid, communication_device_id uuid, device_identity_id uuid)
  LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, ingest, registry AS $$
  SELECT r.id, r.organization_id, di.communication_device_id, di.id
    FROM ingest.integration_registration r
    JOIN registry.device_identity di ON di.id = r.device_identity_id
   WHERE r.integration_id = p_integration_id AND r.external_device_ref = p_external_device_ref
     AND r.valid_during @> p_at;
$$;
