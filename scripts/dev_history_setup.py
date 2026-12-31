"""Local development only: prepare the dev organization so imported uplink histories resolve to meters (I2).

    python scripts/dev_history_setup.py OWNER_DSN DISTILLED_DIR --family PREFIX=A --family PREFIX=B
                                        [--api http://localhost:8000]
    python scripts/dev_history_setup.py OWNER_DSN --catalog-only [--api http://localhost:8000]

OWNER_DSN is the database owner of a development database already seeded by scripts/dev_seed.py.
DISTILLED_DIR holds the output of `python -m mdms.intake.distill` (`<deveui>.<format>.jsonl`). Each
--family maps a DevEUI prefix to a family key below (the prefixes are data, so they stay out of the repo).
The API must be running with MDMS_DEV_LOGIN=true.

What it does, in order:
1. Platform catalog (no API exists for it, so SQL as the owner, as dev_seed.py does): one manufacturer,
   radio model and meter model per family, the measurement types the example definitions output, the
   LoRaWAN DevEUI namespace and each model's registers. A second development user, 'approver', who may
   approve decoders (approval needs a second person). Each model's meter clock convention: a fixed
   +02:00 offset, basis inferred (sample analysis F6); there is no API for clock conventions yet.
2. Through the API, signed in as 'admin': each family's example definition becomes an organization
   decoder; its test vectors become frozen cases in a suite; the version is run and marked tested.
   Signed in as 'approver': the version is approved. As 'admin': it is assigned to the family's model
   for every fPort from the start of the history.
3. One integration per envelope format found (chirpstack_v3, chirpstack_v4), each meter registered
   with its DevEUI (meter number and serial from the device name), and each device registered on the
   integrations its history came through. When both formats are present, the v3 registration closes
   and the v4 one opens halfway between the last v3 and the first v4 uplink of the whole history.

With --catalog-only it stops after step 2: the catalog and approved decoders for both families, from the
start of 2025. The meters, integrations and gateways then come from the files a person adds on the Upload data
screen, and no distilled folder is needed.

Every step looks for what already exists first, so it can be run again. Never run it against a real
deployment: it creates a second user with approval rights and approves decoders without review.
"""

from __future__ import annotations

import argparse
import datetime as dt
import http.cookiejar
import json
import pathlib
import sys
import urllib.error
import urllib.request

import psycopg

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from mdms.meter_numbers import meter_number  # noqa: E402

EXAMPLES = ROOT / "docs" / "decoding"
ORG = "Demo Water"
FORMATS = ("chirpstack_v3", "chirpstack_v4")

# Measurement types the example definitions output: (code, value_kind, canonical_unit, category).
MEASUREMENT_TYPES = [
    ("volume_forward", "numeric", "m3", "register"),
    ("interval_volume", "numeric", "m3", "interval"),
    ("battery_voltage", "numeric", "V", "diagnostic"),
    ("battery_percent", "numeric", "%", "diagnostic"),
    ("device_temperature", "numeric", "Cel", "diagnostic"),
    ("valve_open_count", "numeric", None, "diagnostic"),
    ("prepaid_credit_remaining", "numeric", None, "status"),
    ("flow_rate", "numeric", None, "status"),
    ("metering_mode", "enum", None, "status"),
    ("device_alarm_flag_burst", "boolean", None, "status"),
    ("status_flag_leak", "boolean", None, "status"),
    ("status_flag_valve", "boolean", None, "status"),
    ("firmware_version", "text", None, "diagnostic"),
    ("reported_serial", "text", None, "diagnostic"),
    ("reported_meter_serial", "text", None, "diagnostic"),
    ("meter_protocol_address", "text", None, "diagnostic"),
]

FAMILIES = {
    "A": {"manufacturer": "Family A (development)", "comm_model": "FA-LORA", "meter_model": "FA-PREPAID",
          "definition": "family-a.example-definition.json", "vectors": "family-a.vectors.json",
          "registers": [("fwd", "volume_forward", "L", 0)]},
    "B": {"manufacturer": "Family B (development)", "comm_model": "FB-LORA", "meter_model": "FB-BULK",
          "definition": "family-b.example-definition.json", "vectors": "family-b.vectors.json",
          "registers": [("fwd", "volume_forward", "m3", 3)]},
}
CATALOG_START = dt.datetime(2025, 1, 1, tzinfo=dt.timezone.utc)
# The inferred register outputs the product owner approved per field (decision register, D-86).
APPROVED_FIELDS = {("a.60-61.v6", "totaliser"), ("b.2.c2", "total_flow")}
CLOCK_OFFSET = dt.timedelta(hours=2)
CLOCK_NOTE = "Sample analysis F6: device timestamps are local time (UTC+2) encoded as if UTC. Development setup."


# ------------------------------------------------------------------------------------------- history

def _earliest(record: dict) -> str | None:
    times = [rx.get("gwTime") or rx.get("nsTime") or rx.get("time") for rx in record.get("rxInfo") or []]
    times = [t for t in times if t] or [record.get("time")]
    times = [t for t in times if t]
    return min(times) if times else None


def _instant(text: str) -> dt.datetime:
    return dt.datetime.fromisoformat(text.replace("Z", "+00:00"))


def survey(directory: pathlib.Path, families: dict[str, str]) -> tuple[dict, dict]:
    """Per DevEUI: family, device name, first uplink, formats. Per format: first and last uplink."""
    devices: dict[str, dict] = {}
    spans: dict[str, list] = {}
    for path in sorted(directory.glob("*.jsonl")):
        eui, fmt, _ = path.name.split(".")
        if fmt not in FORMATS:
            continue
        family = next((f for prefix, f in families.items() if eui.lower().startswith(prefix.lower())), None)
        if family is None:
            raise SystemExit(f"no --family for {eui}")
        dev = devices.setdefault(eui.upper(), {"family": family, "names": set(), "first": None, "formats": set()})
        dev["formats"].add(fmt)
        for line in path.open(encoding="utf-8"):
            record = json.loads(line)
            name = record.get("deviceName") or (record.get("deviceInfo") or {}).get("deviceName")
            if name:
                dev["names"].add(name.strip())
            t = _earliest(record)
            if t is None:
                continue
            t = _instant(t)
            dev["first"] = min(dev["first"], t) if dev["first"] else t
            span = spans.setdefault(fmt, [t, t])
            span[0], span[1] = min(span[0], t), max(span[1], t)
    return devices, spans


def cutover(spans: dict) -> dt.datetime | None:
    if not all(f in spans for f in FORMATS):
        return None
    last_v3, first_v4 = spans["chirpstack_v3"][1], spans["chirpstack_v4"][0]
    if last_v3 >= first_v4:
        raise SystemExit(f"v3 and v4 histories overlap ({last_v3} >= {first_v4}): one cutover cannot serve every meter")
    return (last_v3 + (first_v4 - last_v3) / 2).replace(microsecond=0)


def day(t: dt.datetime) -> dt.datetime:
    return t.replace(hour=0, minute=0, second=0, microsecond=0)


# ------------------------------------------------------------------------------------------- catalog

def catalog(dsn: str, start: dt.datetime) -> dict[str, dict]:
    """Platform catalog, the approver user and clock conventions. Returns ids per family key."""
    out: dict[str, dict] = {}
    with psycopg.connect(dsn, autocommit=True) as c:
        one = lambda sql, *a: c.execute(sql, a).fetchone()  # noqa: E731
        org = one("SELECT id FROM tenancy.organization WHERE name = %s", ORG)
        if not org:
            raise SystemExit("run scripts/dev_seed.py first")
        org = org[0]
        for code, kind, unit, category in MEASUREMENT_TYPES:
            c.execute("INSERT INTO catalog.measurement_type (code, value_kind, canonical_unit, category) "
                      "VALUES (%s,%s,%s,%s) ON CONFLICT (code) DO NOTHING", (code, kind, unit, category))
        c.execute("INSERT INTO catalog.identity_namespace (code, identity_type, uniqueness_scope, normalization) "
                  "VALUES ('lorawan_dev_eui','dev_eui','global','upper_hex') ON CONFLICT (code) DO NOTHING")
        for key, fam in FAMILIES.items():
            row = one("SELECT m.id FROM catalog.manufacturer m JOIN tenancy.party p ON p.id = m.party_id "
                      "WHERE p.legal_name = %s AND m.organization_id IS NULL", fam["manufacturer"])
            if row:
                manu = row[0]
            else:
                party = one("INSERT INTO tenancy.party (party_kind, legal_name) VALUES ('company',%s) RETURNING id",
                            fam["manufacturer"])[0]
                manu = one("INSERT INTO catalog.manufacturer (party_id) VALUES (%s) RETURNING id", party)[0]
            c.execute("INSERT INTO catalog.communication_device_model (manufacturer_id, model_code, technology, "
                      "physical_integration, field_serviceable) VALUES (%s,%s,'lorawan','integrated',false) "
                      "ON CONFLICT (manufacturer_id, model_code) DO NOTHING", (manu, fam["comm_model"]))
            comm = one("SELECT id FROM catalog.communication_device_model WHERE manufacturer_id = %s AND model_code = %s",
                       manu, fam["comm_model"])[0]
            c.execute("INSERT INTO catalog.meter_model (manufacturer_id, model_code, integrated_comm_model_id) "
                      "VALUES (%s,%s,%s) ON CONFLICT (manufacturer_id, model_code) DO NOTHING", (manu, fam["meter_model"], comm))
            model = one("SELECT id FROM catalog.meter_model WHERE manufacturer_id = %s AND model_code = %s",
                        manu, fam["meter_model"])[0]
            for code, mtype, unit, decimals in fam["registers"]:
                c.execute("INSERT INTO catalog.meter_model_register (meter_model_id, register_code, measurement_type_id, unit, decimals) "
                          "SELECT %s, %s, id, %s, %s FROM catalog.measurement_type WHERE code = %s "
                          "ON CONFLICT (meter_model_id, register_code) DO NOTHING", (model, code, unit, decimals, mtype))
            if not one("SELECT 1 FROM catalog.clock_convention WHERE organization_id = %s AND meter_model_id = %s", org, model):
                c.execute("INSERT INTO catalog.clock_convention (organization_id, scope, meter_model_id, clock_source, convention, "
                          "utc_offset, basis, basis_note, valid_during) VALUES (%s,'meter_model',%s,'meter','fixed_offset',%s,"
                          "'inferred',%s,tstzrange(%s,NULL))", (org, model, CLOCK_OFFSET, CLOCK_NOTE, start))
            out[key] = {"manufacturer_id": str(manu), "meter_model_id": str(model)}

        role = one("SELECT id FROM tenancy.role WHERE code = 'decoder_approver' AND organization_id IS NULL")
        if not role:
            role = one("INSERT INTO tenancy.role (code, name) VALUES ('decoder_approver','Decoder approver') RETURNING id")
            c.execute("INSERT INTO tenancy.role_permission SELECT %s, id FROM tenancy.permission WHERE code = 'decoder.approve'",
                      (role[0],))
        if not one("SELECT 1 FROM tenancy.app_user WHERE identity_provider = 'dev' AND identity_provider_subject = 'approver'"):
            user = one("INSERT INTO tenancy.app_user (identity_provider, identity_provider_subject, email, display_name, status) "
                       "VALUES ('dev','approver','approver@demo.invalid','Demo Approver','active') RETURNING id")[0]
            m = one("INSERT INTO tenancy.membership (organization_id, user_id, status, valid_during) "
                    "VALUES (%s,%s,'active',tstzrange(now(), NULL)) RETURNING id", org, user)[0]
            c.execute("INSERT INTO tenancy.membership_role VALUES (%s,%s,%s)", (org, m, role[0]))
    return out


# ------------------------------------------------------------------------------------------- API

class Api:
    """A signed-in development session against the running API."""

    def __init__(self, base: str, subject: str):
        self.base = base.rstrip("/")
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self.call("GET", "/api/auth/config")                       # sets the CSRF cookie
        self.call("POST", "/api/auth/dev-login", {"identity_provider": "dev", "subject": subject})

    def call(self, method: str, path: str, body: dict | None = None, ok: tuple = ()) -> dict:
        csrf = next((c.value for c in self.jar if c.name == "mdms_csrf"), "")
        req = urllib.request.Request(self.base + path, method=method,
                                     data=json.dumps(body, default=str).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json", "X-CSRF-Token": csrf})
        try:
            with self.opener.open(req) as r:
                return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")
            if e.code in ok:
                return {"_status": e.code, "_detail": detail}
            raise SystemExit(f"{method} {path} -> {e.code}: {detail}") from None


def decoders(admin: Api, approver: Api, ids: dict, start: dt.datetime, wanted: set[str]) -> None:
    existing = {d["key"]: d for d in admin.call("GET", "/api/decoders")["decoders"]}
    for key in sorted(wanted):
        fam = FAMILIES[key]
        document = json.loads((EXAMPLES / "examples" / fam["definition"]).read_text(encoding="utf-8"))
        vectors = json.loads((EXAMPLES / "test-vectors" / fam["vectors"]).read_text(encoding="utf-8"))
        # The stored version number must be MAJOR.MINOR.PATCH; the example marks itself "-example".
        document["version"] = document["version"].split("-")[0]
        dkey = document["definition"]["key"]
        if dkey in existing:
            did = existing[dkey]["id"]
        else:
            did = admin.call("POST", "/api/decoders", {
                "key": dkey, "name": document["definition"]["name"], "manufacturer_id": ids[key]["manufacturer_id"],
                "payload_protocol_key": document["definition"]["payload_protocol"]["key"],
                "description": "Development setup from the repository's example definition and test vectors."})["id"]
        detail = admin.call("GET", f"/api/decoders/{did}")
        if not detail["newest_frozen_suite_id"]:
            cases = []
            for vec in vectors["vectors"]:
                cid = admin.call("POST", f"/api/decoders/{did}/test-cases",
                                 {"vector": vec, "source_kind": "sample_record"})["id"]
                admin.call("POST", f"/api/decoder-test-cases/{cid}/freeze")
                cases.append(cid)
            admin.call("POST", f"/api/decoders/{did}/suites", {"case_ids": cases})
        version = next((v for v in detail["versions"] if v["version"] == document["version"]), None)
        vid = version["id"] if version else admin.call("POST", f"/api/decoders/{did}/versions", {"document": document})["id"]
        status = version["status"] if version else "draft"
        if status == "draft":
            run = admin.call("POST", f"/api/decoder-versions/{vid}/runs", {})
            if run["outcome"] != "passed":
                failed = [r for r in run["results"] if not r["passed"]]
                raise SystemExit(f"{dkey}: test run failed: {json.dumps(failed)[:2000]}")
            admin.call("POST", f"/api/decoder-versions/{vid}/transition", {"to": "tested", "run_id": run["id"]})
            status = "tested"
        if status == "tested":
            for o in approver.call("GET", f"/api/decoder-versions/{vid}")["inferred_register_outputs"]:
                if not o["approved_by_name"] and (o["frame_id"], o["output_from"]) in APPROVED_FIELDS:
                    approver.call("POST", f"/api/decoder-versions/{vid}/field-approvals", {
                        "frame_id": o["frame_id"], "output_from": o["output_from"],
                        "reason": "Approved by the product owner on 2026-12-23 (D-86)."})
                elif not o["approved_by_name"]:
                    raise SystemExit(f"{dkey}: inferred register output {o['frame_id']}/{o['output_from']} needs a "
                                     "product-owner decision (D-77); this script only records those already taken")
            approver.call("POST", f"/api/decoder-versions/{vid}/transition",
                          {"to": "approved", "reason": "Development setup (I2)."})
        model = ids[key]["meter_model_id"]
        assigned = any(a["decoder_version_id"] == vid and a["meter_model_key"] == model and a["valid_to"] is None
                       for a in admin.call("GET", f"/api/decoders/{did}")["assignments"])
        if not assigned:
            admin.call("POST", f"/api/decoder-versions/{vid}/assignments",
                       {"meter_model_id": model, "selector_key": "*", "valid_from": start.isoformat(),
                        "reason": "Development setup (I2): from the start of the imported history."})
        print(f"decoder {dkey} {document['version']}: approved and assigned to {FAMILIES[key]['meter_model']}")


def integrations(admin: Api, spans: dict, switch: dt.datetime | None) -> dict[str, str]:
    existing = {i["integration_type"]: i for i in admin.call("GET", "/api/integrations")["integrations"]}
    out = {}
    for fmt in FORMATS:
        if fmt not in spans:
            continue
        if fmt in existing:
            out[fmt] = existing[fmt]["id"]
            continue
        label = {"chirpstack_v3": "ChirpStack v3", "chirpstack_v4": "ChirpStack v4"}[fmt]
        if switch:
            label += f" (until {switch:%Y-%m-%d})" if fmt == "chirpstack_v3" else f" (from {switch:%Y-%m-%d})"
        out[fmt] = admin.call("POST", "/api/integrations", {"name": label, "integration_type": fmt})["id"]
        print(f"integration {label}")
    return out


def meters(admin: Api, devices: dict, ids: dict, integ: dict, switch: dt.datetime | None) -> None:
    regs = {fmt: {r["external_device_ref"]: r for r in admin.call(
                "GET", f"/api/integrations/{iid}/registrations?include_closed=true")["registrations"]}
            for fmt, iid in integ.items()}
    counts = {"registered": 0, "duplicate_own": 0}
    for eui, dev in sorted(devices.items()):
        # The device name carries the meter's printed number; exports differ only in letter case, so the
        # upper-case spelling is taken, and letters in front of the digits are not part of the number (D-91).
        name = sorted(dev["names"], key=lambda n: (n != n.upper(), n))[0] if dev["names"] else eui
        name = meter_number(name)
        custody_from = day(dev["first"])
        result = admin.call("POST", "/api/meters", {
            "model_id": ids[dev["family"]]["meter_model_id"], "serial": name, "meter_number": name,
            "custody_from": custody_from.isoformat(), "identities": [{"namespace": "lorawan_dev_eui", "value": eui}],
            "registration_reference": "development setup (I2)"})
        if result["outcome"] not in counts:
            raise SystemExit(f"{eui}: {result}")
        counts[result["outcome"]] += 1
        identity = next(i for d in admin.call("GET", f"/api/meters/{result['meter_id']}")["devices"]
                        for i in d["identities"] if i["namespace"] == "lorawan_dev_eui" and i["value"] == eui)
        for fmt in sorted(dev["formats"]):
            existing = regs[fmt].get(eui)
            if fmt == "chirpstack_v4":
                valid_from = max(custody_from, switch) if switch else custody_from
            else:
                valid_from = custody_from
            if existing is None:
                rid = admin.call("POST", f"/api/integrations/{integ[fmt]}/registrations", {
                    "device_identity_id": identity["id"], "external_device_ref": eui,
                    "valid_from": valid_from.isoformat()})["id"]
                existing = {"id": rid, "valid_until": None}
            if fmt == "chirpstack_v3" and switch and existing["valid_until"] is None:
                admin.call("POST", f"/api/registrations/{existing['id']}/close", {
                    "reason": "The network server moved to ChirpStack v4.", "at": switch.isoformat()})
    print(f"meters: {counts['registered']} registered, {counts['duplicate_own']} already registered")


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("owner_dsn")
    p.add_argument("distilled_dir", type=pathlib.Path, nargs="?")
    p.add_argument("--catalog-only", action="store_true", help="only the catalog and the approved decoders")
    p.add_argument("--family", action="append", default=[], metavar="PREFIX=KEY",
                   help=f"DevEUI prefix and family key ({', '.join(FAMILIES)})")
    p.add_argument("--api", default="http://localhost:8000")
    a = p.parse_args(argv)
    if a.catalog_only:
        ids = catalog(a.owner_dsn, CATALOG_START)
        decoders(Api(a.api, "admin"), Api(a.api, "approver"), ids, CATALOG_START, set(FAMILIES))
        return 0
    if not a.distilled_dir or not a.family:
        p.error("DISTILLED_DIR and --family are needed, or --catalog-only")
    families = dict(f.split("=", 1) for f in a.family)
    if bad := set(families.values()) - FAMILIES.keys():
        p.error(f"unknown family keys {sorted(bad)}")

    devices, spans = survey(a.distilled_dir, families)
    if not devices:
        p.error("no distilled files found")
    switch = cutover(spans)
    start = day(min(d["first"] for d in devices.values()))
    print(f"{len(devices)} devices; history from {start:%Y-%m-%d}; "
          + (f"v3 to v4 at {switch.isoformat()}" if switch else "one envelope format"))

    ids = catalog(a.owner_dsn, start)
    admin, approver = Api(a.api, "admin"), Api(a.api, "approver")
    decoders(admin, approver, ids, start, {d["family"] for d in devices.values()})
    integ = integrations(admin, spans, switch)
    meters(admin, devices, ids, integ, switch)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
