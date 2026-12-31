# Stage 1a intake: implementation notes

How a network-server message becomes evidence, decoded output and observations. Code: `mdms/intake/adapters.py` (layer 1) and `mdms/intake/processing.py` (the worker, `MessageProcessor`, which runs one class per step: `MeterResolver`, `DuplicateCorrelator`, `MessageDecoder`, `ObservationRecorder`, each in its own file). Tests: `tests/db/test_intake.py`.

## Flow

1. **Adapter** (one per envelope format, D-34): `ChirpStackV3Adapter` and `ChirpStackV4Adapter` turn one envelope into the arguments of `ingest.record_delivery`, which runs as `mdms_ingest` and takes the organization from the integration. The full envelope bytes are kept as received. Unreadable envelopes are still stored (`not_json`, `malformed`). The network server's decoded `object` is never read.
2. **Worker** (`process`): runs as `mdms_app` in a verified session for exactly one organization (spec v0.2 §2.2), inside the caller's transaction:
   resolution → duplicate correlation → decoder selection and decoding → timestamp normalization → observations.

## Choices made where the approved documents leave room

| # | Topic | What the code does |
|---|---|---|
| 1 | Device reference | The adapter writes the DevEUI as 16 upper-case hex digits; registrations use the same form. |
| 2 | Network time | ChirpStack v4 `time` is the network time and `deduplicationId` the transport id. v3 events carry neither. Gateway time is the earliest `gwTime` (v4) or `time` (v3) over all receptions. |
| 3 | Event window (D-31) | Earliest gateway time; else network time; else `[received − max_delivery_delay, received]` (basis `received_time_widened`, no single event time). The delay is the integration's `max_delivery_delay` (default 2 h). |
| 4 | Resolution | Exactly one registration and one meter link must cover the whole window. A registration or link that changes inside the window gives `ambiguous`: a late message is never attributed to a newly linked meter. A meter outside the organization's custody gives `outside_custody`. |
| 5 | Duplicate correlation (D-13, D-29, D-30) | Only when the integration's `config.duplicate_correlation` is true. Same communication device, frame counter and payload hash: within 60 s → `confirmed` duplicate reception; beyond 60 s but within the delivery window → `probable`. The windows are recorded in each decision's evidence. Counter epochs (frame-counter resets) are not yet modelled. |
| 6 | Duplicates and observations | A confirmed duplicate is decoded and kept but creates no new observations. A probable duplicate creates its observations, and each reading is linked to the first transmission's reading by a `probable` repeat (D-30: kept and flagged). |
| 7 | Decoder selection inputs | `meter_model_key` = meter model id; `comm_model_key` = communication-device model id; `application_protocol_key` = the device model's application protocol when it declares exactly one; `protocol_version_key` and `firmware_key` = the device's payload-format and firmware versions at event time; `selector_key` = the fPort number. |
| 8 | No decoder | The approved `decoded_message` outcomes have no "no decoder", so nothing is stored. The message is decoded when an assignment exists. Other outcomes map: engine `ok` → `decoded` (or `decoded_with_warnings` when warnings exist), `partial` → `decoded_with_warnings`, `limit_exceeded` → `payload_invalid`, `failed` → `engine_error`; empty, oversize or unavailable payloads → `payload_invalid`; unresolved messages → `pending_resolution`. |
| 9 | Clock conventions (D-35) | Resolved per clock source with `catalog.resolve_clock_convention`. When a definition says the clock source is unknown, the meter's convention is applied and the convention's `source` says so. |
| 10 | Time placement (D-37) | Valid meter time (converted, within 48 h) → `meter_clock`; else gateway time; else network time; else received time with a widened earliest bound. `clock_quality` records why the meter clock was not used. A time *derived* from the meter clock (for example start of the local day) is not placed at the send time when the meter clock fails: that observation is skipped with a note. |
| 11 | Readings | The register must exist for the meter at the measured time. The register multiplier is applied exactly. A unit the decoder states must equal the register's unit (no conversion in Stage 1a). When the decoder states no unit, the register's configured unit is used and the reading is `suspect`. Readings from inferred sources (approved per field, D-48) are also `suspect`. |
| 12 | Other observations | Measurement types of category `event` become meter events (`raised` for a true or non-zero value, `cleared` otherwise). Interval series are not stored: Stage 1a has no interval table. |
| 13 | Idempotence | A message with a current decoding is not processed again. Reprocessing with another decoder version is a separate, explicit run (not part of Stage 1a). |
| 14 | Worker identity | The worker needs a verified session for the organization it processes. Stage 1a has no service-account type; tests use a tenant user. A dedicated per-tenant service principal is a follow-up for deployment. |
