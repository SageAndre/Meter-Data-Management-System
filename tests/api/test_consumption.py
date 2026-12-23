"""R1 Readings & Consumption: per point over a period against the period before, and the readings behind it."""

from __future__ import annotations

import datetime as dt

from tests.db.test_clients import client_permissions  # noqa: F401  (grants client.* to admin)
from tests.db.test_meter_summary import installed_site
from tests.db.test_usage import feed

from .test_clients import _as


def test_consumption_and_readings_of_a_point(client, world, decoder):
    s = installed_site(world, decoder)
    with _as(client, world.a.tokens["admin"]):
        client.get("/api/me")
    midnight = dt.datetime.now(dt.timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    days = [midnight - dt.timedelta(days=n) for n in range(7, 0, -1)]
    feed(world, s, [(d, 1000 + 1000 * i) for i, d in enumerate(days)])          # 1 m3 a day
    period = {"first": days[3].date().isoformat(), "last": days[4].date().isoformat()}
    pid = str(s["point"])
    with _as(client, world.a.tokens["admin"]):
        body = client.get("/api/consumption", params={**period, "client_id": str(s["customer"])}).json()
        assert body["total"] == 1
        row = body["points"][0]
        assert row["id"] == pid and row["client_id"] == str(s["customer"])
        assert float(row["usage"]["value"]) == 2 and float(row["previous"]["value"]) == 2
        d = client.get(f"/api/consumption/{pid}", params=period).json()
        assert len(d["daily"]) == 2 and d["segments"][0]["meter_number"].startswith("N-")
        assert row["usage"]["approximate"] is None
        assert client.get("/api/consumption", params={**period, "q": "no such place"}).json()["points"] == []
        assert client.get("/api/consumption", params={"first": period["last"], "last": period["first"]}).json()["error"] == "period_invalid"
        assert client.get("/api/consumption", params={"first": "2020-01-01", "last": "2022-01-01"}).json()["error"] == "period_too_long"

        first = client.get("/api/readings", params={"client_id": str(s["customer"]), "first": days[0].date().isoformat(), "limit": 4}).json()
        assert len(first["readings"]) == 4 and first["readings"][0]["value"] and first["readings"][0]["raw_message_id"]
        rest = client.get("/api/readings", params={"client_id": str(s["customer"]), "first": days[0].date().isoformat(), "limit": 4,
                                                   "before": first["next_cursor"]}).json()
        assert len(rest["readings"]) == 3 and rest["next_cursor"] is None
        assert not {r["id"] for r in first["readings"]} & {r["id"] for r in rest["readings"]}
    with _as(client, world.b.tokens["admin"]):                                     # private to the organization
        assert client.get(f"/api/consumption/{pid}", params=period).status_code == 404
        assert client.get("/api/readings", params={"first": days[0].date().isoformat(), "client_id": str(s["customer"])}).json()["readings"] == []
