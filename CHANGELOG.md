# Changelog

This project follows [Semantic Versioning](https://semver.org). Before 1.0, minor releases may break the API.

## 0.1.2 - 2026-12-24

- Package metadata: added links to the repository, issues and changelog. No code changes.

## 0.1.1 - 2026-12-22

- Fix memory and time growing quadratically with line length when an object with a long path
  had many keys; a single line under 1 MB could exhaust memory. Objects whose path is longer
  than 512 characters are no longer traversed.
- CLI: an unwritable standard error no longer turns an error into exit status 1 (the
  "high field found" status) or writes the message to standard output.
- README: document how very large numbers are read and correct the stated estimator error.

## 0.1.0 - 2026-12-22

- Initial release: `analyze` and `analyze_jsonl` for bounded-memory field cardinality
  profiling (exact up to a limit, then HyperLogLog), and the `log-cardinality` command.
