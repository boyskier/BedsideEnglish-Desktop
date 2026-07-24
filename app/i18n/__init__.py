"""Lightweight UI localization (Phase 0).

Design goals
------------
* **Zero risk to English.** Every call site passes its English text as the
  ``default`` argument. If a locale file (or a single key) is missing, the
  English default is shown. Translation JSONs are therefore pure *overrides* —
  never a complete mirror that could silently drift out of sync.
* **No new dependencies, no network, no DB coupling.** The active language is a
  plain string set once at startup (and again on a live switch).
* **Incremental adoption.** Strings can be wrapped in ``t()`` one screen at a
  time; anything still hard-coded keeps working untouched.

Usage
-----
    from app.i18n import t
    tk.Label(text=t("onboarding.title", "Welcome to MedVoiceTrainer"))
    label = t("session.left", "{n} minutes left", n=5)

Locale files live in ``app/i18n/locales/<code>.json`` as a flat
``{"key": "translated string"}`` map. Keys starting with ``_`` (e.g. ``_meta``)
are ignored at runtime and used only for translator bookkeeping.
"""
from __future__ import annotations

import json
import os
import sys

_DEFAULT_LANG = "en"
_current_lang = _DEFAULT_LANG
_translations: dict[str, str] = {}
# Cache of code -> loaded override map, so switching back and forth is cheap and
# a missing/broken file is only read once.
_cache: dict[str, dict[str, str]] = {}


def _locales_dir() -> str:
    """Directory holding ``<code>.json`` files, PyInstaller-aware.

    When frozen, the locales folder is bundled at ``<_MEIPASS>/locales`` (see
    MedVoiceTrainer.spec ``datas``). In dev it sits next to this package.
    """
    if getattr(sys, "frozen", False):
        return os.path.join(getattr(sys, "_MEIPASS", ""), "locales")
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "locales")


def _load(code: str) -> dict[str, str]:
    """Load and cache the override map for ``code`` (empty on any error)."""
    if code in _cache:
        return _cache[code]
    data: dict[str, str] = {}
    path = os.path.join(_locales_dir(), f"{code}.json")
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw, dict):
            # Skip bookkeeping keys (``_meta``) and blank values: a translator
            # may leave a key empty as "not done yet" — that must fall back to
            # the English default, never render as an empty string.
            data = {
                k: v for k, v in raw.items()
                if isinstance(v, str) and v.strip() and not k.startswith("_")
            }
    except (OSError, ValueError):
        data = {}
    _cache[code] = data
    return data


def set_language(code: str) -> None:
    """Activate ``code`` for all subsequent ``t()`` calls.

    Unknown codes (or English) fall back to the built-in English defaults.
    """
    global _current_lang, _translations
    code = (code or _DEFAULT_LANG).strip()
    if code == _DEFAULT_LANG:
        _current_lang = _DEFAULT_LANG
        _translations = {}
        return
    _current_lang = code
    _translations = _load(code)


def get_language() -> str:
    return _current_lang


def available_languages() -> list[str]:
    """Codes that actually have a locale file on disk, plus English."""
    langs = {_DEFAULT_LANG}
    try:
        for name in os.listdir(_locales_dir()):
            # Files starting with "_" (e.g. _template.json) are translator aids,
            # not selectable languages.
            if name.endswith(".json") and not name.startswith("_"):
                langs.add(name[:-5])
    except OSError:
        pass
    return sorted(langs)


def t(key: str, default: str, **kwargs) -> str:
    """Translate ``key`` to the active language, falling back to ``default``.

    ``default`` is the canonical English string and the single source of truth —
    it always renders when the active language is English, when no override
    exists, or when interpolating an override fails.
    """
    text = default
    if _current_lang != _DEFAULT_LANG:
        text = _translations.get(key, default)
    if kwargs:
        try:
            return text.format(**kwargs)
        except (KeyError, IndexError, ValueError):
            # A malformed override must never crash the UI: fall back to the
            # English default, and if even that can't format, return it raw.
            try:
                return default.format(**kwargs)
            except (KeyError, IndexError, ValueError):
                return default
    return text


def init_from_settings(get_setting) -> str:
    """Pick the startup UI language from saved settings and activate it.

    Order of preference:
      1. an explicit ``ui_language`` the user chose,
      2. otherwise English.

    ``get_setting`` is injected so this module never imports the DB layer —
    keeping it dependency-light and trivially unit-testable.
    """
    avail = set(available_languages())
    ui = (get_setting("ui_language", "") or "").strip()
    if ui not in avail:
        ui = _DEFAULT_LANG
    set_language(ui)
    return ui


def reset_for_tests(code: str = _DEFAULT_LANG) -> None:
    """Clear cached state — test helper only."""
    _cache.clear()
    set_language(code)
