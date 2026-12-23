# History uploads v0.1

Built 2026-12-23 at the product owner's request (D-87): add the exported JSON history files of the meters in the app, and the meters, their messages and readings, and the gateways fill in from them.

## What a person does

1. **Metering Operations → Upload data.** Choose or drop any number of files.
2. The first time a kind of meter appears, say which meter model it is (or add the model). The question comes once per kind; its files wait until then.
3. Reading goes on in the background. Each file links to its meters; anything that did not fit is named with its reason.

Adding a file again, or one that overlaps an earlier one, adds only what is new.

## What a file fills in

| From the file | Becomes | Rule |
|---|---|---|
| Device (DevEUI, name) | Meter, held by the organization since its first message | Found by DevEUI, then by serial or meter number among the organization's meters; registered only when neither is known |
| Device name | Serial and meter number | Digits only, leading zeros kept (a setting per kind; the name itself when it has fewer than 6 digits) |
| Uplinks | Raw messages, decoded values, readings | The path of a live message: matched, checked for duplicates, decoded, stored. The export is kept as uploaded, and its envelopes as a history file |
| Gateways (name, position) | Gateway names and places | Only for a gateway without a place; marked "reported by the network server". An entry someone made is never replaced |

Uploaded meters belong to no client or site. Installing them stays a separate, deliberate step.

## Decisions taken in the build (proposed)

- **HU-P1: a kind of device** is the network server's application plus the first six characters of the DevEUI. The model of a meter cannot be read from a file, so a person says it once per kind. A later change counts for meters added from then on; a registered meter keeps its model.
- **HU-P2: a meter already registered on another model keeps that model.** The file's messages go to it and the difference is shown; no second meter is made.
- **HU-P3: custody reaches back** to the day of a device's first message when nobody else held the meter then. The database refuses it otherwise.
- **HU-P4: a gateway's place reported by the network server** may fill an empty place, with its origin kept (`capture_method = network_server`).

## Notes

- Files: one JSON list, or one JSON object per line; UTF-8; up to 64 MB. MongoDB type wrappers are removed; ChirpStack v3 and v4 messages may be mixed in one file (`mdms/intake/distill.py`).
- Permissions: `import.run`, `meter.register` and `integration.manage` together; adding a model needs `catalog.manage`.
- Messages of a model without a decoder are kept and give no readings. After a decoder is approved and assigned, **Continue** reads them. Messages that were decoded by an earlier decoder version are not decoded again; that is reprocessing (D-92, `python -m mdms.intake.reprocess`).
- Messages go to the active integration of their format, or to one made for uploads when there is none or more than one.
- A run lives in the API process and in the requester's session. When either ends, **Continue** takes up what is left; nothing is counted twice.
- Tables: `ingest.history_upload`, `history_upload_part`, `history_upload_device`, `history_upload_gateway`, `device_kind` (`db/migrations/0030_history_uploads.sql`). Code: `mdms/intake/uploads.py`, `mdms/api/uploads.py`, `frontend/src/screens/Uploads.tsx`.

## Speed

Reading a file takes about 7 ms per message with three files at a time on a small server. Three things made the difference: lookups shared within a batch (`Lookups` in `mdms/intake/processing.py`), plans reused within a transaction (monthly partitions make planning slower than the query), and indexes for duplicate correlation, which used to read every earlier message. PostgreSQL's JIT is switched off for the application's connections: it took seconds on pages that need milliseconds.
