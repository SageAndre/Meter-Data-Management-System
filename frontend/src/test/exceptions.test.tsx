import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, useLocation } from "react-router-dom";
import { beforeEach, describe, expect, it } from "vitest";
import { AppRoutes } from "../App";
import { SessionProvider } from "../auth/session";
import { fakeApi, ME } from "./fakeApi";

const MANAGER = { ...ME, permissions: ["exception.manage", "organization.manage"] };

function Where() {
  const l = useLocation();
  return <output aria-label="location">{l.pathname + l.search}</output>;
}
function renderAt(path: string, me = MANAGER) {
  return { me, ...render(<MemoryRouter initialEntries={[path]}><SessionProvider><AppRoutes /><Where /></SessionProvider></MemoryRouter>) };
}
const where = () => screen.getByRole("status", { name: "location" }).textContent;

beforeEach(() => { document.cookie = "mdms_csrf=tok123; path=/"; });

const row = (id: string, type: string, severity: string, extra: Record<string, unknown> = {}) => ({
  id, type_code: type, category: "communication", severity, subject_kind: "meter", subject_key: "m1", status: "open",
  reason: "No uplink for 3 d 18 h; offline after 3 d without an uplink (Daily reporting).",
  first_detected_at: "2026-12-22T08:00:00Z", last_seen_at: "2026-12-22T08:00:00Z", occurrence_count: 1,
  acknowledged_at: null, closed_at: null, closed_by_kind: null, meter_id: "m1", meter_number: "N-001", customer_id: "c1",
  customer_name: "Hill Primary School", site_name: "Main campus", meter_register_id: null, integration_id: null,
  integration_name: null, external_device_ref: null, fport: null, suppress_until: null, previous_exception_id: null, ...extra,
});

const summary = { active: 2, by_severity: { critical: 1, warning: 1, information: 0 },
  by_category: { communication: 2, data_processing: 0, data_quality: 0, asset_operations: 0 },
  last_detection_at: "2026-12-22T09:00:00Z", detector_errors: [] };

const detail = {
  ...row("e1", "meter_not_reporting", "warning"),
  evidence: { last_uplink_at: "2026-12-18T14:00:00Z", last_raw_message_id: "msg-1", profile: "Daily reporting" },
  clearing_evidence: null, close_reason: null, acknowledged_by: null, closed_by: null,
  history: [{ at: "2026-12-22T08:00:00Z", action: "detected", actor_kind: "system", actor: null, reason: "x", evidence: null }],
  occurrences: [{ id: "o1", evidence_key: "silent-since:msg-1", ref_kind: "raw_message", ref_id: "msg-1", observed_at: "2026-12-18T14:00:00Z", detail: {}, recorded_at: "2026-12-22T08:00:00Z" }],
  earlier: [],
};

describe("exceptions", () => {
  it("lists exceptions by severity, filters in the address and opens one beside the list with its evidence", async () => {
    const calls = fakeApi({
      "GET /api/me": { body: MANAGER },
      "GET /api/exceptions": { body: { items: [row("e2", "identity_conflict", "critical", { meter_id: null, meter_number: null,
        external_device_ref: "70B3D5", integration_name: "Network A", customer_name: null }), row("e1", "meter_not_reporting", "warning")], total: 2 } },
      "GET /api/exceptions/summary": { body: summary },
      "GET /api/exceptions/e1": { body: detail },
    });
    renderAt("/exceptions");
    const link = await screen.findByRole("link", { name: "Meter not reporting" });
    const tr = link.closest("tr")!;
    expect(within(tr).getByText("Warning")).toBeInTheDocument();
    expect(within(tr).getByRole("link", { name: "N-001" })).toHaveAttribute("href", "/meters/m1");
    expect(screen.getByText("Device 70B3D5")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("tab", { name: "Closed" }));
    expect(where()).toBe("/exceptions?status=closed");
    expect(calls.filter((c) => c.path === "/api/exceptions").at(-1)!.query.get("status")).toBe("closed");
    await userEvent.click(screen.getByRole("link", { name: "Meter not reporting" }));
    const pane = await screen.findByRole("article", { name: "Exception" });
    expect(where()).toBe("/exceptions/e1?status=closed");
    expect(within(pane).getAllByRole("link", { name: "Open message" })[0]).toHaveAttribute("href", "/messages/msg-1");
    expect(within(pane).getByText("Detected", { selector: "strong" })).toBeInTheDocument();
  });

  it("requires a reason to resolve and sends it", async () => {
    let resolved = false;
    const calls = fakeApi({
      "GET /api/me": { body: MANAGER },
      "GET /api/exceptions": { body: { items: [row("e1", "meter_not_reporting", "warning")], total: 1 } },
      "GET /api/exceptions/summary": { body: summary },
      "GET /api/exceptions/e1": () => ({ body: resolved ? { ...detail, status: "resolved", closed_at: "2026-12-22T10:00:00Z",
        closed_by_kind: "user", closed_by: "Alpha Admin", close_reason: "Battery replaced" } : detail }),
      "POST /api/exceptions/e1/resolve": () => { resolved = true; return { body: { id: "e1", status: "resolved" } }; },
    });
    renderAt("/exceptions/e1");
    await userEvent.click(await screen.findByRole("button", { name: "Resolve" }));
    const submit = screen.getAllByRole("button", { name: "Resolve" }).at(-1)!;
    expect(submit).toBeDisabled();
    await userEvent.type(screen.getByLabelText("Why (required)"), "Battery replaced");
    await userEvent.click(submit);
    const post = calls.find((c) => c.method === "POST")!;
    expect(post.path).toBe("/api/exceptions/e1/resolve");
    expect(post.body).toEqual({ reason: "Battery replaced" });
    expect(post.headers.get("X-CSRF-Token")).toBe("tok123");
    expect(await screen.findByText("“Battery replaced”")).toBeInTheDocument();
  });

  it("hides the actions from someone without exception.manage", async () => {
    fakeApi({
      "GET /api/me": { body: { ...ME, permissions: [] } },
      "GET /api/exceptions": { body: { items: [], total: 0 } },
      "GET /api/exceptions/summary": { body: summary },
      "GET /api/exceptions/e1": { body: detail },
    });
    renderAt("/exceptions/e1");
    await screen.findByRole("article", { name: "Exception" });
    expect(screen.queryByRole("button", { name: "Resolve" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Check now" })).toBeNull();
  });
});
