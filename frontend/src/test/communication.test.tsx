import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, useLocation } from "react-router-dom";
import { beforeEach, describe, expect, it } from "vitest";
import { AppRoutes } from "../App";
import { SessionProvider } from "../auth/session";
import { fakeApi, ME } from "./fakeApi";

const MANAGER = { ...ME, permissions: ["catalog.manage"] };

function Where() {
  const l = useLocation();
  return <output aria-label="location">{l.pathname + l.search}</output>;
}
function renderAt(path: string) {
  return render(<MemoryRouter initialEntries={[path]}><SessionProvider><AppRoutes /><Where /></SessionProvider></MemoryRouter>);
}
const where = () => screen.getByRole("status", { name: "location" }).textContent;

beforeEach(() => { document.cookie = "mdms_csrf=tok123; path=/"; });

const meter = (id: string, number: string, state: string) => ({
  id, meter_number: number, serial: "S", model: "M-1", manufacturer: "Maker", custody_since: "2026-12-01T00:00:00Z",
  last_uplink_at: "2026-12-20T10:00:00Z", last_uplink_basis: "gateway_time", rssi: -100, snr: "5", best_gateway: "gw", identities: [],
  gateway_count: 1, communication_state: state, reporting_profile_id: "rp", reporting_profile_name: "Daily",
  reporting_profile_source: "organization", reporting_profile_basis: "provisional_default", expected_seconds: 86400,
  offline_after_seconds: 259200, delayed_from: null, offline_from: null,
});

const settings = {
  profiles: [
    { id: "rp", shared: true, code: "default-24h-72h", name: "Daily reporting", expected_seconds: 86400, offline_after_seconds: 259200,
      basis: "provisional_default", note: "Provisional default pending OW-Q1.", active: true, created_at: "2026-12-22T00:00:00Z", meters: 3 },
    { id: "rw", shared: false, code: "weekly", name: "Weekly", expected_seconds: 604800, offline_after_seconds: 1209600,
      basis: "configured", note: null, active: true, created_at: "2026-12-22T00:00:00Z", meters: 0 },
  ],
  assignments: [{ id: "a1", scope: "organization", reporting_profile_id: "rp", profile_name: "Daily reporting", basis: "provisional_default",
    reason: null, valid_from: "2026-12-01T00:00:00Z", meter_model_id: null, meter_model: null, meter_id: null, meter_number: null, set_by: null }],
  meter_models: [{ id: "mm1", model_code: "M-1", manufacturer: "Maker" }],
  meters_by_state: { online: 1, delayed: 1, offline: 1, unknown: 0 }, meters_without_profile: 0,
};

describe("communication states", () => {
  it("shows each meter's state and filters the list by state in the address", async () => {
    const calls = fakeApi({
      "GET /api/me": { body: MANAGER },
      "GET /api/meters": { body: { meters: [meter("m1", "N-1", "online"), meter("m2", "N-2", "delayed")] } },
    });
    renderAt("/meters");
    const row = (await screen.findByRole("link", { name: "N-2" })).closest("tr")!;
    expect(within(row).getByText("Delayed")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("tab", { name: "Offline" }));
    expect(where()).toBe("/meters?state=offline");
    expect(calls.filter((c) => c.path === "/api/meters").at(-1)!.query.get("state")).toBe("offline");
  });

  it("lets a manager change the organization default, keeping the provisional mark visible until then", async () => {
    const calls = fakeApi({
      "GET /api/me": { body: MANAGER },
      "GET /api/reporting-profiles": { body: settings },
      "PUT /api/reporting-profiles/assignment": { body: { id: "a2", closed: ["a1"] } },
    });
    renderAt("/settings/reporting");
    expect(await screen.findByLabelText("Organization default")).toHaveValue("rp");
    expect(screen.getAllByText("provisional").length).toBeGreaterThan(0);
    expect(screen.getByText("7 d")).toBeInTheDocument();
    await userEvent.selectOptions(screen.getByLabelText("Organization default"), "rw");
    const put = calls.find((c) => c.method === "PUT")!;
    expect(put.body).toEqual({ scope: "organization", target_id: null, reporting_profile_id: "rw" });
    expect(await screen.findByText(/Earlier states keep the profile that applied then/)).toBeInTheDocument();
  });
});
