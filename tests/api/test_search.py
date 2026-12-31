"""W1: unified search returns typed results inside the organization."""

from __future__ import annotations

import uuid

from tests.db.conftest import as_app
from tests.db.test_clients import client_permissions  # noqa: F401  (grants client.* to admin)
from tests.db.test_intake import make_site

from .conftest import signed_in


def _search(client, token, q):
    client.cookies.clear()
    with signed_in(client, token):
        return client.get("/api/search", params={"q": q})


def _types(r):
    return sorted({(x["type"], x["label"]) for x in r.json()["results"]})


def test_search_finds_each_entity_type_by_its_identifier(client, world, decoder):  # noqa: ARG001
    s = make_site(world)
    eui = s["eui"]
    tag = uuid.uuid4().hex[:5] + "x"               # never all digits: those read as a meter number (D-91)
    with as_app(world, world.a.tokens["admin"]) as c:
        c.execute("INSERT INTO client.customer (organization_id, name, customer_type, reference) VALUES (%s,%s,'school',%s)",
                  (world.a.org_id, f"Hill School {tag}", f"REF-{tag}"))
        c.execute("INSERT INTO client.site (organization_id, name, address) VALUES (%s,%s,%s)",
                  (world.a.org_id, f"North campus {tag}", f"Plot {tag}, Gaborone"))
    token = world.a.tokens["admin"]

    # The meter by meter number; its serial is INTAKE-<eui>, so the number search also finds it by serial.
    r = _search(client, token, f"N-{eui}")
    meters = [x for x in r.json()["results"] if x["type"] == "meter"]
    assert [m["meter_id"] for m in meters] == [str(s["meter_id"])] and meters[0]["matched_on"] == ["meter_number"]

    # D-91: a meter number typed with letters in front finds the meter numbered by its digits.
    digits = str(uuid.uuid4().int)[:12]
    with as_app(world, world.a.tokens["admin"]) as c:
        numbered = c.execute(
            "SELECT registry.register_meter(%s, %s, %s, now(), 'manual', NULL, NULL, NULL, NULL::jsonb) AS r",
            (world.platform["meter_model"], digits, digits)).fetchone()["r"]["meter_id"]
    r = _search(client, token, f"abcd{digits}")
    assert r.json()["query"] == f"abcd{digits}"
    assert [x["meter_id"] for x in r.json()["results"] if x["type"] == "meter"] == [str(numbered)]

    # A DevEUI typed with separators and in lower case finds the identity, its meter and the registration.
    spaced = ":".join(eui[i:i + 2] for i in range(0, 16, 2)).lower()
    r = _search(client, token, spaced)
    got = {x["type"]: x for x in r.json()["results"]}
    assert got["device_identity"]["label"] == eui and got["device_identity"]["meter_id"] == str(s["meter_id"])
    assert got["registration"]["integration_id"] == str(s["integration"])
    assert "meter" not in got                      # a DevEUI is not a meter number: no silent guess

    # Clients by name or reference, sites by name or address.
    assert ("client", f"Hill School {tag}") in _types(_search(client, token, f"ref-{tag}"))
    site = [x for x in _search(client, token, f"Plot {tag}").json()["results"] if x["type"] == "site"]
    assert site[0]["label"] == f"North campus {tag}" and site[0]["matched_on"] == ["address"]


def test_search_wildcards_are_literal_and_short_queries_refused(client, world):
    token = world.a.tokens["admin"]
    assert _search(client, token, "%%").json()["results"] == []
    assert _search(client, token, "x").status_code == 422


def test_search_never_crosses_organizations(client, world, decoder):  # noqa: ARG001
    s = make_site(world)
    r = _search(client, world.b.tokens["admin"], s["eui"])
    assert r.status_code == 200 and r.json()["results"] == []
    r = _search(client, world.b.tokens["admin"], f"N-{s['eui']}")
    assert r.json()["results"] == []
