# Family A decoder v0.2.0: manufacturer workbook review

Status: **draft for product-owner review (2026-12-22).** Proposals DF-P7..DF-P9 below are not rules until approved.

## Source

The Family A manufacturer's packet definition workbook (one sheet per fPort, version log from 2024-08-20 to 2025-04-15, maintained by the manufacturer's engineers) was supplied on 2026-12-22, and its manufacturer origin was confirmed the same day. The workbook names the supplier, so like the sample histories it is held in project files and not in the repository. The definition cites it per field as `manufacturer_document` with a sheet and table locator.

## What changed

[family-a.example-definition.json](examples/family-a.example-definition.json) is rebuilt as 0.2.0. Fields stated in the workbook are `documented` (DF-A2). Where the workbook does not describe a protocol version, the fields stay `inferred` or `unverified`.

| fPort | Workbook name | 0.1.0 | 0.2.0 |
|---|---|---|---|
| 5 | Ack-Ack | not decoded | `a.5.ack` documented (ack type, original port; the echoed downlink stays in the raw payload) |
| 37 | Installation and Transfer | not decoded | `a.37.install` documented (12 bytes); the 29-byte variant (68 records) is not in the workbook |
| 59 | Midnight 24 Hour Log | inferred | documented: element 0 is the hour before midnight, going backward |
| 60/61 | Midnight / Live Data Report | v5, v6 inferred | v3 (50 bytes with hourly values), v4, v5 documented; v6 inferred (see DF-P8) |
| 65 | Alarm Packet | not decoded | `a.65.v2` (three alarm records) and `a.65.v3` documented |
| 66 | Burst Alarm (Long) | not decoded | `a.66` documented |
| 119 | Weekly Data Report | v4, v5 inferred, v6 partly | v4, v5 documented; v6 unchanged (no workbook table) |
| 210 | Credit / Pairing Notification | identifiers inferred | all fields documented |
| 225 | 2-Minute Come Back Packet | one burst bit inferred | protocols 0, 1, 6 documented (full alarm flag word); protocol 7 (10 bytes) inferred flags, rest unverified |

Coverage on the 81,096 Family A records with a payload: **every record decodes except the 68 undocumented 29-byte fPort 37 frames** (0.1.0 left 3,129 undecoded).

Corrections to 0.1.0 from the workbook:

- fPort 119 v5 bytes 25-30 are four packed counters (FSK valid receives, FSK transmits, IoT uplinks, RF wake-ups; 10-bit mantissa, 2-bit decimal exponent). 0.1.0 read byte 28 alone as the IoT uplink count, which was wrong.
- The battery byte on fPorts 60/61 and 119 v4 is 7 bits of percentage plus a device-fault flag in bit 7. The codec disagrees exactly on the 3 frames with the flag set.
- Byte 1 of fPorts 60/61, 65, 66 and 119 v4 holds device type, get/set, more data, trigger type, valve state and installation state (0.1.0: unexplained "ops flags").
- Totalisers are in litres (workbook, fPort 119 and 37 sheets). This settles the totaliser part of DF-U1.
- Code tables from the workbook's Modes sheet: metering mode, installation state, device type, credit device, credit type, credit action.

## Checks against the sample histories

Every documented field was decoded on all records and checked for plausibility and, where the network-server codec gave a value, for agreement.

| Check | Result |
|---|---|
| fPorts 60/61 vs codec, on every frame where the codec gave the value | leak totaliser, credit, leak days 27,517 of 27,517; temperature 26,968 of 26,968; totaliser and daily values 27,515 of 27,517; battery 27,512 of 27,515 (the 3 others carry the fault flag) |
| fPort 119 v5 packed counters | non-decreasing per meter on 4,973 of 4,973 consecutive reports (the codec's readings of them are not) |
| fPort 119 v4 totaliser and battery vs codec | 47 of 47 |
| fPort 210 meter serial = the meter's own DevEUI suffix | 50 of 50 |
| fPort 60 protocol 6 time stamp at 23:59:59 local | 25,219 of 25,219 (the workbook's "1 second before midnight") |
| fPort 225 protocol 6 byte 5 = fPort 119 firmware subversion | 25 of 25 meters |
| fPort 37 old serial = the meter's own DevEUI suffix | 395 of 408 |
| Totaliser non-decreasing in device-time order | 27,413 of 27,433 pairs (the rest coincide with clock jumps) |

## Where the workbook and the data disagree

These are recorded in the fields' evidence notes. None is silently corrected.

| # | Field | Workbook | Data |
|---|---|---|---|
| W1 | fPorts 60/61 daily usage order | Bytes 19-21 hold Day 1 and Day 2, bytes 22-24 Day 0 and FBW left (Day 0 = day of the midnight) | The newest day is in bits 0-9 of bytes 19-21 and moves one position per day (14,251 and 13,590 of 15,253 next-day matches). Fields are named by observed order: `usage_day_newest`, `usage_day_previous`, `usage_day_before_previous` |
| W2 | fPorts 60/61 daily usage values | 10-bit mantissa, 2-bit exponent | Mantissa bits 8-9 are never set (27,334 frames); without exponent the value equals the totaliser difference **modulo 256** on 11,488 of 11,488 day pairs. Daily values of 256 or more wrap. **Not usable as usage** (DF-P9) |
| W3 | fPorts 60/61 leak days | Mantissa in bits 6-7, exponent in bits 0-5 | Reverse, like every other compressed field; the codec agrees with the reverse |
| W4 | fPort 60 protocol 5 time stamp | Midnight time stamp | 0 of 593 protocol 5 frames are at 23:59:59. Kept as extracted, no register time derived |
| W5 | fPorts 65 and 66 byte 1 | Device-state flags | Always 0x13 or 0x03, giving device type WMU, while the same 43 meters report SPM on fPorts 60/61 |
| W6 | fPort 66 burst volume | Volume since the burst was detected | Above `totaliser_at_burst_start` on 678 of 678 frames: looks like an absolute totaliser. Unit left null |
| W7 | fPort 225 protocol 6 byte 5 | Subversion letter (description copied from the battery field) | A number equal to the firmware subversion |
| W8 | fPort 119 v5 FSK counters | Field labels and descriptions swap receives and transmits | Field names follow the labels |

## Register readings

The only register reading in 0.2.0 is the fPort 119 protocol 4 totaliser (documented, litres, at the device time): 47 records. The protocol 6 midnight totaliser on fPort 60, which is most of the daily data, is `inferred` because the workbook shows the protocol 6 layout only through a decode example. It fed no register reading until DF-P8 was settled: since 2026-12-23 (D-86, version 0.2.1) it and the live totaliser on fPort 61 are register readings in litres. The totalisers equal the network-server codec's value on 3,946 of 3,946 comparable frames in 34 meter histories.

## Proposals

| ID | Proposal |
|---|---|
| DF-P7 | Treat the workbook as manufacturer documentation for Family A. Its fields are `documented` per field with a sheet locator, and conflicts with the data (W1-W8) are kept in the field notes and raised with the manufacturer. |
| DF-P8 | Protocol 6 on fPorts 60/61 stays `inferred` until the manufacturer confirms that it uses the protocol 5 layout. Then the midnight totaliser (fPort 60, 23:59:59 local) and the live totaliser (fPort 61) become register readings in litres. Until then, the product owner may approve them per field under D-77. **Approved per field by the product owner on 2026-12-23 (D-86); version 0.2.1 feeds both as readings, still `inferred`.** |
| DF-P9 | The fPort 60/61 daily usage values are extracted but never used as usage, because of the 8-bit wrap (W2). Daily usage comes from totaliser differences. |

## Questions for the manufacturer

1. Does protocol 6 on fPorts 60/61 use the protocol 5 layout (sheet 60's decode example suggests so)?
2. The order and width of the daily usage values (W1, W2): is the 8-bit wrap a known firmware issue, and in which firmware is it fixed?
3. fPort 225 protocol 7 (10 bytes) and fPort 119 protocol 6 (37 bytes): layouts?
4. fPort 37 29-byte variant: layout?
5. fPorts 65 and 66 byte 1 (W5) and fPort 66 burst volume (W6).
6. Which midnight the fPort 59 hourly values end at, and the unit of the hourly, credit and daily values.
7. The restart reason code table (codes 1, 2, 16 and 64 seen).

## Open items this does not settle

DF-U1 remains open for credit, hourly and daily units and all Family B units. DF-U4 is partly answered (the hour order is documented, the anchoring midnight is not). DF-U5 (Family B check byte) is unaffected. The workbook does not cover Family B.
