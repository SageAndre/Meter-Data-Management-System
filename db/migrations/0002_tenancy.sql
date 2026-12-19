-- Tenancy, verified session context and audit. Spec §2.2, §4.1.

CREATE TABLE tenancy.party (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  organization_id uuid NULL,          -- NULL = platform-known party; FK added after organization exists
  party_kind text NOT NULL CHECK (party_kind IN ('company','public_body','person')),
  legal_name text NOT NULL,
  registration_number text NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE tenancy.organization (
  id uuid PRIMARY KEY DEFAULT uuidv7() CHECK (id <> ops.global_sentinel()),
  party_id uuid NOT NULL UNIQUE REFERENCES tenancy.party(id),
  name text NOT NULL,
  status text NOT NULL DEFAULT 'active' CHECK (status IN ('active','suspended','closed')),
  default_time_zone text NOT NULL DEFAULT 'UTC',   -- display and reported dates only (D-35)
  created_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE tenancy.party ADD FOREIGN KEY (organization_id) REFERENCES tenancy.organization(id);

CREATE TABLE tenancy.app_user (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  identity_provider text NOT NULL,
  identity_provider_subject text NULL,       -- bound on first OIDC sign-in
  email text NOT NULL,
  display_name text NOT NULL,
  status text NOT NULL DEFAULT 'invited' CHECK (status IN ('invited','active','disabled')),
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE NULLS DISTINCT (identity_provider, identity_provider_subject)
);

CREATE TABLE tenancy.membership (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  organization_id uuid NOT NULL REFERENCES tenancy.organization(id),
  user_id uuid NOT NULL REFERENCES tenancy.app_user(id),
  status text NOT NULL DEFAULT 'invited' CHECK (status IN ('invited','active','suspended','ended')),
  valid_during ops.period NOT NULL,
  UNIQUE (organization_id, id),
  UNIQUE (organization_id, user_id, valid_during WITHOUT OVERLAPS)
);

CREATE TABLE tenancy.role (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  organization_id uuid NULL REFERENCES tenancy.organization(id),
  code text NOT NULL,
  name text NOT NULL,
  UNIQUE NULLS NOT DISTINCT (organization_id, code)
);

CREATE TABLE tenancy.permission (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  code text NOT NULL UNIQUE
);

CREATE TABLE tenancy.role_permission (
  role_id uuid NOT NULL REFERENCES tenancy.role(id),
  permission_id uuid NOT NULL REFERENCES tenancy.permission(id),
  PRIMARY KEY (role_id, permission_id)
);

CREATE TABLE tenancy.membership_role (
  organization_id uuid NOT NULL,
  membership_id uuid NOT NULL,
  role_id uuid NOT NULL REFERENCES tenancy.role(id),
  PRIMARY KEY (membership_id, role_id),
  FOREIGN KEY (organization_id, membership_id) REFERENCES tenancy.membership(organization_id, id)
);

-- Verified sessions (C-02). Only the hash of the token is stored.
CREATE TABLE tenancy.db_session (
  token_hash ops.sha256 PRIMARY KEY,
  user_id uuid NOT NULL REFERENCES tenancy.app_user(id),
  organization_id uuid NOT NULL,
  membership_id uuid NOT NULL,
  purpose text NOT NULL DEFAULT 'own' CHECK (purpose IN ('own')),
  issued_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz NOT NULL,
  revoked_at timestamptz NULL,
  revoked_reason text NULL,
  CHECK (expires_at > issued_at),
  CHECK (expires_at <= issued_at + interval '24 hours'),
  FOREIGN KEY (organization_id, membership_id) REFERENCES tenancy.membership(organization_id, id)
);
CREATE INDEX db_session_user_open ON tenancy.db_session (user_id) WHERE revoked_at IS NULL;
CREATE TRIGGER db_session_immutable BEFORE UPDATE ON tenancy.db_session
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only('revoked_at', 'revoked_reason');
CREATE TRIGGER db_session_revoke_once BEFORE UPDATE ON tenancy.db_session
  FOR EACH ROW EXECUTE FUNCTION ops.set_once('revoked_at');

-- Audit log, partitioned by recorded_at (R-01).
CREATE TABLE audit.audit_log (
  id uuid NOT NULL DEFAULT uuidv7(),
  recorded_at timestamptz NOT NULL DEFAULT now(),
  occurred_at timestamptz NOT NULL DEFAULT now(),
  organization_id uuid NULL,
  actor_user_id uuid NULL,
  actor_kind text NOT NULL CHECK (actor_kind IN ('user','system','integration')),
  action text NOT NULL,
  entity_schema text NULL,
  entity_table text NULL,
  entity_id uuid NULL,
  before jsonb NULL,
  after jsonb NULL,
  reason text NULL,
  request_id text NULL,
  PRIMARY KEY (id, recorded_at)
) PARTITION BY RANGE (recorded_at);
CREATE TABLE audit.audit_log_default PARTITION OF audit.audit_log DEFAULT;

-- Platform-level alerts for support (S-01). Not tenant data; no tenant can read it.
CREATE TABLE audit.support_alert (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  raised_at timestamptz NOT NULL DEFAULT now(),
  alert_type text NOT NULL,
  detail jsonb NOT NULL,
  acknowledged_at timestamptz NULL
);

-- ---------------------------------------------------------------------------
-- Verified tenant context functions (§2.2). All SECURITY DEFINER, fixed search_path.
-- ---------------------------------------------------------------------------

CREATE FUNCTION tenancy.open_session(p_user_id uuid, p_organization_id uuid, p_lifetime interval DEFAULT interval '8 hours')
  RETURNS text
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, tenancy AS $$
DECLARE
  v_membership uuid;
  v_token text;
BEGIN
  SELECT m.id INTO v_membership
    FROM tenancy.membership m JOIN tenancy.app_user u ON u.id = m.user_id
   WHERE m.user_id = p_user_id AND m.organization_id = p_organization_id
     AND m.status = 'active' AND m.valid_during @> now() AND u.status = 'active';
  IF v_membership IS NULL THEN
    RAISE EXCEPTION 'no_active_membership' USING ERRCODE = 'insufficient_privilege';
  END IF;
  -- 2 x 122 random bits from the server's cryptographic generator.
  v_token := encode(uuid_send(gen_random_uuid()) || uuid_send(gen_random_uuid()), 'hex');
  INSERT INTO tenancy.db_session (token_hash, user_id, organization_id, membership_id, expires_at)
  VALUES (sha256(convert_to(v_token, 'UTF8')), p_user_id, p_organization_id, v_membership,
          now() + least(p_lifetime, interval '24 hours'));
  RETURN v_token;   -- returned once; never stored
END $$;

-- Resolves the verified session for the current transaction. Fails closed (returns no row).
CREATE FUNCTION tenancy.verified_session()
  RETURNS TABLE (organization_id uuid, user_id uuid, membership_id uuid)
  LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, tenancy AS $$
DECLARE v_token text;
BEGIN
  v_token := current_setting('app.session_token', true);
  IF v_token IS NULL OR v_token = '' THEN
    RETURN;
  END IF;
  RETURN QUERY
    SELECT s.organization_id, s.user_id, s.membership_id
      FROM tenancy.db_session s
      JOIN tenancy.membership m ON m.id = s.membership_id
      JOIN tenancy.app_user u ON u.id = s.user_id
     WHERE s.token_hash = sha256(convert_to(v_token, 'UTF8'))
       AND s.revoked_at IS NULL AND s.expires_at > now()
       AND m.status = 'active' AND m.valid_during @> now()
       AND u.status = 'active';
EXCEPTION WHEN OTHERS THEN
  RETURN;   -- fail closed
END $$;

CREATE FUNCTION tenancy.current_org() RETURNS uuid
  LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, tenancy
  RETURN (SELECT organization_id FROM tenancy.verified_session());

CREATE FUNCTION tenancy.current_user_id() RETURNS uuid
  LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, tenancy
  RETURN (SELECT user_id FROM tenancy.verified_session());

CREATE FUNCTION tenancy.has_permission(p_code text) RETURNS boolean
  LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, tenancy
  RETURN EXISTS (
    SELECT 1
      FROM tenancy.verified_session() s
      JOIN tenancy.membership_role mr ON mr.membership_id = s.membership_id
      JOIN tenancy.role_permission rp ON rp.role_id = mr.role_id
      JOIN tenancy.permission p ON p.id = rp.permission_id
     WHERE p.code = p_code);

CREATE FUNCTION tenancy.revoke_sessions(p_user_id uuid, p_reason text)
  RETURNS integer
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, tenancy AS $$
DECLARE n integer;
BEGIN
  -- mdms_app may revoke only its own sessions; mdms_auth may revoke any.
  IF NOT pg_has_role(session_user, 'mdms_auth', 'MEMBER')
     AND p_user_id IS DISTINCT FROM tenancy.current_user_id() THEN
    RAISE EXCEPTION 'not_allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  UPDATE tenancy.db_session SET revoked_at = now(), revoked_reason = p_reason
   WHERE user_id = p_user_id AND revoked_at IS NULL;
  GET DIAGNOSTICS n = ROW_COUNT;
  RETURN n;
END $$;

-- Ending a membership or disabling a user revokes sessions in the same transaction (C-02).
CREATE FUNCTION tenancy.revoke_on_membership_change() RETURNS trigger
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, tenancy AS $$
BEGIN
  IF NEW.status <> 'active' OR NOT (NEW.valid_during @> now()) THEN
    UPDATE tenancy.db_session SET revoked_at = now(), revoked_reason = 'membership_' || NEW.status
     WHERE membership_id = NEW.id AND revoked_at IS NULL;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER membership_revoke AFTER UPDATE ON tenancy.membership
  FOR EACH ROW EXECUTE FUNCTION tenancy.revoke_on_membership_change();

CREATE FUNCTION tenancy.revoke_on_user_disable() RETURNS trigger
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, tenancy AS $$
BEGIN
  IF NEW.status = 'disabled' THEN
    UPDATE tenancy.db_session SET revoked_at = now(), revoked_reason = 'user_disabled'
     WHERE user_id = NEW.id AND revoked_at IS NULL;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER app_user_revoke AFTER UPDATE ON tenancy.app_user
  FOR EACH ROW EXECUTE FUNCTION tenancy.revoke_on_user_disable();

-- Audit helper used by definer functions.
CREATE FUNCTION audit.write(p_action text, p_schema text, p_table text, p_entity uuid,
                            p_after jsonb, p_reason text DEFAULT NULL, p_org uuid DEFAULT NULL)
  RETURNS void
  LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, audit, tenancy AS $$
  INSERT INTO audit.audit_log (organization_id, actor_user_id, actor_kind, action, entity_schema, entity_table, entity_id, after, reason)
  VALUES (coalesce(p_org, tenancy.current_org()), tenancy.current_user_id(),
          CASE WHEN tenancy.current_user_id() IS NULL THEN 'system' ELSE 'user' END,
          p_action, p_schema, p_table, p_entity, p_after, p_reason);
$$;

-- User administration (OR-01, D-39: staff users only).
CREATE FUNCTION tenancy.invite_user(p_email text, p_display_name text, p_identity_provider text, p_role_codes text[])
  RETURNS uuid
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, tenancy AS $$
DECLARE v_org uuid := tenancy.current_org(); v_user uuid; v_membership uuid; v_code text; v_role uuid;
BEGIN
  IF v_org IS NULL OR NOT tenancy.has_permission('user.manage') THEN
    RAISE EXCEPTION 'not_allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  INSERT INTO tenancy.app_user (identity_provider, email, display_name, status)
  VALUES (p_identity_provider, p_email, p_display_name, 'invited') RETURNING id INTO v_user;
  INSERT INTO tenancy.membership (organization_id, user_id, status, valid_during)
  VALUES (v_org, v_user, 'invited', tstzrange(now(), NULL)) RETURNING id INTO v_membership;
  FOREACH v_code IN ARRAY coalesce(p_role_codes, '{}') LOOP
    SELECT id INTO v_role FROM tenancy.role
     WHERE code = v_code AND (organization_id IS NULL OR organization_id = v_org)
     ORDER BY organization_id NULLS LAST LIMIT 1;
    IF v_role IS NULL THEN
      RAISE EXCEPTION 'unknown_role %', v_code;
    END IF;
    INSERT INTO tenancy.membership_role (organization_id, membership_id, role_id) VALUES (v_org, v_membership, v_role);
  END LOOP;
  PERFORM audit.write('user.invite', 'tenancy', 'app_user', v_user, jsonb_build_object('email', p_email, 'roles', p_role_codes));
  RETURN v_user;
END $$;

INSERT INTO tenancy.permission (code) VALUES
  ('user.manage'), ('meter.register'), ('device.link'), ('decoder.author'), ('decoder.approve'),
  ('decoder.assign'), ('catalog.manage'), ('catalog.platform'), ('integration.manage'), ('import.run');
