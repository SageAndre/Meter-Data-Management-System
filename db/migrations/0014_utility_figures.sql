-- Client view stage, step 5 (design v0.1 §5, CV-P3, CV-P4, D-40): utility documents and figures.
-- The utility's meter is a measurement point (purpose e.g. utility_supply, is_third_party); its figures
-- attach to the point, so reconciliation needs no special case for "not our meter".

INSERT INTO tenancy.permission (code) VALUES ('utility_figure.enter'), ('utility_figure.verify');

-- The original file (bill PDF, photograph). The bytes live in object storage under storage_key; the
-- database keeps the hash, so a changed file is detectable. Immutable.
CREATE TABLE client.utility_document (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  organization_id uuid NOT NULL REFERENCES tenancy.organization(id),
  storage_key text NOT NULL CHECK (length(storage_key) > 0),
  sha256 ops.sha256 NOT NULL,
  size_bytes bigint NOT NULL CHECK (size_bytes > 0),
  media_type text NOT NULL,
  document_kind text NOT NULL CHECK (document_kind IN ('bill','photo','other')),
  utility_party_id uuid NULL REFERENCES tenancy.party(id),
  bill_reference text NULL,
  uploaded_by uuid NOT NULL REFERENCES tenancy.app_user(id),
  uploaded_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (organization_id, id),
  UNIQUE (organization_id, sha256)
);
CREATE TRIGGER utility_document_immutable BEFORE UPDATE ON client.utility_document
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only();

-- A figure as a person entered it. Corrections are new rows that supersede the old one, with a reason.
CREATE TABLE client.utility_figure (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  organization_id uuid NOT NULL,
  measurement_point_id uuid NOT NULL,
  kind text NOT NULL CHECK (kind IN ('billed_reading','billed_volume','manual_reading')),
  meter_identifier_as_printed text NULL,
  value ops.exact_decimal NOT NULL CHECK (value >= 0),
  unit text NOT NULL CHECK (length(trim(unit)) > 0),          -- as printed; converted with exact factors only
  reading_at timestamptz NULL,
  period ops.period NULL,
  source text NOT NULL CHECK (source IN ('bill','manual','photo')),
  document_id uuid NULL,
  note text NULL,
  entered_by uuid NOT NULL REFERENCES tenancy.app_user(id),
  entered_at timestamptz NOT NULL DEFAULT now(),
  status text NOT NULL DEFAULT 'entered' CHECK (status IN ('entered','verified','superseded')),
  verified_by uuid NULL REFERENCES tenancy.app_user(id),
  verified_at timestamptz NULL,
  corrects_id uuid NULL UNIQUE REFERENCES client.utility_figure(id),
  correction_reason text NULL,
  superseded_by uuid NULL REFERENCES client.utility_figure(id),
  suggestion_id uuid NULL,
  UNIQUE (organization_id, id),
  FOREIGN KEY (organization_id, measurement_point_id) REFERENCES client.measurement_point(organization_id, id),
  FOREIGN KEY (organization_id, document_id) REFERENCES client.utility_document(organization_id, id),
  CHECK ((kind = 'billed_volume') = (period IS NOT NULL)),
  CHECK ((kind = 'billed_volume') = (reading_at IS NULL)),
  CHECK (period IS NULL OR NOT isempty(period)),
  CHECK (period IS NULL OR (lower(period) IS NOT NULL AND upper(period) IS NOT NULL)),
  CHECK (source = 'manual' OR document_id IS NOT NULL),       -- bills and photos keep their original
  CHECK (kind <> 'billed_reading' OR source = 'bill'),
  CHECK (kind <> 'billed_volume' OR source = 'bill'),
  CHECK ((corrects_id IS NULL) = (correction_reason IS NULL)),
  CHECK ((status = 'verified') = (verified_by IS NOT NULL AND verified_at IS NOT NULL) OR status = 'superseded'),
  CHECK (verified_by IS NULL OR verified_by <> entered_by),     -- CV-P4: verifier is not the author
  CHECK ((status = 'superseded') = (superseded_by IS NOT NULL))
);
CREATE INDEX utility_figure_point ON client.utility_figure (measurement_point_id, kind) WHERE status <> 'superseded';

-- Author and initial state come from the verified session, never from the caller.
CREATE FUNCTION client.utility_figure_insert() RETURNS trigger
  LANGUAGE plpgsql AS $$
BEGIN
  NEW.entered_by := tenancy.current_user_id();
  NEW.entered_at := now();
  NEW.status := 'entered';
  NEW.verified_by := NULL;
  NEW.verified_at := NULL;
  NEW.superseded_by := NULL;
  IF NEW.entered_by IS NULL THEN
    RAISE EXCEPTION 'no_verified_user' USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER utility_figure_insert BEFORE INSERT ON client.utility_figure
  FOR EACH ROW EXECUTE FUNCTION client.utility_figure_insert();

-- Only two transitions: entered -> verified (by someone else, with utility_figure.verify), and
-- entered/verified -> superseded (by the row that corrects it). Values never change.
CREATE FUNCTION client.utility_figure_guard() RETURNS trigger
  LANGUAGE plpgsql AS $$
BEGIN
  IF (to_jsonb(OLD) - ARRAY['status','verified_by','verified_at','superseded_by'])
     IS DISTINCT FROM (to_jsonb(NEW) - ARRAY['status','verified_by','verified_at','superseded_by']) THEN
    RAISE EXCEPTION 'immutable_row: a utility figure''s values never change; enter a correction'
      USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  IF OLD.status = 'superseded' THEN
    RAISE EXCEPTION 'immutable_row: superseded figure' USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  IF NEW.status = 'verified' AND OLD.status = 'entered' THEN
    IF NOT tenancy.has_permission('utility_figure.verify') THEN
      RAISE EXCEPTION 'permission_denied: utility_figure.verify required' USING ERRCODE = 'insufficient_privilege';
    END IF;
    NEW.verified_by := tenancy.current_user_id();
    NEW.verified_at := now();
    IF NEW.verified_by IS NULL OR NEW.verified_by = OLD.entered_by THEN
      RAISE EXCEPTION 'verifier_is_author: a figure is verified by someone other than the person who entered it'
        USING ERRCODE = 'integrity_constraint_violation';
    END IF;
  ELSIF NEW.status = 'superseded' THEN
    IF NOT EXISTS (SELECT 1 FROM client.utility_figure r WHERE r.id = NEW.superseded_by AND r.corrects_id = OLD.id) THEN
      RAISE EXCEPTION 'superseded_by_must_correct: the superseding figure must name this one in corrects_id'
        USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    NEW.verified_by := OLD.verified_by;
    NEW.verified_at := OLD.verified_at;
  ELSIF (NEW.status, NEW.verified_by, NEW.verified_at, NEW.superseded_by)
        IS DISTINCT FROM (OLD.status, OLD.verified_by, OLD.verified_at, OLD.superseded_by) THEN
    RAISE EXCEPTION 'invalid_transition: % -> %', OLD.status, NEW.status USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER utility_figure_guard BEFORE UPDATE ON client.utility_figure
  FOR EACH ROW EXECUTE FUNCTION client.utility_figure_guard();

-- Correct a figure: the replacement is entered (and must be verified again) and the old one superseded.
CREATE FUNCTION client.correct_utility_figure(p_old uuid, p_changes jsonb, p_reason text) RETURNS uuid
  LANGUAGE plpgsql AS $$
DECLARE o client.utility_figure; v uuid;
BEGIN
  IF p_reason IS NULL OR length(trim(p_reason)) = 0 THEN RAISE EXCEPTION 'correction_reason_required'; END IF;
  SELECT * INTO o FROM client.utility_figure WHERE id = p_old AND status <> 'superseded' FOR UPDATE;
  IF o.id IS NULL THEN RAISE EXCEPTION 'figure_not_current'; END IF;
  INSERT INTO client.utility_figure (organization_id, measurement_point_id, kind, meter_identifier_as_printed, value,
      unit, reading_at, period, source, document_id, note, corrects_id, correction_reason)
  VALUES (o.organization_id, o.measurement_point_id, o.kind,
      CASE WHEN p_changes ? 'meter_identifier_as_printed' THEN p_changes->>'meter_identifier_as_printed' ELSE o.meter_identifier_as_printed END,
      coalesce((p_changes->>'value')::numeric, o.value),
      coalesce(p_changes->>'unit', o.unit),
      coalesce((p_changes->>'reading_at')::timestamptz, o.reading_at),
      coalesce((p_changes->>'period')::tstzrange, o.period),
      o.source,
      coalesce((p_changes->>'document_id')::uuid, o.document_id),
      CASE WHEN p_changes ? 'note' THEN p_changes->>'note' ELSE o.note END,
      p_old, p_reason)
  RETURNING id INTO v;
  UPDATE client.utility_figure SET status = 'superseded', superseded_by = v WHERE id = p_old;
  RETURN v;
END $$;

-- A correction row must actually supersede the row it names, by commit time (no half-done corrections).
CREATE FUNCTION client.utility_figure_correction_complete() RETURNS trigger
  LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.corrects_id IS NOT NULL AND NOT EXISTS (
       SELECT 1 FROM client.utility_figure o WHERE o.id = NEW.corrects_id AND o.superseded_by = NEW.id) THEN
    RAISE EXCEPTION 'correction_incomplete: use client.correct_utility_figure' USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER utility_figure_correction_complete AFTER INSERT ON client.utility_figure
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION client.utility_figure_correction_complete();

-- What an OCR step suggests from a document. Never used in calculations: a person enters or confirms
-- it as a utility_figure, which then names the suggestion it came from.
CREATE TABLE client.utility_figure_suggestion (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  organization_id uuid NOT NULL,
  document_id uuid NOT NULL,
  suggested jsonb NOT NULL,
  engine text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (organization_id, id),
  FOREIGN KEY (organization_id, document_id) REFERENCES client.utility_document(organization_id, id)
);
CREATE TRIGGER utility_figure_suggestion_immutable BEFORE UPDATE ON client.utility_figure_suggestion
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only();
ALTER TABLE client.utility_figure ADD FOREIGN KEY (organization_id, suggestion_id)
  REFERENCES client.utility_figure_suggestion(organization_id, id);

GRANT SELECT, INSERT ON client.utility_document, client.utility_figure, client.utility_figure_suggestion TO mdms_app;
GRANT UPDATE (status, verified_by, verified_at, superseded_by) ON client.utility_figure TO mdms_app;
GRANT SELECT ON client.utility_document, client.utility_figure, client.utility_figure_suggestion TO mdms_readonly, mdms_definer;
GRANT EXECUTE ON FUNCTION client.correct_utility_figure(uuid, jsonb, text) TO mdms_app;

DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['client.utility_document','client.utility_figure','client.utility_figure_suggestion'] LOOP
    PERFORM ops.enable_rls(t::regclass);
    EXECUTE format('CREATE POLICY tenant_read ON %s FOR SELECT USING (organization_id = (SELECT tenancy.current_org()))', t);
    EXECUTE format('CREATE POLICY tenant_insert ON %s FOR INSERT WITH CHECK (organization_id = (SELECT tenancy.current_org()) '
                   'AND tenancy.has_permission(''utility_figure.enter''))', t);
  END LOOP;
END $$;
CREATE POLICY tenant_update ON client.utility_figure FOR UPDATE
  USING (organization_id = (SELECT tenancy.current_org())
         AND (tenancy.has_permission('utility_figure.verify') OR tenancy.has_permission('utility_figure.enter')))
  WITH CHECK (organization_id = (SELECT tenancy.current_org()));
