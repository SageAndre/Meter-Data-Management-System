"""History uploads: a person adds exported uplink histories, and the meters, their messages and the gateways that
heard them are filled in from the files.

Reading a file (``store``) turns the export into the envelopes the network server delivered
(``mdms.intake.distill``), registers them as history files (``mdms.intake.imports``, one per envelope format)
and records which devices and gateways the file holds. Processing it (``process_upload``) finds or registers
each device's meter, then sends every message down the path a live one takes. Both can be repeated: the same file
is recognised, and a message that is already here is counted as a duplicate.

Which meter model a device is cannot be read from a file. A person says it once per kind of device (the network
server's application and the first six characters of the DevEUI); until then its files wait. Nothing here knows
any supplier.
"""

from __future__ import annotations

import collections
import datetime as dt
import hashlib
import json
import pathlib
import re
from decimal import Decimal, InvalidOperation

import psycopg
from psycopg.types.json import Jsonb

from mdms.intake import adapters, distill, imports
from mdms.intake.message import Lookups
from mdms.intake.processing import process

NAMESPACE = "lorawan_dev_eui"
MAX_BYTES = imports.MAX_BYTES
FORMAT_NAMES = {"chirpstack_v3": "Uploaded history (ChirpStack v3)", "chirpstack_v4": "Uploaded history (ChirpStack v4)"}
BATCH = 200
_EUI = re.compile(r"^[0-9A-F]{16}$")


class UploadRefused(ValueError):
    """The file cannot be used (nothing is stored)."""


# ------------------------------------------------------------------------------------------ reading a file

def read_records(data: bytes) -> list:
    """The records of a file: one JSON list, or one JSON object per line."""
    if not data.strip():
        raise UploadRefused("empty_file")
    if len(data) > MAX_BYTES:
        raise UploadRefused("file_too_large")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise UploadRefused("not_utf8") from None
    try:
        if text.lstrip().startswith("["):
            records = json.loads(text)
        else:
            records = [json.loads(line) for line in text.splitlines() if line.strip()]
    except (json.JSONDecodeError, RecursionError):
        raise UploadRefused("not_json") from None
    if not records:
        raise UploadRefused("empty_file")
    return records


def _coordinates(location) -> tuple[Decimal, Decimal] | None:
    if not isinstance(location, dict):
        return None
    try:
        lat, lon = (round(Decimal(str(location[k])), 6) for k in ("latitude", "longitude"))
    except (KeyError, InvalidOperation):
        return None
    if not (abs(lat) <= 90 and abs(lon) <= 180) or (lat == 0 and lon == 0):     # 0, 0: a gateway without a position
        return None
    return lat, lon


def _text(value) -> str | None:
    return value.strip()[:200] or None if isinstance(value, str) else None


def read(data: bytes) -> dict:
    """What a file holds: envelopes per format in time order, devices, gateways, and what could not be read."""
    report = distill.Report()
    parts, devices, gateways = collections.defaultdict(list), {}, {}
    problems = collections.Counter()
    records = read_records(data)
    for raw in records:
        if not isinstance(raw, dict):
            problems["not_an_uplink"] += 1
            continue
        try:
            fmt, envelope = distill.distil_record(raw, report)
            line = json.dumps(envelope, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
            delivery = adapters.parse(fmt, line)
        except (distill.DistillError, AttributeError, TypeError, ValueError):
            problems["not_an_uplink"] += 1
            continue
        message = delivery.messages[0] if delivery.parse_status == "ok" and delivery.messages else None
        at = imports.received_time(delivery) if message else None
        ref = str(message["external_device_ref"]) if message else ""
        if not _EUI.match(ref):
            problems["no_device"] += 1
            continue
        if at is None:
            problems["no_time"] += 1
            continue
        parts[fmt].append((at, line))
        info = envelope.get("deviceInfo") or {} if fmt == "chirpstack_v4" else envelope
        d = devices.setdefault(ref, {"name": None, "group": "", "formats": {}, "named_at": None})
        f = d["formats"].setdefault(fmt, {"messages": 0, "first": at, "last": at})
        f["messages"] += 1
        f["first"], f["last"] = min(f["first"], at), max(f["last"], at)
        if d["named_at"] is None or at >= d["named_at"]:                            # the newest message names it
            d["named_at"], d["name"] = at, _text(info.get("deviceName")) or d["name"]
            d["group"] = _text(info.get("applicationName")) or d["group"]
        for rx in envelope.get("rxInfo") or []:
            gw = _text(rx.get("gatewayId") or rx.get("gatewayID")) if isinstance(rx, dict) else None
            if gw is None:
                continue
            g = gateways.setdefault(gw, {"name": None, "at": None, "last": at, "receptions": 0})
            g["receptions"] += 1
            g["last"] = max(g["last"], at)
            g["name"] = g["name"] or _text(rx.get("name")) or _text((rx.get("metadata") or {}).get("gateway_name"))
            g["at"] = _coordinates(rx.get("location")) or g["at"]
    if not devices:
        raise UploadRefused("no_uplinks")
    for lines in parts.values():
        lines.sort(key=lambda x: x[0])
    return {"parts": parts, "devices": devices, "gateways": gateways, "total": len(records),
            "unreadable": sum(problems.values()),
            "report": {"unreadable": dict(problems), "removed_keys": report.as_dict()["removed_keys"]}}


# ------------------------------------------------------------------------------------------ keeping it

def _integration(conn, fmt: str):
    """Where uploaded messages of this format belong: the integration that carries that format here, or one made
    for uploads when there is none or more than one."""
    rows = conn.execute("SELECT id, config FROM ingest.integration WHERE integration_type = %s AND status = 'active' "
                        "ORDER BY id", (fmt,)).fetchall()
    made = [r for r in rows if (r["config"] or {}).get("history_uploads")]
    if made or len(rows) == 1:
        return (made or rows)[0]["id"]
    return conn.execute("SELECT ingest.create_integration(%s, %s, %s) AS id",
                        (fmt, FORMAT_NAMES[fmt], Jsonb({"history_uploads": True, "duplicate_correlation": True}))).fetchone()["id"]


def allowed(conn) -> bool:
    return conn.execute("SELECT tenancy.has_permission('import.run') AND tenancy.has_permission('meter.register') "
                        "AND tenancy.has_permission('integration.manage') AS ok").fetchone()["ok"]


def store(conn, object_store, file_name: str, data: bytes) -> dict:
    """Keep an uploaded file and what it holds (conn: mdms_app with a verified session). Returns {id, duplicate}."""
    if not allowed(conn):
        raise PermissionError("not_allowed")
    if object_store is None:
        raise UploadRefused("storage_not_configured")
    digest = hashlib.sha256(data).digest()
    held = "SELECT id FROM ingest.history_upload WHERE sha256 = %s"
    if existing := conn.execute(held, (digest,)).fetchone():
        return {"id": existing["id"], "duplicate": True}
    found = read(data)
    org = conn.execute("SELECT tenancy.current_org() AS o").fetchone()["o"]
    # Two files at once would both make the integration, or the same kind of device.
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended('history_upload:' || %s, 0))", (str(org),))
    if existing := conn.execute(held, (digest,)).fetchone():
        return {"id": existing["id"], "duplicate": True}
    key = f"org/{org}/uploads/{digest.hex()}.json"
    object_store.put(key, data, "application/json")
    name = pathlib.PurePath(file_name.replace("\\", "/")).name[:200] or "upload.json"
    upload = conn.execute(
        "INSERT INTO ingest.history_upload (organization_id, file_name, sha256, byte_size, storage_uri, records_total, "
        "records_unreadable, report) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
        (org, name, digest, len(data), key, found["total"], found["unreadable"], Jsonb(found["report"]))).fetchone()["id"]
    for fmt, lines in sorted(found["parts"].items()):
        part = imports.register(conn, object_store, _integration(conn, fmt), f"{pathlib.PurePath(name).stem}.{fmt}.jsonl",
                                b"\n".join(line for _, line in lines) + b"\n")
        conn.execute("INSERT INTO ingest.history_upload_part VALUES (%s,%s,%s)", (org, upload, part["id"]))
    for ref, d in sorted(found["devices"].items()):
        kind = conn.execute("INSERT INTO ingest.device_kind (organization_id, source_group, device_prefix) VALUES (%s,%s,%s) "
                            "ON CONFLICT (organization_id, source_group, device_prefix) DO NOTHING RETURNING id",
                            (org, d["group"], ref[:6])).fetchone() \
            or conn.execute("SELECT id FROM ingest.device_kind WHERE source_group = %s AND device_prefix = %s",
                            (d["group"], ref[:6])).fetchone()
        f = d["formats"]
        conn.execute("INSERT INTO ingest.history_upload_device (organization_id, upload_id, external_device_ref, device_name, "
                     "kind_id, formats, messages, first_at, last_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                     (org, upload, ref, d["name"], kind["id"],
                      Jsonb({k: {"messages": v["messages"], "first": v["first"].isoformat(), "last": v["last"].isoformat()}
                             for k, v in f.items()}),
                      sum(v["messages"] for v in f.values()), min(v["first"] for v in f.values()), max(v["last"] for v in f.values())))
    for ref, g in sorted(found["gateways"].items()):
        lat, lon = g["at"] or (None, None)
        conn.execute("INSERT INTO ingest.history_upload_gateway VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                     (org, upload, ref, g["name"], lat, lon, g["receptions"], g["last"]))
    conn.execute("SELECT audit.write('history_upload.add', 'ingest', 'history_upload', %s, %s)",
                 (upload, Jsonb({"file": name, "messages": found["total"], "devices": len(found["devices"])})))
    return {"id": upload, "duplicate": False}


# ------------------------------------------------------------------------------------------ meters and gateways

def serial_of(name: str | None, ref: str, digits_only: bool) -> str:
    """The serial a device's name carries: its digits (leading zeros kept) when there are enough of them to be a
    serial, else the name itself; a device without a name goes by its DevEUI."""
    name = (name or "").strip()
    digits = re.sub(r"\D", "", name)
    return digits if digits_only and len(digits) >= 6 else name or ref


def _known_meter(conn, ref: str, serial: str) -> tuple[dict | None, bool]:
    """The meter this device is on, or a meter registered here under its serial or number; and whether the
    device itself was known."""
    row = conn.execute(
        "SELECT l.meter_id AS id, m.model_id FROM registry.device_identity i JOIN catalog.identity_namespace n ON n.id = i.namespace_id "
        "JOIN registry.meter_communication_link l ON l.communication_device_id = i.communication_device_id AND l.superseded_by IS NULL "
        "JOIN registry.meter m ON m.id = l.meter_id "
        "WHERE n.code = %s AND i.identity_value = %s ORDER BY upper(l.valid_during) DESC NULLS FIRST, lower(l.valid_during) DESC LIMIT 1",
        (NAMESPACE, ref)).fetchone()
    if row:
        return row, True
    rows = conn.execute(
        "SELECT DISTINCT m.id, m.model_id FROM registry.meter_custody c JOIN registry.meter m ON m.id = c.meter_id "
        "WHERE c.valid_during @> now() AND (upper(m.manufacturer_serial_normalized) = upper(%s) OR upper(c.meter_number) = upper(%s))",
        (serial, serial)).fetchall()
    if len(rows) > 1:
        raise _Problem("serial_ambiguous")
    return (rows[0] if rows else None), False


class _Problem(Exception):
    """This device cannot be matched to a meter; its messages are still kept."""


def _day(t: dt.datetime) -> dt.datetime:
    return t.astimezone(dt.timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)


def _device(conn, dev: dict, integrations: dict[str, object], file_name: str) -> tuple[str, object, str | None]:
    """Find or register one device's meter, reaching back to its first message and registered at the
    integrations its messages came through. Returns (outcome, meter id, note)."""
    ref, start = dev["external_device_ref"], _day(dev["first_at"])
    serial = serial_of(dev["device_name"], ref, dev["digits_only"])
    meter, device_known = _known_meter(conn, ref, serial)
    outcome, note = "matched", None
    if meter is None:
        r = conn.execute("SELECT registry.register_meter(%s, %s, %s, %s, 'registration_file', %s, NULL, NULL, %s) AS r",
                         (dev["meter_model_id"], serial, serial, start, file_name,
                          Jsonb([{"namespace": NAMESPACE, "value": ref}]))).fetchone()["r"]
        if r["outcome"] != "registered":
            raise _Problem("registered_elsewhere")
        outcome, meter_id = "created", r["meter_id"]
    else:
        meter_id = meter["id"]
        if not device_known:
            conn.execute("SELECT registry.identify_meter_device(%s, %s, %s)", (meter_id, NAMESPACE, ref))
        if meter["model_id"] != dev["meter_model_id"]:
            note = "other_model"
        conn.execute("SELECT registry.extend_meter_back(%s, %s, %s)", (meter_id, start, f"Messages from this time are in {file_name}"))
    identity = conn.execute("SELECT i.id FROM registry.device_identity i JOIN catalog.identity_namespace n ON n.id = i.namespace_id "
                            "WHERE n.code = %s AND i.identity_value = %s AND i.valid_during @> %s::timestamptz",
                            (NAMESPACE, ref, start)).fetchone()
    for fmt in dev["formats"]:
        if not conn.execute("SELECT 1 FROM ingest.integration_registration WHERE integration_id = %s AND external_device_ref = %s",
                            (integrations[fmt], ref)).fetchone():
            conn.execute("SELECT ingest.register_device(%s, %s, %s, %s)", (integrations[fmt], identity["id"], ref, start))
    return outcome, meter_id, note


def prepare(conn, upload_id) -> list[dict] | None:
    """Everything a file's messages need before they are processed: meters, registrations and gateway places.
    Returns the file's parts, or None while a kind of device in it has no meter model."""
    # One file at a time decides about meters, so two files of one device never make two meters. Taken
    # before reading, so a second run of the same file sees what the first one decided.
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended('history_upload:' || tenancy.current_org()::text, 0))")
    devices = conn.execute(
        "SELECT d.*, k.meter_model_id, k.digits_only, u.file_name FROM ingest.history_upload_device d JOIN ingest.device_kind k ON k.id = d.kind_id "
        "JOIN ingest.history_upload u ON u.id = d.upload_id WHERE d.upload_id = %s ORDER BY d.external_device_ref", (upload_id,)).fetchall()
    if not devices or any(d["meter_model_id"] is None for d in devices):
        return None
    parts = conn.execute("SELECT f.id, f.integration_id, f.format FROM ingest.history_upload_part p JOIN ingest.import_file f "
                         "ON f.id = p.import_file_id WHERE p.upload_id = %s ORDER BY f.format", (upload_id,)).fetchall()
    integrations = {p["format"]: p["integration_id"] for p in parts}
    for d in devices:
        if d["outcome"] in ("created", "matched"):
            continue
        meter = None
        try:
            with conn.transaction():
                outcome, meter, note = _device(conn, d, integrations, d["file_name"])
        except _Problem as exc:
            outcome, note = "problem", str(exc)
        except (psycopg.IntegrityError, psycopg.errors.RaiseException) as exc:
            # The database's own refusal, by its code; anything else (a lost connection, a fault) is raised.
            text = exc.diag.message_primary or ""
            outcome, note = "problem", text.split(":", 1)[0] if re.match(r"^[a-z_]+(:|$)", text) else "conflicts_with_records"
        conn.execute("UPDATE ingest.history_upload_device SET outcome = %s, meter_id = %s, problem = %s "
                     "WHERE upload_id = %s AND external_device_ref = %s", (outcome, meter, note, upload_id, d["external_device_ref"]))
    # A gateway without a place gets the one the network server reported, never over an entry that exists.
    conn.execute(
        "INSERT INTO client.gateway_place (organization_id, gateway_ref, name, latitude, longitude, captured_at, captured_by, "
        "capture_method, recorded_by) SELECT g.organization_id, g.gateway_ref, g.name, g.latitude, g.longitude, least(g.last_at, now()), "
        "'Network server', 'network_server', tenancy.current_user_id() FROM ingest.history_upload_gateway g "
        "WHERE g.upload_id = %s AND g.latitude IS NOT NULL "
        "AND NOT EXISTS (SELECT 1 FROM client.gateway_place p WHERE p.gateway_ref = g.gateway_ref) ON CONFLICT DO NOTHING", (upload_id,))
    return parts


# ------------------------------------------------------------------------------------------ processing

UNDECODED = """
      FROM ingest.history_upload_part p
      JOIN ingest.import_record ir ON ir.import_file_id = p.import_file_id AND ir.outcome = 'accepted'
      JOIN ingest.integration_delivery d ON d.import_record_id = ir.id
      JOIN ingest.raw_message m ON m.delivery_id = d.id AND m.received_at = d.received_at
     WHERE p.upload_id = %s AND NOT EXISTS (SELECT 1 FROM decoding.decoded_message x WHERE x.raw_message_id = m.id
                                               AND x.raw_message_received_at = m.received_at AND x.is_current)"""


def process_upload(open_tx: imports.OpenTx, upload_id) -> bool:
    """Do everything still to do for an upload: meters, pending messages, and messages that had no decoder when
    they came in and may have one now. False while it waits for a meter model."""
    with open_tx() as conn:
        parts = prepare(conn, upload_id)
        waiting = [r["id"] for r in conn.execute("SELECT m.id" + UNDECODED, (upload_id,))] if parts else []
    if parts is None:
        return False
    for i in range(0, len(waiting), BATCH):
        with open_tx() as conn:
            imports.reuse_plans(conn)
            look = Lookups(conn)
            for m in conn.execute("SELECT id, received_at FROM ingest.raw_message WHERE id = ANY(%s) ORDER BY received_at, id",
                                  (waiting[i:i + BATCH],)).fetchall():
                process(conn, m["id"], m["received_at"], look)
    for part in parts:
        imports.process_file(open_tx, part["id"])
    return True
