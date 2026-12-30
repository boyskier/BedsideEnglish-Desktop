"""`org.json` and JVM number semantics the Korean CPX ports depend on.

Android's `KmleCpx`, `KmleCpxScorecard`, `KmlePeer`, `KmleOsce` and `SpScript`
read their content through `JSONObject.optString` / `optInt` / `optBoolean` and
write session snapshots and one grader prompt block with `JSONObject.toString`.
Those calls coerce and format in ways Python's `json` module does not, and two of
the differences reach the model or the database:

* Android's `JSONStringer` escapes `/` as `\\/`, and prints an integral double
  without its fraction (`37.0` -> `37`). `KmleCpx.groundTruth(...).toString(2)`
  is embedded verbatim in the grading prompt, so a blood pressure of `118/76`
  reaches the grader as `"118\\/76"`.
* `optString` on a number returns its text, `optInt` on a numeric string parses
  it, `optBoolean` accepts `"true"`.

Mirroring the library once, here, keeps every ported `opt*` call a one-to-one
translation instead of five slightly different hand-written coercions.

Key order: Android's `JSONObject` is `LinkedHashMap`-backed (insertion order), as
is a Python `dict`, so nothing extra is needed. The Kotlin *unit tests* run
against the desktop `org.json` artifact, which is `HashMap`-backed; that is a
property of the test runtime, not of the app (see `tests/golden/provenance.py`).

One deliberate deviation: Android's `optString` returns the text `"null"` for a
JSON `null` (a long-standing platform quirk; the desktop `org.json` artifact
returns the fallback). Here a JSON `null` is treated as absent, so a case that
writes `"ideas": null` never puts the word "null" in front of the model.
"""
from __future__ import annotations

import json
import math
import re
from decimal import Decimal
from typing import Any, Mapping

_MISSING = object()


# ── Reading ───────────────────────────────────────────────────────────────────

def parse_object(text: Any) -> dict | None:
    """`runCatching { JSONObject(text) }.getOrNull()` — a dict, or None."""
    if isinstance(text, dict):
        return text
    if not isinstance(text, str):
        return None
    try:
        parsed = json.loads(text)
    except (TypeError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _get(obj: Any, key: str) -> Any:
    if not isinstance(obj, Mapping):
        return _MISSING
    value = obj.get(key, _MISSING)
    return _MISSING if value is None else value


def value_to_string(value: Any) -> str:
    """Java `String.valueOf(value)` for the types a parsed JSON tree can hold."""
    if isinstance(value, str):
        return value
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return java_double_to_string(value)
    return to_json(value)


def opt_string(obj: Any, key: str, fallback: str = "") -> str:
    """`JSONObject.optString(key, fallback)`."""
    value = _get(obj, key)
    return fallback if value is _MISSING else value_to_string(value)


def opt_int(obj: Any, key: str, fallback: int = 0) -> int:
    """`JSONObject.optInt(key, fallback)` — numbers truncate, numeric strings parse."""
    value = _get(obj, key)
    if isinstance(value, bool) or value is _MISSING:
        return fallback
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if math.isfinite(value) else fallback
    if isinstance(value, str):
        parsed = _parse_double(value)
        return int(parsed) if parsed is not None and math.isfinite(parsed) else fallback
    return fallback


def opt_double(obj: Any, key: str, fallback: float = math.nan) -> float:
    """`JSONObject.optDouble(key, fallback)` — NaN when absent, like Kotlin's default."""
    value = _get(obj, key)
    if isinstance(value, bool) or value is _MISSING:
        return fallback
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        parsed = _parse_double(value)
        return fallback if parsed is None else parsed
    return fallback


def opt_boolean(obj: Any, key: str, fallback: bool = False) -> bool:
    """`JSONObject.optBoolean(key, fallback)`."""
    value = _get(obj, key)
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.lower()
        if lowered == "true":
            return True
        if lowered == "false":
            return False
    return fallback


def opt_object(obj: Any, key: str) -> dict | None:
    """`JSONObject.optJSONObject(key)`."""
    value = _get(obj, key)
    return value if isinstance(value, dict) else None


def opt_array(obj: Any, key: str) -> list | None:
    """`JSONObject.optJSONArray(key)`."""
    value = _get(obj, key)
    return value if isinstance(value, list) else None


def objects(arr: Any) -> list[dict]:
    """The JSON objects in an array, skipping anything else."""
    if not isinstance(arr, list):
        return []
    return [item for item in arr if isinstance(item, dict)]


def strings(arr: Any) -> list[str]:
    """The Kotlin modules' private `strings(JSONArray?)`.

    `(0 until arr.length()).mapNotNull { arr.opt(it)?.toString()?.trim()?.takeIf(String::isNotEmpty) }`
    """
    if not isinstance(arr, list):
        return []
    found: list[str] = []
    for item in arr:
        text = value_to_string(item).strip()
        if text:
            found.append(text)
    return found


def string_map(obj: Any) -> dict[str, str]:
    """`KmleCpx.stringMap`: the object's non-blank string values, trimmed."""
    if not isinstance(obj, Mapping):
        return {}
    found: dict[str, str] = {}
    for key in obj:
        text = opt_string(obj, key).strip()
        if text:
            found[str(key)] = text
    return found


_DOUBLE = re.compile(r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")


def _parse_double(text: str) -> float | None:
    """Kotlin `String.toDoubleOrNull()` for plain decimal text."""
    candidate = text.strip()
    if not _DOUBLE.fullmatch(candidate):
        return None
    try:
        return float(candidate)
    except ValueError:
        return None


def to_double_or_none(text: str) -> float | None:
    """Kotlin `String.toDoubleOrNull()` (decimal forms only)."""
    return _parse_double(text)


# ── Writing ───────────────────────────────────────────────────────────────────

def java_double_to_string(value: float) -> str:
    """Java `Double.toString` — `1.0E7`-style exponents outside [1e-3, 1e7)."""
    if math.isnan(value):
        return "NaN"
    if math.isinf(value):
        return "Infinity" if value > 0 else "-Infinity"
    if value == 0:
        return "-0.0" if math.copysign(1.0, value) < 0 else "0.0"
    magnitude = abs(value)
    sign = "-" if value < 0 else ""
    # `repr` gives the shortest digits that round-trip, which is what Java prints.
    shortest = Decimal(repr(magnitude))
    if 1e-3 <= magnitude < 1e7:
        text = format(shortest, "f")
        return sign + (text if "." in text else text + ".0")
    parts = shortest.as_tuple()
    digits = "".join(str(d) for d in parts.digits).rstrip("0") or "0"
    exponent = len(parts.digits) - 1 + int(parts.exponent)
    return f"{sign}{digits[0]}.{digits[1:] or '0'}E{exponent}"


def _number(value: int | float) -> str:
    """`JSONObject.numberToString`: an integral double prints as a long."""
    if isinstance(value, int):
        return str(value)
    if math.isnan(value) or math.isinf(value):
        raise ValueError(f"Forbidden numeric value: {value}")
    if value == 0 and math.copysign(1.0, value) < 0:
        return "-0"
    if value == math.floor(value) and abs(value) < 2 ** 63:
        return str(int(value))
    return java_double_to_string(value)


def _quote(text: str) -> str:
    """`JSONStringer.string` — note the escaped forward slash."""
    out = ['"']
    for char in text:
        if char in '"\\/':
            out.append("\\" + char)
        elif char == "\t":
            out.append("\\t")
        elif char == "\b":
            out.append("\\b")
        elif char == "\n":
            out.append("\\n")
        elif char == "\r":
            out.append("\\r")
        elif char == "\f":
            out.append("\\f")
        elif char <= "\x1f":
            out.append(f"\\u{ord(char):04x}")
        else:
            out.append(char)
    out.append('"')
    return "".join(out)


def _write(value: Any, indent: str, depth: int, out: list[str]) -> None:
    if value is None:
        out.append("null")
    elif isinstance(value, bool):
        out.append("true" if value else "false")
    elif isinstance(value, (int, float)):
        out.append(_number(value))
    elif isinstance(value, str):
        out.append(_quote(value))
    elif isinstance(value, Mapping):
        if not value:
            out.append("{}")
            return
        out.append("{")
        for index, (key, item) in enumerate(value.items()):
            if index:
                out.append(",")
            if indent:
                out.append("\n" + indent * (depth + 1))
            out.append(_quote(str(key)))
            out.append(": " if indent else ":")
            _write(item, indent, depth + 1, out)
        if indent:
            out.append("\n" + indent * depth)
        out.append("}")
    elif isinstance(value, (list, tuple)):
        if not value:
            out.append("[]")
            return
        out.append("[")
        for index, item in enumerate(value):
            if index:
                out.append(",")
            if indent:
                out.append("\n" + indent * (depth + 1))
            _write(item, indent, depth + 1, out)
        if indent:
            out.append("\n" + indent * depth)
        out.append("]")
    else:
        out.append(_quote(str(value)))


def to_json(value: Any, indent_spaces: int = 0) -> str:
    """Android `JSONObject.toString()` / `toString(indentSpaces)`."""
    out: list[str] = []
    _write(value, " " * indent_spaces if indent_spaces > 0 else "", 0, out)
    return "".join(out)


# ── JVM arithmetic ────────────────────────────────────────────────────────────

def java_string_hash(text: str) -> int:
    """Java `String.hashCode()`: 31-polynomial over UTF-16 units, 32-bit signed."""
    data = text.encode("utf-16-be", "surrogatepass")
    result = 0
    for index in range(0, len(data), 2):
        result = (31 * result + ((data[index] << 8) | data[index + 1])) & 0xFFFFFFFF
    return result - 0x100000000 if result & 0x80000000 else result


def floor_mod(value: int, modulus: int) -> int:
    """`Math.floorMod` — Python's `%` already floors for a positive modulus."""
    return value % modulus


def round_to_int(value: float) -> int:
    """Kotlin `Double.roundToInt()`: ties round toward positive infinity."""
    return int(math.floor(value + 0.5))
