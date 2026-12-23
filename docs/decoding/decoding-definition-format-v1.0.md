# MDMS Decoding Definition Format Specification v1.0

Status: **approved 2026-12-19 (D-26), including DF-P1**; amended by DF-A1 (D-28, decimals rejected, never rounded) and DF-A2 (D-45, evidence basis, §14). Implemented by the engine in `mdms/decoding/` (Stage 1a, D-46).

| Deliverable | Where |
|---|---|
| 1. Formal JSON Schema | [schema/decoder-definition.schema.json](schema/decoder-definition.schema.json), [schema/decoded-output.schema.json](schema/decoded-output.schema.json), [schema/test-vector.schema.json](schema/test-vector.schema.json) |
| 2. Operation catalogue and execution constraints | §4 |
| 3. Deterministic selection and override rules | §6 |
| 4. Timestamp extraction and normalization contract | §7 |
| 5. Standardized decoded-output schema | §8 and the schema file |
| 6. Versioning, approval, activation and rollback | §9 |
| 7. Reproducible test-vector specification | §10 and [test-vectors/](test-vectors/) |
| 8. Worked examples from real payloads | §11, [examples/](examples/) and [examples/worked/](examples/worked/) |
| Unresolved decisions and proposals | §13 (also in the decision register) |

## Purpose and goal

The MDMS must accept any meter and its application decoding without being written for any specific meter. A meter we did not plan for, years from now, is supported by **entering its decoding definition in the MDMS administration area**: its manufacturer, model, protocol version and, for each fPort, the payload layout and parameters (offsets, lengths, types, scaling, units, conditions). **No MDMS code is written or changed for that meter.**

This specification defines that definition format. The engine interprets definitions generically; it contains no knowledge of any manufacturer, model or fPort.

What does need engineering work, and why it is not meter-specific:

- **A genuinely new kind of encoding** that the operation catalogue (§4) cannot express, such as payload encryption or a novel number format. This is added once as a generic operation available to every supplier, never as code for one meter, and existing definitions are unaffected.
- **A new network-server envelope format** (for example a different LoRaWAN network server) needs an integration adapter (layer 1). This is network infrastructure, not a meter supplier (open question U-11).

The two families in §11 are examples used to prove the format against real payloads. They are not built into the system.

## 1. Three-layer architecture

| Layer | Responsibility | Must not |
|---|---|---|
| **1. Integration adapter** (one per envelope format, e.g. ChirpStack v3, ChirpStack v4) | Store the complete original envelope. Extract payload bytes, fPort, device identity, frame counter, gateway receptions and network times into `raw_message` and `gateway_reception`. | Interpret payload bytes. Use the network server's decoded `object` as evidence. |
| **2. Generic decoding engine** | Select a decoder version and frame (§6), execute declarative instructions against the payload bytes (§4), emit fields, timestamps as represented and mapped observations with full provenance (§8). | Contain manufacturer-specific code. Decide what values mean operationally (a valve bit is extracted, not judged a fault). Correct values or clocks. |
| **2b. Timestamp normalization** (generic step after decoding) | Apply the configured clock convention to extracted timestamps and record the result and quality flags (§7). | Edit the extracted timestamp. Silently fix implausible clocks. |
| **3. MDMS processing** | Identity resolution, transmission correlation, repeat classification, attribution, validation, quality decisions, consumption, analysis (relational model v0.3.1). | Re-interpret payload bytes. |

A decoded observation is **not** an accepted meter reading. MDMS processing decides whether it becomes one.

## 2. Concepts

| Concept | Meaning | Stored as (initial implementation) |
|---|---|---|
| **Payload protocol** | A manufacturer's application-level byte format family, possibly with versions carried in the payload (e.g. Family A protocol versions 4, 5, 6). Independent of radio technology. | A key and version list inside the definition; referenced by assignments. |
| **Decoder definition** | A reusable, named decoder for one payload protocol. Has a stable key and a manufacturer reference. | `decoder_definition` row (v0.3.1). |
| **Decoder version** | One immutable, complete set of instructions for a definition: identification stage, frames, fields, output mappings. Identified by semantic version and content hash. | `decoder_version` row holding the validated JSON document (this format) and its SHA-256. |
| **Frame** | One payload layout, chosen by selector (fPort), discriminators and length. | Element of the version JSON. |
| **Field** | One extraction instruction within a frame. | Element of the frame. |
| **Output mapping** | Maps a field to MDMS vocabulary (measurement type, register, unit, time basis). | Element of the frame. |
| **Test suite** | A frozen, revisioned set of test vectors for a definition. | `decoder_test_suite` and related rows (v0.3.1). |

**Proposal DF-P1:** in the initial implementation, frames, fields and output mappings live only inside the immutable version JSON. The v0.3.1 tables `decoder_frame` and `decoder_frame_output` are not created as separate tables in Stage 1a; they may later become read-only projections of the JSON if querying needs them. This amends the approved v0.3.1 table list and needs your approval.

## 3. Document structure

A decoder version document (validated by `decoder-definition.schema.json`):

```json
{
  "format_version": "1.0",
  "definition": { "key": "...", "name": "...", "manufacturer_ref": "...", "payload_protocol": { "key": "...", "versions": ["5", "6"] } },
  "version": "1.2.0",
  "notes": "...",
  "limits": { "max_payload_bytes": 64 },
  "identification": [ { "id": "...", "applies_to": { "fport": [119] }, "fields": [ ... ] } ],
  "frames": [
    {
      "id": "...",
      "match": { "fport": 119, "discriminators": { "protocol_version": 5 }, "length": { "exact": 35 } },
      "evidence_basis": "experimentally_verified",
      "fields": [ { "name": "battery_mv", "type": "uint", "offset": 32, "size": 1, "endian": "little", "transform": { "scale": "40" }, "unit": "mV", "evidence_basis": "experimentally_verified", "citations": [ { "kind": "codec_comparison", "ref": "..." } ], "evidence": "..." } ],
      "outputs": [ { "from": "battery_mv", "kind": "measurement", "measurement_type": "battery_voltage", "unit": "mV", "time": { "basis": "timestamp_field", "timestamp": "device_time" } } ]
    }
  ]
}
```

Every field carries an `evidence_basis` (`documented`, `inferred`, `experimentally_verified`, `unverified`), the `citations` that support it and an optional `evidence` note; outputs carry the evidence basis of their mapping, unit and time (DF-A2, §14). These are part of the definition, so reviewers and downstream processing can see what is known and how.

## 4. Operation catalogue and execution constraints

### 4.1 Field types

| Type | Parameters | Produces |
|---|---|---|
| `uint` / `int` | offset, size 1–8, endian | Integer (two's complement for `int`) |
| `bits` | offset, size 1–8 (container), endian, bit_offset, bit_length ≤ 64, optional signed | Integer from a bit range of the container, bit 0 = least significant |
| `bcd` | offset, size 1–16, digit_order (`as_stored`, `reversed_bytes`) | Digit string; a decimal when a transform is present. Invalid nibbles → field `invalid` |
| `bytes` | offset, size, encoding (`hex`, `ascii`) | Hex string or ASCII text (non-ASCII bytes → warning) |
| `mantissa_exponent` | offset, size (container), endian, mantissa_bits [offset, length], exponent_bits [offset, length], base (2 or 10) | Exact decimal mantissa × base^exponent |
| `array` | offset, count ≤ 256, stride, element (uint, int, bits, bcd or mantissa_exponent, offsets relative to element) | Fixed-length list |
| `repeat` | offset, record_size, record (fields relative to record start), `count` or `count_field`, max_records ≤ 64 | List of records; stops at max_records or end of payload, with a warning if records remain |
| `timestamp` | offset, encoding (`epoch_seconds` + size, endian, epoch; or `bcd_datetime` + layout, year_base), semantics (`utc_instant`, `wall_clock`, `unknown`), clock_source (`meter`, `communication_device`, `unknown`) | Timestamp as represented (§7) |
| `expect` | offset, hex, on_failure (`warn`, `reject_frame`) | Boolean; frame boundaries and markers |
| `checksum` | offset, algorithm (`sum8`, `xor8`, `crc8_maxim`, `crc16_modbus`, `crc16_ccitt`), range [start, end) | Boolean pass/fail with expected and actual values |

### 4.2 Modifiers (any value-producing field)

| Modifier | Rule |
|---|---|
| `transform.scale`, `transform.add` | Decimal strings. value = raw × scale + add, in decimal arithmetic |
| `enum` | Maps raw integer codes to labels. Unknown codes are kept as the code with warning `unknown_enum_code` |
| `missing_values` | Raw values (integer or hex) that mean "no value". The field's presence becomes `missing_indicator`; value null; raw kept |
| `when` | Condition on earlier fields: `eq ne in lt le gt ge bit_set bit_clear present`, combined with `all` / `any`, nesting depth ≤ 3. False → presence `absent_condition_false` |
| `unit` | UCUM-style code or null when not established |

### 4.3 Execution limits (engine-wide; a definition may only tighten them)

| Limit | Value |
|---|---|
| Payload length | ≤ 512 bytes (LoRaWAN application payloads are far smaller) |
| Frames per version | ≤ 128; fields per frame ≤ 256 |
| Array count | ≤ 256 elements; repeat ≤ 64 records |
| Nesting | array/repeat inside repeat: depth ≤ 2; condition depth ≤ 3 |
| Total extracted values per message | ≤ 4,096 |
| Integer width | ≤ 64 bits |
| References | A field may only reference fields declared earlier in the same frame (no forward references, so no loops) |
| Decimal arithmetic | Exact decimals, 28 significant digits. A result that would need rounding, or falls outside the storage range (19 integer / 9 fractional digits), is **rejected**: presence `invalid`, warning `precision_exceeded` / `range_exceeded`, exact decimal string kept in evidence. Never rounded (DF-A1, D-28, amends the original round-half-even rule). No binary floating point anywhere |
| Time budget | 10,000 elementary operations per message; exceeding any limit → outcome `limit_exceeded`, no partial observations |

### 4.4 Not supported, by design

Arbitrary JavaScript, Python or any expression language, external code or network calls, unbounded loops, recursion, string manipulation beyond the listed encodings, cross-message state. If a real protocol can't be expressed, the limitation is documented first (§12) before any extension is proposed.

## 5. Validation of definitions

**Structural:** the document must validate against `decoder-definition.schema.json`.

**Semantic** (engine validator, before a version may leave `draft`):
1. Every field's byte range lies within the frame's minimum length; identification fields lie within the shortest frame they apply to.
2. Field names are unique within a frame; frame ids unique within the version.
3. `when`, `count_field` and output `from` / `timestamp` reference existing, earlier fields of compatible type.
4. Within one version, no two frames have the same fPort, discriminator values and an overlapping length rule (no possible frame ambiguity).
5. Every discriminator used in `match` is produced by an identification stage that applies to that fPort.
6. `enum` keys are integers in range of the field width; `missing_values` fit the field width.
7. Output `measurement_type` exists in the `measurement_type` catalog with a compatible value kind; `register_code` exists for register readings; units are valid codes or null.
8. Overlapping byte ranges are allowed only for `bits` and `mantissa_exponent` fields sharing a container, and for `expect`/`checksum`.
9. Scale and add are decimal strings; resulting precision fits §4.3.
10. Timestamp fields declare semantics and clock source; outputs with `time.basis = timestamp_field` reference a timestamp field.
11. Limits in the document only tighten engine limits.
12. Unverified fields may be extracted but must not be mapped to `register_reading` outputs; mapping them elsewhere carries warning `unverified_source`. Inferred fields feed a `register_reading` only with an explicit `inferred_source_approval` on that output (DF-A2). Every field declares an evidence basis with supporting citations (§14).

## 6. Deterministic decoder selection

Selection runs after identity resolution and uses history valid at the message's event time.

### 6.1 Inputs

| Input | Source |
|---|---|
| Physical meter model | Resolved meter (registry) |
| Payload protocol | Declared by the meter model or communication device model |
| Communication-device model | Resolved device (registry), where relevant |
| Selector | fPort |
| Payload discriminator | Identification stage (§6.4) |
| Firmware / payload-format version | `communication_device_firmware` at event time, or a discriminator from the payload |
| Tenant | Receiving tenant, for authorized overrides |

### 6.2 Stage A: choose the decoder version (assignment)

Assignments (v0.3.1 `decoder_assignment`) carry criteria, each a value or `*`: meter model, payload protocol, communication model, protocol version, selector, firmware. Plus scope (platform or tenant) and optional meter.

1. Keep assignments valid at event time whose every non-`*` criterion equals the input. An input that is unknown matches only `*`.
2. **Rank:** (a) authorized tenant override above platform; (b) within a scope, meter-specific above model-level; (c) higher **specificity** = count of non-`*` criteria (0–6), all criteria weighted equally.
3. Exactly one top-ranked assignment → its decoder version. Two or more with equal rank → outcome `ambiguous_decoder`, all candidates recorded, nothing decoded. None → `no_decoder`. Only assignments needing an unknown input → `pending_resolution`.

**Tenant overrides** require: permission `decoder.override`; approval by a second tenant administrator; a reason; a validity period; the meter or model must be in the tenant's custody or catalog; the referenced version must be `approved` or `active` and either shared or that tenant's own. Overrides are audited and apply only to the tenant's own messages.

### 6.3 Stage B: identification

The chosen version's identification entries for the message's fPort run first. They may only use `uint`, `int`, `bits`, `bytes` and `expect` at fixed offsets, at most 4 fields. Results become discriminators. An `expect` failure with `reject_frame` → outcome `no_frame`.

### 6.4 Stage C: frame match

A frame matches when its fPort list contains the selector, every discriminator equals the identification result, and the length rule holds. **Frame specificity** = 1 + number of discriminators + number of length constraints. One top match → selected; ties → `ambiguous_frame` (semantic validation rule 4 should prevent this); none → `no_frame`.

### 6.5 Determinism guarantees

Same raw message + same registry history + same assignments + same version + same engine version ⇒ same result. Selection inputs, the matched assignment, its rank and the frame id are recorded in the output.

## 7. Timestamp extraction and normalization

### 7.1 Extraction (decoder)

The decoder records the timestamp **as represented**: byte range, raw hex, raw value (integer or BCD digits), the parsed wall-clock or instant value, the declared `semantics` and `clock_source`. It applies no zone and no correction.

### 7.2 Clock convention configuration

| Level | Applies when |
|---|---|
| Meter model or payload profile | Default for timestamps with `clock_source = meter` |
| Individual meter | Optional override of the meter default |
| Communication device | Override only for timestamps with `clock_source = communication_device` (it generates or transforms the timestamp) |

Conventions: `utc`, `fixed_offset` (e.g. +02:00), `named_zone` (e.g. Africa/Gaborone), `unknown_unverified`. Each configured convention records its basis (documented, inferred from evidence, assumed) and validity period.

### 7.3 Normalization (separate generic step)

1. `semantics = utc_instant` → UTC candidate = parsed value.
2. `semantics = wall_clock` → resolve the convention for the clock source at the reference time; convert. Named zones can give `ambiguous_local_time` or `nonexistent_local_time` around DST changes; both are recorded, never guessed.
3. Convention `unknown_unverified` or semantics `unknown` → no UTC candidate, status `convention_unknown`.
4. Compute `deviation_seconds` = UTC candidate − reference time (earliest gateway time, else received time).
5. Apply the `clock_validity` policy version to set quality flags, e.g. `clock_deviation_exceeds_policy`. Deviation is meaningful only for timestamps that denote send time; for timestamps that denote a period boundary (Family A v6 end-of-day) the policy must compare against the expected boundary instead.

Recorded per timestamp: original raw value, parsed value, applied convention and its source, UTC candidate, conversion status, reference time, deviation, quality flags, policy version. The extracted value is never modified.

### 7.4 Evidence from the samples

| Case | Finding |
|---|---|
| Family A epoch seconds | Counts local wall-clock seconds as if UTC: deviation clusters at +2 h on v4, v5 and v5-daily frames. Proposed convention: `fixed_offset +02:00`, basis inferred (DF-U3). |
| Family A v6 daily frame | Timestamp is 23:59:59 on 302 of 324 frames: it marks the end of the reported day, not the send time. |
| Family B BCD date-time | Local wall-clock (+2 h on all 8,647 frames). Clock source (meter or radio unit) not established. |
| Clock anomaly | Newly commissioned Family A meter: device time 2026-09-03 05:19:36 local, received 2026-11-19 09:00:53Z. Deviation −6,673,277 s (≈ 77 days). Kept as extracted, UTC candidate computed, flagged `clock_deviation_exceeds_policy`. See [a-119-v5-clock-anomaly](examples/worked/a-119-v5-clock-anomaly.decoded.json). |

## 8. Standardized decoded output

Schema: [decoded-output.schema.json](schema/decoded-output.schema.json). One document per decoding attempt, stored in `decoded_message` (v0.3.1).

| Requirement | Where in the output |
|---|---|
| Original raw message | `raw_message.ref`, `payload_hex`, `payload_length`, `received_at` |
| Source byte range(s) | `fields[].byte_range`, `fields[].bit_range` |
| Raw extracted value | `fields[].raw_hex`, `fields[].raw_value` |
| Interpreted value and unit | `fields[].value`, `fields[].unit`, `observations[].value`, `unit`, `unit_verification` |
| Exact decoder version | `decoder.definition_key`, `version`, `content_sha256` |
| Engine version | `engine_version` |
| Timestamp interpretation | `timestamps[]` with the `normalization` block |
| Quality and interpretation warnings | `fields[].warnings`, `observations[].warnings`, top-level `warnings`, `evidence_basis` on fields and observations, `unit_evidence_basis` |
| Selection | `selection` (assignment basis, frame, discriminators, candidates on ambiguity) |

**Absent vs missing:** `presence` is `present`, `missing_indicator` (bytes present, value is a declared sentinel; value null, raw kept), `absent_condition_false`, `absent_short_payload` or `invalid` (e.g. bad BCD nibble). Absence is never shown as zero.

Decimal values are serialized as strings to avoid binary floating-point loss.

## 9. Versioning, approval, activation and rollback

| State | Meaning | Entered by |
|---|---|---|
| Draft | Editable | Author |
| Tested | Content frozen (hash fixed); latest frozen suite run passed on this exact content | Engine, on a passing run |
| Approved | Reviewed by a second person with decoder-approval permission | Approver (not the author) |
| Active | Referenced by at least one valid assignment | Assignment activation |
| Superseded | Its assignments moved to a newer version; still usable for reproduction | Automatic |
| Retired | May not be newly assigned; kept forever for reproduction | Approver |

Rules:
- Content is immutable from **Tested** onward. Any change is a new version (semantic versioning: patch = correction without output change on existing vectors; minor = new frames or fields; major = changed meaning of an existing output).
- Activation happens only by creating or changing an assignment, never by editing the version.
- **Rollback** = a new assignment pointing back to an earlier approved version, with a reason. Nothing is deleted or edited.
- **Reprocessing** creates new `decoded_message` rows linked to the same raw message and moves `is_current`; earlier results stay. Released consumption is never changed; differences raise `release_impact`.

## 10. Reproducible test vectors

Schema: [test-vector.schema.json](schema/test-vector.schema.json). Draft suites: [family-a.vectors.json](test-vectors/family-a.vectors.json), [family-b.vectors.json](test-vectors/family-b.vectors.json).

- **Vector:** id, revision, source (real sample file and record id, document, or constructed edge case), input (fPort, payload hex, selection and normalization context), expected (outcome, frame, asserted fields, timestamps, warnings), verification status and basis.
- Only documented, experimentally verified and inferred fields are asserted. Unverified fields are listed in the verification basis, never asserted, so a test can't freeze a guess.
- **Suite:** a revisioned set of vectors. Frozen suites are immutable; a change creates a new revision.
- **Run record:** decoder version id and content hash, suite id and revision, engine version, and per vector the input, expected output, actual output, result and difference.
- Promotion to Tested requires a passing run of the latest frozen suite. Engine upgrades re-run every active version's suite; any difference blocks the upgrade until reviewed.

## 11. Worked examples from the real payloads

Example definitions: [family-a.example-definition.json](examples/family-a.example-definition.json), [family-b.example-definition.json](examples/family-b.example-definition.json). These are examples for this specification, marked not for activation.

**Update 2026-12-22:** Family A is now version 0.2.0, rebuilt from the manufacturer's packet definition workbook, with fields `documented` per field. The tables in §11.1 to §11.4 describe 0.1.0 (codec comparison only) and are kept as the record of that analysis. See [family-a-workbook-review.md](family-a-workbook-review.md) for the current coverage, the data checks and the conflicts between the workbook and the data. Decoded outputs for 13 real records are in [examples/worked/](examples/worked/).

**Update 2026-12-23 (D-86):** Family A 0.2.1 and Family B 0.1.1 feed the total volume to the register (litres and m³), approved per field by the product owner. The fields stay `inferred`.

**How they were checked:** the MDMS engine (`mdms/decoding/`) interprets the example definitions generically (no per-manufacturer code) against every record in the three sample files; each field was compared with the network-server codec output where the codec produced one. The worked outputs in `examples/worked/` are the engine's own output and are re-checked by the test suite. In the tables below, "verified" means **agreement with the network-server codec**, which D-48 classifies as `inferred`; none of it is manufacturer-documented or independently verified.

### 11.1 Results across all samples

| Frame | Records | Selection outcome | Field agreement with codec |
|---|---|---|---|
| a.119.v4 | 39 | all selected | 11 fields 39/39; `device_serial` 19/39 (codec returns "" on 20) |
| a.119.v5 | 77 | all selected | 15 fields 75/75 (+2/2 new meter); `iot_uplinks` 20/75, codec values implausible elsewhere |
| a.119.v6 | 8 | all selected | no codec decode (codec rejects v6) |
| a.59.v1 | 277 | all selected | 24-value array 277/277 |
| a.60-61.v5 | 453 | all selected | 12 fields 453/453; `daily_delta_b` 32/453 (conflict, unverified) |
| a.60-61.v6 | 325 | all selected | 8 fields 324/324 |
| a.210 | 50 | all selected | serials 49/49 |
| a.225 short / long | 331 / 274 | all selected | burst bit 60/60; trailer protocol 274/274 |
| Family A fPorts 5, 37, 66 | 104 | `no_frame` | not defined: no evidence for their layouts |
| b.2.c2 | 8,647 | all selected | 10 fields 8,647/8,647 |
| b.223 | 2,317 | all selected | no codec decode |

### 11.2 Family A, fPort 119 (protocol versions 4, 5, 6)

v5 record received 2025-11-29T14:04:08Z, payload `0518152b69db0d976405ad8b2419110d02403217cc6848354ff8349557590003b8a722`:

| Bytes | Raw | Field | Value | Status |
|---|---|---|---|---|
| 0 | 05 | protocol_version (discriminator) | 5 | verified |
| 1–4 | 18152b69 | device_time (epoch, wall clock) | 2025-11-29T15:45:28 local → 13:45:28Z | inferred |
| 5–12 | db0d…8b24 | cpu_hw_address | db0d976405ad8b24 | verified |
| 13–17 | 19 11 0d 02 40 | firmware hw/version/revision/sub, restart code | 25, 17, 13, 2, 64 (software_reset) | verified |
| 18–21 | 3217cc68 | compile_time | 2025-09-18T14:29:06 (zone unknown) | verified |
| 22, 23, 24 | 48, 35, 4f | valve switched / opens / touch wake-ups (6-bit mantissa, 2-bit decimal exponent) | 80, 53, 150 | verified |
| 25–27, 29–30 | f83495, 5900 | packed counters | not decoded | **unverified** |
| 28 | 57 | iot_uplinks | 87 | inferred |
| 31–34 | 03 b8 a7 22 | reprogram, battery ×40, underload ×40, temperature | 3, 7360 mV, 6680 mV, 34 °C | verified |

v4 (50 bytes) adds totaliser (bytes 9–12), leak totaliser (13–16) and the ASCII device serial (25–40); bytes 2–4 are unverified. v6 (37 bytes) has no independent decode: bytes 0–21 follow v5 by structural analogy (inferred), bytes 22–36 are unverified. See [a-119-v4](examples/worked/a-119-v4.decoded.json), [a-119-v5](examples/worked/a-119-v5.decoded.json), [a-119-v6](examples/worked/a-119-v6.decoded.json).

### 11.3 Family A, fPorts 59, 60 and 61

- **fPort 59 v1** (25 bytes): protocol byte, then a 24-element `array` of 1-byte mantissa-exponent values (verified 277/277). The frame carries **no timestamp**, so the hours the values cover and their unit are unverified; the output has `interval.anchor = unknown` and `time.basis = none`. [a-59-v1](examples/worked/a-59-v1.decoded.json)
- **fPorts 60/61 v5** (27 bytes), record `05875807409750606779170000600300002103ffc44b9d0400641f`: credit in a 3-byte container (18-bit mantissa, 2-bit exponent: 1880; sign bit 20; mode bits 21–23 = 2 "volumetric_prepaid_sts"), device_time (send time), midnight totaliser 6009 and leak totaliser 864 (units unverified), leak flows 33 and 3, daily deltas as 12-bit mantissa-exponent values packed in a 6-byte container (`a` = 2550 and `c` = 1570 verified; `b` and `d` unverified), battery 100 %, temperature 31. The midnight totaliser's time is mapped as `start_of_local_day` of device_time, **unverified**. [a-60-v5](examples/worked/a-60-v5.decoded.json)
- **v6**: same bytes, but device_time is 23:59:59 local on 302 of 324 frames, so the register time is the timestamp itself (end of reported day), inferred. This is why protocol version must select the frame: the same bytes mean different times. [a-60-v6-end-of-day](examples/worked/a-60-v6-end-of-day.decoded.json)

### 11.4 Family A, fPorts 210 and 225

- **fPort 210** (12 bytes): byte 0 echoes the port (210), STS serial (bytes 1–4) and meter serial (5–8, equal to the DevEUI suffix) are inferred. Bytes 9–11 (action, credit type, amount) rest on a single codec decode and are unverified; nothing financial is mapped. [a-210](examples/worked/a-210.decoded.json)
- **fPort 225**: 4-byte alarm flags; bit 2 = burst (inferred, 60/60). No other bit was ever set, so no other flag is defined. 6- and 10-byte frames add a trailer protocol byte (inferred) and a byte the codec calls battery ×40 (80 mV or 1040 mV: implausible, unverified). The decoder reports the flag; deciding it is an operational fault is MDMS processing. [a-225-short-burst](examples/worked/a-225-short-burst.decoded.json), [a-225-long](examples/worked/a-225-long.decoded.json)

### 11.5 Family B, fPort 2 (36-byte frame)

Record received 2025-11-04T21:00:06Z, payload `68202509000028c2b801000b000000730369030000000000000000000900230411250916`:

| Bytes | Raw | Field | Value | Status |
|---|---|---|---|---|
| 0 | 68 | start_marker (`expect`, reject on failure) | ok | verified |
| 1 | 20 | device_type_code | 32 | unverified |
| 2–6 | 2509000028 | meter_address (BCD as stored) | "2509000028" | verified |
| 7 | c2 | function_code (discriminator) | 194 | verified |
| 8–10 | b80100 | current_flow ×0.001 | 0.44 (unit unverified) | verified |
| 11–14 | 0b000000 | total_flow ×0.1 | 1.1 (unit unverified) | verified |
| 15–16, 17–18 | 7303, 6903 | radio-unit and meter voltage (BCD reversed ×0.01) | 3.73 V, 3.69 V | verified |
| 19–20 | 0000 | status_word; bit 6, bit 8 | 0; 0, 0 | verified; bits inferred |
| 21–23, 24–27 | 0… | reverse current and reverse total | 0, 0 | verified |
| 28–33 | 090023041125 | frame_time (BCD sec, min, hour, day, month, yy) | 2025-11-04T23:00:09 local → 21:00:09Z (deviation +3 s) | verified |
| 34 | 09 | check_byte | no algorithm established | unverified |
| 35 | 16 | end_marker | ok | verified |

The network server's codec also reports an "hourly record timestamp" (23:00:00) that is not in the payload; it is its own derivation, so the definition doesn't reproduce it. [b-2-c2](examples/worked/b-2-c2.decoded.json)

### 11.6 Acceptance check

Both families' actual structures (fixed fields, bit fields, BCD, packed mantissa-exponent values in 1-, 3- and 6-byte containers, fixed arrays, frame markers, version-dependent layouts, two timestamp encodings) are expressed with the generic operations in §4. No manufacturer-specific code was needed. Where the evidence doesn't establish meaning, the definition says so instead of guessing.

## 12. Limitations found

| # | Limitation | Handling |
|---|---|---|
| L1 | Family B check byte: no listed algorithm matches | Kept as unverified bytes; add an algorithm only when documented (DF-U5) |
| L2 | Family A fPort 59 has no timestamp | Interval placement needs a documented convention (DF-U4); until then intervals are unanchored |
| L3 | Family A packed counters in fPort 119 bytes 25–27 and 29–30 | Resolved in Family A 0.2.0 from the manufacturer workbook (bytes 25–30, four counters) |
| L4 | Family A fPorts 5, 37, 66 | Resolved in Family A 0.2.0 from the manufacturer workbook, except the 29-byte fPort 37 frame |
| L5 | Timestamps marking period boundaries | Format can express them (output time basis), but the clock-validity policy needs a boundary-aware rule (§7.3 step 5) |

No limitation required a new operation type.

## 13. Proposals and unresolved decisions

**Proposals (approved with the specification, D-26):**

| ID | Proposal |
|---|---|
| DF-P1 | Frames, fields and outputs live in the immutable version JSON; `decoder_frame` / `decoder_frame_output` tables are not created in Stage 1a (amends v0.3.1). |
| DF-P2 | Operation catalogue, modifiers and limits as in §4. |
| DF-P3 | Selection: equal-weight specificity over six criteria; tenant override above platform; meter-specific above model-level; ties are ambiguous. |
| DF-P4 | Lifecycle Draft → Tested → Approved → Active → Superseded/Retired; content frozen at Tested; second-person approval. |
| DF-P5 | Only verified and inferred fields are asserted in test vectors; unverified fields can't feed register readings. (Refined by DF-A2, §14.) |
| DF-P6 | Decimal values serialized as strings in decoded output. |

**Unresolved:**

| ID | Question | Evidence or decision needed |
|---|---|---|
| DF-U1 | Units for Family A totalisers, credit and hourly values, and Family B flows and totals | Manufacturer documentation or a field comparison against a reference meter |
| DF-U2 | Meaning of Family A `daily_delta_b` / `d`, fPort 60 vs 61, packed counters | Manufacturer documentation |
| DF-U3 | Clock conventions: confirm Family A and B devices run on local time (UTC+2), and whether to configure `fixed_offset +02:00` or `named_zone Africa/Gaborone` | Product owner decision; manufacturer or installer confirmation |
| DF-U4 | Which hours the Family A fPort 59 values cover | Manufacturer documentation |
| DF-U5 | Family B check-byte algorithm | Manufacturer documentation |
| DF-U6 | Who may approve decoder versions and tenant overrides (roles) | Product owner decision |
| DF-U7 | Whether the clock-validity threshold is 48 h (example used here) | Policy decision |

## 14. Amendment DF-A2: evidence basis (approved 2026-12-19, D-45)

The single `verification` status is replaced by an **evidence basis**. The levels are distinct and never interchangeable (D-44):

| Evidence basis | Meaning | Required citation kind |
|---|---|---|
| `documented` | Stated in manufacturer documentation | `manufacturer_document` (with a locator such as page or table) |
| `experimentally_verified` | Confirmed by independent evidence: comparison against a reference meter, controlled (bench) testing, or another independently established measurement | `field_experiment` or `lab_experiment` |
| `inferred` | Concluded from observed packets (structure, plausibility, consistency), including agreement with a network-server codec (D-48) | any: `sample_analysis`, `codec_comparison` |
| `unverified` | Not established | none |

Rules:

- Every field declares `evidence_basis`; the validator refuses a field without one, or without the citation its level needs.
- Register readings are fed by `documented` or `experimentally_verified` fields. An `inferred` field feeds a register reading only when that output carries `inferred_source_approval` (a reason and optional reference), reviewed by the version approver, who is not the author (D-38). `unverified` fields never feed register readings. The engine enforces this again at run time.
- Outputs record `evidence_basis` (the mapping), `unit_evidence_basis`, and `evidence_basis` on `time` and `interval`. Decoded fields and observations carry the source field's evidence basis.
- Evidence is classified **per field**, never for a whole decoder.
- **D-48 (2026-12-19):** agreement between our decoder and a network-server codec establishes implementation agreement only: both could share the same wrong assumption. Such fields are `inferred`, cite `codec_comparison`, and feed register readings only after product-owner approval per field. Codec agreement never implies manufacturer documentation.
- In the two example definitions, every field that rested on codec agreement is therefore `inferred`, and their register-reading outputs (totalisers and flow totals) were withdrawn until approved per field; the definitions' `notes` list them. `unverified` fields stayed `unverified`. No field is `documented` or `experimentally_verified`, because no manufacturer documentation or independent test exists yet.

## 15. Amendment DF-A3: where an interval series belongs (proposed 2026-12-23)

**Status: proposed.** The schema and validator accept it; no example or published definition uses it.

Some meters send hourly values in a frame without a timestamp. The values then cover a day that only the moment of reception identifies, and may be sent newest first. v1.0 could not say either.

- `interval.anchor` gains `midnight_before_reception`: the newest value ends at the last midnight, on the meter's own clock (§7.2), at or before the message was sent. It needs `time.basis` `reception` (rule DF-A3). Without a known clock convention the series stays unplaced.
- `interval.order` (optional) is `earliest_first` (what v1.0 meant, and the default) or `latest_first`.
- The placement carries the interval's own `evidence_basis`. An `unverified` interval is never placed on the clock.

A late message (sent after the following midnight) would be placed a day late, because the frame itself has nothing to correct it. That risk is accepted only when a definition that uses this anchor is approved.
