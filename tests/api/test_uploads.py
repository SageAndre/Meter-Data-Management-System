"""History uploads API: add files, say the model once, follow progress. Synthetic data."""

from __future__ import annotations

import json
import time
import uuid

import pytest

from mdms.storage import LocalStore
from tests.db.test_history_uploads import Device, at

from .test_clients import _as, csrf


@pytest.fixture(scope="module", autouse=True)
def storage(client, tmp_path_factory):
    before = client.app.state.store
    client.app.state.store = LocalStore(tmp_path_factory.mktemp("uploads"))
    yield
    client.app.state.store = before


def send(client, rows, name="history.json"):
    data = rows if isinstance(rows, bytes) else json.dumps(rows).encode()
    return client.post("/api/uploads", files={"file": (name, data, "application/json")}, headers=csrf(client))


def file_of(client, upload_id):
    return next(f for f in client.get("/api/uploads").json()["files"] if f["id"] == upload_id)


def wait(client, upload_id, seconds=30):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        f = file_of(client, upload_id)
        if f["status"] == "done":
            return f
        time.sleep(0.2)
    raise AssertionError(f"upload did not finish: {f}")


def test_from_a_file_to_a_meter_page(client, world, decoder):
    dev = Device()
    with _as(client, world.a.tokens["admin"]):
        r = send(client, [dev.v3(at(5), 1, 1000), dev.v4(at(4), 2, 1200)])
        assert r.status_code == 201, r.text
        uid = r.json()["id"]
        other = send(client, [dev.v3(at(3), 3)], "same-meter.json").json()["id"]
        f = file_of(client, uid)
        assert f["status"] == "needs_model" and f["pending"] == 2 and f["devices"][0]["name"] == dev.name
        body = client.get("/api/uploads").json()
        kind = next(k for k in body["kinds"] if k["source_group"] == dev.group)
        assert kind["meter_model_id"] is None and kind["devices"] == 1
        assert kind["samples"] == [{"name": dev.name, "ref": dev.eui, "serial": dev.digits}]

        client.post("/api/uploads/process", headers=csrf(client))
        assert file_of(client, uid)["status"] == "needs_model"                 # not taken up without a model
        url = f"/api/uploads/kinds/{kind['id']}"
        assert client.put(url, json={"meter_model_id": str(uuid.uuid4())}, headers=csrf(client)).status_code == 404
        assert client.put(url, json={"meter_model_id": str(world.platform["meter_model"])}, headers=csrf(client)).status_code == 200
        assert client.post("/api/uploads/process", headers=csrf(client)).status_code == 202
        f = wait(client, uid)
        assert (f["accepted"], f["duplicates"], f["rejected"]) == (2, 0, 0)
        d = f["devices"][0]
        assert d["outcome"] == "created" and d["meter_number"] == dev.digits     # the first file's meter, once
        assert wait(client, other)["devices"][0] == {**d, "outcome": "matched"}
        kind = next(k for k in client.get("/api/uploads").json()["kinds"] if k["id"] == kind["id"])
        assert kind["model"] == "METER-1" and kind["decoded_from"]
        assert client.get(f"/api/meters/{d['meter_id']}").status_code == 200
        assert client.get(f"/api/gateways/{dev.gateway}").status_code == 200
    with _as(client, world.b.tokens["admin"]):
        assert client.get("/api/uploads").json() == {"files": [], "kinds": [], "totals": {"meters": 0, "gateways": 0}}
        assert client.put(url, json={"meter_model_id": str(world.platform["meter_model"])}, headers=csrf(client)).status_code == 404


def test_refusals_say_why(client, world):
    with _as(client, world.a.tokens["admin"]):
        assert send(client, b"{oops").json()["error"] == "not_json"
        assert send(client, b'[{"a": 1}]').json()["error"] == "no_uplinks"
        store, client.app.state.store = client.app.state.store, None
        try:
            r = send(client, [Device().v3(at(5), 1)])
            assert r.status_code == 503 and r.json()["error"] == "storage_not_configured"
        finally:
            client.app.state.store = store
    with _as(client, world.a.tokens["approver"]):
        assert send(client, b"[]").json()["error"] == "not_allowed"
        assert client.get("/api/uploads").status_code == 403
        assert client.post("/api/uploads/process", headers=csrf(client)).status_code == 403


def test_add_a_meter_model(client, world):
    body = {"manufacturer": "Example Meter Maker", "model": f"M-{uuid.uuid4().hex[:6]}", "unit": "m3", "decimals": 3}
    with _as(client, world.a.tokens["admin"]):
        r = client.post("/api/catalog/meter-models", json=body, headers=csrf(client))
        assert r.status_code == 201, r.text
        model = next(m for m in client.get("/api/catalog/meter-models").json()["meter_models"] if m["id"] == r.json()["id"])
        assert model["registers"][0]["unit"] == "m3" and model["technology"] == "lorawan" and not model["platform"]
        assert client.post("/api/catalog/meter-models", json=body, headers=csrf(client)).json()["error"] == "model_exists"
        assert client.post("/api/catalog/meter-models", json={**body, "unit": "gallon"}, headers=csrf(client)).status_code == 422
    with _as(client, world.a.tokens["approver"]):
        assert client.post("/api/catalog/meter-models", json={**body, "model": "z"}, headers=csrf(client)).status_code == 403
