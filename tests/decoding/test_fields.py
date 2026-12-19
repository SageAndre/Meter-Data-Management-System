"""Field operations and modifiers (spec §4.1, §4.2) on constructed payloads."""

from mdms.decoding import decode

from .helpers import doc, f, field_of


def run(fields, payload_hex, **kw):
    return decode(doc(fields, **kw), 10, bytes.fromhex(payload_hex))


def test_uint_and_int_endianness_and_sign():
    out = run([f("a", "uint", offset=0, size=2, endian="little"),
               f("b", "uint", offset=0, size=2, endian="big"),
               f("c", "int", offset=2, size=1, endian="little")], "0102ff")
    assert [field_of(out, n)["value"] for n in "abc"] == [0x0201, 0x0102, -1]
    assert field_of(out, "a")["byte_range"] == [0, 2]
    assert field_of(out, "a")["raw_hex"] == "0102"


def test_bits_signed_and_unsigned():
    out = run([f("lo", "bits", offset=0, size=1, endian="little", bit_offset=0, bit_length=4),
               f("hi", "bits", offset=0, size=1, endian="little", bit_offset=4, bit_length=4, signed=True)], "f3")
    assert field_of(out, "lo")["value"] == 3
    assert field_of(out, "hi")["value"] == -1
    assert field_of(out, "hi")["bit_range"] == [4, 4]


def test_bcd_digits_transform_and_invalid_nibble():
    out = run([f("addr", "bcd", offset=0, size=2, digit_order="as_stored"),
               f("volts", "bcd", offset=2, size=2, digit_order="reversed_bytes", transform={"scale": "0.01"}),
               f("bad", "bcd", offset=4, size=1, digit_order="as_stored")], "1234730 3 1a".replace(" ", ""))
    assert field_of(out, "addr")["value"] == "1234"
    assert field_of(out, "volts")["value"] == "3.73"
    bad = field_of(out, "bad")
    assert bad["presence"] == "invalid" and "invalid_bcd_digit" in bad["warnings"]
    assert out["outcome"] == "partial"


def test_bytes_hex_and_ascii():
    out = run([f("h", "bytes", offset=0, size=2, encoding="hex"),
               f("t", "bytes", offset=2, size=2, encoding="ascii"),
               f("u", "bytes", offset=4, size=1, encoding="ascii")], "abcd4f4bff")
    assert field_of(out, "h")["value"] == "abcd"
    assert field_of(out, "t")["value"] == "OK"
    assert "non_ascii_bytes" in field_of(out, "u")["warnings"]


def test_mantissa_exponent_is_exact():
    out = run([f("m", "mantissa_exponent", offset=0, size=1, endian="little",
                 mantissa_bits=[0, 6], exponent_bits=[6, 2], base=10)], "48")
    m = field_of(out, "m")
    assert m["value"] == "80" and m["raw_value"] == {"mantissa": 8, "exponent": 1}


def test_array_and_missing_elements():
    out = run([f("v", "array", offset=0, count=3, stride=1,
                 element={"type": "uint", "size": 1, "endian": "little", "transform": {"scale": "10"},
                          "missing_values": [255]})], "0102ff")
    assert field_of(out, "v")["value"] == ["10", "20", None]


def test_repeat_with_count_field_and_truncation():
    out = run([f("n", "uint", offset=0, size=1, endian="little"),
               f("recs", "repeat", offset=1, record_size=2, count_field="n", max_records=8,
                 record=[f("id", "uint", offset=0, size=1, endian="little"),
                         f("val", "uint", offset=1, size=1, endian="little")])],
              "03" "0110" "0220", length={"min": 1})
    recs = field_of(out, "recs")
    assert recs["value"] == [{"id": 1, "val": 16}, {"id": 2, "val": 32}]
    assert "records_truncated_by_payload" in recs["warnings"]


def test_repeat_max_records():
    out = run([f("recs", "repeat", offset=0, record_size=1, max_records=2,
                 record=[f("x", "uint", offset=0, size=1, endian="little")])], "010203", length={"min": 0})
    recs = field_of(out, "recs")
    assert [r["x"] for r in recs["value"]] == [1, 2]
    assert "records_beyond_max_records" in recs["warnings"]


def test_epoch_and_bcd_timestamps_recorded_as_represented():
    out = run([f("t1", "timestamp", offset=0, size=4, endian="little", encoding="epoch_seconds",
                 semantics="wall_clock", clock_source="meter"),
               f("t2", "timestamp", offset=4, encoding="bcd_datetime",
                 layout=["second", "minute", "hour", "day", "month", "year2"], year_base=2000,
                 semantics="wall_clock", clock_source="unknown")],
              "00000000" "090023041125")
    assert field_of(out, "t1")["value"] == "1970-01-01T00:00:00"
    assert field_of(out, "t2")["value"] == "2025-11-04T23:00:09"
    ts = {t["field"]: t for t in out["timestamps"]}
    assert ts["t2"]["raw_hex"] == "090023041125" and ts["t2"]["normalization"] is None


def test_bcd_timestamp_with_impossible_date_is_invalid():
    out = run([f("t", "timestamp", offset=0, encoding="bcd_datetime", layout=["day", "month", "year2"],
                 semantics="wall_clock", clock_source="meter")], "311325")
    assert field_of(out, "t")["presence"] == "invalid"
    assert out["timestamps"] == []


def test_expect_reject_frame_gives_no_frame():
    out = run([f("start", "expect", offset=0, hex="68", on_failure="reject_frame")], "69")
    assert out["outcome"] == "no_frame"
    assert out["warnings"] == ["frame_rejected:f1.start"]
    assert out["observations"] == []


def test_expect_warn_keeps_decoding():
    out = run([f("start", "expect", offset=0, hex="68"), f("x", "uint", offset=1, size=1, endian="little")], "6901")
    assert field_of(out, "start")["value"] is False
    assert "expect_failed" in field_of(out, "start")["warnings"]
    assert out["outcome"] == "ok"


def test_checksum_algorithms_against_published_check_values():
    data = b"123456789".hex()
    cases = {"crc16_modbus": "374b", "crc16_ccitt": "29b1", "crc8_maxim": "a1",
             "sum8": format(sum(b"123456789") & 0xFF, "02x"), "xor8": "31"}
    for algorithm, stored in cases.items():
        out = run([f("c", "checksum", offset=9, algorithm=algorithm, range=[0, 9])], data + stored)
        assert field_of(out, "c")["value"] is True, algorithm
    bad = run([f("c", "checksum", offset=9, algorithm="xor8", range=[0, 9])], data + "00")
    assert "checksum_failed" in field_of(bad, "c")["warnings"]


def test_missing_values_integer_and_hex():
    out = run([f("a", "uint", offset=0, size=2, endian="little", missing_values=[65535]),
               f("b", "bcd", offset=2, size=2, digit_order="as_stored", missing_values=["ffff"])], "ffffffff")
    for name in "ab":
        x = field_of(out, name)
        assert x["presence"] == "missing_indicator" and x["value"] is None


def test_enum_known_and_unknown_codes():
    out = run([f("a", "uint", offset=0, size=1, endian="little", enum={"1": "open"}),
               f("b", "uint", offset=1, size=1, endian="little", enum={"1": "open"})], "0107")
    assert field_of(out, "a")["value"] == {"code": 1, "label": "open"}
    assert field_of(out, "b")["value"] == {"code": 7, "label": None}
    assert "unknown_enum_code" in field_of(out, "b")["warnings"]


def test_conditions():
    fields = [f("kind", "uint", offset=0, size=1, endian="little"),
              f("x", "uint", offset=1, size=1, endian="little", when={"field": "kind", "op": "eq", "value": 1}),
              f("y", "uint", offset=1, size=1, endian="little",
                when={"any": [{"field": "kind", "op": "bit_set", "value": 1}, {"field": "x", "op": "present"}]})]
    one = run(fields, "0105")
    assert field_of(one, "x")["value"] == 5 and field_of(one, "y")["value"] == 5
    two = run(fields, "0205")
    assert field_of(two, "x")["presence"] == "absent_condition_false"
    assert field_of(two, "y")["value"] == 5
    four = run(fields, "0405")
    assert field_of(four, "y")["presence"] == "absent_condition_false"


def test_short_payload_is_absent_never_zero():
    out = run([f("a", "uint", offset=0, size=1, endian="little"),
               f("b", "uint", offset=1, size=2, endian="little")], "01", length={"min": 1})
    b = field_of(out, "b")
    assert b["presence"] == "absent_short_payload" and b["value"] is None
    assert out["outcome"] == "partial"


def test_unverified_field_is_flagged():
    out = run([f("a", "uint", offset=0, size=1, endian="little", evidence_basis="unverified")], "01")
    a = field_of(out, "a")
    assert a["evidence_basis"] == "unverified" and "meaning_or_layout_unverified" in a["warnings"]
