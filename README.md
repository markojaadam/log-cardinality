# log-cardinality

Profile structured log fields for potential high-cardinality labels.

Before you promote a log field to a metric or index label, find the fields whose values are
unbounded (request ids, user ids, raw URLs). `log-cardinality` reads records once, in bounded
memory per field, and reports how many distinct values each field has. It never puts field
values into the report.

## Install

    pip install log-cardinality

Python 3.11 or newer, no runtime dependencies.

## Quickstart

```python
from log_cardinality import analyze

levels = ["info", "warn", "error"]
records = ({"request_id": f"req-{i:06d}", "level": levels[i % 3]} for i in range(50_000))
report = analyze(records, threshold=1000)

for path, field in report.fields.items():
    print(path, field.high, field.approximate)
print(report.fields["level"].distinct)
print(abs(report.fields["request_id"].distinct - 50_000) <= 1500)
```

It prints:

```text
level False False
request_id True True
3
True
```

`analyze_jsonl(lines)` does the same for JSON Lines (`str` or `bytes` lines).

### Command line

    log-cardinality app.jsonl
    log-cardinality - --field user.id --field "items[].sku" --threshold 500 --fail-on-high < app.jsonl

The JSON report is written to standard output. Exit status: `0` success; `1` only with
`--fail-on-high` when some field is high; `2` usage, input or internal error, including a broken
output pipe. Invalid lines do not change the exit status; check `invalid` in the report.
The CLI raises the exact limit to `--threshold` when the threshold is above 10,000.

## API

    analyze(records, fields=None, *, threshold=1000, exact_limit=10_000, max_fields=200)
    analyze_jsonl(lines, fields=None, *, max_line_bytes=1_000_000, threshold=1000,
                  exact_limit=10_000, max_fields=200)

Both return a `CardinalityReport` with `to_dict()` and `to_json()`. `exact_limit` must be at
least `threshold`. Asking for more than `max_fields` paths in `fields` raises `LimitExceeded`
(a `ValueError`).

## Field paths

- Without `fields`, every leaf path is profiled. Objects are traversed down to 32 path segments
  (an object deeper than that, or whose own path is longer than 512 characters, is not
  traversed and is reported as a value of type `object`); an array is one value of
  type `array`; an empty object is a value of type `object`.
- A path that is an object in some records and a scalar in others is one field; the object
  occurrences count as present, with type `object`.
- Keys are joined with `.`. A literal `.`, `[`, `]` or `\` in a key is escaped with `\`.
An empty key appears as an empty segment, which cannot be requested through `fields`.
- In `fields`, `[]` after a segment means "each element of that array": `items[].sku`.
Such a field can have several values per record. An invalid path raises `ValueError`.
- A lone surrogate in a key is written as `\udxxx`; such a path cannot be requested.

## Report reference

| Key | Meaning |
| --- | --- |
| `schema_version`, `tool` | `1`, `"log-cardinality"` |
| `records` | Valid records (mappings) |
| `invalid` | Non-mapping records, malformed or oversized lines, and (without `fields`) records with a non-string key |
| `threshold` | The threshold used |
| `dropped_fields` | Distinct paths ignored because `max_fields` paths were already tracked |
| `dropped_fields_approximate` | `true` if `dropped_fields` is an estimate (more than `exact_limit`) |
| `fields` | Statistics by path |

Per field:

| Key | Meaning |
| --- | --- |
| `present` | Records in which the path exists (at least one value) |
| `missing` | `records - present`, also for fields first seen late |
| `null` | Number of null values |
| `types` | Number of values by type: `null`, `boolean`, `integer`, `number`, `string`, `object`, `array`, `other` |
| `distinct` | Distinct non-null scalar values; `1`, `1.0`, `true` and `"1"` differ, `0.0` and `-0.0` do not |
| `approximate` | `true` once more than `exact_limit` distinct values were seen |
| `relative_std_error` | `0.0081` when approximate, otherwise `0.0` |
| `distinct_ratio` | `min(1, distinct / number of non-null scalar values)`; `null` if there are none |
| `high` | `distinct > threshold` |

Arrays, objects and `other` values are counted in `types` only. `other` covers Python values that
are not JSON types (for example `bytes`, `UUID`, `datetime`): they never make a field high, so
convert them to strings first if they matter.

## Input handling

Lines longer than `max_line_bytes` (bytes, excluding the line ending), invalid UTF-8, invalid
JSON (including `NaN` and `Infinity`), too deeply nested JSON and non-object lines are counted in
`invalid`. So are lines with an integer longer than Python's conversion limit (4,300 digits by
default). A number too large for a float, such as `1e400`, is read as infinity, so all such
numbers of one sign count as one value. Blank lines are skipped. A UTF-8 byte order mark on the first line is ignored. When an
object repeats a key, the last value wins.

## Accuracy

Up to `exact_limit` distinct values per field, counts come from stored 64-bit BLAKE2b digests
(exact unless two values collide). Beyond that the field switches to HyperLogLog (precision 14)
with Ertl's improved raw estimator ([arXiv:1702.01284](https://arxiv.org/abs/1702.01284)), which
needs no range switching or empirical bias tables. An estimate is never reported at or below
`exact_limit`, so `high` is certain for approximate fields, and never above the number of non-null
scalar values seen.

`relative_std_error` (0.0081) is the nominal HyperLogLog standard error, not a bound. In
simulations with random 64-bit values, at sizes from 10,000 to 100,000 distinct values, the
root-mean-square relative error was about 0.5% to 0.8%, and single estimates were off by more
than 2%.

## Complexity and limits

- Time is linear in the size of the input. The input is consumed once.
- Each field holds at most `exact_limit` digests, then a fixed 16 KiB of registers. Worst-case
  memory is O(`max_fields` × `exact_limit`). With the defaults and 200 fields of 10,000 distinct
  values each, `tracemalloc` measured a peak on the order of 170 MiB (CPython, Linux).
- Field names are kept in memory and in the report, and are not counted in the figure above.
  Each can be nearly as long as a line, so they add up to O(`max_fields` × `max_line_bytes`).
  Without `fields`, the paths of one record are also held while it is processed; the 512
  character limit on traversed paths keeps this proportional to the size of the record.
  If your keys contain data (for example
  `{"users": {"alice@example.com": 1}}`), the report will contain it.

## Limitations

- No backend integration: it reads records you give it and does not query or configure any
  observability system.
- No universal risk threshold: the default `threshold=1000` is a starting point, not a
  recommendation for your system.
- Results describe the sample you provide, not future values.

## Alternatives

- The cardinality explorers of observability backends, for data already ingested there.
- `jlkit stats`, which gives per-field statistics.
- kelora, a Rust log tool with field discovery.

This package is a bounded-memory library and CLI focused on the label decision, with a stated
approximation error.
