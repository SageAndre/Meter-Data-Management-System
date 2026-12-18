# Sample Payload Analysis (2026-12-18)

Three uplink histories provided by the product owner, one file per device, exported from the network server's MongoDB store (MongoDB extended JSON). The files are kept in the project files, not in this repository, because they contain operational data (gateway names and locations).

| File (DevEUI) | Records | Period | Device |
|---|---|---|---|
| 9cd9cb00000237d1 | 1,954 | 2024-12-16 to 2026-11-29 | Prepaid customer water meter with valve (manufacturer family A) |
| 9cd9cb0000032eed | 4 | 2026-11-19 | Same family, newly commissioned |
| 004a7701240c08e0 | 10,969 | 2025-11-04 to 2026-11-19 | Bulk water meter (manufacturer family B) |

## Findings

### F1. Two network-server envelope formats in one history
Every file changes envelope format on 19 to 20 October 2026: ChirpStack v3 style (`devEUI`, `rxInfo[].time`, `uplinkID` per gateway) before, ChirpStack v4 style (`deduplicationId`, `deviceInfo`, `gwTime`, `time`) after. One device's history spans two integration formats.
**Model impact:** integration types must be per envelope format (`chirpstack_v3`, `chirpstack_v4`), and correlation must work across them. This is a real case of scenario E and of a network-server migration.

### F2. The network server's decoded `object` is unreliable
The server-side codec failed on 2,317 of 10,969 bulk-meter messages (fPort 223: "Frame too short") and on fPorts 5, 66, 225 and 119 (protocol version 6) for family A. Some field names are misspelled (`Temerature`).
**Model impact:** confirms D-01 and D-02. The raw payload (`data`) is the evidence. The server's `object` is kept inside the delivery envelope as a third party's interpretation and is never used as a source of readings.

### F3. Payload format version is inside the payload
Family A: the first byte of fPorts 59, 60, 61, 119 and 225 is a protocol version (`04`, `05`, `06`); lengths differ per version (fPort 119: 50 bytes for v4, 35 for v5, 37 for v6). Family B: fPort 2 carries a fixed 36-byte frame starting `0x68` and ending `0x16`, with the meter address in BCD.
**Model impact:** confirms `decoder_frame.selector` needs a discriminator (first byte) and `firmware_key` / payload-format version must be readable from the payload, not only from device records.

### F4. Repeated transmissions: same frame counter, same payload, seconds apart
Bulk meter: 1,841 consecutive repeats of the same frame counter, 1,747 of them within 60 s (typically 3 to 5 s apart), heard by overlapping gateways, all with `confirmed = true` uplinks. This is the pattern of a device retransmitting a confirmed uplink.
Family A: 65 same-counter-and-payload groups, many with 0.0 s difference and different per-gateway uplink ids: the same transmission stored twice upstream.
Same payload with a **new** frame counter within 60 s occurs only for empty fPort 0 frames.
**Proposed for U-01:** for profiles using confirmed uplinks, same device + same frame counter + same counter epoch + identical payload + received ≤ 60 s apart → `device_retransmission`, status `confirmed`. Same payload with a different frame counter is never matched by this rule.

### F5. Frame counters reset constantly on the bulk meter
1,254 counter drops in one year, usually back to 1, often every few hours. Counter values repeat many times a day.
**Model impact:** counter epochs and short time windows are essential; matching on counter and payload alone would wrongly merge real readings (supports D-20 and P-21).

### F6. Device clocks are local time, not UTC, and can be badly wrong
Family A: device timestamps (seconds since epoch) are about +2 h from reception, i.e. local time (UTC+2) encoded as if UTC. The newly commissioned meter's clock is about 77 days behind (a real clock anomaly).
Family B: hourly profile timestamps are local date-time strings with no zone (`2025-11-04 23:00:00` received at 21:00Z).
**Model impact (new):** each device model or device needs a recorded **device clock convention** (UTC, fixed offset, or named local zone), so `measured_at` can be computed and its basis recorded. Clock validity checks (scenario C) are needed from day one.

### F7. Delivery delays
Record time minus gateway time: median 0 s; maximum 32 s for the bulk meter and about 71 minutes for family A.
**Proposed for U-06:** starting `max_delivery_delay` of 2 hours for these ChirpStack integrations, reviewed after a month of live data.

### F8. Identifiers and serials
Device names mix case (`SPMC250001453612`, `spmc270002086213`). The bulk meter's device name (`2509206028`) differs from the meter address inside its payload (`2509000028`).
**Proposed for U-08:** normalize serials by trimming and upper-casing, keep leading zeros. Treat the in-payload meter address as a separate identity namespace (`meter_protocol_address`, scoped to manufacturer), not as the serial.

### F9. Interval and daily data
Family A sends 24 hourly values (fPort 59) and midnight totalizer plus deltas (fPorts 60/61); family B sends hourly records with cumulative totals and flow. Both families report prepaid or valve information (fPort 210 credit tokens; valve status bits).
**Model impact:** none now; confirms interval data and repeated-measurement classification are needed in 1a.

### F10. Probable duplicates
No sample showed a case where only weaker evidence (no counter, no gateway overlap) suggested a duplicate.
**Proposed for U-09:** `probable` correlations do not suppress readings for these profiles.

## Proposed changes for the Stage 1a physical specification

1. Integration types per envelope format: `chirpstack_v3`, `chirpstack_v4` (adapter code per network-server format is protocol infrastructure, not meter-supplier logic; see U-11).
2. `device_clock_convention` on the communication device model with optional per-device override.
3. Identity namespace `meter_protocol_address` (scope manufacturer).
4. The network server's decoded object stays in the envelope only.
