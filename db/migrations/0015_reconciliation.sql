-- Client view stage, step 6 (design v0.1 §8, CV-P9, CV-P10, CV-P4): reconciliation templates and runs.
-- One mechanism for every client type: upstream points vs downstream points at any level, or usage only.

INSERT INTO tenancy.permission (code) VALUES ('reconciliation.run'), ('reconciliation.finalize');

CREATE TABLE client.reconciliation_template (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  organization_id uuid NOT NULL,
  customer_id uuid NOT NULL,
  name text NOT NULL CHECK (length(trim(name)) > 0),
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (organization_id, id),
  UNIQUE (customer_id, name),
  FOREIGN KEY (organization_id, customer_id) REFERENCES client.customer(organization_id, id)
);
CREATE TRIGGER reconciliation_template_update BEFORE UPDATE ON client.reconciliation_template
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only('name');

-- Templates are versioned: a change is a new version; runs name the version they used. Immutable.
CREATE TABLE client.reconciliation_template_version (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  organization_id uuid NOT NULL,
  template_id uuid NOT NULL,
  version integer NOT NULL CHECK (version > 0),
  unit text NOT NULL,
  tolerance_percent ops.exact_decimal NULL CHECK (tolerance_percent IS NULL OR tolerance_percent >= 0),  -- NULL: policy default
  created_by uuid NOT NULL REFERENCES tenancy.app_user(id),
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (organization_id, id),
  UNIQUE (template_id, version),
  FOREIGN KEY (organization_id, template_id) REFERENCES client.reconciliation_template(organization_id, id)
);
CREATE TRIGGER reconciliation_template_version_immutable BEFORE UPDATE ON client.reconciliation_template_version
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only();

CREATE TABLE client.reconciliation_template_point (
  organization_id uuid NOT NULL,
  template_version_id uuid NOT NULL,
  measurement_point_id uuid NOT NULL,
  side text NOT NULL CHECK (side IN ('upstream','downstream')),
  PRIMARY KEY (template_version_id, measurement_point_id),     -- a point is on one side only
  FOREIGN KEY (organization_id, template_version_id) REFERENCES client.reconciliation_template_version(organization_id, id),
  FOREIGN KEY (organization_id, measurement_point_id) REFERENCES client.measurement_point(organization_id, id)
);
CREATE TRIGGER reconciliation_template_point_immutable BEFORE UPDATE ON client.reconciliation_template_point
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only();

-- A run: inputs, totals and assessment for one template version and period. Draft runs are simply
-- recomputed as new drafts; a final run is frozen and only ever superseded by a newer run, with a reason.
CREATE TABLE client.reconciliation_run (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  organization_id uuid NOT NULL,
  template_version_id uuid NOT NULL,
  period ops.period NOT NULL CHECK (lower(period) IS NOT NULL AND upper(period) IS NOT NULL AND NOT isempty(period)),
  unit text NOT NULL,
  upstream_total text NULL,          -- exact decimal text, or n/d when no finite decimal exists (never rounded)
  downstream_total text NULL,
  difference text NULL,
  difference_percent text NULL,
  tolerance_percent ops.exact_decimal NULL,
  assessment text NOT NULL CHECK (assessment IN ('within_tolerance','exceeds_tolerance','not_assessable','usage_only')),
  flags text[] NOT NULL DEFAULT '{}',
  result jsonb NOT NULL,             -- the full computation, every input with its evidence
  policy jsonb NOT NULL,             -- the policy parameters in force, frozen with the run
  engine_version text NOT NULL,
  status text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','final','superseded')),
  created_by uuid NOT NULL REFERENCES tenancy.app_user(id),
  created_at timestamptz NOT NULL DEFAULT now(),
  finalized_by uuid NULL REFERENCES tenancy.app_user(id),
  finalized_at timestamptz NULL,
  supersedes_id uuid NULL UNIQUE REFERENCES client.reconciliation_run(id),
  supersede_reason text NULL,
  superseded_by uuid NULL REFERENCES client.reconciliation_run(id),
  UNIQUE (organization_id, id),
  FOREIGN KEY (organization_id, template_version_id) REFERENCES client.reconciliation_template_version(organization_id, id),
  CHECK ((supersedes_id IS NULL) = (supersede_reason IS NULL)),
  CHECK ((finalized_by IS NULL) = (finalized_at IS NULL)),
  CHECK (status = 'draft' OR finalized_by IS NOT NULL OR status = 'superseded'),
  CHECK ((status = 'superseded') = (superseded_by IS NOT NULL))
);
CREATE INDEX reconciliation_run_template ON client.reconciliation_run (template_version_id, lower(period));

CREATE TABLE client.reconciliation_run_input (
  organization_id uuid NOT NULL,
  run_id uuid NOT NULL,
  measurement_point_id uuid NOT NULL,
  side text NOT NULL CHECK (side IN ('upstream','downstream')),
  source text NOT NULL CHECK (source IN ('meter_readings','utility_figures','none')),
  value text NULL,
  status text NOT NULL CHECK (status IN ('complete','complete_with_flags','partial','insufficient')),
  flags text[] NOT NULL DEFAULT '{}',
  usage jsonb NOT NULL,
  PRIMARY KEY (run_id, measurement_point_id),
  FOREIGN KEY (organization_id, run_id) REFERENCES client.reconciliation_run(organization_id, id),
  FOREIGN KEY (organization_id, measurement_point_id) REFERENCES client.measurement_point(organization_id, id)
);
-- Utility figures a run used: referenced, so a finalized run can be checked against them (CV-P4).
CREATE TABLE client.reconciliation_run_figure (
  organization_id uuid NOT NULL,
  run_id uuid NOT NULL,
  utility_figure_id uuid NOT NULL,
  PRIMARY KEY (run_id, utility_figure_id),
  FOREIGN KEY (organization_id, run_id) REFERENCES client.reconciliation_run(organization_id, id),
  FOREIGN KEY (organization_id, utility_figure_id) REFERENCES client.utility_figure(organization_id, id)
);
CREATE TRIGGER reconciliation_run_input_immutable BEFORE UPDATE ON client.reconciliation_run_input
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only();
CREATE TRIGGER reconciliation_run_figure_immutable BEFORE UPDATE ON client.reconciliation_run_figure
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only();

-- Inputs are written only while the run is a draft created in this transaction's session user.
CREATE FUNCTION client.reconciliation_child_guard() RETURNS trigger
  LANGUAGE plpgsql AS $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM client.reconciliation_run r WHERE r.id = NEW.run_id AND r.status = 'draft'
                  AND r.created_by = tenancy.current_user_id()) THEN
    RAISE EXCEPTION 'run_not_open: inputs are added only to your own draft run' USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER reconciliation_run_input_guard BEFORE INSERT ON client.reconciliation_run_input
  FOR EACH ROW EXECUTE FUNCTION client.reconciliation_child_guard();
CREATE TRIGGER reconciliation_run_figure_guard BEFORE INSERT ON client.reconciliation_run_figure
  FOR EACH ROW EXECUTE FUNCTION client.reconciliation_child_guard();

CREATE FUNCTION client.reconciliation_run_insert() RETURNS trigger
  LANGUAGE plpgsql AS $$
BEGIN
  NEW.created_by := tenancy.current_user_id();
  NEW.created_at := now();
  NEW.status := 'draft';
  NEW.finalized_by := NULL;
  NEW.finalized_at := NULL;
  NEW.superseded_by := NULL;
  IF NEW.supersedes_id IS NOT NULL AND NOT EXISTS (
       SELECT 1 FROM client.reconciliation_run o WHERE o.id = NEW.supersedes_id AND o.status = 'final'
          AND o.template_version_id IS NOT NULL) THEN
    RAISE EXCEPTION 'supersedes_final_only: only a final run is superseded; drafts are simply recomputed'
      USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER reconciliation_run_insert BEFORE INSERT ON client.reconciliation_run
  FOR EACH ROW EXECUTE FUNCTION client.reconciliation_run_insert();

-- draft -> final (finalize rules), final -> superseded (by the run that names it). Nothing else changes.
CREATE FUNCTION client.reconciliation_run_guard() RETURNS trigger
  LANGUAGE plpgsql AS $$
DECLARE v_rule text; v_user uuid := tenancy.current_user_id();
BEGIN
  IF (to_jsonb(OLD) - ARRAY['status','finalized_by','finalized_at','superseded_by'])
     IS DISTINCT FROM (to_jsonb(NEW) - ARRAY['status','finalized_by','finalized_at','superseded_by']) THEN
    RAISE EXCEPTION 'immutable_row: a run''s results never change; compute a new run' USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  IF OLD.status = 'draft' AND NEW.status = 'final' THEN
    IF NOT tenancy.has_permission('reconciliation.finalize') THEN
      RAISE EXCEPTION 'permission_denied: reconciliation.finalize required' USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF OLD.assessment = 'not_assessable' THEN
      RAISE EXCEPTION 'not_assessable: a run that cannot be assessed is not finalized' USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF EXISTS (SELECT 1 FROM client.reconciliation_run_figure rf JOIN client.utility_figure f ON f.id = rf.utility_figure_id
                WHERE rf.run_id = OLD.id AND f.status <> 'verified') THEN
      RAISE EXCEPTION 'unverified_figures: every utility figure in a final run is verified by someone other than its author (CV-P4)'
        USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    v_rule := coalesce(OLD.policy->>'finalize', 'any_permitted_user');
    IF v_rule = 'second_person' AND v_user = OLD.created_by THEN
      RAISE EXCEPTION 'second_person_required: the run is finalized by someone other than who computed it'
        USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    NEW.finalized_by := v_user;
    NEW.finalized_at := now();
  ELSIF OLD.status = 'final' AND NEW.status = 'superseded' THEN
    IF NOT EXISTS (SELECT 1 FROM client.reconciliation_run r WHERE r.id = NEW.superseded_by AND r.supersedes_id = OLD.id) THEN
      RAISE EXCEPTION 'superseded_by_must_supersede' USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    NEW.finalized_by := OLD.finalized_by;
    NEW.finalized_at := OLD.finalized_at;
  ELSE
    RAISE EXCEPTION 'invalid_transition: % -> %', OLD.status, NEW.status USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER reconciliation_run_guard BEFORE UPDATE ON client.reconciliation_run
  FOR EACH ROW EXECUTE FUNCTION client.reconciliation_run_guard();

GRANT SELECT, INSERT ON client.reconciliation_template, client.reconciliation_template_version,
  client.reconciliation_template_point, client.reconciliation_run, client.reconciliation_run_input,
  client.reconciliation_run_figure TO mdms_app;
GRANT UPDATE (name) ON client.reconciliation_template TO mdms_app;
GRANT UPDATE (status, finalized_by, finalized_at, superseded_by) ON client.reconciliation_run TO mdms_app;
GRANT SELECT ON client.reconciliation_template, client.reconciliation_template_version, client.reconciliation_template_point,
  client.reconciliation_run, client.reconciliation_run_input, client.reconciliation_run_figure TO mdms_readonly, mdms_definer;

DO $$
DECLARE t text; perm text;
BEGIN
  FOREACH t IN ARRAY ARRAY['client.reconciliation_template','client.reconciliation_template_version',
                           'client.reconciliation_template_point','client.reconciliation_run',
                           'client.reconciliation_run_input','client.reconciliation_run_figure'] LOOP
    perm := CASE WHEN t LIKE 'client.reconciliation_template%' THEN 'client.manage' ELSE 'reconciliation.run' END;
    PERFORM ops.enable_rls(t::regclass);
    EXECUTE format('CREATE POLICY tenant_read ON %s FOR SELECT USING (organization_id = (SELECT tenancy.current_org()))', t);
    EXECUTE format('CREATE POLICY tenant_insert ON %s FOR INSERT WITH CHECK (organization_id = (SELECT tenancy.current_org()) '
                   'AND tenancy.has_permission(%L))', t, perm);
  END LOOP;
END $$;
CREATE POLICY tenant_update ON client.reconciliation_template FOR UPDATE
  USING (organization_id = (SELECT tenancy.current_org()) AND tenancy.has_permission('client.manage'))
  WITH CHECK (organization_id = (SELECT tenancy.current_org()));
CREATE POLICY tenant_update ON client.reconciliation_run FOR UPDATE
  USING (organization_id = (SELECT tenancy.current_org())
         AND (tenancy.has_permission('reconciliation.finalize') OR tenancy.has_permission('reconciliation.run')))
  WITH CHECK (organization_id = (SELECT tenancy.current_org()));
