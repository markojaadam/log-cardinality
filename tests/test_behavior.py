import copy
import json
import os
import re
import subprocess
import sys
import tracemalloc
from collections.abc import Iterator
from enum import IntEnum
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest

from log_cardinality import LimitExceeded, analyze, analyze_jsonl


def test_report_shape_holds_no_values() -> None:
    report = analyze([{"user": "secret-value", "n": 5}, {}])
    data = report.to_dict()
    assert list(data)[:2] == ["schema_version", "tool"]
    assert data["tool"] == "log-cardinality"
    assert "secret-value" not in report.to_json()
    assert data["fields"]["user"]["missing"] == 1


def test_determinism_and_inputs_untouched() -> None:
    records = [{"a": {"b": [1, {"c": 2}]}, "d": None}]
    before = copy.deepcopy(records)
    assert analyze(records).to_json() == analyze(records).to_json()
    assert records == before


def test_nested_paths_arrays_and_escaping() -> None:
    record = {"a": {"b.c": 1, "d[]": 2, "e\\": 3, "f": [1]}, "g": {}}
    report = analyze([record])
    assert sorted(report.fields) == ["a.b\\.c", "a.d\\[\\]", "a.e\\\\", "a.f", "g"]
    assert report.fields["a.f"].types == {"array": 1}
    assert report.fields["a.f"].distinct == 0
    assert report.fields["a.f"].distinct_ratio is None
    assert report.fields["g"].types == {"object": 1}
    # Every discovered path selects the same field again.
    assert analyze([record], list(report.fields)).to_dict() == report.to_dict()


@pytest.mark.parametrize("values", [[1, {"b": 2}], [{"b": 2}, 1], [{}, {"b": 2}], [{"b": 2}, {}]])
def test_path_that_is_sometimes_an_object_is_not_missing(values: list[Any]) -> None:
    stats = analyze([{"a": v} for v in values]).fields["a"]
    assert (stats.present, stats.missing) == (2, 0)
    assert stats.types["object"] >= 1


def test_object_presence_is_counted_when_children_are_dropped() -> None:
    report = analyze([{"a": 1}, {"a": {"b": 2}}], max_fields=1)
    assert report.fields["a"].present == 2
    assert report.dropped_fields == 1


def test_depth_limit_and_cycles() -> None:
    deep: dict[str, Any] = {"k": 1}
    for _ in range(40):
        deep = {"k": deep}
    (path, stats), *rest = analyze([deep]).fields.items()
    assert not rest
    assert path.count("k") == 32
    assert stats.types == {"object": 1}
    loop: dict[str, Any] = {}
    loop["x"] = loop
    loop["y"] = loop
    assert sorted(analyze([loop]).fields) == ["x", "y"]


def test_array_element_paths() -> None:
    records = [
        {"items": [{"sku": "a"}, {"sku": "b"}, {"sku": None}]},
        {"items": []},
        {"items": "not-a-list"},
    ]
    stats = analyze(records, ["items[].sku"]).fields["items[].sku"]
    assert (stats.present, stats.missing, stats.null, stats.distinct) == (1, 2, 1, 2)
    nested = analyze([{"m": [[1, 2], [2]]}], ["m[][]"]).fields["m[][]"]
    assert nested.distinct == 2
    assert nested.distinct_ratio == pytest.approx(2 / 3)


@pytest.mark.parametrize(
    "path", ["", ".", "a.", ".a", "a..b", "[]", "a[", "a]", "a[0]", "a[]b", "a\\", "a\\n", "a[]."]
)
def test_bad_paths_are_rejected_before_processing(path: str) -> None:
    def explode() -> Iterator[dict[str, int]]:
        raise AssertionError("consumed")
        yield {}

    with pytest.raises(ValueError):
        analyze(explode(), [path])


@pytest.mark.parametrize(
    ("kwargs", "error"),
    [
        ({"threshold": -1}, ValueError),
        ({"threshold": 11, "exact_limit": 10}, ValueError),
        ({"exact_limit": 0, "threshold": 0}, ValueError),
        ({"max_fields": 0}, ValueError),
        ({"threshold": True}, TypeError),
        ({"max_fields": 1.5}, TypeError),
        ({"fields": "a"}, TypeError),
        ({"fields": [1]}, TypeError),
        ({"fields": ["a", "b"], "max_fields": 1}, LimitExceeded),
    ],
)
def test_bad_arguments(kwargs: dict[str, Any], error: type[Exception]) -> None:
    with pytest.raises(error):
        analyze([], **kwargs)
    with pytest.raises(error):
        analyze_jsonl([], **kwargs)


def test_bad_containers() -> None:
    with pytest.raises(TypeError):
        analyze({"a": 1})
    with pytest.raises(TypeError):
        analyze_jsonl('{"a": 1}')
    with pytest.raises(TypeError):
        analyze_jsonl([1])  # type: ignore[list-item]
    with pytest.raises(ValueError):
        analyze_jsonl([], max_line_bytes=0)


def test_duplicate_fields_collapse() -> None:
    assert list(analyze([{"a": 1}], ["a", "a"]).fields) == ["a"]


def test_non_records_and_non_string_keys_are_invalid() -> None:
    report = analyze([1, None, [], {1: 2}, {"a": {"b": 1, 2: 3}}, {"ok": 1}])
    assert (report.records, report.invalid) == (1, 5)
    assert list(report.fields) == ["ok"]


def test_scalar_edge_values() -> None:
    class Color(IntEnum):
        RED = 1

    values: list[Any] = [Color.RED, 1, 0.0, -0.0, float("nan"), float("nan"), 10**5000, b"x"]
    stats = analyze({"a": v} for v in values).fields["a"]
    assert stats.distinct == 4
    assert stats.types["other"] == 1
    uuids = analyze([{"id": UUID(int=1)}]).fields["id"]
    assert (uuids.distinct, uuids.types) == (0, {"other": 1})


def test_lone_surrogates_give_encodable_output() -> None:
    report = analyze_jsonl([b'{"\\ud800": "\\udfff"}'])
    assert list(report.fields) == ["\\ud800"]
    report.to_json().encode("utf-8")


def test_bom() -> None:
    assert analyze_jsonl([b'\xef\xbb\xbf{"a": 1}']).records == 1


def test_many_dropped_fields_are_estimated_and_flagged() -> None:
    records = ({f"k{i}": 1} for i in range(3000))
    report = analyze(records, threshold=100, exact_limit=1000, max_fields=10)
    assert report.dropped_fields_approximate
    assert abs(report.dropped_fields - 2990) <= 0.03 * 2990


def test_input_errors_propagate() -> None:
    def broken() -> Iterator[Any]:
        yield {"a": 1}
        raise RuntimeError("source failed")

    with pytest.raises(RuntimeError):
        analyze(broken())

    def broken_lines() -> Iterator[str]:
        yield '{"a": 1}'
        raise RuntimeError("source failed")

    with pytest.raises(RuntimeError):
        analyze_jsonl(broken_lines())


def test_readme_quickstart(capsys: pytest.CaptureFixture[str]) -> None:
    readme = (Path(__file__).parents[1] / "README.md").read_text(encoding="utf-8")
    block = re.search(r"```python\n(.*?)```", readme, re.S)
    assert block
    exec(compile(block.group(1), "README", "exec"), {})
    expected = re.search(r"```text\n(.*?)```", readme, re.S)
    assert expected
    assert capsys.readouterr().out == expected.group(1)


def test_json_round_trip() -> None:
    report = analyze([{"a": 1}])
    assert json.loads(report.to_json()) == report.to_dict()


def test_long_prefix_does_not_multiply_memory() -> None:
    record = {"a" * 200_000: {str(i): 1 for i in range(5_000)}}
    tracemalloc.start()
    try:
        report = analyze([record])
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < 20_000_000
    assert [stats.types for stats in report.fields.values()] == [{"object": 1}]


def test_prefix_limit_boundary() -> None:
    assert list(analyze([{"a" * 512: {"b": 1}}]).fields) == ["a" * 512 + ".b"]
    assert list(analyze([{"a" * 513: {"b": 1}}]).fields) == ["a" * 513]


@pytest.mark.parametrize("unbuffered", ["", "1"])
def test_broken_stderr_is_not_a_finding(unbuffered: str) -> None:
    read_end, write_end = os.pipe()
    os.close(read_end)
    try:
        result = subprocess.run(
            [sys.executable, "-m", "log_cardinality", "does-not-exist"],
            stdout=subprocess.PIPE,
            stderr=write_end,
            env={**os.environ, "PYTHONUNBUFFERED": unbuffered},
            check=False,
        )
    finally:
        os.close(write_end)
    assert (result.returncode, result.stdout) == (2, b"")
