import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it } from "vitest";
import { AppRoutes } from "../App";
import { SessionProvider } from "../auth/session";
import { fakeApi, ME } from "./fakeApi";

const STAFF = { ...ME, permissions: ["client.manage", "meter.register", "installation.manage"] };
const client = { id: "c1", name: "Alpha Council", customer_type: "council", reference: null, status: "active", created_at: "2026-10-01T00:00:00Z",
  category_id: null, category: null };
const row = (line: number, site: string, place: string, meter_number: string, extra = {}) =>
  ({ line, site, place, meter_number, bulk: false, model: "Maker", firmware: "", notes: [] as string[], known: null, ...extra });

const renderAt = (path: string) => render(<MemoryRouter initialEntries={[path]}><SessionProvider><AppRoutes /></SessionProvider></MemoryRouter>);
beforeEach(() => { document.cookie = "mdms_csrf=tok123; path=/"; });

describe("a client's sites", () => {
  it("folds a long list of sites and finds a site by name or meter number", async () => {
    const sites = ["North", "South", "East", "West"].map((name, i) => ({ id: `s${i}`, name, address: null, since: "2026-10-01T00:00:00Z", measurement_points: 0 }));
    fakeApi({ "GET /api/me": { body: STAFF }, "GET /api/client-categories": { body: { categories: [] } }, "GET /api/clients": { body: { clients: [] } },
      "GET /api/clients/c1": { body: { client, sites, meters: [] } } });
    renderAt("/clients/c1");
    const find = await screen.findByRole("searchbox", { name: "Find a site, place or meter number" });
    expect(screen.getByText("South").closest("details")).not.toHaveAttribute("open");
    await userEvent.type(find, "sou");
    expect(screen.getByText("South").closest("details")).toHaveAttribute("open");
    expect(screen.queryByText("North")).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Load sites and meters from a list" })).toHaveAttribute("href", "/clients/c1/load");
  });
});

describe("loading a list", () => {
  it("shows what was read, lets it be corrected, saves it and names what is left over", async () => {
    const calls = fakeApi({
      "GET /api/me": { body: STAFF }, "GET /api/client-categories": { body: { categories: [] } }, "GET /api/clients": { body: { clients: [] } },
      "GET /api/catalog/meter-models": { body: { meter_models: [{ id: "mm1", model_code: "M-1", manufacturer: "Maker", registers: [] }] } },
      "POST /api/clients/c1/site-list/read": { body: { file_name: "sites.docx", rows: [
        row(2, "North", "Bulk meter", "1000000001", { bulk: true }), row(3, "North", "Kitchen", "020000000001"),
        row(4, "North", "Guard House", "", { notes: ["no_number"] }), row(5, "Fire Post", "Main meter", "020000000002", { notes: ["site_from_row"] })] } },
      "POST /api/clients/c1/site-list": { body: { counts: { sites_added: 1, places_added: 3, meters_registered: 2, installed: 2, already_there: 0, place_only: 1, refused: 0 },
        rows: [{ site: "North", place: "Bulk meter", meter_number: "1000000001", outcome: "place_only", reason: "no_model", at: null }] } },
    });
    renderAt("/clients/c1/load");
    await userEvent.upload(await screen.findByLabelText("List"), new File(["x"], "sites.docx"));
    await userEvent.click(screen.getByRole("button", { name: "Read the list" }));
    expect(await screen.findByText(/2 sites and 4 rows read from sites.docx/)).toBeInTheDocument();
    expect(calls.some((c) => c.path === "/api/clients/c1/site-list")).toBe(false);

    await userEvent.click(screen.getByLabelText("Show only the 2 rows to check"));
    expect(screen.queryByDisplayValue("Kitchen")).not.toBeInTheDocument();
    const name = screen.getByLabelText("Site name, Fire Post");
    await userEvent.clear(name);
    await userEvent.type(name, "North");
    await userEvent.click(screen.getByLabelText("Include, row 4"));
    await userEvent.type(screen.getByLabelText("Meters in place since"), "2026-01-01");
    await userEvent.selectOptions(screen.getByLabelText("Model for the 2 new meters"), "mm1");
    await userEvent.click(screen.getByRole("button", { name: "Save 3 rows" }));

    const left = await screen.findByRole("table", { name: "Not complete" });
    expect(within(left).getByText("No model was chosen, so only the place was made.")).toBeInTheDocument();
    expect(screen.getByText(/2 meters installed \(2 of them newly registered\)/)).toBeInTheDocument();
    expect(calls.find((c) => c.path === "/api/clients/c1/site-list")!.body).toEqual({ in_place_since: "2026-01-01", model_id: "mm1", file_name: "sites.docx", rows: [
      { site: "North", place: "Bulk meter", meter_number: "1000000001", bulk: true }, { site: "North", place: "Kitchen", meter_number: "020000000001", bulk: false },
      { site: "North", place: "Main meter", meter_number: "020000000002", bulk: false }] });
  });
});
