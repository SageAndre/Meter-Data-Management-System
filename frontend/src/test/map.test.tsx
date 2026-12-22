import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import type { MapMeter } from "../api/types";
import { AppRoutes } from "../App";
import { SessionProvider } from "../auth/session";
import { matches } from "../screens/MapScreen";
import { fakeApi, ME } from "./fakeApi";

// jsdom lays nothing out; the map needs a size to know what is in view.
const size = { clientWidth: 800, clientHeight: 600 };
beforeAll(() => { for (const [k, v] of Object.entries(size)) Object.defineProperty(HTMLElement.prototype, k, { configurable: true, get: () => v }); });
afterAll(() => { for (const k of Object.keys(size)) delete (HTMLElement.prototype as never as Record<string, unknown>)[k]; });

const meter = (n: number, over: Partial<MapMeter> = {}, at: [string, string] | null = ["-24.628200", "25.923100"]): MapMeter => ({
  installation_id: `i${n}`, meter_id: `m${n}`, meter_number: `WM-${n}`, serial: `S-${n}`, model_id: "k1", model: "Maker M-1", client_id: "c1", client: "Hill School",
  site_id: "s1", site: "Main campus", address: "Plot 14", measurement_point: "Bulk", installed_earliest: "2026-10-01T00:00:00Z", installed_latest: "2026-10-01T00:00:00Z",
  communication_state: "online", last_uplink_at: "2026-12-22T10:00:00Z", open_exceptions: 0,
  location: at && { id: `l${n}`, latitude: at[0], longitude: at[1], captured_at: "2026-10-01T00:00:00Z", captured_by: "K. Moeng", capture_method: "device", accuracy_m: "5.0" }, ...over });
const meters = [
  meter(1), meter(2, { communication_state: "offline", open_exceptions: 2 }),                      // the same spot: a bank of meters
  meter(3, { client_id: "c2", client: "River Estate", site_id: "s2", site: "Phase 1", address: null }, ["-24.700000", "25.800000"]),
  meter(4, { measurement_point: "Hostel" }, null),
];
const renderAt = (path: string) => {
  fakeApi({ "GET /api/me": { body: ME }, "GET /api/map/meters": { body: { meters, base_map: null } } });
  return render(<MemoryRouter initialEntries={[path]}><SessionProvider><AppRoutes /></SessionProvider></MemoryRouter>);
};

beforeAll(() => { document.cookie = "mdms_csrf=tok123; path=/"; });

describe("map", () => {
  it("finds meters by number, serial, customer or place, word by word", () => {
    expect(matches(meters[0], { q: "hill plot" })).toBe(true);
    expect(matches(meters[0], { q: "hill phase" })).toBe(false);
    expect(matches(meters[1], { exceptions: "1", state: "offline" })).toBe(true);
    expect(matches(meters[0], { exceptions: "1" })).toBe(false);
  });

  it("groups close meters, names the worst state, and opens one from the list with its details", async () => {
    renderAt("/map");
    const map = await screen.findByRole("region", { name: "Map" });
    expect(within(map).getByTitle("2 meters, 1 offline, 1 online")).toBeInTheDocument();
    expect(within(map).getByTitle("WM-3, Online")).toBeInTheDocument();
    await userEvent.click(within(screen.getByRole("list", { name: "On the map (3)" })).getByRole("button", { name: /WM-2/ }));
    // Zoomed in, the two meters at one spot are separate markers.
    expect(within(map).getByTitle("WM-2, Offline, 2 open")).toBeInTheDocument();
    expect(within(map).getByTitle("WM-1, Online")).toBeInTheDocument();
    const card = screen.getByRole("complementary", { name: "WM-2" });
    expect(card).toHaveTextContent("-24.628200, 25.923100");
    expect(card).toHaveTextContent("captured by K. Moeng");
    expect(within(card).getByRole("link", { name: "Open the meter" })).toHaveAttribute("href", "/meters/m2");
    expect(within(card).getByRole("link", { name: "Hill School" })).toHaveAttribute("href", "/clients/c1");
  });

  it("filters from the address and lists installed meters without coordinates", async () => {
    renderAt("/map?client=c1");
    expect(await screen.findByRole("list", { name: "On the map (2)" })).toBeInTheDocument();
    const site = screen.getByLabelText("Site");
    expect(within(site).queryByRole("option", { name: "Phase 1" })).toBeNull();                     // only this customer's sites
    await userEvent.click(screen.getByRole("button", { name: "No coordinates (1)" }));
    await userEvent.click(screen.getByRole("button", { name: /WM-4/ }));
    const card = screen.getByRole("complementary", { name: "WM-4" });
    expect(within(card).getByRole("link", { name: "Add coordinates" })).toHaveAttribute("href", "/clients/c1/sites/s1");
    await userEvent.selectOptions(screen.getByLabelText("Status"), "offline");
    expect(screen.getByRole("button", { name: "On the map (1)" })).toBeInTheDocument();
    expect(screen.getByText("Every meter that matches has coordinates.")).toBeInTheDocument();
  });

  it("shows gateways and site boundaries as layers of their own, and draws a boundary", async () => {
    const infra = { gateways: [
      { gateway_ref: "gw-1", receptions: 9, meters: 2, unresolved_receptions: 0, last_received_at: "2026-12-22T10:00:00Z", avg_rssi: null, avg_snr: null,
        place: { name: "Water tower", latitude: "-24.65", longitude: "25.91", captured_at: "2026-12-01T08:00:00Z", captured_by: "K. Moeng", capture_method: "manual", accuracy_m: null } },
      { gateway_ref: "gw-2", receptions: 1, meters: 1, unresolved_receptions: 0, last_received_at: "2026-12-22T10:00:00Z", avg_rssi: null, avg_snr: null, place: null }],
      sites: [{ id: "s1", name: "Main campus", address: null, latitude: null, longitude: null, boundary: null, client_id: "c1", client: "Hill School", meters: 3 }] };
    const calls = fakeApi({ "GET /api/me": { body: { ...ME, permissions: [...ME.permissions, "integration.manage", "client.manage"] } }, "GET /api/map/meters": { body: { meters, base_map: null } }, "GET /api/map/infrastructure": { body: infra },
      "PATCH /api/sites/s1": { body: { id: "s1" } } });
    render(<MemoryRouter initialEntries={["/map"]}><SessionProvider><AppRoutes /></SessionProvider></MemoryRouter>);
    const map = await screen.findByRole("region", { name: "Map" });
    expect(calls.some((c) => c.path === "/api/map/infrastructure")).toBe(false);
    await userEvent.click(screen.getByRole("checkbox", { name: "Gateways" }));
    expect(await within(map).findByTitle("Gateway Water tower")).toBeInTheDocument();
    await userEvent.click(within(screen.getByRole("list", { name: "Gateways (2)" })).getByRole("button", { name: /gw-2/ }));
    expect(within(screen.getByRole("complementary", { name: "gw-2" })).getByRole("link", { name: "Open the gateway" })).toHaveAttribute("href", "/gateways/gw-2");
    await userEvent.click(screen.getByRole("checkbox", { name: "Meters" }));
    expect(within(map).queryByTitle(/meters/)).toBeNull();
    await userEvent.click(screen.getByRole("checkbox", { name: "Site boundaries" }));
    await userEvent.click(within(screen.getByRole("list", { name: "Sites (1)" })).getByRole("button", { name: /Main campus/ }));
    await userEvent.click(screen.getByRole("button", { name: "Draw the boundary" }));
    fireEvent.click(map, { clientX: 100, clientY: 100 });
    const corners = screen.getByLabelText(/Corners/);
    expect((corners as HTMLTextAreaElement).value).toMatch(/^-?\d+\.\d{6}, -?\d+\.\d{6}$/);
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
    fireEvent.change(corners, { target: { value: "-24.62, 25.92\n-24.62, 25.93\n-24.63, 25.93" } });
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(calls.find((c) => c.method === "PATCH")!.body).toEqual({ boundary: [[-24.62, 25.92], [-24.62, 25.93], [-24.63, 25.93]] });
  });
});
