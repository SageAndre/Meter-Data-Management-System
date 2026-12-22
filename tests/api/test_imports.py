"""History import API (I3): upload, background processing, progress and rejected records. Synthetic data."""

from __future__ import annotations

import datetime as dt
import time
import uuid

import pytest

from mdms.storage import LocalStore
from tests.db.test_intake import envelope, make_site, payload

from .test_clients import _as, csrf


@pytest.fixture(scope="module", autouse=True)
def storage(client, tmp_path_factory):
    before = client.app.state.store
    client.app.state.store = LocalStore(tmp_path_factory.mktemp("imports"))
    yield client.app.state.store
    client.app.state.store = before


def upload(client, data: bytes, integration, name="history.jsonl"):
    return client.post("/api/imports", files={"file": (name, data, "application/x-ndjson")},
                       data={"integration_id": str(integration)}, headers=csrf(client))


def wait(client, file_id, seconds=30):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        body = client.get(f"/api/imports/{file_id}").json()
        if not body["import"]["running"] and body["import"]["records_pending"] == 0:
            return body
        time.sleep(0.2)
    raise AssertionError("import did not finish")


def test_upload_process_and_follow_an_import(client, world, decoder):
    site = make_site(world)
    when = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=2)).replace(microsecond=0)
    good = envelope(site["eui"], payload(wall=when.replace(tzinfo=None) + dt.timedelta(hours=2)), gw_time=when,
                    dedup=str(uuid.uuid4()))
    data = good + b"\nnot json\n" + envelope("0011223344556677", payload(), fcnt=3, gw_time=when) + b"\n"
    with _as(client, world.a.tokens["admin"]):
        r = upload(client, data, site["integration"])
        assert r.status_code == 201, r.text
        fid = r.json()["id"]
        assert r.json()["records_total"] == 3
        assert upload(client, data, site["integration"]).json() == {"id": fid, "records_total": 3, "duplicate": True}
        assert upload(client, b"", site["integration"]).json()["error"] == "empty_file"
        listed = client.get("/api/imports").json()["imports"]
        assert listed[0]["id"] == fid and listed[0]["status"] == "registered" and listed[0]["records_pending"] == 3

        started = client.post(f"/api/imports/{fid}/process", headers=csrf(client))
        assert started.status_code == 202 and started.json()["pending"] == 3
        body = wait(client, fid)
        f = body["import"]
        assert (f["status"], f["records_accepted"], f["records_rejected"], f["records_duplicate"]) == ("partially_rejected", 2, 1, 0)
        assert {(o["resolution"], o["decoding"]): o["messages"] for o in body["message_outcomes"]} == {
            ("resolved", "decoded"): 1, ("unresolved", "pending_resolution"): 1}
        assert body["rejection_reasons"] == [{"reason": "envelope_not_json", "records": 1}]
        rejected = client.get(f"/api/imports/{fid}/records").json()["records"]
        assert [(x["record_number"], x["line_start"]) for x in rejected] == [(2, "not json")]
        accepted = client.get(f"/api/imports/{fid}/records", params={"outcome": "accepted"}).json()["records"]
        assert [x["record_number"] for x in accepted] == [1, 3] and all(x["raw_message_id"] for x in accepted)
        again = client.post(f"/api/imports/{fid}/process", headers=csrf(client)).json()
        assert again == {"started": False, "running": False, "pending": 0}

    with _as(client, world.a.tokens["author"]):                     # no import.run
        assert client.get("/api/imports").status_code == 403
        assert upload(client, good + b"\n", site["integration"]).status_code == 403
    with _as(client, world.b.tokens["admin"]):                      # another organization
        assert client.get(f"/api/imports/{fid}").status_code == 404
        assert client.post(f"/api/imports/{fid}/process", headers=csrf(client)).status_code == 404
        assert upload(client, good + b"\n\n", site["integration"]).status_code == 404
