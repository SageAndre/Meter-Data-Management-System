"""History uploads: exported files fill in meters, messages, readings and gateways. Synthetic data."""

import base64
import datetime as dt
import json
import uuid

import psycopg
import pytest

from mdms.intake import uploads
from mdms.storage import LocalStore

from .conftest import as_app
from .test_intake import payload


@pytest.fixture()
def store(tmp_path):
    return LocalStore(tmp_path)


def at(days_ago: float) -> dt.datetime:
    return (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days_ago)).replace(microsecond=0)


class Device:
    """One radio with its own group and address prefix, so each test has its own kind of device."""

    def __init__(self, digits=None):
        self.eui = uuid.uuid4().hex[:16].upper()
        self.group = f"group-{self.eui[:6]}"
        self.digits = digits or f"0{uuid.uuid4().int % 10**11:011d}"
        self.name = f"abcd{self.digits}"
        self.gateway = uuid.uuid4().hex[:16]

    def v3(self, when, fcnt, total=1000, **over):
        wall = when.replace(tzinfo=None) + dt.timedelta(hours=2)
        return {"_id": {"$oid": "0123456789abcdef01234567"}, "applicationID": "7", "applicationName": self.group, "deviceName": self.name,
                "devEUI": self.eui, "fCnt": {"$numberInt": str(fcnt)}, "fPort": {"$numberInt": "10"},
                "data": base64.b64encode(payload(total=total, wall=wall)).decode(),
                "rxInfo": [{"gatewayID": self.gateway, "name": "North mast", "time": when.isoformat(), "rssi": {"$numberInt": "-100"},
                            "loRaSNR": {"$numberDouble": "4.5"},
                            "location": {"latitude": {"$numberDouble": "-1.5"}, "longitude": {"$numberDouble": "2.25"}}}],
                "txInfo": {"frequency": {"$numberInt": "868100000"}, "dr": {"$numberInt": "5"}}, **over}

    def v4(self, when, fcnt, total=1000):
        wall = when.replace(tzinfo=None) + dt.timedelta(hours=2)
        return {"deduplicationId": str(uuid.uuid4()), "time": when.isoformat(), "fCnt": fcnt, "fPort": 10,
                "deviceInfo": {"devEui": self.eui.lower(), "deviceName": self.name, "applicationName": self.group},
                "data": base64.b64encode(payload(total=total, wall=wall)).decode(),
                "rxInfo": [{"gatewayId": self.gateway, "gwTime": when.isoformat(), "rssi": -100, "snr": 5.5, "location": {}}],
                "txInfo": {"frequency": 868100000}}


def tx(world, who="admin"):
    return lambda: as_app(world, world.a.tokens[who])


def add(world, store, rows, name="history.json", data=None):
    with tx(world)() as c:
        return uploads.store(c, store, name, data if data is not None else json.dumps(rows).encode())


def decide(world, dev, model=None, digits=True):
    with tx(world)() as c:
        assert c.execute("UPDATE ingest.device_kind SET meter_model_id = %s, digits_only = %s, decided_by = tenancy.current_user_id(), "
                         "decided_at = now() WHERE source_group = %s RETURNING id",
                         (model or world.platform["meter_model"], digits, dev.group)).fetchone()


def device_row(admin, upload):
    return admin.execute("SELECT outcome, problem, meter_id FROM ingest.history_upload_device WHERE upload_id = %s", (upload["id"],)).fetchone()


def readings(admin, meter):
    return [str(r["value"]) for r in admin.execute(
        "SELECT value FROM observation.meter_reading WHERE meter_id = %s ORDER BY measured_at", (meter,)).fetchall()]


def register(world, serial, *, eui=None, since="5 days", model=None):
    with tx(world)() as c:
        r = c.execute("SELECT registry.register_meter(%s,%s,%s,now() - %s::interval,'manual',NULL,NULL,NULL,%s::jsonb) AS r",
                      (model or world.platform["meter_model"], serial, serial, since,
                       json.dumps([{"namespace": "lorawan_dev_eui", "value": eui}] if eui else []))).fetchone()["r"]
    assert r["outcome"] == "registered"
    return uuid.UUID(r["meter_id"])


def test_a_file_waits_for_its_model_then_fills_in_meter_readings_and_gateway(world, decoder, store, admin):
    dev = Device()
    rows = [dev.v4(at(3), 3, 1500), dev.v3(at(10), 1, 1000), "not an uplink", dev.v3(at(9), 2, 1200)]   # both versions, out of order
    up = add(world, store, rows)
    row = admin.execute("SELECT records_total, records_unreadable FROM ingest.history_upload WHERE id = %s", (up["id"],)).fetchone()
    assert (row["records_total"], row["records_unreadable"]) == (4, 1)
    assert uploads.process_upload(tx(world), up["id"]) is False                  # nobody said which model this is
    assert device_row(admin, up)["outcome"] == "waiting"

    decide(world, dev)
    assert uploads.process_upload(tx(world), up["id"]) is True
    d = device_row(admin, up)
    assert (d["outcome"], d["problem"]) == ("created", None)
    assert readings(admin, d["meter_id"]) == ["1", "1.2", "1.5"]
    c = admin.execute("SELECT meter_number, lower(valid_during) AS since FROM registry.meter_custody WHERE meter_id = %s", (d["meter_id"],)).fetchone()
    assert c["meter_number"] == dev.digits and c["since"] <= at(10)               # digits only, leading zero kept
    g = admin.execute("SELECT name, latitude::text, capture_method FROM client.gateway_place WHERE gateway_ref = %s", (dev.gateway,)).fetchone()
    assert g == {"name": "North mast", "latitude": "-1.500000", "capture_method": "network_server"}
    # The meter belongs to no client or site until someone installs it.
    assert not admin.execute("SELECT 1 FROM client.meter_installation WHERE meter_id = %s", (d["meter_id"],)).fetchone()


def test_the_same_file_and_an_overlapping_one_add_only_what_is_new(world, decoder, store, admin):
    dev = Device()
    rows = [dev.v3(at(10), 1, 1000), dev.v3(at(9), 2, 1200)]
    up = add(world, store, rows)
    decide(world, dev)
    uploads.process_upload(tx(world), up["id"])
    assert add(world, store, rows, "renamed.json") == {"id": up["id"], "duplicate": True}

    longer = add(world, store, rows + [dev.v3(at(8), 3, 1300)], "longer.json")
    assert not longer["duplicate"]
    uploads.process_upload(tx(world), longer["id"])
    d = device_row(admin, longer)
    assert d["outcome"] == "matched" and d["meter_id"] == device_row(admin, up)["meter_id"]
    assert readings(admin, d["meter_id"]) == ["1", "1.2", "1.3"]
    part = admin.execute("SELECT f.records_accepted, f.records_duplicate FROM ingest.history_upload_part p JOIN ingest.import_file f "
                         "ON f.id = p.import_file_id WHERE p.upload_id = %s", (longer["id"],)).fetchone()
    assert part == {"records_accepted": 1, "records_duplicate": 2}
    uploads.process_upload(tx(world), longer["id"])                                # and again: nothing happens
    assert len(readings(admin, d["meter_id"])) == 3


def test_a_listed_meter_without_a_radio_address_is_used_and_reaches_back(world, decoder, store, admin):
    dev = Device()
    meter = register(world, dev.digits)                        # typed in from a list five days ago
    up = add(world, store, [dev.v3(at(10), 1, 1000), dev.v3(at(2), 2, 1200)])
    decide(world, dev)
    uploads.process_upload(tx(world), up["id"])
    d = device_row(admin, up)
    assert (d["outcome"], d["meter_id"], d["problem"]) == ("matched", meter, None)
    assert readings(admin, meter) == ["1", "1.2"]        # also the one from before it was registered


def test_a_meter_on_another_model_is_kept_and_reported(world, decoder, store, admin):
    dev = Device()
    meter = register(world, dev.digits, eui=dev.eui)
    with tx(world)() as c:
        other = c.execute("SELECT catalog.create_meter_model('Example Meter Maker', %s, 'lorawan', 'L', 0) AS id",
                          (f"M-{dev.eui}",)).fetchone()["id"]
    up = add(world, store, [dev.v3(at(3), 1)])
    decide(world, dev, model=other)
    uploads.process_upload(tx(world), up["id"])
    assert device_row(admin, up) == {"outcome": "matched", "problem": "other_model", "meter_id": meter}
    assert admin.execute("SELECT model_id FROM registry.meter WHERE id = %s", (meter,)).fetchone()["model_id"] == world.platform["meter_model"]


def test_a_gateway_place_someone_entered_is_not_replaced(world, decoder, store, admin):
    dev = Device()
    with as_app(world, world.a.tokens["admin"]) as c:
        c.execute("INSERT INTO client.gateway_place (organization_id, gateway_ref, name, latitude, longitude, captured_at, captured_by, "
                  "capture_method, recorded_by) VALUES (%s,%s,'Ours',5,6,now(),'Someone','manual',tenancy.current_user_id())",
                  (world.a.org_id, dev.gateway))
    up = add(world, store, [dev.v3(at(3), 1)])
    decide(world, dev)
    uploads.process_upload(tx(world), up["id"])
    assert [r["name"] for r in admin.execute("SELECT name FROM client.gateway_place WHERE gateway_ref = %s", (dev.gateway,))] == ["Ours"]


def test_messages_kept_without_a_decoder_are_read_once_there_is_one(world, decoder, store, admin):
    dev = Device()
    with tx(world)() as c:
        model = c.execute("SELECT catalog.create_meter_model('A New Maker', %s, 'lorawan', 'm3', 3) AS id", (f"M-{dev.eui}",)).fetchone()["id"]
    up = add(world, store, [dev.v3(at(3), 1, 1000), dev.v3(at(2), 2, 1200)])
    decide(world, dev, model=model)
    uploads.process_upload(tx(world), up["id"])
    meter = device_row(admin, up)["meter_id"]
    assert readings(admin, meter) == []
    with tx(world)() as c:
        c.execute("INSERT INTO catalog.decoder_assignment (scope, organization_id, meter_model_key, selector_key, decoder_version_id, valid_during) "
                  "VALUES ('tenant',%s,%s,'10',%s,tstzrange(now() - interval '30 days',NULL))", (world.a.org_id, str(model), decoder))
        c.execute("INSERT INTO catalog.clock_convention (organization_id, scope, meter_model_id, clock_source, convention, utc_offset, basis, "
                  "valid_during) VALUES (%s,'meter_model',%s,'meter','fixed_offset',interval '2 hours','inferred',"
                  "tstzrange(now() - interval '30 days',NULL))", (world.a.org_id, model))
    uploads.process_upload(tx(world), up["id"])
    assert readings(admin, meter) == ["1", "1.2"]


@pytest.mark.parametrize("data, code", [(b"", "empty_file"), (b"[]", "empty_file"), (b"\xff\xfe\x00", "not_utf8"), (b"{oops", "not_json"),
                                        (b"[" * 100000, "not_json"), (b'[{"a": 1}, 5]', "no_uplinks")])
def test_a_file_that_cannot_be_used_is_refused_and_leaves_nothing(world, store, admin, data, code):
    count = "SELECT count(*) AS n FROM ingest.history_upload"
    before = admin.execute(count).fetchone()["n"]
    with pytest.raises(uploads.UploadRefused, match=code):
        add(world, store, None, data=data)
    assert admin.execute(count).fetchone()["n"] == before


def test_one_record_per_line_is_read_too(world, store, admin):
    dev = Device()
    up = add(world, store, None, data=b"\n".join(json.dumps(r).encode() for r in (dev.v3(at(3), 1), dev.v3(at(2), 2))) + b"\n")
    assert admin.execute("SELECT records_total FROM ingest.history_upload WHERE id = %s", (up["id"],)).fetchone()["records_total"] == 2


@pytest.mark.parametrize("name, digits_only, serial", [
    ("abcd001234567", True, "001234567"), ("abcd001234567", False, "abcd001234567"), ("meter 7", True, "meter 7"),
    (None, True, "00AA"), ("  0099887766 ", True, "0099887766")])
def test_the_serial_a_device_name_carries(name, digits_only, serial):
    assert uploads.serial_of(name, "00AA", digits_only) == serial


def test_uploads_are_private_to_the_organization_and_need_permission(world, decoder, store):
    dev = Device()
    up = add(world, store, [dev.v3(at(3), 1)])
    for table in ("history_upload", "history_upload_part", "history_upload_device", "history_upload_gateway", "device_kind"):
        key = "id" if table in ("history_upload",) else "upload_id" if table != "device_kind" else None
        with as_app(world, world.b.tokens["admin"]) as c:
            sql = f"SELECT count(*) AS n FROM ingest.{table}" + (f" WHERE {key} = %s" if key else " WHERE source_group = %s")
            assert c.execute(sql, (up["id"] if key else dev.group,)).fetchone()["n"] == 0
    with pytest.raises(PermissionError):
        with tx(world, "approver")() as c:
            uploads.store(c, store, "x.json", b"[]")
    meter = register(world, dev.digits)
    for call, args in (("registry.extend_meter_back(%s, now() - interval '20 days', 'x')", (meter,)),
                       ("registry.identify_meter_device(%s, 'lorawan_dev_eui', %s)", (meter, dev.eui)),
                       ("catalog.create_meter_model('x', %s, 'lorawan', 'L', 0)", (dev.eui,))):
        with pytest.raises(psycopg.errors.InsufficientPrivilege), tx(world, "approver")() as c:
            c.execute(f"SELECT {call}", args)
    for call, args in (("registry.extend_meter_back(%s, now() - interval '20 days', 'x')", (meter,)),
                       ("registry.identify_meter_device(%s, 'lorawan_dev_eui', %s)", (meter, dev.eui))):
        with pytest.raises(psycopg.Error), as_app(world, world.b.tokens["admin"]) as c:      # another organization's meter
            c.execute(f"SELECT {call}", args)


def test_a_new_meter_model_belongs_to_the_organization_and_is_added_once(world, admin):
    name = f"M-{uuid.uuid4().hex[:6]}"
    sql = "SELECT catalog.create_meter_model(%s, %s, 'lorawan', %s, 3) AS id"
    with tx(world)() as c:
        model = c.execute(sql, ("Example Meter Maker", name, "m3")).fetchone()["id"]
    r = admin.execute("SELECT mm.organization_id, mm.manufacturer_id, r.unit FROM catalog.meter_model mm "
                      "JOIN catalog.meter_model_register r ON r.meter_model_id = mm.id WHERE mm.id = %s", (model,)).fetchone()
    assert r == {"organization_id": world.a.org_id, "manufacturer_id": world.platform["manufacturer"], "unit": "m3"}
    with pytest.raises(psycopg.errors.UniqueViolation, match="model_exists"), tx(world)() as c:
        c.execute(sql, ("example meter maker", name.lower(), "m3"))
    with pytest.raises(psycopg.errors.CheckViolation, match="unit_not_supported"), tx(world)() as c:
        c.execute(sql, ("Example Meter Maker", "other", "gallon"))
    with as_app(world, world.b.tokens["admin"]) as c:
        assert not c.execute("SELECT 1 FROM catalog.meter_model WHERE id = %s", (model,)).fetchone()
