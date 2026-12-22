"""N3: the map lists every installed meter, with the coordinates of its present installation or none."""

from __future__ import annotations

import pytest

from mdms.api.config import OSM_TILES, Settings
from tests.db.test_clients import client_permissions, register_meter  # noqa: F401  (grants client.* to admin)

from .test_clients import _as, csrf
from .test_layouts import _layout, _place, iso


def test_every_installed_meter_is_listed_with_or_without_coordinates(client, world):
    placed, unplaced, removed = (register_meter(world, world.a) for _ in range(3))
    with _as(client, world.a.tokens["admin"]):
        lay = _layout(client)
        for meter, point, extra in ((placed, "bulk_supply", {"location": _place()}), (unplaced, "zone", {}),
                                    (removed, "utility_supply", {"location": _place()})):
            r = client.post("/api/installations", headers=csrf(client), json={
                "meter_id": meter, "meter_position_id": lay["points"][point]["position_id"], "installed_earliest": iso(60), **extra})
            assert r.status_code == 201, r.text
        gone = r.json()["id"]
        client.post(f"/api/installations/{gone}/remove", json={"removed_earliest": iso(5), "removal_reason": "faulty"}, headers=csrf(client))
        body = client.get("/api/map/meters").json()
        rows = {m["meter_id"]: m for m in body["meters"]}
        assert rows[placed]["location"]["latitude"] == "-24.628200" and rows[unplaced]["location"] is None
        assert removed not in rows
        assert rows[placed]["client_id"] == lay["client"] and rows[placed]["site_id"] == lay["site"]
        assert rows[placed]["communication_state"] == "unknown" and rows[placed]["open_exceptions"] == 0
        assert body["base_map"]["tile_url"] == OSM_TILES and "OpenStreetMap" in body["base_map"]["attribution"]
    with _as(client, world.b.tokens["admin"]):
        assert not {placed, unplaced} & {m["meter_id"] for m in client.get("/api/map/meters").json()["meters"]}


def test_base_map_provider_is_a_setting(monkeypatch):
    monkeypatch.setenv("MDMS_DATABASE_URL", "postgresql://x/y")
    assert Settings.from_env().map_tile_url == OSM_TILES
    monkeypatch.setenv("MDMS_MAP_TILE_URL", "none")
    assert Settings.from_env().map_tile_url is None
    monkeypatch.setenv("MDMS_MAP_TILE_URL", "https://tiles.example.test/{z}/{x}/{y}.png")
    with pytest.raises(RuntimeError, match="ATTRIBUTION"):
        Settings.from_env()
    monkeypatch.setenv("MDMS_MAP_ATTRIBUTION", "Example Maps")
    assert Settings.from_env().map_attribution == "Example Maps"


def test_site_boundary_is_drawn_changed_and_refused_when_not_a_shape(client, world):
    corners = [[-24.62, 25.92], [-24.62, 25.93], [-24.63, 25.93]]
    with _as(client, world.a.tokens["admin"]):
        lay = _layout(client)
        def patch(**body):
            return client.patch(f"/api/sites/{lay['site']}", json=body, headers=csrf(client))
        assert patch(boundary=corners).status_code == 200
        site = {s["id"]: s for s in client.get("/api/map/infrastructure").json()["sites"]}[lay["site"]]
        assert site["boundary"] == corners and site["client_id"] == lay["client"] and site["meters"] == 0
        assert client.get(f"/api/sites/{lay['site']}").json()["site"]["boundary"] == corners
        assert patch(boundary=corners[:2]).status_code == 422
        assert patch(boundary=[[-91, 0], *corners]).status_code == 422
        assert patch(latitude=-24.6).json()["error"] == "latitude_and_longitude_together"
        assert patch(boundary=None).status_code == 200
        assert client.get(f"/api/sites/{lay['site']}").json()["site"]["boundary"] is None
    with _as(client, world.b.tokens["admin"]):
        assert lay["site"] not in {s["id"] for s in client.get("/api/map/infrastructure").json()["sites"]}
