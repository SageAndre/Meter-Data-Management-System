-- Sign-in, per-organization identity providers and user administration (API plan step A2, UI-P2, D-51).
--
-- 1. Identity resolution for the sign-in service (mdms_auth): an OIDC identity (provider, subject) maps
--    to an app_user. An invited user is bound to their subject on first sign-in, by email, only when the
--    API has verified that the identity provider vouches for that email. No self-registration.
-- 2. User administration through definer functions that check user.manage. Runtime roles lose direct
--    write access to memberships, membership roles, roles and role permissions: before this migration a
--    signed-in user could grant themselves roles (and role_permission had no row-level security at all).

-- One user per provider and email, so binding by email is never ambiguous.
CREATE UNIQUE INDEX app_user_provider_email ON tenancy.app_user (identity_provider, lower(email));

-- ---------------------------------------------------------------------------
-- Identity providers an organization trusts (A2-P5). Each customer connects its own provider, typically
-- its Microsoft Entra tenant (provider key 'entra:<tenant id>'). An organization admits only identities
-- from providers it registered: no session can be opened there with any other identity.
-- ---------------------------------------------------------------------------
CREATE TABLE tenancy.organization_identity_provider (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  organization_id uuid NOT NULL REFERENCES tenancy.organization(id),
  provider_key text NOT NULL CHECK (provider_key ~ '^[a-z][a-z0-9_-]{1,31}(:[A-Za-z0-9._-]{1,128})?$'),
  protocol text NOT NULL CHECK (protocol IN ('entra','oidc')),
  issuer text NOT NULL,
  display_name text NOT NULL,
  status text NOT NULL DEFAULT 'active' CHECK (status IN ('active','disabled')),
  created_at timestamptz NOT NULL DEFAULT now(),
  created_by uuid NULL REFERENCES tenancy.app_user(id),
  UNIQUE (organization_id, provider_key),
  CHECK (protocol <> 'entra' OR provider_key ~ '^entra:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')
);
CREATE INDEX organization_identity_provider_key ON tenancy.organization_identity_provider (provider_key) WHERE status = 'active';
CREATE TRIGGER organization_identity_provider_immutable BEFORE UPDATE ON tenancy.organization_identity_provider
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only('status', 'display_name');

CREATE FUNCTION tenancy.org_trusts_provider(p_org uuid, p_provider text) RETURNS boolean
  LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, tenancy
  RETURN EXISTS (SELECT 1 FROM tenancy.organization_identity_provider
                  WHERE organization_id = p_org AND provider_key = p_provider AND status = 'active');

-- Disabling a provider ends the sessions it opened in that organization.
CREATE FUNCTION tenancy.revoke_on_provider_disable() RETURNS trigger
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, tenancy AS $$
BEGIN
  IF NEW.status = 'disabled' AND OLD.status = 'active' THEN
    UPDATE tenancy.db_session s SET revoked_at = now(), revoked_reason = 'identity_provider_disabled'
      FROM tenancy.app_user u
     WHERE s.user_id = u.id AND u.identity_provider = NEW.provider_key
       AND s.organization_id = NEW.organization_id AND s.revoked_at IS NULL;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER organization_identity_provider_revoke AFTER UPDATE ON tenancy.organization_identity_provider
  FOR EACH ROW EXECUTE FUNCTION tenancy.revoke_on_provider_disable();

-- An organization admin (organization.manage) connects or disables providers for their own organization.
-- A new customer's first provider is registered at onboarding by the operator (SQL as owner), because
-- nobody can sign in to the organization before it trusts a provider.
CREATE FUNCTION tenancy.add_identity_provider(p_protocol text, p_tenant_or_key text, p_issuer text, p_display_name text)
  RETURNS uuid
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, tenancy AS $$
DECLARE v_org uuid := tenancy.current_org(); v_key text; v_issuer text; v_id uuid;
BEGIN
  IF v_org IS NULL OR NOT tenancy.has_permission('organization.manage') THEN
    RAISE EXCEPTION 'not_allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF p_protocol = 'entra' THEN
    IF lower(coalesce(p_tenant_or_key, '')) !~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$' THEN
      RAISE EXCEPTION 'invalid_tenant_id: an Entra tenant id is a GUID' USING ERRCODE = 'check_violation';
    END IF;
    v_key := 'entra:' || lower(p_tenant_or_key);
    v_issuer := 'https://login.microsoftonline.com/' || lower(p_tenant_or_key) || '/v2.0';
  ELSE
    IF p_issuer IS NULL OR p_issuer !~ '^https://' THEN
      RAISE EXCEPTION 'invalid_issuer: an https issuer is required' USING ERRCODE = 'check_violation';
    END IF;
    v_key := p_tenant_or_key;
    v_issuer := p_issuer;
  END IF;
  INSERT INTO tenancy.organization_identity_provider (organization_id, provider_key, protocol, issuer, display_name, created_by)
  VALUES (v_org, v_key, p_protocol, v_issuer, p_display_name, tenancy.current_user_id()) RETURNING id INTO v_id;
  PERFORM audit.write('identity_provider.add', 'tenancy', 'organization_identity_provider', v_id,
                      jsonb_build_object('provider_key', v_key, 'protocol', p_protocol, 'issuer', v_issuer));
  RETURN v_id;
END $$;

CREATE FUNCTION tenancy.disable_identity_provider(p_id uuid, p_reason text)
  RETURNS void
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, tenancy AS $$
DECLARE v_key text;
BEGIN
  IF tenancy.current_org() IS NULL OR NOT tenancy.has_permission('organization.manage') THEN
    RAISE EXCEPTION 'not_allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  SELECT provider_key INTO v_key FROM tenancy.organization_identity_provider
   WHERE id = p_id AND organization_id = tenancy.current_org() AND status = 'active';
  IF v_key IS NULL THEN
    RAISE EXCEPTION 'not_found' USING ERRCODE = 'no_data_found';
  END IF;
  -- Nobody can cut off the provider they are signed in with.
  IF v_key = (SELECT identity_provider FROM tenancy.app_user WHERE id = tenancy.current_user_id()) THEN
    RAISE EXCEPTION 'cannot_disable_own_provider' USING ERRCODE = 'check_violation';
  END IF;
  UPDATE tenancy.organization_identity_provider SET status = 'disabled' WHERE id = p_id;
  PERFORM audit.write('identity_provider.disable', 'tenancy', 'organization_identity_provider', p_id,
                      jsonb_build_object('provider_key', v_key), p_reason);
END $$;

-- open_session also requires that the organization trusts the user's identity provider.
CREATE OR REPLACE FUNCTION tenancy.open_session(p_user_id uuid, p_organization_id uuid, p_lifetime interval DEFAULT interval '8 hours')
  RETURNS text
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, tenancy AS $$
DECLARE
  v_membership uuid;
  v_token text;
BEGIN
  SELECT m.id INTO v_membership
    FROM tenancy.membership m JOIN tenancy.app_user u ON u.id = m.user_id
   WHERE m.user_id = p_user_id AND m.organization_id = p_organization_id
     AND m.status = 'active' AND m.valid_during @> now() AND u.status = 'active'
     AND tenancy.org_trusts_provider(p_organization_id, u.identity_provider);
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

-- ---------------------------------------------------------------------------
-- Inviting reuses the person's existing identity, so one person can belong to several organizations.
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION tenancy.invite_user(p_email text, p_display_name text, p_identity_provider text, p_role_codes text[])
  RETURNS uuid
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, tenancy AS $$
DECLARE v_org uuid := tenancy.current_org(); v_user uuid; v_status text; v_membership uuid; v_code text; v_role uuid;
BEGIN
  IF v_org IS NULL OR NOT tenancy.has_permission('user.manage') THEN
    RAISE EXCEPTION 'not_allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF NOT tenancy.org_trusts_provider(v_org, p_identity_provider) THEN
    RAISE EXCEPTION 'provider_not_registered: connect this identity provider to the organization first'
      USING ERRCODE = 'check_violation';
  END IF;
  IF p_email IS NULL OR p_email !~ '^[^@\s]+@[^@\s]+$' THEN
    RAISE EXCEPTION 'invalid_email' USING ERRCODE = 'check_violation';
  END IF;
  SELECT id, status INTO v_user, v_status FROM tenancy.app_user
   WHERE identity_provider = p_identity_provider AND lower(email) = lower(p_email)
   FOR UPDATE;
  IF v_status = 'disabled' THEN
    RAISE EXCEPTION 'user_disabled' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF v_user IS NULL THEN
    INSERT INTO tenancy.app_user (identity_provider, email, display_name, status)
    VALUES (p_identity_provider, p_email, p_display_name, 'invited') RETURNING id INTO v_user;
  END IF;
  IF EXISTS (SELECT 1 FROM tenancy.membership WHERE organization_id = v_org AND user_id = v_user
                AND status IN ('invited','active') AND (upper(valid_during) IS NULL OR upper(valid_during) > now())) THEN
    RAISE EXCEPTION 'already_member' USING ERRCODE = 'unique_violation';
  END IF;
  INSERT INTO tenancy.membership (organization_id, user_id, status, valid_during)
  VALUES (v_org, v_user, 'invited', tstzrange(now(), NULL)) RETURNING id INTO v_membership;
  FOREACH v_code IN ARRAY coalesce(p_role_codes, '{}') LOOP
    SELECT id INTO v_role FROM tenancy.role
     WHERE code = v_code AND (organization_id IS NULL OR organization_id = v_org)
     ORDER BY organization_id NULLS LAST LIMIT 1;
    IF v_role IS NULL THEN
      RAISE EXCEPTION 'unknown_role: %', v_code USING ERRCODE = 'check_violation';
    END IF;
    INSERT INTO tenancy.membership_role (organization_id, membership_id, role_id) VALUES (v_org, v_membership, v_role);
  END LOOP;
  PERFORM audit.write('user.invite', 'tenancy', 'app_user', v_user, jsonb_build_object('email', p_email, 'roles', p_role_codes));
  RETURN v_user;
END $$;

-- ---------------------------------------------------------------------------
-- Identity resolution for sign-in (mdms_auth only).
--   p_email is passed only when the API verified that the provider vouches for it; NULL never binds.
--   Unknown identity: not_invited. Disabled user: user_disabled. Invited memberships become active.
-- ---------------------------------------------------------------------------
CREATE FUNCTION tenancy.resolve_identity(p_provider text, p_subject text, p_email text DEFAULT NULL)
  RETURNS uuid
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, tenancy AS $$
DECLARE v_user uuid; v_status text; v_bound_subject text;
BEGIN
  IF p_provider IS NULL OR p_subject IS NULL OR p_subject = '' THEN
    RAISE EXCEPTION 'not_invited' USING ERRCODE = 'insufficient_privilege';
  END IF;
  -- Identities from a provider no organization trusts (e.g. an unconnected Entra tenant) stop here.
  IF NOT EXISTS (SELECT 1 FROM tenancy.organization_identity_provider WHERE provider_key = p_provider AND status = 'active') THEN
    RAISE EXCEPTION 'provider_not_registered' USING ERRCODE = 'insufficient_privilege';
  END IF;
  SELECT id, status INTO v_user, v_status FROM tenancy.app_user
   WHERE identity_provider = p_provider AND identity_provider_subject = p_subject FOR UPDATE;
  IF v_user IS NULL AND p_email IS NOT NULL THEN
    SELECT id, status, identity_provider_subject INTO v_user, v_status, v_bound_subject FROM tenancy.app_user
     WHERE identity_provider = p_provider AND lower(email) = lower(p_email) FOR UPDATE;
    IF v_user IS NOT NULL AND (v_bound_subject IS NOT NULL OR v_status <> 'invited') THEN
      -- The email belongs to a user already bound to another subject: never rebind silently.
      PERFORM audit.write('user.identity_conflict', 'tenancy', 'app_user', v_user,
                          jsonb_build_object('provider', p_provider), NULL, NULL);
      RAISE EXCEPTION 'identity_conflict' USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF v_user IS NOT NULL THEN
      UPDATE tenancy.app_user SET identity_provider_subject = p_subject, status = 'active' WHERE id = v_user;
      v_status := 'active';
      PERFORM audit.write('user.bind_identity', 'tenancy', 'app_user', v_user,
                          jsonb_build_object('provider', p_provider), NULL, NULL);
    END IF;
  END IF;
  IF v_user IS NULL THEN
    RAISE EXCEPTION 'not_invited' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF v_status <> 'active' THEN
    RAISE EXCEPTION 'user_disabled' USING ERRCODE = 'insufficient_privilege';
  END IF;
  UPDATE tenancy.membership SET status = 'active'
   WHERE user_id = v_user AND status = 'invited' AND valid_during @> now();
  RETURN v_user;
END $$;

-- The organizations a user may open a session in now (mdms_auth only).
CREATE FUNCTION tenancy.user_organizations(p_user uuid)
  RETURNS TABLE (organization_id uuid, name text)
  LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, tenancy AS $$
  SELECT o.id, o.name
    FROM tenancy.membership m
    JOIN tenancy.organization o ON o.id = m.organization_id
    JOIN tenancy.app_user u ON u.id = m.user_id
   WHERE m.user_id = p_user AND m.status = 'active' AND m.valid_during @> now()
     AND o.status = 'active' AND u.status = 'active'
     AND tenancy.org_trusts_provider(o.id, u.identity_provider)
   ORDER BY o.name, o.id;
$$;

-- Ends only the caller's current session (switching organization). Sign-out ends all (revoke_sessions).
CREATE FUNCTION tenancy.end_current_session(p_reason text)
  RETURNS boolean
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, tenancy AS $$
DECLARE v_token text := current_setting('app.session_token', true); n integer;
BEGIN
  IF v_token IS NULL OR v_token = '' THEN
    RETURN false;
  END IF;
  UPDATE tenancy.db_session SET revoked_at = now(), revoked_reason = p_reason
   WHERE token_hash = sha256(convert_to(v_token, 'UTF8')) AND revoked_at IS NULL;
  GET DIAGNOSTICS n = ROW_COUNT;
  RETURN n = 1;
END $$;

-- ---------------------------------------------------------------------------
-- User administration (user.manage). Role changes take effect on the next query: has_permission is
-- evaluated live from the session's membership.
-- ---------------------------------------------------------------------------
CREATE FUNCTION tenancy.current_membership_of(p_user uuid)
  RETURNS uuid
  LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, tenancy AS $$
  SELECT id FROM tenancy.membership
   WHERE organization_id = tenancy.current_org() AND user_id = p_user
     AND status IN ('invited','active') AND valid_during @> now();
$$;

CREATE FUNCTION tenancy.set_member_roles(p_user uuid, p_role_codes text[])
  RETURNS void
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, tenancy AS $$
DECLARE v_org uuid := tenancy.current_org(); v_membership uuid; v_roles uuid[]; v_code text; v_role uuid; v_before jsonb;
BEGIN
  IF v_org IS NULL OR NOT tenancy.has_permission('user.manage') THEN
    RAISE EXCEPTION 'not_allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  v_membership := tenancy.current_membership_of(p_user);
  IF v_membership IS NULL THEN
    RAISE EXCEPTION 'not_a_member' USING ERRCODE = 'no_data_found';
  END IF;
  v_roles := '{}';
  FOREACH v_code IN ARRAY coalesce(p_role_codes, '{}') LOOP
    SELECT id INTO v_role FROM tenancy.role
     WHERE code = v_code AND (organization_id IS NULL OR organization_id = v_org)
     ORDER BY organization_id NULLS LAST LIMIT 1;
    IF v_role IS NULL THEN
      RAISE EXCEPTION 'unknown_role: %', v_code USING ERRCODE = 'check_violation';
    END IF;
    v_roles := v_roles || v_role;
  END LOOP;
  -- Nobody can lock themselves out of user administration.
  IF p_user = tenancy.current_user_id() AND NOT EXISTS (
       SELECT 1 FROM tenancy.role_permission rp JOIN tenancy.permission p ON p.id = rp.permission_id
        WHERE rp.role_id = ANY (v_roles) AND p.code = 'user.manage') THEN
    RAISE EXCEPTION 'cannot_remove_own_user_manage' USING ERRCODE = 'check_violation';
  END IF;
  SELECT coalesce(jsonb_agg(r.code ORDER BY r.code), '[]') INTO v_before
    FROM tenancy.membership_role mr JOIN tenancy.role r ON r.id = mr.role_id WHERE mr.membership_id = v_membership;
  DELETE FROM tenancy.membership_role WHERE membership_id = v_membership AND NOT (role_id = ANY (v_roles));
  INSERT INTO tenancy.membership_role (organization_id, membership_id, role_id)
  SELECT v_org, v_membership, unnest(v_roles) ON CONFLICT DO NOTHING;
  PERFORM audit.write('user.set_roles', 'tenancy', 'membership', v_membership,
                      jsonb_build_object('user', p_user, 'before', v_before, 'after', to_jsonb(p_role_codes)));
END $$;

CREATE FUNCTION tenancy.end_membership(p_user uuid, p_reason text)
  RETURNS void
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, tenancy AS $$
DECLARE v_membership uuid;
BEGIN
  IF tenancy.current_org() IS NULL OR NOT tenancy.has_permission('user.manage') THEN
    RAISE EXCEPTION 'not_allowed' USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF p_user = tenancy.current_user_id() THEN
    RAISE EXCEPTION 'cannot_end_own_membership' USING ERRCODE = 'check_violation';
  END IF;
  IF p_reason IS NULL OR btrim(p_reason) = '' THEN
    RAISE EXCEPTION 'reason_required' USING ERRCODE = 'check_violation';
  END IF;
  v_membership := tenancy.current_membership_of(p_user);
  IF v_membership IS NULL THEN
    RAISE EXCEPTION 'not_a_member' USING ERRCODE = 'no_data_found';
  END IF;
  -- The membership trigger revokes this membership's sessions in the same transaction.
  UPDATE tenancy.membership SET status = 'ended', valid_during = tstzrange(lower(valid_during), now())
   WHERE id = v_membership;
  PERFORM audit.write('user.end_membership', 'tenancy', 'membership', v_membership,
                      jsonb_build_object('user', p_user), p_reason);
END $$;

-- ---------------------------------------------------------------------------
-- Ownership and grants.
-- ---------------------------------------------------------------------------
DO $$
DECLARE f text;
BEGIN
  FOREACH f IN ARRAY ARRAY['tenancy.resolve_identity(text,text,text)', 'tenancy.user_organizations(uuid)',
                           'tenancy.end_current_session(text)', 'tenancy.current_membership_of(uuid)',
                           'tenancy.set_member_roles(uuid,text[])', 'tenancy.end_membership(uuid,text)',
                           'tenancy.org_trusts_provider(uuid,text)', 'tenancy.revoke_on_provider_disable()',
                           'tenancy.add_identity_provider(text,text,text,text)',
                           'tenancy.disable_identity_provider(uuid,text)'] LOOP
    EXECUTE format('ALTER FUNCTION %s OWNER TO mdms_definer', f);
    EXECUTE format('REVOKE ALL ON FUNCTION %s FROM PUBLIC', f);
  END LOOP;
END $$;
GRANT DELETE ON tenancy.membership_role TO mdms_definer;
GRANT EXECUTE ON FUNCTION tenancy.resolve_identity(text, text, text), tenancy.user_organizations(uuid) TO mdms_auth;
GRANT EXECUTE ON FUNCTION tenancy.end_current_session(text) TO mdms_app;
GRANT EXECUTE ON FUNCTION tenancy.set_member_roles(uuid, text[]), tenancy.end_membership(uuid, text) TO mdms_app;
GRANT EXECUTE ON FUNCTION tenancy.add_identity_provider(text, text, text, text),
                          tenancy.disable_identity_provider(uuid, text) TO mdms_app;
GRANT EXECUTE ON FUNCTION tenancy.org_trusts_provider(uuid, text) TO mdms_app, mdms_auth;
GRANT ALL ON tenancy.organization_identity_provider TO mdms_definer;
REVOKE DELETE, TRUNCATE ON tenancy.organization_identity_provider FROM mdms_definer;
GRANT SELECT ON tenancy.organization_identity_provider TO mdms_app, mdms_readonly;
SELECT ops.enable_rls('tenancy.organization_identity_provider');
CREATE POLICY own_providers ON tenancy.organization_identity_provider
  USING (organization_id = (SELECT tenancy.current_org())) WITH CHECK (false);

-- Writes to memberships and roles only through the functions above.
REVOKE INSERT, UPDATE, DELETE ON tenancy.membership, tenancy.membership_role, tenancy.role, tenancy.role_permission
  FROM mdms_app;
