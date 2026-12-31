"""Starting points (W6, OW-P1): one home page per perspective, and the default perspective per role.

A perspective is a starting page and a default level of detail, never a permission. Every figure here is
read under the organization's row-level security from records other screens already show, and each one
links to the list it summarizes.

- Operations: meters by communication state, exceptions in the communication and asset categories, and
  the clients with meters that are offline or delayed.
- Technical: exceptions in the processing and data quality categories, messages of the last 24 hours by
  outcome (resolution and decoding), and gateways heard.
- Management (OW-Q5, answered with W6): meters by state, open exceptions by category, severity and age,
  and per client the usage this month at its top-level measured points and the latest final
  reconciliation.
"""

from __future__ import annotations

import datetime as dt
from fractions import Fraction
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from mdms.api.deps import tenant_tx
from mdms.api.exceptions import CATEGORIES, SEVERITIES, _SEVERITY_ORDER
from mdms.client.usage import UsageCalculator, fraction_to_decimal

router = APIRouter(prefix="/api", tags=["home"])

Perspective = Literal["operations", "technical", "management"]
PERSPECTIVES = ("operations", "technical", "management")
_FOCUS = {"operations": ("communication", "asset_operations"),
          "technical": ("data_processing", "data_quality"),
          "management": CATEGORIES}


def default_perspective(conn) -> dict:
    row = conn.execute("SELECT * FROM tenancy.my_default_perspective()").fetchone()
    return {"perspective": row["perspective"], "source": row["source"]}


_OVERVIEW = ("SELECT customer_id AS id, name, meters_installed, meters_online, meters_delayed, meters_offline, "
             "meters_unknown FROM client.client_overview")


def _states(conn, overview: list[dict]) -> dict:
    """Totals over the clients' overview rows (read once per request: the overview is the costly part)."""
    totals = {k: sum(int(c[f"meters_{k}"]) for c in overview) for k in ("installed", "online", "delayed", "offline", "unknown")}
    registered = conn.execute("SELECT count(*) AS n FROM registry.meter").fetchone()["n"]
    return totals | {"registered": registered}


def _exceptions(conn, focus: tuple[str, ...]) -> dict:
    rows = conn.execute("""
        SELECT category, severity,
               CASE WHEN first_detected_at > now() - interval '1 day' THEN 'under_1_day'
                    WHEN first_detected_at > now() - interval '7 days' THEN 'days_1_to_7'
                    ELSE 'over_7_days' END AS age,
               count(*) AS n
          FROM ops.exception WHERE status IN ('open', 'acknowledged')
         GROUP BY 1, 2, 3""").fetchall()
    def total(**match):
        return sum(r["n"] for r in rows if all(r[k] == v for k, v in match.items()))
    top = conn.execute(f"""
        SELECT e.id, e.type_code, e.category, e.severity, e.status, e.reason, e.first_detected_at AS detected_at, e.meter_id,
               cu.meter_number
          FROM ops.exception e
          LEFT JOIN registry.meter_custody cu ON cu.meter_id = e.meter_id AND cu.valid_during @> now()
         WHERE e.status IN ('open', 'acknowledged') AND e.category = ANY (%s)
         ORDER BY {_SEVERITY_ORDER}, e.first_detected_at LIMIT 8""", (list(focus),)).fetchall()
    return {"active": total(),
            "focus": list(focus), "focus_active": sum(total(category=c) for c in focus),
            "by_severity": {s: total(severity=s) for s in SEVERITIES},
            "by_category": {c: total(category=c) for c in CATEGORIES},
            "by_age": {a: total(age=a) for a in ("under_1_day", "days_1_to_7", "over_7_days")},
            "top": top}


def _clients_needing_attention(overview: list[dict]) -> list[dict]:
    rows = [c for c in overview if c["meters_offline"] > 0 or c["meters_delayed"] > 0]
    rows.sort(key=lambda c: c["name"])
    rows.sort(key=lambda c: (c["meters_offline"], c["meters_delayed"]), reverse=True)
    return rows[:10]


def _messages(conn) -> dict:
    r = conn.execute("""
        SELECT count(*) AS received,
               count(*) FILTER (WHERE res.outcome = 'resolved') AS resolved,
               count(*) FILTER (WHERE res.outcome IS DISTINCT FROM 'resolved') AS not_resolved,
               count(*) FILTER (WHERE d.outcome = 'decoded') AS decoded,
               count(*) FILTER (WHERE d.outcome = 'decoded_with_warnings') AS decoded_with_warnings,
               count(*) FILTER (WHERE d.outcome IS NOT NULL AND d.outcome NOT IN ('decoded', 'decoded_with_warnings')) AS not_decoded,
               max(m.received_at) AS last_received_at
          FROM ingest.raw_message m
          LEFT JOIN ingest.message_resolution res ON res.raw_message_id = m.id AND res.raw_message_received_at = m.received_at
                                                 AND res.superseded_by IS NULL
          LEFT JOIN decoding.decoded_message d ON d.raw_message_id = m.id AND d.raw_message_received_at = m.received_at
                                              AND d.is_current
         WHERE m.received_at >= now() - interval '24 hours'""").fetchone()
    g = conn.execute("""
        SELECT count(DISTINCT gateway_ref) AS gateways FROM ingest.gateway_reception
         WHERE raw_message_received_at >= now() - interval '24 hours'""").fetchone()
    last = conn.execute("SELECT max(received_at) AS at FROM ingest.raw_message").fetchone()["at"]
    return dict(r) | {"gateways": g["gateways"], "last_received_at": last}


def _month_start(conn, now: dt.datetime) -> dt.datetime:
    tz = ZoneInfo(conn.execute("SELECT default_time_zone FROM tenancy.organization").fetchone()["default_time_zone"])
    return now.astimezone(tz).replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def _client_figures(conn, unit: str = "m3") -> list[dict]:
    """Per client: usage this month at its top-level measured points (W6-P2), and its latest final
    reconciliation. A top-level point has an installed meter and no current upstream point that is
    also measured for the same client, so nested meters are never added to the meters that feed them."""
    now = conn.execute("SELECT now() AS n").fetchone()["n"]
    start = _month_start(conn, now)
    # The summary is read once; a point is top-level unless a current upstream point is measured for the
    # same client (worked out here rather than with the summary joined to itself, which reads it per row).
    rows = conn.execute("SELECT customer_id, measurement_point_id, measurement_point_name "
                        "FROM client.meter_summary").fetchall()
    measured = {(r["customer_id"], r["measurement_point_id"]) for r in rows}
    upstream: dict = {}
    for r in conn.execute("SELECT downstream_point_id, upstream_point_id FROM client.point_relationship "
                          "WHERE valid_during @> now()").fetchall():
        upstream.setdefault(r["downstream_point_id"], []).append(r["upstream_point_id"])
    points: dict = {}
    installed: dict = {}
    for r in rows:
        cid = r["customer_id"]
        installed[cid] = installed.get(cid, 0) + 1
        if not any((cid, up) in measured for up in upstream.get(r["measurement_point_id"], ())):
            points.setdefault(cid, {})[r["measurement_point_id"]] = r["measurement_point_name"]
    runs = {r["customer_id"]: r for r in conn.execute("""
        SELECT DISTINCT ON (t.customer_id) t.customer_id, t.name AS template, run.id AS run_id,
               lower(run.period) AS period_start, upper(run.period) AS period_end, run.unit,
               run.upstream_total, run.downstream_total, run.difference, run.difference_percent,
               run.tolerance_percent, run.assessment, run.finalized_at
          FROM client.reconciliation_run run
          JOIN client.reconciliation_template_version v ON v.id = run.template_version_id
          JOIN client.reconciliation_template t ON t.id = v.template_id
         WHERE run.status = 'final'
         ORDER BY t.customer_id, upper(run.period) DESC, run.finalized_at DESC""").fetchall()}
    wanted = [(cid, pid) for cid, names in points.items() for pid in names] if start < now else []
    worked_out = dict(zip(wanted, UsageCalculator(conn, unit).calculate([(pid, start, now) for _, pid in wanted])))
    out = []
    for c in conn.execute("SELECT id AS customer_id, name FROM client.customer ORDER BY name").fetchall():
        cid = c["customer_id"]
        total, statuses, lower_bound, used = Fraction(0), set(), False, []
        for pid, name in points.get(cid, {}).items():
            u = worked_out.get((cid, pid))
            if u is None:
                continue
            statuses.add(u.status)
            lower_bound = lower_bound or u.is_lower_bound
            if u.value is not None:
                total += u.value
            used.append({"measurement_point_id": str(pid), "name": name, "value": u.value_decimal, "status": u.status})
        status = ("insufficient" if not used or statuses == {"insufficient"}
                  else "partial" if statuses & {"partial", "insufficient"}
                  else "complete_with_flags" if "complete_with_flags" in statuses else "complete")
        out.append({"id": cid, "name": c["name"], "meters_installed": installed.get(cid, 0),
                    "usage_month_to_date": {"start": start.isoformat(), "end": now.isoformat(), "unit": unit,
                                            "value": fraction_to_decimal(total) if used and status != "insufficient" else None,
                                            "status": status, "lower_bound": lower_bound, "points": used},
                    "reconciliation": runs.get(cid)})
    return out


@router.get("/home")
def home(perspective: Perspective | None = None, conn=Depends(tenant_tx)) -> dict:
    """The home page for a perspective (the user's default when none is given)."""
    default = default_perspective(conn)
    p = perspective or default["perspective"]
    overview = conn.execute(_OVERVIEW).fetchall()
    body = {"perspective": p, "default": default, "states": _states(conn, overview),
            "exceptions": _exceptions(conn, _FOCUS[p])}
    if p == "operations":
        body["clients_needing_attention"] = _clients_needing_attention(overview)
    elif p == "technical":
        body["messages"] = _messages(conn)
    else:
        body["clients"] = _client_figures(conn)
    return body


@router.get("/role-perspectives")
def role_perspectives(conn=Depends(tenant_tx)) -> dict:
    """Roles available here and the default perspective this organization gives each."""
    rows = conn.execute("""
        SELECT r.code, r.name, r.organization_id IS NULL AS platform, rp.perspective, rp.set_at
          FROM tenancy.role r
          LEFT JOIN tenancy.role_perspective rp ON rp.role_id = r.id
         WHERE r.organization_id IS NULL OR r.organization_id = tenancy.current_org()
         ORDER BY r.name""").fetchall()
    return {"roles": rows, "perspectives": list(PERSPECTIVES)}


class RolePerspective(BaseModel):
    perspective: Perspective | None


@router.put("/role-perspectives/{role_code}")
def set_role_perspective(role_code: str, body: RolePerspective, conn=Depends(tenant_tx)) -> dict:
    """Set (or clear, with null) a role's default perspective in this organization. Needs user.manage."""
    if not role_code.strip():
        raise HTTPException(status_code=422, detail="role_required")
    conn.execute("SELECT tenancy.set_role_perspective(%s, %s)", (role_code, body.perspective))
    return {"code": role_code, "perspective": body.perspective}
