"""Deterministic decoder selection (spec §6).

Stage A chooses the decoder version from assignments. Stage B runs the chosen version's
identification fields. Stage C matches a frame. Ties are never broken arbitrarily: they are
reported as ambiguous with every candidate recorded.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from typing import Any, Iterable

from .fields import Extractor, FrameRejected
from .limits import Budget

CRITERIA = (
    "meter_model",
    "payload_protocol",
    "communication_model",
    "protocol_version",
    "selector",
    "firmware",
)

# ---------------------------------------------------------------- Stage A


@dataclass(frozen=True)
class Assignment:
    """One decoder assignment as held in catalog.decoder_assignment.

    A criterion of None means '*'. scope is 'platform' or 'tenant'. valid_to is exclusive.
    """

    id: str
    decoder_version_id: str
    scope: str = "platform"
    organization_id: str | None = None
    meter_id: str | None = None
    criteria: dict[str, Any] = field(default_factory=dict)
    valid_from: dt.datetime | None = None
    valid_to: dt.datetime | None = None

    @property
    def specificity(self) -> int:
        return sum(1 for c in CRITERIA if self.criteria.get(c) is not None)

    def rank(self) -> tuple[int, int, int]:
        return (1 if self.scope == "tenant" else 0, 1 if self.meter_id else 0, self.specificity)


@dataclass
class StageAResult:
    outcome: str  # selected | ambiguous_decoder | no_decoder | pending_resolution
    assignment: Assignment | None = None
    candidates: list[str] = field(default_factory=list)

    @property
    def basis(self) -> str | None:
        if self.assignment is None:
            return None
        a = self.assignment
        return (
            f"assignment {a.id} ({a.scope}{', meter-specific' if a.meter_id else ''}, "
            f"specificity {a.specificity})"
        )


def choose_assignment(
    assignments: Iterable[Assignment],
    inputs: dict[str, Any],
    *,
    event_time: dt.datetime,
    organization_id: str | None,
    meter_id: str | None,
) -> StageAResult:
    """Stage A. inputs maps each criterion to its known value, or None when unknown."""
    matched: list[Assignment] = []
    needs_unknown = False
    for a in assignments:
        if a.valid_from is not None and event_time < a.valid_from:
            continue
        if a.valid_to is not None and event_time >= a.valid_to:
            continue
        if a.scope == "tenant" and a.organization_id != organization_id:
            continue
        if a.meter_id is not None and a.meter_id != meter_id:
            continue
        ok = True
        for c in CRITERIA:
            wanted = a.criteria.get(c)
            if wanted is None:
                continue
            have = inputs.get(c)
            if have is None:
                needs_unknown = True
                ok = False
                break
            if str(have) != str(wanted):
                ok = False
                break
        if ok:
            matched.append(a)
    if not matched:
        return StageAResult("pending_resolution" if needs_unknown else "no_decoder")
    best = max(a.rank() for a in matched)
    top = [a for a in matched if a.rank() == best]
    if len(top) > 1:
        return StageAResult("ambiguous_decoder", candidates=sorted(a.id for a in top))
    return StageAResult("selected", assignment=top[0])


# ---------------------------------------------------------------- Stages B and C


@dataclass
class FrameSelection:
    outcome: str  # selected | no_frame | ambiguous_frame
    frame: dict | None = None
    discriminators: dict[str, Any] = field(default_factory=dict)
    candidates: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _fports(match: dict) -> list[int]:
    value = match["fport"]
    return value if isinstance(value, list) else [value]


def length_ok(rule: dict, length: int) -> bool:
    if "exact" in rule and length != rule["exact"]:
        return False
    if "min" in rule and length < rule["min"]:
        return False
    if "max" in rule and length > rule["max"]:
        return False
    return True


def frame_specificity(frame: dict) -> int:
    match = frame["match"]
    return 1 + len(match.get("discriminators", {})) + len(match.get("length", {}))


def identify(document: dict, fport: int, payload: bytes, budget: Budget) -> tuple[str, dict, list[str]]:
    """Stage B. Returns (status, discriminators, warnings); status is ok or no_frame."""
    extractor = Extractor(payload, budget)
    discriminators: dict[str, Any] = {}
    warnings: list[str] = []
    for entry in document.get("identification", []):
        if fport not in entry["applies_to"].get("fport", []):
            continue
        scope: dict = {}
        for spec in entry["fields"]:
            try:
                result = extractor.extract(spec, scope)
            except FrameRejected:
                return "no_frame", discriminators, [f"identification_rejected:{entry['id']}.{spec['name']}"]
            scope[result.name] = result
            if spec["type"] == "expect":
                if result.presence == "present" and not result.value:
                    warnings.append(f"identification_expect_failed:{entry['id']}.{spec['name']}")
                continue
            if result.presence == "present":
                discriminators[spec["name"]] = result.compare
    return "ok", discriminators, warnings


def match_frame(document: dict, fport: int, payload: bytes, budget: Budget) -> FrameSelection:
    status, discriminators, warnings = identify(document, fport, payload, budget)
    if status != "ok":
        return FrameSelection("no_frame", discriminators=discriminators, warnings=warnings)
    candidates = []
    for frame in document["frames"]:
        match = frame["match"]
        if fport not in _fports(match):
            continue
        wanted = match.get("discriminators", {})
        if any(k not in discriminators or str(discriminators[k]) != str(v) for k, v in wanted.items()):
            continue
        if not length_ok(match.get("length", {}), len(payload)):
            continue
        candidates.append(frame)
    if not candidates:
        return FrameSelection("no_frame", discriminators=discriminators, warnings=warnings)
    best = max(frame_specificity(f) for f in candidates)
    top = [f for f in candidates if frame_specificity(f) == best]
    if len(top) > 1:
        return FrameSelection(
            "ambiguous_frame", discriminators=discriminators,
            candidates=[f["id"] for f in top], warnings=warnings,
        )
    return FrameSelection("selected", frame=top[0], discriminators=discriminators, warnings=warnings)
