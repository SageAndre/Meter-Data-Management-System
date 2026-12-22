"""Distil stored uplink histories into the envelopes a network server delivers.

Input: MongoDB Extended JSON exports (one JSON array per file) of ChirpStack uplink events, as kept by
a portal that stored them. Output: JSON Lines, one envelope per line, exactly in the shape the network
server sends, so the MDMS intake adapters (``mdms.intake.adapters``) take them as if live.

What is removed, and only this:

- MongoDB type wrappers (``{"$numberInt": "5"}`` becomes ``5``) and the storage ``_id``.
- Keys that the envelope's ChirpStack version does not define. A portal that stored ChirpStack v4
  events next to v3 ones may have added v3-style copies (``devEUI``, ``gatewayID``, ``loRaSNR`` ...)
  to v4 events, plus enrichments of its own. Each removed key is counted in the report.

Each record is classified by its own fields: a ``deduplicationId`` marks a ChirpStack v4 event,
otherwise it is v3. Nothing is invented or converted between versions. Records are written per device
and per envelope format, ordered by the earliest gateway time, because each format arrives through its
own integration.

Run: ``python -m mdms.intake.distill SOURCE_DIR OUTPUT_DIR``. The output holds gateway names and
locations, so it belongs with the project files, never in the repository.
"""

from __future__ import annotations

import argparse
import base64
import collections
import json
import pathlib
import sys
from dataclasses import dataclass, field
from typing import Any

from .adapters import parse

# Fields of a ChirpStack v3 application-server uplink event (JSON integration) and its rxInfo entries.
V3_TOP = frozenset({
    "applicationID", "applicationName", "deviceName", "devEUI", "devAddr", "deviceProfileID", "deviceProfileName",
    "rxInfo", "txInfo", "adr", "dr", "fCnt", "fPort", "data", "object", "objectJSON", "tags", "confirmedUplink",
    "publishedAt",
})
V3_RX = frozenset({
    "gatewayID", "uplinkID", "name", "time", "timeSinceGPSEpoch", "rssi", "loRaSNR", "location", "board", "antenna",
    "fineTimestampType", "encryptedFineTimestamp", "plainFineTimestamp", "context", "channel", "rfChain",
})
# Fields of a ChirpStack v4 integration uplink event and its rxInfo entries.
V4_TOP = frozenset({
    "deduplicationId", "time", "deviceInfo", "devAddr", "adr", "dr", "fCnt", "fPort", "confirmed", "data", "object",
    "rxInfo", "txInfo", "relayRxInfo", "regionConfigId",
})
V4_RX = frozenset({
    "gatewayId", "uplinkId", "gwTime", "nsTime", "timeSinceGpsEpoch", "fineTimeSinceGpsEpoch", "rssi", "snr",
    "channel", "rfChain", "board", "antenna", "location", "context", "metadata", "crcStatus",
})
FORMATS = {"chirpstack_v3": (V3_TOP, V3_RX), "chirpstack_v4": (V4_TOP, V4_RX)}


class DistillError(ValueError):
    pass


def unwrap(value: Any) -> Any:
    """MongoDB Extended JSON to plain JSON values. Unknown wrappers are refused, never guessed."""
    if isinstance(value, dict):
        if len(value) == 1:
            (key, inner), = value.items()
            if key in ("$numberInt", "$numberLong"):
                return int(inner)
            if key == "$numberDouble":
                number = float(inner)
                if number != number or number in (float("inf"), float("-inf")):
                    raise DistillError(f"non-finite number {inner!r}")
                return number
            if key == "$numberDecimal":
                raise DistillError("$numberDecimal is not expected in an uplink event")
            if key in ("$oid", "$date") or key.startswith("$"):
                if key == "$oid":
                    return inner
                raise DistillError(f"unsupported MongoDB wrapper {key}")
        return {k: unwrap(v) for k, v in value.items()}
    if isinstance(value, list):
        return [unwrap(v) for v in value]
    return value


def envelope_format(record: dict) -> str:
    return "chirpstack_v4" if "deduplicationId" in record else "chirpstack_v3"


def device_eui(record: dict, fmt: str) -> str | None:
    eui = (record.get("deviceInfo") or {}).get("devEui") if fmt == "chirpstack_v4" else record.get("devEUI")
    return eui.lower() if isinstance(eui, str) else None


def earliest_time(record: dict, fmt: str) -> str:
    keys = ("gwTime", "nsTime") if fmt == "chirpstack_v4" else ("time",)
    times = [rx.get(k) for rx in record.get("rxInfo") or [] for k in keys if isinstance(rx, dict) and rx.get(k)]
    if fmt == "chirpstack_v4" and record.get("time"):
        times.append(record["time"])
    return min(times) if times else ""


@dataclass
class Report:
    files_read: int = 0
    records_read: int = 0
    records_written: int = 0
    by_format: collections.Counter = field(default_factory=collections.Counter)
    removed_keys: collections.Counter = field(default_factory=collections.Counter)
    copy_differs: collections.Counter = field(default_factory=collections.Counter)
    problems: list = field(default_factory=list)
    outputs: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "files_read": self.files_read, "records_read": self.records_read, "records_written": self.records_written,
            "by_format": dict(self.by_format),
            "removed_keys": {f"{fmt}:{where}:{key}": n for (fmt, where, key), n in sorted(self.removed_keys.items())},
            "v4_copies_that_differ_from_their_original": {f"{where}:{key}": n for (where, key), n in sorted(self.copy_differs.items())},
            "problems": self.problems, "outputs": self.outputs,
        }


def distil_record(raw: dict, report: Report) -> tuple[str, dict]:
    """One stored record to (envelope format, envelope). Removes only what the format does not define."""
    record = unwrap(raw)
    record.pop("_id", None)
    fmt = envelope_format(record)
    top_keys, rx_keys = FORMATS[fmt]
    envelope = {}
    for key, value in record.items():
        if key in top_keys:
            envelope[key] = value
        else:
            report.removed_keys[(fmt, "top", key)] += 1
    if fmt == "chirpstack_v4":
        info = record.get("deviceInfo") or {}
        for copy, original in (("devEUI", info.get("devEui")), ("deviceName", info.get("deviceName")),
                               ("applicationName", info.get("applicationName")),
                               ("deviceProfileName", info.get("deviceProfileName")),
                               ("deviceProfileID", info.get("deviceProfileId"))):
            if copy in record and record[copy] != original:
                report.copy_differs[("top", copy)] += 1
    receptions = []
    for rx in envelope.get("rxInfo") or []:
        if not isinstance(rx, dict):
            receptions.append(rx)
            continue
        kept = {}
        for key, value in rx.items():
            if key in rx_keys:
                kept[key] = value
            else:
                report.removed_keys[(fmt, "rxInfo", key)] += 1
        if fmt == "chirpstack_v4":
            for copy, original in (("gatewayID", "gatewayId"), ("uplinkID", "uplinkId"), ("loRaSNR", "snr")):
                if copy in rx and rx[copy] != rx.get(original):
                    report.copy_differs[("rxInfo", copy)] += 1
        receptions.append(kept)
    if "rxInfo" in envelope:
        envelope["rxInfo"] = receptions
    return fmt, envelope


def _check(fmt: str, envelope: dict, source: dict) -> str | None:
    """The intake adapter must read the distilled envelope as it reads a live one, with nothing lost."""
    line = json.dumps(envelope, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    delivery = parse(fmt, line)
    if delivery.parse_status != "ok" or len(delivery.messages) != 1:
        return f"adapter could not read it ({delivery.parse_status})"
    message = delivery.messages[0]
    want_payload = base64.b64decode(source.get("data") or "")
    got = message.get("payload_hex")
    if got is not None and bytes.fromhex(got) != want_payload:
        return "payload differs"
    if message.get("fport") != source.get("fPort"):
        return "fPort differs"
    if len(message.get("receptions") or []) != len(source.get("rxInfo") or []):
        return "reception count differs"
    return None


def distil_directory(source: pathlib.Path, output: pathlib.Path, *, pattern: str = "*.json") -> Report:
    report = Report()
    per_output: dict[tuple[str, str], list[tuple[str, dict]]] = collections.defaultdict(list)
    for path in sorted(source.glob(pattern)):
        try:
            records = json.loads(path.read_text("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            report.problems.append({"file": path.name, "problem": f"not readable JSON: {exc}"})
            continue
        if not isinstance(records, list):
            report.problems.append({"file": path.name, "problem": "not a JSON array of records"})
            continue
        report.files_read += 1
        for number, raw in enumerate(records):
            report.records_read += 1
            try:
                fmt, envelope = distil_record(raw, report)
            except DistillError as exc:
                report.problems.append({"file": path.name, "record": number, "problem": str(exc)})
                continue
            eui = device_eui(envelope, fmt)
            if not eui:
                report.problems.append({"file": path.name, "record": number, "problem": "no device EUI"})
                continue
            problem = _check(fmt, envelope, unwrap(raw))
            if problem:
                report.problems.append({"file": path.name, "record": number, "problem": problem})
                continue
            per_output[(eui, fmt)].append((earliest_time(envelope, fmt), envelope))
    output.mkdir(parents=True, exist_ok=True)
    for (eui, fmt), items in sorted(per_output.items()):
        items.sort(key=lambda item: item[0])
        name = f"{eui}.{fmt}.jsonl"
        with (output / name).open("w", encoding="utf-8", newline="\n") as handle:
            for _, envelope in items:
                handle.write(json.dumps(envelope, separators=(",", ":"), ensure_ascii=False) + "\n")
        report.records_written += len(items)
        report.by_format[fmt] += len(items)
        report.outputs[name] = {"records": len(items), "first": items[0][0], "last": items[-1][0]}
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("source", type=pathlib.Path, help="folder with the exported JSON files")
    ap.add_argument("output", type=pathlib.Path, help="folder for the .jsonl files and distill-report.json")
    ap.add_argument("--pattern", default="*.json", help="file name pattern in the source folder (default *.json)")
    args = ap.parse_args(argv)
    if args.output.resolve() == args.source.resolve():
        ap.error("the output folder must differ from the source folder")
    report = distil_directory(args.source, args.output, pattern=args.pattern)
    (args.output / "distill-report.json").write_text(json.dumps(report.as_dict(), indent=2) + "\n", encoding="utf-8")
    print(f"read {report.records_read} records from {report.files_read} files; wrote {report.records_written} "
          f"envelopes to {len(report.outputs)} files {dict(report.by_format)}; problems: {len(report.problems)}")
    return 0 if not report.problems and report.records_written == report.records_read else 1


if __name__ == "__main__":
    sys.exit(main())
