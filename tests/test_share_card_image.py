"""Tests for the PNG share-card renderer (app/export/share_card_image).

Runs fully headless — the module draws on a matplotlib Agg canvas and never
touches tkinter or pyplot state.
"""
import json
import os
import tempfile
import unittest
from unittest.mock import patch

try:
    import matplotlib  # noqa: F401
    _HAVE_MPL = True
except Exception:
    _HAVE_MPL = False

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


@unittest.skipUnless(_HAVE_MPL, "matplotlib not installed")
class TestShareCardImage(unittest.TestCase):
    def _tmp(self, name):
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))
        return os.path.join(d, name)

    def _assert_png(self, path):
        self.assertTrue(os.path.exists(path))
        with open(path, "rb") as fh:
            self.assertEqual(fh.read(8), PNG_MAGIC)
        self.assertGreater(os.path.getsize(path), 10_000)  # a real card, not a stub

    def test_weekly_card_renders(self):
        from app.export.share_card_image import render_weekly_card
        path = self._tmp("weekly.png")
        out = render_weekly_card(
            {"session_count": 6, "total_speaking_minutes": 47.3,
             "avg_wpm": 112, "avg_filler_rate": 3.4},
            {"mastered": 4, "active": 9},
            5,
            path,
        )
        self.assertEqual(out, path)
        self._assert_png(path)

    def test_weekly_card_empty_data(self):
        from app.export.share_card_image import render_weekly_card
        path = self._tmp("weekly_empty.png")
        render_weekly_card({}, {}, 0, path)
        self._assert_png(path)

    def test_weekly_card_none_inputs(self):
        from app.export.share_card_image import render_weekly_card
        path = self._tmp("weekly_none.png")
        render_weekly_card(None, None, 0, path)
        self._assert_png(path)

    def test_session_card_renders(self):
        from app.export.share_card_image import render_session_card
        path = self._tmp("session.png")
        session = {
            "mode": "encounter",
            "created_at": "2026-07-01T10:30:00",
            "raw_claude_response": json.dumps({
                "overall_scores": {"communication": 7, "empathy": 8},
                "fluency_metrics": {"wpm": 118, "filler_density": 2.9},
                "intelligibility": {"grade": "B+", "score": 8},
                "corrections": [{}, {}, {}],
            }),
        }
        out = render_session_card(session, path)
        self.assertEqual(out, path)
        self._assert_png(path)

    def test_session_card_empty_session(self):
        from app.export.share_card_image import render_session_card
        path = self._tmp("session_empty.png")
        render_session_card({}, path)
        self._assert_png(path)

    def test_session_card_malformed_analysis(self):
        from app.export.share_card_image import render_session_card
        path = self._tmp("session_bad.png")
        render_session_card(
            {"mode": None, "created_at": "not-a-date",
             "raw_claude_response": "{{{not json"},
            path,
        )
        self._assert_png(path)

    def test_everyday_session_card_uses_real_life_footer(self):
        from app.export.share_card_image import render_session_card

        path = self._tmp("session_everyday.png")
        with patch("app.export.share_card_image._footer") as footer:
            render_session_card({"mode": "survival"}, path)
        self.assertEqual(footer.call_args.kwargs["context"], "everyday")

    def test_milestone_card_renders(self):
        from app.export.share_card_image import render_milestone_card
        path = self._tmp("milestone.png")
        out = render_milestone_card(
            "First session complete — the hardest step is behind you",
            {"sessions": 1, "minutes": 12, "streak": 1, "mastered": 0},
            path,
        )
        self.assertEqual(out, path)
        self._assert_png(path)

    def test_milestone_card_empty_inputs(self):
        from app.export.share_card_image import render_milestone_card
        path = self._tmp("milestone_empty.png")
        render_milestone_card("", None, path)
        self._assert_png(path)

    def test_palette_is_tk_free(self):
        """The renderer must stay importable without tkinter (headless CI)."""
        import app.brand
        self.assertIn("primary", app.brand.PALETTE)
        import ast
        import inspect
        tree = ast.parse(inspect.getsource(app.brand))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            else:
                continue
            for name in names:
                self.assertFalse(name.startswith("tkinter"),
                                 f"app.brand must not import {name}")


if __name__ == "__main__":
    unittest.main()
