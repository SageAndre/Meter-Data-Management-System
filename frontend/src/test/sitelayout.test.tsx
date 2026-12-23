import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AppRoutes } from "../App";
import { SessionProvider } from "../auth/session";
import { fakeApi, ME } from "./fakeApi";

const STAFF = { ...ME, permissions: ["client.manage", "installation.manage"] };
beforeEach(() => { document.cookie = "mdms_csrf=tok123; path=/"; });

const inst = { id: "i1", meter_position_id: "q2", meter_id: "m1", meter_number: "N-1", serial: "S-1",
  installed_earliest: "2026-10-01T00:00:00Z", installed_latest: "2026-10-03T00:00:00Z", removed_earliest: null, removed_latest: null,
  reported_installed: "early October", reported_removed: null, removal_reason: null, corrects_id: null, recorded_at: "2026-10-04T00:00:00Z",
  possibly_there: true, definitely_there: true, location: null };
const point = (id: string, name: string, purpose: string, pos: string, installation: typeof inst | null = null, third = false) => ({
  id, name, purpose, is_third_party: third, created_at: "2026-10-01T00:00:00Z",
  positions: [{ id: pos, channel: "primary", description: null, installation, history: installation ? [installation] : [] }] });
const rel = (id: string, up: [string, string], down: [string, string]) => ({ id, upstream_point_id: up[0], upstream: up[1], upstream_elsewhere: false,
  downstream_point_id: down[0], downstream: down[1], downstream_elsewhere: false, since: "2026-10-01T00:00:00Z", until: null,
  relationship: "supplies", flow_direction: "forward", basis: "site_survey", basis_reference: null, cycle_exception_ref: null });
const layout = {
  site: { id: "s1", name: "Main campus", address: "Plot 1", latitude: null, longitude: null, created_at: "2026-10-01T00:00:00Z" },
  at: "2026-12-22T10:00:00Z",
  clients: [{ id: "cs1", client_id: "c1", client: "Riverside Estate", since: "2026-10-01T00:00:00Z", until: null, current: true }],
  points: [point("p3", "Block A", "zone", "q3"), point("p2", "Bulk", "bulk_supply", "q2", inst), point("p1", "Utility", "utility_supply", "q1", null, true)],
  relationships: [rel("r1", ["p1", "Utility"], ["p2", "Bulk"]), rel("r2", ["p2", "Bulk"], ["p3", "Block A"])],
};
const clientDetail = { client: { id: "c1", name: "Riverside Estate", customer_type: "estate", reference: null, status: "active",
  created_at: "2026-10-01T00:00:00Z", category_id: null, category: null },
  sites: [{ id: "s1", name: "Main campus", address: "Plot 1", since: "2026-10-01T00:00:00Z", measurement_points: 3 }], meters: [] };
const base = {
  "GET /api/me": { body: STAFF },
  "GET /api/clients": { body: { clients: [] } },
  "GET /api/client-categories": { body: { categories: [] } },
  "GET /api/clients/c1": { body: clientDetail },
  "GET /api/sites/s1": { body: layout },
  "GET /api/installable-meters": { body: { meters: [{ meter_id: "m9", meter_number: "N-9", serial: "S-9", model: "M-1",
    custody_since: "2026-09-01T00:00:00Z", last_installation_end: null }] } },
};
const renderAt = (path: string) =>
  render(<MemoryRouter initialEntries={[path]}><SessionProvider><AppRoutes /></SessionProvider></MemoryRouter>);

describe("site layout", () => {
  it("opens from the client and shows the feeds tree with the meter at each point", async () => {
    fakeApi(base);
    renderAt("/clients/c1");
    await userEvent.click(await screen.findByRole("link", { name: "Open the site Main campus" }));
    const tree = await screen.findByRole("list", { name: "Measurement points by what feeds them" });
    const rows = within(tree).getAllByRole("listitem");
    expect(rows.map((r) => r.getAttribute("aria-label"))).toEqual(["Utility", "Bulk", "Block A"]);
    expect(rows[0]).toHaveTextContent("third party");
    expect(rows[1]).toHaveTextContent(/N-1.*installed between/);
    expect(within(rows[2]).getByRole("button", { name: "Install a meter" })).toBeInTheDocument();
    expect(screen.getByRole("table", { name: "Installation history" })).toHaveTextContent("reported as “early October”");
  });

  it("installs a meter, and explains a refused loop in plain words", async () => {
    const calls = fakeApi({ ...base,
      "POST /api/installations": { status: 201, body: { id: "i9" } },
      "POST /api/point-relationships": { status: 409, body: { error: "hierarchy_cycle" } } });
    renderAt("/clients/c1/sites/s1");
    const tree = await screen.findByRole("list", { name: "Measurement points by what feeds them" });
    await userEvent.click(within(within(tree).getAllByRole("listitem")[2]).getByRole("button", { name: "Install a meter" }));
    const form = screen.getByRole("form", { name: "Install a meter at Block A" });
    await userEvent.selectOptions(await within(form).findByLabelText("Meter"), "m9");
    await userEvent.type(within(form).getByLabelText("Installed at"), "2026-12-20T09:30");
    await userEvent.click(within(form).getByRole("button", { name: "Install a meter" }));
    expect(await screen.findByRole("status")).toHaveTextContent("N-9 installed at Block A.");
    const post = calls.find((c) => c.method === "POST" && c.path === "/api/installations")!;
    expect(post.body).toMatchObject({ meter_id: "m9", meter_position_id: "q3" });
    expect((post.body as { installed_latest?: string }).installed_latest).toBeUndefined();

    await userEvent.click(screen.getByRole("button", { name: "Add a feed" }));
    const feed = screen.getByRole("form", { name: "Add a feed" });
    await userEvent.selectOptions(within(feed).getByLabelText("Feeds from"), "p3");
    await userEvent.selectOptions(within(feed).getByLabelText("Feeds into"), "p1");
    await userEvent.click(within(feed).getByRole("button", { name: "Add a feed" }));
    expect(await within(feed.parentElement!).findByText(/would make water flow in a loop/)).toBeInTheDocument();
  });

  it("records the device's position for an installation, and typed coordinates as typed", async () => {
    vi.stubGlobal("navigator", Object.assign(Object.create(navigator), { geolocation: {
      getCurrentPosition: (ok: PositionCallback) => ok({ coords: { latitude: -24.62820049, longitude: 25.9231, accuracy: 4.46 },
        timestamp: Date.parse("2026-12-22T10:00:00Z") } as GeolocationPosition) } }));
    const calls = fakeApi({ ...base, "POST /api/installations/i1/location": { status: 201, body: { id: "l1", replaces: null } } });
    renderAt("/clients/c1/sites/s1");
    expect(await screen.findByText("no coordinates")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Add coordinates" }));
    const form = screen.getByRole("form", { name: "Coordinates of N-1 at Bulk" });
    await userEvent.click(within(form).getByRole("button", { name: "Use this device's position" }));
    expect(within(form).getByLabelText("Latitude")).toHaveValue(-24.6282);
    await userEvent.click(within(form).getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Coordinates of N-1 saved.")).toBeInTheDocument();
    expect(calls.find((c) => c.method === "POST")!.body).toEqual({ latitude: "-24.628200", longitude: "25.923100", capture_method: "device",
      accuracy_m: "4.5", captured_by: "Amy Admin", captured_at: "2026-12-22T10:00:00.000Z" });

    await userEvent.click(screen.getByRole("button", { name: "Add coordinates" }));
    await userEvent.click(screen.getByRole("button", { name: "Use this device's position" }));
    await userEvent.type(screen.getByLabelText("Latitude"), "1");
    expect(screen.getByText("Recorded as: entered by hand.")).toBeInTheDocument();
    vi.unstubAllGlobals();
  });
});
