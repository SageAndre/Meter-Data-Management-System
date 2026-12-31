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

## I3 import API and worker (2026-12-22)

- **Database** (`db/migrations/0024_history_import.sql`): `ingest.register_import_file` (needs `import.run`, an active integration of the organization; the file's format is the integration's envelope format; the same file twice is refused by the existing unique key), `ingest.import_delivery` (records one pending line through `ingest.record_delivery` with its import record; the stored line itself is the envelope; an envelope already delivered to the integration, by SHA-256, makes the record a duplicate), `ingest.reject_import_record`, `ingest.import_file_progress` (counts; `processing` while records are pending, then `complete` or `partially_rejected`, audited). Indexes for the envelope hash, deliveries by import record and pending records.
- **Worker** (`mdms/intake/imports.py`): a file is checked (UTF-8, at most 64 MiB, not empty), kept in private storage (`org/<org>/imports/<sha256>.jsonl`) and each non-empty line becomes an import record numbered by its line. Processing takes pending records in line order, a batch per transaction and a savepoint per record: the integration's adapter reads the line, the received time is the earliest gateway time (else the network time), `ingest.import_delivery` records it, and the processing worker resolves, correlates, decodes and stores observations. Rejected, with the reason kept on the record: not JSON or not an object, no uplink, no device identity, no time, or a fault while processing (`processing_failed`, so nothing of that line is stored). Unknown devices are accepted and stay unresolved. Records are locked while taken, so runs never take a record twice; whatever is pending is taken up by the next run.
- **Command:** `python -m mdms.intake.imports --user PROVIDER:SUBJECT upload --integration ID|auto [--process] FILE...`, `process FILE_ID...|--all`, `status`. It opens a session for that user through the sign-in functions (`MDMS_DATABASE_URL` as the API's login role, `MDMS_STORAGE`). `auto` takes the active integration whose envelope format is part of the file name.
- **API** (`mdms/api/imports.py`, all need `import.run`): `POST /api/imports` (multipart file and integration), `GET /api/imports`, `GET /api/imports/{id}` (counts, what became of the accepted uplinks by resolution and decoding outcome, rejection reasons), `GET /api/imports/{id}/records?outcome=` (lines in order with their reason and message), `POST /api/imports/{id}/process` (a background thread in the requester's session; resumable if the session ends).

## I4 import screen (2026-12-22)

`frontend/src/screens/Imports.tsx`, at `/integrations/imports`, reached from a "History imports" button on Integrations and from each active integration ("Import uplink history through this integration", which preselects it). Shown only with `import.run`; the API refuses without it.

- **List beside detail:** imports with file, integration, status, lines, rejected and upload time; sortable; it refreshes while any import is processing.
- **Upload:** choose an active integration and a file; the same file again opens its earlier import with a note. Nothing is processed until Process is pressed.
- **Detail:** status, progress bar and counts (accepted, already received, rejected, not processed yet), polled every 2 s while processing; Process, or Continue processing when it stopped part way. What became of the accepted uplinks (meter match and decoding outcome), with a link to those uplinks in Messages. Rejected lines with their reason and the start of the line, by reason and paged.

## Sample history imported (2026-12-23)

All distilled sample files were imported into `mdms_dev` with the command, using the decoders as they are (Family A 0.2.0 without the protocol 6 totalisers, DF-P8; Family B 0.1.0).

- **Files:** 310, all `complete` (151 ChirpStack v3, 159 ChirpStack v4).
- **Lines:** 319,129 (282,535 v3, 36,594 v4): 316,631 accepted, 2,498 duplicates (an envelope already delivered to the integration), none rejected.
- **Uplinks:** 316,631 messages from 2022-06-12 to 2026-11-29, all resolved to their meter at event time.
- **Decoding:** 304,844 decoded, 42 decoded with warnings, 11,062 no frame, 683 payload invalid.
  - No frame: 10,994 are Family B fPort 2 frames of 56 bytes, which the 0.1.0 definition does not describe; 68 are fPort 37 frames of 29 bytes, not yet looked at.
  - Payload invalid: all 683 are fPort 0 messages with no payload (MAC-only uplinks).
- **Observations:** 993,554 measurements and 47 register readings from 4 meters. That matches the history: only 47 uplinks carry a reading the definitions approve for register output. There were no meter events.

These figures are from the decoder versions in use at the time, before D-86 (2026-12-23) made each meter's total volume its register reading in Family A 0.2.1 and Family B 0.1.1 (readings marked `suspect`, the fields stay `inferred`). Reprocessing the history with those versions turns most of these uplinks into register readings.
