"""canon() is byte-identical to Kotlin's GoldenJson.canon — ledger LOG-00.

Mirrors Android's `GoldenSelfCheckTest.canonMatchesPython` assertion for
assertion. If the two serializers drift, every module's vectors mismatch at once
and the cause is unobvious; this test makes the divergence fail on its own.
"""
from __future__ import annotations

import pytest

from tests.golden.canon import RAISES, canon


def test_scalars():
    assert canon(None) == "null"
    assert canon(True) == "true"
    assert canon(False) == "false"
    assert canon("verb_tense") == '"verb_tense"'


def test_integral_floats_collapse_to_ints():
    assert canon(8.0 * 10.0) == "80"
    assert canon(7.0) == "7"
    assert canon(7) == "7"


def test_fractional_floats():
    assert canon(6.2) == "6.2"
    assert canon(14.3) == "14.3"
    assert canon(0.65) == "0.65"


def test_mapping_preserves_insertion_order():
    # Keys are not sorted; this mirrors Counter.most_common ordering.
    assert canon({"articles": 3, "konglish": 2, "plurals": 1}) == (
        '{"articles":3,"konglish":2,"plurals":1}'
    )


def test_sequences():
    assert canon(["a", "b"]) == '["a","b"]'
    assert canon([]) == "[]"


def test_sets_sort_by_canon_string():
    assert canon({"c", "a", "b"}) == '["a","b","c"]'


def test_raises_marker():
    assert RAISES == '{"__raises__":true}'
    assert canon({"__raises__": True}) == RAISES


def test_bool_is_not_serialized_as_a_number():
    """bool subclasses int in Python but not in Kotlin; order of checks matters."""
    assert canon({"passed": True, "count": 1}) == '{"passed":true,"count":1}'


def test_string_escaping_matches_kotlin_quote():
    assert canon('say "hi"') == '"say \\"hi\\""'
    assert canon("a\\b") == '"a\\\\b"'
    assert canon("line\nbreak") == '"line\\nbreak"'
    assert canon("tab\there") == '"tab\\there"'
    assert canon("\r\b\f") == '"\\r\\b\\f"'
    assert canon("\x01") == '"\\u0001"'
    # ensure_ascii=False: non-ASCII stays literal on both sides.
    assert canon("한국어") == '"한국어"'


def test_non_finite_numbers_are_rejected():
    for value in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValueError):
            canon(value)


def test_unsupported_type_is_rejected():
    with pytest.raises(TypeError):
        canon(object())
