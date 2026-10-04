"""UI-25 completion gate: dark palette, type scale, and the dark/high-contrast
combination all stay usable. ``tests/test_theme.py`` already covers the base
``PALETTE`` in depth; this file is scoped to what UI-25 added on top of it, per
``docs/parity/specs/UI-25.md``'s completion condition.
"""
import re
import unittest

from app.ui import theme

_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def _relative_luminance(value):
    channels = [int(value[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
              for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _contrast(a, b):
    lighter, darker = sorted((_relative_luminance(a), _relative_luminance(b)),
                             reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


class TestDarkPalette(unittest.TestCase):
    def test_covers_every_light_palette_key(self):
        # DARK_PALETTE is built as an override on top of PALETTE, so every call
        # site that reads PALETTE[...] must find the same keys in the dark one.
        self.assertEqual(set(theme.PALETTE), set(theme.DARK_PALETTE))

    def test_all_values_are_hex(self):
        for name, value in theme.DARK_PALETTE.items():
            self.assertRegex(value, _HEX, f"{name} is not a 6-digit hex color")

    def test_body_text_meets_aa_contrast_on_dark_surfaces(self):
        p = theme.DARK_PALETTE
        for foreground, background in (
            (p["text"], p["bg"]),
            (p["text"], p["surface"]),
            (p["text_muted"], p["bg"]),
        ):
            self.assertGreaterEqual(_contrast(foreground, background), 4.5)

    def test_primary_ink_meets_aa_contrast_on_dark_surface(self):
        # DarkPrimary (#93B4FF) is used as text/icon ink on the dark surface, not
        # as a large fill (DESIGN_TOKENS.md §5) — hold it to normal-text AA.
        p = theme.DARK_PALETTE
        self.assertGreaterEqual(_contrast(p["primary"], p["surface"]), 4.5)

    def test_success_mark_meets_aa_contrast_on_dark_surface(self):
        # This is the specific case DESIGN_TOKENS.md §1.1 got wrong on the first
        # pass: the two Android greens are dark-surface vs. light-surface marks,
        # not base vs. emphasis. The dark palette must use the dark-surface one.
        p = theme.DARK_PALETTE
        self.assertGreaterEqual(_contrast(p["success"], p["surface"]), 4.5)

    def test_light_and_dark_disagree_on_bg_and_surface(self):
        # A regression where DARK_PALETTE silently degraded to a copy of PALETTE
        # (e.g. a bad spread order) would pass every other test in this file.
        self.assertNotEqual(theme.PALETTE["bg"], theme.DARK_PALETTE["bg"])
        self.assertNotEqual(theme.PALETTE["surface"], theme.DARK_PALETTE["surface"])


class TestTypeScale(unittest.TestCase):
    _ROLES = (
        "font_display_large", "font_headline_medium", "font_title_large",
        "font_title_medium", "font_body_large", "font_body_medium",
        "font_label_large", "font_label_small",
    )

    def test_every_role_is_callable_and_returns_a_font_tuple(self):
        for role in self._ROLES:
            fn = getattr(theme, role)
            value = fn()
            self.assertIn(len(value), (2, 3))
            self.assertIsInstance(value[1], int)

    def test_scale_is_monotonically_decreasing(self):
        sizes = [getattr(theme, role)()[1] for role in self._ROLES]
        self.assertEqual(sizes, sorted(sizes, reverse=True))


class TestApplyDarkMode(unittest.TestCase):
    root = None

    @classmethod
    def setUpClass(cls):
        import tkinter as tk
        try:
            cls.root = tk.Tk()
        except tk.TclError as exc:
            raise unittest.SkipTest(f"no Tk display: {exc}")
        cls.root.withdraw()

    @classmethod
    def tearDownClass(cls):
        try:
            if cls.root is not None:
                cls.root.destroy()
        except Exception:
            pass

    def test_dark_mode_uses_dark_surface(self):
        style = theme.apply(self.root, dark_mode=True)
        bg = style.lookup("TFrame", "background")
        self.assertEqual(bg.lower(), theme.DARK_PALETTE["bg"])

    def test_light_mode_uses_light_surface(self):
        style = theme.apply(self.root, dark_mode=False)
        bg = style.lookup("TFrame", "background")
        self.assertEqual(bg.lower(), theme.PALETTE["bg"])

    def test_dark_mode_and_high_contrast_together_do_not_raise(self):
        # These are independent accessibility preferences (low-vision vs. night
        # use), not substitutes for each other — both-on must not crash or
        # produce an unreadable combination.
        theme.apply(self.root, dark_mode=True, high_contrast=True)


if __name__ == "__main__":
    unittest.main()
