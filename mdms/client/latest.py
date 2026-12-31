"""The latest values a meter has sent, for the screens that show a meter at a glance."""

from __future__ import annotations

from typing import Any


class LatestValues:
    """For each of the given meters: the latest current reading per register, and the latest diagnostic, status
    or signal measurement per type (battery, temperature, ...: whatever its decoder produces).

    The latest row is found first, per register or type through its index, and only then is the message it came
    from looked up. Looking that up for every stored row is what made the client page slow."""

    CATEGORIES = ("diagnostic", "status", "signal")

    def __init__(self, conn, meter_ids: list[Any]):
        self.conn, self.meter_ids = conn, list(meter_ids)

    def by_meter(self) -> dict[Any, dict[str, list[dict]]]:
        out: dict = {m: {"last_readings": [], "latest_measurements": []} for m in self.meter_ids}
        if not self.meter_ids:
            return out
        for key, rows in (("last_readings", self._readings()), ("latest_measurements", self._measurements())):
            for r in rows:
                out[r.pop("meter_id")][key].append(r)
        return out

    def _readings(self) -> list[dict]:
        return self.conn.execute("""
            SELECT reg.meter_id, mr.register_code AS register, r.value::text AS value, r.unit, r.measured_at,
                   r.quality_status, d.raw_message_id
              FROM registry.meter_register reg
              JOIN catalog.meter_model_register mr ON mr.id = reg.meter_model_register_id
             CROSS JOIN LATERAL (
                   SELECT x.value, x.unit, x.measured_at, x.quality_status, x.decoded_message_id, x.decoded_received_at
                     FROM observation.meter_reading x
                    WHERE x.organization_id = (SELECT tenancy.current_org()) AND x.meter_id = reg.meter_id
                      AND x.meter_register_id = reg.id AND x.superseded_by IS NULL
                    ORDER BY x.measured_at DESC, x.received_at DESC LIMIT 1) r
              LEFT JOIN decoding.decoded_message d ON d.id = r.decoded_message_id
                                                  AND d.raw_message_received_at = r.decoded_received_at
             WHERE reg.meter_id = ANY(%s)
             ORDER BY reg.meter_id, reg.id""", (self.meter_ids,)).fetchall()

    def _measurements(self) -> list[dict]:
        return self.conn.execute("""
            SELECT m.meter_id, t.code AS type, t.category,
                   coalesce(r.value_numeric::text, r.value_text, r.value_bool::text) AS value, r.unit, r.measured_at,
                   d.raw_message_id
              FROM unnest(%s::uuid[]) AS m(meter_id)
              JOIN catalog.measurement_type t ON t.category = ANY(%s)
             CROSS JOIN LATERAL (
                   SELECT x.value_numeric, x.value_text, x.value_bool, x.unit, x.measured_at, x.decoded_message_id,
                          x.decoded_received_at
                     FROM observation.measurement x
                    WHERE x.organization_id = (SELECT tenancy.current_org()) AND x.meter_id = m.meter_id
                      AND x.measurement_type_id = t.id AND x.superseded_by IS NULL
                    ORDER BY x.measured_at DESC, x.received_at DESC LIMIT 1) r
              LEFT JOIN decoding.decoded_message d ON d.id = r.decoded_message_id
                                                  AND d.raw_message_received_at = r.decoded_received_at
             ORDER BY m.meter_id, t.id""", (self.meter_ids, list(self.CATEGORIES))).fetchall()
