import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it } from "vitest";
import { AppRoutes } from "../App";
import { SessionProvider } from "../auth/session";
import { fakeApi, ME } from "./fakeApi";

beforeEach(() => { document.cookie = "mdms_csrf=tok123; path=/"; });
const me = { ...ME, permissions: [...ME.permissions, "installation.manage"] };
const job = { id: "j1", number: 7, kind: "replace", title: "Replace the stopped meter", instructions: null, priority: "urgent", due_on: "2026-12-01", assigned_to: null,
  status: "started", finished_at: null, outcome: null, created_at: "2026-11-30T08:00:00Z", created_by: "Amy Admin", site_id: "s1", site: "Main campus", address: null,
  client_id: "c1", client: "Hill School", point_id: "p1", point: "Bulk supply", meter_id: "m1", meter_number: "WM-1", exception_id: null, overdue: true };
const at = (path: string) => render(<MemoryRouter initialEntries={[path]}><SessionProvider><AppRoutes /></SessionProvider></MemoryRouter>);

describe("field operations", () => {
  it("shows what is urgent and overdue, and finishes a job with its outcome", async () => {
    const calls = fakeApi({ "GET /api/me": { body: me }, "GET /api/field-jobs": { body: { jobs: [job] } },
      "GET /api/field-jobs/j1": { body: { ...job, history: [{ id: "h1", at: job.created_at, action: "created", detail: {}, actor: "Amy Admin" }] } },
      "POST /api/field-jobs/j1/finish": { body: { id: "j1" } } });
    at("/field-jobs");
    const row = (await screen.findByRole("link", { name: "Replace the stopped meter" })).closest("tr")!;
    for (const x of ["J-0007", "Urgent", "Overdue", "nobody yet"]) expect(row).toHaveTextContent(x);
    await userEvent.click(within(row).getByRole("link"));
    const pane = await screen.findByRole("article", { name: job.title });
    expect(within(pane).queryByRole("button", { name: "Start" })).toBeNull();
    expect(within(pane).getByRole("link", { name: "Open the site" })).toHaveAttribute("href", "/clients/c1/sites/s1");
    await userEvent.click(within(pane).getByRole("button", { name: "Finish the job" }));
    await userEvent.type(screen.getByLabelText("What was done or found"), "New meter fitted");
    await userEvent.click(within(pane).getByRole("button", { name: "Finish the job" }));
    expect(calls.find((c) => c.method === "POST")!.body).toEqual({ result: "done", outcome: "New meter fitted", finished_at: null });
  });

  it("opens a job for a meter where it is installed", async () => {
    const calls = fakeApi({ "GET /api/me": { body: me }, "GET /api/field-jobs": { body: { jobs: [] } },
      "GET /api/map/infrastructure": { body: { gateways: [], sites: [{ id: "s1", name: "Main campus", client: "Hill School" }] } },
      "GET /api/meters/m1/overview": { body: { installation: { site_id: "s1", measurement_point_id: "p1" } } },
      "GET /api/sites/s1": { body: { points: [{ id: "p1", name: "Bulk supply", positions: [{ installation: { meter_number: "WM-1" } }] }] } },
      "POST /api/field-jobs": { status: 201, body: { id: "j1", number: 7 } } });
    at("/field-jobs/new?for_meter=m1&for_exception=e1");
    expect(await screen.findByRole("option", { name: "Bulk supply (WM-1)" })).toBeInTheDocument();
    expect(screen.getByLabelText("Measurement point")).toHaveValue("p1");
    await userEvent.type(screen.getByLabelText("What has to be done"), "See why it is silent");
    await userEvent.type(screen.getByLabelText("Assigned to"), "T. Dube");
    await userEvent.click(screen.getByRole("button", { name: "Open the job" }));
    expect(calls.find((c) => c.method === "POST")!.body).toMatchObject({ kind: "inspect", title: "See why it is silent", site_id: "s1", point_id: "p1", exception_id: "e1",
      assigned_to: "T. Dube", due_on: null, priority: "normal" });
  });
});
