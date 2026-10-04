"""Brand palette — the color single-source-of-truth, importable without tkinter.

Extracted from ``app.ui.theme`` so non-UI code (e.g. the PNG share-card
renderer, which runs on a headless Agg canvas) can use brand colors without
pulling in tkinter. ``app.ui.theme`` re-exports this dict unchanged, so
``theme.PALETTE`` remains the canonical spelling for UI call sites
(DESIGN_GROWTH.md §7 guardrail).
"""
from __future__ import annotations

PALETTE: dict[str, str] = {
    "primary": "#1e40af",        # hero blue
    "primary_dark": "#1e3a8a",   # deeper hero panel
    "primary_bright": "#2563eb", # interactive blue; white text passes AA
    "primary_hover": "#1d4ed8",
    "brand_tint": "#dde6fb",     # hero / "action zone" card fill; text on it is ink, never white
    "accent": "#f59e0b",         # amber call-to-action
    "accent_hover": "#d97706",
    "on_accent": "#1c1917",      # dark ink that stays legible on amber
    # Android's SuccessGreenStrong. Its two greens are not "base and strong" — they are
    # its dark-surface and light-surface greens, and this app is light-themed:
    #
    #                    on #1A2130 (Android)   on #FFFFFF (here)   white text on it
    #   #16a34a                4.89:1               3.30:1  FAIL        3.30:1  FAIL
    #   #15803d                3.21:1               5.02:1  PASS        5.02:1  PASS
    #
    # So #15803d is the correct single token here, in both the mark and fill roles.
    # Copying Android's #16a34a would have failed AA twice over. (DESIGN_TOKENS.md §1.1)
    "success": "#15803d",        # checkmarks, "aim" corrections, deltas, and button fill
    "success_hover": "#065f46",
    "danger": "#ef4444",
    "danger_strong": "#dc2626",  # SRS due, recording state, destructive actions
    "danger_container": "#fee2e2",
    "purple": "#8b5cf6",
    "bg": "#f9fafb",             # app/window background
    "surface": "#ffffff",        # cards
    "border": "#e5e7eb",
    "text": "#111827",
    # #4b5563 is the token; #6b7280 is the *floor* for text on #f9fafb (4.63:1). The
    # desktop had promoted the floor to the default, rendering every piece of secondary
    # text at the minimum allowed contrast.
    "text_muted": "#4b5563",
    "text_muted_floor": "#6b7280",
    "text_subtle": "#9ca3af",
    "on_primary": "#ffffff",
    "info_bg": "#eff6ff",
    "info_ink": "#1d4ed8",
    # Sidebar navigation (the dark brand rail on the left of the main window)
    "nav_bg": "#1e3a8a",         # sidebar background (same hue as primary_dark)
    "nav_hover": "#27479b",      # sidebar item hover
    "nav_active": "#2563eb",     # selected sidebar item
    "nav_text": "#c7d2fe",       # resting sidebar item text
    "nav_muted": "#bfdbfe",      # sidebar section headers / tagline
    # Desktop-only ttk chrome with no Android equivalent (Compose has no Treeview/
    # Scrollbar): a neutral "raised" surface for heading strips and hover fills,
    # and scrollbar thumb colors.
    "surface_alt": "#f3f4f6",
    "scrollbar": "#cbd5e1",
    "scrollbar_hover": "#94a3b8",
}

# Dark theme (UI-25 / DESIGN_TOKENS.md §5) — Android's `DarkColorScheme` (Theme.kt),
# ported role-for-role rather than copied verbatim, since a handful of Android's
# single-value tokens are only correct for ONE surface and this dict must work as a
# drop-in swap for every ``p["..."]`` call site that currently reads ``PALETTE``.
# The sidebar rail (``nav_*``) is deliberately NOT overridden: it is already a fixed
# dark rail in both app themes (a desktop-only structure with no Android equivalent),
# so it has nothing to invert.
DARK_PALETTE: dict[str, str] = {
    **PALETTE,
    "bg": "#0f1420",              # Android DarkBackground
    "surface": "#1a2130",         # Android DarkSurface
    # Android's dark `primary` (#93B4FF) is a light, near-pastel blue meant to be read
    # AS TEXT/ICON ink on the dark surface (8.2:1) — not as a large fill like the light
    # theme's `primary_bright`. Reusing it for both roles keeps one token per surface.
    "primary": "#93b4ff",
    "primary_bright": "#93b4ff",
    "primary_hover": "#b8cdff",   # lighter on hover (dark-mode hovers lighten, not darken)
    # DarkBrandTint is rgba(37,99,235,.22) in Android; tkinter has no alpha compositing,
    # so this is that overlay flattened onto #1a2130 (DESIGN_TOKENS.md §5 formula).
    "brand_tint": "#1c3059",
    "on_primary": "#111827",      # Android onPrimary for dark = TextDark (light ink on the pale primary)
    # SuccessGreen (#16A34A) vs SuccessGreenStrong (#15803D) are dark-surface vs.
    # light-surface variants of the same mark, not "base vs. emphasis"
    # (DESIGN_TOKENS.md §1.1) — the dark palette needs the dark-surface one.
    "success": "#16a34a",
    "success_hover": "#15803d",
    # Android's dark errorContainer is DangerContainer at alpha .18 over DarkSurface;
    # flattened the same way as brand_tint above.
    "danger_container": "#434450",
    "text": "#eaeef5",            # Android TextLight
    "text_muted": "#98a2b3",      # Android TextMutedDark
    "text_subtle": "#6b7280",     # Android TextSubtleDark
    "text_muted_floor": "#6b7280",
    "border": "#232c39",          # Android BorderDark
    "info_bg": "#1c3059",         # same flattened blue-tint as brand_tint (no separate Android token)
    "info_ink": "#93b4ff",        # blue ink must lighten to stay legible on a dark surface
    "surface_alt": "#242c3d",     # one step lighter than DarkSurface, for heading/hover fills
    "scrollbar": "#3a4556",
    "scrollbar_hover": "#4b5768",
}
