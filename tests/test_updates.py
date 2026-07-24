"""Tests for the in-app update checker (app/updates).

Critical invariants:
* a complete no-op until config.GITHUB_REPO is set,
* version comparison is numeric (1.10 > 1.9), not lexical,
* network failures never propagate.
"""
import json
import unittest
from unittest.mock import patch

import config
from app import updates


class _FakeResp:
    """Minimal context-manager stand-in for an HTTP response."""
    def __init__(self, payload: bytes):
        self._payload = payload

    def read(self) -> bytes:
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class TestVersionParsing(unittest.TestCase):
    def test_parse_basic(self):
        self.assertEqual(updates.parse_version("1.2.3"), (1, 2, 3))

    def test_parse_strips_v_and_suffix(self):
        self.assertEqual(updates.parse_version("v1.2.3-beta"), (1, 2, 3))
        self.assertEqual(updates.parse_version("V2.0"), (2, 0))

    def test_parse_garbage_is_empty(self):
        self.assertEqual(updates.parse_version(""), ())
        self.assertEqual(updates.parse_version("nightly"), ())

    def test_is_newer_numeric_not_lexical(self):
        self.assertTrue(updates.is_newer("1.10.0", "1.9.0"))
        self.assertTrue(updates.is_newer("1.0.1", "1.0.0"))
        self.assertTrue(updates.is_newer("v2.0", "1.9.9"))

    def test_is_not_newer_when_equal_or_older(self):
        self.assertFalse(updates.is_newer("1.0.0", "1.0.0"))
        self.assertFalse(updates.is_newer("1.0.0", "1.0.1"))


class TestConfiguration(unittest.TestCase):
    def test_unconfigured_by_default_is_noop(self):
        with patch.object(config, "GITHUB_REPO", ""):
            self.assertFalse(updates.is_configured())
            self.assertEqual(updates.releases_url(), "")
            # check_async must not start a thread or call back when unconfigured.
            called = []
            thread = updates.check_async(lambda info: called.append(info))
            self.assertIsNone(thread)
            self.assertEqual(called, [])

    def test_configured_reports_releases_url(self):
        with patch.object(config, "GITHUB_REPO", "owner/repo"):
            self.assertTrue(updates.is_configured())
            self.assertEqual(updates.releases_url(),
                             "https://github.com/owner/repo/releases")


class TestFetch(unittest.TestCase):
    def test_fetch_none_when_unconfigured(self):
        with patch.object(config, "GITHUB_REPO", ""):
            self.assertIsNone(updates._fetch_latest())

    def test_fetch_parses_release(self):
        body = json.dumps({
            "tag_name": "v1.5.0",
            "name": "Release 1.5.0",
            "html_url": "https://github.com/owner/repo/releases/tag/v1.5.0",
            "body": "notes",
        }).encode()
        with patch.object(config, "GITHUB_REPO", "owner/repo"), \
             patch("urllib.request.urlopen", return_value=_FakeResp(body)):
            info = updates._fetch_latest()
        self.assertEqual(info["version"], "v1.5.0")
        self.assertIn("releases/tag", info["url"])

    def test_fetch_none_on_network_error(self):
        with patch.object(config, "GITHUB_REPO", "owner/repo"), \
             patch("urllib.request.urlopen", side_effect=OSError("offline")):
            self.assertIsNone(updates._fetch_latest())

    def test_fetch_none_when_tag_missing(self):
        with patch.object(config, "GITHUB_REPO", "owner/repo"), \
             patch("urllib.request.urlopen", return_value=_FakeResp(b"{}")):
            self.assertIsNone(updates._fetch_latest())


class TestCheckAsync(unittest.TestCase):
    def test_callback_fires_when_newer(self):
        called = []
        with patch.object(config, "GITHUB_REPO", "owner/repo"), \
             patch.object(updates, "_fetch_latest",
                          return_value={"version": "9.9.9", "name": "x",
                                        "url": "u", "notes": ""}):
            thread = updates.check_async(lambda info: called.append(info),
                                         current_version="1.0.0")
            self.assertIsNotNone(thread)
            thread.join(timeout=3.0)
        self.assertEqual(len(called), 1)
        self.assertEqual(called[0]["version"], "9.9.9")

    def test_callback_silent_when_not_newer(self):
        called = []
        with patch.object(config, "GITHUB_REPO", "owner/repo"), \
             patch.object(updates, "_fetch_latest",
                          return_value={"version": "0.0.1", "name": "x",
                                        "url": "u", "notes": ""}):
            thread = updates.check_async(lambda info: called.append(info),
                                         current_version="1.0.0")
            thread.join(timeout=3.0)
        self.assertEqual(called, [])

    def test_callback_never_raises_on_fetch_error(self):
        with patch.object(config, "GITHUB_REPO", "owner/repo"), \
             patch.object(updates, "_fetch_latest", side_effect=RuntimeError("boom")):
            thread = updates.check_async(lambda info: None, current_version="1.0.0")
            thread.join(timeout=3.0)  # worker swallows the error; no raise


if __name__ == "__main__":
    unittest.main()
