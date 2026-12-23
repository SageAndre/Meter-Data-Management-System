-- Reprocessing (decoding spec §9, D-92): stored messages are decoded again with the decoder version assigned
-- now. The worker writes the new decoding and makes it current (decoding.make_current); this function then
-- marks the observations of the decoding it replaced as superseded, with the same sentinel as a re-resolution
-- (observation.supersede_resolution). The earlier decoding and its observations stay, for reproduction.

CREATE INDEX decoded_message_reprocess_batch ON decoding.decoded_message (reprocess_batch_id)
  WHERE reprocess_batch_id IS NOT NULL;

CREATE FUNCTION observation.supersede_decoding(p_decoded uuid, p_received_at timestamptz) RETURNS integer
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, observation, decoding, tenancy AS $$
DECLARE v_org uuid := tenancy.current_org(); d decoding.decoded_message; n integer; v_total integer := 0;
BEGIN
  IF v_org IS NULL OR NOT tenancy.has_permission('decoder.assign') THEN
    RAISE EXCEPTION 'not_allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  SELECT * INTO d FROM decoding.decoded_message
   WHERE id = p_decoded AND raw_message_received_at = p_received_at AND organization_id = v_org;
  IF d.id IS NULL THEN
    RAISE EXCEPTION 'not_allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  -- Only a decoding that a newer one has replaced: the current decoding's observations stay current.
  IF d.is_current THEN
    RAISE EXCEPTION 'decoding_is_current' USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  IF d.message_resolution_id IS NULL THEN
    RETURN 0;
  END IF;
  UPDATE observation.meter_reading SET superseded_by = ops.global_sentinel()
   WHERE message_resolution_id = d.message_resolution_id AND decoded_message_id = p_decoded
     AND decoded_received_at = p_received_at AND superseded_by IS NULL;
  GET DIAGNOSTICS n = ROW_COUNT; v_total := v_total + n;
  UPDATE observation.measurement SET superseded_by = ops.global_sentinel()
   WHERE message_resolution_id = d.message_resolution_id AND decoded_message_id = p_decoded
     AND decoded_received_at = p_received_at AND superseded_by IS NULL;
  GET DIAGNOSTICS n = ROW_COUNT; v_total := v_total + n;
  UPDATE observation.meter_event SET superseded_by = ops.global_sentinel()
   WHERE message_resolution_id = d.message_resolution_id AND decoded_message_id = p_decoded
     AND decoded_received_at = p_received_at AND superseded_by IS NULL;
  GET DIAGNOSTICS n = ROW_COUNT; v_total := v_total + n;
  RETURN v_total;
END $$;

ALTER FUNCTION observation.supersede_decoding(uuid, timestamptz) OWNER TO mdms_definer;
REVOKE ALL ON FUNCTION observation.supersede_decoding(uuid, timestamptz) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION observation.supersede_decoding(uuid, timestamptz) TO mdms_app;
