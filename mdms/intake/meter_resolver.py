"""Step 1: which meter sent the message, within the delivery-delay window (D-31)."""

from __future__ import annotations

import datetime as dt

from mdms.intake.message import Lookups, Message, fetch_one


def _event_window(times: dict, max_delay: dt.timedelta) -> tuple[dt.datetime, dt.datetime, dt.datetime, str]:
    if times["gateway"] is not None:
        t = times["gateway"]
        return t, t, t, "gateway_time"
    if times["network"] is not None:
        t = times["network"]
        return t, t, t, "network_time"
    r = times["received"]
    return r, r - max_delay, r, "received_time_widened"


class MeterResolver:
    """Matches a message to a meter and records the match with its evidence. A message whose window touches a
    change of link is ambiguous, never attributed to a newly assigned meter."""

    def __init__(self, conn, look: Lookups):
        self.conn, self.look = conn, look

    def resolve(self, msg: Message) -> dict:
        """The message's current resolution, recorded now if there is none yet."""
        conn, look, raw = self.conn, self.look, msg.raw
        current = fetch_one(conn, "SELECT * FROM ingest.message_resolution WHERE raw_message_id = %s "
                                  "AND raw_message_received_at = %s AND superseded_by IS NULL",
                            raw["id"], raw["received_at"])
        if current:
            return current
        times = msg.times(conn)
        event, earliest, latest, basis = _event_window(times, msg.integration["max_delivery_delay"])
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
        return fetch_one(
            conn,
            "INSERT INTO ingest.message_resolution (organization_id, raw_message_id, raw_message_received_at, "
            "resolution_basis, registration_id, link_id, meter_id, communication_device_id, event_time, "
            "event_time_earliest, event_time_latest, event_time_basis, outcome, reason) "
            "VALUES ((SELECT tenancy.current_org()), %s, %s, 'own_link', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
            "RETURNING *",
            raw["id"], raw["received_at"], registration, link, meter, device,
            event if basis != "received_time_widened" else None, earliest, latest, basis, outcome, reason,
        )
