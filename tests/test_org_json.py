"""`org_json` — the org.json / JVM semantics the Korean CPX ports lean on."""
import math

from app.analysis import org_json as oj


def test_opt_string_coerces_like_string_value_of():
    obj = {"s": " x ", "i": 45, "f": 36.8, "whole": 37.0, "b": True, "n": None, "o": {"a": 1}, "l": [1, "a"]}
    assert oj.opt_string(obj, "s") == " x "
    assert oj.opt_string(obj, "i") == "45"
    assert oj.opt_string(obj, "f") == "36.8"
    assert oj.opt_string(obj, "whole") == "37.0"
    assert oj.opt_string(obj, "b") == "true"
    assert oj.opt_string(obj, "o") == '{"a":1}'
    assert oj.opt_string(obj, "l") == '[1,"a"]'
    assert oj.opt_string(obj, "missing") == ""
    assert oj.opt_string(obj, "missing", "fallback") == "fallback"
    # A JSON null is treated as absent (never the text "null").
    assert oj.opt_string(obj, "n") == ""
    assert oj.opt_string(None, "s") == ""


def test_opt_numbers_and_booleans():
    obj = {"i": 12, "f": 12.9, "s": "7", "sf": "7.9", "bad": "seven", "b": True, "t": "TRUE", "nope": "no"}
    assert oj.opt_int(obj, "i") == 12
    assert oj.opt_int(obj, "f") == 12
    assert oj.opt_int(obj, "s") == 7
    assert oj.opt_int(obj, "sf") == 7
    assert oj.opt_int(obj, "bad", -1) == -1
    assert oj.opt_int(obj, "b", -1) == -1
    assert oj.opt_int(obj, "missing", 5) == 5
    assert oj.opt_double(obj, "s") == 7.0
    assert math.isnan(oj.opt_double(obj, "bad"))
    assert oj.opt_double(obj, "missing", 0.0) == 0.0
    assert oj.opt_boolean(obj, "b") is True
    assert oj.opt_boolean(obj, "t") is True
    assert oj.opt_boolean(obj, "nope") is False
    assert oj.opt_boolean(obj, "nope", True) is True
    assert oj.opt_boolean(obj, "i") is False


def test_containers_and_string_lists():
    obj = {"o": {"a": 1}, "l": [" a ", "", 5, 1.5, True, None, {"x": 1}], "s": "text"}
    assert oj.opt_object(obj, "o") == {"a": 1}
    assert oj.opt_object(obj, "l") is None
    assert oj.opt_array(obj, "o") is None
    assert oj.strings(oj.opt_array(obj, "l")) == ["a", "5", "1.5", "true", "null", '{"x":1}']
    assert oj.strings(None) == []
    assert oj.objects(obj["l"]) == [{"x": 1}]
    assert oj.string_map({"a": " x ", "b": "", "c": None, "d": 3}) == {"a": "x", "d": "3"}
    assert oj.parse_object('{"a": 1}') == {"a": 1}
    assert oj.parse_object("[1]") is None
    assert oj.parse_object("nope") is None
    assert oj.parse_object(None) is None


def test_to_json_matches_android_json_stringer():
    value = {"bp": "118/76", "t": 37.0, "f": 36.8, "q": "a\"b\\c\n", "l": [], "o": {}, "n": None, "b": False}
    assert oj.to_json(value) == (
        '{"bp":"118\\/76","t":37,"f":36.8,"q":"a\\"b\\\\c\\n","l":[],"o":{},"n":null,"b":false}'
    )
    assert oj.to_json({"a": [1, {"b": "한글"}], "c": {}}, 2) == (
        '{\n  "a": [\n    1,\n    {\n      "b": "한글"\n    }\n  ],\n  "c": {}\n}'
    )
    assert oj.to_json({"x": 1e-5, "y": 1.5e10, "z": -0.0, "c": "\x01"}) == (
        '{"x":1.0E-5,"y":15000000000,"z":-0,"c":"\\u0001"}'
    )


def test_java_double_to_string():
    assert oj.java_double_to_string(36.8) == "36.8"
    assert oj.java_double_to_string(37.0) == "37.0"
    assert oj.java_double_to_string(0.001) == "0.001"
    assert oj.java_double_to_string(0.0001) == "1.0E-4"
    assert oj.java_double_to_string(1234567.5) == "1234567.5"
    assert oj.java_double_to_string(1.25e7) == "1.25E7"
    assert oj.java_double_to_string(-2.5e-7) == "-2.5E-7"


def test_java_string_hash_and_floor_mod():
    # Reference values from java.lang.String.hashCode().
    assert oj.java_string_hash("") == 0
    assert oj.java_string_hash("hello") == 99162322
    assert oj.java_string_hash("Hello, World!") == 1498789909
    assert oj.java_string_hash("polygenelubricants") == -2147483648
    assert oj.java_string_hash("가") == 0xAC00
    # A supplementary character hashes as its two UTF-16 units.
    assert oj.java_string_hash("\U0001F600") == 31 * 0xD83D + 0xDE00
    assert oj.floor_mod(-7, 3) == 2
    assert oj.floor_mod(oj.java_string_hash("polygenelubricants"), 10) == 2


def test_round_to_int_rounds_half_up():
    assert oj.round_to_int(0.5) == 1
    assert oj.round_to_int(1.5) == 2
    assert oj.round_to_int(2.5) == 3  # Python's round() gives 2
    assert oj.round_to_int(-0.5) == 0
    assert oj.round_to_int(-1.5) == -1
    assert oj.round_to_int(62.49) == 62


def test_to_double_or_none():
    assert oj.to_double_or_none(" 3 ") == 3.0
    assert oj.to_double_or_none("3.6") == 3.6
    assert oj.to_double_or_none("1e1") == 10.0
    assert oj.to_double_or_none("3점") is None
    assert oj.to_double_or_none("") is None
    assert oj.to_double_or_none("1_0") is None
