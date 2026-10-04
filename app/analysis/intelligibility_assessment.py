"""LOG-16 — categorical intelligibility: what a listener actually got, not a score.

Port of Android `analysis/IntelligibilityAssessment.kt`.

Distinct from `intelligibility.py`, which is a transcript-only *structure* heuristic.
This one compares a target utterance against what the listening model transcribed
without having seen the target, and reports the listening **consequence**:
comfortable, effortful, a critical mismatch, or could-not-assess.

The design decision worth keeping: an AI listener cannot justify a clinically
precise 0–10 pronunciation score, so it does not emit one. What it can do is
notice that "fifteen" arrived as "fifty" or "left" as "right" — and a high overall
word-match rate must never be allowed to hide that. Hence the deterministic slot
checks in `compare_critical_meaning`, which run independently of the match rate.
"""
from __future__ import annotations

import re
from typing import Any

COMFORTABLE = "comfortable"
EFFORTFUL = "effortful"
CRITICAL_MISMATCH = "critical_mismatch"
COULD_NOT_ASSESS = "could_not_assess"

OUTCOMES = (COMFORTABLE, EFFORTFUL, CRITICAL_MISMATCH, COULD_NOT_ASSESS)


def outcome_from_wire_name(value: str | None) -> str:
    """Unknown values read as could-not-assess: never invent a positive verdict."""
    return value if value in OUTCOMES else COULD_NOT_ASSESS


_NUMBER_VALUES = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4,
    "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
    "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17,
    "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30,
    "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70,
    "eighty": 80, "ninety": 90,
}
_NUMBER_CONNECTORS = {"hundred", "thousand", "and", "point"}
_UNITS = {
    "mg", "milligram", "milligrams", "mcg", "microgram", "micrograms",
    "g", "gram", "grams", "ml", "milliliter", "milliliters", "millilitre",
    "millilitres", "unit", "units", "tablet", "tablets", "capsule", "capsules",
    "puff", "puffs", "drop", "drops", "dose", "doses", "percent",
}
_NEGATIONS = {
    "no", "not", "never", "without", "cannot", "can't", "cant", "don't", "dont",
    "doesn't", "doesnt", "didn't", "didnt", "isn't", "isnt", "aren't", "arent",
    "wasn't", "wasnt", "weren't", "werent", "won't", "wont", "wouldn't",
    "wouldnt", "shouldn't", "shouldnt", "couldn't", "couldnt",
}
_LATERALITIES = {"left", "right", "bilateral", "both"}
_TIMES_AND_FREQUENCIES = {
    "morning", "afternoon", "evening", "night", "midnight", "noon",
    "today", "tomorrow", "yesterday", "daily", "weekly", "monthly",
    "hourly", "once", "twice", "before", "after",
}
_MEDICATION_SUFFIXES = (
    "cillin", "cycline", "mycin", "pril", "sartan", "olol", "statin", "prazole",
    "azole", "caine", "dipine", "gliptin", "gliflozin", "mab", "zumab", "ximab",
    "vir", "zepam", "oxetine", "codone", "terol", "tropium", "formin",
)
_COMMON_CAPITALIZED_WORDS = {
    "i", "the", "a", "an", "please", "take", "my", "your", "we", "you",
    "it", "this", "that", "yes", "no", "doctor", "nurse",
}

_TOKEN_SPLIT_RE = re.compile(r"[^a-z0-9'.]+")
_WHITESPACE_RE = re.compile(r"\s+")
_DECIMAL_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")
_INTEGER_RE = re.compile(r"\d+")
_ORIGINAL_TOKEN_RE = re.compile(r"[A-Za-z0-9'.]+")

_UNUSABLE_TRANSCRIPT_TOKENS = {"unclear", "inaudible", "unknown"}


def _normalized_tokens(value: str) -> list[str]:
    lowered = _TOKEN_SPLIT_RE.sub(" ", value.lower()).strip()
    return [t for t in _WHITESPACE_RE.split(lowered) if t.strip()]


def _is_decimal_number(token: str) -> bool:
    """Kotlin `String.matches(Regex)` is a full match, not a search."""
    return _DECIMAL_NUMBER_RE.fullmatch(token) is not None


def _levenshtein(left: str, right: str) -> int:
    previous = list(range(len(right) + 1))
    for left_index, left_char in enumerate(left):
        current = [left_index + 1] + [0] * len(right)
        for right_index, right_char in enumerate(right):
            current[right_index + 1] = min(
                current[right_index] + 1,
                previous[right_index + 1] + 1,
                previous[right_index] + (0 if left_char == right_char else 1),
            )
        previous = current
    return previous[len(right)]


def nearly_same_word(left: str, right: str) -> bool:
    """Tolerate a transcription slip without merging genuinely different words."""
    if left == right:
        return True
    if len(left) < 5 or len(right) < 5:
        return False
    max_length = max(len(left), len(right))
    return _levenshtein(left, right) <= max(1, max_length // 5)


def _canonical_number(parts: list[str]) -> str:
    """Collapse a spoken number run to one comparable value.

    "fifteen" and "15" must compare equal, or every dose read aloud would look
    like a mismatch. A decimal stays verbatim, and a "point" run is left as words
    because summing it would silently invent a different dose.
    """
    if len(parts) == 1 and _is_decimal_number(parts[0]):
        return parts[0]
    if "point" in parts:
        return " ".join(parts)
    total = 0
    current = 0
    for part in [p for p in parts if p != "and"]:
        if _INTEGER_RE.fullmatch(part):
            current += int(part)
        elif part in _NUMBER_VALUES:
            current += _NUMBER_VALUES[part]
        elif part == "hundred":
            current = max(1, current) * 100
        elif part == "thousand":
            total += max(1, current) * 1000
            current = 0
    return str(total + current)


def _canonical_unit(unit: str | None) -> str:
    if unit is None:
        return ""
    return {
        "milligram": "mg", "milligrams": "mg",
        "microgram": "mcg", "micrograms": "mcg",
        "gram": "g", "grams": "g",
        "milliliter": "ml", "milliliters": "ml",
        "millilitre": "ml", "millilitres": "ml",
        "unit": "unit", "units": "unit",
        "tablet": "tablet", "tablets": "tablet",
        "capsule": "capsule", "capsules": "capsule",
        "puff": "puff", "puffs": "puff",
        "drop": "drop", "drops": "drop",
        "dose": "dose", "doses": "dose",
    }.get(unit, unit)


def _is_likely_medication(token: str) -> bool:
    return len(token) >= 6 and any(token.endswith(s) for s in _MEDICATION_SUFFIXES)


def _comparison_tokens(value: str) -> list[str]:
    """Tokens with number runs folded into one `#<canonical>` token."""
    raw = _normalized_tokens(value)
    result: list[str] = []
    index = 0
    while index < len(raw):
        token = raw[index]
        if _is_decimal_number(token) or token in _NUMBER_VALUES:
            number_parts: list[str] = []
            while index < len(raw) and (
                _is_decimal_number(raw[index])
                or raw[index] in _NUMBER_VALUES
                or raw[index] in _NUMBER_CONNECTORS
            ):
                number_parts.append(raw[index])
                index += 1
            result.append(f"#{_canonical_number(number_parts)}")
        else:
            result.append(token)
            index += 1
    return result


def token_match_rate(expected: str, heard: str) -> float:
    """Fraction of expected tokens found in what was heard, each consumed once.

    Consuming the match is what stops one repeated word in the transcript from
    satisfying several expected tokens.
    """
    expected_tokens = _comparison_tokens(expected)
    heard_pool = _comparison_tokens(heard)
    if not expected_tokens:
        return 0.0
    matches = 0
    for token in expected_tokens:
        index = heard_pool.index(token) if token in heard_pool else -1
        if index < 0 and len(token) >= 6:
            index = next(
                (i for i, candidate in enumerate(heard_pool) if nearly_same_word(token, candidate)),
                -1,
            )
        if index >= 0:
            matches += 1
            heard_pool.pop(index)
    return matches / len(expected_tokens)


def _extract_critical_items(text: str) -> list[dict[str, str]]:
    """Meaning-critical slots: doses, negations, sides, times, drugs, names."""
    original_tokens = _ORIGINAL_TOKEN_RE.findall(text)
    tokens = [t.lower() for t in original_tokens]
    items: list[dict[str, str]] = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if _is_decimal_number(token) or token in _NUMBER_VALUES:
            start = index
            number_parts: list[str] = []
            while index < len(tokens) and (
                _is_decimal_number(tokens[index])
                or tokens[index] in _NUMBER_VALUES
                or tokens[index] in _NUMBER_CONNECTORS
            ):
                number_parts.append(tokens[index])
                index += 1
            unit = tokens[index] if index < len(tokens) and tokens[index] in _UNITS else None
            if unit is not None:
                index += 1
            items.append({
                "type": "dose_or_number",
                "canonical": f"{_canonical_number(number_parts)}|{_canonical_unit(unit)}",
                "display": " ".join(original_tokens[start:index]),
            })
            continue

        if token in _NEGATIONS:
            items.append({"type": "negation", "canonical": "negative", "display": original_tokens[index]})
        elif token in _LATERALITIES:
            items.append({"type": "laterality", "canonical": token, "display": original_tokens[index]})
        elif token in _TIMES_AND_FREQUENCIES:
            items.append({"type": "time", "canonical": token, "display": original_tokens[index]})
        elif token in _UNITS:
            items.append({"type": "dose_unit", "canonical": _canonical_unit(token), "display": original_tokens[index]})
        elif _is_likely_medication(token):
            items.append({"type": "medication_or_name", "canonical": token, "display": original_tokens[index]})
        elif (
            index > 0
            and original_tokens[index][:1].isupper()
            and len(token) >= 3
            and token not in _COMMON_CAPITALIZED_WORDS
        ):
            items.append({"type": "medication_or_name", "canonical": token, "display": original_tokens[index]})
        index += 1
    return _distinct(items)


def _distinct(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Kotlin `distinct()`: dedup by value, first occurrence wins, order kept."""
    seen: set[tuple] = set()
    out: list[dict[str, Any]] = []
    for row in rows:
        marker = tuple(sorted(row.items(), key=lambda kv: kv[0]))
        if marker in seen:
            continue
        seen.add(marker)
        out.append(row)
    return out


def _critical_items_match(left: dict[str, str], right: dict[str, str]) -> bool:
    if left["canonical"] == right["canonical"]:
        return True
    return (
        left["type"] == "medication_or_name"
        and nearly_same_word(left["canonical"], right["canonical"])
    )


def compare_critical_meaning(
    expected: str,
    heard: str,
    open_ended: bool = False,
) -> list[dict[str, Any]]:
    """Slot-by-slot meaning differences between the target and what was heard.

    `open_ended` marks a target that fixes only part of the utterance — a cloze
    phrase whose blanks the learner fills with their own name, patient, dose or
    time. The expected frame is still checked, but content the learner
    legitimately invented can no longer be reported as an *added* critical item,
    because there is nothing for it to have been added to.
    """
    expected_items = _extract_critical_items(expected)
    heard_items = _extract_critical_items(heard)
    used_heard: set[int] = set()
    differences: list[dict[str, Any]] = []

    for expected_item in expected_items:
        exact = next(
            (
                i for i in range(len(heard_items))
                if i not in used_heard
                and heard_items[i]["type"] == expected_item["type"]
                and _critical_items_match(expected_item, heard_items[i])
            ),
            None,
        )
        if exact is not None:
            used_heard.add(exact)
            continue
        replacement = next(
            (
                i for i in range(len(heard_items))
                if i not in used_heard and heard_items[i]["type"] == expected_item["type"]
            ),
            None,
        )
        if replacement is not None:
            used_heard.add(replacement)
        differences.append({
            "type": expected_item["type"],
            "expected": expected_item["display"],
            "heard": heard_items[replacement]["display"] if replacement is not None else None,
        })

    # An added negation, number, side or time can reverse meaning just as much as
    # an omission, so unmatched heard items are differences too.
    for index, heard_item in enumerate(heard_items):
        if not open_ended and index not in used_heard:
            differences.append({
                "type": heard_item["type"],
                "expected": "(none)",
                "heard": heard_item["display"],
            })
    return _distinct(differences)


def assess(
    expected: str,
    heard: str,
    uncertain_words: list[str],
    comprehensibility: int,
    confidence: float,
    critical_items_clear: bool = True,
    strict: bool = False,
    open_ended: bool = False,
) -> dict[str, Any]:
    """Categorical outcome plus the evidence behind it.

    `strict` raises the comfortable bar to approximate a harder human listener — a
    noisy ward, a hard-of-hearing patient, a phone order — rather than a lenient,
    accent-robust ASR. The default keeps the everyday "comfortably understood, not
    native-sounding" bar used everywhere else.

    A critical mismatch outranks a comfortable verdict on purpose: getting the
    dose wrong while sounding fluent is the more dangerous outcome, not the
    better one.
    """
    word_match = token_match_rate(expected, heard)
    critical_differences = compare_critical_meaning(expected, heard, open_ended)
    unusable_transcript = (
        not heard.strip()
        or all(t in _UNUSABLE_TRANSCRIPT_TOKENS for t in _normalized_tokens(heard))
    )
    if strict:
        comfortable = (
            comprehensibility >= 5
            and word_match >= 0.92
            and critical_items_clear
            and not uncertain_words
        )
    else:
        comfortable = (
            comprehensibility >= 4
            and word_match >= 0.80
            and critical_items_clear
            and len(uncertain_words) <= 1
        )

    if unusable_transcript or confidence < 0.55 or comprehensibility <= 1:
        outcome = COULD_NOT_ASSESS
    elif critical_differences:
        outcome = CRITICAL_MISMATCH
    elif comfortable:
        outcome = COMFORTABLE
    else:
        outcome = EFFORTFUL

    return {
        "outcome": outcome,
        "word_match_rate": word_match,
        "critical_differences": [] if outcome == COULD_NOT_ASSESS else critical_differences[:6],
    }


def comfortably_understood(assessment: dict[str, Any]) -> bool:
    return assessment.get("outcome") == COMFORTABLE
