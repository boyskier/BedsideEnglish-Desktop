"""LOG-12 — beginner "spoon-feeding" scaffold for Foundations / coaching_mode cases.

Port of Android `analysis/GuidedCueEngine.kt`.

A total-beginner learner freezes in front of an open mic because three loads hit
at once - what to ask, how to say it, and listening in real time. This engine
removes the middle load: given the case's learning objectives, the live coverage
map, and how many times the learner has already *produced* each objective, it
decides the single next thing to prompt and how much to reveal.

The reveal fades on purpose ("I do -> we do -> you do") so the cue never becomes
a permanent crutch:

  * ``FULL``      - the whole model sentence ("When did it start?")
  * ``CLOZE``     - a blanked sentence the learner completes ("When did _____?")
  * ``OBJECTIVE`` - only the English communicative goal ("Ask about onset")
  * ``NONE``      - no cue; the learner is expected to stand on their own

Pure logic. The caller supplies the persisted per-skill success count via
*success_count_for*; this module never touches storage.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable

FULL = "full"
CLOZE = "cloze"
OBJECTIVE = "objective"
NONE = "none"

_NON_ALNUM = re.compile(r"[^a-z0-9]+")
_WHITESPACE = re.compile(r"\s+")


@dataclass(frozen=True)
class GuidedCue:
    #: The exact learning-objective string this cue scaffolds (also the coverage-map key).
    objective: str
    stage: str
    #: The full model sentence the learner should aim to say - always populated for TTS.
    model_phrase: str
    #: What to render for *stage*: the sentence, a cloze blank, or the objective.
    display_phrase: str


def stage_for_success_count(count: int) -> str:
    """Successes needed to leave each stage.

    Two reps at FULL cements the chunk; two more at CLOZE forces recall of the
    content words; two more with only the communicative goal forces full
    production; after that the scaffold is gone. Deliberately gentle - this is
    the beginner on-ramp, not a test.
    """
    if count <= 1:
        return FULL
    if count <= 3:
        return CLOZE
    if count <= 5:
        return OBJECTIVE
    return NONE


def skill_key_for(objective: str) -> str:
    """Stable per-skill key so the fade counter follows a communicative skill
    across different cases (greeting in found_001 and found_004 share a counter).
    """
    return _NON_ALNUM.sub("_", (objective or "").lower()).strip("_")[:80]


def is_coaching_case(case_data: dict | None) -> bool:
    """True when a case opts into guided coaching (the Foundations authoring flag)."""
    if not isinstance(case_data, dict):
        return False
    return bool(case_data.get("coaching_mode", False))


def cloze_of(phrase: str) -> str:
    """Turn a model sentence into a cloze the learner completes.

    Keeps the leading (function) words, blanks the trailing content, preserves
    terminal punctuation: "When did it start?" -> "When did _____?".
    """
    trimmed = (phrase or "").strip()
    trailing = ""
    index = len(trimmed)
    while index > 0 and trimmed[index - 1] in "?.!":
        index -= 1
    trailing = trimmed[index:]
    core = trimmed[:index].strip()
    words = [w for w in _WHITESPACE.split(core) if w]
    if len(words) <= 1:
        return f"_____{trailing}"
    keep = max(len(words) // 2, 1)
    return " ".join(words[:keep]) + " _____" + trailing


def _tokens(text: str) -> set[str]:
    return {
        token
        for token in _NON_ALNUM.split((text or "").lower())
        if len(token) > 2
    }


def _objectives_in_order(case_data: dict, coverage: dict) -> list[str]:
    raw = case_data.get("learning_objectives")
    if isinstance(raw, list) and raw:
        return [str(item) for item in raw if str(item or "").strip()]
    return list(coverage.keys())


def _phrase_for(case_data: dict, objective: str, objective_index: int) -> str | None:
    """Resolve the model phrase for *objective*.

    Authoring order of preference:
      1. an explicit ``objective_cues`` entry (``{objective, say}``) -
         authoritative, matched by exact text or normalized skill key;
      2. the ``suggested_questions`` list - the question whose words best overlap
         the objective, falling back to the index-aligned question when nothing
         overlaps.

    Returns None when the case gives nothing usable; that objective gets no cue.
    """
    cues = case_data.get("objective_cues")
    if isinstance(cues, list):
        wanted_key = skill_key_for(objective)
        for cue in cues:
            if not isinstance(cue, dict):
                continue
            cue_objective = str(cue.get("objective") or "")
            if cue_objective == objective or skill_key_for(cue_objective) == wanted_key:
                say = str(cue.get("say") or "").strip()
                if say:
                    return say

    raw_questions = case_data.get("suggested_questions")
    if not isinstance(raw_questions, list):
        return None
    questions = [str(q).strip() for q in raw_questions if str(q or "").strip()]
    if not questions:
        return None

    objective_tokens = _tokens(objective)
    best = max(questions, key=lambda q: len(_tokens(q) & objective_tokens))
    best_score = len(_tokens(best) & objective_tokens)
    if best_score > 0:
        return best
    return questions[min(max(objective_index, 0), len(questions) - 1)]


def next_cue(
    case_data: dict | None,
    coverage: dict | None,
    success_count_for: Callable[[str], int],
) -> GuidedCue | None:
    """The single cue to show right now, or None when there is nothing to scaffold.

    None means: every objective covered, the next uncovered objective has no
    authored/derivable phrase, or the learner has graduated that objective.
    Callers render at most one card.
    """
    if not isinstance(case_data, dict):
        return None
    coverage = coverage if isinstance(coverage, dict) else {}

    objectives = _objectives_in_order(case_data, coverage)
    if not objectives:
        return None

    next_index = next(
        (i for i, obj in enumerate(objectives) if coverage.get(obj) is not True),
        -1,
    )
    if next_index < 0:
        return None  # everything covered
    objective = objectives[next_index]

    stage = stage_for_success_count(success_count_for(objective))
    if stage == NONE:
        return None  # learner has graduated this skill

    model_phrase = _phrase_for(case_data, objective, next_index)
    if model_phrase is None:
        return None

    if stage == FULL:
        display = model_phrase
    elif stage == CLOZE:
        display = cloze_of(model_phrase)
    else:
        display = objective

    return GuidedCue(
        objective=objective,
        stage=stage,
        model_phrase=model_phrase,
        display_phrase=display,
    )
