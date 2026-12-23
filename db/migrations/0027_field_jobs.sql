-- R2 Field Operations (D-85): jobs done on site. A job says what has to be done, where, by whom and by when,
-- and later what was found. It never changes a meter's record itself: an installation or removal is recorded on
-- the site's layout, with its own times and evidence, so a finished job is not proof of either.
CREATE TABLE ops.field_job (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  organization_id uuid NOT NULL REFERENCES tenancy.organization(id),
  number integer NOT NULL,                                  -- per organization, given by the trigger below
  kind text NOT NULL CHECK (kind IN ('install', 'replace', 'remove', 'inspect', 'repair', 'read', 'other')),
  title text NOT NULL CHECK (length(trim(title)) > 0),
  instructions text NULL,
  priority text NOT NULL DEFAULT 'normal' CHECK (priority IN ('normal', 'urgent')),
  due_on date NULL,
  assigned_to text NULL CHECK (length(trim(assigned_to)) > 0),   -- a name: a technician or contractor need not have a sign-in
  site_id uuid NOT NULL,
  measurement_point_id uuid NULL,
  meter_id uuid NULL REFERENCES registry.meter(id),
  exception_id uuid NULL,
  status text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'started', 'done', 'cancelled')),
  finished_at timestamptz NULL,                              -- when the work ended, as reported
  outcome text NULL,                                         -- what was done or found, or why it was cancelled
  created_at timestamptz NOT NULL DEFAULT now(),
  created_by uuid NULL REFERENCES tenancy.app_user(id),
  UNIQUE (organization_id, id),
  CONSTRAINT field_job_number UNIQUE (organization_id, number),
  FOREIGN KEY (organization_id, site_id) REFERENCES client.site(organization_id, id),
  FOREIGN KEY (organization_id, measurement_point_id) REFERENCES client.measurement_point(organization_id, id),
  FOREIGN KEY (organization_id, exception_id) REFERENCES ops.exception(organization_id, id),
  CHECK ((status IN ('done', 'cancelled')) = (finished_at IS NOT NULL)),
  CHECK ((finished_at IS NULL) = (outcome IS NULL)),
  CHECK (length(trim(outcome)) > 0)
);
CREATE INDEX ON ops.field_job (organization_id, status, due_on);
CREATE INDEX ON ops.field_job (organization_id, meter_id) WHERE meter_id IS NOT NULL;

CREATE FUNCTION ops.field_job_new() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.status <> 'open' THEN
    RAISE EXCEPTION 'job_must_start_open: a new job is open' USING ERRCODE = 'check_violation';
  END IF;
  IF NEW.measurement_point_id IS NOT NULL AND NOT EXISTS (
       SELECT 1 FROM client.measurement_point p WHERE p.id = NEW.measurement_point_id AND p.site_id = NEW.site_id) THEN
    RAISE EXCEPTION 'point_not_on_site: the measurement point is on another site' USING ERRCODE = 'check_violation';
  END IF;
  -- One at a time per organization, so numbers follow each other without gaps or repeats.
  PERFORM pg_advisory_xact_lock(hashtextextended('field_job:' || NEW.organization_id, 0));
  SELECT coalesce(max(number), 0) + 1 INTO NEW.number FROM ops.field_job WHERE organization_id = NEW.organization_id;
  RETURN NEW;
END $$;
CREATE TRIGGER field_job_new BEFORE INSERT ON ops.field_job FOR EACH ROW EXECUTE FUNCTION ops.field_job_new();

CREATE FUNCTION ops.field_job_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF OLD.status IN ('done', 'cancelled') THEN
    RAISE EXCEPTION 'job_finished: a finished job does not change; open a new one' USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  IF OLD.status = 'started' AND NEW.status = 'open' THEN
    RAISE EXCEPTION 'job_already_started: a started job cannot go back to open' USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  IF NEW.finished_at > now() + interval '10 minutes' THEN
    RAISE EXCEPTION 'finished_in_future: the work cannot have ended in the future' USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER field_job_change BEFORE UPDATE ON ops.field_job FOR EACH ROW EXECUTE FUNCTION ops.field_job_change();
CREATE TRIGGER field_job_columns BEFORE UPDATE ON ops.field_job FOR EACH ROW EXECUTE FUNCTION
  ops.allow_update_only('title', 'instructions', 'priority', 'due_on', 'assigned_to', 'status', 'finished_at', 'outcome');

-- What happened to a job, in order (insert only).
CREATE TABLE ops.field_job_event (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  organization_id uuid NOT NULL,
  job_id uuid NOT NULL,
  at timestamptz NOT NULL DEFAULT clock_timestamp(),
  action text NOT NULL CHECK (action IN ('created', 'changed', 'started', 'note', 'done', 'cancelled')),
  detail jsonb NOT NULL DEFAULT '{}',
  actor_user_id uuid NULL REFERENCES tenancy.app_user(id),
  FOREIGN KEY (organization_id, job_id) REFERENCES ops.field_job(organization_id, id)
);
CREATE INDEX ON ops.field_job_event (job_id, at);

GRANT SELECT ON ops.field_job, ops.field_job_event TO mdms_app, mdms_readonly;
GRANT INSERT, UPDATE ON ops.field_job TO mdms_app;
GRANT INSERT ON ops.field_job_event TO mdms_app;
SELECT ops.enable_rls('ops.field_job'), ops.enable_rls('ops.field_job_event');
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['ops.field_job', 'ops.field_job_event'] LOOP
    EXECUTE format('CREATE POLICY tenant_read ON %s FOR SELECT USING (organization_id = (SELECT tenancy.current_org()))', t);
    EXECUTE format('CREATE POLICY tenant_insert ON %s FOR INSERT WITH CHECK (organization_id = (SELECT tenancy.current_org()) '
                   'AND tenancy.has_permission(''installation.manage''))', t);
  END LOOP;
END $$;
CREATE POLICY tenant_update ON ops.field_job FOR UPDATE
  USING (organization_id = (SELECT tenancy.current_org()) AND tenancy.has_permission('installation.manage'))
  WITH CHECK (organization_id = (SELECT tenancy.current_org()));
