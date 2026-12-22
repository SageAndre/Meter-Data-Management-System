import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it } from "vitest";
import { AppRoutes } from "../App";
import { SessionProvider } from "../auth/session";
import { fakeApi, ME } from "./fakeApi";

const ADMIN = { ...ME, permissions: ["integration.manage", "meter.register"] };

function renderAt(path: string) {
  return render(<MemoryRouter initialEntries={[path]}><SessionProvider><AppRoutes /></SessionProvider></MemoryRouter>);
}

beforeEach(() => { document.cookie = "mdms_csrf=tok123; path=/"; });

const meter = { id: "m1", meter_number: "N-001", serial: "AB 123", model: "METER-1", manufacturer: "Maker", custody_since: "2026-12-01T00:00:00Z",
  last_uplink_at: "2026-12-19T10:00:00Z", last_uplink_basis: "gateway_time", rssi: -100, snr: "5.5", best_gateway: "gw",
  identities: [{ namespace: "lorawan_dev_eui", value: "0011223344556677" }] };
const models = [{ id: "mm1", model_code: "METER-1", platform: true, manufacturer: "Maker", serial_format_pattern: null,
  comm_model: "RADIO-1", technology: "lorawan", registers: [] }];
const namespaces = [{ code: "lorawan_dev_eui", identity_type: "dev_eui", uniqueness_scope: "global", format_pattern: null, normalization: "upper_hex" }];

describe("meters", () => {
  it("lists meters and registers one with its DevEUI", async () => {
    const calls = fakeApi({
      "GET /api/me": { body: ADMIN },
      "GET /api/meters": { body: { meters: [meter] } },
      "GET /api/catalog/meter-models": { body: { meter_models: models } },
      "GET /api/catalog/identity-namespaces": { body: { identity_namespaces: namespaces } },
      "POST /api/meters": { body: { outcome: "registered", meter_id: "m2", message: null } },
    });
    renderAt("/meters");
    expect(await screen.findByRole("link", { name: "N-001" })).toHaveAttribute("href", "/meters/m1");
    expect(screen.getByText("0011223344556677")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("link", { name: "Register a meter" }));
    const form = await screen.findByRole("form", { name: "Register a meter" });
    await within(form).findByRole("option", { name: "Maker METER-1" });
    await userEvent.selectOptions(within(form).getByLabelText("Meter model"), "mm1");
    await userEvent.type(within(form).getByLabelText("Manufacturer serial, exactly as printed"), "XY 9");
    await userEvent.type(within(form).getByLabelText("Your meter number"), "N-002");
    await userEvent.type(await within(form).findByLabelText("Device ID (lorawan_dev_eui)"), "aabbccddeeff0011");
    await userEvent.click(within(form).getByRole("button", { name: "Register meter" }));
    expect(await screen.findByText("Meter N-002 registered.")).toBeInTheDocument();
    const post = calls.find((c) => c.method === "POST")!;
    expect(post.body).toMatchObject({ model_id: "mm1", serial: "XY 9", meter_number: "N-002",
      identities: [{ namespace: "lorawan_dev_eui", value: "aabbccddeeff0011" }] });
  });

  it("shows a refusal from the registry as a warning, not a crash", async () => {
    fakeApi({
      "GET /api/me": { body: ADMIN },
      "GET /api/meters": { body: { meters: [] } },
      "GET /api/catalog/meter-models": { body: { meter_models: models } },
      "GET /api/catalog/identity-namespaces": { body: { identity_namespaces: namespaces } },
      "POST /api/meters": { body: { outcome: "refused", meter_id: null, message: "This serial can't be registered. Contact support or request a transfer." } },
    });
    renderAt("/meters/new");
    const form = await screen.findByRole("form", { name: "Register a meter" });
    await within(form).findByRole("option", { name: "Maker METER-1" });
    await userEvent.selectOptions(within(form).getByLabelText("Meter model"), "mm1");
    await userEvent.type(within(form).getByLabelText("Manufacturer serial, exactly as printed"), "X");
    await userEvent.type(within(form).getByLabelText("Your meter number"), "Y");
    await userEvent.click(within(form).getByRole("button", { name: "Register meter" }));
    expect(await screen.findByText(/can't be registered/)).toBeInTheDocument();
  });

  it("hides registration without the permission", async () => {
    fakeApi({ "GET /api/me": { body: { ...ME, permissions: [] } }, "GET /api/meters": { body: { meters: [meter] } } });
    renderAt("/meters");
    await screen.findByText("N-001");
    expect(screen.queryByRole("link", { name: "Register a meter" })).toBeNull();
  });
});

describe("message explorer", () => {
  const detail = {
    message: { id: "r1", received_at: "2026-12-19T10:00:00Z", integration_id: "i1", integration: "ns", external_device_ref: "0011223344556677",
      fport: 10, payload_status: "normal", payload_length: 4, payload_hex: "0A0B0C0D", frame_counter: 7, gateways: 1, first_gateway_time: null,
      resolution: "resolved", meter_id: "m1", meter_number: "N-001", decoding: "decoded", correlation: "first", ordinal: 0,
      integration_type: "chirpstack_v4", payload_sha256: "AB", network_time: null, confirmed_uplink: null, adapter_version: "1",
      adapter_note: null, delivery_id: "d1", envelope_format: "chirpstack_v4_json", parse_status: "ok", envelope_json: { fCnt: 7 },
      envelope_sha256: "CD", transport_message_id: null },
    receptions: [{ gateway_ref: "gw-test", gateway_time: "2026-12-19T10:00:00Z", rssi: -100, snr: "5.5", frequency_hz: 868100000, data_rate: null, channel: 2 }],
    correlation: [],
    resolutions: [{ id: "res1", outcome: "resolved", reason: null, resolution_basis: "own_link", meter_id: "m1", meter_number: "N-001",
      event_time: null, event_time_basis: null, recorded_at: "2026-12-19T10:00:01Z", superseded: false }],
    decodings: [{ id: "dm1", outcome: "decoded", is_current: true, decoded_at: "2026-12-19T10:00:01Z", engine_version: "engine/1", frame_id: "f1",
      selection: {}, decoder_version: "1.0.0", decoder_key: "family-a", decoder_name: "Family A",
      output: { fields: [
        { name: "total", presence: "present", value: 3338, byte_range: [0, 2], bit_range: null, raw_hex: "0A0B", unit: null, evidence_basis: "inferred", warnings: [] },
        { name: "spare", presence: "present", value: "0C0D", byte_range: [2, 4], bit_range: null, raw_hex: "0C0D", unit: null, evidence_basis: "unverified", warnings: ["meaning_or_layout_unverified"] },
      ] } }],
    observations: { readings: [{ output_ref: "observations/0", register: "fwd", value: "3.338", unit: "m3", measured_at: "2026-12-19T10:00:00Z",
      measured_at_basis: "gateway_time", clock_quality: "ok", quality_status: "accepted", superseded: false }], measurements: [], events: [] },
  };

  it("lists messages with their outcome and pages older ones", async () => {
    const page1 = { messages: [{ ...detail.message, id: "r2", resolution: "unresolved", meter_id: null, meter_number: null }], next_cursor: "c1" };
    const page2 = { messages: [detail.message], next_cursor: null };
    fakeApi({
      "GET /api/me": { body: ADMIN },
      "GET /api/integrations": { body: { integrations: [] } },
      "GET /api/messages": () => ({ body: page1 }),
    });
    renderAt("/messages");
    const older = await screen.findByRole("button", { name: "Older" });
    expect(within(screen.getByRole("table")).getByText("Unknown device")).toBeInTheDocument();
    fakeApi({ "GET /api/me": { body: ADMIN }, "GET /api/integrations": { body: { integrations: [] } }, "GET /api/messages": { body: page2 } });
    await userEvent.click(older);
    expect(await screen.findByRole("link", { name: "N-001" })).toHaveAttribute("href", "/meters/m1");
  });

  it("shows the payload bytes, decoded fields with evidence, and highlights a field's bytes", async () => {
    fakeApi({ "GET /api/me": { body: ADMIN }, "GET /api/messages/r1": { body: detail } });
    renderAt("/messages/r1");
    const bytes = await screen.findByRole("list", { name: "Payload bytes" });
    expect(within(bytes).getAllByRole("listitem").map((b) => b.textContent)).toEqual(["00A", "10B", "20C", "30D"]);
    expect(screen.getByText("Inferred")).toBeInTheDocument();
    expect(screen.getByText("Unverified")).toBeInTheDocument();
    fireEvent.mouseEnter(screen.getByText("spare").closest("tr")!);
    await waitFor(() => {
      const on = within(bytes).getAllByRole("listitem").filter((b) => b.className.includes("byte-on"));
      expect(on.map((b) => b.title)).toEqual(["offset 2", "offset 3"]);
    });
    expect(screen.getByText("3.338 m3")).toBeInTheDocument();
  });
});
