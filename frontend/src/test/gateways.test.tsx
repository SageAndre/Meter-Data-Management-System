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
beforeEach(() => { document.cookie = "mdms_csrf=tok123; path=/"; });

const today = new Date().toISOString().slice(0, 10);
const detail = {
  gateway_ref: "gw-1", days: 30, receptions: 42, place: null, earlier_places: [],
  meters: [
    { meter_id: "m1", meter_number: "N-001", customer_id: "c1", customer_name: "Hill Primary School", receptions: 40,
      last_received_at: "2026-12-22T10:00:00Z", avg_rssi: "-104.5", avg_snr: "3.1", latest_rssi: -101, latest_snr: "4" },
    { meter_id: null, meter_number: null, customer_id: null, customer_name: null, receptions: 2,
      last_received_at: "2026-12-22T09:00:00Z", avg_rssi: "-118.0", avg_snr: "-9.0", latest_rssi: -118, latest_snr: "-9" },
  ],
  daily: [{ day: today, receptions: 12, meters: 1, avg_rssi: "-104.0", avg_snr: "3.0" }],
  recent: [{ raw_message_id: "r9", received_at: "2026-12-22T10:00:00Z", rssi: -101, snr: "4", meter_id: "m1", meter_number: "N-001",
    external_device_ref: "AA", fport: 10 }],
};

describe("gateway view", () => {
  it("lists gateways, keeps the period in the address and opens one with its meters, signal and receptions", async () => {
    const calls = fakeApi({
      "GET /api/me": { body: ME },
      "GET /api/gateways": { body: { days: 30, gateways: [
        { gateway_ref: "gw-1", receptions: 42, meters: 1, unresolved_receptions: 2, last_received_at: "2026-12-22T10:00:00Z", avg_rssi: "-105.0", avg_snr: "2.5", place: null },
      ] } },
      "GET /api/gateways/gw-1": { body: detail },
    });
    render(<MemoryRouter initialEntries={["/gateways"]}><SessionProvider><AppRoutes /><Where /></SessionProvider></MemoryRouter>);
    await screen.findByRole("link", { name: "gw-1" });
    expect(screen.getByText("Not resolved to a meter: 2")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("tab", { name: "Last 7 days" }));
    expect(where()).toBe("/gateways?days=7");
    expect(calls.filter((c) => c.path === "/api/gateways").at(-1)!.query.get("days")).toBe("7");
    await userEvent.click(screen.getByRole("link", { name: "gw-1" }));
    const pane = await screen.findByRole("article", { name: "Gateway" });
    expect(where()).toBe("/gateways/gw-1?days=7");
    expect(within(pane).getAllByRole("link", { name: "N-001" })[0]).toHaveAttribute("href", "/meters/m1");
    expect(within(pane).getByText("Messages that resolve to no meter")).toBeInTheDocument();
    expect(within(pane).getByRole("img", { name: "Average RSSI (dBm)" })).toBeInTheDocument();
    expect(within(pane).getByRole("link", { name: /22 Dec 2026/ })).toHaveAttribute("href", "/messages/r9");
  });

  it("records where a gateway is, and asks why when that changes", async () => {
    const place = { id: "p1", name: "Water tower", latitude: "-24.650000", longitude: "25.910000", captured_at: "2026-12-01T08:00:00Z", captured_by: "K. Moeng",
      capture_method: "manual", accuracy_m: null };
    const calls = fakeApi({ "GET /api/me": { body: { ...ME, permissions: [...ME.permissions, "integration.manage", "client.manage"] } }, "GET /api/gateways": { body: { days: 30, gateways: [] } },
      "GET /api/gateways/gw-1": { body: { ...detail, place } }, "POST /api/gateways/gw-1/place": { status: 201, body: { id: "p2", replaces: "p1" } } });
    render(<MemoryRouter initialEntries={["/gateways/gw-1"]}><SessionProvider><AppRoutes /></SessionProvider></MemoryRouter>);
    const section = await screen.findByRole("region", { name: "Where the gateway is" });
    expect(within(section).getByRole("link", { name: "Show on the map" })).toHaveAttribute("href", "/map?layers=gateways&gateway=gw-1");
    await userEvent.click(within(section).getByRole("button", { name: "Change coordinates" }));
    await userEvent.type(screen.getByLabelText("Latitude"), "-24.66");
    await userEvent.type(screen.getByLabelText("Longitude"), "25.92");
    await userEvent.type(screen.getByLabelText("Captured by"), "T. Dube");
    await userEvent.type(screen.getByLabelText("Captured at"), "2026-12-20T09:00");
    await userEvent.type(screen.getByLabelText("Why the coordinates change"), "Moved to the reservoir");
    await userEvent.click(within(section).getByRole("button", { name: "Save" }));
    expect(calls.find((c) => c.method === "POST")!.body).toMatchObject({ name: "Water tower", latitude: "-24.66", longitude: "25.92",
      capture_method: "manual", reason: "Moved to the reservoir" });
  });
});
