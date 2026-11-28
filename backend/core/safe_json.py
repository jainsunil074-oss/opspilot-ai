"""JSON parsing hardened against nesting bombs.

`json.loads` on input such as "[" * 100_000 raises RecursionError (a 500 / worker crash). Untrusted
uploads go through `loads`, which rejects excessive nesting with a normal JSONDecodeError instead.
"""

from __future__ import annotations

import json
from typing import Any

MAX_DEPTH = 64


def _nesting_exceeds(text: str, limit: int) -> int | None:
    """Return the offset where nesting exceeds `limit` (ignoring brackets inside strings)."""
    depth = 0
    in_string = escaped = False
    for pos, char in enumerate(text):
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
        elif char in "[{":
            depth += 1
            if depth > limit:
                return pos
        elif char in "]}":
            depth -= 1
    return None


def loads(text: str, *, max_depth: int = MAX_DEPTH) -> Any:
    position = _nesting_exceeds(text, max_depth)
    if position is not None:
        raise json.JSONDecodeError(f"JSON nesting deeper than {max_depth} levels", text, position)
    try:
        return json.loads(text)
    except RecursionError as exc:  # defence in depth
        raise json.JSONDecodeError("JSON nesting too deep", text, 0) from exc
