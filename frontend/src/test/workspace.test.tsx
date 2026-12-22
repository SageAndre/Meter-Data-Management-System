import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, useLocation } from "react-router-dom";
import { beforeEach, describe, expect, it } from "vitest";
import { AppRoutes } from "../App";
import { SessionProvider } from "../auth/session";
import { fakeApi, ME } from "./fakeApi";

const ADMIN = { ...ME, permissions: ["integration.manage", "meter.register"] };

function Where() {
  const l = useLocation();
  return <output aria-label="location">{l.pathname + l.search}</output>;
}

function renderAt(path: string) {
  return render(<MemoryRouter initialEntries={[path]}><SessionProvider><AppRoutes /><Where /></SessionProvider></MemoryRouter>);
}
const where = () => screen.getByRole("status", { name: "location" }).textContent;

beforeEach(() => { document.cookie = "mdms_csrf=tok123; path=/"; });

const base = { serial: "S", model: "M-1", manufacturer: "Maker", custody_since: "2026-12-01T00:00:00Z", last_uplink_basis: "gateway_time",
  snr: "5.5", best_gateway: "gw", identities: [], gateway_count: 1, communication_state: "online", reporting_profile_id: "rp",
  reporting_profile_name: "Daily", reporting_profile_source: "organization", reporting_profile_basis: "provisional_default",
  expected_seconds: 86400, offline_after_seconds: 259200, delayed_from: null, offline_from: null };
const meters = [
  { ...base, id: "m1", meter_number: "N-001", last_uplink_at: "2026-12-19T10:00:00Z", rssi: -110 },
  { ...base, id: "m2", meter_number: "N-002", last_uplink_at: "2026-12-20T10:00:00Z", rssi: -90 },
];
const detail = (id: string, number: string) => ({ meter: { ...base, id, meter_number: number }, communication: { state: "unknown", last_uplink_at: null,
  last_uplink_basis: null, delayed_from: null, offline_from: null, profile: null }, installation: null,
  alarms: [], last_readings: [], latest_measurements: [], daily_usage: [] });

describe("list beside detail", () => {
  it("opens a meter beside the list and keeps search, sort and selection in the address", async () => {
    const calls = fakeApi({
      "GET /api/me": { body: ADMIN },
      "GET /api/meters": { body: { meters } },
      "GET /api/meters/m2/overview": { body: detail("m2", "N-002") },
    });
    renderAt("/meters?q=N-0");
    expect(await screen.findByRole("link", { name: "N-001" })).toHaveAttribute("href", "/meters/m1?q=N-0");

    // Sort by last uplink, newest first: the order changes and the address remembers it.
    await userEvent.click(screen.getByRole("button", { name: "Last uplink" }));
    await userEvent.click(screen.getByRole("button", { name: /Last uplink/ }));
    expect(where()).toBe("/meters?q=N-0&sort=-last_uplink");
    const rows = () => within(screen.getAllByRole("table")[0]).getAllByRole("row").slice(1).map((r) => r.querySelector("a")!.textContent);
    expect(rows()).toEqual(["N-002", "N-001"]);

    await userEvent.click(screen.getByRole("link", { name: "N-002" }));
    const pane = await screen.findByRole("region", { name: "Selected record" });
    expect(await within(pane).findByRole("heading", { name: "N-002" })).toBeInTheDocument();
    expect(where()).toBe("/meters/m2?q=N-0&sort=-last_uplink");
    expect(rows()).toEqual(["N-002", "N-001"]);                  // the list stayed as it was
    expect(screen.getByRole("link", { name: "N-002" }).closest("tr")).toHaveAttribute("aria-selected", "true");
    expect(calls.filter((c) => c.path === "/api/meters").length).toBe(1);  // opening a record does not reload the list

    await userEvent.click(within(pane).getByRole("link", { name: "Close" }));
    expect(where()).toBe("/meters?q=N-0&sort=-last_uplink");
    expect(screen.queryByRole("region", { name: "Selected record" })).toBeNull();
  });

  it("shows an integration's registrations beside the integration list", async () => {
    fakeApi({
      "GET /api/me": { body: ADMIN },
      "GET /api/integrations": { body: { integrations: [{ id: "i1", name: "Network A", integration_type: "chirpstack_v4", status: "active",
        open_registrations: 1, last_delivery_at: null, max_delivery_delay_seconds: 7200, config: {} }] } },
      "GET /api/integrations/i1/registrations": { body: { registrations: [{ id: "g1", external_device_ref: "AABB", namespace: "lorawan_dev_eui",
        identity_value: "AABB", meter_number: "N-001", valid_from: "2026-12-01T00:00:00Z", valid_until: null }] } },
    });
    renderAt("/integrations/i1");
    const pane = await screen.findByRole("region", { name: "Selected record" });
    expect(await within(pane).findByRole("heading", { name: "Network A" })).toBeInTheDocument();
    expect(await within(pane).findByText("N-001")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Network A" }).closest("tr")).toHaveAttribute("aria-selected", "true");
  });
});

describe("unified search", () => {
  const results = [
    { type: "meter", id: "m1", label: "N-001", detail: "Maker M-1 · S", matched_on: ["meter_number"], meter_id: "m1", integration_id: null },
    { type: "device_identity", id: "d1", label: "0011", detail: "lorawan_dev_eui", matched_on: ["identity"], meter_id: null, integration_id: null },
    { type: "client", id: "c1", label: "Hill School", detail: "school", matched_on: ["name"], meter_id: null, integration_id: null },
  ];

  it("groups results by type and opens a meter from the search box", async () => {
    const calls = fakeApi({
      "GET /api/me": { body: ADMIN },
      "GET /api/search": { body: { query: "00", results } },
      "GET /api/meters": { body: { meters } },
      "GET /api/meters/m1/overview": { body: detail("m1", "N-001") },
    });
    renderAt("/");
    await userEvent.type(await screen.findByRole("searchbox", { name: "Search everything" }), "00");
    const panel = await screen.findByRole("region", { name: "Search results" });
    expect(within(panel).getByRole("group", { name: "Meters" })).toBeInTheDocument();
    const devices = within(panel).getByRole("group", { name: "Device IDs" });
    expect(within(devices).getByText(/not linked to a meter now/)).toBeInTheDocument();
    expect(within(within(panel).getByRole("group", { name: "Customers" })).getByRole("link", { name: /Hill School/ })).toHaveAttribute("href", "/clients/c1");
    expect(calls.find((c) => c.path === "/api/search")).toBeTruthy();

    await userEvent.click(within(panel).getByRole("link", { name: /N-001/ }));
    expect(where()).toBe("/meters/m1");
    expect(screen.queryByRole("region", { name: "Search results" })).toBeNull();
  });

  it("opens the full results page on Enter", async () => {
    fakeApi({ "GET /api/me": { body: ADMIN }, "GET /api/search": { body: { query: "hill", results } } });
    renderAt("/");
    await userEvent.type(await screen.findByRole("searchbox", { name: "Search everything" }), "hill{Enter}");
    expect(where()).toBe("/search?q=hill");
    expect(await screen.findByRole("heading", { name: "Results for “hill”" })).toBeInTheDocument();
  });
});
