"""Step 2: whether the message is another reception of a transmission already seen (D-13, D-29, D-30)."""

from __future__ import annotations

import datetime as dt

from psycopg.types.json import Jsonb

from mdms.intake.message import Message, fetch_one

CONFIRMED_DUPLICATE_WINDOW = dt.timedelta(seconds=60)  # D-29
DUPLICATE_RULE_CONFIRMED = "d29_identical_within_60s"
DUPLICATE_RULE_PROBABLE = "d30_identical_beyond_60s"


class DuplicateCorrelator:
    """Links messages that carry the same transmission. Runs only when the integration enables it."""

    def __init__(self, conn):
        self.conn = conn

    def correlate(self, msg: Message) -> str | None:
        """Returns None (correlation not enabled or not applicable), 'first', 'confirmed', 'probable' or
        'already_correlated'."""
        conn, raw, resolution, integration = self.conn, msg.raw, msg.resolution, msg.integration
        if not (integration["config"] or {}).get("duplicate_correlation"):
            return None
        device = resolution["communication_device_id"]
        if device is None or raw["frame_counter"] is None or raw["payload_sha256"] is None:
            return None
        existing = fetch_one(conn, "SELECT o.id FROM ingest.transmission_observation o WHERE o.raw_message_id = %s "
                                   "AND o.raw_message_received_at = %s AND o.superseded_by IS NULL",
                             raw["id"], raw["received_at"])
        if existing:
            return "already_correlated"
        times = msg.times(conn)
        when = times["gateway"] or times["network"] or times["received"]
        window = integration["max_delivery_delay"]
        candidate = fetch_one(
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
            t = fetch_one(conn, "INSERT INTO ingest.physical_transmission (organization_id, communication_device_id, "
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

    def recorded(self, msg: Message) -> str | None:
        """The duplicate status recorded for this message when it came in, in the terms of ``correlate``."""
        row = fetch_one(self.conn, "SELECT correlation_status, is_representative FROM ingest.transmission_observation "
                                   "WHERE raw_message_id = %s AND raw_message_received_at = %s AND superseded_by IS NULL",
                        msg.raw["id"], msg.raw["received_at"])
        if row is None:
            return None
        return "first" if row["is_representative"] else row["correlation_status"]
