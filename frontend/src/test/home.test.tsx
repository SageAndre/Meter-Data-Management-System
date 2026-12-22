import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, useLocation } from "react-router-dom";
import { beforeEach, describe, expect, it } from "vitest";
import { AppRoutes } from "../App";
import { SessionProvider } from "../auth/session";
import { fakeApi, ME } from "./fakeApi";

function Where() {
  const l = useLocation();
  return <output aria-label="location">{l.pathname + l.search}</output>;
}
const where = () => screen.getByRole("status", { name: "location" }).textContent;
beforeEach(() => { document.cookie = "mdms_csrf=tok123; path=/"; localStorage.clear(); });

const states = { installed: 3, online: 1, delayed: 1, offline: 1, unknown: 0, registered: 5 };
const exceptions = (focus: string[]) => ({
  active: 2, focus, focus_active: 1,
  by_severity: { critical: 1, warning: 1, information: 0 },
  by_category: { communication: 1, data_processing: 1, data_quality: 0, asset_operations: 0 },
  by_age: { under_1_day: 1, days_1_to_7: 0, over_7_days: 1 },
  top: [{ id: "e1", type_code: "communication_gap", category: "communication", severity: "critical", status: "open",
    reason: "No uplink for 80 hours", detected_at: "2026-12-20T10:00:00Z", meter_id: "m1", meter_number: "N-001" }],
});
const home = (p: string) => ({
  perspective: p, default: { perspective: "technical", source: "role" }, states,
  exceptions: exceptions(p === "technical" ? ["data_processing", "data_quality"] : ["communication", "asset_operations"]),
  ...(p === "operations" ? { clients_needing_attention: [{ id: "c1", name: "Hill Primary School", meters_installed: 3,
    meters_online: 1, meters_delayed: 1, meters_offline: 1, meters_unknown: 0 }] } : {}),
  ...(p === "technical" ? { messages: { received: 40, resolved: 39, not_resolved: 1, decoded: 37, decoded_with_warnings: 1,
    not_decoded: 1, gateways: 2, last_received_at: "2026-12-22T10:00:00Z" } } : {}),
  ...(p === "management" ? { clients: [{ id: "c1", name: "Hill Primary School", meters_installed: 3,
    usage_month_to_date: { start: "", end: "", unit: "m3", value: "12.5", status: "partial", lower_bound: false,
      points: [{ measurement_point_id: "p1", name: "Main", value: "12.5", status: "partial" }] },
    reconciliation: { template: "Utility vs bulk", run_id: "r1", period_start: "2026-11-01T00:00:00Z", period_end: "2026-12-01T00:00:00Z",
      unit: "m3", upstream_total: "100", downstream_total: "92", difference: "8", difference_percent: "8", tolerance_percent: "5",
      assessment: "exceeds_tolerance", finalized_at: "2026-12-02T00:00:00Z" } }] } : {}),
});

describe("home pages", () => {
  it("opens on the role's starting point, switches perspective in the address and keeps a device default", async () => {
    const calls = fakeApi({
      "GET /api/me": { body: { ...ME, default_perspective: { perspective: "technical", source: "role" } } },
      "GET /api/home": (req: { query: URLSearchParams }) => ({ body: home(req.query.get("perspective") ?? "operations") }),
    } as never);
    render(<MemoryRouter initialEntries={["/"]}><SessionProvider><AppRoutes /><Where /></SessionProvider></MemoryRouter>);
    expect(await screen.findByRole("tab", { name: "Technical", selected: true })).toBeInTheDocument();
    expect(await screen.findByText("Decoded with warnings")).toBeInTheDocument();
    expect(screen.getByText(/Your default, from your role\./)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "2" })).toHaveAttribute("href", "/gateways?days=1");
    expect(calls.filter((c) => c.path === "/api/home").at(-1)!.query.get("perspective")).toBe("technical");

    await userEvent.click(screen.getByRole("tab", { name: "Operations" }));
    expect(where()).toBe("/?view=operations");
    const attention = await screen.findByRole("region", { name: "Customers with meters offline or delayed" });
    expect(within(attention).getByRole("link", { name: "Hill Primary School" })).toHaveAttribute("href", "/clients/c1");
    const meters = screen.getByRole("region", { name: "Installed meters" });
    expect(within(meters).getAllByRole("link").map((a) => a.getAttribute("href")))
      .toEqual(["/meters?state=online", "/meters?state=delayed", "/meters?state=offline", "/meters?state=unknown"]);
    expect(screen.getByRole("link", { name: "Communication gap" })).toHaveAttribute("href", "/exceptions/e1");

    await userEvent.click(screen.getByRole("tab", { name: "Management" }));
    const clients = await screen.findByRole("region", { name: "Usage and losses by customer" });
    expect(within(clients).getByText("12.5 m3 (partial)")).toBeInTheDocument();
    expect(within(clients).getByText(/exceeds tolerance/)).toBeInTheDocument();
    await userEvent.click(screen.getByText("Open here by default on this device"));
    expect(localStorage.getItem("mdms.perspective")).toBe("management");
    expect(screen.getByText(/Opens here by default on this device/)).toBeInTheDocument();
  });

  it("lets a user manager set the starting point of a role", async () => {
    const calls = fakeApi({
      "GET /api/me": { body: ME },
      "GET /api/users": { body: { users: [] } },
      "GET /api/roles": { body: { roles: [] } },
      "GET /api/organization/identity-providers": { body: { identity_providers: [] } },
      "GET /api/role-perspectives": { body: { roles: [{ code: "ops", name: "Operator", platform: false, perspective: null, set_at: null }],
        perspectives: ["operations", "technical", "management"] } },
      "PUT /api/role-perspectives/ops": { body: { code: "ops", perspective: "technical" } },
    });
    render(<MemoryRouter initialEntries={["/users"]}><SessionProvider><AppRoutes /></SessionProvider></MemoryRouter>);
    await userEvent.selectOptions(await screen.findByLabelText("Starting point: Operator"), "technical");
    expect(await screen.findByText("Starting point for Operator saved.")).toBeInTheDocument();
    expect(calls.find((c) => c.method === "PUT")!.body).toEqual({ perspective: "technical" });
  });
});
