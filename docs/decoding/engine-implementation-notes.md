# Decoding engine: implementation notes

The engine in `mdms/decoding/` implements the decoding definition format v1.0 (D-26), DF-A1 (D-28) and DF-A2 (D-45). It holds no manufacturer, model or fPort knowledge; a test fails if a supplier family name or a network-server name appears in its source.

| Module | Spec |
|---|---|
| `fields.py` | §4.1 operations, §4.2 modifiers |
| `exact.py` | §4.3 exact decimals (reject, never round) |
| `limits.py` | §4.3 execution limits |
| `selection.py` | §6.2 Stage A (assignments), §6.3 Stage B (identification), §6.4 Stage C (frame match) |
| `engine.py` | §8 decoded output, DF-A2 register-reading gate |
| `timestamps.py` | §7.3 normalization (layer 2b), D-35, D-36 |
| `validation.py` | §5 rules 1 to 12, DF-A2 evidence rules |
| `vectors.py` | §10 test-vector runs |

## Where the engine refines the specification

These are choices the specification leaves open. None changes an approved rule.

1. **Frame-level `reject_frame`.** An `expect` or `checksum` inside a frame that fails with `reject_frame` gives outcome `no_frame`, warning `frame_rejected:<frame>.<field>`, and keeps the fields extracted so far as evidence. No other frame is tried, so selection stays deterministic.
2. **Missing values.** Hex markers are compared with the stored bytes before any interpretation (so `ffff` in a BCD field is `missing_indicator`, not `invalid`). Integer markers are compared with the raw integer before transform.
3. **Range and precision (DF-A1).** Checked on every decimal result (transform, mantissa-exponent). Plain integers (at most 64 bits) are emitted as integers; the database's exact-decimal domain checks them again when stored.
4. **Absent sources.** An output whose source field is not present produces no observation and a top-level warning `output_source_not_present:<field>:<presence>`. Absence is never shown as zero.
5. **Clock source `unknown`.** The normalizer asks the configured resolver for source `unknown` as well. Test vectors give one convention for whatever sets the clock. The Stage 1a `catalog.clock_convention` table accepts only `meter` and `communication_device`, so intake (PR 3) must decide which chain applies to `unknown`; it will flag that choice on the timestamp.
6. **Clock check.** The 48 h policy (D-36) is applied to every converted timestamp. The boundary-aware rule for timestamps that mark a period end (limitation L5) is still open.
7. **Derived times.** `start_of_local_day` and `floor_hour` are computed on the meter's wall clock and then converted with the same convention. This corrected the earlier hand-made worked example for fPort 60 v5, which had used the send time.
8. **Content hash.** `content_sha256()` hashes canonical JSON (sorted keys, no whitespace). The database hashes its stored document text, which differs; intake passes the database hash through `decoder_meta` so outputs name exactly the stored version.
9. **Checksums.** `crc16_ccitt` is CRC-16/CCITT-FALSE (poly 0x1021, init 0xFFFF). Stored 16-bit checksums default to little-endian for Modbus and big-endian for CCITT, overridable with `endian`. Algorithms are tested against the published check values for "123456789".
10. **Deviation.** Computed in whole microseconds, emitted as a JSON number with at most six decimals.
11. **Validator additions.** `enum` cannot be combined with `transform`; `repeat` needs exactly one of `count` or `count_field`; array elements need the parameters of their type.
12. **Evidence mapping (DF-A2).** In the examples, agreement with the network server's codec over the samples is recorded as `experimentally_verified` with citation kind `codec_comparison`. If the product owner prefers to treat codec agreement as `inferred`, that is a data change in the definitions, not a code change.

## Running

```
pip install -e ".[test]"
pytest -q tests/decoding                                   # no database needed
MDMS_SAMPLE_DIR=/path/to/samples pytest -q tests/decoding  # also decodes every real sample record
```

The sample histories hold gateway names and locations and are never committed.

## Result over the real samples (2026-12-19)

All 12,927 records of the three histories were decoded: 24 had an empty payload, 105 Family A records on fPorts 5, 37 and 66 gave `no_frame` (no layout defined, L4), and every other record selected its frame with outcome `ok`. No `failed`, `partial` or `limit_exceeded` outcomes. Field agreement with the network-server codec is identical to §11.1 of the specification: every experimentally verified field matches on every comparable record; the three known disagreements are on fields marked inferred or unverified (`device_serial`, `iot_uplinks`, `daily_delta_b`).
