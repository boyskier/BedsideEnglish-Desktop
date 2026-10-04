"""Canonical, language-neutral serialization for golden vectors.

MUST stay byte-identical to Kotlin's `GoldenJson.canon`
(`app/src/test/java/com/example/medvoicetrainer/golden/GoldenJson.kt` in the
Android repo). `test_canon_selfcheck.py` mirrors Android's `GoldenSelfCheckTest`
assertion for assertion, so a divergence fails loudly on its own rather than as
a confusing per-module mismatch.

Direction note: the original harness ran Python and pinned Kotlin to it. That
harness was deleted with the Android repo's Python tree. This is the reverse —
Kotlin is now the spec and these vectors pin the desktop ports to it. The
serialization format is unchanged, which is what lets the frozen vectors carry
over untouched.
"""
from __future__ import annotations

import math
from typing import Any

# Serialization marker for "the call threw", type-agnostic. Mirrors
# GoldenJson.RAISES.
RAISES = '{"__raises__":true}'


def _num(x: int | float) -> str:
    """Mirror of GoldenJson.num — integral values collapse to ints."""
    d = float(x)
    if math.isnan(d) or math.isinf(d):
        raise ValueError(f"non-finite number in golden output: {x}")
    if d == math.floor(d):
        return str(int(d))
    return f"{d:.6f}".rstrip("0").rstrip(".")


_ESCAPES = {
    '"': '\\"',
    "\\": "\\\\",
    "\n": "\\n",
    "\r": "\\r",
    "\t": "\\t",
    "\b": "\\b",
    "\f": "\\f",
}


def _quote(s: str) -> str:
    """Mirror of GoldenJson.quote — json.dumps(s, ensure_ascii=False) escaping."""
    out = ['"']
    for ch in s:
        escaped = _ESCAPES.get(ch)
        if escaped is not None:
            out.append(escaped)
        elif ch < " ":
            out.append(f"\\u{ord(ch):04x}")
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


def canon(v: Any) -> str:
    """Canonical serialization. Keep identical to GoldenJson.canon."""
    if v is None:
        return "null"
    # bool is a subclass of int in Python; it must be tested first.
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return _num(v)
    if isinstance(v, str):
        return _quote(v)
    if isinstance(v, dict):
        # Insertion order preserved, keys not sorted (mirrors Counter.most_common).
        return "{" + ",".join(f"{_quote(str(k))}:{canon(val)}" for k, val in v.items()) + "}"
    if isinstance(v, (set, frozenset)):
        return "[" + ",".join(sorted(canon(item) for item in v)) + "]"
    if isinstance(v, (list, tuple)):
        return "[" + ",".join(canon(item) for item in v) + "]"
    raise TypeError(f"canon() cannot serialize {type(v).__name__}: {v!r}")
