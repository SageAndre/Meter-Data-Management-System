"""The development history setup (I2): survey of distilled files and the v3-to-v4 cutover. Synthetic data."""

import datetime as dt
import importlib.util
import json
import pathlib

import pytest

SCRIPT = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "dev_history_setup.py"
spec = importlib.util.spec_from_file_location("dev_history_setup", SCRIPT)
setup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(setup)

UTC = dt.timezone.utc


def v3(name, *times):
    return {"devEUI": "aa", "deviceName": name, "fPort": 1, "data": "AA==",
            "rxInfo": [{"gatewayID": f"gw{i}", "time": t} for i, t in enumerate(times)]}


def v4(name, gw_time, time=None):
    return {"deduplicationId": "x", "time": time or gw_time, "deviceInfo": {"devEui": "aa", "deviceName": name},
            "fPort": 1, "data": "AA==", "rxInfo": [{"gatewayId": "gw", "gwTime": gw_time}]}


def write(directory, name, records):
    (directory / name).write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")


def test_survey_reads_names_first_uplink_and_spans(tmp_path):
    write(tmp_path, "a1a1000000000001.chirpstack_v3.jsonl",
          [v3("sn-1", "2025-01-02T10:00:00Z", "2025-01-02T09:59:59Z"), v3("SN-1", "2025-03-01T00:00:00Z")])
    write(tmp_path, "a1a1000000000001.chirpstack_v4.jsonl", [v4("SN-1", "2025-05-01T12:00:00+00:00")])
    write(tmp_path, "b2b2000000000002.chirpstack_v4.jsonl", [v4("77", "2025-06-01T00:00:00+00:00")])
    (tmp_path / "distill-report.json").write_text("{}")
    devices, spans = setup.survey(tmp_path, {"a1a1": "A", "B2B2": "B"})
    a = devices["A1A1000000000001"]
    assert a["family"] == "A" and a["names"] == {"sn-1", "SN-1"}
    assert a["formats"] == {"chirpstack_v3", "chirpstack_v4"}
    assert a["first"] == dt.datetime(2025, 1, 2, 9, 59, 59, tzinfo=UTC)          # earliest gateway time
    assert devices["B2B2000000000002"]["family"] == "B"
    assert spans["chirpstack_v3"] == [dt.datetime(2025, 1, 2, 9, 59, 59, tzinfo=UTC), dt.datetime(2025, 3, 1, tzinfo=UTC)]


def test_survey_refuses_a_device_without_family(tmp_path):
    write(tmp_path, "c3c3000000000003.chirpstack_v4.jsonl", [v4("x", "2025-06-01T00:00:00+00:00")])
    with pytest.raises(SystemExit, match="no --family"):
        setup.survey(tmp_path, {"a1a1": "A"})


def test_cutover_is_halfway_between_last_v3_and_first_v4():
    t = lambda s: dt.datetime.fromisoformat(s)  # noqa: E731
    spans = {"chirpstack_v3": [t("2025-01-01T00:00:00+00:00"), t("2025-10-19T08:00:00+00:00")],
             "chirpstack_v4": [t("2025-10-19T10:00:00+00:00"), t("2025-12-01T00:00:00+00:00")]}
    assert setup.cutover(spans) == t("2025-10-19T09:00:00+00:00")


def test_cutover_refuses_overlapping_histories():
    t = lambda s: dt.datetime.fromisoformat(s)  # noqa: E731
    spans = {"chirpstack_v3": [t("2025-01-01T00:00:00+00:00"), t("2025-10-19T11:00:00+00:00")],
             "chirpstack_v4": [t("2025-10-19T10:00:00+00:00"), t("2025-12-01T00:00:00+00:00")]}
    with pytest.raises(SystemExit, match="overlap"):
        setup.cutover(spans)


def test_one_format_needs_no_cutover():
    now = dt.datetime.now(UTC)
    assert setup.cutover({"chirpstack_v4": [now, now]}) is None


def test_families_cover_every_measurement_type_the_example_definitions_output():
    known = {code for code, *_ in setup.MEASUREMENT_TYPES}
    for fam in setup.FAMILIES.values():
        doc = json.loads((setup.EXAMPLES / "examples" / fam["definition"]).read_text(encoding="utf-8"))
        used = {o["measurement_type"] for f in doc["frames"] for o in f.get("outputs", [])}
        assert used <= known, used - known
        registers = {o["register_code"] for f in doc["frames"] for o in f.get("outputs", []) if o.get("register_code")}
        assert registers <= {code for code, *_ in fam["registers"]}
