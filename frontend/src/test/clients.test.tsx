import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, useLocation } from "react-router-dom";
import { beforeEach, describe, expect, it } from "vitest";
import { AppRoutes } from "../App";
import { SessionProvider } from "../auth/session";
import { fakeApi, ME } from "./fakeApi";

const STAFF = { ...ME, permissions: ["client.manage"] };

function Where() {
  const l = useLocation();
  return <output aria-label="location">{l.pathname + l.search}</output>;
}
function renderAt(path: string) {
  return render(<MemoryRouter initialEntries={[path]}><SessionProvider><AppRoutes /><Where /></SessionProvider></MemoryRouter>);
}
const where = () => screen.getByRole("status", { name: "location" }).textContent;

beforeEach(() => { document.cookie = "mdms_csrf=tok123; path=/"; });

const cats = [
  { id: "k1", code: "domestic", name: "Domestic", display_order: 10, active: true, clients: 0 },
  { id: "k2", code: "business", name: "Business", display_order: 20, active: true, clients: 1 },
];
const school = { id: "c1", name: "Maradu Primary School", customer_type: "school", reference: "MPS", status: "active", category_id: "k2",
  category: "Business", sites: 1, meters_installed: 2, meters_online: 1, meters_offline: 1, meters_with_alarms: 1,
  meters_delayed: 0, meters_unknown: 0 };
const daily = { id: "rp", name: "Daily reporting", source: "organization", basis: "provisional_default", expected_seconds: 86400, offline_after_seconds: 259200 };
const usage = (v: string | null, status = "complete") => ({ value: v, unit: "m3", status, lower_bound: false, coverage: "1", flags: [] });
const meter = (id: string, number: string, online: boolean) => ({
  meter_id: id, meter_number: number, serial: `S-${id}`, site_id: "s1", site_name: "Main campus", measurement_point_id: "p1",
  measurement_point_name: number === "N-1" ? "Bulk" : "Kitchen", purpose: "bulk_supply", installation_uncertain: false,
  last_uplink_at: online ? new Date(Date.now() - 3600e3).toISOString() : "2026-12-01T00:00:00Z", last_uplink_basis: "gateway_time",
  best_gateway: "gw-1", rssi: -110, snr: "-7", gateway_count: 2, online, offline_since: online ? null : "2026-12-01T00:00:00Z",
  clock_check_failed: false, last_reading_suspect: false, last_uplink_not_decoded: false, active_alarms: online ? [] : ["leak_alarm"],
  communication: { state: online ? "online" : "offline", last_uplink_at: online ? new Date(Date.now() - 3600e3).toISOString() : "2026-12-01T00:00:00Z",
    last_uplink_basis: "gateway_time", delayed_from: null, offline_from: null, profile: daily },
  usage_today: usage("1.25"), usage_month_to_date: usage("15854"),
  last_readings: [{ register: "fwd", value: "701827", unit: "m3", measured_at: "2026-12-21T04:25:20Z", quality_status: "accepted" }],
  latest_measurements: [{ type: "battery_voltage", category: "diagnostic", value: "3600", unit: "mV", measured_at: "2026-12-21T04:25:20Z" }],
});
const detail = { client: { ...school, created_at: "2026-10-01T00:00:00Z" },
  sites: [{ id: "s1", name: "Main campus", address: "Plot 15736", since: "2026-10-01T00:00:00Z", measurement_points: 2 }],
  meters: [meter("m1", "N-1", true), meter("m2", "N-2", false)] };
const overview = {
  meter: { id: "m1", meter_number: "N-1", serial: "S-m1", model: "M-1", manufacturer: "Maker", custody_since: "2026-10-01T00:00:00Z",
    last_uplink_at: null, last_uplink_basis: null, rssi: -110, snr: "-7", best_gateway: "gw-1", identities: [{ namespace: "lorawan_dev_eui", value: "9CD0" }] },
  communication: { last_received_at: new Date(Date.now() - 3600e3).toISOString(), uplink_at: "2026-12-21T04:25:20Z", uplink_at_basis: "gateway_time",
    gateway_ref: "gw-1", rssi: -110, snr: "-7", gateway_count: 2, state: "online", last_uplink_at: new Date(Date.now() - 3600e3).toISOString(),
    last_uplink_basis: "gateway_time", delayed_from: new Date(Date.now() + 23 * 3600e3).toISOString(), offline_from: null, profile: daily },
  installation: { installation_id: "i1", measurement_point: "Bulk", purpose: "bulk_supply", site_id: "s1", site: "Main campus", address: "Plot 15736",
    client_id: "c1", client: "Maradu Primary School", installed_earliest: "2026-10-13T00:00:00Z", installed_latest: "2026-10-13T00:00:00Z", uncertain: false },
  alarms: [], last_readings: detail.meters[0].last_readings, latest_measurements: detail.meters[0].latest_measurements,
  daily_usage: [
    { day: "2026-12-20", value: "2.5", unit: "m3", status: "complete", lower_bound: false, flags: [], partial_day: false },
    { day: "2026-12-21", value: null, unit: "m3", status: "insufficient", lower_bound: false, flags: [], partial_day: false },
    { day: "2026-12-22", value: "0.75", unit: "m3", status: "partial", lower_bound: true, flags: [], partial_day: true },
  ],
};

describe("client workspace", () => {
  it("filters clients by category, opens a client's installed meters and then a meter profile", async () => {
    const calls = fakeApi({
      "GET /api/me": { body: STAFF },
      "GET /api/client-categories": { body: { categories: cats } },
      "GET /api/clients": { body: { clients: [school] } },
      "GET /api/clients/c1": { body: detail },
      "GET /api/meters/m1/overview": { body: overview },
    });
    renderAt("/clients");
    await userEvent.click(await screen.findByRole("tab", { name: "Business" }));
    expect(where()).toBe("/clients?category=k2");
    expect(calls.filter((c) => c.path === "/api/clients").at(-1)!.query.get("category")).toBe("k2");

    await userEvent.click(await screen.findByRole("link", { name: "Maradu Primary School" }));
    const pane = await screen.findByRole("region", { name: "Selected record" });
    const meters = await within(pane).findByRole("table", { name: "Meters at Main campus" });
    const rows = within(meters).getAllByRole("row").slice(1);
    expect(rows).toHaveLength(2);
    expect(within(rows[0]).getByText("Online")).toBeInTheDocument();
    expect(within(rows[1]).getByText("Offline")).toBeInTheDocument();
    expect(within(rows[1]).getByText("leak_alarm")).toBeInTheDocument();
    expect(within(rows[0]).getByText("15,854 m3")).toBeInTheDocument();      // month to date, thousands separator
    expect(within(rows[0]).getByText(/battery voltage/)).toBeInTheDocument();

    await userEvent.click(within(rows[0]).getByRole("link", { name: "N-1" }));
    expect(where()).toBe("/clients/c1/meters/m1?category=k2");
    const portal = await screen.findByRole("article", { name: "N-1" });                  // the meter has the page to itself
    expect(screen.queryByRole("region", { name: "Selected record" })).toBeNull();
    expect(within(within(portal).getByRole("navigation")).getByRole("link", { name: "Maradu Primary School" })).toHaveAttribute("href", "/clients/c1?category=k2");
  });
});

describe("meter profile", () => {
  const routes = {
    "GET /api/me": { body: STAFF },
    "GET /api/meters": { body: { meters: [] } },
    "GET /api/meters/m1/overview": { body: overview },
    "GET /api/meters/m1/history": { body: { events: [
      { at: "2026-12-21T09:00:00Z", kind: "exception_detected", exception_id: "e1", exception_type: "meter_not_reporting", severity: "warning",
        reason: "No uplink for 3 d", by: { name: null, kind: "system", recorded_at: "2026-12-21T09:00:00Z" } },
      { at: "2026-10-13T08:00:00Z", kind: "installed", client: "Maradu Primary School", site: "Main campus", measurement_point: "Bulk",
        client_id: "c1", earliest: "2026-10-13T06:00:00Z", latest: "2026-10-13T08:00:00Z", reported: "morning of the 13th", superseded: false, correction: false,
        by: { name: "Amy Admin", kind: "user", recorded_at: "2026-10-13T12:00:00Z" } },
      { at: "2026-10-01T00:00:00Z", kind: "custody_start", meter_number: "N-1", by: { name: "Amy Admin", kind: "user", recorded_at: "2026-10-01T00:00:00Z" } },
    ] } },
    "GET /api/meters/m1/timeline": { body: { next_cursor: null, messages: [
      { id: "r2", received_at: "2026-12-21T10:00:00Z", fport: 2, frame_counter: 8, payload_status: "normal", payload_length: 11, decoding: "decoded",
        correlation: null, is_representative: null, gateways: 2, values: [{ kind: "reading", name: "fwd", value: "701827.5", unit: "m3", quality: "accepted" }] },
      { id: "r1", received_at: "2026-12-20T10:00:00Z", fport: 2, frame_counter: 7, payload_status: "normal", payload_length: 11, decoding: "no_frame",
        correlation: null, is_representative: null, gateways: 1, values: [] },
    ] } },
    "GET /api/exceptions": { body: { total: 1, items: [{ id: "e0", type_code: "decoding_failure", category: "data_processing", severity: "warning",
      subject_kind: "meter", subject_key: "m1", status: "resolved", reason: "A payload could not be decoded: payload invalid.",
      first_detected_at: "2026-12-01T09:00:00Z", last_seen_at: "2026-12-01T09:00:00Z", occurrence_count: 1, acknowledged_at: null,
      closed_at: "2026-12-02T09:00:00Z", closed_by_kind: "system", meter_id: "m1", meter_number: "N-1", customer_id: null, customer_name: null,
      site_name: null, meter_register_id: null, integration_id: null, integration_name: null, external_device_ref: null, fport: null,
      suppress_until: null, previous_exception_id: null }] } },
    "GET /api/meters/m1/network": { body: { days: 30, gateways: [
      { gateway_ref: "gw-1", receptions: 40, last_received_at: "2026-12-21T10:00:00Z", avg_rssi: "-110.5", avg_snr: "-7.0", latest_rssi: -112, latest_snr: "-8", min_rssi: -118, max_rssi: -101 },
      { gateway_ref: "gw-2", receptions: 12, last_received_at: "2026-12-21T10:00:00Z", avg_rssi: "-115.0", avg_snr: "-9.5", latest_rssi: -116, latest_snr: "-10", min_rssi: -120, max_rssi: -110 },
    ], uplinks: [{ id: "r2", received_at: "2026-12-21T10:00:00Z", fport: 2, frame_counter: 8, transmission_id: "t1", correlation: null,
      receptions: [{ gateway_ref: "gw-1", rssi: -112, snr: "-8", frequency_hz: 867700000, gateway_time: null, channel: 1 },
                   { gateway_ref: "gw-2", rssi: -116, snr: "-10", frequency_hz: 867700000, gateway_time: null, channel: 1 }] }] } },
  };

  it("shows health with its evidence, and marks incomplete usage days", async () => {
    fakeApi(routes);
    renderAt("/meters/m1");
    const status = (await screen.findByText("Status", { selector: ".tile-label" })).closest(".tile")! as HTMLElement;
    expect(within(status).getByText("Online")).toBeInTheDocument();
    expect(within(status).getByText(/last heard 1 h ago/)).toBeInTheDocument();
    expect(within(status).getByText(/Delayed from .* if nothing arrives/)).toBeInTheDocument();
    const profile = screen.getByRole("region", { name: "Reporting profile" });
    expect(within(profile).getByText(/expected every 24 h, offline after 72 h without an uplink/)).toBeInTheDocument();
    expect(within(profile).getByText("provisional")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Maradu Primary School" })).toHaveAttribute("href", "/clients/c1");
    await userEvent.click(screen.getByText("Show as a table"));
    const table = screen.getAllByRole("table").at(-1)!;
    expect(within(table).getByText(/incomplete, at least this much, today so far/)).toBeInTheDocument();
    expect(within(table).getByText("not enough data")).toBeInTheDocument();
  });

  it("has history, a day-by-day message timeline and the gateways per uplink", async () => {
    fakeApi(routes);
    renderAt("/meters/m1");
    await userEvent.click(await screen.findByRole("tab", { name: "History" }));
    expect(where()).toBe("/meters/m1?tab=history");
    expect(await screen.findByText("Installed at Maradu Primary School · Main campus · Bulk")).toBeInTheDocument();
    expect(screen.getByText(/as reported: “morning of the 13th”/)).toBeInTheDocument();
    expect(screen.getAllByText(/recorded by Amy Admin/)).toHaveLength(2);
    expect(screen.getByRole("link", { name: "open client" })).toHaveAttribute("href", "/clients/c1");
    expect(screen.getByRole("link", { name: "Exception raised: Meter not reporting" })).toHaveAttribute("href", "/exceptions/e1");

    await userEvent.click(screen.getByRole("tab", { name: "Messages" }));
    const mon = await screen.findByRole("region", { name: "Mon 21 Dec 2026" });
    const sun = screen.getByRole("region", { name: "Sun 20 Dec 2026" });
    expect(within(sun).getByText("no_frame")).toBeInTheDocument();
    expect(screen.getByText("701,827.5 m3")).toBeInTheDocument();
    expect(within(mon).getByRole("link", { name: "12:00:00" })).toHaveAttribute("href", "/messages/r2");

    await userEvent.click(screen.getByRole("tab", { name: "Network" }));
    expect(await screen.findByText("-110.5 dBm · -7.0 dB")).toBeInTheDocument();
    const heard = screen.getAllByRole("table")[1];
    expect(within(heard).getAllByText(/gw-/).map((x) => x.textContent)).toEqual(["gw-1", "gw-2"]);

    await userEvent.click(screen.getByRole("tab", { name: "Exceptions" }));
    expect(await screen.findByRole("link", { name: "Decoding failure" })).toHaveAttribute("href", "/exceptions/e0");
    expect(screen.getByText("Resolved")).toBeInTheDocument();
  });
});
