-- Client view stage, step 4 (design v0.1 §6.1 rule 5): exact unit conversion factors for usage
-- calculation. A conversion with no row here is refused, never approximated. Only directions whose
-- factor is an exact decimal are listed (for example L -> US gallon is not, so it is absent).

CREATE TABLE catalog.unit_conversion (
  id uuid PRIMARY KEY DEFAULT uuidv7(),
  organization_id uuid NULL REFERENCES tenancy.organization(id),
  from_unit text NOT NULL,
  to_unit text NOT NULL,
  factor numeric NOT NULL CHECK (factor > 0),        -- exact; may need more than nine places
  source text NOT NULL,
  CHECK (from_unit <> to_unit),
  UNIQUE NULLS NOT DISTINCT (organization_id, from_unit, to_unit)
);
CREATE TRIGGER unit_conversion_immutable BEFORE UPDATE ON catalog.unit_conversion
  FOR EACH ROW EXECUTE FUNCTION ops.allow_update_only();

INSERT INTO catalog.unit_conversion (from_unit, to_unit, factor, source) VALUES
  ('L',  'm3', 0.001, 'SI definition'),
  ('m3', 'L',  1000,  'SI definition'),
  ('kL', 'm3', 1,     'SI definition'),
  ('m3', 'kL', 1,     'SI definition'),
  ('L',  'kL', 0.001, 'SI definition'),
  ('kL', 'L',  1000,  'SI definition'),
  ('ML', 'm3', 1000,  'SI definition'),
  ('m3', 'ML', 0.001, 'SI definition'),
  ('gal_us', 'L', 3.785411784, 'US gallon = 231 cubic inches, exact'),
  ('gal_us', 'm3', 0.003785411784, 'US gallon = 231 cubic inches, exact'),
  ('ft3', 'L', 28.316846592, 'international foot, exact'),
  ('ft3', 'm3', 0.028316846592, 'international foot, exact');

GRANT SELECT ON catalog.unit_conversion TO mdms_app, mdms_readonly, mdms_definer;
GRANT INSERT ON catalog.unit_conversion TO mdms_app;
SELECT ops.enable_rls('catalog.unit_conversion');
CREATE POLICY catalog_read ON catalog.unit_conversion FOR SELECT
  USING (organization_id IS NULL OR organization_id = (SELECT tenancy.current_org()));
CREATE POLICY catalog_write ON catalog.unit_conversion FOR INSERT
  WITH CHECK ((organization_id = (SELECT tenancy.current_org()) AND tenancy.has_permission('catalog.manage'))
              OR (organization_id IS NULL AND tenancy.has_permission('catalog.platform')));
