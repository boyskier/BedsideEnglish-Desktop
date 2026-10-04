"""Kotlin string helpers the ported prompt builders depend on — ledger LOG-00 support.

Several Android prompt builders are written as raw string literals with `$var`
interpolation followed by `.trimIndent()`. The order matters and is not obvious:
Kotlin builds the interpolated string *first*, then trims. So a multi-line value
spliced into an indented literal contributes lines at **zero** indent, which drags
the common indent to zero and leaves the surrounding literal's indentation in the
output.

Hand-flattening those prompts is guesswork, and guesswork is what the golden
harness exists to eliminate. Mirroring the algorithm instead means the vector
either passes or names the exact byte that differs.

Reference: kotlin/text/Indent.kt (`trimIndent` -> `replaceIndent("")`).
"""
from __future__ import annotations

import re

# Kotlin's String.lines() splits on \r\n, \n, or \r.
_LINE_BREAK = re.compile(r"\r\n|\n|\r")


def lines(value: str) -> list[str]:
    """Kotlin `String.lines()`."""
    return _LINE_BREAK.split(value)


def _is_blank(line: str) -> bool:
    """Kotlin `CharSequence.isBlank()` — empty, or every char is whitespace."""
    return not line.strip()


def _indent_width(line: str) -> int:
    """Kotlin's private `String.indentWidth()`.

    Index of the first non-whitespace char, or the whole length when the line is
    all whitespace. Note Kotlin uses `Char.isWhitespace()`, which `str.isspace()`
    matches for every character these prompts contain.
    """
    for index, char in enumerate(line):
        if not char.isspace():
            return index
    return len(line)


def trim_indent(value: str) -> str:
    """Kotlin `String.trimIndent()`.

    Removes the common minimal indent of all non-blank lines, then drops the first
    and last lines when they are blank. Blank lines do not participate in the
    minimum, which is why an interpolated block at column 0 flattens the result.
    """
    parts = lines(value)
    widths = [_indent_width(line) for line in parts if not _is_blank(line)]
    common = min(widths) if widths else 0

    last_index = len(parts) - 1
    kept: list[str] = []
    for index, line in enumerate(parts):
        if (index == 0 or index == last_index) and _is_blank(line):
            continue
        kept.append(line[common:])
    return "\n".join(kept)
