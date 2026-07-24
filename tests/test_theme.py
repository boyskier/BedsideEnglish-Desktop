"""Tests for the centralized UI theme (app/ui/theme).

The pure pieces (palette, fonts) are asserted directly; ``apply`` needs a real
Tk root, so that test skips gracefully when no display is available (e.g. a
headless CI without Xvfb).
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


class TestPalette(unittest.TestCase):
    def test_required_colors_present(self):
        for key in ("primary", "accent", "success", "bg", "surface", "text",
                    "on_primary", "on_accent", "border"):
            self.assertIn(key, theme.PALETTE)

    def test_all_palette_values_are_hex(self):
        for name, value in theme.PALETTE.items():
            self.assertRegex(value, _HEX, f"{name} is not a 6-digit hex color")

    def test_style_name_constants_are_strings(self):
        for name in (theme.PRIMARY_BUTTON, theme.ACCENT_BUTTON,
                     theme.SUCCESS_BUTTON, theme.CARD_FRAME,
                     theme.HEADER_LABEL, theme.STATUS_LABEL):
            self.assertIsInstance(name, str)
            self.assertTrue(name.endswith((".TButton", ".TFrame", ".TLabel")))

    def test_action_and_navigation_text_meet_aa_contrast(self):
        p = theme.PALETTE
        for foreground, background in (
            (p["on_primary"], p["primary_bright"]),
            (p["on_primary"], p["success"]),
            (p["on_primary"], p["nav_active"]),
            (p["nav_muted"], p["nav_bg"]),
        ):
            self.assertGreaterEqual(_contrast(foreground, background), 4.5)


class TestFonts(unittest.TestCase):
    def test_default_font_family_is_string(self):
        self.assertIsInstance(theme.default_font_family(), str)
        self.assertTrue(theme.default_font_family())

    def test_font_helper_shapes(self):
        self.assertEqual(len(theme.font(10)), 2)
        self.assertEqual(len(theme.font(10, "bold")), 3)
        self.assertEqual(theme.font(12, "bold")[1], 12)


class TestApply(unittest.TestCase):
    # One shared root for the class: repeatedly creating/destroying Tk() roots in
    # a single process is flaky, so create it once.
    root = None

    @classmethod
    def setUpClass(cls):
        import tkinter as tk
        try:
            cls.root = tk.Tk()
        except tk.TclError as exc:  # no display — headless without Xvfb
            raise unittest.SkipTest(f"no Tk display: {exc}")
        cls.root.withdraw()

    @classmethod
    def tearDownClass(cls):
        try:
            if cls.root is not None:
                cls.root.destroy()
        except Exception:
            pass

    def test_apply_returns_style_and_registers_brand_buttons(self):
        style = theme.apply(self.root, scale=1.0, high_contrast=False)
        # A configured brand button style reports our palette background.
        bg = style.lookup(theme.PRIMARY_BUTTON, "background")
        self.assertTrue(bg)
        self.assertGreaterEqual(
            int(style.lookup(theme.PRIMARY_BUTTON, "focusthickness")), 1
        )

    def test_apply_high_contrast_does_not_raise(self):
        theme.apply(self.root, scale=1.2, high_contrast=True)

    def test_apply_clamps_extreme_scale(self):
        # Out-of-range scales must not raise (they're clamped internally).
        theme.apply(self.root, scale=5.0)
        theme.apply(self.root, scale=0.1)


if __name__ == "__main__":
    unittest.main()
