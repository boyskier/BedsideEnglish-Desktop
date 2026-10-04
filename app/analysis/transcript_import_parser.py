"""LOG-19 — parse a conversation the learner pasted in from another app.

Port of Android `analysis/TranscriptImportParser.kt`.

Turns pasted text (ChatGPT/Gemini live mode, a notes app, a share-sheet dump)
into the same turn shape the live session pipeline produces, so an imported
conversation runs through the exact same analysis/SRS path as a real session.

**Role naming differs from the Kotlin on purpose.** Android's live plumbing tags
learner turns ``"doctor"``/``"patient"`` and `SessionMapper` rewrites them to
``"user"``/``"model"`` at the analysis boundary. The desktop has no such
indirection - `app/voice/*` writes ``"user"``/``"patient"`` directly - so this
port emits the desktop's own convention. Copying Kotlin's literals here would
produce turns that `finalize_session` and every scorer silently skip.

Three layers, tried in order, because real pasted text almost never arrives
pre-labelled:

1. **Inline prefixes** - ``You:`` / ``AI:`` and friends, text on the same line.
   This is what a learner produces when they hand-label a transcript.
2. **Standalone speaker markers** - a line that is *only* ``You said:`` or
   ``ChatGPT said:``, with the text on the following lines. This is exactly what
   copying out of the ChatGPT web UI produces, and it is the most common real
   paste. Layer 1 alone mangles it: ``"you said:"`` does not start with
   ``"you:"``, so every marker gets swallowed into the previous turn as if the
   learner had said the words "You said".
3. **Speaker-less alternation** - no labels at all, so turns split on blank
   lines (falling back to one turn per line) and roles alternate. This one is a
   guess, which is why the caller exposes a toggle rather than deciding silently.
"""
from __future__ import annotations

import re

LEARNER_FIRST = "learner_first"
OTHER_FIRST = "other_first"

#: Desktop transcript role for the learner's own turns.
LEARNER_ROLE = "user"
#: Desktop transcript role for the other party.
OTHER_ROLE = "patient"

_LEARNER_PREFIXES = (
    "you:", "me:", "doctor:", "learner:", "student:", "candidate:", "user:",
)
_OTHER_PREFIXES = (
    "ai:", "assistant:", "patient:", "chatgpt:", "gpt:", "gemini:",
    "interviewer:", "bot:", "model:",
)

# Whole-line markers, matched after an optional trailing colon is removed: the
# ChatGPT web UI copies "You said:", while some exports and accessibility dumps
# drop the colon and leave a bare "ChatGPT". Only exact whole-line matches count,
# so an ordinary sentence merely beginning with one of these words stays text.
_LEARNER_MARKERS = frozenset({"you said", "me", "you"})
_OTHER_MARKERS = frozenset({
    "chatgpt said", "gemini said", "claude said", "assistant said", "ai said",
    "chatgpt", "gemini", "claude", "assistant",
})

_BLANK_LINE_SPLIT = re.compile(r"\r?\n\s*\r?\n")


def _standalone_marker_role(lower_line: str) -> str | None:
    """The role a whole-line speaker marker names, or None for ordinary text."""
    stripped = lower_line[:-1].strip() if lower_line.endswith(":") else lower_line.strip()
    if not stripped:
        return None
    if stripped in _LEARNER_MARKERS:
        return LEARNER_ROLE
    if stripped in _OTHER_MARKERS:
        return OTHER_ROLE
    return None


def _parse_labelled(raw: str) -> tuple[list[dict], bool]:
    """Layers 1 + 2. Returns (turns, found_label).

    Unlabelled lines are appended onto whichever speaker's turn is currently
    open, so multi-line and multi-paragraph turns survive. Lines before the first
    recognized speaker are dropped - there is no speaker to attribute them to,
    and that is also what strips the conversation title the web UI puts above
    the first "You said:".
    """
    turns: list[dict] = []
    current_role: str | None = None
    found_label = False
    buffer: list[str] = []

    def flush() -> None:
        text = " ".join(buffer).strip()
        if text and current_role:
            turns.append({"role": current_role, "text": text})
        buffer.clear()

    for raw_line in raw.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        lower = line.lower()
        marker_role = _standalone_marker_role(lower)
        learner_prefix = next(
            (p for p in _LEARNER_PREFIXES if lower.startswith(p)), None
        )
        other_prefix = next(
            (p for p in _OTHER_PREFIXES if lower.startswith(p)), None
        )
        # Checked before the prefixes: "You said:" is not a "you:" prefix, so
        # without this branch it falls through to the continuation case and
        # corrupts the turn.
        if marker_role is not None:
            flush()
            found_label = True
            current_role = marker_role
        elif learner_prefix is not None:
            flush()
            found_label = True
            current_role = LEARNER_ROLE
            rest = line[len(learner_prefix):].strip()
            if rest:
                buffer.append(rest)
        elif other_prefix is not None:
            flush()
            found_label = True
            current_role = OTHER_ROLE
            rest = line[len(other_prefix):].strip()
            if rest:
                buffer.append(rest)
        elif current_role is not None:
            buffer.append(line)
        # else: no speaker recognized yet - drop preamble

    flush()
    return turns, found_label


def _parse_alternating(raw: str, speaker_order: str) -> list[dict]:
    """Layer 3.

    Blank-line-separated blocks are the turn boundary when the paste has any
    (the common case - chat UIs put a blank line between messages); otherwise
    every non-blank line becomes its own turn. Roles then alternate, which is
    right for a two-party conversation and wrong for anything else, hence the
    caller-facing toggle.

    Fewer than two units is not a conversation - a single pasted paragraph
    carries no evidence of who said it - so it yields nothing rather than being
    asserted to be the learner.
    """
    blocks = [
        " ".join(part.strip() for part in block.splitlines() if part.strip())
        for block in _BLANK_LINE_SPLIT.split(raw)
    ]
    blocks = [b for b in blocks if b]

    if len(blocks) >= 2:
        units = blocks
    else:
        units = [line.strip() for line in raw.splitlines() if line.strip()]
    if len(units) < 2:
        return []

    first_role = LEARNER_ROLE if speaker_order == LEARNER_FIRST else OTHER_ROLE
    second_role = OTHER_ROLE if first_role == LEARNER_ROLE else LEARNER_ROLE
    return [
        {"role": first_role if index % 2 == 0 else second_role, "text": text}
        for index, text in enumerate(units)
    ]


def parse(raw: str, speaker_order: str = LEARNER_FIRST) -> list[dict]:
    """Parse *raw* into ``[{"role": ..., "text": ...}, ...]``."""
    turns, found_label = _parse_labelled(raw or "")
    if found_label:
        return turns
    return _parse_alternating(raw or "", speaker_order)


def has_speaker_labels(raw: str) -> bool:
    """Whether *raw* carries speaker labels of any kind.

    When False, :func:`parse` had to guess who spoke first and the caller should
    offer the speaker-order toggle instead of hiding it.
    """
    return _parse_labelled(raw or "")[1]


def has_learner_turn(turns: list[dict]) -> bool:
    """True once :func:`parse` found at least one non-blank learner turn.

    That is the minimum the analysis path already requires, so callers can
    surface a friendly error before starting it.
    """
    return any(
        turn.get("role") == LEARNER_ROLE and str(turn.get("text") or "").strip()
        for turn in turns
    )
