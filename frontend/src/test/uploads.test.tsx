import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it } from "vitest";
import { AppRoutes } from "../App";
import { SessionProvider } from "../auth/session";
import { fakeApi, ME } from "./fakeApi";

beforeEach(() => { document.cookie = "mdms_csrf=tok123; path=/"; });

const device = (over = {}) => ({ ref: "AABBCCDDEEFF0011", name: "abcd001234567", kind_id: "k1", outcome: "waiting", problem: null, meter_id: null,
  meter_number: null, ...over });
const file = (over = {}) => ({ id: "f1", file_name: "meter-1.json", byte_size: 10, uploaded_at: "2026-12-23T06:00:00Z", uploaded_by_name: "Amy Admin",
  records_total: 100, records_unreadable: 0, accepted: 0, duplicates: 0, rejected: 0, pending: 100, first_at: "2026-01-01T00:00:00Z",
  last_at: "2026-11-01T00:00:00Z", status: "needs_model", devices: [device()], ...over });
const kind = (over = {}) => ({ id: "k1", source_group: "House meters", device_prefix: "AABBCC", digits_only: true, meter_model_id: null, model: null,
  manufacturer: null, devices: 3, samples: [{ name: "abcd001234567", ref: "AABBCCDDEEFF0011", serial: "001234567" }],
  first_at: "2026-01-01T00:00:00Z", decoded_from: null, ...over });
const model = { id: "m1", model_code: "WM-20", platform: true, manufacturer: "Example Maker", serial_format_pattern: null, comm_model: "R", technology: "lorawan", registers: [] };
const empty = { files: [], kinds: [], totals: { meters: 0, gateways: 0 } };
const base = {
  "GET /api/me": { body: { ...ME, permissions: ["import.run", "meter.register", "integration.manage"] } },
  "GET /api/catalog/meter-models": { body: { meter_models: [model] } },
  "GET /api/exceptions": { body: { exceptions: [] } },
};
const open = () => render(<MemoryRouter initialEntries={["/uploads"]}><SessionProvider><AppRoutes /></SessionProvider></MemoryRouter>);
const json = (name: string) => new File(["[]"], name, { type: "application/json" });

describe("upload data", () => {
  it("adds several files, says which could not be used, and starts reading the rest", async () => {
    let state: unknown = empty;
    const calls = fakeApi({ ...base, "GET /api/uploads": () => ({ body: state }),
      "POST /api/uploads": (r) => {
        const name = ((r.body as { file: File }).file).name;
        if (name === "notes.json") return { status: 422, body: { error: "no_uplinks" } };
        state = { ...empty, files: [file()], kinds: [kind()] };
        return { status: 201, body: { id: "f1", duplicate: name === "again.json" } };
      },
      "POST /api/uploads/process": { status: 202, body: { started: 0 } } });
    open();
    await userEvent.upload(await screen.findByLabelText("Choose files or drop them here"), [json("meter-1.json"), json("notes.json"), json("again.json")]);
    expect(await screen.findByText("1 new files added, 1 were already here.")).toBeInTheDocument();
    expect(within(screen.getByRole("list", { name: "Files that could not be used" })).getByText(/No meter messages/)).toBeInTheDocument();
    expect(calls.filter((c) => c.path === "/api/uploads/process")).toHaveLength(1);
    expect(calls.find((c) => c.path === "/api/uploads" && c.method === "POST")!.headers.get("x-csrf-token")).toBe("tok123");
    expect(await screen.findByText("Needs a meter model")).toBeInTheDocument();
  });

  it("takes files dropped on the page", async () => {
    const calls = fakeApi({ ...base, "GET /api/uploads": { body: empty }, "POST /api/uploads": { status: 201, body: { id: "f1", duplicate: false } },
      "POST /api/uploads/process": { status: 202, body: { started: 1 } } });
    open();
    const zone = (await screen.findByText("Choose files or drop them here")).parentElement!;
    fireEvent.drop(zone, { dataTransfer: { files: [json("dropped.json")] } });
    await waitFor(() => expect(calls.some((c) => c.path === "/api/uploads/process")).toBe(true));
  });

  it("asks once which model a kind of meter is, and can add a new one", async () => {
    let state: unknown = { ...empty, files: [file()], kinds: [kind()] };
    const calls = fakeApi({ ...base, "GET /api/uploads": () => ({ body: state }),
      "POST /api/catalog/meter-models": { status: 201, body: { id: "m2" } },
      "PUT /api/uploads/kinds/k1": () => {
        state = { files: [file({ status: "processing", accepted: 40, pending: 60 }), file({ id: "f2", file_name: "meter-2.json", status: "queued" })], totals: { meters: 1, gateways: 1 },
          kinds: [kind({ meter_model_id: "m2", manufacturer: "New Maker", model: "NM-1" })] };
        return { body: { id: "k1" } };
      },
      "POST /api/uploads/process": { status: 202, body: { started: 1 } } });
    open();
    const form = await screen.findByRole("form", { name: "House meters: which meter model is this? (3 meters)" });
    expect(within(form).getByRole("button", { name: "Use this model" })).toBeDisabled();
    expect(await within(form).findByRole("option", { name: "Example Maker WM-20" })).toBeInTheDocument();
    await userEvent.selectOptions(within(form).getByLabelText("Meter model"), "new");
    await userEvent.type(within(form).getByLabelText("Manufacturer"), "New Maker");
    await userEvent.type(within(form).getByLabelText("Model name"), "NM-1");
    await userEvent.selectOptions(within(form).getByLabelText("Counts in"), "m3");
    expect(within(form).getByRole("checkbox")).toBeChecked();
    await userEvent.click(within(form).getByRole("button", { name: "Use this model" }));
    expect(await screen.findByText("Reading")).toBeInTheDocument();
    expect(screen.getByText("40%")).toBeInTheDocument();
    expect(screen.getByText("In line")).toBeInTheDocument();
    expect(screen.getByText(/40 of 200 messages read/)).toBeInTheDocument();
    expect(calls.find((c) => c.path === "/api/catalog/meter-models" && c.method === "POST")!.body)
      .toEqual({ manufacturer: "New Maker", model: "NM-1", unit: "m3", decimals: 3, technology: "lorawan" });
    expect(calls.find((c) => c.method === "PUT")!.body).toEqual({ meter_model_id: "m2", digits_only: true });
    expect(screen.getByText(/has no decoder yet/)).toBeInTheDocument();
  });

  it("links finished files to their meters and explains what did not fit", async () => {
    fakeApi({ ...base, "GET /api/uploads": { body: { totals: { meters: 1, gateways: 2 },
      kinds: [kind({ meter_model_id: "m1", manufacturer: "Example Maker", model: "WM-20", decoded_from: "2026-06-01T00:00:00Z" })],
      files: [file({ status: "done", accepted: 1234, duplicates: 7, pending: 0, records_unreadable: 1,
        devices: [device({ outcome: "matched", meter_id: "mt1", meter_number: "001234567", problem: "other_model" })] })] } } });
    open();
    const row = (await screen.findByText("meter-1.json")).closest("tr")!;
    expect(within(row).getByRole("link", { name: "001234567" })).toHaveAttribute("href", "/meters/mt1");
    expect(within(row).getByText(/registered as another model/)).toBeInTheDocument();
    expect(within(row).getByText("7 already here")).toBeInTheDocument();
    expect(within(row).getByText("1 could not be read")).toBeInTheDocument();
    expect(within(screen.getByRole("group", { name: "Filled in from files" })).getByRole("link", { name: "2" })).toHaveAttribute("href", "/gateways?days=366");
    expect(screen.getByText(/Earlier messages are kept without readings/)).toBeInTheDocument();
  });

  it("is a tab for people who may import, and refuses the rest", async () => {
    fakeApi({ ...base, "GET /api/me": { body: { ...ME, permissions: ["import.run"] } } });
    open();
    expect(await screen.findByRole("alert")).toHaveTextContent("You do not have permission");
    expect(screen.getByRole("link", { name: "Upload data" })).toHaveAttribute("href", "/uploads");
  });
});
