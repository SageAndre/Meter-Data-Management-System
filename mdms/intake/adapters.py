"""Network-server envelope adapters (spec layer 1).

One adapter class per envelope format (D-34). An adapter stores nothing itself: it turns one envelope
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
from typing import Any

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


class NetworkServerAdapter:
    """Reads one network server's uplink envelopes. A new format is a new subclass, listed in ``ADAPTERS``: it names
    the format and says where that format keeps each fact; reading and checking the values is shared."""

    format: str                          # the integration type, also stored as the envelope format
    label: str                           # the format's name for people
    version = "1.0.0"
    gateway_keys: tuple[str, ...]        # where a reception keeps its gateway, time and signal: the first present counts
    time_keys: tuple[str, ...]
    snr_keys: tuple[str, ...]

    def parse(self, envelope_raw: bytes) -> Delivery:
        """Turn raw envelope bytes into a Delivery. Unreadable envelopes are still stored."""
        try:
            body = json.loads(envelope_raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return Delivery(envelope_raw, self.format, None, "not_json", None, [], ["envelope is not JSON"])
        if not isinstance(body, dict):
            return Delivery(envelope_raw, self.format, body, "malformed", None, [], ["envelope is not an object"])
        message = self._message(body)
        problems = [message["adapter_note"]] if message.get("adapter_note") else []
        return Delivery(envelope_raw, self.format, body, "ok", self.transport_id(body), [message], problems)

    # What each format says differently.

    def device_info(self, body: dict) -> dict:
        """The part of the envelope that describes the device (its identity, name and application)."""
        raise NotImplementedError

    def device_ref(self, body: dict) -> str | None:
        raise NotImplementedError

    def data_rate(self, body: dict, tx: dict) -> str | None:
        raise NotImplementedError

    def transport_id(self, body: dict) -> str | None:
        """The network server's own id for this uplink, if it gives one."""
        return None

    def network_time(self, body: dict) -> str | None:
        """The network server's own time for this uplink, if it gives one."""
        return None

    # Shared.

    def _message(self, body: dict) -> dict:
        tx = body.get("txInfo") or {}
        frequency, data_rate = _int(tx.get("frequency")), self.data_rate(body, tx)
        device = self.device_ref(body)
        msg = {
            "ordinal": 0,
            "external_device_ref": device or "unknown",
            "fport": _int(body.get("fPort")),
            "frame_counter": _int(body.get("fCnt")),
            "network_time": self.network_time(body),
            "confirmed_uplink": body.get("confirmed") if isinstance(body.get("confirmed"), bool) else None,
            "adapter_version": f"{self.format}/{self.version}",
            "receptions": [self._reception(rx, frequency, data_rate) for rx in body.get("rxInfo") or []
                           if isinstance(rx, dict)],
        }
        msg.update(_payload(body.get("data")))
        if device is None:
            msg["adapter_note"] = "device identity missing or unreadable in the envelope"
        return msg

    def _reception(self, rx: dict, frequency: int | None, data_rate: str | None) -> dict:
        def first(keys):
            return next((rx[k] for k in keys if rx.get(k) not in (None, "")), None)

        return {
            "gateway_ref": str(first(self.gateway_keys) or "unknown"),
            "gateway_time": _instant(first(self.time_keys)),
            "rssi": _int(rx.get("rssi")),
            "snr": _number_text(first(self.snr_keys)),
            "frequency_hz": frequency,
            "data_rate": data_rate,
            "channel": _int(rx.get("channel")),
        }


class ChirpStackV3Adapter(NetworkServerAdapter):
    """ChirpStack v3 application-server uplink event. It carries no network-server time of its own and no
    per-uplink transport id."""

    format, label = "chirpstack_v3", "ChirpStack v3"
    gateway_keys, time_keys, snr_keys = ("gatewayID",), ("time",), ("loRaSNR",)

    def device_info(self, body: dict) -> dict:
        return body

    def device_ref(self, body: dict) -> str | None:
        return _dev_eui(body.get("devEUI"))

    def data_rate(self, body: dict, tx: dict) -> str | None:
        return None if tx.get("dr") is None else f"DR{tx['dr']}"


class ChirpStackV4Adapter(NetworkServerAdapter):
    """ChirpStack v4 integration uplink event."""

    format, label = "chirpstack_v4", "ChirpStack v4"
    gateway_keys, time_keys, snr_keys = ("gatewayId",), ("gwTime", "time"), ("snr",)

    def device_info(self, body: dict) -> dict:
        return body.get("deviceInfo") or {}

    def device_ref(self, body: dict) -> str | None:
        return _dev_eui(self.device_info(body).get("devEui"))

    def data_rate(self, body: dict, tx: dict) -> str | None:
        lora = ((tx.get("modulation") or {}).get("lora")) or {}
        if lora:
            return f"SF{lora.get('spreadingFactor')}BW{(_int(lora.get('bandwidth')) or 0) // 1000}"
        return None if body.get("dr") is None else f"DR{body.get('dr')}"

    def transport_id(self, body: dict) -> str | None:
        return str(body["deduplicationId"]) if body.get("deduplicationId") else None

    def network_time(self, body: dict) -> str | None:
        return _instant(body.get("time"))


ADAPTERS: dict[str, NetworkServerAdapter] = {a.format: a for a in (ChirpStackV3Adapter(), ChirpStackV4Adapter())}


def adapter_for(integration_type: str) -> NetworkServerAdapter:
    adapter = ADAPTERS.get(integration_type)
    if adapter is None:
        raise EnvelopeError(f"no adapter for integration type {integration_type!r}")
    return adapter


def parse(integration_type: str, envelope_raw: bytes) -> Delivery:
    """Turn raw envelope bytes into a Delivery with the adapter of this integration type."""
    return adapter_for(integration_type).parse(envelope_raw)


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
