-- Uplink history import (I3): a file of network-server envelopes, one per line, is registered with its
-- integration; each line becomes an import record and is recorded through ingest.record_delivery, exactly
-- as a live delivery, then processed by the worker. Plan: docs/design/history-import-plan-v0.1.md.

-- The same envelope delivered twice to one integration is found by its hash.
CREATE INDEX delivery_envelope ON ingest.integration_delivery (integration_id, envelope_sha256);
-- Deliveries of an import record, and the pending records of a file in order.
CREATE INDEX delivery_import_record ON ingest.integration_delivery (import_record_id) WHERE import_record_id IS NOT NULL;
CREATE INDEX import_record_pending ON ingest.import_record (import_file_id, record_number) WHERE outcome = 'pending';

-- Register an uploaded payload history file for an active integration of this organization. The file's
-- format is the integration's envelope format. The same file twice is refused by the unique key.
CREATE FUNCTION ingest.register_import_file(p_integration uuid, p_file_name text, p_sha256 bytea,
                                            p_byte_size bigint, p_storage_uri text)
  RETURNS uuid
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, ingest, tenancy AS $$
DECLARE v_org uuid := tenancy.current_org(); i ingest.integration; v_id uuid;
BEGIN
  IF v_org IS NULL OR NOT tenancy.has_permission('import.run') THEN
    RAISE EXCEPTION 'not_allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  SELECT * INTO i FROM ingest.integration WHERE id = p_integration AND organization_id = v_org;
  IF i.id IS NULL THEN
    RAISE EXCEPTION 'not_found' USING ERRCODE = 'no_data_found';
  END IF;
  IF i.status <> 'active' THEN
    RAISE EXCEPTION 'integration_not_active: history is imported through an active integration' USING ERRCODE = 'check_violation';
  END IF;
  IF p_file_name IS NULL OR btrim(p_file_name) = '' THEN
    RAISE EXCEPTION 'file_name_required' USING ERRCODE = 'check_violation';
  END IF;
  INSERT INTO ingest.import_file (organization_id, integration_id, purpose, file_name, sha256, byte_size, storage_uri,
                                  format, uploaded_by)
  VALUES (v_org, i.id, 'payload_history', btrim(p_file_name), p_sha256, p_byte_size, p_storage_uri,
          i.integration_type, tenancy.current_user_id())
  RETURNING id INTO v_id;
  PERFORM audit.write('import_file.register', 'ingest', 'import_file', v_id,
                      jsonb_build_object('integration', i.id, 'file_name', p_file_name, 'sha256', encode(p_sha256, 'hex'),
                                         'byte_size', p_byte_size));
  RETURN v_id;
END $$;

-- Record one pending line of a payload history file as a delivery of the file's integration. The stored
-- line itself is the envelope (the caller supplies only what the adapter read from it, as for a live
-- delivery). An envelope already delivered to this integration makes the record a duplicate.
CREATE FUNCTION ingest.import_delivery(p_record uuid, p_received_at timestamptz, p_transport_message_id text,
                                       p_envelope_json jsonb, p_parse_status text, p_messages jsonb)
  RETURNS jsonb
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, ingest, tenancy AS $$
DECLARE
  v_org uuid := tenancy.current_org();
  r ingest.import_record; f ingest.import_file; i ingest.integration;
  v_dup_id uuid; v_dup_at timestamptz; v_id uuid;
BEGIN
  IF v_org IS NULL OR NOT tenancy.has_permission('import.run') THEN
    RAISE EXCEPTION 'not_allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  SELECT * INTO r FROM ingest.import_record WHERE id = p_record AND organization_id = v_org FOR UPDATE;
  IF r.id IS NULL THEN
    RAISE EXCEPTION 'not_found' USING ERRCODE = 'no_data_found';
  END IF;
  IF r.outcome <> 'pending' THEN
    RAISE EXCEPTION 'record_decided: the import record already has an outcome' USING ERRCODE = 'check_violation';
  END IF;
  SELECT * INTO f FROM ingest.import_file WHERE id = r.import_file_id;
  IF f.purpose <> 'payload_history' OR f.integration_id IS NULL THEN
    RAISE EXCEPTION 'not_a_payload_history_file' USING ERRCODE = 'check_violation';
  END IF;
  IF p_received_at IS NULL THEN
    RAISE EXCEPTION 'received_at_required' USING ERRCODE = 'check_violation';
  END IF;
  SELECT * INTO i FROM ingest.integration WHERE id = f.integration_id;
  SELECT id, received_at INTO v_dup_id, v_dup_at FROM ingest.integration_delivery
   WHERE integration_id = i.id AND envelope_sha256 = sha256(r.raw_record)
   ORDER BY received_at LIMIT 1;
  IF v_dup_id IS NOT NULL THEN
    UPDATE ingest.import_record SET outcome = 'duplicate', created_entity_id = v_dup_id WHERE id = r.id;
    RETURN jsonb_build_object('outcome', 'duplicate', 'delivery_id', v_dup_id, 'received_at', v_dup_at);
  END IF;
  v_id := ingest.record_delivery(i.id, p_received_at, p_transport_message_id, r.raw_record, i.integration_type,
                                 p_envelope_json, p_parse_status, p_messages, r.id);
  UPDATE ingest.import_record SET outcome = 'accepted', created_entity_id = v_id WHERE id = r.id;
  RETURN jsonb_build_object('outcome', 'accepted', 'delivery_id', v_id, 'received_at', p_received_at);
END $$;

-- Reject one pending record with a reason. Its line stays stored in the record.
CREATE FUNCTION ingest.reject_import_record(p_record uuid, p_error text)
  RETURNS void
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, ingest, tenancy AS $$
BEGIN
  IF tenancy.current_org() IS NULL OR NOT tenancy.has_permission('import.run') THEN
    RAISE EXCEPTION 'not_allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF p_error IS NULL OR btrim(p_error) = '' THEN
    RAISE EXCEPTION 'reason_required' USING ERRCODE = 'check_violation';
  END IF;
  UPDATE ingest.import_record SET outcome = 'rejected', error = left(p_error, 2000)
   WHERE id = p_record AND organization_id = tenancy.current_org() AND outcome = 'pending';
  IF NOT FOUND THEN
    RAISE EXCEPTION 'not_pending' USING ERRCODE = 'check_violation';
  END IF;
END $$;

-- Recount a file's records. While records are pending the file is processing; once none are, it is
-- complete, or partially_rejected when any record was rejected. A final file no longer changes.
CREATE FUNCTION ingest.import_file_progress(p_file uuid)
  RETURNS jsonb
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, ingest, tenancy AS $$
DECLARE f ingest.import_file; v_total int; v_pending int; v_acc int; v_rej int; v_dup int; v_status text;
BEGIN
  IF tenancy.current_org() IS NULL OR NOT tenancy.has_permission('import.run') THEN
    RAISE EXCEPTION 'not_allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  SELECT * INTO f FROM ingest.import_file WHERE id = p_file AND organization_id = tenancy.current_org() FOR UPDATE;
  IF f.id IS NULL THEN
    RAISE EXCEPTION 'not_found' USING ERRCODE = 'no_data_found';
  END IF;
  SELECT count(*), count(*) FILTER (WHERE outcome = 'pending'), count(*) FILTER (WHERE outcome = 'accepted'),
         count(*) FILTER (WHERE outcome = 'rejected'), count(*) FILTER (WHERE outcome = 'duplicate')
    INTO v_total, v_pending, v_acc, v_rej, v_dup
    FROM ingest.import_record WHERE import_file_id = f.id;
  IF f.status NOT IN ('complete', 'partially_rejected', 'failed') THEN
    v_status := CASE WHEN v_pending > 0 AND v_pending = v_total THEN f.status
                     WHEN v_pending > 0 THEN 'processing'
                     WHEN v_rej > 0 THEN 'partially_rejected'
                     ELSE 'complete' END;
    UPDATE ingest.import_file
       SET status = v_status, records_total = v_total, records_accepted = v_acc, records_rejected = v_rej,
           records_duplicate = v_dup
     WHERE id = f.id;
    IF v_status IN ('complete', 'partially_rejected') THEN
      PERFORM audit.write('import_file.finish', 'ingest', 'import_file', f.id,
                          jsonb_build_object('status', v_status, 'accepted', v_acc, 'rejected', v_rej, 'duplicate', v_dup));
    END IF;
  ELSE
    v_status := f.status;
  END IF;
  RETURN jsonb_build_object('status', v_status, 'total', v_total, 'pending', v_pending, 'accepted', v_acc,
                            'rejected', v_rej, 'duplicate', v_dup);
END $$;

DO $$
DECLARE f text;
BEGIN
  FOREACH f IN ARRAY ARRAY['ingest.register_import_file(uuid,text,bytea,bigint,text)',
                           'ingest.import_delivery(uuid,timestamptz,text,jsonb,text,jsonb)',
                           'ingest.reject_import_record(uuid,text)',
                           'ingest.import_file_progress(uuid)'] LOOP
    EXECUTE format('ALTER FUNCTION %s OWNER TO mdms_definer', f);
    EXECUTE format('REVOKE ALL ON FUNCTION %s FROM PUBLIC', f);
    EXECUTE format('GRANT EXECUTE ON FUNCTION %s TO mdms_app', f);
  END LOOP;
END $$;
