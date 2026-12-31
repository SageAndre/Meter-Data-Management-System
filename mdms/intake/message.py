"""What the steps of processing one message share: the message itself, its result, and the configuration lookups."""

from __future__ import annotations

import bisect
import datetime as dt
from dataclasses import dataclass, field
from typing import Any


def fetch_one(conn, sql: str, *args):
    return conn.execute(sql, args).fetchone()


def fetch_all(conn, sql: str, *args):
    return conn.execute(sql, args).fetchall()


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


@dataclass
class Message:
    """One stored message on its way through the steps. Each step reads what earlier steps established."""

    raw: dict                          # the ingest.raw_message row
    integration: dict
    result: Result
    resolution: dict | None = None     # set once the meter match is known
    correlation: str | None = None     # None, 'first', 'confirmed', 'probable' or 'already_correlated'
    _times: dict | None = None

    def times(self, conn) -> dict:
        """When the message was heard (earliest gateway time), relayed and received. Read once."""
        if self._times is None:
            gateway = fetch_one(conn, "SELECT min(gateway_time) AS t FROM ingest.gateway_reception "
                                      "WHERE raw_message_id = %s AND raw_message_received_at = %s",
                                self.raw["id"], self.raw["received_at"])["t"]
            self._times = {"gateway": gateway, "network": self.raw["network_time"], "received": self.raw["received_at"]}
        return self._times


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
        return self.once((sql, args), lambda: fetch_one(self.conn, sql, *args))

    def during(self, at: dt.datetime, sql: str, *args) -> list[dict]:
        """The rows whose valid_during contains ``at``."""
        rows = self.once((sql, args), lambda: fetch_all(self.conn, sql, *args))
        return [r for r in rows if at in r["valid_during"]]

    def touching(self, earliest: dt.datetime, latest: dt.datetime, sql: str, *args) -> list[dict]:
        """The rows whose valid_during (always half-open, ops.period) overlaps the closed window given."""
        rows = self.once((sql, args), lambda: fetch_all(self.conn, sql, *args))
        return [r for r in rows if (r["valid_during"].lower is None or r["valid_during"].lower <= latest)
                and (r["valid_during"].upper is None or r["valid_during"].upper > earliest)]

    def clock_convention(self, source: str, meter_id, device_id, at: dt.datetime):
        # The answer can only change where some convention starts or ends.
        edges = self.once("convention_edges", lambda: sorted({t for r in fetch_all(
            self.conn, "SELECT lower(valid_during) AS a, upper(valid_during) AS b FROM catalog.clock_convention")
            for t in (r["a"], r["b"]) if t is not None}))
        return self.once(("convention", source, meter_id, device_id, bisect.bisect_right(edges, at)), lambda: fetch_one(
            self.conn, "SELECT * FROM catalog.resolve_clock_convention(tenancy.current_org(), %s, %s, %s, %s)",
            source, meter_id, device_id, at))
