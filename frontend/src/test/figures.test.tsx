import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it } from "vitest";
import { AppRoutes } from "../App";
import { SessionProvider } from "../auth/session";
import { fakeApi, ME } from "./fakeApi";

beforeEach(() => { document.cookie = "mdms_csrf=tok123; path=/"; });

const fig = (id: string, over: Record<string, unknown> = {}) => ({ id, kind: "billed_reading", value: "1200.5", unit: "m3",
  reading_at: "2026-03-01T00:00:00Z", period_start: null, period_end: null, source: "bill", document_id: "d1", bill_reference: "MAR-2026",
  document_kind: "bill", media_type: "application/pdf", meter_identifier_as_printed: "UT-0042", note: null, status: "entered",
  entered_at: "2026-03-05T08:00:00Z", entered_by_name: "Amy Admin", entered_by_me: false, verified_at: null, verified_by_name: null,
  corrects_id: null, correction_reason: null, superseded_by: null, can_verify: true, ...over });
const figures = { point: { id: "p1", name: "Utility", purpose: "utility_supply", is_third_party: true, site_id: "s1", site: "Main campus" },
  can_enter: true, can_verify: true,
  figures: [fig("f2", { value: "1291", reading_at: "2026-04-01T00:00:00Z", corrects_id: "f1", correction_reason: "the 0 was a 1" }),
    fig("f1", { value: "1290", reading_at: "2026-04-01T00:00:00Z", status: "superseded", superseded_by: "f2", can_verify: false }),
    fig("f0", { status: "verified", verified_by_name: "Val Verifier", verified_at: "2026-03-06T08:00:00Z", can_verify: false })] };
const base = {
  "GET /api/me": { body: { ...ME, permissions: ["client.manage", "utility_figure.enter", "utility_figure.verify"] } },
  "GET /api/clients": { body: { clients: [] } },
  "GET /api/client-categories": { body: { categories: [] } },
  "GET /api/points/p1/utility-figures": { body: figures },
  "GET /api/utility-documents": { body: { documents: [] } },
};
const renderAt = (path: string) =>
  render(<MemoryRouter initialEntries={[path]}><SessionProvider><AppRoutes /></SessionProvider></MemoryRouter>);

describe("utility figures", () => {
  it("lists figures with their bill and check, and hides corrected ones until asked", async () => {
    fakeApi(base);
    renderAt("/clients/c1/sites/s1/points/p1");
    const table = await screen.findByRole("table", { name: "Utility figures" });
    expect(within(table).getAllByRole("row")).toHaveLength(3);
    expect(table).toHaveTextContent("Corrects an earlier figure: the 0 was a 1");
    expect(within(table).getAllByRole("link", { name: "MAR-2026" })[0]).toHaveAttribute("href", "/api/utility-documents/d1/content");
    expect(table).toHaveTextContent("by Val Verifier");
    expect(within(table).getAllByRole("button", { name: "Checked against the bill" })).toHaveLength(1);
    await userEvent.click(screen.getByLabelText("Show 1 corrected figure(s)"));
    expect(within(table).getAllByRole("row")).toHaveLength(4);
  });

  it("uploads the bill, then saves the figure against it", async () => {
    const calls = fakeApi({ ...base,
      "POST /api/utility-documents": { status: 201, body: { id: "d9", duplicate: false } },
      "POST /api/utility-figures": { status: 201, body: { id: "f9" } } });
    renderAt("/clients/c1/sites/s1/points/p1");
    await userEvent.click(await screen.findByRole("button", { name: "Enter a figure" }));
    const form = screen.getByRole("form", { name: "Enter a figure" });
    await userEvent.type(within(form).getByLabelText("Value"), "1350.25");
    await userEvent.type(within(form).getByLabelText("Reading date"), "2026-05-01T00:00");
    await userEvent.upload(within(form).getByLabelText("Or upload the bill or photo"),
      new File(["%PDF-1.4"], "may.pdf", { type: "application/pdf" }));
    await userEvent.type(within(form).getByLabelText("Bill number (optional)"), "MAY-2026");
    await userEvent.click(within(form).getByRole("button", { name: "Save figure" }));
    expect(await screen.findByRole("status")).toHaveTextContent("Figure saved");
    const up = calls.find((c) => c.path === "/api/utility-documents" && c.method === "POST")!;
    expect(up.headers.get("x-csrf-token")).toBe("tok123");
    expect(up.body).toMatchObject({ document_kind: "bill", bill_reference: "MAY-2026" });
    const saved = calls.find((c) => c.path === "/api/utility-figures")!;
    expect(saved.body).toMatchObject({ measurement_point_id: "p1", kind: "billed_reading", value: "1350.25", document_id: "d9" });
  });
});
