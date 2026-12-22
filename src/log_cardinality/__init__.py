"""Profile structured log fields for potential high-cardinality labels."""

from ._analyze import LimitExceeded, analyze, analyze_jsonl
from ._report import CardinalityReport, FieldStats

__all__ = [
    "CardinalityReport",
    "FieldStats",
    "LimitExceeded",
    "analyze",
    "analyze_jsonl",
]
