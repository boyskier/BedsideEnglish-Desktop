"""Tests for app/api_keys — the shared key activation/persistence helper.

This is the path that previously silently dropped onboarding keys (they were
written to a settings row nothing read). These tests pin the fixed behaviour:
keys land in os.environ AND in the .env file.
"""
import os
import tempfile
import unittest
from unittest.mock import patch

import config
from app import api_keys


class TestApplyAndPersist(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.env_path = os.path.join(self.tmp, ".env")
        self._saved_env = {n: os.environ.get(n) for n in api_keys.ENV_NAMES.values()}

    def tearDown(self):
        for name, val in self._saved_env.items():
            if val is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = val

    def test_sets_environ_and_writes_env_file(self):
        with patch.object(config, "ENV_PATH", self.env_path):
            ok = api_keys.apply_and_persist({"GEMINI_API_KEY": "AIza-test-123"})
        self.assertTrue(ok)
        self.assertEqual(os.environ["GEMINI_API_KEY"], "AIza-test-123")
        with open(self.env_path, encoding="utf-8") as f:
            self.assertIn("GEMINI_API_KEY=AIza-test-123", f.read())

    def test_blank_values_are_ignored(self):
        os.environ.pop("OPENAI_API_KEY", None)
        with patch.object(config, "ENV_PATH", self.env_path):
            api_keys.apply_and_persist({"OPENAI_API_KEY": "   "})
        self.assertNotIn("OPENAI_API_KEY", os.environ)

    def test_preserves_unrelated_env_lines(self):
        with open(self.env_path, "w", encoding="utf-8") as f:
            f.write("# comment\nSOME_OTHER=value\nGEMINI_API_KEY=old\n")
        with patch.object(config, "ENV_PATH", self.env_path):
            api_keys.apply_and_persist({"GEMINI_API_KEY": "new"})
        with open(self.env_path, encoding="utf-8") as f:
            content = f.read()
        self.assertIn("SOME_OTHER=value", content)
        self.assertIn("GEMINI_API_KEY=new", content)
        self.assertNotIn("GEMINI_API_KEY=old", content)

    def test_managed_key_values_reads_only_app_env_keys(self):
        with open(self.env_path, "w", encoding="utf-8") as f:
            f.write(
                "# app config\n"
                "GEMINI_API_KEY='AIza-managed'\n"
                "export OPENAI_API_KEY=sk-managed\n"
                "SOME_OTHER=value\n"
            )
        with patch.object(config, "ENV_PATH", self.env_path):
            values = api_keys.managed_key_values()

        self.assertEqual(values, {
            "GEMINI_API_KEY": "AIza-managed",
            "OPENAI_API_KEY": "sk-managed",
        })

    def test_managed_key_values_does_not_treat_os_key_as_app_managed(self):
        os.environ["GEMINI_API_KEY"] = "AIza-os-only"
        with patch.object(config, "ENV_PATH", self.env_path):
            self.assertEqual(api_keys.managed_key_values(), {})


class TestKeyFormatCheck(unittest.TestCase):
    def test_accepts_aistudio_shaped_key(self):
        self.assertTrue(
            api_keys.looks_like_gemini_key("AIzaSyABCDEFGHIJKLMNOPQRSTUVWXYZ12345"))

    def test_rejects_empty_and_spaced(self):
        self.assertFalse(api_keys.looks_like_gemini_key(""))
        self.assertFalse(api_keys.looks_like_gemini_key("has spaces in it now"))
        self.assertFalse(api_keys.looks_like_gemini_key(None))  # type: ignore[arg-type]

    def test_rejects_short(self):
        self.assertFalse(api_keys.looks_like_gemini_key("AIzaShort"))


class TestApplyAndPersistEdgeCases(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.env_path = os.path.join(self.tmp, ".env")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_apply_and_persist_empty_dict_returns_true(self):
        with patch.object(config, "ENV_PATH", self.env_path):
            self.assertTrue(api_keys.apply_and_persist({}))

    def test_persist_to_env_write_failure_returns_false(self):
        with patch.object(config, "ENV_PATH", self.env_path):
            # Mock open to raise OSError when attempting to write/open
            with patch("builtins.open", side_effect=OSError("permission denied")):
                self.assertFalse(api_keys.apply_and_persist({"GEMINI_API_KEY": "AIza-test-123"}))

    def test_write_failure_does_not_report_key_added(self):
        from app import telemetry
        with patch.object(config, "ENV_PATH", self.env_path), \
             patch("builtins.open", side_effect=OSError("permission denied")), \
             patch.object(telemetry, "track") as track:
            self.assertFalse(api_keys.apply_and_persist(
                {"GEMINI_API_KEY": "AIza-test-123"}, source="onboarding"))
        track.assert_not_called()


class TestKeyAddedTelemetry(unittest.TestCase):
    """`key_added` is the demo→real conversion funnel event. It must fire only
    for a key that was previously absent, and must carry only the provider name
    and entry-point source — never the key value (privacy contract)."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.env_path = os.path.join(self.tmp, ".env")
        self._saved = {n: os.environ.get(n) for n in api_keys.ENV_NAMES.values()}
        for n in api_keys.ENV_NAMES.values():
            os.environ.pop(n, None)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)
        for n, v in self._saved.items():
            if v is None:
                os.environ.pop(n, None)
            else:
                os.environ[n] = v

    def _apply(self, keys, source=""):
        calls = []
        from app import telemetry
        with patch.object(config, "ENV_PATH", self.env_path), \
             patch.object(telemetry, "track",
                          side_effect=lambda event, **p: calls.append((event, p))):
            api_keys.apply_and_persist(keys, source=source)
        return calls

    def test_fires_for_newly_added_key_with_provider_and_source(self):
        calls = self._apply({"GEMINI_API_KEY": "AIza-test-123"}, source="unlock_dialog")
        self.assertEqual(calls, [("key_added", {"provider": "gemini",
                                                "source": "unlock_dialog"})])

    def test_never_carries_the_key_value(self):
        secret = "AIza-super-secret-key-value-12345"
        calls = self._apply({"GEMINI_API_KEY": secret}, source="onboarding")
        self.assertNotIn(secret, repr(calls))

    def test_silent_when_key_already_present(self):
        os.environ["GEMINI_API_KEY"] = "AIza-existing-key-123456789012345"
        calls = self._apply({"GEMINI_API_KEY": "AIza-replacement-1234567890123"})
        self.assertEqual(calls, [])

    def test_silent_for_blank_values(self):
        calls = self._apply({"GEMINI_API_KEY": "   "}, source="preferences")
        self.assertEqual(calls, [])


class TestVoiceKeyMissing(unittest.TestCase):
    def _clear(self):
        for name in api_keys.ENV_NAMES.values():
            os.environ.pop(name, None)

    def setUp(self):
        self._saved = {n: os.environ.get(n) for n in api_keys.ENV_NAMES.values()}
        self._clear()

    def tearDown(self):
        for n, v in self._saved.items():
            if v is None:
                os.environ.pop(n, None)
            else:
                os.environ[n] = v

    def test_demo_never_needs_key(self):
        self.assertFalse(api_keys.voice_key_missing("demo"))

    def test_gemini_missing_then_present(self):
        self.assertTrue(api_keys.voice_key_missing("gemini"))
        os.environ["GEMINI_API_KEY"] = "AIza-test-key-1234567890123456789"
        self.assertFalse(api_keys.voice_key_missing("gemini"))

    def test_openai_uses_its_own_key(self):
        os.environ["GEMINI_API_KEY"] = "AIza-test-key-1234567890123456789"
        self.assertTrue(api_keys.voice_key_missing("openai"))
        os.environ["OPENAI_API_KEY"] = "sk-test-key-1234567890123456789"
        self.assertFalse(api_keys.voice_key_missing("openai"))


if __name__ == "__main__":
    unittest.main()
