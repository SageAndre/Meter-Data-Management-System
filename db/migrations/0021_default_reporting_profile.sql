-- OW-Q1 answered (D-69, product owner, 2026-12-22): the default reporting profile is 24 h expected,
-- offline after 72 h. It replaces the provisional default of 0019 (U-OW1) without rewriting history:
-- the provisional profile is kept (renamed, no longer offered), each organization's provisional default
-- assignment is closed now and a new one opens now, so every earlier state stays explainable.

ALTER TABLE catalog.reporting_profile DROP CONSTRAINT reporting_profile_basis_check;
ALTER TABLE catalog.reporting_profile ADD CONSTRAINT reporting_profile_basis_check
  CHECK (basis IN ('provisional_default', 'product_owner_decision', 'configured', 'inferred', 'manufacturer_documented',
                   'experimentally_verified'));
ALTER TABLE client.reporting_profile_assignment DROP CONSTRAINT reporting_profile_assignment_basis_check;
ALTER TABLE client.reporting_profile_assignment ADD CONSTRAINT reporting_profile_assignment_basis_check
  CHECK (basis IN ('provisional_default', 'product_owner_decision', 'configured'));

INSERT INTO catalog.reporting_profile (organization_id, code, name, expected_interval, offline_after, basis, note)
VALUES (NULL, 'daily-24h-72h', 'Daily reporting (24 h expected, offline after 72 h)', interval '24 hours',
        interval '72 hours', 'product_owner_decision',
        'Default confirmed by the product owner on 2026-12-22 (D-69, OW-Q1). Not derived from any manufacturer documentation.');

UPDATE catalog.reporting_profile
   SET name = 'Daily reporting, provisional (superseded by D-69)', active = false,
       note = 'Provisional default pending OW-Q1 (U-OW1); superseded on 2026-12-22 by daily-24h-72h (D-69).'
 WHERE organization_id IS NULL AND code = 'default-24h-72h';

-- Each organization still on the provisional default moves to the confirmed one from now on.
CREATE TEMP TABLE moved ON COMMIT DROP AS
SELECT a.id, a.organization_id
  FROM client.reporting_profile_assignment a
  JOIN catalog.reporting_profile p ON p.id = a.reporting_profile_id
 WHERE a.scope = 'organization' AND a.basis = 'provisional_default' AND p.code = 'default-24h-72h'
   AND p.organization_id IS NULL AND upper(a.valid_during) IS NULL;

UPDATE client.reporting_profile_assignment a
   SET valid_during = tstzrange(lower(a.valid_during), greatest(now(), lower(a.valid_during) + interval '1 microsecond'))
  FROM moved m WHERE a.id = m.id;

INSERT INTO client.reporting_profile_assignment (organization_id, scope, reporting_profile_id, valid_during, basis, reason)
SELECT m.organization_id, 'organization', p.id,
       tstzrange(upper(a.valid_during), NULL), 'product_owner_decision', 'Default confirmed by the product owner (D-69)'
  FROM moved m
  JOIN client.reporting_profile_assignment a ON a.id = m.id
  CROSS JOIN catalog.reporting_profile p
 WHERE p.organization_id IS NULL AND p.code = 'daily-24h-72h';

-- New organizations start on the confirmed default.
CREATE OR REPLACE FUNCTION client.seed_default_reporting_profile() RETURNS trigger
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, client, catalog AS $$
BEGIN
  INSERT INTO client.reporting_profile_assignment (organization_id, scope, reporting_profile_id, valid_during, basis, reason)
  SELECT NEW.id, 'organization', p.id, tstzrange(NEW.created_at, NULL), 'product_owner_decision',
         'Default confirmed by the product owner (D-69)'
    FROM catalog.reporting_profile p WHERE p.organization_id IS NULL AND p.code = 'daily-24h-72h';
  RETURN NEW;
END $$;
