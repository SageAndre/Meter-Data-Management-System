-- W3: exceptions (docs/design/exceptions-design-v0.1.md, approved 2026-12-22 as D-63..D-68).
--
-- An exception is a stored, actionable operational problem about one subject, with a reason, evidence,
-- severity, detection times and a resolution status. Exceptions sit beside the evidence and change none of it.
-- They are never deleted, closed ones are never reopened, and every change leaves a history row and an audit entry.
--
-- Writes go only through the definer functions below: detectors (run by the periodic command under the
-- mdms_detector role, or on request by a user with exception.manage) and the acknowledge/close functions.
-- The application role can read, never write, the tables.

INSERT INTO tenancy.permission (code) VALUES ('exception.manage') ON CONFLICT DO NOTHING;

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'mdms_detector') THEN
    CREATE ROLE mdms_detector NOLOGIN;
  END IF;
END $$;
ALTER ROLE mdms_detector NOBYPASSRLS;
GRANT USAGE ON SCHEMA ops TO mdms_detector;

-- ---------------------------------------------------------------------------
-- 1. Types (platform catalog) and organization settings
-- ---------------------------------------------------------------------------
CREATE TABLE catalog.exception_type (
  code text PRIMARY KEY CHECK (code ~ '^[a-z][a-z0-9_]{1,63}$'),
  category text NOT NULL CHECK (category IN ('communication', 'data_processing', 'data_quality', 'asset_operations')),
  kind text NOT NULL CHECK (kind IN ('condition', 'event')),
  subject_kind text NOT NULL CHECK (subject_kind IN ('meter', 'meter_fport', 'meter_register', 'integration_device', 'meter_gap')),
  default_severity text NOT NULL CHECK (default_severity IN ('information', 'warning', 'critical')),
  auto_resolve_default boolean NOT NULL,
  parameters_default jsonb NOT NULL DEFAULT '{}',
  display_order integer NOT NULL,
  description text NOT NULL
);
GRANT SELECT ON catalog.exception_type TO mdms_app, mdms_readonly, mdms_definer, mdms_detector;

-- Event exceptions resolve automatically only after successful reprocessing (EX-P2), hence true for the
-- processing types; the other event types never resolve by themselves.
INSERT INTO catalog.exception_type (code, category, kind, subject_kind, default_severity, auto_resolve_default,
                                    parameters_default, display_order, description) VALUES
  ('meter_not_reporting', 'communication', 'condition', 'meter', 'warning', true, '{}', 10,
   'The meter is Offline under the reporting profile that applies to it.'),
  ('communication_gap', 'communication', 'event', 'meter_gap', 'information', false, '{}', 20,
   'Two consecutive uplinks were further apart than the offline threshold that applied then.'),
  ('unrecognised_device', 'communication', 'condition', 'integration_device', 'warning', true, '{}', 30,
   'Messages arrive from a device that resolves to no meter in this organization''s custody.'),
  ('decoding_failure', 'data_processing', 'event', 'meter', 'warning', true, '{}', 40,
   'Payloads from the meter could not be decoded (invalid payload or engine error).'),
  ('unsupported_payload', 'data_processing', 'event', 'meter_fport', 'warning', true, '{}', 50,
   'No decoder frame matches, or more than one does, for payloads on this fPort.'),
  ('invalid_reading', 'data_processing', 'event', 'meter_register', 'information', false, '{}', 60,
   'A reading was marked suspect or rejected.'),
  ('out_of_order_reading', 'data_quality', 'event', 'meter_register', 'warning', false, '{}', 70,
   'The meter clock went backwards, or the register value fell without a rollover.'),
  ('possible_duplicate', 'data_quality', 'event', 'meter', 'information', true, '{}', 80,
   'A transmission correlation or repeated measurement is probable or uncertain.'),
  ('meter_without_installation', 'asset_operations', 'condition', 'meter', 'information', true,
   '{"grace_days": 7}', 90, 'The meter has been in custody without an installation for longer than the grace period.'),
  ('identity_conflict', 'asset_operations', 'condition', 'integration_device', 'critical', true, '{}', 100,
   'Messages from a device resolve ambiguously to more than one meter.');

CREATE TABLE ops.exception_type_setting (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  organization_id uuid NOT NULL REFERENCES tenancy.organization(id),
  type_code text NOT NULL REFERENCES catalog.exception_type(code),
  enabled boolean NOT NULL DEFAULT true,
  severity text NULL CHECK (severity IN ('information', 'warning', 'critical')),
  auto_resolve boolean NULL,
  parameters jsonb NOT NULL DEFAULT '{}',
  valid_during tstzrange NOT NULL DEFAULT tstzrange(now(), NULL),
  created_by uuid NULL REFERENCES tenancy.app_user(id),
  created_at timestamptz NOT NULL DEFAULT now(),
  EXCLUDE USING gist (organization_id WITH =, type_code WITH =, valid_during WITH &&)
);
CREATE TRIGGER exception_type_setting_update BEFORE UPDATE ON ops.exception_type_setting
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only('valid_during');
CREATE TRIGGER exception_type_setting_close BEFORE UPDATE ON ops.exception_type_setting
  FOR EACH ROW EXECUTE FUNCTION ops.close_period_once();

-- ---------------------------------------------------------------------------
-- 2. Exceptions, their history, occurrences and detector runs
-- ---------------------------------------------------------------------------
CREATE TABLE ops.detector_run (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  organization_id uuid NOT NULL REFERENCES tenancy.organization(id),
  type_code text NOT NULL REFERENCES catalog.exception_type(code),
  actor_kind text NOT NULL CHECK (actor_kind IN ('system', 'user')),
  actor_user_id uuid NULL REFERENCES tenancy.app_user(id),
  started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  finished_at timestamptz NULL,
  checked_from timestamptz NULL,             -- evidence window start (NULL: from the beginning)
  subjects_checked integer NULL,
  raised integer NULL,
  recurred integer NULL,
  auto_resolved integer NULL,
  error text NULL,
  UNIQUE (organization_id, id)
);
CREATE INDEX ON ops.detector_run (organization_id, type_code, started_at DESC);
CREATE TRIGGER detector_run_update BEFORE UPDATE ON ops.detector_run
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only('finished_at', 'subjects_checked', 'raised', 'recurred',
                                                      'auto_resolved', 'error');
CREATE TRIGGER detector_run_once BEFORE UPDATE ON ops.detector_run
  FOR EACH ROW EXECUTE FUNCTION ops.set_once('finished_at', 'subjects_checked', 'raised', 'recurred', 'auto_resolved', 'error');

CREATE TABLE ops.exception (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  organization_id uuid NOT NULL REFERENCES tenancy.organization(id),
  type_code text NOT NULL REFERENCES catalog.exception_type(code),
  category text NOT NULL,
  severity text NOT NULL CHECK (severity IN ('information', 'warning', 'critical')),
  subject_kind text NOT NULL,
  subject_key text NOT NULL,
  meter_id uuid NULL REFERENCES registry.meter(id),
  meter_register_id uuid NULL REFERENCES registry.meter_register(id),
  integration_id uuid NULL,
  external_device_ref text NULL,
  fport integer NULL,
  reason text NOT NULL,
  evidence jsonb NOT NULL DEFAULT '{}',
  first_detected_at timestamptz NOT NULL DEFAULT now(),
  last_seen_at timestamptz NOT NULL DEFAULT now(),
  occurrence_count integer NOT NULL DEFAULT 1 CHECK (occurrence_count >= 1),
  status text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'acknowledged', 'resolved', 'dismissed')),
  acknowledged_at timestamptz NULL,
  acknowledged_by uuid NULL REFERENCES tenancy.app_user(id),
  closed_at timestamptz NULL,
  closed_by_kind text NULL CHECK (closed_by_kind IN ('user', 'system')),
  closed_by_user_id uuid NULL REFERENCES tenancy.app_user(id),
  close_reason text NULL,
  clearing_evidence jsonb NULL,
  suppress_until timestamptz NULL,
  previous_exception_id uuid NULL REFERENCES ops.exception(id),
  detector_run_id uuid NULL REFERENCES ops.detector_run(id),
  UNIQUE (organization_id, id),
  FOREIGN KEY (organization_id, integration_id) REFERENCES ingest.integration(organization_id, id),
  CHECK ((status IN ('resolved', 'dismissed')) = (closed_at IS NOT NULL)),
  CHECK (closed_at IS NULL OR closed_by_kind IS NOT NULL),
  -- A person closing an exception always says why (D-64).
  CHECK (closed_by_kind IS DISTINCT FROM 'user' OR (closed_by_user_id IS NOT NULL AND length(trim(close_reason)) > 0)),
  CHECK (closed_by_kind IS DISTINCT FROM 'system' OR clearing_evidence IS NOT NULL),
  CHECK (suppress_until IS NULL OR status = 'dismissed')
);
-- At most one open or acknowledged exception per organization, type and subject.
CREATE UNIQUE INDEX exception_one_active ON ops.exception (organization_id, type_code, subject_key)
  WHERE status IN ('open', 'acknowledged');
CREATE INDEX ON ops.exception (organization_id, status, severity);
CREATE INDEX ON ops.exception (organization_id, meter_id) WHERE meter_id IS NOT NULL;
CREATE INDEX ON ops.exception (organization_id, type_code, subject_key, closed_at DESC);

CREATE TRIGGER exception_update BEFORE UPDATE ON ops.exception
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only('last_seen_at', 'occurrence_count', 'status', 'acknowledged_at',
                                                      'acknowledged_by', 'closed_at', 'closed_by_kind', 'closed_by_user_id',
                                                      'close_reason', 'clearing_evidence', 'suppress_until');
CREATE TRIGGER exception_set_once BEFORE UPDATE ON ops.exception
  FOR EACH ROW EXECUTE FUNCTION ops.set_once('acknowledged_at', 'acknowledged_by', 'closed_at', 'closed_by_kind',
                                             'closed_by_user_id', 'close_reason', 'clearing_evidence', 'suppress_until');

-- Valid status changes only: open -> acknowledged -> resolved | dismissed (open may close directly). Closed is final.
CREATE FUNCTION ops.exception_transition() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.status IS DISTINCT FROM OLD.status THEN
    IF OLD.status IN ('resolved', 'dismissed')
       OR (OLD.status = 'acknowledged' AND NEW.status = 'open') THEN
      RAISE EXCEPTION 'exception_transition: % to % is not allowed', OLD.status, NEW.status
        USING ERRCODE = 'check_violation';
    END IF;
  ELSIF OLD.status IN ('resolved', 'dismissed') AND (NEW.last_seen_at, NEW.occurrence_count)
                                                     IS DISTINCT FROM (OLD.last_seen_at, OLD.occurrence_count) THEN
    RAISE EXCEPTION 'exception_closed: a closed exception does not change' USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER exception_transition BEFORE UPDATE ON ops.exception
  FOR EACH ROW EXECUTE FUNCTION ops.exception_transition();

-- History (insert only).
CREATE TABLE ops.exception_event (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  organization_id uuid NOT NULL,
  exception_id uuid NOT NULL,
  at timestamptz NOT NULL DEFAULT clock_timestamp(),
  action text NOT NULL CHECK (action IN ('detected', 'recurred', 'acknowledged', 'resolved', 'auto_resolved',
                                         'dismissed', 'suppressed_recurrence')),
  actor_kind text NOT NULL CHECK (actor_kind IN ('user', 'system')),
  actor_user_id uuid NULL REFERENCES tenancy.app_user(id),
  reason text NULL,
  evidence jsonb NULL,
  FOREIGN KEY (organization_id, exception_id) REFERENCES ops.exception(organization_id, id)
);
CREATE INDEX ON ops.exception_event (exception_id, at);
CREATE TRIGGER exception_event_update BEFORE UPDATE ON ops.exception_event
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only();

-- Occurrences: each piece of triggering evidence, once (refines the design's evidence_refs list).
-- The unique evidence key per type makes detection idempotent: rerunning a detector over the same evidence
-- neither raises nor counts anything twice.
CREATE TABLE ops.exception_occurrence (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  organization_id uuid NOT NULL,
  exception_id uuid NOT NULL,
  type_code text NOT NULL,
  evidence_key text NOT NULL,
  ref_kind text NULL CHECK (ref_kind IN ('raw_message', 'reading', 'resolution', 'transmission_observation',
                                         'measurement_repeat', 'custody')),
  ref_id uuid NULL,
  ref_received_at timestamptz NULL,
  observed_at timestamptz NULL,               -- when the evidence happened (uplink time, measured time ...)
  detail jsonb NOT NULL DEFAULT '{}',
  recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  detector_run_id uuid NULL REFERENCES ops.detector_run(id),
  UNIQUE (organization_id, type_code, evidence_key),
  FOREIGN KEY (organization_id, exception_id) REFERENCES ops.exception(organization_id, id)
);
CREATE INDEX ON ops.exception_occurrence (exception_id, recorded_at DESC);
CREATE TRIGGER exception_occurrence_update BEFORE UPDATE ON ops.exception_occurrence
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only();

-- Never deleted (D-63), by anyone.
CREATE FUNCTION ops.refuse_delete() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'never_deleted: % rows are never deleted', TG_TABLE_SCHEMA || '.' || TG_TABLE_NAME
    USING ERRCODE = 'integrity_constraint_violation';
END $$;
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['ops.exception', 'ops.exception_event', 'ops.exception_occurrence', 'ops.detector_run',
                           'ops.exception_type_setting'] LOOP
    EXECUTE format('CREATE TRIGGER refuse_delete BEFORE DELETE ON %s FOR EACH ROW EXECUTE FUNCTION ops.refuse_delete()', t);
    EXECUTE format('CREATE TRIGGER refuse_truncate BEFORE TRUNCATE ON %s FOR EACH STATEMENT EXECUTE FUNCTION ops.refuse_delete()', t);
    PERFORM ops.enable_rls(t::regclass);
    EXECUTE format('CREATE POLICY tenant_read ON %s FOR SELECT USING (organization_id = (SELECT tenancy.current_org()))', t);
    EXECUTE format('GRANT SELECT ON %s TO mdms_app, mdms_readonly', t);
    EXECUTE format('GRANT SELECT, INSERT, UPDATE ON %s TO mdms_definer', t);
  END LOOP;
END $$;

-- ---------------------------------------------------------------------------
-- 3. Internal helpers (definer only; never granted)
-- ---------------------------------------------------------------------------
-- The organization's setting for a type now, with the type's defaults filled in.
CREATE FUNCTION ops._setting(p_org uuid, p_type text)
  RETURNS TABLE (enabled boolean, severity text, auto_resolve boolean, parameters jsonb, category text, kind text,
                 subject_kind text)
  LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, ops, catalog AS $$
  SELECT coalesce(s.enabled, true), coalesce(s.severity, t.default_severity), coalesce(s.auto_resolve, t.auto_resolve_default),
         t.parameters_default || coalesce(s.parameters, '{}'), t.category, t.kind, t.subject_kind
    FROM catalog.exception_type t
    LEFT JOIN ops.exception_type_setting s ON s.type_code = t.code AND s.organization_id = p_org AND s.valid_during @> now()
   WHERE t.code = p_type
$$;

-- The reporting profile that applies to a meter of an organization at a moment (W2 rules, without a session).
CREATE FUNCTION ops._profile_for(p_org uuid, p_meter uuid, p_at timestamptz)
  RETURNS TABLE (reporting_profile_id uuid, name text, expected_interval interval, offline_after interval, source text)
  LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, client, catalog, registry AS $$
  SELECT p.id, p.name, p.expected_interval, p.offline_after, a.scope
    FROM client.reporting_profile_assignment a
    JOIN catalog.reporting_profile p ON p.id = a.reporting_profile_id
   WHERE a.organization_id = p_org AND a.valid_during @> p_at
     AND ((a.scope = 'meter' AND a.meter_id = p_meter)
       OR (a.scope = 'meter_model' AND a.meter_model_id = (SELECT m.model_id FROM registry.meter m WHERE m.id = p_meter))
       OR a.scope = 'organization')
   ORDER BY CASE a.scope WHEN 'meter' THEN 1 WHEN 'meter_model' THEN 2 ELSE 3 END
   LIMIT 1
$$;

-- Plain-words duration for reasons ("3 d 4 h", "50 min").
CREATE FUNCTION ops._words(p interval) RETURNS text LANGUAGE sql IMMUTABLE AS $$
  SELECT CASE
    WHEN p >= interval '1 day' THEN floor(extract(epoch FROM p) / 86400)::int || ' d'
         || CASE WHEN (floor(extract(epoch FROM p) / 3600)::int % 24) > 0
                 THEN ' ' || (floor(extract(epoch FROM p) / 3600)::int % 24) || ' h' ELSE '' END
    WHEN p >= interval '1 hour' THEN floor(extract(epoch FROM p) / 3600)::int || ' h'
    ELSE greatest(floor(extract(epoch FROM p) / 60)::int, 0) || ' min' END
$$;

-- Record one piece of evidence: raises a new exception, adds an occurrence to the open one, or (while a
-- dismissal suppresses the subject) notes it on the dismissed one. Returns 'raised', 'recurred',
-- 'suppressed' or 'seen' (this evidence was already recorded).
CREATE FUNCTION ops._record(p_org uuid, p_run uuid, p_type text, p_subject_key text, p_reason text, p_evidence jsonb,
                            p_evidence_key text, p_ref_kind text, p_ref_id uuid, p_ref_received_at timestamptz,
                            p_observed_at timestamptz, p_meter uuid DEFAULT NULL, p_register uuid DEFAULT NULL,
                            p_integration uuid DEFAULT NULL, p_device text DEFAULT NULL, p_fport integer DEFAULT NULL)
  RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, ops, catalog AS $$
DECLARE
  s record; v_ex ops.exception%ROWTYPE; v_prev uuid; v_actor text; v_user uuid;
BEGIN
  IF EXISTS (SELECT 1 FROM ops.exception_occurrence o
              WHERE o.organization_id = p_org AND o.type_code = p_type AND o.evidence_key = p_evidence_key) THEN
    RETURN 'seen';
  END IF;
  SELECT r.actor_kind, r.actor_user_id INTO v_actor, v_user FROM ops.detector_run r WHERE r.id = p_run;
  SELECT * INTO s FROM ops._setting(p_org, p_type);

  SELECT * INTO v_ex FROM ops.exception e
   WHERE e.organization_id = p_org AND e.type_code = p_type AND e.subject_key = p_subject_key
     AND e.status IN ('open', 'acknowledged')
   FOR UPDATE;
  IF FOUND THEN
    INSERT INTO ops.exception_occurrence (organization_id, exception_id, type_code, evidence_key, ref_kind, ref_id,
                                          ref_received_at, observed_at, detail, detector_run_id)
    VALUES (p_org, v_ex.id, p_type, p_evidence_key, p_ref_kind, p_ref_id, p_ref_received_at, p_observed_at, p_evidence, p_run);
    UPDATE ops.exception SET last_seen_at = now(), occurrence_count = occurrence_count + 1 WHERE id = v_ex.id;
    INSERT INTO ops.exception_event (organization_id, exception_id, action, actor_kind, actor_user_id, evidence)
    VALUES (p_org, v_ex.id, 'recurred', v_actor, v_user, jsonb_build_object('evidence_key', p_evidence_key));
    RETURN 'recurred';
  END IF;

  -- A dismissal with suppress_until keeps the subject quiet until then; the evidence is still recorded.
  SELECT * INTO v_ex FROM ops.exception e
   WHERE e.organization_id = p_org AND e.type_code = p_type AND e.subject_key = p_subject_key
     AND e.status = 'dismissed' AND e.suppress_until > now()
   ORDER BY e.closed_at DESC LIMIT 1;
  IF FOUND THEN
    INSERT INTO ops.exception_occurrence (organization_id, exception_id, type_code, evidence_key, ref_kind, ref_id,
                                          ref_received_at, observed_at, detail, detector_run_id)
    VALUES (p_org, v_ex.id, p_type, p_evidence_key, p_ref_kind, p_ref_id, p_ref_received_at, p_observed_at, p_evidence, p_run);
    INSERT INTO ops.exception_event (organization_id, exception_id, action, actor_kind, actor_user_id, evidence)
    VALUES (p_org, v_ex.id, 'suppressed_recurrence', v_actor, v_user, jsonb_build_object('evidence_key', p_evidence_key));
    RETURN 'suppressed';
  END IF;

  SELECT e.id INTO v_prev FROM ops.exception e
   WHERE e.organization_id = p_org AND e.type_code = p_type AND e.subject_key = p_subject_key
   ORDER BY e.first_detected_at DESC LIMIT 1;
  INSERT INTO ops.exception (organization_id, type_code, category, severity, subject_kind, subject_key, meter_id,
                             meter_register_id, integration_id, external_device_ref, fport, reason, evidence,
                             previous_exception_id, detector_run_id)
  VALUES (p_org, p_type, s.category, s.severity, s.subject_kind, p_subject_key, p_meter, p_register, p_integration,
          p_device, p_fport, p_reason, p_evidence, v_prev, p_run)
  RETURNING * INTO v_ex;
  INSERT INTO ops.exception_occurrence (organization_id, exception_id, type_code, evidence_key, ref_kind, ref_id,
                                        ref_received_at, observed_at, detail, detector_run_id)
  VALUES (p_org, v_ex.id, p_type, p_evidence_key, p_ref_kind, p_ref_id, p_ref_received_at, p_observed_at, p_evidence, p_run);
  INSERT INTO ops.exception_event (organization_id, exception_id, action, actor_kind, actor_user_id, reason, evidence)
  VALUES (p_org, v_ex.id, 'detected', v_actor, v_user, p_reason, p_evidence);
  PERFORM audit.write('exception.detect', 'ops', 'exception', v_ex.id,
                      jsonb_build_object('type', p_type, 'subject', p_subject_key, 'severity', s.severity), NULL, p_org);
  RETURN 'raised';
END $$;

-- Close automatically on positive clearing evidence (D-64), if the organization allows it for the type.
CREATE FUNCTION ops._auto_resolve(p_exception uuid, p_run uuid, p_clearing jsonb)
  RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, ops AS $$
DECLARE v_ex ops.exception%ROWTYPE; v_actor text; v_user uuid;
BEGIN
  SELECT * INTO v_ex FROM ops.exception WHERE id = p_exception AND status IN ('open', 'acknowledged') FOR UPDATE;
  IF NOT FOUND OR NOT (SELECT auto_resolve FROM ops._setting(v_ex.organization_id, v_ex.type_code)) THEN
    RETURN false;
  END IF;
  SELECT r.actor_kind, r.actor_user_id INTO v_actor, v_user FROM ops.detector_run r WHERE r.id = p_run;
  UPDATE ops.exception SET status = 'resolved', closed_at = now(), closed_by_kind = 'system', clearing_evidence = p_clearing
   WHERE id = p_exception;
  INSERT INTO ops.exception_event (organization_id, exception_id, action, actor_kind, actor_user_id, evidence)
  VALUES (v_ex.organization_id, p_exception, 'auto_resolved', 'system', NULL, p_clearing);
  PERFORM audit.write('exception.auto_resolve', 'ops', 'exception', p_exception, p_clearing, NULL, v_ex.organization_id);
  RETURN true;
END $$;

-- Uplinks of an organization's meters: one row per current resolved message, uplink time as in W2
-- (earliest gateway time, else received time; never the meter clock).
CREATE FUNCTION ops._uplinks(p_org uuid, p_since timestamptz)
  RETURNS TABLE (meter_id uuid, raw_message_id uuid, received_at timestamptz, uplink_at timestamptz)
  LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, ingest AS $$
  SELECT r.meter_id, m.id, m.received_at,
         coalesce((SELECT min(g.gateway_time) FROM ingest.gateway_reception g
                    WHERE g.raw_message_id = m.id AND g.raw_message_received_at = m.received_at), m.received_at)
    FROM ingest.message_resolution r
    JOIN ingest.raw_message m ON m.organization_id = r.organization_id AND m.id = r.raw_message_id
                             AND m.received_at = r.raw_message_received_at
   WHERE r.organization_id = p_org AND r.outcome = 'resolved' AND r.superseded_by IS NULL AND r.meter_id IS NOT NULL
     AND (p_since IS NULL OR m.received_at >= p_since)
$$;

-- ---------------------------------------------------------------------------
-- 4. Detectors. Each returns (subjects_checked, raised, recurred, auto_resolved).
-- ---------------------------------------------------------------------------
CREATE TYPE ops.detector_counts AS (subjects_checked integer, raised integer, recurred integer, auto_resolved integer);

CREATE FUNCTION ops._tally(c ops.detector_counts, outcome text) RETURNS ops.detector_counts LANGUAGE sql IMMUTABLE AS $$
  SELECT ROW(c.subjects_checked, c.raised + (outcome = 'raised')::int, c.recurred + (outcome = 'recurred')::int,
             c.auto_resolved)::ops.detector_counts
$$;

-- Communication: Offline under the profile that applies (condition).
CREATE FUNCTION ops.detect_meter_not_reporting(p_org uuid, p_run uuid, p_since timestamptz)
  RETURNS ops.detector_counts LANGUAGE plpgsql SECURITY DEFINER
  SET search_path = pg_catalog, ops, client, registry, ingest AS $$
DECLARE c ops.detector_counts := ROW(0, 0, 0, 0); r record; e record; v_last record;
BEGIN
  FOR r IN
    SELECT cu.meter_id, cu.meter_number, u.raw_message_id, u.received_at, u.uplink_at, p.name AS profile,
           p.expected_interval, p.offline_after, p.source
      FROM registry.meter_custody cu
      JOIN client.meter_last_uplink u ON u.meter_id = cu.meter_id AND u.organization_id = p_org
      CROSS JOIN LATERAL ops._profile_for(p_org, cu.meter_id, now()) p
     WHERE cu.organization_id = p_org AND cu.valid_during @> now()
  LOOP
    c.subjects_checked := c.subjects_checked + 1;
    IF client.communication_state(r.uplink_at, r.expected_interval, r.offline_after) = 'offline' THEN
      c := ops._tally(c, ops._record(p_org, p_run, 'meter_not_reporting', r.meter_id::text,
        format('No uplink for %s; offline after %s without an uplink under %s.', ops._words(now() - r.uplink_at),
               ops._words(r.offline_after), r.profile),
        jsonb_build_object('last_uplink_at', r.uplink_at, 'last_raw_message_id', r.raw_message_id,
                           'profile', r.profile, 'profile_source', r.source,
                           'expected_seconds', extract(epoch FROM r.expected_interval)::bigint,
                           'offline_after_seconds', extract(epoch FROM r.offline_after)::bigint,
                           'offline_from', r.uplink_at + r.offline_after),
        'silent-since:' || r.raw_message_id, 'raw_message', r.raw_message_id, r.received_at, r.uplink_at,
        p_meter => r.meter_id));
    END IF;
  END LOOP;
  -- Clearing evidence: an uplink newer than the one the meter went silent after.
  FOR e IN SELECT x.id, x.meter_id, (x.evidence ->> 'last_uplink_at')::timestamptz AS silent_since
             FROM ops.exception x
            WHERE x.organization_id = p_org AND x.type_code = 'meter_not_reporting' AND x.status IN ('open', 'acknowledged')
  LOOP
    SELECT u.raw_message_id, u.received_at, u.uplink_at INTO v_last
      FROM client.meter_last_uplink u WHERE u.meter_id = e.meter_id AND u.organization_id = p_org;
    IF FOUND AND v_last.uplink_at > e.silent_since THEN
      IF ops._auto_resolve(e.id, p_run, jsonb_build_object('raw_message_id', v_last.raw_message_id,
                                                           'received_at', v_last.received_at, 'uplink_at', v_last.uplink_at,
                                                           'note', 'The meter reported again.')) THEN
        c.auto_resolved := c.auto_resolved + 1;
      END IF;
    END IF;
  END LOOP;
  RETURN c;
END $$;

-- Communication: a gap longer than the offline threshold that applied when it started (event, one per gap).
CREATE FUNCTION ops.detect_communication_gap(p_org uuid, p_run uuid, p_since timestamptz)
  RETURNS ops.detector_counts LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, ops, registry AS $$
DECLARE c ops.detector_counts := ROW(0, 0, 0, 0); r record;
BEGIN
  FOR r IN
    WITH up AS (
      SELECT u.*, lag(u.uplink_at) OVER w AS prev_at, lag(u.raw_message_id) OVER w AS prev_id
        FROM ops._uplinks(p_org, CASE WHEN p_since IS NULL THEN NULL ELSE p_since - interval '90 days' END) u
      WINDOW w AS (PARTITION BY u.meter_id ORDER BY u.uplink_at, u.received_at)
    )
    -- The profile in force when the gap started; if none applied then (assignments began later), the one at its
    -- end, else the one in force now.
    SELECT up.*, p.name AS profile, p.offline_after
      FROM up CROSS JOIN LATERAL (
        SELECT * FROM (SELECT f.*, 1 AS pref FROM ops._profile_for(p_org, up.meter_id, up.prev_at) f
                       UNION ALL
                       SELECT f.*, 2 FROM ops._profile_for(p_org, up.meter_id, up.uplink_at) f
                       UNION ALL
                       SELECT f.*, 3 FROM ops._profile_for(p_org, up.meter_id, now()) f) x
         ORDER BY x.pref LIMIT 1) p
     WHERE up.prev_at IS NOT NULL AND (p_since IS NULL OR up.received_at >= p_since)
       AND up.uplink_at - up.prev_at > p.offline_after
  LOOP
    c.subjects_checked := c.subjects_checked + 1;
    c := ops._tally(c, ops._record(p_org, p_run, 'communication_gap', r.meter_id || ':' || r.prev_id,
      format('No uplink for %s between %s and %s; offline after %s under %s.', ops._words(r.uplink_at - r.prev_at),
             to_char(r.prev_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI "UTC"'),
             to_char(r.uplink_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI "UTC"'), ops._words(r.offline_after), r.profile),
      jsonb_build_object('gap_from', r.prev_at, 'gap_to', r.uplink_at, 'before_raw_message_id', r.prev_id,
                         'after_raw_message_id', r.raw_message_id, 'profile', r.profile,
                         'offline_after_seconds', extract(epoch FROM r.offline_after)::bigint),
      'gap:' || r.prev_id || ':' || r.raw_message_id, 'raw_message', r.raw_message_id, r.received_at, r.uplink_at,
      p_meter => r.meter_id));
  END LOOP;
  RETURN c;
END $$;

-- Communication / asset operations: messages that resolve to no meter, or ambiguously (condition per device).
CREATE FUNCTION ops._detect_resolution(p_org uuid, p_run uuid, p_since timestamptz, p_type text, p_outcomes text[])
  RETURNS ops.detector_counts LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, ops, ingest AS $$
DECLARE c ops.detector_counts := ROW(0, 0, 0, 0); r record; e record; v_ok record;
BEGIN
  FOR r IN
    SELECT res.id AS resolution_id, res.outcome, res.reason, m.id AS raw_message_id, m.received_at, m.integration_id,
           m.external_device_ref, m.fport
      FROM ingest.message_resolution res
      JOIN ingest.raw_message m ON m.organization_id = res.organization_id AND m.id = res.raw_message_id
                               AND m.received_at = res.raw_message_received_at
     WHERE res.organization_id = p_org AND res.superseded_by IS NULL AND res.outcome = ANY (p_outcomes)
       AND (p_since IS NULL OR res.recorded_at >= p_since)
  LOOP
    c.subjects_checked := c.subjects_checked + 1;
    c := ops._tally(c, ops._record(p_org, p_run, p_type, r.integration_id || ':' || r.external_device_ref,
      CASE p_type WHEN 'identity_conflict'
        THEN format('Messages from device %s resolve to more than one meter.', r.external_device_ref)
        ELSE format('Messages from device %s resolve to no meter in this organization''s custody (%s).',
                    r.external_device_ref, r.outcome) END,
      jsonb_build_object('outcome', r.outcome, 'reason', r.reason, 'external_device_ref', r.external_device_ref,
                         'raw_message_id', r.raw_message_id, 'received_at', r.received_at, 'fport', r.fport),
      'resolution:' || r.resolution_id, 'resolution', r.resolution_id, r.received_at, r.received_at,
      p_integration => r.integration_id, p_device => r.external_device_ref));
  END LOOP;
  -- Clearing evidence: none of the device's messages is still current with that outcome, and at least one
  -- has been re-resolved to a meter.
  FOR e IN SELECT x.id, x.integration_id, x.external_device_ref FROM ops.exception x
            WHERE x.organization_id = p_org AND x.type_code = p_type AND x.status IN ('open', 'acknowledged')
  LOOP
    IF NOT EXISTS (
         SELECT 1 FROM ops.exception_occurrence o JOIN ingest.message_resolution res ON res.id = o.ref_id
          WHERE o.exception_id = e.id AND res.superseded_by IS NULL) THEN
      SELECT res.id, res.meter_id INTO v_ok
        FROM ops.exception_occurrence o
        JOIN ingest.message_resolution old ON old.id = o.ref_id
        JOIN ingest.message_resolution res ON res.raw_message_id = old.raw_message_id
                                          AND res.raw_message_received_at = old.raw_message_received_at
       WHERE o.exception_id = e.id AND res.superseded_by IS NULL AND res.outcome = 'resolved'
       LIMIT 1;
      IF FOUND AND ops._auto_resolve(e.id, p_run, jsonb_build_object('resolution_id', v_ok.id, 'meter_id', v_ok.meter_id,
                                       'note', 'The device''s messages now resolve to a meter.')) THEN
        c.auto_resolved := c.auto_resolved + 1;
      END IF;
    END IF;
  END LOOP;
  RETURN c;
END $$;

CREATE FUNCTION ops.detect_unrecognised_device(p_org uuid, p_run uuid, p_since timestamptz)
  RETURNS ops.detector_counts LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, ops AS $$
  SELECT ops._detect_resolution(p_org, p_run, p_since, 'unrecognised_device', ARRAY['unresolved', 'outside_custody'])
$$;
CREATE FUNCTION ops.detect_identity_conflict(p_org uuid, p_run uuid, p_since timestamptz)
  RETURNS ops.detector_counts LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, ops AS $$
  SELECT ops._detect_resolution(p_org, p_run, p_since, 'identity_conflict', ARRAY['ambiguous'])
$$;

-- Data processing: decoding failures and unsupported payloads, grouped per meter (and fPort) while open (D-67).
CREATE FUNCTION ops._detect_decoding(p_org uuid, p_run uuid, p_since timestamptz, p_type text, p_outcomes text[])
  RETURNS ops.detector_counts LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, ops, decoding, ingest AS $$
DECLARE c ops.detector_counts := ROW(0, 0, 0, 0); r record; e record; v_last record;
BEGIN
  FOR r IN
    SELECT d.id AS decoded_id, d.outcome, d.decoded_at, d.engine_version, m.id AS raw_message_id, m.received_at,
           m.fport, res.meter_id
      FROM decoding.decoded_message d
      JOIN ingest.raw_message m ON m.organization_id = d.organization_id AND m.id = d.raw_message_id
                               AND m.received_at = d.raw_message_received_at
      JOIN ingest.message_resolution res ON res.raw_message_id = m.id AND res.raw_message_received_at = m.received_at
                                        AND res.superseded_by IS NULL AND res.outcome = 'resolved'
     WHERE d.organization_id = p_org AND d.is_current AND d.outcome = ANY (p_outcomes)
       AND (p_since IS NULL OR d.decoded_at >= p_since)
  LOOP
    c.subjects_checked := c.subjects_checked + 1;
    c := ops._tally(c, ops._record(p_org, p_run, p_type,
      CASE p_type WHEN 'unsupported_payload' THEN r.meter_id || ':' || coalesce(r.fport::text, 'none') ELSE r.meter_id::text END,
      CASE p_type WHEN 'unsupported_payload'
        THEN format('Payloads on fPort %s cannot be decoded: %s.', coalesce(r.fport::text, 'none'), replace(r.outcome, '_', ' '))
        ELSE format('A payload could not be decoded: %s.', replace(r.outcome, '_', ' ')) END,
      jsonb_build_object('outcome', r.outcome, 'raw_message_id', r.raw_message_id, 'received_at', r.received_at,
                         'fport', r.fport, 'engine_version', r.engine_version),
      'message:' || r.raw_message_id, 'raw_message', r.raw_message_id, r.received_at, r.received_at,
      p_meter => r.meter_id, p_fport => CASE p_type WHEN 'unsupported_payload' THEN r.fport END));
  END LOOP;
  -- Clearing evidence: every message it refers to now has a current, successful decoding.
  FOR e IN SELECT x.id FROM ops.exception x
            WHERE x.organization_id = p_org AND x.type_code = p_type AND x.status IN ('open', 'acknowledged')
  LOOP
    IF NOT EXISTS (
         SELECT 1 FROM ops.exception_occurrence o
          WHERE o.exception_id = e.id
            AND NOT EXISTS (SELECT 1 FROM decoding.decoded_message d
                             WHERE d.raw_message_id = o.ref_id AND d.raw_message_received_at = o.ref_received_at
                               AND d.is_current AND d.outcome IN ('decoded', 'decoded_with_warnings'))) THEN
      SELECT max(d.decoded_at) AS at, count(*) AS n INTO v_last
        FROM ops.exception_occurrence o JOIN decoding.decoded_message d
          ON d.raw_message_id = o.ref_id AND d.raw_message_received_at = o.ref_received_at AND d.is_current
       WHERE o.exception_id = e.id;
      IF ops._auto_resolve(e.id, p_run, jsonb_build_object('reprocessed_messages', v_last.n, 'last_decoded_at', v_last.at,
                             'note', 'Every message was reprocessed and decoded.')) THEN
        c.auto_resolved := c.auto_resolved + 1;
      END IF;
    END IF;
  END LOOP;
  RETURN c;
END $$;

CREATE FUNCTION ops.detect_decoding_failure(p_org uuid, p_run uuid, p_since timestamptz)
  RETURNS ops.detector_counts LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, ops AS $$
  SELECT ops._detect_decoding(p_org, p_run, p_since, 'decoding_failure', ARRAY['payload_invalid', 'engine_error'])
$$;
CREATE FUNCTION ops.detect_unsupported_payload(p_org uuid, p_run uuid, p_since timestamptz)
  RETURNS ops.detector_counts LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, ops AS $$
  SELECT ops._detect_decoding(p_org, p_run, p_since, 'unsupported_payload', ARRAY['no_frame', 'ambiguous_decoder', 'ambiguous_frame'])
$$;

-- Data processing: readings marked suspect or rejected (event, per register).
CREATE FUNCTION ops.detect_invalid_reading(p_org uuid, p_run uuid, p_since timestamptz)
  RETURNS ops.detector_counts LANGUAGE plpgsql SECURITY DEFINER
  SET search_path = pg_catalog, ops, observation, registry, catalog AS $$
DECLARE c ops.detector_counts := ROW(0, 0, 0, 0); r record;
BEGIN
  FOR r IN
    SELECT rd.id, rd.recorded_at, rd.meter_id, rd.meter_register_id, rd.value::text AS value, rd.unit, rd.quality_status,
           rd.measured_at, rd.decoded_message_id, mr.register_code
      FROM observation.meter_reading rd
      JOIN registry.meter_register reg ON reg.id = rd.meter_register_id
      JOIN catalog.meter_model_register mr ON mr.id = reg.meter_model_register_id
     WHERE rd.organization_id = p_org AND rd.superseded_by IS NULL AND rd.quality_status IN ('suspect', 'rejected')
       AND (p_since IS NULL OR rd.recorded_at >= p_since)
  LOOP
    c.subjects_checked := c.subjects_checked + 1;
    c := ops._tally(c, ops._record(p_org, p_run, 'invalid_reading', r.meter_register_id::text,
      format('A %s reading was marked %s.', r.register_code, r.quality_status),
      jsonb_build_object('reading_id', r.id, 'register', r.register_code, 'value', r.value, 'unit', r.unit,
                         'quality_status', r.quality_status, 'measured_at', r.measured_at),
      'reading:' || r.id, 'reading', r.id, r.recorded_at, r.measured_at,
      p_meter => r.meter_id, p_register => r.meter_register_id));
  END LOOP;
  RETURN c;
END $$;

-- Data quality: meter clock going backwards, or a register falling without a rollover (event, per register).
CREATE FUNCTION ops.detect_out_of_order_reading(p_org uuid, p_run uuid, p_since timestamptz)
  RETURNS ops.detector_counts LANGUAGE plpgsql SECURITY DEFINER
  SET search_path = pg_catalog, ops, observation, registry, catalog AS $$
DECLARE c ops.detector_counts := ROW(0, 0, 0, 0); r record;
BEGIN
  FOR r IN
    WITH rd AS (
      SELECT x.id, x.recorded_at, x.received_at, x.meter_id, x.meter_register_id, x.value, x.unit, x.measured_at,
             x.measured_at_basis, mr.register_code, mr.rollover_value,
             lag(x.value) OVER by_time AS prev_value, lag(x.id) OVER by_time AS prev_by_time,
             lag(x.measured_at) OVER by_arrival AS prev_measured, lag(x.measured_at_basis) OVER by_arrival AS prev_basis,
             lag(x.id) OVER by_arrival AS prev_by_arrival
        FROM observation.meter_reading x
        JOIN registry.meter_register reg ON reg.id = x.meter_register_id
        JOIN catalog.meter_model_register mr ON mr.id = reg.meter_model_register_id
       WHERE x.organization_id = p_org AND x.superseded_by IS NULL AND x.quality_status <> 'rejected'
         AND (p_since IS NULL OR x.meter_register_id IN (
               SELECT y.meter_register_id FROM observation.meter_reading y
                WHERE y.organization_id = p_org AND y.recorded_at >= p_since))
      WINDOW by_time AS (PARTITION BY x.meter_register_id ORDER BY x.measured_at, x.received_at),
             by_arrival AS (PARTITION BY x.meter_register_id ORDER BY x.received_at, x.measured_at)
    )
    SELECT rd.*,
           (rd.prev_value IS NOT NULL AND rd.value < rd.prev_value
            AND NOT (rd.rollover_value IS NOT NULL AND rd.prev_value >= rd.rollover_value * 0.9
                     AND rd.value <= rd.rollover_value * 0.1)) AS register_fell,
           (rd.prev_measured IS NOT NULL AND rd.measured_at_basis = 'meter_clock' AND rd.prev_basis = 'meter_clock'
            AND rd.measured_at < rd.prev_measured) AS clock_back
      FROM rd
  LOOP
    IF r.register_fell THEN
      c.subjects_checked := c.subjects_checked + 1;
      c := ops._tally(c, ops._record(p_org, p_run, 'out_of_order_reading', r.meter_register_id::text,
        format('The %s register fell from %s to %s %s without a rollover.', r.register_code, r.prev_value::text,
               r.value::text, r.unit),
        jsonb_build_object('check', 'register_fell', 'reading_id', r.id, 'previous_reading_id', r.prev_by_time,
                           'previous_value', r.prev_value::text, 'value', r.value::text, 'unit', r.unit,
                           'rollover_value', r.rollover_value::text, 'measured_at', r.measured_at),
        'fell:' || r.id, 'reading', r.id, r.recorded_at, r.measured_at,
        p_meter => r.meter_id, p_register => r.meter_register_id));
    END IF;
    IF r.clock_back THEN
      c.subjects_checked := c.subjects_checked + 1;
      c := ops._tally(c, ops._record(p_org, p_run, 'out_of_order_reading', r.meter_register_id::text,
        format('The meter clock went backwards on %s: a later message says %s, the one before said %s.', r.register_code,
               to_char(r.measured_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS "UTC"'),
               to_char(r.prev_measured AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS "UTC"')),
        jsonb_build_object('check', 'clock_back', 'reading_id', r.id, 'previous_reading_id', r.prev_by_arrival,
                           'measured_at', r.measured_at, 'previous_measured_at', r.prev_measured),
        'clock:' || r.id, 'reading', r.id, r.recorded_at, r.measured_at,
        p_meter => r.meter_id, p_register => r.meter_register_id));
    END IF;
  END LOOP;
  RETURN c;
END $$;

-- Data quality: probable or uncertain correlations and repeats (event, per meter).
CREATE FUNCTION ops.detect_possible_duplicate(p_org uuid, p_run uuid, p_since timestamptz)
  RETURNS ops.detector_counts LANGUAGE plpgsql SECURITY DEFINER
  SET search_path = pg_catalog, ops, ingest, observation AS $$
DECLARE c ops.detector_counts := ROW(0, 0, 0, 0); r record; e record;
BEGIN
  FOR r IN
    SELECT 'transmission_observation' AS kind, o.id, o.raw_message_received_at AS ref_at, o.correlation_status AS status,
           o.rule_code, res.meter_id, o.raw_message_id, o.recorded_at AS at
      FROM ingest.transmission_observation o
      JOIN ingest.message_resolution res ON res.raw_message_id = o.raw_message_id
                                        AND res.raw_message_received_at = o.raw_message_received_at
                                        AND res.superseded_by IS NULL AND res.outcome = 'resolved'
     WHERE o.organization_id = p_org AND o.superseded_by IS NULL AND o.correlation_status IN ('probable', 'uncertain')
       AND (p_since IS NULL OR o.recorded_at >= p_since)
    UNION ALL
    SELECT 'measurement_repeat', rp.id, rp.recorded_at, rp.status, rp.rule_code, rd.meter_id, NULL, rp.recorded_at
      FROM observation.measurement_repeat rp
      JOIN observation.meter_reading rd ON rd.id = rp.meter_reading_id AND rd.recorded_at = rp.reading_recorded_at
     WHERE rp.organization_id = p_org AND rp.superseded_by IS NULL AND rp.status IN ('probable', 'uncertain')
       AND (p_since IS NULL OR rp.recorded_at >= p_since)
  LOOP
    c.subjects_checked := c.subjects_checked + 1;
    c := ops._tally(c, ops._record(p_org, p_run, 'possible_duplicate', r.meter_id::text,
      format('A %s is %s (%s).', CASE r.kind WHEN 'transmission_observation' THEN 'transmission correlation'
                                             ELSE 'repeated measurement' END, r.status, r.rule_code),
      jsonb_build_object('kind', r.kind, 'id', r.id, 'status', r.status, 'rule', r.rule_code,
                         'raw_message_id', r.raw_message_id),
      r.kind || ':' || r.id, r.kind, r.id, r.ref_at, r.at, p_meter => r.meter_id));
  END LOOP;
  -- Clearing evidence: every classification it refers to has been superseded (decided confirmed or rejected).
  FOR e IN SELECT x.id FROM ops.exception x
            WHERE x.organization_id = p_org AND x.type_code = 'possible_duplicate' AND x.status IN ('open', 'acknowledged')
  LOOP
    IF NOT EXISTS (
         SELECT 1 FROM ops.exception_occurrence o
          WHERE o.exception_id = e.id AND (
                (o.ref_kind = 'transmission_observation' AND EXISTS (
                   SELECT 1 FROM ingest.transmission_observation t WHERE t.id = o.ref_id AND t.superseded_by IS NULL))
             OR (o.ref_kind = 'measurement_repeat' AND EXISTS (
                   SELECT 1 FROM observation.measurement_repeat m WHERE m.id = o.ref_id AND m.superseded_by IS NULL)))) THEN
      IF ops._auto_resolve(e.id, p_run, jsonb_build_object('note', 'Every classification was decided and superseded.')) THEN
        c.auto_resolved := c.auto_resolved + 1;
      END IF;
    END IF;
  END LOOP;
  RETURN c;
END $$;

-- Asset operations: in custody without an installation for longer than the grace period (condition).
CREATE FUNCTION ops.detect_meter_without_installation(p_org uuid, p_run uuid, p_since timestamptz)
  RETURNS ops.detector_counts LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, ops, registry, client AS $$
DECLARE
  c ops.detector_counts := ROW(0, 0, 0, 0); r record; e record; v_inst record;
  v_grace interval := make_interval(days => coalesce(((SELECT parameters FROM ops._setting(p_org, 'meter_without_installation'))
                                                      ->> 'grace_days')::int, 7));
BEGIN
  FOR r IN
    SELECT cu.id AS custody_id, cu.meter_id, cu.meter_number, lower(cu.valid_during) AS since
      FROM registry.meter_custody cu
     WHERE cu.organization_id = p_org AND cu.valid_during @> now() AND lower(cu.valid_during) < now() - v_grace
       AND NOT EXISTS (SELECT 1 FROM client.meter_installation i
                        WHERE i.organization_id = p_org AND i.meter_id = cu.meter_id AND i.superseded_by IS NULL
                          AND i.occupancy @> now())
  LOOP
    c.subjects_checked := c.subjects_checked + 1;
    c := ops._tally(c, ops._record(p_org, p_run, 'meter_without_installation', r.meter_id::text,
      format('In custody since %s without an installation (grace %s).',
             to_char(r.since AT TIME ZONE 'UTC', 'YYYY-MM-DD'), ops._words(v_grace)),
      jsonb_build_object('custody_id', r.custody_id, 'custody_since', r.since, 'grace_days', extract(day FROM v_grace)),
      'custody:' || r.custody_id || ':' || coalesce((SELECT max(i.recorded_at)::text FROM client.meter_installation i
                                                     WHERE i.organization_id = p_org AND i.meter_id = r.meter_id), 'none'),
      'custody', r.custody_id, NULL, r.since, p_meter => r.meter_id));
  END LOOP;
  -- Clearing evidence: an installation now covers the meter.
  FOR e IN SELECT x.id, x.meter_id FROM ops.exception x
            WHERE x.organization_id = p_org AND x.type_code = 'meter_without_installation' AND x.status IN ('open', 'acknowledged')
  LOOP
    SELECT i.id, i.installed_earliest INTO v_inst FROM client.meter_installation i
     WHERE i.organization_id = p_org AND i.meter_id = e.meter_id AND i.superseded_by IS NULL AND i.occupancy @> now()
     LIMIT 1;
    IF FOUND AND ops._auto_resolve(e.id, p_run, jsonb_build_object('installation_id', v_inst.id,
                                     'installed_earliest', v_inst.installed_earliest, 'note', 'The meter was installed.')) THEN
      c.auto_resolved := c.auto_resolved + 1;
    END IF;
  END LOOP;
  RETURN c;
END $$;

-- ---------------------------------------------------------------------------
-- 5. Running detectors: one run row per type, from where the last successful run started (with overlap;
--    occurrences make reruns harmless). A failing detector records its error and the others still run.
-- ---------------------------------------------------------------------------
CREATE FUNCTION ops._detect(p_org uuid, p_actor_kind text, p_actor uuid)
  RETURNS TABLE (type_code text, subjects_checked integer, raised integer, recurred integer, auto_resolved integer, error text)
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, ops, catalog AS $$
DECLARE t record; v_run uuid; v_since timestamptz; v_c ops.detector_counts; v_err text;
BEGIN
  FOR t IN SELECT et.code FROM catalog.exception_type et ORDER BY et.display_order LOOP
    IF NOT (SELECT s.enabled FROM ops._setting(p_org, t.code) s) THEN
      CONTINUE;
    END IF;
    SELECT max(r.started_at) - interval '1 day' INTO v_since FROM ops.detector_run r
     WHERE r.organization_id = p_org AND r.type_code = t.code AND r.finished_at IS NOT NULL AND r.error IS NULL;
    INSERT INTO ops.detector_run (organization_id, type_code, actor_kind, actor_user_id, checked_from)
    VALUES (p_org, t.code, p_actor_kind, p_actor, v_since) RETURNING id INTO v_run;
    v_err := NULL; v_c := ROW(0, 0, 0, 0);
    BEGIN
      EXECUTE format('SELECT * FROM ops.%I($1, $2, $3)', 'detect_' || t.code) INTO v_c USING p_org, v_run, v_since;
    EXCEPTION WHEN OTHERS THEN
      v_err := SQLSTATE || ': ' || SQLERRM;
    END;
    UPDATE ops.detector_run SET finished_at = clock_timestamp(), subjects_checked = v_c.subjects_checked,
           raised = v_c.raised, recurred = v_c.recurred, auto_resolved = v_c.auto_resolved, error = v_err
     WHERE id = v_run;
    type_code := t.code; subjects_checked := v_c.subjects_checked; raised := v_c.raised; recurred := v_c.recurred;
    auto_resolved := v_c.auto_resolved; error := v_err;
    RETURN NEXT;
  END LOOP;
END $$;

-- The periodic command (role mdms_detector): organizations to check, and a run for one of them.
CREATE FUNCTION ops.detector_organizations() RETURNS SETOF uuid
  LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, tenancy AS $$
  SELECT o.id FROM tenancy.organization o ORDER BY o.id
$$;
CREATE FUNCTION ops.detect(p_org uuid)
  RETURNS TABLE (type_code text, subjects_checked integer, raised integer, recurred integer, auto_resolved integer, error text)
  LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, ops AS $$
  SELECT * FROM ops._detect(p_org, 'system', NULL)
$$;

-- On request, by a user with exception.manage, for their own organization.
CREATE FUNCTION ops.detect_now()
  RETURNS TABLE (type_code text, subjects_checked integer, raised integer, recurred integer, auto_resolved integer, error text)
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, ops, tenancy AS $$
BEGIN
  IF tenancy.current_org() IS NULL OR NOT tenancy.has_permission('exception.manage') THEN
    RAISE EXCEPTION 'not_allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN QUERY SELECT * FROM ops._detect(tenancy.current_org(), 'user', tenancy.current_user_id());
END $$;

-- ---------------------------------------------------------------------------
-- 6. People: acknowledge, resolve, dismiss; organization settings
-- ---------------------------------------------------------------------------
CREATE FUNCTION ops.acknowledge_exception(p_exception uuid, p_note text DEFAULT NULL)
  RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, ops, tenancy AS $$
DECLARE v_org uuid := tenancy.current_org(); v_status text;
BEGIN
  IF v_org IS NULL OR NOT tenancy.has_permission('exception.manage') THEN
    RAISE EXCEPTION 'not_allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  SELECT status INTO v_status FROM ops.exception WHERE id = p_exception AND organization_id = v_org FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'not_found' USING ERRCODE = 'no_data_found'; END IF;
  IF v_status <> 'open' THEN RAISE EXCEPTION 'not_open: only an open exception can be acknowledged'; END IF;
  UPDATE ops.exception SET status = 'acknowledged', acknowledged_at = now(), acknowledged_by = tenancy.current_user_id()
   WHERE id = p_exception;
  INSERT INTO ops.exception_event (organization_id, exception_id, action, actor_kind, actor_user_id, reason)
  VALUES (v_org, p_exception, 'acknowledged', 'user', tenancy.current_user_id(), p_note);
  PERFORM audit.write('exception.acknowledge', 'ops', 'exception', p_exception, '{}'::jsonb, p_note);
END $$;

CREATE FUNCTION ops.close_exception(p_exception uuid, p_action text, p_reason text, p_suppress_until timestamptz DEFAULT NULL)
  RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, ops, tenancy AS $$
DECLARE v_org uuid := tenancy.current_org(); v_status text;
BEGIN
  IF v_org IS NULL OR NOT tenancy.has_permission('exception.manage') THEN
    RAISE EXCEPTION 'not_allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF p_action NOT IN ('resolved', 'dismissed') THEN
    RAISE EXCEPTION 'invalid_action' USING ERRCODE = 'check_violation';
  END IF;
  IF p_suppress_until IS NOT NULL AND (p_action <> 'dismissed' OR p_suppress_until <= now()) THEN
    RAISE EXCEPTION 'invalid_suppression' USING ERRCODE = 'check_violation';
  END IF;
  SELECT status INTO v_status FROM ops.exception WHERE id = p_exception AND organization_id = v_org FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'not_found' USING ERRCODE = 'no_data_found'; END IF;
  IF v_status NOT IN ('open', 'acknowledged') THEN RAISE EXCEPTION 'already_closed: a closed exception stays closed'; END IF;
  UPDATE ops.exception SET status = p_action, closed_at = now(), closed_by_kind = 'user',
         closed_by_user_id = tenancy.current_user_id(), close_reason = p_reason, suppress_until = p_suppress_until
   WHERE id = p_exception;
  INSERT INTO ops.exception_event (organization_id, exception_id, action, actor_kind, actor_user_id, reason, evidence)
  VALUES (v_org, p_exception, p_action, 'user', tenancy.current_user_id(), p_reason,
          CASE WHEN p_suppress_until IS NOT NULL THEN jsonb_build_object('suppress_until', p_suppress_until) END);
  PERFORM audit.write('exception.' || CASE p_action WHEN 'resolved' THEN 'resolve' ELSE 'dismiss' END, 'ops', 'exception',
                      p_exception, jsonb_build_object('suppress_until', p_suppress_until), p_reason);
END $$;

CREATE FUNCTION ops.set_exception_type_setting(p_type text, p_enabled boolean, p_severity text, p_auto_resolve boolean,
                                               p_parameters jsonb DEFAULT '{}')
  RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, ops, catalog, tenancy AS $$
DECLARE v_org uuid := tenancy.current_org(); v_id uuid;
BEGIN
  IF v_org IS NULL OR NOT tenancy.has_permission('organization.manage') THEN
    RAISE EXCEPTION 'not_allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM catalog.exception_type WHERE code = p_type) THEN
    RAISE EXCEPTION 'not_found' USING ERRCODE = 'no_data_found';
  END IF;
  UPDATE ops.exception_type_setting SET valid_during = tstzrange(lower(valid_during), now())
   WHERE organization_id = v_org AND type_code = p_type AND valid_during @> now() AND lower(valid_during) < now();
  INSERT INTO ops.exception_type_setting (organization_id, type_code, enabled, severity, auto_resolve, parameters, created_by)
  VALUES (v_org, p_type, p_enabled, p_severity, p_auto_resolve, coalesce(p_parameters, '{}'), tenancy.current_user_id())
  RETURNING id INTO v_id;
  PERFORM audit.write('exception_type.configure', 'ops', 'exception_type_setting', v_id,
                      jsonb_build_object('type', p_type, 'enabled', p_enabled, 'severity', p_severity,
                                         'auto_resolve', p_auto_resolve, 'parameters', p_parameters));
  RETURN v_id;
END $$;

-- Ownership and grants: everything above runs as the definer; only the entry points are granted.
DO $$
DECLARE f regprocedure;
BEGIN
  FOR f IN SELECT p.oid::regprocedure FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
            WHERE n.nspname = 'ops' AND p.prosecdef LOOP
    EXECUTE format('ALTER FUNCTION %s OWNER TO mdms_definer', f);
    EXECUTE format('REVOKE EXECUTE ON FUNCTION %s FROM PUBLIC', f);
  END LOOP;
END $$;
GRANT USAGE ON TYPE ops.detector_counts TO mdms_definer;
GRANT EXECUTE ON FUNCTION ops.detect_now(), ops.acknowledge_exception(uuid, text),
                          ops.close_exception(uuid, text, text, timestamptz),
                          ops.set_exception_type_setting(text, boolean, text, boolean, jsonb) TO mdms_app;
GRANT EXECUTE ON FUNCTION ops.detector_organizations(), ops.detect(uuid) TO mdms_detector;
GRANT SELECT ON catalog.reporting_profile TO mdms_definer;
GRANT SELECT ON client.reporting_profile_assignment, client.meter_installation TO mdms_definer;
GRANT USAGE ON SCHEMA client TO mdms_definer;
GRANT SELECT ON client.meter_last_uplink TO mdms_definer;
