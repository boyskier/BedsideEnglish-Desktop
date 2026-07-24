"""Tests for the UI localization layer (app/i18n)."""
import ast
import json
import unittest
import sys
import os
from unittest.mock import patch

from app import i18n


class TestI18n(unittest.TestCase):
    def tearDown(self):
        i18n.reset_for_tests("en")

    def test_english_returns_default(self):
        i18n.set_language("en")
        self.assertEqual(i18n.t("menu.file", "File"), "File")

    def test_missing_key_falls_back_to_default(self):
        i18n.set_language("ko")
        self.assertEqual(
            i18n.t("no.such.key.exists", "English Default"), "English Default")

    def test_known_key_translates(self):
        i18n.set_language("ko")
        # ko.json translates menu.file; it must differ from the English default.
        self.assertNotEqual(i18n.t("menu.file", "File"), "File")

    def test_unknown_language_falls_back(self):
        i18n.set_language("xx")  # no locale file
        self.assertEqual(i18n.t("menu.file", "File"), "File")

    def test_placeholder_interpolation(self):
        i18n.set_language("en")
        self.assertEqual(
            i18n.t("about.body", "Version {version}", version="1.2.3"),
            "Version 1.2.3")

    def test_malformed_placeholder_does_not_raise(self):
        # An override/default referencing an unknown placeholder must not crash;
        # it returns the English default (raw if even that can't format).
        i18n.set_language("en")
        out = i18n.t("x", "Hello {missing}", other="v")
        self.assertIn("Hello", out)

    def test_available_languages_includes_shipped(self):
        avail = i18n.available_languages()
        for code in ("en", "ko", "es", "zh"):
            self.assertIn(code, avail)

    def test_available_languages_excludes_template(self):
        # Files starting with "_" (e.g. _template.json) are translator aids,
        # never selectable languages.
        self.assertNotIn("_template", i18n.available_languages())

    def test_init_from_settings_prefers_ui_language(self):
        settings = {"ui_language": "es", "native_language": "ko"}
        chosen = i18n.init_from_settings(lambda k, d="": settings.get(k, d))
        self.assertEqual(chosen, "es")
        self.assertEqual(i18n.get_language(), "es")

    def test_init_from_settings_ignores_native_language_by_default(self):
        settings = {"native_language": "ko"}  # no explicit ui_language
        chosen = i18n.init_from_settings(lambda k, d="": settings.get(k, d))
        self.assertEqual(chosen, "en")

    def test_init_from_settings_defaults_english(self):
        settings = {"native_language": "xx"}  # no UI for 'xx'
        chosen = i18n.init_from_settings(lambda k, d="": settings.get(k, d))
        self.assertEqual(chosen, "en")


class TestI18nFrozen(unittest.TestCase):
    def tearDown(self):
        i18n.reset_for_tests("en")

    def test_locales_dir_when_frozen(self):
        with patch.object(sys, "frozen", True, create=True), \
             patch.object(sys, "_MEIPASS", os.path.join("mock", "meipass"), create=True):
            expected = os.path.join("mock", "meipass", "locales")
            self.assertEqual(i18n._locales_dir(), expected)


class TestI18nListDirError(unittest.TestCase):
    def tearDown(self):
        i18n.reset_for_tests("en")

    def test_available_languages_on_os_error(self):
        with patch("os.listdir", side_effect=OSError("Permission denied")):
            self.assertEqual(i18n.available_languages(), ["en"])


class TestTranslationInterpolationErrors(unittest.TestCase):
    def tearDown(self):
        i18n.reset_for_tests("en")

    def test_formatting_fails_and_falls_back_to_default_format(self):
        # Active language is 'ko', translation has a bad placeholder
        i18n._translations = {"key": "Hello {bad_placeholder}"}
        i18n._current_lang = "ko"
        # Should fall back to formatting the default "Hello {good}" since bad_placeholder is missing from kwargs
        out = i18n.t("key", "Hello {good}", good="world")
        self.assertEqual(out, "Hello world")

    def test_both_formatting_fail_returns_raw_default(self):
        i18n._translations = {"key": "Hello {bad}"}
        i18n._current_lang = "ko"
        # Both translation and default formatting will raise KeyError since both placeholders are missing from kwargs
        out = i18n.t("key", "Hello {bad_default}", dummy="value")
        self.assertEqual(out, "Hello {bad_default}")


class TestLocaleCatalogs(unittest.TestCase):
    """Guards on the on-disk locale files themselves."""

    _DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "app", "i18n", "locales")

    def _load(self, name: str) -> dict:
        with open(os.path.join(self._DIR, name), encoding="utf-8") as f:
            return json.load(f)

    @staticmethod
    def _keys(data: dict) -> set:
        return {k for k in data if not k.startswith("_")}

    def test_every_locale_file_is_valid_json(self):
        for name in os.listdir(self._DIR):
            if name.endswith(".json"):
                self._load(name)  # raises if malformed

    def test_korean_covers_full_template(self):
        # ko is the reviewed, "complete" locale: it must translate every key in
        # the canonical English catalog so nothing silently falls back.
        template_keys = self._keys(self._load("_template.json"))
        ko_keys = self._keys(self._load("ko.json"))
        missing = template_keys - ko_keys
        self.assertEqual(missing, set(), f"ko.json is missing keys: {sorted(missing)}")

    def test_no_locale_has_keys_outside_template(self):
        # A key present in a translation but not in the template is dead weight
        # (or a typo) — the app would never look it up.
        template_keys = self._keys(self._load("_template.json"))
        for name in os.listdir(self._DIR):
            if not name.endswith(".json") or name.startswith("_"):
                continue
            extra = self._keys(self._load(name)) - template_keys
            self.assertEqual(extra, set(), f"{name} has keys not in _template.json: {sorted(extra)}")

    def test_static_translation_keys_exist_in_template(self):
        """Catch UI strings added in code but omitted from the catalog."""
        repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        app_dir = os.path.join(repo_root, "app")
        used_keys = set()
        for root, _dirs, files in os.walk(app_dir):
            for name in files:
                if not name.endswith(".py"):
                    continue
                path = os.path.join(root, name)
                with open(path, encoding="utf-8-sig") as f:
                    tree = ast.parse(f.read(), filename=path)
                for node in ast.walk(tree):
                    if not isinstance(node, ast.Call) or not node.args:
                        continue
                    if not isinstance(node.func, ast.Name) or node.func.id != "t":
                        continue
                    key = node.args[0]
                    if isinstance(key, ast.Constant) and isinstance(key.value, str):
                        used_keys.add(key.value)

        template_keys = self._keys(self._load("_template.json"))
        missing = used_keys - template_keys
        self.assertEqual(
            missing, set(),
            f"Static t() keys missing from _template.json: {sorted(missing)}",
        )


if __name__ == "__main__":
    unittest.main()
