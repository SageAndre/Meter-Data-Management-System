-- Meter portal: photos and documents about a meter (the meter itself, its installation, a job card). The bytes live
-- in private storage (D-53) under storage_key; the database keeps the hash, so a changed file is detectable.
-- A file is never deleted: taking it off the meter records who did it, when and why.
CREATE TABLE ops.meter_file (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  organization_id uuid NOT NULL REFERENCES tenancy.organization(id),
  meter_id uuid NOT NULL REFERENCES registry.meter(id),
  installation_id uuid NULL,                                    -- where the meter was installed when the file was added
  title text NOT NULL CHECK (length(trim(title)) > 0),
  storage_key text NOT NULL CHECK (length(storage_key) > 0),
  sha256 ops.sha256 NOT NULL,
  size_bytes bigint NOT NULL CHECK (size_bytes > 0),
  media_type text NOT NULL,
  uploaded_by uuid NOT NULL REFERENCES tenancy.app_user(id),
  uploaded_at timestamptz NOT NULL DEFAULT now(),
  removed_at timestamptz NULL,
  removed_by uuid NULL REFERENCES tenancy.app_user(id),
  removal_reason text NULL,
  FOREIGN KEY (organization_id, installation_id) REFERENCES client.meter_installation(organization_id, id),
  CHECK ((removed_at IS NULL) = (removed_by IS NULL)),
  CHECK ((removed_at IS NULL) = (removal_reason IS NULL)),
  CHECK (removal_reason IS NULL OR length(trim(removal_reason)) > 0)
);
CREATE UNIQUE INDEX meter_file_once ON ops.meter_file (organization_id, meter_id, sha256) WHERE removed_at IS NULL;
CREATE TRIGGER meter_file_update BEFORE UPDATE ON ops.meter_file
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only('removed_at', 'removed_by', 'removal_reason');
CREATE TRIGGER meter_file_removed_once BEFORE UPDATE ON ops.meter_file
  FOR EACH ROW EXECUTE FUNCTION ops.set_once('removed_at');

CREATE FUNCTION ops.meter_file_new() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM registry.meter_custody c WHERE c.meter_id = NEW.meter_id
                    AND c.organization_id = NEW.organization_id AND c.valid_during @> now()) THEN
    RAISE EXCEPTION 'meter_not_held: the meter is not in the organization''s custody' USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER meter_file_new BEFORE INSERT ON ops.meter_file FOR EACH ROW EXECUTE FUNCTION ops.meter_file_new();

GRANT SELECT ON ops.meter_file TO mdms_app, mdms_readonly;
GRANT INSERT, UPDATE ON ops.meter_file TO mdms_app;
SELECT ops.enable_rls('ops.meter_file');
CREATE POLICY tenant_read ON ops.meter_file FOR SELECT USING (organization_id = (SELECT tenancy.current_org()));
CREATE POLICY tenant_insert ON ops.meter_file FOR INSERT
  WITH CHECK (organization_id = (SELECT tenancy.current_org()) AND tenancy.has_permission('installation.manage'));
CREATE POLICY tenant_update ON ops.meter_file FOR UPDATE
  USING (organization_id = (SELECT tenancy.current_org()) AND tenancy.has_permission('installation.manage'))
  WITH CHECK (organization_id = (SELECT tenancy.current_org()));
