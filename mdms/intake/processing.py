"""The processing worker (layers 2 and 3) for one raw message.

Runs as mdms_app inside a verified session for exactly one organization (spec v0.2 §2.2). The
caller owns the transaction. Steps, each recorded with its evidence:

1. Resolution: which meter sent the message, within the delivery-delay window (D-31). A message
   whose window touches a change of link is ambiguous, never attributed to a newly assigned
   meter.
2. Duplicate correlation, only when the integration enables it (D-13, D-29, D-30).
3. Decoding: Stage A decoder selection from assignments, the generic engine, timestamp
   normalization with the configured clock conventions (D-35, D-36).
4. Observations: readings, measurements and events placed in time by D-37, with every fallback
   marked.

Nothing here knows any manufacturer, model or fPort.
"""

from __future__ import annotations

import bisect
import datetime as dt
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

from psycopg.types.json import Jsonb

from mdms.decoding import Assignment, choose_assignment, decode, normalize
from mdms.decoding import exact
from mdms.decoding.engine import ENGINE_VERSION, selection_outcome

CONFIRMED_DUPLICATE_WINDOW = dt.timedelta(seconds=60)  # D-29
DUPLICATE_RULE_CONFIRMED = "d29_identical_within_60s"
DUPLICATE_RULE_PROBABLE = "d30_identical_beyond_60s"

DB_OUTCOME = {
    "failed": "engine_error",
    "no_frame": "no_frame",
    "ambiguous_decoder": "ambiguous_decoder",
    "ambiguous_frame": "ambiguous_frame",
    "pending_resolution": "pending_resolution",
    "limit_exceeded": "payload_invalid",
}


@dataclass
class Result:
    raw_message_id: Any
    resolution_id: Any = None
    resolution_outcome: str | None = None
    correlation: str | None = None
    decoded_message_id: Any = None
    decode_outcome: str | None = None
    readings: int = 0
    measurements: int = 0
    events: int = 0
    notes: list[str] = field(default_factory=list)


def _one(conn, sql: str, *args):
    return conn.execute(sql, args).fetchone()


def _all(conn, sql: str, *args):
    return conn.execute(sql, args).fetchall()


class Lookups:
    """Configuration read once and used for many messages: a caller that processes a batch in one transaction
    passes the same one to every process() call. It only holds what is the same for every message (integration,
    vocabulary, decoder documents, assignments, registers, clock conventions); anything that depends on time is
    kept with its period and chosen per message, so a batch gives exactly what one message at a time gives."""

    def __init__(self, conn):
        self.conn, self._kept = conn, {}

    def once(self, key, load):
        if key not in self._kept:
            self._kept[key] = load()
        return self._kept[key]

    def one(self, sql: str, *args):
        return self.once((sql, args), lambda: _one(self.conn, sql, *args))

    def during(self, at: dt.datetime, sql: str, *args) -> list[dict]:
        """The rows whose valid_during contains ``at``."""
        rows = self.once((sql, args), lambda: _all(self.conn, sql, *args))
        return [r for r in rows if at in r["valid_during"]]

    def touching(self, earliest: dt.datetime, latest: dt.datetime, sql: str, *args) -> list[dict]:
        """The rows whose valid_during (always half-open, ops.period) overlaps the closed window given."""
        rows = self.once((sql, args), lambda: _all(self.conn, sql, *args))
        return [r for r in rows if (r["valid_during"].lower is None or r["valid_during"].lower <= latest)
                and (r["valid_during"].upper is None or r["valid_during"].upper > earliest)]

    def clock_convention(self, source: str, meter_id, device_id, at: dt.datetime):
        # The answer can only change where some convention starts or ends.
        edges = self.once("convention_edges", lambda: sorted({t for r in _all(
            self.conn, "SELECT lower(valid_during) AS a, upper(valid_during) AS b FROM catalog.clock_convention")
            for t in (r["a"], r["b"]) if t is not None}))
        return self.once(("convention", source, meter_id, device_id, bisect.bisect_right(edges, at)), lambda: _one(
            self.conn, "SELECT * FROM catalog.resolve_clock_convention(tenancy.current_org(), %s, %s, %s, %s)",
            source, meter_id, device_id, at))


# ---------------------------------------------------------------- 1. resolution


def _times(conn, raw: dict) -> dict:
    if "times" not in raw:
        raw["times"] = _read_times(conn, raw)
    return raw["times"]


def _read_times(conn, raw: dict) -> dict:
    gw = _one(conn, "SELECT min(gateway_time) AS t FROM ingest.gateway_reception "
                    "WHERE raw_message_id = %s AND raw_message_received_at = %s",
              raw["id"], raw["received_at"])["t"]
    return {"gateway": gw, "network": raw["network_time"], "received": raw["received_at"]}


def _event_window(times: dict, max_delay: dt.timedelta) -> tuple[dt.datetime, dt.datetime, dt.datetime, str]:
    if times["gateway"] is not None:
        t = times["gateway"]
        return t, t, t, "gateway_time"
    if times["network"] is not None:
        t = times["network"]
        return t, t, t, "network_time"
    r = times["received"]
    return r, r - max_delay, r, "received_time_widened"


def resolve(conn, raw: dict, integration: dict, look: Lookups) -> dict:
    current = _one(conn, "SELECT * FROM ingest.message_resolution WHERE raw_message_id = %s "
                         "AND raw_message_received_at = %s AND superseded_by IS NULL",
                   raw["id"], raw["received_at"])
    if current:
        return current
    times = _times(conn, raw)
    event, earliest, latest, basis = _event_window(times, integration["max_delivery_delay"])
    outcome, reason = "unresolved", None
    registration = link = meter = device = None

    regs = look.touching(earliest, latest,
                         "SELECT r.id, di.communication_device_id, r.valid_during FROM ingest.integration_registration r "
                         "JOIN registry.device_identity di ON di.id = r.device_identity_id "
                         "WHERE r.integration_id = %s AND r.external_device_ref = %s",
                         raw["integration_id"], raw["external_device_ref"])
    if not regs:
        reason = "no_registration_for_device_at_event_time"
    elif len(regs) > 1:
        outcome, reason = "ambiguous", "registration_changes_within_delivery_window"
    else:
        registration, device = regs[0]["id"], regs[0]["communication_device_id"]
        links = look.touching(earliest, latest,
                              "SELECT id, meter_id, valid_during FROM registry.meter_communication_link "
                              "WHERE communication_device_id = %s AND superseded_by IS NULL", device)
        if not links:
            reason = "device_not_linked_to_a_meter_at_event_time"
        elif len(links) > 1 or not (earliest in links[0]["valid_during"] and latest in links[0]["valid_during"]):
            outcome, reason = "ambiguous", "meter_link_changes_within_delivery_window"
        else:
            link = links[0]["id"]
            visible = look.one("SELECT id FROM registry.meter WHERE id = %s", links[0]["meter_id"])
            if visible is None:
                outcome, reason = "outside_custody", "meter_not_in_custody_of_this_organization"
            else:
                outcome, meter = "resolved", visible["id"]
    return _one(
        conn,
        "INSERT INTO ingest.message_resolution (organization_id, raw_message_id, raw_message_received_at, "
        "resolution_basis, registration_id, link_id, meter_id, communication_device_id, event_time, "
        "event_time_earliest, event_time_latest, event_time_basis, outcome, reason) "
        "VALUES ((SELECT tenancy.current_org()), %s, %s, 'own_link', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
        "RETURNING *",
        raw["id"], raw["received_at"], registration, link, meter, device,
        event if basis != "received_time_widened" else None, earliest, latest, basis, outcome, reason,
    )


# ---------------------------------------------------------------- 2. duplicate correlation


def correlate(conn, raw: dict, resolution: dict, integration: dict) -> str | None:
    """Returns None (correlation not enabled or not applicable), 'first', 'confirmed' or 'probable'."""
    if not (integration["config"] or {}).get("duplicate_correlation"):
        return None
    device = resolution["communication_device_id"]
    if device is None or raw["frame_counter"] is None or raw["payload_sha256"] is None:
        return None
    existing = _one(conn, "SELECT o.id FROM ingest.transmission_observation o WHERE o.raw_message_id = %s "
                          "AND o.raw_message_received_at = %s AND o.superseded_by IS NULL",
                    raw["id"], raw["received_at"])
    if existing:
        return "already_correlated"
    times = _times(conn, raw)
    when = times["gateway"] or times["network"] or times["received"]
    window = integration["max_delivery_delay"]
    candidate = _one(
        conn,
        "SELECT t.id AS transmission_id, t.earliest_gateway_time, r.id AS raw_id, r.received_at "
        "FROM ingest.physical_transmission t "
        "JOIN ingest.transmission_observation o ON o.physical_transmission_id = t.id AND o.is_representative "
        "  AND o.superseded_by IS NULL "
        "JOIN ingest.raw_message r ON r.id = o.raw_message_id AND r.received_at = o.raw_message_received_at "
        "WHERE t.communication_device_id = %s AND t.frame_counter = %s AND r.payload_sha256 = %s "
        "  AND abs(extract(epoch FROM (coalesce(t.earliest_gateway_time, r.received_at) - %s))) <= %s "
        "ORDER BY abs(extract(epoch FROM (coalesce(t.earliest_gateway_time, r.received_at) - %s))) LIMIT 1",
        device, raw["frame_counter"], raw["payload_sha256"], when, window.total_seconds(), when,
    )
    evidence = {"frame_counter": raw["frame_counter"], "payload_sha256": raw["payload_sha256"].hex(),
                "reference_time": when.isoformat(), "confirmed_window_seconds": 60,
                "probable_window_seconds": window.total_seconds()}
    if candidate is None:
        t = _one(conn, "INSERT INTO ingest.physical_transmission (organization_id, communication_device_id, "
                       "frame_counter, earliest_gateway_time) VALUES ((SELECT tenancy.current_org()), %s, %s, %s) "
                       "RETURNING id", device, raw["frame_counter"], times["gateway"])["id"]
        conn.execute("INSERT INTO ingest.transmission_observation (organization_id, physical_transmission_id, "
                     "raw_message_id, raw_message_received_at, correlation_status, rule_code, evidence, "
                     "is_representative, decided_by) VALUES ((SELECT tenancy.current_org()), %s, %s, %s, "
                     "'confirmed', 'first_reception', %s, true, 'rule')",
                     (t, raw["id"], raw["received_at"], Jsonb(evidence)))
        return "first"
    first_time = candidate["earliest_gateway_time"] or candidate["received_at"]
    gap = abs((when - first_time).total_seconds())
    status = "confirmed" if gap <= CONFIRMED_DUPLICATE_WINDOW.total_seconds() else "probable"
    evidence.update({"seconds_from_first": gap, "first_raw_message_id": str(candidate["raw_id"])})
    conn.execute("INSERT INTO ingest.transmission_observation (organization_id, physical_transmission_id, "
                 "raw_message_id, raw_message_received_at, correlation_status, rule_code, evidence, "
                 "is_representative, decided_by) VALUES ((SELECT tenancy.current_org()), %s, %s, %s, %s, %s, %s, "
                 "false, 'rule')",
                 (candidate["transmission_id"], raw["id"], raw["received_at"], status,
                  DUPLICATE_RULE_CONFIRMED if status == "confirmed" else DUPLICATE_RULE_PROBABLE, Jsonb(evidence)))
    return status


# ---------------------------------------------------------------- 3. decoding


def _selection_inputs(look: Lookups, raw: dict, resolution: dict, at: dt.datetime) -> tuple[dict, dict]:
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
    return inputs, {"meter": meter, "device": device}


def _assignments(look: Lookups, at: dt.datetime) -> list[Assignment]:
    rows = look.during(at, "SELECT * FROM catalog.decoder_assignment")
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


def _convention(row: dict | None) -> dict | None:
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


def _conventions(look: Lookups, resolution: dict, at: dt.datetime) -> dict:
    found = {}
    for source in ("meter", "communication_device"):
        row = look.clock_convention(source, resolution["meter_id"], resolution["communication_device_id"], at)
        found[source] = _convention(row)
    if found["meter"] is not None:
        # The definition says it is not established which component sets this clock. The
        # meter-level convention is applied and the choice is marked on the convention.
        found["unknown"] = dict(found["meter"], source=found["meter"]["source"] + " (clock source unknown)")
    return found


def _reference_time(times: dict) -> str:
    t = times["gateway"] or times["network"] or times["received"]
    return t.isoformat()


def _db_outcome(output: dict) -> str:
    if output["outcome"] in ("ok", "partial"):
        noisy = output["outcome"] == "partial" or output["warnings"] or any(
            f["warnings"] for f in output["fields"] if f["evidence_basis"] != "unverified")
        return "decoded_with_warnings" if noisy else "decoded"
    return DB_OUTCOME[output["outcome"]]


def decode_message(conn, raw: dict, resolution: dict, result: Result, look: Lookups, select_at: dt.datetime | None = None,
                   reprocess_batch_id=None) -> tuple[dict | None, Any]:
    """Decode a resolved message and store the decoding as current. ``select_at``: choose the decoder version
    assigned at that time instead of at the message's event time (reprocessing, D-92); clock conventions and
    times stay those of the message. ``reprocess_batch_id`` marks the decoding as made by that run."""
    at = resolution["event_time"] or resolution["event_time_latest"]
    choose_at = select_at or at
    payload = bytes(raw["payload"]) if raw["payload"] is not None else b""
    ref = {"raw_message_id": str(raw["id"]), "received_at": raw["received_at"].isoformat()}
    received = raw["received_at"].isoformat()
    version_id = sha = None
    if raw["payload_status"] != "normal":
        output = selection_outcome("failed", fport=raw["fport"] or 0, payload=payload, ref=ref, received_at=received)
        output["warnings"].append(f"payload_{raw['payload_status']}")
        db_outcome = "payload_invalid"
    elif resolution["outcome"] != "resolved":
        output = selection_outcome("pending_resolution", fport=raw["fport"] or 0, payload=payload, ref=ref,
                                   received_at=received)
        db_outcome = "pending_resolution"
    else:
        inputs, _ = _selection_inputs(look, raw, resolution, at)
        choice = choose_assignment(_assignments(look, choose_at), inputs, event_time=choose_at,
                                   organization_id=str(resolution["organization_id"]),
                                   meter_id=str(resolution["meter_id"]))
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
            output = normalize(output, conventions=_conventions(look, resolution, at),
                               reference_time=_reference_time(_times(conn, raw)))
            db_outcome = _db_outcome(output)
    selection = dict(output["selection"], inputs=locals().get("inputs"))
    if select_at is not None:
        selection["assignment_chosen_at"] = select_at.isoformat()
    row = _one(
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


# ---------------------------------------------------------------- 4. observations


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


def record_observations(conn, raw: dict, resolution: dict, output: dict, decoded_id, correlation: str | None,
                        integration: dict, result: Result, look: Lookups) -> None:
    if output is None or output["outcome"] not in ("ok", "partial") or resolution["outcome"] != "resolved":
        return
    if correlation == "confirmed":
        result.notes.append("confirmed_duplicate_reception_no_new_observations")
        return
    times = _times(conn, raw)
    common = (resolution["meter_id"], resolution["id"], decoded_id, raw["received_at"])
    measurements = []
    for index, obs in enumerate(output["observations"]):
        ref = f"observations/{index}"
        placed = _place(obs, output, times, integration["max_delivery_delay"])
        if placed is None:
            result.notes.append(f"{ref}:derived_time_unavailable")
            continue
        at, earliest, latest, basis, clock_quality = placed
        kind = obs["kind"]
        if kind == "interval_series":
            result.notes.append(f"{ref}:interval_series_not_stored_in_stage_1a")
            continue
        if kind == "register_reading":
            _reading(conn, obs, ref, common, at, earliest, latest, basis, clock_quality, raw, correlation, result, look)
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


def _reading(conn, obs, ref, common, at, earliest, latest, basis, clock_quality, raw, correlation, result, look) -> None:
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
    row = _one(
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
        _link_probable_repeat(conn, raw, register["id"], row, result)


def _link_probable_repeat(conn, raw, register_id, row, result) -> None:
    """D-30: a reading from a probable duplicate is kept and linked to the first transmission's reading."""
    first = _one(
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


# ---------------------------------------------------------------- entry point


def process(conn, raw_message_id, received_at: dt.datetime, look: Lookups | None = None) -> Result:
    """Process one raw message. conn: a transaction as mdms_app with a verified session token. ``look``: shared
    by the messages of one batch in that transaction."""
    look = look or Lookups(conn)
    raw = _one(conn, "SELECT * FROM ingest.raw_message WHERE id = %s AND received_at = %s", raw_message_id, received_at)
    if raw is None:
        raise LookupError("raw message not found in this organization")
    integration = look.one("SELECT * FROM ingest.integration WHERE id = %s", raw["integration_id"])
    result = Result(raw_message_id)
    done = _one(conn, "SELECT id, outcome FROM decoding.decoded_message WHERE raw_message_id = %s "
                      "AND raw_message_received_at = %s AND is_current", raw_message_id, received_at)
    if done:
        # Already processed. Reprocessing with another decoder version is a separate, explicit run.
        result.decoded_message_id, result.decode_outcome = done["id"], done["outcome"]
        result.notes.append("already_processed")
        return result
    resolution = resolve(conn, raw, integration, look)
    result.resolution_id, result.resolution_outcome = resolution["id"], resolution["outcome"]
    if resolution["outcome"] == "resolved":
        result.correlation = correlate(conn, raw, resolution, integration)
    output, decoded_id = decode_message(conn, raw, resolution, result, look)
    record_observations(conn, raw, resolution, output, decoded_id, result.correlation, integration, result, look)
    return result
