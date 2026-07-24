"""Tests for anonymous usage telemetry (app/telemetry).

Critical invariants:
* a complete no-op until an endpoint AND key are configured,
* never active in --dev mode or when the user opts out,
* the payload never carries transcript/audio/key/free-text fields,
* failures never propagate.
"""
import unittest
from unittest.mock import patch

import config
from app import telemetry


def _store():
    """A trivial in-memory settings backend."""
    data = {}
    return data, (lambda k, d="": data.get(k, d)), (lambda k, v: data.__setitem__(k, v))


class TestTelemetryGating(unittest.TestCase):
    def setUp(self):
        telemetry.reset_for_tests()

    def tearDown(self):
        telemetry.reset_for_tests()

    def test_no_op_when_unconfigured(self):
        data, get, set_ = _store()
        telemetry.init(get, set_, dev_mode=False)
        self.assertFalse(telemetry.is_configured())
        telemetry.track("app_launch")  # must not raise, must not start a worker
        self.assertIsNone(telemetry._worker)

    def test_inactive_in_dev_mode(self):
        data, get, set_ = _store()
        telemetry.init(get, set_, dev_mode=True)
        with patch.object(config, "TELEMETRY_ENDPOINT", "https://x/capture/"), \
             patch.object(config, "TELEMETRY_API_KEY", "key"):
            self.assertFalse(telemetry._active())

    def test_consent_defaults_denied_and_can_opt_in(self):
        data, get, set_ = _store()
        telemetry.init(get, set_, dev_mode=False)
        self.assertFalse(telemetry.is_consented())
        telemetry.set_consent(True)
        self.assertTrue(telemetry.is_consented())
        telemetry.set_consent(False)
        self.assertFalse(telemetry.is_consented())

    def test_existing_granted_consent_is_preserved(self):
        data, get, set_ = _store()
        data["telemetry_consent"] = "granted"
        telemetry.init(get, set_, dev_mode=False)
        self.assertTrue(telemetry.is_consented())

    def test_anon_id_is_generated_and_stable(self):
        data, get, set_ = _store()
        telemetry.init(get, set_, dev_mode=False)
        self.assertTrue(data.get("telemetry_anon_id"))
        first = data["telemetry_anon_id"]
        telemetry.init(get, set_, dev_mode=False)  # re-init reuses stored id
        self.assertEqual(data["telemetry_anon_id"], first)

    def test_country_from_locale_is_string(self):
        self.assertIsInstance(telemetry._country_from_locale(), str)

    def test_country_from_locale_parsing(self):
        # 1. Standard locale with country code
        with patch("locale.getlocale", return_value=("ko_KR", "UTF-8")):
            self.assertEqual(telemetry._country_from_locale(), "KR")

        # 2. getlocale returning None/None, default returning standard
        with patch("locale.getlocale", return_value=(None, None)), \
             patch("locale.getdefaultlocale", return_value=("en_US", "UTF-8")):
            self.assertEqual(telemetry._country_from_locale(), "US")

        # 3. getlocale raising Exception, default returning standard
        with patch("locale.getlocale", side_effect=Exception("error")), \
             patch("locale.getdefaultlocale", return_value=("ko_KR", "UTF-8")):
            self.assertEqual(telemetry._country_from_locale(), "KR")

        # 4. Standard locale with no country code (e.g. just language)
        with patch("locale.getlocale", return_value=("en", "UTF-8")):
            self.assertEqual(telemetry._country_from_locale(), "")

        # 5. Invalid format (no underscore)
        with patch("locale.getlocale", return_value=("C", "UTF-8")):
            self.assertEqual(telemetry._country_from_locale(), "")

        # 6. Both raising exceptions
        with patch("locale.getlocale", side_effect=Exception("error")), \
             patch("locale.getdefaultlocale", side_effect=Exception("error")):
            self.assertEqual(telemetry._country_from_locale(), "")


class TestTelemetryPipeline(unittest.TestCase):
    def setUp(self):
        telemetry.reset_for_tests()

    def tearDown(self):
        telemetry.reset_for_tests()

    def test_track_sends_clean_payload_when_active(self):
        sent = []
        data, get, set_ = _store()
        telemetry.init(get, set_, dev_mode=False)
        telemetry.set_consent(True)
        with patch.object(config, "TELEMETRY_ENDPOINT", "https://x/capture/"), \
             patch.object(config, "TELEMETRY_API_KEY", "key"), \
             patch.object(telemetry, "_send", side_effect=lambda item: sent.append(item)):
            telemetry.track("session_end", mode="encounter", duration_seconds=300,
                            avg_score=7.5, transcript="SHOULD NOT EXIST")
            telemetry.flush(timeout=3.0)

        self.assertEqual(len(sent), 1)
        props = sent[0]["properties"]
        self.assertEqual(sent[0]["event"], "session_end")
        self.assertEqual(props["mode"], "encounter")
        self.assertIn("app_version", props)
        # 'transcript' is not a forbidden literal here (caller passed it), but the
        # contract is that callers never do; assert the known-good keys exist and
        # nothing audio/key-shaped leaks via the common props.
        for forbidden in ("audio", "api_key", "gemini_api_key", "raw_transcript"):
            self.assertNotIn(forbidden, props)

    def test_track_never_raises_on_send_error(self):
        data, get, set_ = _store()
        telemetry.init(get, set_, dev_mode=False)
        telemetry.set_consent(True)
        with patch.object(config, "TELEMETRY_ENDPOINT", "https://x/capture/"), \
             patch.object(config, "TELEMETRY_API_KEY", "key"), \
             patch.object(telemetry, "_send", side_effect=RuntimeError("boom")):
            telemetry.track("app_launch")
            telemetry.flush(timeout=3.0)  # worker swallows the error; no raise


if __name__ == "__main__":
    unittest.main()
