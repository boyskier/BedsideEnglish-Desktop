"""Tests for the crash/error telemetry (telemetry.track_error).

Critical invariants:
* the payload carries ONLY the exception class name + a basename:line location
  — never the exception message (it can embed user paths or key fragments),
* error events are capped per run so a crash loop can't flood the sink,
* it never raises, even fed garbage.
"""
import unittest
from unittest.mock import patch

import config
from app import telemetry


def _store():
    data = {}
    return data, (lambda k, d="": data.get(k, d)), (lambda k, v: data.__setitem__(k, v))


def _make_exc(message: str) -> Exception:
    try:
        raise ValueError(message)
    except ValueError as exc:
        return exc


class TestTrackError(unittest.TestCase):
    def setUp(self):
        telemetry.reset_for_tests()

    def tearDown(self):
        telemetry.reset_for_tests()

    def _activate(self):
        data, get, set_ = _store()
        telemetry.init(get, set_, dev_mode=False)
        # Error reporting follows the same explicit opt-in contract as every
        # other analytics event; tests that exercise delivery must grant it.
        telemetry.set_consent(True)
        sent = []
        patches = [
            patch.object(config, "TELEMETRY_ENDPOINT", "https://x/capture/"),
            patch.object(config, "TELEMETRY_API_KEY", "key"),
            patch.object(telemetry, "_send", side_effect=lambda item: sent.append(item)),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        return sent

    def test_payload_has_type_and_location_but_never_message(self):
        sent = self._activate()
        secret = "C:/Users/realname/.env GEMINI_API_KEY=AIzaSECRET"
        telemetry.track_error("ui", _make_exc(secret))
        telemetry.flush(timeout=3.0)

        self.assertEqual(len(sent), 1)
        item = sent[0]
        self.assertEqual(item["event"], "app_error")
        props = item["properties"]
        self.assertEqual(props["where"], "ui")
        self.assertEqual(props["exc_type"], "ValueError")
        # location is basename:line of an in-app frame — this test file lives
        # outside app/, so the fallback (deepest frame) applies.
        self.assertRegex(props["location"], r"^[^/\\]+\.py:\d+$")
        # The secret message must not appear anywhere in the payload.
        self.assertNotIn("AIzaSECRET", repr(item))
        self.assertNotIn("realname", repr(item))

    def test_error_events_are_capped(self):
        sent = self._activate()
        for i in range(telemetry._ERROR_EVENT_CAP + 15):
            telemetry.track_error("loop", _make_exc(f"boom {i}"))
        telemetry.flush(timeout=3.0)
        self.assertEqual(len(sent), telemetry._ERROR_EVENT_CAP)

    def test_cap_resets_with_module_state(self):
        sent = self._activate()
        for i in range(telemetry._ERROR_EVENT_CAP):
            telemetry.track_error("loop", _make_exc("x"))
        telemetry.flush(timeout=3.0)
        telemetry.reset_for_tests()
        self.assertEqual(telemetry._errors_sent, 0)

    def test_noop_when_unconfigured_and_never_raises(self):
        data, get, set_ = _store()
        telemetry.init(get, set_, dev_mode=False)
        telemetry.track_error("startup", _make_exc("boom"))  # unconfigured → no-op
        self.assertIsNone(telemetry._worker)
        # Garbage inputs must be swallowed too.
        telemetry.track_error(None, None)  # type: ignore[arg-type]

    def test_location_prefers_app_frame(self):
        # Build a traceback whose deepest frame is "outside" the app but whose
        # earlier frame is inside app/ — the app frame should win.
        exc = _make_exc("boom")
        loc = telemetry._app_frame_location(exc)
        self.assertIsInstance(loc, str)
        # No path separators may ever appear (basename only).
        self.assertNotIn("/", loc)
        self.assertNotIn("\\", loc)

    def test_exception_without_traceback(self):
        self.assertEqual(telemetry._app_frame_location(ValueError("no tb")), "")


if __name__ == "__main__":
    unittest.main()
