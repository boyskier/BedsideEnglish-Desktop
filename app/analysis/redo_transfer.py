"""Say it again, then say it somewhere new — ledger LOG-06.

Port of Android ``analysis/RedoEngine.kt`` and ``analysis/TransferDrillEngine.kt``.

Together these replace the SRS loop's weakest moment: flipping a card and
grading yourself. Reading a correction is recognition; neither half of this file
lets the learner stop there.

* **Redo** (:func:`select_redo_targets`) runs on the feedback screen, while the
  mistake is still fresh: say the corrected form out loud, now. Selection is
  deterministic and deliberately stingy — a target that cannot work as one
  spoken breath (an empty side, a paragraph-length rewrite, a pair that
  normalizes to the same thing and so changes nothing audible) is dropped, and
  near-duplicates are collapsed so three slots never burn twice on one phrase.
* **Transfer** (:func:`build_transfer_prompt`) runs at review time: the learner
  is dropped into a small *new* situation and must produce one natural sentence
  using the corrected form. Memorising a fix and retrieving it in a fresh
  context are different skills, and only the second one survives a real ward.

The scenario frames are fixed and rotated by ``variant_index`` (callers pass the
item's seen-count), so every review of the same mistake gets a different
situation with no API call and no randomness.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Sequence

from app.analysis.error_identity import normalize

DEFAULT_MAX_TARGETS = 3

#: A corrected sentence longer than this many words is a rewrite, not a redo target.
MAX_TARGET_WORDS = 24

# ── communicative function ───────────────────────────────────────────────────
QUESTION = "QUESTION"
INSTRUCTION = "INSTRUCTION"
EMPATHY = "EMPATHY"
STATEMENT = "STATEMENT"

_INSTRUCTION_PREFIXES = (
    "please ", "take ", "do not ", "don't ", "you should ", "you need ",
)
_EMPATHY_MARKERS = ("sorry", "understand", "worried", "difficult", "concern")


@dataclass(frozen=True)
class RedoTarget:
    original: str
    corrected: str
    explanation: str = ""
    category: str = ""

    def as_dict(self) -> dict:
        return {
            "original": self.original,
            "corrected": self.corrected,
            "explanation": self.explanation,
            "category": self.category,
        }


@dataclass(frozen=True)
class TransferPrompt:
    #: Stable id of the chosen frame, for logging and tests.
    frame_id: str
    #: The situation the learner must respond to, read aloud to them.
    scenario: str
    #: What they must do with the target phrase.
    instruction: str
    target_phrase: str

    def as_dict(self) -> dict:
        return {
            "frame_id": self.frame_id,
            "scenario": self.scenario,
            "instruction": self.instruction,
            "target_phrase": self.target_phrase,
        }


# ── frame pools ──────────────────────────────────────────────────────────────
# Deliberately generic: any corrected sentence a clinical session can produce —
# a question to a patient, an instruction, an empathy line, a presentation
# phrase — must plausibly fit every frame in its pool.
CLINICAL_FRAMES: list[tuple[str, str]] = [
    ("worried_patient", "A worried patient looks at you and asks what is going on."),
    ("didnt_understand",
     "Your patient says: \"Sorry doctor, I didn't understand — could you say that again?\""),
    ("attending_one_liner", "Your attending stops you in the hallway: \"Quickly — one sentence.\""),
    ("nurse_phone", "A nurse calls you about this patient and waits for your instruction."),
    ("family_member", "The patient's daughter steps in and asks you to explain to her directly."),
    ("first_meeting", "You walk into the exam room and meet this patient for the first time."),
    ("end_of_visit", "The visit is ending; the patient reaches for the door and looks back at you."),
    ("anxious_call",
     "A patient calls the clinic after hours, clearly anxious, and asks you what to do."),
    ("interpreter_gone",
     "The interpreter just left, and now you must say it to the patient yourself, simply."),
    ("osce_examiner",
     "An OSCE examiner watches silently as the simulated patient waits for you to speak."),
]

EVERYDAY_FRAMES: list[tuple[str, str]] = [
    ("neighbor_hallway", "Your neighbor stops you in the hallway for a quick chat."),
    ("coworker_lunch", "A coworker at lunch asks what you were just talking about."),
    ("shop_counter", "You are at a counter and it is your turn to speak."),
    ("phone_followup", "You are on the phone and the other person says: \"Sorry, what was that?\""),
    ("new_acquaintance", "Someone you just met is making friendly small talk with you."),
    ("plan_change", "Plans just changed, and you need to tell your friend right away."),
]

_EVERYDAY_FUNCTION_FRAMES: dict[str, list[tuple[str, str]]] = {
    QUESTION: [
        ("everyday_information_gap",
         "You need this exact information to continue the conversation."),
        ("everyday_clarifying_question",
         "The other person left out one important detail. Ask for it naturally."),
    ],
    INSTRUCTION: [
        ("everyday_request", "The other person needs one clear request or next step."),
        ("everyday_plan", "A plan has changed. State the next action clearly."),
    ],
    EMPATHY: [
        ("everyday_support", "A friend has just shared a concern and waits for your response."),
        ("everyday_reassure", "The other person looks uncertain. Respond supportively."),
    ],
    STATEMENT: EVERYDAY_FRAMES,
}

_CLINICAL_FUNCTION_FRAMES: dict[str, list[tuple[str, str]]] = {
    QUESTION: [
        ("clinical_history_gap",
         "A patient is in front of you and this information is still missing."),
        ("clinical_safety_check",
         "Before proceeding, ask the patient this safety-relevant question."),
    ],
    INSTRUCTION: [
        ("clinical_next_step", "The patient needs one unambiguous next step before leaving."),
        ("clinical_teach_back",
         "Give the instruction clearly, then imagine asking the patient to repeat it back."),
    ],
    EMPATHY: [
        ("clinical_empathy",
         "The patient has just expressed fear or frustration. Respond before continuing."),
        ("clinical_acknowledge", "Acknowledge the patient's concern in one natural sentence."),
    ],
    STATEMENT: CLINICAL_FRAMES,
}


# ── redo ─────────────────────────────────────────────────────────────────────
def select_redo_targets(
    candidates: Sequence[RedoTarget],
    max_targets: int = DEFAULT_MAX_TARGETS,
) -> list[RedoTarget]:
    """Which of a session's corrections are worth saying out loud right now.

    The analysis' own importance order is preserved — this only filters, it never
    reorders. Note the cap is checked *before* each candidate, so a
    ``max_targets`` of zero or less returns nothing.
    """
    out: list[RedoTarget] = []
    seen_keys: set[str] = set()
    for candidate in candidates:
        if len(out) >= max_targets:
            break
        original = candidate.original.strip()
        corrected = candidate.corrected.strip()
        if not original or not corrected:
            continue

        key = normalize(corrected)
        if not key or key in seen_keys:
            continue
        # The redo must change something audible: identical normalized forms are
        # no-ops, and asking a learner to re-say the same sounds teaches nothing.
        if key == normalize(original):
            continue
        if len(key.split(" ")) > MAX_TARGET_WORDS:
            continue

        seen_keys.add(key)
        out.append(replace(candidate, original=original, corrected=corrected))
    return out


# ── transfer ─────────────────────────────────────────────────────────────────
def communicative_function(text: str) -> str:
    """What the corrected sentence *does*, so the situation can call for it.

    Tested in order: a question mark wins, then an imperative opener, then an
    empathy marker anywhere in the sentence, else a plain statement.
    """
    normalized = (text or "").strip().lower()
    if normalized.endswith("?"):
        return QUESTION
    if any(normalized.startswith(prefix) for prefix in _INSTRUCTION_PREFIXES):
        return INSTRUCTION
    if any(marker in normalized for marker in _EMPATHY_MARKERS):
        return EMPATHY
    return STATEMENT


def function_frames(domain: str, function: str) -> list[tuple[str, str]]:
    """The frame pool for one domain and function.

    Only the exact string ``everyday`` selects the everyday pool; anything else,
    including ``survival``, stays clinical. That is Kotlin's test and is kept —
    the two apps must offer the same situation for the same card.
    """
    everyday = (domain or "").strip().lower() == "everyday"
    table = _EVERYDAY_FUNCTION_FRAMES if everyday else _CLINICAL_FUNCTION_FRAMES
    return table.get(function, table[STATEMENT])


def build_transfer_prompt(
    corrected: str,
    domain: str = "clinical",
    variant_index: int = 0,
    category: str = "",
    pattern_id: str = "",
) -> TransferPrompt:
    """One spoken transfer challenge for a corrected form.

    ``variant_index`` rotates the pool, so repeated reviews of the same mistake
    land in different situations. The double modulo keeps a negative index in
    range rather than raising, matching Kotlin.
    """
    function = communicative_function(corrected)
    pool = function_frames(domain, function)
    index = ((variant_index % len(pool)) + len(pool)) % len(pool)
    frame_id, scenario = pool[index]
    target = (corrected or "").strip()
    # Kotlin's `patternId.ifBlank { category }.takeIf { it.isNotBlank() }`: the
    # pattern wins when it has any non-blank content, otherwise the category, and
    # a blank result adds no cue at all. The surviving value is appended *raw*,
    # so a padded pattern id keeps its padding.
    if (pattern_id or "").strip():
        rule_cue = pattern_id
    elif (category or "").strip():
        rule_cue = category
    else:
        rule_cue = ""
    instruction = f'Respond out loud in this situation. Preserve the reusable form: "{target}"'
    if rule_cue:
        instruction += f" (focus: {rule_cue})"
    return TransferPrompt(
        frame_id=frame_id,
        scenario=scenario,
        instruction=instruction,
        target_phrase=target,
    )
