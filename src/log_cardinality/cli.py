"""Command line interface."""

from __future__ import annotations

import argparse
import contextlib
import os
import sys
from collections.abc import Iterator, Sequence
from typing import IO

from ._analyze import analyze_jsonl

_MAX_LINE_BYTES = 1_000_000


def _lines(stream: IO[bytes]) -> Iterator[bytes]:
    """Read lines without ever buffering an oversized one in full."""
    limit = _MAX_LINE_BYTES + 2  # room for "\r\n"
    while line := stream.readline(limit):
        if len(line) == limit and not line.endswith(b"\n"):
            while (rest := stream.readline(limit)) and not rest.endswith(b"\n"):
                pass
        yield line


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="log-cardinality",
        description="Profile JSON Lines log fields for high-cardinality labels.",
        epilog="Exit status: 0 ok, 1 high field found with --fail-on-high, 2 error.",
    )
    parser.add_argument("file", metavar="FILE|-", help="JSON Lines file, or - for stdin")
    parser.add_argument(
        "--field", action="append", metavar="F", help="field path to profile (repeatable)"
    )
    parser.add_argument(
        "--threshold",
        type=int,
        default=1000,
        metavar="N",
        help="a field is high above N distinct values (default: 1000)",
    )
    parser.add_argument("--fail-on-high", action="store_true", help="exit 1 if a field is high")
    return parser


@contextlib.contextmanager
def _open(name: str) -> Iterator[IO[bytes]]:
    if name == "-":
        yield sys.stdin.buffer
    else:
        with open(name, "rb") as stream:
            yield stream


def _report_error(message: str) -> None:
    if sys.stderr is None:  # closed by the caller; print() would fall back to stdout
        return
    try:
        print(f"log-cardinality: error: {message}", file=sys.stderr, flush=True)
    except OSError:
        with contextlib.suppress(OSError):
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stderr.fileno())


def _run(args: argparse.Namespace) -> int:
    with _open(args.file) as stream:
        report = analyze_jsonl(
            _lines(stream),
            args.field,
            max_line_bytes=_MAX_LINE_BYTES,
            threshold=args.threshold,
            exact_limit=max(10_000, args.threshold),
        )
    try:
        sys.stdout.buffer.write(report.to_json().encode() + b"\n")
        sys.stdout.buffer.flush()
    except OSError:
        # A closed pipe (EPIPE, or EINVAL on Windows). Point stdout at devnull so that the
        # interpreter's final flush does not fail again and replace the exit status.
        with contextlib.suppress(OSError):
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        raise
    return int(args.fail_on_high and any(f.high for f in report.fields.values()))


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        return _run(args)
    except OSError as error:
        message = error.strerror or type(error).__name__
    except ValueError as error:
        message = str(error)
    except Exception as error:
        message = f"internal error ({type(error).__name__})"
    _report_error(message)
    return 2
