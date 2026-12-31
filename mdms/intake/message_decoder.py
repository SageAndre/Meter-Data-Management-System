"""Step 3: decoding with the assigned decoder version, and the decoding stored as current evidence."""

from __future__ import annotations

import datetime as dt
from typing import Any

from psycopg.types.json import Jsonb

from mdms.decoding import Assignment, choose_assignment, decode, normalize
from mdms.decoding.engine import ENGINE_VERSION, selection_outcome
from mdms.intake.message import Lookups, Message, fetch_one

DB_OUTCOME = {
    "failed": "engine_error",
    "no_frame": "no_frame",
    "ambiguous_decoder": "ambiguous_decoder",
    "ambiguous_frame": "ambiguous_frame",
    "pending_resolution": "pending_resolution",
    "limit_exceeded": "payload_invalid",
}


def engine_convention(row: dict | None) -> dict | None:
    """A catalog.clock_convention row in the form the decoding engine takes."""
    if row is None or row.get("id") is None:
        return None
    out = {"kind": row["convention"], "source": f"{row['scope']} convention {row['id']}", "basis": row["basis"]}
    if row["convention"] == "fixed_offset":
        minutes = int(row["utc_offset"].total_seconds() // 60)
        sign = "-" if minutes < 0 else "+"
        out["value"] = f"{sign}{abs(minutes) // 60:02d}:{abs(minutes) % 60:02d}"
    elif row["convention"] == "named_zone":
        out["value"] = row["time_zone"]
    return out


def _reference_time(times: dict) -> str:
    t = times["gateway"] or times["network"] or times["received"]
    return t.isoformat()


def _db_outcome(output: dict) -> str:
    if output["outcome"] in ("ok", "partial"):
        noisy = output["outcome"] == "partial" or output["warnings"] or any(
            f["warnings"] for f in output["fields"] if f["evidence_basis"] != "unverified")
        return "decoded_with_warnings" if noisy else "decoded"
    return DB_OUTCOME[output["outcome"]]


class MessageDecoder:
    """Chooses the decoder version from the assignments, runs the generic engine, normalizes timestamps with the
    configured clock conventions (D-35, D-36) and stores the decoding."""

    def __init__(self, conn, look: Lookups):
        self.conn, self.look = conn, look

    def choose(self, msg: Message, choose_at: dt.datetime) -> tuple[Any, dict]:
        """The decoder choice for a resolved message among the versions assigned at ``choose_at``, and the
        inputs it was made from (the message's own, at its event time)."""
        resolution = msg.resolution
        inputs = self._selection_inputs(msg.raw, resolution, resolution["event_time"] or resolution["event_time_latest"])
        choice = choose_assignment(self._assignments(choose_at), inputs, event_time=choose_at,
                                   organization_id=str(resolution["organization_id"]),
                                   meter_id=str(resolution["meter_id"]))
        return choice, inputs

    def decode(self, msg: Message, select_at: dt.datetime | None = None,
               reprocess_batch_id=None) -> tuple[dict | None, Any]:
        """Decode a message and store the decoding as current; returns the output and the decoding's id.
        ``select_at``: choose the decoder version assigned at that time instead of at the message's event time
        (reprocessing, D-92); clock conventions and times stay those of the message. ``reprocess_batch_id``
        marks the decoding as made by that run."""
        conn, look = self.conn, self.look
        raw, resolution, result = msg.raw, msg.resolution, msg.result
        at = resolution["event_time"] or resolution["event_time_latest"]
        choose_at = select_at or at
        payload = bytes(raw["payload"]) if raw["payload"] is not None else b""
        ref = {"raw_message_id": str(raw["id"]), "received_at": raw["received_at"].isoformat()}
        received = raw["received_at"].isoformat()
        version_id = sha = inputs = None
        if raw["payload_status"] != "normal":
            output = selection_outcome("failed", fport=raw["fport"] or 0, payload=payload, ref=ref, received_at=received)
            output["warnings"].append(f"payload_{raw['payload_status']}")
            db_outcome = "payload_invalid"
        elif resolution["outcome"] != "resolved":
            output = selection_outcome("pending_resolution", fport=raw["fport"] or 0, payload=payload, ref=ref,
                                       received_at=received)
            db_outcome = "pending_resolution"
        else:
            choice, inputs = self.choose(msg, choose_at)
            if choice.outcome == "no_decoder":
                # The approved decoded_message outcomes have no 'no decoder'; nothing is stored, and the
                # message is decoded once an assignment exists (reprocessing).
                result.decode_outcome = "no_decoder"
                result.notes.append("no_decoder_assignment")
                return None, None
            if choice.outcome != "selected":
                output = selection_outcome(choice.outcome, fport=raw["fport"], payload=payload, ref=ref,
                                           received_at=received, candidates=choice.candidates)
                db_outcome = choice.outcome
            else:
                version = look.one("SELECT id, document, content_sha256 FROM catalog.decoder_version WHERE id = %s",
                                   choice.assignment.decoder_version_id)
                version_id, sha = version["id"], version["content_sha256"]
                output = decode(version["document"], raw["fport"], payload, ref=ref, received_at=received,
                                decoder_meta={"content_sha256": bytes(sha).hex()}, assignment_basis=choice.basis)
                output = normalize(output, conventions=self._conventions(resolution, at),
                                   reference_time=_reference_time(msg.times(conn)))
                db_outcome = _db_outcome(output)
        selection = dict(output["selection"], inputs=inputs)
        if select_at is not None:
            selection["assignment_chosen_at"] = select_at.isoformat()
        row = fetch_one(
            conn,
            "INSERT INTO decoding.decoded_message (raw_message_received_at, organization_id, raw_message_id, "
            "message_resolution_id, decoder_version_id, content_sha256, engine_version, frame_id, outcome, output, "
            "selection, is_current, reprocess_batch_id) "
            "VALUES (%s, (SELECT tenancy.current_org()), %s, %s, %s, %s, %s, %s, %s, %s, %s, false, %s) RETURNING id",
            raw["received_at"], raw["id"], resolution["id"], version_id, sha, ENGINE_VERSION,
            output["selection"]["frame_id"], db_outcome, Jsonb(output), Jsonb(selection), reprocess_batch_id,
        )
        conn.execute("SELECT decoding.make_current(%s, %s)", (row["id"], raw["received_at"]))
        result.decoded_message_id, result.decode_outcome = row["id"], db_outcome
        return output, row["id"]

    def _selection_inputs(self, raw: dict, resolution: dict, at: dt.datetime) -> dict:
        look = self.look
        meter = look.one("SELECT id, model_id FROM registry.meter WHERE id = %s", resolution["meter_id"])
        device = look.one("SELECT d.id, d.comm_model_id, m.application_protocols FROM registry.communication_device d "
                          "JOIN catalog.communication_device_model m ON m.id = d.comm_model_id WHERE d.id = %s",
                          resolution["communication_device_id"])
        firmware = next(iter(look.during(at, "SELECT firmware_version, payload_format_version, valid_during "
                                             "FROM registry.communication_device_firmware WHERE communication_device_id = %s",
                                         resolution["communication_device_id"])), None)
        protocols = (device or {}).get("application_protocols") or []
        inputs = {
            "meter_model": str(meter["model_id"]) if meter else None,
            "communication_model": str(device["comm_model_id"]) if device else None,
            "payload_protocol": protocols[0] if len(protocols) == 1 else None,
            "protocol_version": (firmware or {}).get("payload_format_version"),
            "selector": None if raw["fport"] is None else str(raw["fport"]),
            "firmware": (firmware or {}).get("firmware_version"),
        }
        return inputs

    def _assignments(self, at: dt.datetime) -> list[Assignment]:
        rows = self.look.during(at, "SELECT * FROM catalog.decoder_assignment")
        key = lambda v: None if v == "*" else v  # noqa: E731
        return [
            Assignment(
                id=str(r["id"]), decoder_version_id=str(r["decoder_version_id"]), scope=r["scope"],
                organization_id=str(r["organization_id"]) if r["organization_id"] else None,
                meter_id=str(r["meter_id"]) if r["meter_id"] else None,
                criteria={"meter_model": key(r["meter_model_key"]), "communication_model": key(r["comm_model_key"]),
                          "payload_protocol": key(r["application_protocol_key"]),
                          "protocol_version": key(r["protocol_version_key"]),
                          "selector": key(r["selector_key"]), "firmware": key(r["firmware_key"])},
            )
            for r in rows
        ]

    def _conventions(self, resolution: dict, at: dt.datetime) -> dict:
        found = {}
        for source in ("meter", "communication_device"):
            row = self.look.clock_convention(source, resolution["meter_id"], resolution["communication_device_id"], at)
            found[source] = engine_convention(row)
        if found["meter"] is not None:
            # The definition says it is not established which component sets this clock. The
            # meter-level convention is applied and the choice is marked on the convention.
            found["unknown"] = dict(found["meter"], source=found["meter"]["source"] + " (clock source unknown)")
        return found
