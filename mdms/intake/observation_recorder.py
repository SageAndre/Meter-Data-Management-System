"""Step 4: readings, measurements and events, placed in time by D-37 with every fallback marked."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal, InvalidOperation
from typing import Any

from psycopg.types.json import Jsonb

from mdms.decoding import exact
from mdms.intake.duplicate_correlator import DUPLICATE_RULE_PROBABLE
from mdms.intake.message import Lookups, Message, fetch_one


def _parse_instant(text: str | None) -> dt.datetime | None:
    return None if text is None else dt.datetime.fromisoformat(text.replace("Z", "+00:00"))


def _place(obs: dict, output: dict, times: dict, max_delay: dt.timedelta) -> tuple | None:
    """D-37 time placement. Returns (at, earliest, latest, basis, clock_quality) or None."""
    time = obs.get("time") or {}
    clock_quality = "not_applicable"
    if time.get("basis") in ("timestamp_field", "derived_from_timestamp"):
        ts = next((t for t in output["timestamps"] if t["field"] == time.get("timestamp_field")), None)
        flags = ((ts or {}).get("normalization") or {}).get("quality_flags", [])
        candidate = _parse_instant(time.get("utc_candidate"))
        if candidate is not None and "clock_deviation_exceeds_policy" not in flags:
            return candidate, candidate, candidate, "meter_clock", "ok"
        clock_quality = "deviation_exceeds_policy" if "clock_deviation_exceeds_policy" in flags else "convention_unknown"
        if time["basis"] == "derived_from_timestamp":
            return None  # a period boundary cannot be placed at the send time
    if times["gateway"] is not None:
        t = times["gateway"]
        return t, t, t, "gateway_time", clock_quality
    if times["network"] is not None:
        t = times["network"]
        return t, t, t, "network_time", clock_quality
    r = times["received"]
    return r, r - max_delay, r, "received_time", clock_quality


def _numeric(value: Any) -> Decimal | None:
    if isinstance(value, bool) or value is None or isinstance(value, (dict, list)):
        return None
    try:
        return exact.checked(Decimal(str(value)))
    except (InvalidOperation, exact.DecimalRejected):
        return None


class ObservationRecorder:
    """Stores what a decoding says about the meter. A confirmed duplicate adds nothing; a reading from a
    probable one is kept and linked to the first."""

    def __init__(self, conn, look: Lookups):
        self.conn, self.look = conn, look

    def record(self, msg: Message, output: dict | None, decoded_id) -> None:
        conn, look = self.conn, self.look
        raw, resolution, correlation, result = msg.raw, msg.resolution, msg.correlation, msg.result
        if output is None or output["outcome"] not in ("ok", "partial") or resolution["outcome"] != "resolved":
            return
        if correlation == "confirmed":
            result.notes.append("confirmed_duplicate_reception_no_new_observations")
            return
        times = msg.times(conn)
        common = (resolution["meter_id"], resolution["id"], decoded_id, raw["received_at"])
        measurements = []
        for index, obs in enumerate(output["observations"]):
            ref = f"observations/{index}"
            placed = _place(obs, output, times, msg.integration["max_delivery_delay"])
            if placed is None:
                result.notes.append(f"{ref}:derived_time_unavailable")
                continue
            at, earliest, latest, basis, clock_quality = placed
            kind = obs["kind"]
            if kind == "interval_series":
                result.notes.append(f"{ref}:interval_series_not_stored_in_stage_1a")
                continue
            if kind == "register_reading":
                self._reading(msg, obs, ref, common, placed)
                continue
            mtype = look.one("SELECT id, value_kind, category FROM catalog.measurement_type WHERE code = %s",
                             obs["measurement_type"])
            if mtype is None:
                result.notes.append(f"{ref}:unknown_measurement_type:{obs['measurement_type']}")
                continue
            value = obs["value"]
            if mtype["category"] == "event":
                truthy = bool(value["code"] if isinstance(value, dict) else value)
                conn.execute(
                    "INSERT INTO observation.meter_event (organization_id, meter_id, message_resolution_id, "
                    "decoded_message_id, decoded_received_at, output_ref, event_type_id, state, occurred_at, "
                    "occurred_at_basis, received_at) VALUES ((SELECT tenancy.current_org()), %s, %s, %s, %s, %s, %s, "
                    "%s, %s, %s, %s)",
                    (*common, ref, mtype["id"], "raised" if truthy else "cleared", at, basis, raw["received_at"]))
                result.events += 1
                continue
            numeric = text = boolean = None
            if mtype["value_kind"] == "numeric":
                numeric = _numeric(value["code"] if isinstance(value, dict) else value)
                if numeric is None:
                    result.notes.append(f"{ref}:value_not_numeric")
                    continue
            elif mtype["value_kind"] == "boolean":
                boolean = bool(value["code"] if isinstance(value, dict) else value)
            else:
                text = (value.get("label") or str(value["code"])) if isinstance(value, dict) else str(value)
            measurements.append((*common, ref, mtype["id"], mtype["value_kind"], at, earliest, latest, basis, clock_quality,
                                 raw["received_at"], numeric, text, boolean, obs.get("unit")))
        if measurements:
            with conn.cursor() as cur:
                cur.executemany(
                    "INSERT INTO observation.measurement (organization_id, meter_id, message_resolution_id, decoded_message_id, "
                    "decoded_received_at, output_ref, measurement_type_id, value_kind, measured_at, measured_earliest, "
                    "measured_latest, measured_at_basis, clock_quality, received_at, value_numeric, value_text, value_bool, unit) "
                    "VALUES ((SELECT tenancy.current_org()), %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    measurements)
            result.measurements += len(measurements)

    def _reading(self, msg: Message, obs: dict, ref: str, common: tuple, placed: tuple) -> None:
        conn, look = self.conn, self.look
        raw, correlation, result = msg.raw, msg.correlation, msg.result
        at, earliest, latest, basis, clock_quality = placed
        meter_id = common[0]
        register = next(iter(look.during(
            at, "SELECT r.id, r.multiplier, m.unit, r.valid_during FROM registry.meter_register r "
                "JOIN catalog.meter_model_register m ON m.id = r.meter_model_register_id "
                "WHERE r.meter_id = %s AND m.register_code = %s", meter_id, obs.get("register_code"))), None)
        if register is None:
            result.notes.append(f"{ref}:no_register_{obs.get('register_code')}_at_time")
            return
        value = _numeric(obs["value"])
        if value is None:
            result.notes.append(f"{ref}:value_not_numeric")
            return
        try:
            value = exact.affine(value, str(register["multiplier"]), None)
        except exact.DecimalRejected as rejected:
            result.notes.append(f"{ref}:{rejected.code}")
            return
        quality = "accepted"
        unit = obs.get("unit")
        if unit is None:
            # The decoder does not establish the unit; the register's configured unit is used and the
            # reading is marked suspect until the unit is documented or verified.
            unit, quality = register["unit"], "suspect"
        elif unit != register["unit"]:
            result.notes.append(f"{ref}:unit_{unit}_differs_from_register_{register['unit']}")
            return
        if obs.get("unit_evidence_basis") == "unverified" or obs["evidence_basis"] == "inferred":
            quality = "suspect"
        row = fetch_one(
            conn,
            "INSERT INTO observation.meter_reading (organization_id, meter_id, meter_register_id, message_resolution_id, "
            "decoded_message_id, decoded_received_at, output_ref, measured_at, measured_earliest, measured_latest, "
            "measured_at_basis, clock_quality, received_at, value, unit, quality_status) "
            "VALUES ((SELECT tenancy.current_org()), %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
            "RETURNING id, recorded_at",
            meter_id, register["id"], *common[1:], ref, at, earliest, latest, basis, clock_quality, raw["received_at"],
            value, unit, quality)
        result.readings += 1
        if correlation == "probable":
            self._link_probable_repeat(raw, register["id"], row)

    def _link_probable_repeat(self, raw: dict, register_id, row: dict) -> None:
        """D-30: a reading from a probable duplicate is kept and linked to the first transmission's reading."""
        conn = self.conn
        first = fetch_one(
            conn,
            "SELECT mr.id, mr.recorded_at FROM ingest.transmission_observation mine "
            "JOIN ingest.transmission_observation rep ON rep.physical_transmission_id = mine.physical_transmission_id "
            "  AND rep.is_representative AND rep.superseded_by IS NULL "
            "JOIN observation.meter_reading mr ON mr.decoded_received_at = rep.raw_message_received_at "
            "  AND mr.meter_register_id = %s AND mr.superseded_by IS NULL "
            "JOIN decoding.decoded_message dm ON dm.id = mr.decoded_message_id AND dm.raw_message_id = rep.raw_message_id "
            "WHERE mine.raw_message_id = %s AND mine.raw_message_received_at = %s AND mine.superseded_by IS NULL LIMIT 1",
            register_id, raw["id"], raw["received_at"])
        if first is None:
            return
        conn.execute(
            "INSERT INTO observation.measurement_repeat (organization_id, meter_reading_id, reading_recorded_at, "
            "repeat_of_reading_id, repeat_of_recorded_at, status, rule_code, evidence) "
            "VALUES ((SELECT tenancy.current_org()), %s, %s, %s, %s, 'probable', %s, %s)",
            (row["id"], row["recorded_at"], first["id"], first["recorded_at"], DUPLICATE_RULE_PROBABLE,
             Jsonb({"raw_message_id": str(raw["id"])})))
