"""R2 Field Operations: a job from opening to outcome, what may no longer change, and who may see it."""

from __future__ import annotations

import datetime as dt

from tests.db.test_clients import client_permissions, register_meter  # noqa: F401  (grants client.* to admin)

from .test_clients import _as, csrf
from .test_layouts import _layout, iso


def test_a_job_from_opening_to_outcome(client, world):
    meter = register_meter(world, world.a)
    with _as(client, world.a.tokens["admin"]):
        lay, other = _layout(client), _layout(client)
        point = lay["points"]["bulk_supply"]
        client.post("/api/installations", headers=csrf(client), json={
            "meter_id": meter, "meter_position_id": point["position_id"], "installed_earliest": iso(60)})

        def post(path="", **body):
            return client.post(f"/api/field-jobs{path}", json=body, headers=csrf(client))
        new = {"kind": "inspect", "title": "Check the bulk meter", "site_id": lay["site"], "point_id": point["id"], "due_on": "2026-01-05"}
        first = post(**new)
        assert first.status_code == 201, first.text
        second = post(**{**new, "point_id": None, "title": "Second", "due_on": None, "priority": "urgent"}).json()
        assert second["number"] == first.json()["number"] + 1
        assert post(**{**new, "site_id": other["site"]}).json()["error"] == "point_not_on_site"

        jid = first.json()["id"]
        job = client.get(f"/api/field-jobs/{jid}").json()
        assert job["meter_id"] == meter and job["overdue"] and job["client_id"] == lay["client"] and job["status"] == "open"
        ids = [j["id"] for j in client.get("/api/field-jobs").json()["jobs"]]
        assert ids.index(second["id"]) < ids.index(jid)                                      # urgent first
        assert [j["id"] for j in client.get("/api/field-jobs", params={"meter_id": meter}).json()["jobs"]] == [jid]

        r = client.patch(f"/api/field-jobs/{jid}", json={"assigned_to": "T. Dube", "due_on": None}, headers=csrf(client))
        assert r.status_code == 200
        assert post(f"/{jid}/start").status_code == 200
        future = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=1)).isoformat()
        assert post(f"/{jid}/finish", result="done", outcome="Seal broken", finished_at=future).json()["error"] == "finished_in_future"
        assert post(f"/{jid}/finish", result="done", outcome="Seal broken, replaced").status_code == 200
        assert client.patch(f"/api/field-jobs/{jid}", json={"title": "x"}, headers=csrf(client)).json()["error"] == "job_finished"
        assert post(f"/{jid}/notes", text="Photo on file").status_code == 201
        done = client.get(f"/api/field-jobs/{jid}").json()
        assert [h["action"] for h in done["history"]] == ["created", "changed", "started", "done", "note"]
        assert done["assigned_to"] == "T. Dube" and not done["overdue"] and done["outcome"] == "Seal broken, replaced"
        assert jid in [j["id"] for j in client.get("/api/field-jobs", params={"status": "done"}).json()["jobs"]]
    with _as(client, world.a.tokens["author"]):                                             # reads, but may not open jobs
        assert client.get(f"/api/field-jobs/{jid}").status_code == 200
        assert client.post("/api/field-jobs", json=new, headers=csrf(client)).status_code == 403
    with _as(client, world.b.tokens["admin"]):
        assert client.get(f"/api/field-jobs/{jid}").status_code == 404
        assert client.post("/api/field-jobs", json={**new, "point_id": None}, headers=csrf(client)).status_code == 409
        assert not {jid, second["id"]} & {j["id"] for j in client.get("/api/field-jobs", params={"status": "all"}).json()["jobs"]}
