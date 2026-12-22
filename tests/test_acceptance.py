import json
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from log_cardinality import analyze, analyze_jsonl


def example_records() -> Iterator[dict[str, Any]]:
    levels = ["info", "warn", "error"]
    for i in range(50_000):
        yield {"request_id": f"req-{i:06d}", "level": levels[i % 3]}


def cli(
    *args: str, stdin: bytes = b"", env: dict[str, str] | None = None
) -> "subprocess.CompletedProcess[bytes]":
    return subprocess.run(
        [sys.executable, "-m", "log_cardinality", *args],
        input=stdin,
        capture_output=True,
        env={**os.environ, **(env or {})},
        check=False,
    )


def test_ac01_example() -> None:
    report = analyze(example_records())
    assert report.records == 50_000
    level = report.fields["level"]
    assert (level.distinct, level.approximate, level.high) == (3, False, False)
    request_id = report.fields["request_id"]
    assert abs(request_id.distinct - 50_000) <= 0.03 * 50_000
    assert request_id.approximate
    assert request_id.high
    assert request_id.relative_std_error == 0.0081


def test_ac02_exact_boundary() -> None:
    at = analyze(({"a": i} for i in range(500)), threshold=500, exact_limit=500).fields["a"]
    assert (at.distinct, at.approximate, at.high, at.relative_std_error) == (500, False, False, 0.0)
    over = analyze(({"a": i} for i in range(501)), threshold=500, exact_limit=500).fields["a"]
    assert over.approximate
    assert over.high
    assert over.distinct == 501
    # Repeats of stored values do not trigger the switch.
    again = analyze(({"a": i % 500} for i in range(5000)), threshold=500, exact_limit=500)
    assert not again.fields["a"].approximate


@pytest.mark.parametrize("threshold", [1000, 10_000, 30_000])
def test_ac02_high_is_right_just_above_the_exact_limit(threshold: int) -> None:
    records = ({"a": f"v{i}"} for i in range(threshold + 1))
    stats = analyze(records, threshold=threshold, exact_limit=threshold).fields["a"]
    assert stats.high
    assert stats.distinct > threshold


@pytest.mark.parametrize("count", [100, 10_000, 100_000])
def test_ac03_hll_error(count: int) -> None:
    # Every value twice: the cap at the number of values must not hide an overestimate.
    records = ({"a": f"item-{i % count}"} for i in range(2 * count))
    stats = analyze(records, threshold=1, exact_limit=1).fields["a"]
    assert stats.approximate
    assert abs(stats.distinct - count) <= 0.03 * count


def test_ac03_hll_is_unbiased_between_41k_and_50k() -> None:
    # Raw HyperLogLog with linear counting overestimates by about 2% around 41,000.
    for count in (41_000, 45_000, 50_000):
        # Every value twice, so that the cap at the number of values hides nothing.
        records = (
            {f"f{salt}": f"{salt}:{i % count}" for salt in range(8)} for i in range(2 * count)
        )
        report = analyze(records, threshold=1, exact_limit=1)
        errors = [(stats.distinct - count) / count for stats in report.fields.values()]
        assert len(errors) == 8
        assert max(map(abs, errors)) <= 0.03
        assert abs(sum(errors) / len(errors)) <= 0.0075


def test_ac04_bad_lines() -> None:
    lines: list[bytes | str] = [
        b'{"a": 1}\n',
        b"{not json\n",
        b"[1, 2]\n",
        b"3\n",
        b"null\n",
        b'{"a": "\xff\xfe"}\n',
        b'{"a": NaN}\n',
        b'{"a": "' + b"x" * 200 + b'"}\n',
        b"[" * 90 + b"\n",
        '{"a": 2}\r\n',
        b"\n",
        "   ",
    ]
    report = analyze_jsonl(lines, max_line_bytes=100)
    assert (report.records, report.invalid) == (2, 8)
    assert report.fields["a"].distinct == 2


def test_ac04_line_length_is_in_bytes_without_newline() -> None:
    line = '{"a":"éé"}'
    size = len(line.encode())
    assert analyze_jsonl([line + "\r\n"], max_line_bytes=size).records == 1
    assert analyze_jsonl([line], max_line_bytes=size - 1).invalid == 1


def test_ac04_deep_nesting_is_invalid_not_a_crash() -> None:
    assert analyze_jsonl([b"[" * 500_000]).invalid == 1


def test_ac05_late_null_mixed_and_dropped() -> None:
    report = analyze(
        [
            {"a": 1},
            {"a": 1.0, "b": None},
            {"a": True, "b": "x", "c": 1},
            {"a": "1", "c": 2, "d": 3},
            {"a": None, "c": 2, "d": 4},
        ],
        max_fields=2,
    )
    a, b = report.fields["a"], report.fields["b"]
    assert sorted(report.fields) == ["a", "b"]
    assert report.dropped_fields == 2
    assert not report.dropped_fields_approximate
    assert a.distinct == 4  # 1, 1.0, True and "1" are different
    assert a.types == {"boolean": 1, "integer": 1, "null": 1, "number": 1, "string": 1}
    assert (a.present, a.missing, a.null, a.distinct_ratio) == (5, 0, 1, 1.0)
    assert (b.present, b.missing, b.null, b.distinct) == (2, 3, 1, 1)


@pytest.mark.parametrize(
    ("args", "stdin", "code"),
    [
        (["-"], b"", 0),
        (["-"], b'{"a": 1}\nbroken\n', 0),
        (["-", "--fail-on-high", "--threshold", "1"], b'{"a": 1}\n{"a": 2}\n', 1),
        (["-", "--fail-on-high", "--threshold", "2"], b'{"a": 1}\n{"a": 2}\n', 0),
        (["-", "--threshold", "1"], b'{"a": 1}\n{"a": 2}\n', 0),
        (["-", "--threshold", "20000"], b"", 0),
        (["-", "--threshold", "-1"], b"", 2),
        (["-", "--threshold", "x"], b"", 2),
        (["-", "--field", "a..b"], b"", 2),
        (["does-not-exist.jsonl"], b"", 2),
        ([], b"", 2),
    ],
)
def test_ac06_exit_codes(args: list[str], stdin: bytes, code: int) -> None:
    result = cli(*args, stdin=stdin)
    assert result.returncode == code, result.stderr
    assert b"Traceback" not in result.stderr


def test_ac06_empty_input_and_file(tmp_path: Path) -> None:
    empty = json.loads(cli("-").stdout)
    assert (empty["records"], empty["invalid"], empty["fields"]) == (0, 0, {})
    path = tmp_path / "log.jsonl"
    path.write_bytes(b'{"a": {"b": "x"}, "c": 1}\n')
    out = json.loads(cli(str(path), "--field", "a.b").stdout)
    assert list(out["fields"]) == ["a.b"]


def test_ac06_cli_huge_line_is_one_invalid_line() -> None:
    stdin = b'{"a": "' + b"x" * 3_000_000 + b'"}\n{"a": 1}\n' + b" " * 1_000_002
    out = json.loads(cli("-", stdin=stdin).stdout)
    assert (out["records"], out["invalid"]) == (1, 2)


def test_ac06_broken_pipe_is_not_a_finding() -> None:
    read_end, write_end = os.pipe()
    os.close(read_end)
    try:
        result = subprocess.run(
            [sys.executable, "-m", "log_cardinality", "-", "--fail-on-high", "--threshold", "0"],
            input=b'{"a": 1}\n',
            stdout=write_end,
            stderr=subprocess.PIPE,
            check=False,
        )
    finally:
        os.close(write_end)
    assert result.returncode == 2


def test_ac06_determinism_across_hash_seeds() -> None:
    stdin = "".join(
        json.dumps({f"k{i % 7}": f"v{i}", "n": {"é": i % 5}, "z": i}) + "\n" for i in range(12_000)
    ).encode()
    outputs = {cli("-", stdin=stdin, env={"PYTHONHASHSEED": seed}).stdout for seed in "012"}
    assert len(outputs) == 1
    assert b'"approximate": true' in next(iter(outputs))
