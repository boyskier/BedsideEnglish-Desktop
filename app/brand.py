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
    "accent": "#f59e0b",         # amber call-to-action
    "accent_hover": "#d97706",
    "on_accent": "#1c1917",      # dark ink that stays legible on amber
    "success": "#047857",        # accessible white-on-green action fill
    "success_hover": "#065f46",
    "danger": "#ef4444",
    "purple": "#8b5cf6",
    "bg": "#f9fafb",             # app/window background
    "surface": "#ffffff",        # cards
    "border": "#e5e7eb",
    "text": "#111827",
    "text_muted": "#6b7280",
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
}
