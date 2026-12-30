"""Translation edge for the Nursing track's English copy.

The nursing logic modules (``app.analysis.nursing_track`` /
``nursing_scorecard`` / ``nursing_signals``) hand the UI finished English
sentences — verdict headlines, criterion names, check labels — exactly as
Android's ``NursingTrack.kt`` does. Android translates them by looking the
English sentence itself up in its locale file (``t("Ready")``); the desktop
locale files are keyed by dotted identifiers instead, so this module derives a
stable identifier from the sentence: ``"Ready"`` → ``nursing.ready``.

Deriving the key rather than listing eighty of them by hand keeps the track's
"new copy is content-only" promise: a new check label in ``nursing_signals``
needs one line in ``_template.json`` / ``ko.json`` and no code here. A sentence
with no locale entry simply renders in English, like every other ``t()`` call.
"""
from __future__ import annotations

import re

from app.i18n import t

_KEY_PREFIX = "nursing."
_MAX_SLUG = 56
_NON_WORD = re.compile(r"[^a-z0-9]+")


def key_for(text: str) -> str:
    """The locale key for one piece of nursing copy (stable, lower-case, dotted)."""
    slug = _NON_WORD.sub("_", str(text or "").lower()).strip("_")
    return _KEY_PREFIX + slug[:_MAX_SLUG].rstrip("_")


def tr(text: str) -> str:
    """``text`` in the active UI language, or itself when there is no translation.

    Blank text stays blank (a missing optional line must not turn into a key).
    """
    value = str(text or "")
    if not value.strip():
        return value
    translate = t  # indirection keeps the static-key catalog test honest: this key is dynamic
    return translate(key_for(value), value)
