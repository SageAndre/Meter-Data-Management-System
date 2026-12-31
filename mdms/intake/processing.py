"""The processing worker (layers 2 and 3) for one raw message.

Runs as mdms_app inside a verified session for exactly one organization (spec v0.2 §2.2). The
caller owns the transaction. Steps, each recorded with its evidence:

1. Resolution (`MeterResolver`): which meter sent the message, within the delivery-delay window (D-31). A message
   whose window touches a change of link is ambiguous, never attributed to a newly assigned
   meter.
2. Duplicate correlation (`DuplicateCorrelator`), only when the integration enables it (D-13, D-29, D-30).
3. Decoding (`MessageDecoder`): Stage A decoder selection from assignments, the generic engine, timestamp
   normalization with the configured clock conventions (D-35, D-36).
4. Observations (`ObservationRecorder`): readings, measurements and events placed in time by D-37, with every fallback
   marked.

Nothing here knows any manufacturer, model or fPort.
"""

from __future__ import annotations

import datetime as dt

from mdms.intake.duplicate_correlator import DuplicateCorrelator
from mdms.intake.message import Lookups, Message, Result, fetch_one
from mdms.intake.message_decoder import MessageDecoder
from mdms.intake.meter_resolver import MeterResolver
from mdms.intake.observation_recorder import ObservationRecorder


class MessageProcessor:
    """Runs the four steps in order. conn: a transaction as mdms_app with a verified session token. ``look``:
    shared by the messages of one batch in that transaction."""

    def __init__(self, conn, look: Lookups | None = None):
        self.conn, self.look = conn, look or Lookups(conn)
        self.resolver = MeterResolver(conn, self.look)
        self.correlator = DuplicateCorrelator(conn)
        self.decoder = MessageDecoder(conn, self.look)
        self.recorder = ObservationRecorder(conn, self.look)

    def process(self, raw_message_id, received_at: dt.datetime) -> Result:
        raw = fetch_one(self.conn, "SELECT * FROM ingest.raw_message WHERE id = %s AND received_at = %s",
                        raw_message_id, received_at)
        if raw is None:
            raise LookupError("raw message not found in this organization")
        integration = self.look.one("SELECT * FROM ingest.integration WHERE id = %s", raw["integration_id"])
        result = Result(raw_message_id)
        done = fetch_one(self.conn, "SELECT id, outcome FROM decoding.decoded_message WHERE raw_message_id = %s "
                                    "AND raw_message_received_at = %s AND is_current", raw_message_id, received_at)
        if done:
            # Already processed. Reprocessing with another decoder version is a separate, explicit run.
            result.decoded_message_id, result.decode_outcome = done["id"], done["outcome"]
            result.notes.append("already_processed")
            return result
        msg = Message(raw, integration, result)
        msg.resolution = self.resolver.resolve(msg)
        result.resolution_id, result.resolution_outcome = msg.resolution["id"], msg.resolution["outcome"]
        if msg.resolution["outcome"] == "resolved":
            result.correlation = msg.correlation = self.correlator.correlate(msg)
        output, decoded_id = self.decoder.decode(msg)
        self.recorder.record(msg, output, decoded_id)
        return result


def process(conn, raw_message_id, received_at: dt.datetime, look: Lookups | None = None) -> Result:
    """Process one raw message (see ``MessageProcessor``)."""
    return MessageProcessor(conn, look).process(raw_message_id, received_at)
