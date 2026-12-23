import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it } from "vitest";
import { AppRoutes } from "../App";
import { SessionProvider } from "../auth/session";
import { fakeApi, ME } from "./fakeApi";

beforeEach(() => { document.cookie = "mdms_csrf=tok123; path=/"; });
const me = { ...ME, permissions: [...ME.permissions, "meter.register"] };
const places = [{ id: "l1", name: "Main store", kind: "store", active: true, meters: 1, supplies: 1 }, { id: "l2", name: "Van 1", kind: "vehicle", active: true, meters: 0, supplies: 0 }];
const meter = { meter_id: "m1", meter_number: "WM-1", serial: "SN-1", model: "Family A X1", state: "in_stock", location_id: "l1", location: "Main store",
  moved_at: "2026-12-01T08:00:00Z", removed_at: null, reference: "DN-1", note: null };
const seals = { id: "s1", name: "Seals", unit: "pieces", reorder_at: "10", active: true, on_hand: "8", low: true };
const at = (path: string) => render(<MemoryRouter initialEntries={[path]}><SessionProvider><AppRoutes /></SessionProvider></MemoryRouter>);

describe("inventory and supplies", () => {
  it("moves the ticked meters to another place, and wants a reason before retiring", async () => {
    const calls = fakeApi({ "GET /api/me": { body: me }, "GET /api/stock/locations": { body: { locations: places } },
      "GET /api/stock/meters": { body: { counts: { in_stock: 1, unplaced: 2, installed: 5, retired: 0 }, total: 1, meters: [meter] } },
      "POST /api/stock/meter-movements": { status: 201, body: { moved: 1 } } });
    at("/stock/meters");
    expect((await screen.findByRole("link", { name: "WM-1" })).closest("tr")).toHaveTextContent("Main storeDN-1");
    expect(screen.getByRole("button", { name: "Place not recorded (2)" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("checkbox", { name: "Choose WM-1" }));
    const form = screen.getByRole("form", { name: "Move meters" });
    await userEvent.selectOptions(within(form).getByLabelText("What happens"), "retired");
    expect(within(form).getByRole("button", { name: "Retire for good" })).toBeDisabled();
    await userEvent.selectOptions(within(form).getByLabelText("What happens"), "placed");
    await userEvent.selectOptions(within(form).getByLabelText("Put in"), "l2");
    await userEvent.click(within(form).getByRole("button", { name: "Record the move" }));
    expect(calls.find((c) => c.method === "POST")!.body).toEqual({ meter_ids: ["m1"], action: "placed", location_id: "l2", moved_at: null, reference: null, note: null });
  });

  it("shows supplies that run low, and takes away only from a place that has some", async () => {
    const calls = fakeApi({ "GET /api/me": { body: me }, "GET /api/stock/locations": { body: { locations: places } }, "GET /api/stock/supplies": { body: { supplies: [seals] } },
      "GET /api/stock/supplies/s1": { body: { ...seals, places: [{ id: "l1", name: "Main store", on_hand: "8" }],
        movements: [{ id: "x", action: "used", quantity: "-2", location: "Main store", reference: "J-0007", note: null, recorded_at: "2026-12-01T08:00:00Z", recorded_by: "Amy Admin" }] } },
      "POST /api/stock/supplies/s1/movements": { status: 201, body: { id: "s1" } } });
    at("/stock/supplies/s1");
    const pane = await screen.findByRole("article", { name: "Seals" });
    expect(within(pane).getByText("Running low")).toBeInTheDocument();
    expect(within(pane).getByText("J-0007").closest("tr")).toHaveTextContent("-2");
    await userEvent.click(await within(pane).findByRole("button", { name: "Use" }));
    const place = within(pane).getByLabelText("Place");
    expect(within(place).queryByRole("option", { name: "Van 1" })).toBeNull();
    await userEvent.selectOptions(place, "l1");
    await userEvent.type(within(pane).getByLabelText("How many (pieces)"), "3");
    await userEvent.click(within(pane).getByRole("button", { name: "Save" }));
    expect(calls.find((c) => c.method === "POST")!.body).toMatchObject({ action: "used", location_id: "l1", to_location_id: null, quantity: "3" });
  });
});
