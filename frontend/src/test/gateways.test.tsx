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
  gateway_ref: "gw-1", days: 30, receptions: 42,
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
        { gateway_ref: "gw-1", receptions: 42, meters: 1, unresolved_receptions: 2, last_received_at: "2026-12-22T10:00:00Z", avg_rssi: "-105.0", avg_snr: "2.5" },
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
});
