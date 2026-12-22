"""Field-path syntax: dot-separated keys, ``[]`` for array elements, ``\\`` escapes."""

from __future__ import annotations

import re

# A step is an object key, or None for "each element of the array".
Steps = tuple[str | None, ...]

_SPECIAL = frozenset(".[]\\")
_SURROGATE = re.compile("[\ud800-\udfff]")


def escape_key(key: str) -> str:
    """Render one object key as a path segment."""
    escaped = "".join("\\" + c if c in _SPECIAL else c for c in key)
    # Lone surrogates cannot be written as UTF-8, so spell them out.
    return _SURROGATE.sub(lambda m: f"\\u{ord(m.group()):04x}", escaped)


def parse_path(path: str) -> Steps:
    """Parse a field path; raise ValueError on bad syntax (the path is not echoed)."""
    steps: list[str | None] = []
    key: list[str] = []
    i = 0
    after_array = False
    while i < len(path):
        char = path[i]
        if char == ".":
            if not after_array:
                if not key:
                    raise ValueError("field path has an empty segment")
                steps.append("".join(key))
                key = []
            after_array = False
            i += 1
            if i == len(path):
                raise ValueError("field path has an empty segment")
        elif char == "[":
            if path[i : i + 2] != "[]":
                raise ValueError("'[' in a field path must be written '[]' or escaped")
            if not after_array:
                if not key:
                    raise ValueError("field path has an empty segment")
                steps.append("".join(key))
                key = []
            steps.append(None)
            after_array = True
            i += 2
        elif char == "]":
            raise ValueError("unescaped ']' in a field path")
        elif after_array:
            raise ValueError("'[]' must be followed by '.', '[]' or the end of the path")
        elif char == "\\":
            if i + 1 == len(path) or path[i + 1] not in _SPECIAL:
                raise ValueError("invalid escape in a field path")
            key.append(path[i + 1])
            i += 2
        else:
            key.append(char)
            i += 1
    if not after_array:
        if not key:
            raise ValueError("field path is empty")
        steps.append("".join(key))
    return tuple(steps)


def render_path(steps: Steps) -> str:
    """Canonical text of parsed steps."""
    out = ""
    for index, step in enumerate(steps):
        if step is None:
            out += "[]"
        else:
            out += ("." if index else "") + escape_key(step)
    return out
