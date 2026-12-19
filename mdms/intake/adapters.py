"""Network-server envelope adapters (spec layer 1).

One adapter per envelope format (D-34). An adapter stores nothing itself: it turns one envelope
into the arguments of ingest.record_delivery. It extracts payload bytes, fPort, device identity,
frame counter, gateway receptions and network times. It never interprets payload bytes and never
uses the network server's own decoded `object` as evidence (the full envelope is kept as received).
"""

from __future__ import annotations

import base64
import binascii
import datetime as dt
import hashlib
import itertools
import json
from dataclasses import dataclass, field
from typing import Any, Callable

MAX_PAYLOAD = 512


class EnvelopeError(ValueError):
    """The envelope cannot be read at all (it is still stored, as not_json or malformed)."""


@dataclass
class Delivery:
    """Arguments for ingest.record_delivery."""

    envelope_raw: bytes
    envelope_format: str
    envelope_json: Any | None
    parse_status: str  # ok | not_json | malformed
    transport_message_id: str | None
    messages: list[dict] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


def _instant(value: Any) -> str | None:
    """ISO-8601 instant in UTC, or None. Fractions beyond microseconds are cut (not rounded)."""
    if not isinstance(value, str) or not value:
        return None
    text = value.strip().replace("Z", "+00:00")
    if "." in text:
        head, rest = text.split(".", 1)
        digits = "".join(itertools.takewhile(str.isdigit, rest))
        text = head + "." + digits[:6] + rest[len(digits):]
    try:
        parsed = dt.datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(dt.timezone.utc).isoformat().replace("+00:00", "Z")


def _int(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value)
    return None


def _number_text(value: Any) -> str | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return repr(value) if isinstance(value, float) else str(value)
    if isinstance(value, str):
        try:
            float(value)
        except ValueError:
            return None
        return value
    return None


def _dev_eui(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if len(text) == 16 and all(c in "0123456789abcdefABCDEF" for c in text):
        return text.upper()
    try:  # some exports carry it base64-encoded
        raw = base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        return None
    return raw.hex().upper() if len(raw) == 8 else None


def _payload(data: Any) -> dict:
    if data is None:
        return {"payload_status": "unavailable"}
    if not isinstance(data, str):
        return {"payload_status": "malformed"}
    try:
        raw = base64.b64decode(data, validate=True)
    except (binascii.Error, ValueError):
        return {"payload_status": "malformed"}
    if not raw:
        return {"payload_status": "empty", "payload_hex": ""}
    if len(raw) > MAX_PAYLOAD:
        # Never truncated: the length and hash are kept and the envelope holds the bytes.
        return {"payload_status": "oversize", "payload_length": len(raw),
                "payload_sha256_hex": hashlib.sha256(raw).hexdigest()}
    return {"payload_status": "normal", "payload_hex": raw.hex()}


def _reception(rx: dict, gateway_key: tuple[str, ...], time_key: tuple[str, ...],
               snr_key: tuple[str, ...], frequency: int | None, data_rate: str | None) -> dict:
    def first(keys):
        return next((rx[k] for k in keys if rx.get(k) not in (None, "")), None)

    return {
        "gateway_ref": str(first(gateway_key) or "unknown"),
        "gateway_time": _instant(first(time_key)),
        "rssi": _int(rx.get("rssi")),
        "snr": _number_text(first(snr_key)),
        "frequency_hz": frequency,
        "data_rate": data_rate,
        "channel": _int(rx.get("channel")),
    }


def _message(adapter: str, version: str, device: str | None, body: dict, receptions: list[dict],
             network_time: str | None) -> dict:
    msg = {
        "ordinal": 0,
        "external_device_ref": device or "unknown",
        "fport": _int(body.get("fPort")),
        "frame_counter": _int(body.get("fCnt")),
        "network_time": network_time,
        "confirmed_uplink": body.get("confirmed") if isinstance(body.get("confirmed"), bool) else None,
        "adapter_version": f"{adapter}/{version}",
        "receptions": receptions,
    }
    msg.update(_payload(body.get("data")))
    if device is None:
        msg["adapter_note"] = "device identity missing or unreadable in the envelope"
    return msg


ADAPTER_VERSION = "1.0.0"


def chirpstack_v3(body: dict) -> tuple[str | None, list[dict]]:
    """ChirpStack v3 application-server uplink event."""
    tx = body.get("txInfo") or {}
    frequency = _int(tx.get("frequency"))
    dr = tx.get("dr")
    data_rate = None if dr is None else f"DR{dr}"
    receptions = [
        _reception(rx, ("gatewayID",), ("time",), ("loRaSNR",), frequency, data_rate)
        for rx in body.get("rxInfo") or [] if isinstance(rx, dict)
    ]
    device = _dev_eui(body.get("devEUI"))
    # v3 events carry no network-server time of their own and no per-uplink transport id.
    return None, [_message("chirpstack_v3", ADAPTER_VERSION, device, body, receptions, None)]


def chirpstack_v4(body: dict) -> tuple[str | None, list[dict]]:
    """ChirpStack v4 integration uplink event."""
    tx = body.get("txInfo") or {}
    frequency = _int(tx.get("frequency"))
    lora = ((tx.get("modulation") or {}).get("lora")) or {}
    if lora:
        data_rate = f"SF{lora.get('spreadingFactor')}BW{(_int(lora.get('bandwidth')) or 0) // 1000}"
    else:
        data_rate = None if body.get("dr") is None else f"DR{body.get('dr')}"
    receptions = [
        _reception(rx, ("gatewayId",), ("gwTime", "time"), ("snr",), frequency, data_rate)
        for rx in body.get("rxInfo") or [] if isinstance(rx, dict)
    ]
    device = _dev_eui((body.get("deviceInfo") or {}).get("devEui"))
    transport = body.get("deduplicationId")
    msg = _message("chirpstack_v4", ADAPTER_VERSION, device, body, receptions, _instant(body.get("time")))
    return (str(transport) if transport else None), [msg]


ADAPTERS: dict[str, Callable[[dict], tuple[str | None, list[dict]]]] = {
    "chirpstack_v3": chirpstack_v3,
    "chirpstack_v4": chirpstack_v4,
}


def parse(integration_type: str, envelope_raw: bytes) -> Delivery:
    """Turn raw envelope bytes into a Delivery. Unreadable envelopes are still stored."""
    adapter = ADAPTERS.get(integration_type)
    if adapter is None:
        raise EnvelopeError(f"no adapter for integration type {integration_type!r}")
    try:
        body = json.loads(envelope_raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return Delivery(envelope_raw, integration_type, None, "not_json", None, [], ["envelope is not JSON"])
    if not isinstance(body, dict):
        return Delivery(envelope_raw, integration_type, body, "malformed", None, [], ["envelope is not an object"])
    transport, messages = adapter(body)
    problems = [m["adapter_note"] for m in messages if m.get("adapter_note")]
    return Delivery(envelope_raw, integration_type, body, "ok", transport, messages, problems)


def record(conn, integration_id, received_at: dt.datetime, delivery: Delivery, import_record_id=None):
    """Store a delivery through ingest.record_delivery (runs as mdms_ingest)."""
    from psycopg.types.json import Jsonb

    row = conn.execute(
        "SELECT ingest.record_delivery(%s,%s,%s,%s,%s,%s,%s,%s,%s) AS id",
        (integration_id, received_at, delivery.transport_message_id, delivery.envelope_raw,
         delivery.envelope_format, Jsonb(delivery.envelope_json) if delivery.envelope_json is not None else None,
         delivery.parse_status, Jsonb(delivery.messages), import_record_id),
    ).fetchone()
    return row["id"] if isinstance(row, dict) else row[0]
