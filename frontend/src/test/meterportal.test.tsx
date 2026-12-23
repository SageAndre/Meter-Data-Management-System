import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AppRoutes } from "../App";
import { SessionProvider } from "../auth/session";
import { fakeApi, ME } from "./fakeApi";

const STAFF = { ...ME, permissions: ["installation.manage"] };
const open = (path: string) => render(<MemoryRouter initialEntries={[path]}><SessionProvider><AppRoutes /></SessionProvider></MemoryRouter>);
beforeEach(() => { document.cookie = "mdms_csrf=tok123; path=/"; });

const overview = {
  meter: { id: "m1", meter_number: "N-1", serial: "S-1", model: "M-1", manufacturer: "Maker", identities: [] },
  communication: { state: "online", last_uplink_at: "2026-12-21T04:25:20Z", last_uplink_basis: "gateway_time", delayed_from: null, offline_from: null, profile: null,
    uplink_at: "2026-12-21T04:25:20Z", last_received_at: "2026-12-21T04:25:21Z", gateway_ref: "gw-1", rssi: -110, snr: "-7", gateway_count: 2, raw_message_id: "r9",
    fport: 2, frequency_hz: 867700000 },
  installation: { installation_id: "i1", measurement_point_id: "p1", measurement_point: "Bulk", purpose: "bulk_supply", site_id: "s1", site: "Main", address: null,
    client_id: "c1", client: "Hill School", installed_earliest: "2026-10-13T00:00:00Z", installed_latest: "2026-10-13T00:00:00Z", uncertain: false, location: null },
  alarms: [], stock: null, exceptions: [], daily_usage: [{ day: "2026-12-21", value: "0.5", unit: "m3", status: "partial", lower_bound: true, flags: [], partial_day: true }],
  events: [{ code: "leak_alarm", state: "raised", occurred_at: "2026-12-21T04:00:00Z", since: "2026-12-18T04:00:00Z" },
    { code: "battery_low", state: "cleared", occurred_at: "2026-12-21T04:00:00Z", since: null }],
  usage_month: { value: "12.5", approximate: null, unit: "m3", status: "complete", lower_bound: false }, base_map: null, last_readings: [], latest_measurements: [],
};
const hours = (over: Record<number, string> = {}) => Array.from({ length: 24 }, (_, h) => over[h] ?? null);
const hourly = {
  first: "2026-12-20", last: "2026-12-21",
  reported: { unit: "L", evidence: ["inferred"], days: [{ day: "2026-12-20", hours: hours({ 5: "0", 6: "120" }) }, { day: "2026-12-21", hours: hours() }] },
  calculated: { unit: "m3", days: [{ day: "2026-12-20", hours: hours({ 6: "0.119" }) }, { day: "2026-12-21", hours: hours() }] }, unplaced: [],
};
const message = (id: string) => ({ id, received_at: "2026-12-21T10:00:00Z", fport: 2, frame_counter: 8, payload_status: "normal", payload_length: 2, decoding: "decoded",
  correlation: null, is_representative: null, gateways: 1, values: [], payload_hex: `ab${id}`, fields: [{ name: "total", value: "5", unit: "L", evidence_basis: "inferred" }] });
const routes = {
  "GET /api/me": { body: STAFF },
  "GET /api/meters/m1/overview": { body: overview },
  "GET /api/meters/m1/hourly": { body: hourly },
  "GET /api/meters/m1/history": { body: { events: [{ at: "2026-12-20T09:00:00Z", kind: "file_added", title: "Meter box", by: null }] } },
  "GET /api/meters/m1/files": { body: { files: [{ id: "f1", title: "Meter box", media_type: "image/png", size_bytes: 10, uploaded_at: "2026-12-20T09:00:00Z",
    uploaded_by: "Amy Admin", site: "Main", measurement_point: "Bulk" }] } },
};

describe("meter portal", () => {
  it("shows alarms, connectivity, usage and hours, and keeps the two sources of hours apart", async () => {
    fakeApi(routes);
    open("/meters/m1");
    const alarms = await screen.findByRole("region", { name: "Alarms and states" });
    expect(within(alarms).getByText("leak alarm").closest(".tile")).toHaveTextContent(/Raised.*since 18 Dec 2026/);
    expect(within(alarms).getByText("battery low").closest(".tile")).toHaveTextContent("OK");
    expect(screen.getByText("Usage this month").closest(".tile")).toHaveTextContent("12.5 m3");
    expect(screen.getByText("Usage today").closest(".tile")).toHaveTextContent("≥ 0.5 m3");
    const net = screen.getByRole("region", { name: "Connectivity" });
    expect(net).toHaveTextContent("gw-1"); expect(net).toHaveTextContent("867.7 MHz");
    const grid = await screen.findByRole("table", { name: "Usage per hour" });
    const cells = within(within(grid).getByRole("row", { name: /20 Dec/ })).getAllByRole("cell");
    expect(cells[6]).toHaveTextContent("120"); expect(cells[6]).toHaveAttribute("data-step", "5");
    expect(cells[5]).toHaveAttribute("data-step", "0"); expect(cells[7]).toHaveTextContent("no data");       // unknown is not zero
    expect(screen.getByText("Inferred")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "From its readings" }));
    expect(within(screen.getByRole("table", { name: "Usage per hour" })).getByText("0.119")).toBeInTheDocument();
    expect(await screen.findByText("File added: Meter box")).toBeInTheDocument();
    expect(await screen.findByRole("img", { name: "Meter box" })).toHaveAttribute("src", "/api/meters/m1/files/f1/content");
  });

  it("lists hourly values without a known hour as they were sent", async () => {
    fakeApi({ ...routes, "GET /api/meters/m1/hourly": { body: { ...hourly, reported: null, calculated: null,
      unplaced: [{ raw_message_id: "r1", received_at: "2026-12-21T00:47:00Z", values: [7, 8], unit: null, duration: "PT1H", evidence_basis: "inferred" }] } } });
    open("/meters/m1");
    expect(await screen.findByText(/No usage per hour can be shown/)).toBeInTheDocument();
    expect(screen.getByText("Hourly values without a known hour (1)")).toBeInTheDocument();
    expect(screen.getByText(/so no hour is guessed/)).toBeInTheDocument();
  });

  it("moves the meter to a free place and shows a refusal in plain words", async () => {
    let refuse = true;
    const calls = fakeApi({ ...routes,
      "GET /api/free-positions": { body: { positions: [{ position_id: "pos2", channel: "primary", point_id: "p2", point: "Zone A", site_id: "s2", site: "Annex", address: null, client_id: "c2", client: "Lake Estate" }] } },
      "POST /api/meters/m1/move": () => (refuse ? { status: 422, body: { error: "installed_before_removed" } } : { status: 201, body: { removed: "i1", installed: "i2" } }) });
    open("/meters/m1");
    await userEvent.click(await screen.findByRole("button", { name: "Move the meter" }));
    const form = screen.getByRole("form", { name: "Move N-1" });
    await userEvent.type(within(form).getByLabelText("Removed at"), "2026-12-20T10:00");
    await userEvent.type(within(form).getByLabelText("Reason"), "Relocated");
    await userEvent.selectOptions(await within(form).findByLabelText("New place"), "pos2");
    await userEvent.type(within(form).getByLabelText("Installed at"), "2026-12-20T12:00");
    await userEvent.click(within(form).getByRole("button", { name: "Move the meter" }));
    expect(await within(form).findByRole("button", { name: "Move the meter" })).toBeInTheDocument();
    expect(await screen.findByText(/can't be installed at the new place before/)).toBeInTheDocument();
    refuse = false;
    await userEvent.click(within(form).getByRole("button", { name: "Move the meter" }));
    expect(await screen.findByText("N-1 moved to Lake Estate · Zone A.")).toBeInTheDocument();
    expect(calls.filter((c) => c.path.endsWith("/move")).at(-1)!.body).toMatchObject({ meter_position_id: "pos2", removal_reason: "Relocated" });
    expect(calls.filter((c) => c.path.endsWith("/overview")).length).toBe(2);              // read again after the move
  });

  it("offers no changes to people without the permission", async () => {
    fakeApi({ ...routes, "GET /api/me": { body: { ...ME, permissions: [] } } });
    open("/meters/m1?tab=files");
    await screen.findByText("Meter box");
    expect(within(screen.getByRole("group", { name: "What you can do" })).getAllByRole("button").map((b) => b.textContent)).toEqual(["Export data"]);
    expect(screen.queryByRole("form", { name: "Add a photo or file" })).toBeNull();
    expect(screen.queryByRole("button", { name: /Take off/ })).toBeNull();
  });

  it("adds a photo and takes one off with a reason", async () => {
    const calls = fakeApi({ ...routes, "POST /api/meters/m1/files": { status: 201, body: { id: "f2" } }, "POST /api/meters/m1/files/f1/remove": { body: { id: "f1" } } });
    open("/meters/m1?tab=files");
    const form = await screen.findByRole("form", { name: "Add a photo or file" });
    await userEvent.upload(within(form).getByLabelText("Photo or file"), new File(["x"], "box.png", { type: "image/png" }));
    await userEvent.type(within(form).getByLabelText("What it shows"), "The register");
    await userEvent.click(within(form).getByRole("button", { name: "Add a photo or file" }));
    await waitFor(() => expect(calls.find((c) => c.method === "POST")?.body).toMatchObject({ title: "The register" }));
    await userEvent.click(await screen.findByRole("button", { name: "Take off Meter box" }));
    await userEvent.type(screen.getByLabelText("Why it is taken off"), "Wrong meter");
    await userEvent.click(within(screen.getByRole("form", { name: "Take off Meter box" })).getByRole("button", { name: "Take off" }));
    await waitFor(() => expect(calls.find((c) => c.path.endsWith("/remove"))?.body).toEqual({ reason: "Wrong meter" }));
  });

  it("follows new messages, and stops and clears on this screen only", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
      let messages = [message("01")];
      const calls = fakeApi({ ...routes, "GET /api/meters/m1/timeline": () => ({ body: { messages, next_cursor: null } }) });
      const looks = () => calls.filter((c) => c.path.endsWith("/timeline")).length;
      open("/meters/m1?tab=log");
      expect(await screen.findByText("ab01")).toBeInTheDocument();
      messages = [message("02"), message("01")];
      await vi.advanceTimersByTimeAsync(10500);
      expect(await screen.findByText("ab02")).toBeInTheDocument();
      await user.click(screen.getByRole("button", { name: "Clear the screen" }));
      await vi.advanceTimersByTimeAsync(10500);
      expect(screen.queryByText("ab02")).toBeNull();                                      // cleared ones don't come back
      await user.click(screen.getByRole("button", { name: "Stop" }));
      const n = looks();
      await vi.advanceTimersByTimeAsync(30000);
      expect(looks()).toBe(n);
    } finally { vi.useRealTimers(); }
  });
});
