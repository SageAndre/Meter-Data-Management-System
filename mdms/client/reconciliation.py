"""Reconciliation templates and runs (client view design v0.1 §8, CV-P9, CV-P10).

One mechanism for every client type and level: upstream points against downstream points (utility vs
bulk, bulk vs zones, a zone vs its houses), or a single point with nothing upstream (usage only).

For each point the input is our meters' usage when the point has an installation in the period,
otherwise usage from utility figures (the utility's meter is not on our network). Totals are exact;
difference = upstream - downstream, difference % of upstream. A negative difference is reported and
flagged ``downstream_exceeds_upstream``, never adjusted away. The assessment is ``not_assessable`` when
any input is partial or insufficient, or the upstream total is zero while the downstream isn't.

Runs as mdms_app in a verified session; row-level security and the database guards enforce who may
compute and finalize.
"""

from __future__ import annotations

import datetime as dt
from fractions import Fraction

from psycopg.types.json import Jsonb

from mdms.client.usage import fraction_to_decimal, usage
from mdms.client.utility import utility_usage

ENGINE_VERSION = "reconciliation-1"


def _text(x: Fraction | None) -> str | None:
    if x is None:
        return None
    return fraction_to_decimal(x) or f"{x.numerator}/{x.denominator}"


def create_template(conn, customer_id, name, upstream, downstream, unit="m3", tolerance_percent=None) -> dict:
    org = conn.execute("SELECT tenancy.current_org() AS o").fetchone()["o"]
    t = conn.execute("INSERT INTO client.reconciliation_template (organization_id, customer_id, name) VALUES (%s,%s,%s) "
                     "RETURNING id", (org, customer_id, name)).fetchone()["id"]
    return new_version(conn, t, upstream, downstream, unit, tolerance_percent)


def new_version(conn, template_id, upstream, downstream, unit="m3", tolerance_percent=None) -> dict:
    org = conn.execute("SELECT tenancy.current_org() AS o").fetchone()["o"]
    v = conn.execute(
        "INSERT INTO client.reconciliation_template_version (organization_id, template_id, version, unit, tolerance_percent, "
        "created_by) SELECT %s, %s, coalesce(max(version), 0) + 1, %s, %s, tenancy.current_user_id() "
        "FROM client.reconciliation_template_version WHERE template_id = %s RETURNING id, version",
        (org, template_id, unit, tolerance_percent, template_id)).fetchone()
    for side, points in (("upstream", upstream), ("downstream", downstream)):
        for p in points:
            conn.execute("INSERT INTO client.reconciliation_template_point VALUES (%s,%s,%s,%s)", (org, v["id"], p, side))
    return {"template_id": template_id, "version_id": v["id"], "version": v["version"]}


def suggest_downstream(conn, upstream_point, at: dt.datetime | None = None) -> list:
    """The points directly fed by a point in the hierarchy valid at a time; staff may add or remove any."""
    rows = conn.execute("SELECT point_id FROM client.downstream_points(%s, coalesce(%s, now())) WHERE depth = 1 "
                        "ORDER BY point_id", (upstream_point, at)).fetchall()
    return [r["point_id"] for r in rows]


def _point_usage(conn, point, start, end, unit):
    has_meter = conn.execute(
        "SELECT EXISTS (SELECT 1 FROM client.meter_installation i JOIN client.meter_position p ON p.id = i.meter_position_id "
        "WHERE p.measurement_point_id = %s AND i.superseded_by IS NULL AND i.occupancy && tstzrange(%s,%s,'[)')) AS e",
        (point, start, end)).fetchone()["e"]
    if has_meter:
        u = usage(conn, point, start, end, unit)
        return "meter_readings", u.value, u.status, u.flags, u.as_dict(), []
    has_figures = conn.execute("SELECT EXISTS (SELECT 1 FROM client.utility_figure WHERE measurement_point_id = %s "
                               "AND status <> 'superseded') AS e", (point,)).fetchone()["e"]
    if has_figures:
        u = utility_usage(conn, point, start, end, unit)
        return "utility_figures", u.value, u.status, u.flags, u.as_dict(), u.figures_used
    return "none", None, "insufficient", ["no_source"], {"flags": ["no_source"]}, []


def compute_run(conn, template_version_id, start: dt.datetime, end: dt.datetime,
                supersedes=None, reason: str | None = None) -> dict:
    """Compute a draft run for a template version and period, store it with every input, return it."""
    ver = conn.execute("SELECT v.*, t.customer_id FROM client.reconciliation_template_version v "
                       "JOIN client.reconciliation_template t ON t.id = v.template_id WHERE v.id = %s",
                       (template_version_id,)).fetchone()
    if ver is None:
        raise LookupError("template version not found")
    points = conn.execute("SELECT tp.measurement_point_id AS id, tp.side, mp.name, mp.is_third_party "
                          "FROM client.reconciliation_template_point tp JOIN client.measurement_point mp "
                          "ON mp.id = tp.measurement_point_id WHERE tp.template_version_id = %s "
                          "ORDER BY tp.side DESC, mp.name", (template_version_id,)).fetchall()
    policy = conn.execute("SELECT client.policy_parameters('reconciliation', %s) AS r, "
                          "client.policy_parameters('usage', %s) AS u", (end, end)).fetchone()
    unit = ver["unit"]

    inputs, figures, flags = [], set(), set()
    totals = {"upstream": Fraction(0), "downstream": Fraction(0)}
    statuses = []
    for p in points:
        source, value, status, in_flags, detail, used = _point_usage(conn, p["id"], start, end, unit)
        inputs.append({"measurement_point_id": p["id"], "name": p["name"], "side": p["side"], "source": source,
                       "value": value, "status": status, "flags": list(in_flags), "usage": detail})
        figures.update(used)
        statuses.append(status)
        if value is not None:
            totals[p["side"]] += value

    upstream_points = [p for p in points if p["side"] == "upstream"]
    up = totals["upstream"] if upstream_points else None
    down = totals["downstream"]
    difference = percent = None
    tolerance = ver["tolerance_percent"]
    if tolerance is None and upstream_points:
        key = "utility_vs_bulk" if any(p["is_third_party"] for p in upstream_points) else "bulk_vs_zones"
        tol_text = policy["r"].get("tolerance_percent", {}).get(key)
        tolerance = None if tol_text is None else tol_text
    tol = None if tolerance is None else Fraction(str(tolerance))

    if not upstream_points:
        assessment = "usage_only"
        if any(s in ("partial", "insufficient") for s in statuses):
            flags.add("inputs_incomplete")
    else:
        difference = up - down
        if difference < 0:
            flags.add("downstream_exceeds_upstream")
        if up != 0:
            percent = difference / up * 100
        if any(s in ("partial", "insufficient") for s in statuses):
            assessment = "not_assessable"
            flags.add("inputs_incomplete")
        elif up == 0:
            assessment = "within_tolerance" if down == 0 else "not_assessable"
        elif tol is None:
            assessment = "not_assessable"
            flags.add("no_tolerance")
        else:
            assessment = "within_tolerance" if abs(percent) <= tol else "exceeds_tolerance"
    for i in inputs:
        flags.update(f"input:{f}" for f in i["flags"] if f in (
            "coverage_below_policy", "interpolated", "clock_fallback", "rollover", "replacement", "prorated",
            "suspect_input", "unverified", "open_boundary", "inexact_decimal"))

    result = {"engine_version": ENGINE_VERSION, "period": [start.isoformat(), end.isoformat()], "unit": unit,
              "upstream_total": _text(up), "downstream_total": _text(down), "difference": _text(difference),
              "difference_percent": _text(percent), "tolerance_percent": None if tol is None else _text(tol),
              "assessment": assessment, "flags": sorted(flags),
              "inputs": [{**i, "measurement_point_id": str(i["measurement_point_id"]), "value": _text(i["value"])}
                         for i in inputs]}
    org = conn.execute("SELECT tenancy.current_org() AS o").fetchone()["o"]
    run = conn.execute(
        "INSERT INTO client.reconciliation_run (organization_id, template_version_id, period, unit, upstream_total, "
        "downstream_total, difference, difference_percent, tolerance_percent, assessment, flags, result, policy, "
        "engine_version, created_by, supersedes_id, supersede_reason) VALUES (%s,%s,tstzrange(%s,%s,'[)'),%s,%s,%s,%s,%s,%s,"
        "%s,%s,%s,%s,%s,tenancy.current_user_id(),%s,%s) RETURNING id",
        (org, template_version_id, start, end, unit, _text(up), _text(down), _text(difference), _text(percent),
         None if tol is None else fraction_to_decimal(tol), assessment, sorted(flags), Jsonb(result),
         Jsonb({**policy["r"], "usage": policy["u"]}), ENGINE_VERSION, supersedes, reason)).fetchone()["id"]
    for i in inputs:
        conn.execute("INSERT INTO client.reconciliation_run_input VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                     (org, run, i["measurement_point_id"], i["side"], i["source"], _text(i["value"]), i["status"],
                      i["flags"], Jsonb(i["usage"])))
    for f in figures:
        conn.execute("INSERT INTO client.reconciliation_run_figure VALUES (%s,%s,%s)", (org, run, f))
    return {"run_id": run, **result}


def finalize(conn, run_id) -> None:
    conn.execute("UPDATE client.reconciliation_run SET status = 'final' WHERE id = %s", (run_id,))


def supersede(conn, run_id, reason: str) -> dict:
    """Recompute a final run for the same template version and period; the old run is kept, superseded."""
    old = conn.execute("SELECT template_version_id, lower(period) AS s, upper(period) AS e FROM client.reconciliation_run "
                       "WHERE id = %s", (run_id,)).fetchone()
    new = compute_run(conn, old["template_version_id"], old["s"], old["e"], supersedes=run_id, reason=reason)
    conn.execute("UPDATE client.reconciliation_run SET status = 'superseded', superseded_by = %s WHERE id = %s",
                 (new["run_id"], run_id))
    return new
