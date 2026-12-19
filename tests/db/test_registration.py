"""Registration invariants (S-01), identity scope (S-02 r2), numeric rule (R-02 r2), immutability."""

import psycopg
import pytest

from .conftest import as_app


def register(world, tenant, serial, identities="[]", number=None):
    with as_app(world, tenant.tokens["admin"]) as c:
        return c.execute(
            "SELECT registry.register_meter(%s, %s, %s, now(), 'manual', NULL, NULL, NULL, %s::jsonb) AS r",
            (world.platform["meter_model"], serial, number or f"N-{serial}", identities),
        ).fetchone()["r"]


def test_register_creates_meter_registers_custody_device_link(world):
    r = register(world, world.a, " 00ab 123 ", '[{"namespace": "lorawan_dev_eui", "value": "aa-00-00-00-00-00-01-01"}]')
    assert r["outcome"] == "registered"
    with as_app(world, world.a.tokens["admin"]) as c:
        m = c.execute("SELECT * FROM registry.meter WHERE id = %s", (r["meter_id"],)).fetchone()
        assert m["manufacturer_serial_normalized"] == "00AB123"     # trimmed, spaces removed, upper, zeros kept
        assert c.execute("SELECT count(*) AS n FROM registry.meter_register WHERE meter_id = %s", (r["meter_id"],)).fetchone()["n"] == 1
        assert c.execute("SELECT count(*) AS n FROM registry.meter_communication_link WHERE meter_id = %s", (r["meter_id"],)).fetchone()["n"] == 1
        ident = c.execute("SELECT identity_value, scope_key FROM registry.device_identity WHERE communication_device_id = %s",
                          (r["device_id"],)).fetchone()
        assert ident["identity_value"] == "AA00000000000101"
        assert str(ident["scope_key"]) == "00000000-0000-0000-0000-000000000000"


def test_duplicate_own_returns_existing(world):
    first = register(world, world.a, "DUP-OWN-1")
    again = register(world, world.a, "dup-own-1")
    assert again == {"outcome": "duplicate_own", "meter_id": first["meter_id"],
                     "message": "This meter is already registered by your organization."}


def test_duplicate_elsewhere_reveals_nothing(world, admin):
    first = register(world, world.a, "DUP-X-1")
    other = register(world, world.b, "DUP-X-1")
    assert other["outcome"] == "refused"
    assert other["meter_id"] is None
    assert "DUP" not in other["message"] and str(first["meter_id"]) not in str(other)
    # audit entry (caller's tenant) and support alert persist although the registration was refused
    assert admin.execute("SELECT count(*) AS n FROM audit.audit_log WHERE organization_id = %s AND action = 'meter.register.refused'",
                         (world.b.org_id,)).fetchone()["n"] >= 1
    assert admin.execute("SELECT count(*) AS n FROM audit.support_alert WHERE alert_type = 'duplicate_registration_attempt'"
                         ).fetchone()["n"] >= 1


def test_global_deveui_unique_across_tenants(world):
    register(world, world.a, "EUI-1", '[{"namespace": "lorawan_dev_eui", "value": "CC00000000000001"}]')
    with pytest.raises(psycopg.errors.ExclusionViolation):
        register(world, world.b, "EUI-2", '[{"namespace": "lorawan_dev_eui", "value": "cc00000000000001"}]')


def test_manufacturer_scoped_identity(world, admin):
    register(world, world.a, "VREF-1", '[{"namespace": "vendor_device_ref", "value": "V-77"}]')
    with pytest.raises(psycopg.errors.ExclusionViolation):
        register(world, world.a, "VREF-2", '[{"namespace": "vendor_device_ref", "value": "V-77"}]')


def test_identity_scope_must_match_namespace(world, admin):
    dev = admin.execute("SELECT id FROM registry.communication_device LIMIT 1").fetchone()["id"]
    ns = admin.execute("SELECT id FROM catalog.identity_namespace WHERE code = 'lorawan_dev_eui'").fetchone()["id"]
    with pytest.raises(psycopg.errors.CheckViolation):
        # global namespace with an organization scope
        admin.execute("INSERT INTO registry.device_identity (communication_device_id, namespace_id, uniqueness_scope, global_scope, "
                      "scope_organization_id, identity_value, valid_during) VALUES (%s,%s,'global',false,%s,'X',tstzrange(now(),NULL))",
                      (dev, ns, world.a.org_id))
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        # scope copied wrongly from the namespace
        admin.execute("INSERT INTO registry.device_identity (communication_device_id, namespace_id, uniqueness_scope, global_scope, "
                      "scope_organization_id, identity_value, valid_during) VALUES (%s,%s,'organization',false,%s,'X',tstzrange(now(),NULL))",
                      (dev, ns, world.a.org_id))


def test_sentinel_forbidden_as_entity_id(admin):
    with pytest.raises(psycopg.errors.CheckViolation):
        admin.execute("INSERT INTO ingest.integration (id, organization_id, integration_type, name) "
                      "SELECT '00000000-0000-0000-0000-000000000000', id, 'manual', 'bad' FROM tenancy.organization LIMIT 1")


def test_registration_requires_permission(world, admin):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with as_app(world, world.a.tokens["approver"]) as c:
            c.execute("SELECT registry.register_meter(%s, 'NOPE-1', 'N')", (world.platform["meter_model"],))


def test_app_cannot_write_registry_directly(world):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with as_app(world, world.a.tokens["admin"]) as c:
            c.execute("INSERT INTO registry.meter (model_id, manufacturer_serial_as_printed, manufacturer_serial_normalized, "
                      "registered_via, registered_by_organization_id) VALUES (%s,'x','X','manual',%s)",
                      (world.platform["meter_model"], world.a.org_id))


def test_meter_row_immutable(admin):
    with pytest.raises(psycopg.errors.IntegrityConstraintViolation):
        admin.execute("UPDATE registry.meter SET manufacturer_serial_as_printed = 'changed' "
                      "WHERE id = (SELECT id FROM registry.meter LIMIT 1)")


def test_custody_period_closes_once(world, admin):
    r = register(world, world.a, "CLOSE-1")
    admin.execute("UPDATE registry.meter_custody SET valid_during = tstzrange(lower(valid_during), now() + interval '1 day') "
                  "WHERE meter_id = %s", (r["meter_id"],))
    with pytest.raises(psycopg.errors.IntegrityConstraintViolation):
        admin.execute("UPDATE registry.meter_custody SET valid_during = tstzrange(lower(valid_during), now() + interval '2 days') "
                      "WHERE meter_id = %s", (r["meter_id"],))


@pytest.mark.parametrize("value,ok", [
    ("1.123456789000", True),
    ("123456789012345678.5", True),
    ("1.0123456789", False),            # 10 decimals: rejected, never rounded
    ("10000000000000000000", False),    # 20 integer digits
])
def test_exact_decimal_rejects_not_rounds(admin, value, ok):
    if ok:
        got = admin.execute("SELECT %s::numeric::ops.exact_decimal::text AS v", (value,)).fetchone()["v"]
        assert got == value
    else:
        with pytest.raises(psycopg.errors.CheckViolation):
            admin.execute("SELECT %s::numeric::ops.exact_decimal", (value,))
