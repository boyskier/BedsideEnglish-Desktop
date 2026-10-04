"""Cloze blanks in shared phrase/drill content — ledger LOG-02.

Port of Android ``analysis/PhraseBlanks.kt``.

A blank is the ``___`` run in the content under ``data/`` ("Hello, my name is
___.").  It is a slot the learner fills with their own words, so it is neither
speakable nor gradeable text and must never reach a downstream engine verbatim:

* TTS reads a literal underscore run out loud, or swallows the whole utterance,
  so the model audio the learner is asked to copy is wrong.  :func:`segments`
  splits the phrase at the blanks and the caller speaks the pieces with a real
  silence between them.
* The intelligibility comparator would treat ``___`` as a word the learner
  failed to say, and would flag the name/number/medication they actually put in
  the slot as an *added* meaning-critical item — a guaranteed
  ``CRITICAL_MISMATCH`` on every blanked phrase.  :func:`comparison_target`
  reduces the phrase to the fixed frame that is genuinely gradeable.

Deliberately deterministic and dependency-free, so both the UI (TTS) and the
analysis layer (judging) can use it.
"""
from __future__ import annotations

import re

#: Two or more underscores. A single ``_`` inside a word (``_note``) is not a slot.
_BLANK_RUN = re.compile(r"_{2,}")

#: Punctuation left dangling once the blank in front of it is gone (", a",
#: "-year-old", ".").  Java's ``\s`` is ASCII-only while Python's is
#: Unicode-aware, so the class is spelled out — otherwise a non-breaking space
#: after a blank would be eaten here and left in place on Android.
_ORPHANED_PUNCTUATION = re.compile(r"^[ \t\n\x0b\f\r,.;:!?/\\-]+")

_WHITESPACE = re.compile(r"[ \t\n\x0b\f\r]+")

#: Silence spoken in place of a blank, long enough to read as "your turn"
#: without dead air.
BLANK_PAUSE_MS = 550


def _is_letter_or_digit(char: str) -> bool:
    """Kotlin ``Char.isLetterOrDigit()``.

    ``str.isalnum()`` is not the same rule: it also accepts ``No``/``Nl``
    numerics (``½``, ``Ⅶ``) that ``Character.isDigit`` rejects, so a segment of
    nothing but "½" would survive here and be dropped on Android.
    """
    return char.isalpha() or char.isdecimal()


def has_blank(text: str) -> bool:
    return _BLANK_RUN.search(text) is not None


def segments(text: str) -> list[str]:
    """The speakable pieces of *text*, in order, with blanks (and the
    punctuation they stranded) removed.

    A phrase with no blank yields the single trimmed phrase, so callers can
    always drive TTS from this and get unchanged behaviour on ordinary
    sentences.
    """
    if not text.strip():
        return []
    if not has_blank(text):
        return [text.strip()]
    parts = _BLANK_RUN.split(text)
    cleaned = []
    for index, part in enumerate(parts):
        # Only a part that *follows* a blank can start with punctuation the
        # blank owned.
        if index != 0:
            part = _ORPHANED_PUNCTUATION.sub(" ", part)
        cleaned.append(_WHITESPACE.sub(" ", part).strip())
    return [part for part in cleaned if any(_is_letter_or_digit(c) for c in part)]


def speech_text(text: str) -> str:
    """One-utterance fallback for a speech engine that cannot insert a pause:
    the segments joined by a comma, which every TTS voice renders as a short
    break."""
    return ", ".join(segments(text))


def comparison_target(text: str) -> str:
    """The fixed frame to grade against — the words the learner is actually
    expected to produce.

    Terminal punctuation inside a segment is preserved, because the blind
    transcript the frame is compared with is punctuated too.
    """
    return " ".join(segments(text))


def described_for_prompt(text: str) -> str:
    """*text* with each blank spelled out for an LLM prompt, so a coaching model
    reads the slot as free learner content instead of trying to explain a row of
    underscores."""
    return _BLANK_RUN.sub("[the learner's own words]", text)
