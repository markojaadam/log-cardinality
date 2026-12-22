"""Streaming analysis."""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator, Mapping, Sequence
from typing import Any, NoReturn

from ._counter import RELATIVE_STD_ERROR, DistinctCounter, digest
from ._paths import Steps, escape_key, parse_path, render_path
from ._report import CardinalityReport, FieldStats

MAX_DEPTH = 32
# Objects at longer paths are not traversed: every leaf path repeats its prefix, so an
# unbounded prefix would make memory quadratic in the line length.
MAX_PREFIX = 512


class LimitExceeded(ValueError):
    """A documented hard limit was exceeded."""


def _check_int(name: str, value: object, minimum: int) -> None:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an int")
    if value < minimum:
        raise ValueError(f"{name} must be at least {minimum}")


def _classify(value: object) -> tuple[str, bytes | None]:
    """Return the type name and, for non-null scalars, the type-tagged bytes."""
    if value is None:
        return "null", None
    if isinstance(value, bool):
        return "boolean", b"b1" if value else b"b0"
    if isinstance(value, int):
        return "integer", b"i" + int.__format__(value, "x").encode()
    if isinstance(value, float):
        number = float.__add__(value, 0.0)  # folds -0.0 into 0.0
        return "number", b"f" + float.__repr__(number).encode()
    if isinstance(value, str):
        return "string", b"s" + str.encode(value, "utf-8", "surrogatepass")
    if isinstance(value, Mapping):
        return "object", None
    if isinstance(value, (list, tuple)):
        return "array", None
    return "other", None


class _Field:
    def __init__(self, exact_limit: int) -> None:
        self.present = 0
        self.scalars = 0
        self.types: dict[str, int] = {}
        self.counter = DistinctCounter(exact_limit)

    def add(self, value: object) -> None:
        name, tagged = _classify(value)
        self.types[name] = self.types.get(name, 0) + 1
        if tagged is not None:
            self.scalars += 1
            self.counter.add(digest(tagged))


Leaf = tuple[str, object]


def _walk(
    node: Mapping[Any, Any],
    prefix: str,
    depth: int,
    ancestors: set[int],
    leaves: list[Leaf],
    objects: list[tuple[str, int, int]],
) -> bool:
    """Collect leaves and traversed objects (with their leaf ranges).

    Return False if a key is not a string.
    """
    ancestors.add(id(node))
    for key, value in node.items():
        if not isinstance(key, str):
            return False
        path = prefix + escape_key(key)
        if (
            isinstance(value, Mapping)
            and len(value)
            and depth < MAX_DEPTH
            and len(path) <= MAX_PREFIX
            and id(value) not in ancestors
        ):
            start = len(leaves)
            if not _walk(value, path + ".", depth + 1, ancestors, leaves, objects):
                return False
            objects.append((path, start, len(leaves)))
        else:
            leaves.append((path, value))
    ancestors.discard(id(node))
    return True


class _Discovery:
    """Track every leaf path, up to ``max_fields``."""

    def __init__(self, exact_limit: int, max_fields: int) -> None:
        self.exact_limit = exact_limit
        self.max_fields = max_fields
        self.fields: dict[str, _Field] = {}
        # Records in which a path was a traversed object. Only paths that are fields or
        # ancestors of fields get an entry, so this holds at most max_fields * depth keys.
        self.objects: dict[str, int] = {}
        self.dropped = DistinctCounter(exact_limit)

    def add(self, record: Mapping[Any, Any]) -> bool:
        leaves: list[Leaf] = []
        objects: list[tuple[str, int, int]] = []
        if not _walk(record, "", 1, set(), leaves, objects):
            return False
        tracked: list[int] = [0]  # prefix sums of "leaf i is tracked"
        for path, value in leaves:
            field = self.fields.get(path)
            if field is None and len(self.fields) < self.max_fields:
                field = self.fields[path] = _Field(self.exact_limit)
            if field is None:
                self.dropped.add(digest(path.encode()))
            else:
                field.present += 1
                field.add(value)
            tracked.append(tracked[-1] + (field is not None))
        for path, start, end in objects:
            if tracked[end] > tracked[start] or path in self.fields:
                self.objects[path] = self.objects.get(path, 0) + 1
        return True

    def results(self) -> Iterator[tuple[str, _Field]]:
        for path, field in self.fields.items():
            as_object = self.objects.get(path, 0)
            if as_object:
                field.present += as_object
                field.types["object"] = field.types.get("object", 0) + as_object
            yield path, field


def _resolve(value: object, steps: Steps) -> Iterator[object]:
    if not steps:
        yield value
        return
    step, rest = steps[0], steps[1:]
    if step is None:
        if isinstance(value, (list, tuple)):
            for item in value:
                yield from _resolve(item, rest)
    elif isinstance(value, Mapping) and step in value:
        yield from _resolve(value[step], rest)


class _Selection:
    """Track only the requested paths."""

    def __init__(self, paths: Mapping[str, Steps], exact_limit: int) -> None:
        self.paths = paths
        self.fields = {name: _Field(exact_limit) for name in paths}
        self.dropped = DistinctCounter(exact_limit)

    def add(self, record: Mapping[Any, Any]) -> bool:
        for name, steps in self.paths.items():
            field = self.fields[name]
            found = False
            for value in _resolve(record, steps):
                found = True
                field.add(value)
            field.present += found
        return True

    def results(self) -> Iterator[tuple[str, _Field]]:
        yield from self.fields.items()


class _Analysis:
    def __init__(
        self,
        fields: Sequence[str] | None,
        threshold: int,
        exact_limit: int,
        max_fields: int,
    ) -> None:
        _check_int("threshold", threshold, 0)
        _check_int("exact_limit", exact_limit, 1)
        _check_int("max_fields", max_fields, 1)
        if exact_limit < threshold:
            raise ValueError("exact_limit must be at least threshold")
        self.threshold = threshold
        self.records = 0
        self.invalid = 0
        self.tracker: _Discovery | _Selection
        if fields is None:
            self.tracker = _Discovery(exact_limit, max_fields)
            return
        if isinstance(fields, (str, bytes)):
            raise TypeError("fields must be a sequence of paths, not a single string")
        paths: dict[str, Steps] = {}
        for path in fields:
            if not isinstance(path, str):
                raise TypeError("every field path must be a str")
            steps = parse_path(path)
            paths[render_path(steps)] = steps
        if len(paths) > max_fields:
            raise LimitExceeded("more fields requested than max_fields")
        self.tracker = _Selection(paths, exact_limit)

    def add(self, record: object) -> None:
        if isinstance(record, Mapping) and self.tracker.add(record):
            self.records += 1
        else:
            self.invalid += 1

    def report(self) -> CardinalityReport:
        stats: dict[str, FieldStats] = {}
        for path, field in sorted(self.tracker.results()):
            approximate = field.counter.approximate
            # An estimate cannot exceed the number of values that were counted.
            distinct = min(field.counter.count(), field.scalars)
            stats[path] = FieldStats(
                present=field.present,
                missing=self.records - field.present,
                null=field.types.get("null", 0),
                types=dict(sorted(field.types.items())),
                distinct=distinct,
                approximate=approximate,
                relative_std_error=RELATIVE_STD_ERROR if approximate else 0.0,
                distinct_ratio=min(1.0, distinct / field.scalars) if field.scalars else None,
                high=distinct > self.threshold,
            )
        return CardinalityReport(
            records=self.records,
            invalid=self.invalid,
            threshold=self.threshold,
            dropped_fields=self.tracker.dropped.count(),
            dropped_fields_approximate=self.tracker.dropped.approximate,
            fields=stats,
        )


def analyze(
    records: Iterable[Any],
    fields: Sequence[str] | None = None,
    *,
    threshold: int = 1000,
    exact_limit: int = 10_000,
    max_fields: int = 200,
) -> CardinalityReport:
    """Profile the fields of an iterable of mappings. The iterable is consumed once."""
    analysis = _Analysis(fields, threshold, exact_limit, max_fields)
    if isinstance(records, (str, bytes, Mapping)):
        raise TypeError("records must be an iterable of records")
    for record in records:
        analysis.add(record)
    return analysis.report()


def _reject_constant(_: str) -> NoReturn:
    raise ValueError("non-standard JSON constant")


def analyze_jsonl(
    lines: Iterable[str | bytes],
    fields: Sequence[str] | None = None,
    *,
    max_line_bytes: int = 1_000_000,
    threshold: int = 1000,
    exact_limit: int = 10_000,
    max_fields: int = 200,
) -> CardinalityReport:
    """Profile JSON Lines input. Bad or oversized lines are counted in ``invalid``."""
    _check_int("max_line_bytes", max_line_bytes, 1)
    analysis = _Analysis(fields, threshold, exact_limit, max_fields)
    if isinstance(lines, (str, bytes)):
        raise TypeError("lines must be an iterable of lines")
    for number, line in enumerate(lines):
        if isinstance(line, str):
            raw = line.encode("utf-8", "surrogatepass")
        elif isinstance(line, (bytes, bytearray)):
            raw = bytes(line)
        else:
            raise TypeError("every line must be str or bytes")
        raw = raw.removesuffix(b"\n").removesuffix(b"\r")
        if len(raw) > max_line_bytes:
            analysis.invalid += 1
            continue
        if number == 0:
            raw = raw.removeprefix(b"\xef\xbb\xbf")
        if not raw.strip(b" \t\r\n"):
            continue
        try:
            record = json.loads(raw.decode("utf-8"), parse_constant=_reject_constant)
        except (ValueError, RecursionError):
            analysis.invalid += 1
            continue
        analysis.add(record)
    return analysis.report()
