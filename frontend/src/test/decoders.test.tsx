import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it } from "vitest";
import { AppRoutes } from "../App";
import { SessionProvider } from "../auth/session";
import { fakeApi, ME } from "./fakeApi";
import type { InferredOutput } from "../api/types";

beforeEach(() => { document.cookie = "mdms_csrf=tok123; path=/"; });

const def = { id: "d1", key: "family.x", name: "Family X status", platform: false, payload_protocol_key: "x.proto",
  description: null, manufacturer_id: "m1", manufacturer: "Example Maker" };
const doc = { format_version: "1.0", definition: { key: "family.x" }, version: "1.0.0", frames: [] };
const version = (status: string, author = false) => ({
  version: { id: "v1", decoder_definition_id: "d1", version: "1.0.0", status, document: doc, content_sha256: "ab".repeat(32),
    authored_by_name: "Ann Author", tested_at: null, approved_by_name: null, approved_at: null, retired_at: null, status_reason: null },
  definition: def, issues: [], newest_frozen_suite_id: "s1", you_are_author: author,
  runs: [{ id: "r1", suite_id: "s1", suite_revision: 1, engine_version: "mdms-decoding-engine/1.0.0", run_at: "2026-12-22T10:00:00Z",
    outcome: "passed", current_content: true, cases: 1, passed_cases: 1 }],
  inferred_register_outputs: [{ frame_id: "status", output_from: "total", register_code: "fwd", reason: null, approved_by_name: null, approved_at: null }] as InferredOutput[],
});

describe("decoder workbench", () => {
  it("lists definitions and opens one with versions, test cases and assignments", async () => {
    fakeApi({
      "GET /api/me": { body: { ...ME, permissions: ["decoder.author"] } },
      "GET /api/decoders": { body: { decoders: [{ ...def, versions: 1, latest_version: "1.0.0", latest_status: "approved", active_assignments: 1 }] } },
      "GET /api/decoders/d1": { body: { definition: def, newest_frozen_suite_id: "s1",
        versions: [{ id: "v1", version: "1.0.0", status: "approved", content_sha256: "ab", authored_by_name: "Ann Author", tested_at: null,
          approved_by_name: "Pat Approver", approved_at: "2026-12-22T10:00:00Z", retired_at: null }],
        test_cases: [{ id: "c1", vector_id: "v1", revision: 1, source_kind: "constructed", status: "frozen", description: "status frame", fport: 10, payload_hex: "a0b1" }],
        suites: [{ id: "s1", suite_revision: 1, status: "frozen", frozen_at: "2026-12-22T09:00:00Z", case_ids: ["c1"] }],
        assignments: [{ id: "a1", scope: "tenant", version: "1.0.0", decoder_version_id: "v1", meter_model_key: "mm1", meter_model: "METER-1",
          selector_key: "10", valid_from: "2026-12-22T10:00:00Z", valid_to: null, reason: null }] } },
    });
    render(<MemoryRouter initialEntries={["/decoders"]}><SessionProvider><AppRoutes /></SessionProvider></MemoryRouter>);
    await userEvent.click(await screen.findByRole("link", { name: "Family X status" }));
    const pane = await screen.findByRole("article", { name: "Decoders" });
    expect(within(pane).getByRole("link", { name: "1.0.0" })).toHaveAttribute("href", "/decoders/d1/versions/v1");
    expect(within(pane).getByText("Pat Approver")).toBeInTheDocument();
    expect(within(pane).getByText("METER-1")).toBeInTheDocument();
    expect(within(pane).getByText(/Suite 1 \(1 cases, newest\)/)).toBeInTheDocument();
  });

  it("tries a payload with byte evidence, and an approver approves an inferred field and the version", async () => {
    let current = version("tested");
    const calls = fakeApi({
      "GET /api/me": { body: { ...ME, permissions: ["decoder.approve"] } },
      "GET /api/decoders": { body: { decoders: [] } },
      "GET /api/decoder-versions/v1": () => ({ body: current }),
      "POST /api/decoder-versions/v1/try": { body: { source: "typed", fport: 10, payload_hex: "39300000",
        output: { outcome: "ok", selection: { frame_id: "status" }, warnings: [],
          fields: [{ name: "total", presence: "present", value: "12.345", byte_range: [0, 4], bit_range: null, raw_hex: "39300000", unit: "m3",
            evidence_basis: "inferred", warnings: [] }],
          observations: [{ kind: "register_reading", measurement_type: "volume_forward", register_code: "fwd", value: "12.345", unit: "m3",
            source_field: "total", evidence_basis: "inferred", warnings: ["inferred_source_approved"] }] } } },
      "POST /api/decoder-versions/v1/field-approvals": () => {
        current = { ...current, inferred_register_outputs: [{ ...current.inferred_register_outputs[0], reason: "matches site readings", approved_by_name: "Pat Approver", approved_at: "x" }] };
        return { status: 201, body: { id: "f1" } };
      },
      "POST /api/decoder-versions/v1/transition": () => { current = version("approved"); return { body: { id: "v1", from: "tested", to: "approved" } }; },
    } as never);
    render(<MemoryRouter initialEntries={["/decoders/d1/versions/v1"]}><SessionProvider><AppRoutes /></SessionProvider></MemoryRouter>);
    expect(await screen.findByText("The content is frozen: it was tested. A change is a new version.")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("tab", { name: "Try a payload" }));
    await userEvent.type(screen.getByLabelText("fPort"), "10");
    await userEvent.type(screen.getByLabelText("Payload (hex)"), "39300000");
    await userEvent.click(screen.getByRole("button", { name: "Decode" }));
    expect(await screen.findByText("register reading")).toBeInTheDocument();
    expect(screen.getAllByText("Inferred").length).toBeGreaterThan(0);
    expect(calls.find((c) => c.path.endsWith("/try"))!.body).toEqual({ fport: 10, payload_hex: "39300000", document: null });

    await userEvent.click(screen.getByRole("tab", { name: "Review and use" }));
    await userEvent.type(screen.getByLabelText("Why is this field trustworthy? status/total"), "matches site readings");
    await userEvent.click(screen.getByRole("button", { name: "Approve this field" }));
    expect(await screen.findByText("Approved by Pat Approver: matches site readings")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Approve" }));
    expect(await screen.findByText("Version is now Approved.")).toBeInTheDocument();
    expect(calls.find((c) => c.path.endsWith("/transition"))!.body).toEqual({ to: "approved", reason: null });
  });
});
