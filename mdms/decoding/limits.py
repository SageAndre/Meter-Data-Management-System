"""Engine-wide execution limits (spec §4.3). A definition may only tighten them."""

from __future__ import annotations

from dataclasses import dataclass

MAX_PAYLOAD_BYTES = 512
MAX_FRAMES = 128
MAX_FIELDS_PER_FRAME = 256
MAX_ARRAY_COUNT = 256
MAX_REPEAT_RECORDS = 64
MAX_NESTING = 2
MAX_CONDITION_DEPTH = 3
MAX_VALUES = 4096
MAX_OPERATIONS = 10_000


class LimitExceeded(Exception):
    def __init__(self, limit: str):
        super().__init__(limit)
        self.limit = limit


@dataclass
class Budget:
    max_values: int = MAX_VALUES
    max_operations: int = MAX_OPERATIONS
    max_repeat: int = MAX_REPEAT_RECORDS
    operations: int = 0
    produced: int = 0

    @classmethod
    def for_definition(cls, document: dict) -> "Budget":
        own = document.get("limits", {})
        return cls(
            max_values=min(MAX_VALUES, own.get("max_values", MAX_VALUES)),
            max_repeat=min(MAX_REPEAT_RECORDS, own.get("max_repeat_records", MAX_REPEAT_RECORDS)),
        )

    def op(self, n: int = 1) -> None:
        self.operations += n
        if self.operations > self.max_operations:
            raise LimitExceeded("max_operations")

    def values(self, n: int) -> None:
        self.produced += n
        if self.produced > self.max_values:
            raise LimitExceeded("max_values")


def max_payload(document: dict) -> int:
    return min(MAX_PAYLOAD_BYTES, document.get("limits", {}).get("max_payload_bytes", MAX_PAYLOAD_BYTES))
