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
