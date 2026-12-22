"""Report dataclasses."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class FieldStats:
    """Statistics for one field path. No input values are kept."""

    present: int
    missing: int
    null: int
    types: Mapping[str, int]
    distinct: int
    approximate: bool
    relative_std_error: float
    distinct_ratio: float | None
    high: bool


@dataclass(frozen=True)
class CardinalityReport:
    """Result of one analysis."""

    records: int
    invalid: int
    threshold: int
    dropped_fields: int
    dropped_fields_approximate: bool
    fields: Mapping[str, FieldStats]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "tool": "log-cardinality",
            "records": self.records,
            "invalid": self.invalid,
            "threshold": self.threshold,
            "dropped_fields": self.dropped_fields,
            "dropped_fields_approximate": self.dropped_fields_approximate,
            "fields": {
                path: {
                    "present": stats.present,
                    "missing": stats.missing,
                    "null": stats.null,
                    "types": dict(stats.types),
                    "distinct": stats.distinct,
                    "approximate": stats.approximate,
                    "relative_std_error": stats.relative_std_error,
                    "distinct_ratio": stats.distinct_ratio,
                    "high": stats.high,
                }
                for path, stats in self.fields.items()
            },
        }

    def to_json(self) -> str:
        return json.dumps(
            self.to_dict(), sort_keys=True, ensure_ascii=False, indent=2, allow_nan=False
        )
