"""Perception → articulation → controlled production → transfer — ledger LOG-33.

Port of Android ``analysis/PronunciationDrillBuilder.kt``.

The order is the point.  Telling a learner to "say it again, more clearly" asks
them to self-monitor a contrast they may not be able to *hear* yet, which is why
the first stage — when the pattern has a clean minimal pair — is a perception
quiz rather than a repetition.  Only then does the drill move to a mouth cue,
the bare target, a carrier phrase, and finally a sentence where attention is on
meaning and the target has to survive anyway.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from app.analysis import pronunciation_evidence_policy as evidence_policy

#: Pattern → the contrast read out at the perception stage.
_CONTRASTS = {
    "r_l": "right, light",
    "f_p": "fan, pan",
    "th": "thin, tin; this, dis",
    "final_consonant": "cap, cab",
    "consonant_cluster": "ask, asked",
    "inserted_vowel": "school, not suh-cool",
    "vowel": "ship, sheep",
}

#: Pattern → what to do with the mouth. Covers more patterns than
#: :data:`_CONTRASTS` because prosody (stress, rhythm, intonation) has a cue but
#: no minimal pair to quiz on.
_MOUTH_CUES = {
    "r_l": "For /l/, touch the tongue tip behind the upper teeth. For /r/, keep it back.",
    "f_p": "For /f/, keep air flowing between the lower lip and upper teeth; /p/ is one burst.",
    "th": "Place the tongue tip lightly between the teeth and let air pass.",
    "final_consonant": "Finish the last consonant without adding an extra vowel.",
    "consonant_cluster": "Keep every consonant; slow down first, then reconnect them.",
    "inserted_vowel": "Move directly between consonants without adding an extra uh sound.",
    "word_stress": "Make one syllable longer, clearer, and slightly louder than the others.",
    "sentence_stress": "Stress the meaning-critical word and reduce less important words.",
    "rhythm": "Keep stressed beats clear and compress the unstressed syllables between them.",
    "intonation": "Use pitch movement to mark whether you are asking, checking, or stating.",
    "linking_reduction": "Connect word boundaries smoothly without deleting the key consonant.",
    "vowel": "Hold the target vowel steady before adding the surrounding consonants.",
}

#: Kotlin's `Regex("^[A-Za-z]+$").matches(s)` requires the whole input, so a
#: trailing newline fails there. `fullmatch` without anchors is the same rule;
#: keeping the `$` would make Python accept "abc\n" and the two would disagree.
_SINGLE_WORD = re.compile(r"[A-Za-z]+")


@dataclass(frozen=True)
class PronunciationDrillStage:
    label: str
    text: str
    instruction: str = ""
    #: When present, the UI can run a perception-discrimination quiz (play one
    #: word, learner picks which they heard) before asking for production.
    #: Perception drives production: a learner who cannot hear the contrast
    #: cannot self-monitor it. None when the pattern has no clean minimal pair.
    minimal_pair: tuple[str, str] | None = None


def minimal_pair_of(contrast: str) -> tuple[str, str] | None:
    """A clean two-single-word minimal pair from a contrast string, or None.

    ``"right, light"`` → ``("right", "light")``;
    ``"thin, tin; this, dis"`` → ``("thin", "tin")`` (only the first pair);
    ``"school, not suh-cool"`` → None — the second side is a description, not a
    word, and quizzing on it would ask the learner to pick between a word and a
    sentence.
    """
    first_pair = contrast.split(";")[0]
    words = [part.strip() for part in first_pair.split(",")]
    words = [word for word in words if word]
    if len(words) < 2:
        return None
    left, right = words[0], words[1]
    if not _SINGLE_WORD.fullmatch(left) or not _SINGLE_WORD.fullmatch(right):
        return None
    if left.lower() == right.lower():
        return None
    return left, right


def build(target: str, category: str, domain: str) -> list[PronunciationDrillStage]:
    """The staged drill for one finding. Empty when there is no target to drill."""
    clean = target.strip()
    if not clean.strip():
        return []
    pattern = evidence_policy.pattern(category)
    stages: list[PronunciationDrillStage] = []
    contrast = _CONTRASTS.get(pattern)
    if contrast is not None:
        stages.append(
            PronunciationDrillStage(
                "Hear the contrast",
                contrast,
                "Listen first. Identify which side contains the sound you need before repeating.",
                minimal_pair=minimal_pair_of(contrast),
            )
        )
    cue = _MOUTH_CUES.get(pattern)
    if cue is not None:
        stages.append(PronunciationDrillStage("Mouth or stress cue", clean, cue))
    stages.append(
        PronunciationDrillStage(
            "Target",
            clean,
            "Say it slowly once, then at a natural speed without changing the key sound or stress.",
        )
    )
    stages.append(
        PronunciationDrillStage(
            "Carrier phrase",
            f"Please confirm the term: {clean}.",
            "Keep the target clear inside a short phrase.",
        )
    )
    stages.append(
        PronunciationDrillStage(
            "New context",
            (
                f"I want to clarify the clinical term {clean}."
                if domain.lower() == "clinical"
                else f"I want to make the word {clean} clear."
            ),
            "Say the whole sentence naturally. Preserve the target while shifting "
            "attention to meaning.",
        )
    )
    seen: set[tuple[str, str]] = set()
    out: list[PronunciationDrillStage] = []
    for stage in stages:
        key = (stage.label, stage.text.lower())
        if key in seen:
            continue
        seen.add(key)
        out.append(stage)
    return out
