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
