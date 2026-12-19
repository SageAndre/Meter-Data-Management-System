-- Decoding results and observations. Spec §4.6, §4.7, S-05, R-02..R-04, R-10.

CREATE TABLE decoding.decoded_message (
  id uuid NOT NULL DEFAULT uuidv7(),
  raw_message_received_at timestamptz NOT NULL,
  organization_id uuid NOT NULL,
  raw_message_id uuid NOT NULL,
  message_resolution_id uuid NULL,
  decoder_version_id uuid NULL,
  content_sha256 ops.sha256 NULL,
  engine_version text NOT NULL,
  frame_id text NULL,
  outcome text NOT NULL CHECK (outcome IN ('decoded','decoded_with_warnings','no_frame','ambiguous_decoder',
                                           'ambiguous_frame','pending_resolution','payload_invalid','engine_error')),
  output jsonb NOT NULL,
  selection jsonb NOT NULL DEFAULT '{}',
  decoded_at timestamptz NOT NULL DEFAULT now(),
  is_current boolean NOT NULL DEFAULT true,
  reprocess_batch_id uuid NULL,
  PRIMARY KEY (id, raw_message_received_at),
  UNIQUE (organization_id, id, raw_message_received_at),
  FOREIGN KEY (organization_id, raw_message_id, raw_message_received_at)
    REFERENCES ingest.raw_message(organization_id, id, received_at),
  FOREIGN KEY (organization_id, message_resolution_id) REFERENCES ingest.message_resolution(organization_id, id),
  FOREIGN KEY (decoder_version_id, content_sha256) REFERENCES catalog.decoder_version(id, content_sha256),
  CHECK ((decoder_version_id IS NULL) = (content_sha256 IS NULL))
) PARTITION BY RANGE (raw_message_received_at);
CREATE TABLE decoding.decoded_message_default PARTITION OF decoding.decoded_message DEFAULT;
-- C-01: includes the partition key, so it is enforceable; every decoding shares its raw message's partition.
CREATE UNIQUE INDEX decoded_message_current ON decoding.decoded_message (raw_message_id, raw_message_received_at)
  WHERE is_current;
CREATE TRIGGER decoded_message_current_only BEFORE UPDATE ON decoding.decoded_message
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only('is_current');

-- Reprocessing: new decoding becomes current, earlier one stays (decoding spec §9).
CREATE FUNCTION decoding.make_current(p_decoded uuid, p_received_at timestamptz) RETURNS void
  LANGUAGE plpgsql AS $$
DECLARE v_raw uuid;
BEGIN
  SELECT raw_message_id INTO v_raw FROM decoding.decoded_message WHERE id = p_decoded AND raw_message_received_at = p_received_at;
  UPDATE decoding.decoded_message SET is_current = false
   WHERE raw_message_id = v_raw AND raw_message_received_at = p_received_at AND is_current AND id <> p_decoded;
  UPDATE decoding.decoded_message SET is_current = true WHERE id = p_decoded AND raw_message_received_at = p_received_at;
END $$;

-- ---------------------------------------------------------------------------
-- Observations. All bound to the authoritative resolution by composite FK (S-05).
-- ---------------------------------------------------------------------------

CREATE TABLE observation.meter_reading (
  id uuid NOT NULL DEFAULT uuidv7(),
  recorded_at timestamptz NOT NULL DEFAULT now(),
  organization_id uuid NOT NULL,
  meter_id uuid NOT NULL,
  meter_register_id uuid NOT NULL,
  observation_kind text NOT NULL DEFAULT 'electronic' CHECK (observation_kind IN ('electronic')),
  message_resolution_id uuid NOT NULL,
  decoded_message_id uuid NOT NULL,
  decoded_received_at timestamptz NOT NULL,
  output_ref text NOT NULL CHECK (output_ref ~ '^observations/[0-9]+$'),
  measured_at timestamptz NOT NULL,
  measured_earliest timestamptz NOT NULL,
  measured_latest timestamptz NOT NULL,
  measured_at_basis text NOT NULL CHECK (measured_at_basis IN ('meter_clock','gateway_time','network_time','received_time')),
  clock_quality text NOT NULL CHECK (clock_quality IN ('ok','convention_unknown','deviation_exceeds_policy','not_applicable')),
  received_at timestamptz NOT NULL,
  value ops.exact_decimal NOT NULL,
  unit text NOT NULL,
  quality_status text NOT NULL DEFAULT 'accepted' CHECK (quality_status IN ('accepted','suspect','rejected')),
  superseded_by uuid NULL,
  PRIMARY KEY (id, recorded_at),
  UNIQUE (organization_id, id, recorded_at),
  FOREIGN KEY (organization_id, message_resolution_id, meter_id) REFERENCES ingest.message_resolution(organization_id, id, meter_id),
  FOREIGN KEY (organization_id, decoded_message_id, decoded_received_at)
    REFERENCES decoding.decoded_message(organization_id, id, raw_message_received_at),
  FOREIGN KEY (meter_register_id, meter_id) REFERENCES registry.meter_register(id, meter_id),
  CHECK (measured_earliest <= measured_at AND measured_at <= measured_latest)
) PARTITION BY RANGE (recorded_at);
CREATE TABLE observation.meter_reading_default PARTITION OF observation.meter_reading DEFAULT;
CREATE INDEX meter_reading_usage ON observation.meter_reading (organization_id, meter_register_id, measured_at)
  WHERE superseded_by IS NULL;
CREATE INDEX meter_reading_resolution ON observation.meter_reading (message_resolution_id) WHERE superseded_by IS NULL;

CREATE TABLE observation.measurement (
  id uuid NOT NULL DEFAULT uuidv7(),
  recorded_at timestamptz NOT NULL DEFAULT now(),
  organization_id uuid NOT NULL,
  meter_id uuid NOT NULL,
  message_resolution_id uuid NOT NULL,
  decoded_message_id uuid NOT NULL,
  decoded_received_at timestamptz NOT NULL,
  output_ref text NOT NULL CHECK (output_ref ~ '^observations/[0-9]+$'),
  measurement_type_id uuid NOT NULL,
  value_kind text NOT NULL,
  measured_at timestamptz NOT NULL,
  measured_earliest timestamptz NOT NULL,
  measured_latest timestamptz NOT NULL,
  measured_at_basis text NOT NULL CHECK (measured_at_basis IN ('meter_clock','gateway_time','network_time','received_time')),
  clock_quality text NOT NULL CHECK (clock_quality IN ('ok','convention_unknown','deviation_exceeds_policy','not_applicable')),
  received_at timestamptz NOT NULL,
  value_numeric ops.exact_decimal NULL,
  value_text text NULL,
  value_bool boolean NULL,
  unit text NULL,
  superseded_by uuid NULL,
  PRIMARY KEY (id, recorded_at),
  FOREIGN KEY (organization_id, message_resolution_id, meter_id) REFERENCES ingest.message_resolution(organization_id, id, meter_id),
  FOREIGN KEY (organization_id, decoded_message_id, decoded_received_at)
    REFERENCES decoding.decoded_message(organization_id, id, raw_message_received_at),
  FOREIGN KEY (measurement_type_id, value_kind) REFERENCES catalog.measurement_type(id, value_kind),
  CHECK (measured_earliest <= measured_at AND measured_at <= measured_latest),
  CHECK (CASE value_kind
           WHEN 'numeric' THEN value_numeric IS NOT NULL AND value_text IS NULL AND value_bool IS NULL
           WHEN 'boolean' THEN value_bool IS NOT NULL AND value_numeric IS NULL AND value_text IS NULL
           ELSE value_text IS NOT NULL AND value_numeric IS NULL AND value_bool IS NULL END)
) PARTITION BY RANGE (recorded_at);
CREATE TABLE observation.measurement_default PARTITION OF observation.measurement DEFAULT;
CREATE INDEX measurement_trend ON observation.measurement (organization_id, meter_id, measurement_type_id, measured_at)
  WHERE superseded_by IS NULL;
CREATE INDEX measurement_resolution ON observation.measurement (message_resolution_id) WHERE superseded_by IS NULL;

CREATE TABLE observation.meter_event (
  id uuid NOT NULL DEFAULT uuidv7(),
  recorded_at timestamptz NOT NULL DEFAULT now(),
  organization_id uuid NOT NULL,
  meter_id uuid NOT NULL,
  message_resolution_id uuid NOT NULL,
  decoded_message_id uuid NOT NULL,
  decoded_received_at timestamptz NOT NULL,
  output_ref text NOT NULL CHECK (output_ref ~ '^observations/[0-9]+$'),
  event_type_id uuid NOT NULL,
  event_category text NOT NULL DEFAULT 'event' CHECK (event_category = 'event'),
  state text NOT NULL CHECK (state IN ('raised','cleared','momentary')),
  occurred_at timestamptz NOT NULL,
  occurred_at_basis text NOT NULL CHECK (occurred_at_basis IN ('meter_clock','gateway_time','network_time','received_time')),
  received_at timestamptz NOT NULL,
  superseded_by uuid NULL,
  PRIMARY KEY (id, recorded_at),
  FOREIGN KEY (organization_id, message_resolution_id, meter_id) REFERENCES ingest.message_resolution(organization_id, id, meter_id),
  FOREIGN KEY (organization_id, decoded_message_id, decoded_received_at)
    REFERENCES decoding.decoded_message(organization_id, id, raw_message_received_at),
  FOREIGN KEY (event_type_id, event_category) REFERENCES catalog.measurement_type(id, category)
) PARTITION BY RANGE (recorded_at);
CREATE TABLE observation.meter_event_default PARTITION OF observation.meter_event DEFAULT;
CREATE INDEX meter_event_resolution ON observation.meter_event (message_resolution_id) WHERE superseded_by IS NULL;

CREATE TABLE observation.measurement_repeat (
  id uuid NOT NULL DEFAULT uuidv7(),
  recorded_at timestamptz NOT NULL DEFAULT now(),
  organization_id uuid NOT NULL,
  meter_reading_id uuid NOT NULL,
  reading_recorded_at timestamptz NOT NULL,
  repeat_of_reading_id uuid NOT NULL,
  repeat_of_recorded_at timestamptz NOT NULL,
  status text NOT NULL CHECK (status IN ('confirmed','probable','uncertain','rejected')),
  rule_code text NOT NULL,
  policy_version_id uuid NULL REFERENCES catalog.policy_version(id),
  evidence jsonb NOT NULL DEFAULT '{}',
  superseded_by uuid NULL,
  PRIMARY KEY (id, recorded_at),
  FOREIGN KEY (organization_id, meter_reading_id, reading_recorded_at)
    REFERENCES observation.meter_reading(organization_id, id, recorded_at),
  FOREIGN KEY (organization_id, repeat_of_reading_id, repeat_of_recorded_at)
    REFERENCES observation.meter_reading(organization_id, id, recorded_at),
  CHECK (meter_reading_id <> repeat_of_reading_id)
) PARTITION BY RANGE (recorded_at);
CREATE TABLE observation.measurement_repeat_default PARTITION OF observation.measurement_repeat DEFAULT;

-- Only superseded_by may change, once.
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['meter_reading','measurement','meter_event','measurement_repeat'] LOOP
    EXECUTE format('CREATE TRIGGER %I BEFORE UPDATE ON observation.%I FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only(''superseded_by'')', t || '_supersede_only', t);
    EXECUTE format('CREATE TRIGGER %I BEFORE UPDATE ON observation.%I FOR EACH ROW EXECUTE FUNCTION ops.set_once(''superseded_by'')', t || '_supersede_once', t);
  END LOOP;
END $$;

-- S-05: an observation must come from the current, resolved resolution and the current decoding of the
-- same raw message, and must point at an observation that exists in the decoded output.
CREATE FUNCTION observation.observation_guard() RETURNS trigger
  LANGUAGE plpgsql AS $$
DECLARE r ingest.message_resolution; d decoding.decoded_message; v_idx integer;
BEGIN
  SELECT * INTO r FROM ingest.message_resolution WHERE id = NEW.message_resolution_id;
  IF r.superseded_by IS NOT NULL OR r.outcome <> 'resolved' THEN
    RAISE EXCEPTION 'observation: resolution must be current and resolved' USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  SELECT * INTO d FROM decoding.decoded_message
   WHERE id = NEW.decoded_message_id AND raw_message_received_at = NEW.decoded_received_at;
  IF NOT d.is_current OR d.raw_message_id <> r.raw_message_id OR d.raw_message_received_at <> r.raw_message_received_at
     OR d.message_resolution_id IS DISTINCT FROM r.id THEN
    RAISE EXCEPTION 'observation: decoding must be current, of the same raw message and resolution'
      USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  v_idx := split_part(NEW.output_ref, '/', 2)::integer;
  IF jsonb_typeof(d.output -> 'observations' -> v_idx) IS DISTINCT FROM 'object' THEN
    RAISE EXCEPTION 'observation: output_ref % not in decoded output', NEW.output_ref
      USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER meter_reading_guard BEFORE INSERT ON observation.meter_reading
  FOR EACH ROW EXECUTE FUNCTION observation.observation_guard();
CREATE TRIGGER measurement_guard BEFORE INSERT ON observation.measurement
  FOR EACH ROW EXECUTE FUNCTION observation.observation_guard();
CREATE TRIGGER meter_event_guard BEFORE INSERT ON observation.meter_event
  FOR EACH ROW EXECUTE FUNCTION observation.observation_guard();

-- At commit, no current observation may reference a superseded resolution (S-05).
CREATE FUNCTION observation.resolution_superseded_check() RETURNS trigger
  LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.superseded_by IS NOT NULL AND (
       EXISTS (SELECT 1 FROM observation.meter_reading WHERE message_resolution_id = NEW.id AND superseded_by IS NULL)
    OR EXISTS (SELECT 1 FROM observation.measurement WHERE message_resolution_id = NEW.id AND superseded_by IS NULL)
    OR EXISTS (SELECT 1 FROM observation.meter_event WHERE message_resolution_id = NEW.id AND superseded_by IS NULL)) THEN
    RAISE EXCEPTION 'observation: current observations reference superseded resolution %', NEW.id
      USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER resolution_superseded_check AFTER UPDATE ON ingest.message_resolution
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION observation.resolution_superseded_check();

-- Atomic re-resolution (S-05): supersede the old resolution, every observation derived from it, and
-- insert the replacement resolution, all in one transaction. Returns the new resolution id.
-- Observations are marked superseded with the sentinel; the worker creates their replacements afterwards
-- from the new resolution. p_new: {resolution_basis, outcome, meter_id, communication_device_id, link_id,
-- registration_id, event_time, event_time_earliest, event_time_latest, event_time_basis, reason, policy_version_id}
CREATE FUNCTION observation.supersede_resolution(p_old uuid, p_new jsonb) RETURNS uuid
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, observation, ingest, tenancy AS $$
DECLARE v_org uuid := tenancy.current_org(); o ingest.message_resolution; v_new uuid := uuidv7();
BEGIN
  SELECT * INTO o FROM ingest.message_resolution WHERE id = p_old AND organization_id = v_org FOR UPDATE;
  IF v_org IS NULL OR o.id IS NULL THEN
    RAISE EXCEPTION 'not_allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF o.superseded_by IS NOT NULL THEN
    RAISE EXCEPTION 'resolution already superseded' USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  UPDATE observation.meter_reading SET superseded_by = ops.global_sentinel()
   WHERE message_resolution_id = p_old AND superseded_by IS NULL;
  UPDATE observation.measurement SET superseded_by = ops.global_sentinel()
   WHERE message_resolution_id = p_old AND superseded_by IS NULL;
  UPDATE observation.meter_event SET superseded_by = ops.global_sentinel()
   WHERE message_resolution_id = p_old AND superseded_by IS NULL;
  UPDATE ingest.message_resolution SET superseded_by = v_new WHERE id = p_old;
  INSERT INTO ingest.message_resolution (id, organization_id, raw_message_id, raw_message_received_at, resolution_basis,
      registration_id, link_id, meter_id, communication_device_id, event_time, event_time_earliest, event_time_latest,
      event_time_basis, outcome, reason, policy_version_id)
  VALUES (v_new, v_org, o.raw_message_id, o.raw_message_received_at, p_new->>'resolution_basis',
      (p_new->>'registration_id')::uuid, (p_new->>'link_id')::uuid, (p_new->>'meter_id')::uuid,
      (p_new->>'communication_device_id')::uuid, (p_new->>'event_time')::timestamptz,
      (p_new->>'event_time_earliest')::timestamptz, (p_new->>'event_time_latest')::timestamptz,
      p_new->>'event_time_basis', p_new->>'outcome', p_new->>'reason', (p_new->>'policy_version_id')::uuid);
  PERFORM audit.write('resolution.supersede', 'ingest', 'message_resolution', p_old, jsonb_build_object('new', v_new));
  RETURN v_new;
END $$;
