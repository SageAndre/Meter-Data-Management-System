import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";
import type { ConsumptionValue } from "../api/types";
import { AppRoutes } from "../App";
import { SessionProvider } from "../auth/session";
import { changeText } from "../screens/Consumption";
import { fakeApi, ME } from "./fakeApi";

const value = (v: string | null, over: Partial<ConsumptionValue> = {}): ConsumptionValue => ({ value: v, approximate: null, unit: "m3", status: "complete", lower_bound: false,
  coverage: "1", flags: [], readings_used: 9, ...over });
const point = { id: "p1", name: "Bulk supply", purpose: "bulk_supply", is_third_party: false, site_id: "s1", site: "Main campus", client_id: "c1", client: "Hill School" };
const period = { first: "2026-12-01", last: "2026-12-22", start: "2026-11-30T22:00:00Z", end: "2026-12-22T10:00:00Z" };
const at = (path: string) => render(<MemoryRouter initialEntries={[path]}><SessionProvider><AppRoutes /></SessionProvider></MemoryRouter>);

describe("readings and consumption", () => {
  it("compares periods only when both are complete", () => {
    expect(changeText(value("120"), value("100"))).toBe("+20%");
    expect(changeText(value("120", { lower_bound: true, status: "partial" }), value("100"))).toBeNull();
    expect(changeText(value("120"), value("0"))).toBeNull();
    expect(changeText(value(null, { approximate: "50.333", status: "complete_with_flags" }), value("100"))).toBe("-50%");
  });

  it("lists consumption by point and opens one with how it was worked out", async () => {
    const calls = fakeApi({ "GET /api/me": { body: ME }, "GET /api/clients": { body: { clients: [] } },
      "GET /api/consumption": { body: { ...period, total: 1, page: 1, page_size: 25, points: [{ ...point, usage: value("1234.5"),
        previous: value("7", { lower_bound: true, status: "partial" }) }] } },
      "GET /api/consumption/p1": { body: { point, ...period, usage: value(null, { approximate: "8.667", status: "complete_with_flags", flags: ["interpolated", "inexact_decimal"] }),
        segments: [{ installation_id: "i1", meter_id: "m1", meter_number: "WM-1", start: period.start, end: period.end, value: "8", approximate: null, readings_used: 9, flags: [] }],
        daily: [{ ...value("2"), day: "2026-12-01", partial_day: false }] } } });
    at("/consumption");
    const row = (await screen.findByRole("link", { name: "Bulk supply" })).closest("tr")!;
    expect(row).toHaveTextContent("1,234.5 m3");
    expect(row).toHaveTextContent("at least 7 m3");
    await userEvent.click(screen.getByRole("button", { name: "Last month" }));
    expect(calls.filter((c) => c.path === "/api/consumption").at(-1)!.query.get("first")).toMatch(/-01$/);
    await userEvent.click(screen.getByRole("link", { name: "Bulk supply" }));
    const pane = await screen.findByRole("article", { name: "Bulk supply" });
    expect(pane).toHaveTextContent("≈ 8.667 m3");
    expect(within(pane).getByText("Worked out between the readings either side of the start or end")).toBeInTheDocument();
    expect(within(pane).getByRole("link", { name: "9" })).toHaveAttribute("href", "/readings?q=WM-1&first=2026-12-01&last=2026-12-22");
  });

  it("lists readings with quality, place and source message", async () => {
    const calls = fakeApi({ "GET /api/me": { body: ME }, "GET /api/clients": { body: { clients: [{ id: "c1", name: "Hill School" }] } },
      "GET /api/readings": { body: { first: "2026-12-16", last: "2026-12-22", next_cursor: null, readings: [{ id: "r1", measured_at: "2026-12-22T08:00:00Z",
        measured_at_basis: "gateway_time", received_at: "2026-12-22T08:00:01Z", value: "10250", unit: "L", quality_status: "suspect", meter_id: "m1", meter_number: "WM-1",
        serial: "S1", register: "volume_total", raw_message_id: "msg1", client_id: null, client: null, site: null, point: null }] } } });
    at("/readings");
    const row = (await screen.findByRole("link", { name: "WM-1" })).closest("tr")!;
    expect(row).toHaveTextContent("10,250 L");
    expect(row).toHaveTextContent("suspect");
    expect(row).toHaveTextContent("not installed, or not certain");
    expect(within(row).getByRole("link", { name: "Message" })).toHaveAttribute("href", "/messages/msg1");
    await userEvent.selectOptions(screen.getByLabelText("Quality"), "suspect");
    expect(calls.filter((c) => c.path === "/api/readings").at(-1)!.query.get("quality")).toBe("suspect");
  });
});
