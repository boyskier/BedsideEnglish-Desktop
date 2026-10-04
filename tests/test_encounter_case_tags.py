"""UI-28 — encounter_case_tags.py, port of Android's EncounterCaseTagStore."""
import json

from app.analysis import encounter_case_tags as tags


class TestDecode:
    def test_empty_string_is_empty_map(self):
        assert tags.decode("") == {}

    def test_malformed_json_is_empty_map(self):
        assert tags.decode("{not json") == {}

    def test_non_dict_root_is_empty_map(self):
        assert tags.decode("[1,2,3]") == {}

    def test_valid_entry_decodes(self):
        raw = json.dumps({"case1": ["favorite", "todo"]})
        assert tags.decode(raw) == {"case1": {"favorite", "todo"}}

    def test_unknown_tag_values_are_dropped(self):
        raw = json.dumps({"case1": ["favorite", "bogus"]})
        assert tags.decode(raw) == {"case1": {"favorite"}}

    def test_case_with_only_unknown_tags_is_dropped_entirely(self):
        raw = json.dumps({"case1": ["bogus"]})
        assert tags.decode(raw) == {}

    def test_blank_case_id_skipped(self):
        raw = json.dumps({"": ["favorite"]})
        assert tags.decode(raw) == {}

    def test_non_list_value_skipped(self):
        raw = json.dumps({"case1": "favorite"})
        assert tags.decode(raw) == {}


class TestEncode:
    def test_roundtrips_through_decode(self):
        original = {"case2": {tags.TODO}, "case1": {tags.FAVORITE, tags.DIFFICULT}}
        assert tags.decode(tags.encode(original)) == original

    def test_empty_map_encodes_to_empty_object(self):
        assert tags.encode({}) == "{}"

    def test_sorted_by_case_id(self):
        encoded = tags.encode({"b": {tags.FAVORITE}, "a": {tags.FAVORITE}})
        assert list(json.loads(encoded).keys()) == ["a", "b"]

    def test_tags_serialized_in_storage_order(self):
        encoded = tags.encode({"c1": {tags.DIFFICULT, tags.FAVORITE, tags.TODO}})
        assert json.loads(encoded)["c1"] == ["favorite", "todo", "difficult"]


class TestToggle:
    def test_adds_tag_to_untagged_case(self):
        result = tags.toggle({}, "case1", tags.FAVORITE)
        assert result == {"case1": {tags.FAVORITE}}

    def test_removes_tag_already_present(self):
        result = tags.toggle({"case1": {tags.FAVORITE}}, "case1", tags.FAVORITE)
        assert result == {}

    def test_adds_second_tag_without_disturbing_first(self):
        result = tags.toggle({"case1": {tags.FAVORITE}}, "case1", tags.TODO)
        assert result == {"case1": {tags.FAVORITE, tags.TODO}}

    def test_blank_case_id_is_a_noop(self):
        original = {"case1": {tags.FAVORITE}}
        assert tags.toggle(original, "", tags.TODO) == original

    def test_does_not_mutate_input(self):
        original = {"case1": {tags.FAVORITE}}
        tags.toggle(original, "case1", tags.TODO)
        assert original == {"case1": {tags.FAVORITE}}


class TestLoadSave:
    def test_save_then_load_roundtrips(self, monkeypatch, tmp_path):
        import config as _config
        monkeypatch.setattr(_config, "DB_PATH", str(tmp_path / "tags_test.db"))
        from app.db.database import init_db
        init_db()

        tags.save({"case1": {tags.FAVORITE}})
        assert tags.load() == {"case1": {tags.FAVORITE}}
