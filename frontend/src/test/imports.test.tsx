import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it } from "vitest";
import { AppRoutes } from "../App";
import { SessionProvider } from "../auth/session";
import { fakeApi, ME } from "./fakeApi";

beforeEach(() => { document.cookie = "mdms_csrf=tok123; path=/"; });

const integration = { id: "i3", name: "Network server v3", integration_type: "chirpstack_v3", status: "active", config: {},
  has_secret: false, max_delivery_delay_seconds: 7200, open_registrations: 2, last_delivery_at: null };
const file = (over: Record<string, unknown> = {}) => ({ id: "f1", file_name: "meter-1.chirpstack_v3.jsonl", status: "registered",
  format: "chirpstack_v3", byte_size: 2048, sha256: "ab", uploaded_at: "2026-12-22T10:00:00Z", uploaded_by_name: "Amy Admin",
  integration_id: "i3", integration_name: "Network server v3", records_total: 4, records_accepted: 0, records_duplicate: 0,
  records_rejected: 0, records_pending: 4, running: false, ...over });
const base = {
  "GET /api/me": { body: { ...ME, permissions: ["import.run", "integration.manage"] } },
  "GET /api/integrations": { body: { integrations: [integration] } },
  "GET /api/integrations/i3/registrations": { body: { registrations: [] } },
};
const renderAt = (path: string) =>
  render(<MemoryRouter initialEntries={[path]}><SessionProvider><AppRoutes /></SessionProvider></MemoryRouter>);

describe("history imports", () => {
  it("uploads a file for an integration and opens its import", async () => {
    const calls = fakeApi({ ...base,
      "GET /api/imports": { body: { imports: [] } },
      "POST /api/imports": { status: 201, body: { id: "f1", records_total: 4, duplicate: false } },
      "GET /api/imports/f1": { body: { import: file(), message_outcomes: [], rejection_reasons: [] } } });
    renderAt("/integrations/imports/new");
    const form = await screen.findByRole("form", { name: "Upload a file" });
    expect(await within(form).findByLabelText("Integration")).toHaveValue("i3");
    await userEvent.upload(within(form).getByLabelText("File (one envelope per line)"),
      new File(['{"devEUI":"00"}\n'], "meter-1.chirpstack_v3.jsonl", { type: "application/x-ndjson" }));
    await userEvent.click(within(form).getByRole("button", { name: "Upload" }));
    expect(await screen.findByRole("heading", { name: "meter-1.chirpstack_v3.jsonl" })).toBeInTheDocument();
    const up = calls.find((c) => c.path === "/api/imports" && c.method === "POST")!;
    expect(up.headers.get("x-csrf-token")).toBe("tok123");
    expect(up.body).toMatchObject({ integration_id: "i3" });
    expect(screen.getByText("0 of 4 lines (0%)")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Process" })).toBeInTheDocument();
  });

  it("starts processing and shows outcomes and rejected lines with their reasons", async () => {
    let state = file();
    const calls = fakeApi({ ...base,
      "GET /api/imports": () => ({ body: { imports: [state] } }),
      "POST /api/imports/f1/process": () => {
        state = file({ status: "partially_rejected", records_accepted: 2, records_duplicate: 1, records_rejected: 1, records_pending: 0 });
        return { status: 202, body: { started: true, running: true, pending: 4 } };
      },
      "GET /api/imports/f1": () => ({ body: { import: state,
        message_outcomes: state.records_pending ? [] : [{ resolution: "resolved", decoding: "decoded", messages: 2 }],
        rejection_reasons: state.records_rejected ? [{ reason: "envelope_not_json", records: 1 }] : [] } }),
      "GET /api/imports/f1/records": { body: { records: [{ id: "r3", record_number: 3, outcome: "rejected",
        error: "envelope_not_json: envelope is not JSON", decided_at: null, delivery_id: null, byte_size: 8, line_start: "not json",
        raw_message_id: null }] } } });
    renderAt("/integrations/imports/f1");
    const list = await screen.findByRole("table", { name: "History imports" });
    expect(list).toHaveTextContent("Uploaded");
    await userEvent.click(await screen.findByRole("button", { name: "Process" }));
    expect(calls.some((c) => c.method === "POST" && c.path === "/api/imports/f1/process")).toBe(true);
    expect(await screen.findByText("4 of 4 lines (100%)")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Process" })).not.toBeInTheDocument();
    expect(screen.getByRole("table", { name: "What became of the accepted uplinks" })).toHaveTextContent("resolveddecoded2");
    const rejected = await screen.findByRole("table", { name: "Rejected lines" });
    expect(rejected).toHaveTextContent("envelope_not_json: envelope is not JSON");
    expect(rejected).toHaveTextContent("not json");
    expect(await within(list).findByText("Complete, some lines rejected")).toBeInTheDocument();
  });

  it("is reached from Integrations, and an integration offers to import through it", async () => {
    fakeApi({ ...base, "GET /api/imports": { body: { imports: [] } } });
    renderAt("/integrations/i3");
    expect(await screen.findByRole("link", { name: "History imports" })).toHaveAttribute("href", "/integrations/imports");
    expect(await screen.findByRole("link", { name: "Import uplink history through this integration" }))
      .toHaveAttribute("href", "/integrations/imports/new?integration=i3");
  });

  it("hides upload and history import links without import.run", async () => {
    fakeApi({ ...base, "GET /api/me": { body: { ...ME, permissions: ["integration.manage"] } } });
    renderAt("/integrations/i3");
    expect(await screen.findByRole("heading", { name: "Network server v3" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "History imports" })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Import uplink history through this integration" })).not.toBeInTheDocument();
  });
});
