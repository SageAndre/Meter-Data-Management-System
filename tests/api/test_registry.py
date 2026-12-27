"""A3: catalog, meters, integrations, registrations and the message explorer."""

from __future__ import annotations

import uuid

import psycopg
import pytest

from tests.db.test_intake import envelope, ingest, make_site, payload

from .conftest import signed_in


def csrf(c) -> dict:
    if "mdms_csrf" not in c.cookies:
        c.get("/api/health")
    return {"X-CSRF-Token": c.cookies["mdms_csrf"]}


@pytest.fixture()
def admin(client, world):
    client.cookies.clear()
    with signed_in(client, world.a.tokens["admin"]):
        csrf(client)
        yield client


@pytest.fixture()
def site(world, decoder):  # noqa: F811
    return make_site(world)


def test_meter_models_and_namespaces(admin, world):
    models = admin.get("/api/catalog/meter-models").json()["meter_models"]
    mm = [m for m in models if m["id"] == str(world.platform["meter_model"])][0]
    assert mm["manufacturer"] == "Example Meter Maker" and mm["technology"] == "lorawan"
    assert mm["registers"] == [{"code": "fwd", "unit": "m3", "decimals": 3, "measurement_type": "volume_forward"}]
    codes = {n["code"] for n in admin.get("/api/catalog/identity-namespaces").json()["identity_namespaces"]}
    assert "lorawan_dev_eui" in codes


def test_register_meter_then_find_it(admin, world):
    eui = uuid.uuid4().hex[:16].upper()
    body = {"model_id": str(world.platform["meter_model"]), "serial": f" api-{eui} ", "meter_number": f"API-{eui}",
            "identities": [{"namespace": "lorawan_dev_eui", "value": eui.lower()}]}
    r = admin.post("/api/meters", json=body, headers=csrf(admin)).json()
    assert r["outcome"] == "registered"
    again = admin.post("/api/meters", json=body, headers=csrf(admin)).json()
    assert again["outcome"] == "duplicate_own" and again["meter_id"] == r["meter_id"]
    found = admin.get("/api/meters", params={"q": eui}).json()["meters"]
    assert [m["id"] for m in found] == [r["meter_id"]]
    assert found[0]["identities"] == [{"namespace": "lorawan_dev_eui", "value": eui}]
    assert found[0]["serial"] == f" api-{eui} "            # kept as printed
    detail = admin.get(f"/api/meters/{r['meter_id']}").json()
    assert detail["meter"]["meter_number"] == f"API-{eui}"
    assert [x["code"] for x in detail["registers"]] == ["fwd"]
    assert detail["devices"][0]["link_basis"] == "factory_integrated"


def test_meter_of_another_organization_is_invisible(client, world, admin):
    eui = uuid.uuid4().hex[:16].upper()
    r = admin.post("/api/meters", json={"model_id": str(world.platform["meter_model"]), "serial": f"B-{eui}",
                                        "meter_number": f"B-{eui}"}, headers=csrf(admin)).json()
    client.cookies.clear()
    with signed_in(client, world.b.tokens["admin"]):
        assert client.get(f"/api/meters/{r['meter_id']}").status_code == 404
        assert client.get("/api/meters", params={"q": eui}).json()["meters"] == []
        # registering the same serial elsewhere is refused with a plain message, not an error
        out = client.post("/api/meters", json={"model_id": str(world.platform["meter_model"]), "serial": f"B-{eui}",
                                               "meter_number": "X"}, headers=csrf(client)).json()
        assert out["outcome"] == "refused" and "can't be registered" in out["message"]


def test_register_needs_permission(client, world):
    client.cookies.clear()
    with signed_in(client, world.a.tokens["author"]):
        r = client.post("/api/meters", json={"model_id": str(world.platform["meter_model"]), "serial": "NOPE",
                                             "meter_number": "NOPE"}, headers=csrf(client))
        assert r.status_code == 403 and r.json()["error"] == "not_allowed"


def test_integrations_and_registrations(admin, world):
    r = admin.post("/api/integrations", json={"name": f"ns-{uuid.uuid4().hex[:6]}", "integration_type": "chirpstack_v4",
                                              "config": {"duplicate_correlation": True}}, headers=csrf(admin))
    assert r.status_code == 201
    iid = r.json()["id"]
    bad = admin.post("/api/integrations", json={"name": "leaky", "integration_type": "chirpstack_v4",
                                                "config": {"api_key": "abc"}}, headers=csrf(admin))
    assert bad.status_code == 422 and bad.json()["error"] == "secret_in_config"
    listed = {i["id"]: i for i in admin.get("/api/integrations").json()["integrations"]}
    assert listed[iid]["open_registrations"] == 0 and listed[iid]["max_delivery_delay_seconds"] == 7200

    eui = uuid.uuid4().hex[:16].upper()
    m = admin.post("/api/meters", json={"model_id": str(world.platform["meter_model"]), "serial": f"R-{eui}",
                                        "meter_number": f"R-{eui}",
                                        "identities": [{"namespace": "lorawan_dev_eui", "value": eui}]},
                   headers=csrf(admin)).json()
    ident = admin.get(f"/api/meters/{m['meter_id']}").json()["devices"][0]["identities"][0]["id"]
    r = admin.post(f"/api/integrations/{iid}/registrations", json={"device_identity_id": ident, "external_device_ref": eui},
                   headers=csrf(admin))
    assert r.status_code == 201
    reg = admin.get(f"/api/integrations/{iid}/registrations").json()["registrations"]
    assert reg[0]["external_device_ref"] == eui and reg[0]["meter_number"] == f"R-{eui}"
    # the same reference cannot be registered twice at once
    dup = admin.post(f"/api/integrations/{iid}/registrations", json={"device_identity_id": ident, "external_device_ref": eui},
                     headers=csrf(admin))
    assert dup.status_code == 409
    closed = admin.post(f"/api/registrations/{reg[0]['id']}/close", json={"reason": "radio replaced"}, headers=csrf(admin))
    assert closed.status_code == 200
    assert admin.get(f"/api/integrations/{iid}/registrations").json()["registrations"] == []
    hist = admin.get(f"/api/integrations/{iid}/registrations", params={"include_closed": True}).json()["registrations"]
    assert hist[0]["closed_reason"] == "radio replaced" and hist[0]["valid_until"] is not None
    again = admin.post(f"/api/registrations/{reg[0]['id']}/close", json={"reason": "x"}, headers=csrf(admin))
    assert again.status_code == 422 and again.json()["error"] == "registration_closed"
    r = admin.post(f"/api/integrations/{iid}/status", json={"status": "retired", "reason": "moved"}, headers=csrf(admin))
    assert r.status_code == 200
    r = admin.post(f"/api/integrations/{iid}/status", json={"status": "active", "reason": "back"}, headers=csrf(admin))
    assert r.status_code == 422 and r.json()["error"] == "integration_retired"


def test_cannot_register_another_organizations_device(client, world, admin):
    eui = uuid.uuid4().hex[:16].upper()
    m = admin.post("/api/meters", json={"model_id": str(world.platform["meter_model"]), "serial": f"X-{eui}",
                                        "meter_number": f"X-{eui}",
                                        "identities": [{"namespace": "lorawan_dev_eui", "value": eui}]},
                   headers=csrf(admin)).json()
    ident = admin.get(f"/api/meters/{m['meter_id']}").json()["devices"][0]["identities"][0]["id"]
    client.cookies.clear()
    with signed_in(client, world.b.tokens["admin"]):
        iid = client.post("/api/integrations", json={"name": f"b-{eui}", "integration_type": "chirpstack_v4"},
                          headers=csrf(client)).json()["id"]
        r = client.post(f"/api/integrations/{iid}/registrations", json={"device_identity_id": ident, "external_device_ref": eui},
                        headers=csrf(client))
        assert r.status_code == 422 and r.json()["error"] == "device_not_available"


def test_integration_writes_need_permission_even_directly(world):
    from tests.db.conftest import as_app
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with as_app(world, world.a.tokens["author"]) as c:
            c.execute("INSERT INTO ingest.integration (organization_id, integration_type, name) VALUES (%s,'manual','direct')",
                      (world.a.org_id,))


def test_message_explorer_shows_the_evidence_chain(admin, world, site):
    sent = payload(total=4321)              # the payload embeds the current time: compare with the bytes actually sent
    r = ingest(world, site["integration"], envelope(site["eui"], sent, fcnt=77))
    assert r.decode_outcome in ("decoded", "decoded_with_warnings")
    ingest(world, site["integration"], envelope("FFFFFFFFFFFFFFF1", payload(), fcnt=1))   # unknown device
    page = admin.get("/api/messages", params={"integration_id": site["integration"]}).json()
    assert len(page["messages"]) == 2 and page["next_cursor"] is None
    unknown, known = page["messages"]
    assert unknown["resolution"] == "unresolved" and unknown["meter_number"] is None
    assert known["resolution"] == "resolved" and known["meter_id"] == str(site["meter_id"])
    assert known["decoding"] in ("decoded", "decoded_with_warnings") and known["gateways"] == 1
    assert known["payload_hex"] == sent.hex().upper()
    only = admin.get("/api/messages", params={"integration_id": site["integration"], "outcome": "unresolved"}).json()
    assert [m["id"] for m in only["messages"]] == [unknown["id"]]
    for params in ({}, {"outcome": "resolved"}):
        mine = admin.get("/api/messages", params={"meter_id": str(site["meter_id"]), **params}).json()
        assert [m["id"] for m in mine["messages"]] == [known["id"]]
    # pagination
    first = admin.get("/api/messages", params={"integration_id": site["integration"], "limit": 1}).json()
    second = admin.get("/api/messages", params={"integration_id": site["integration"], "limit": 1,
                                                "before": first["next_cursor"]}).json()
    assert [first["messages"][0]["id"], second["messages"][0]["id"]] == [unknown["id"], known["id"]]
    assert admin.get("/api/messages", params={"before": "garbage"}).status_code == 422

    d = admin.get(f"/api/messages/{known['id']}").json()
    assert d["message"]["envelope_json"]["fCnt"] == 77 and d["message"]["parse_status"] == "ok"
    assert d["receptions"][0]["gateway_ref"] == "gw-test" and d["receptions"][0]["snr"] == "5.5"
    assert d["resolutions"][0]["outcome"] == "resolved" and not d["resolutions"][0]["superseded"]
    dec = d["decodings"][0]
    assert dec["is_current"] and dec["decoder_version"] and dec["output"]["observations"]
    assert d["observations"]["readings"][0]["value"] == "4.321"
    assert d["observations"]["readings"][0]["output_ref"].startswith("observations/")


def test_messages_of_another_organization_are_invisible(client, world, site, admin):
    r = ingest(world, site["integration"], envelope(site["eui"], payload(), fcnt=88))
    mid = admin.get("/api/messages", params={"integration_id": site["integration"]}).json()["messages"][0]["id"]
    client.cookies.clear()
    with signed_in(client, world.b.tokens["admin"]):
        assert client.get(f"/api/messages/{mid}").status_code == 404
        assert client.get("/api/messages", params={"integration_id": site["integration"]}).json()["messages"] == []
    assert r.readings == 1
