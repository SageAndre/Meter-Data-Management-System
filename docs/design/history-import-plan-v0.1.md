# Uplink history import: plan v0.1

Status: **agreed 2026-12-22.** Built one step per pull request: I1, I2, I3, I4.

## Goal

Give the system real data: take the uplink histories of working meters, distil them into the envelopes the network server delivers, then upload those files so the MDMS unwraps them one by one through the same intake path as a live uplink (adapter, resolution, correlation, decoding, observations). Nothing is written around the intake path.

## Steps

| Step | What | Result |
|---|---|---|
| I1 | `mdms/intake/distill.py` (`python -m mdms.intake.distill SOURCE OUTPUT`): MongoDB Extended JSON exports of ChirpStack uplink events become JSON Lines, one envelope per line, per device and envelope format, ordered by earliest gateway time | Uploadable files, checked against the intake adapter |
| I2 | Development setup: meter families and models, the decoders (tested, approved, assigned), the ChirpStack integrations, meters registered with their device identities | Imported uplinks resolve to real meters |
| I3 | Import API and worker on `ingest.import_file` / `ingest.import_record` (purpose `payload_history`): upload stored privately, one import record per line, records processed one at a time through `ingest.record_delivery` and the processing worker; accepted, rejected with reason, or duplicate. Command and background "Process" action | The data lands where live data goes |
| I4 | Import screen under Integrations: upload, progress, rejected records and reasons; needs `import.run` | Files are uploaded and followed on screen |

## Rules

- **Format as delivered.** Each record is classified by its own fields (`deduplicationId` marks ChirpStack v4). Only MongoDB type wrappers, the storage `_id` and keys the envelope's ChirpStack version does not define are removed; every removal is counted in `distill-report.json`. Nothing is converted between versions or invented. The network server's decoded `object` is kept as delivered (the adapter never reads it).
- **One file per device and envelope format** (`<deveui>.chirpstack_v3.jsonl`, `<deveui>.chirpstack_v4.jsonl`), because each format arrives through its own integration.
- **Received time** of an imported uplink is its original gateway time, not the upload time.
- **Same file twice** is refused (unique per organization, purpose and SHA-256); the same uplink in two files is a duplicate, not counted twice.
- **Unknown devices** are stored as unresolved evidence, never dropped.
- **No real data in the repository.** Distilled files hold gateway names and locations; they stay with the project files. Tests use synthetic records.

## I1 result on the sample histories (2026-12-22)

159 exported files, 319,129 records: 282,535 ChirpStack v3 events and 36,594 ChirpStack v4 events. The network server moved from v3 to v4 on 2026-10-19; every meter has v4 events after that date, and 151 also have v3 events before it. The portal that stored them added v3-style copies to the v4 events (`devEUI`, `deviceName`, `gatewayID`, `uplinkID`, `loRaSNR` and others), its own reception time on each gateway entry, and on 5 events a geolocation enrichment. All copies equal their v4 originals (0 differ), and all are removed. No v3 event lost a key. Every distilled line is read by the intake adapter with the same payload, fPort and number of gateway receptions as the source. Output: 310 files, 342 MB, largest 13 MB.

Consequence for I2 and I3: the history comes through **two integrations**, the v3 network server until 2026-10-19 and the v4 one after, and each meter's registration moves from the first to the second on that date.

## I2 development setup (2026-12-22)

`scripts/dev_history_setup.py OWNER_DSN DISTILLED_DIR --family PREFIX=A --family PREFIX=B` prepares a development database already seeded by `scripts/dev_seed.py`, with the API running under `MDMS_DEV_LOGIN`. The DevEUI prefixes are given on the command line, so supplier identifiers stay out of the repository. It can be run again; each step looks for what exists first.

- **Platform catalog, by SQL** (there is no catalog API): a manufacturer, radio model and meter model per family (`FA-PREPAID`, `FB-BULK`, radio integrated), the 16 measurement types the example definitions output, the `lorawan_dev_eui` namespace, register `fwd` (Family A in litres, Family B in m³). A second development user, `approver` (subject `approver`), holding `decoder.approve`, because approval needs a second person. Each model's meter clock convention: fixed +02:00, basis `inferred` (sample analysis F6), from the start of the history; there is no clock convention API yet.
- **Decoders, through the API:** each example definition becomes an organization decoder, its test vectors frozen cases in a suite, the version run by the engine (all cases passed), marked tested by `admin`, approved by `approver`, and assigned to its model for every fPort from the start of the history. The stored version drops the `-example` suffix (the database takes `MAJOR.MINOR.PATCH` only): Family A 0.2.0, Family B 0.1.0. The script approves no inferred register output (D-77): that stays the product owner's decision.
- **Integrations and meters, through the API:** one integration per envelope format; each meter registered with its DevEUI, meter number and serial from the device name (the upper-case spelling where exports differ in case), custody from the day of its first uplink. The v3 registration closes, and the v4 one opens, halfway between the last v3 uplink (2026-10-19 08:57:22 UTC) and the first v4 uplink (09:48:49 UTC) of the whole history: 2026-10-19 09:23:06 UTC. The script refuses histories whose v3 and v4 spans overlap.

Result on `mdms_dev`: 159 meters (133 Family A, 26 Family B), 151 closed v3 registrations, 159 open v4 registrations, both decoders approved and assigned. Check without keeping data: the first, last and four random envelopes of each of the 310 files (1,822 uplinks) were recorded and processed through the real intake path in one transaction, then rolled back. All 1,822 resolved to their meter through the right integration; 1,801 decoded, 20 matched no frame (the undocumented Family A 29-byte fPort 37 frame and the Family B 56-byte frame), 1 was invalid (a known partial Family B record).

Findings for I3:

- **Few register readings.** Under the approved fields only the Family A fPort 119 protocol 4 totaliser feeds a reading: 47 uplinks in the whole history. The daily and live totalisers (fPorts 60/61, protocol 6) are inferred and have no register output (DF-P8). Fields are approved on a tested version only, so turning them on means a new version (0.2.1) with those outputs, approved per field (D-77), and its assignment replacing 0.2.0's. Deciding before the import avoids reprocessing.
- **Meter clocks.** The +02:00 convention is applied; 44 of the 47 reading uplinks then agree with the gateway to the hour. Three come from meters whose clocks were hundreds of days behind; the system flags them (`deviation_exceeds_policy`) and places them at gateway time, as designed.
- **Speed.** The setup took about 30 minutes, nearly all of it API round trips (about 1 to 2 s each locally). The importer must call the intake functions directly, not the HTTP API per record.
