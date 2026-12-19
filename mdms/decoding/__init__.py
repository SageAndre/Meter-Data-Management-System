"""Generic, data-driven payload decoding (decoding definition format v1.0, D-26, D-28, D-45).

The engine knows no manufacturer, model or fPort: everything meter-specific is in decoder
version documents entered through the administration area.
"""

from .engine import ENGINE_VERSION, content_sha256, decode, decoded_values, selection_outcome
from .selection import Assignment, choose_assignment
from .timestamps import ClockPolicy, normalize
from .validation import Catalog, Issue, errors, validate_definition
from .vectors import run_suite, run_vector

__all__ = [
    "ENGINE_VERSION", "Assignment", "Catalog", "ClockPolicy", "Issue", "choose_assignment",
    "content_sha256", "decode", "decoded_values", "errors", "normalize", "run_suite",
    "run_vector", "selection_outcome", "validate_definition",
]
