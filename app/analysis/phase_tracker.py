"""Deterministic interview-phase tracker backed by shared coverage rules."""
from __future__ import annotations

from dataclasses import dataclass

from app.analysis.coverage import CoverageTracker, domain_phase
from app.analysis.interview_rules import kw_hit


@dataclass(frozen=True)
class RescueHint:
    """One deterministic "what could I ask next?" suggestion.

    The phase it belongs to, the question, and why it is being offered:
    ``follow_up`` (the patient just raised it), ``continue`` (next area in
    order), or ``catch_up`` (an earlier area that was skipped).
    """

    category: str
    question: str
    reason: str = "continue"
    domain_key: str = ""


#: Shown when every applicable history area is resolved and only closing is left.
WRAP_UP_HINT = RescueHint(
    category="Wrap up",
    question="Before we finish — is there anything else you'd like to mention?",
    reason="continue",
    domain_key="summary_closing",
)


def _kw_hit(text: str, keyword: str) -> bool:
    """Compatibility wrapper for the original public test/helper surface."""
    return kw_hit(text, keyword, respect_negation=True)


_LEGACY_ITEM_BY_DOMAIN = {
    "opening": ("phase_0",),
    "onset_duration": ("1_onset",),
    "location": ("1_location",),
    "severity": ("1_severity",),
    "radiation": ("1_radiation",),
    "character": ("1_character",),
    "aggravating": ("1_exacerbating",),
    "relieving": ("1_relieving",),
    "aggravating_relieving": ("1_exacerbating", "1_relieving"),
    "progression": ("1_progression",),
    "associated_symptoms": ("1_associated",),
    "pmh": ("phase_2",),
    "medications": ("3_meds",),
    "allergies": ("3_allergy",),
    "smoking": ("4_smoke",),
    "alcohol": ("4_alcohol",),
    "substances": ("4_substances",),
    "living_work": ("4_living_work",),
    "family_hx": ("4_family",),
    "social_hx": ("4_smoke", "4_alcohol"),
    "ideas": ("4_ideas",),
    "concerns": ("4_concerns",),
    "expectations": ("4_expectations",),
    "summary_closing": ("4_close",),
}

_DOMAIN_BY_LEGACY_ITEM = {
    "phase_0": "opening",
    "1_onset": "onset_duration",
    "1_location": "location",
    "1_severity": "severity",
    "1_radiation": "radiation",
    "1_character": "character",
    "1_exacerbating": "aggravating",
    "1_relieving": "relieving",
    "1_progression": "progression",
    "1_associated": "associated_symptoms",
    "phase_2": "pmh",
    "3_meds": "medications",
    "3_allergy": "allergies",
    "4_smoke": "smoking",
    "4_alcohol": "alcohol",
    "4_substances": "substances",
    "4_living_work": "living_work",
    "4_family": "family_hx",
    "4_ideas": "ideas",
    "4_concerns": "concerns",
    "4_expectations": "expectations",
    "4_close": "summary_closing",
}

_PHASE_LABELS = {
    0: "Start",
    1: "HPI",
    2: "PMH",
    3: "Meds & allergies",
    4: "Social / patient perspective",
}

_COMPLETION_THRESHOLD = {0: 1, 1: 3, 2: 1, 3: 2, 4: 2}


class InterviewPhaseTracker:
    """Track phase evidence without prerequisites or exact-sentence gates.

    Any confidently recognised later-phase intent advances ``current_phase``
    immediately.  Earlier phases retain their own evidence state, so a jump to
    medications does not falsely claim that initiation/HPI/PMH were detected.
    """

    def __init__(self, case: dict | None = None):
        self.case = case or {}
        chief = self.case.get("chief_complaint", "the symptoms")
        chief = chief.split(" for ")[0].split(" since ")[0].strip()
        coverage_case = dict(self.case)
        coverage_case.setdefault("chief_complaint", chief)
        self.coverage = CoverageTracker(case=coverage_case)
        self.asked_items: set[str] = set()
        self.current_phase: int = 0

        # Retained for compatibility and for concise generic fallback hints.
        self.PHASES = {
            0: {
                "name": "Initiation",
                "keywords": ["brings you in", "brought you here", "how can i help"],
                "hints": ["What brings you in today?"],
            },
            1: {
                "name": "HPI (History of Present Illness)",
                "subitems": {
                    "onset": {"kw": ["start", "begin", "how long", "come on"],
                              "hint": f"When did {chief} start?"},
                    "location": {"kw": ["where", "location", "point"],
                                 "hint": f"Where exactly do you feel {chief}?"},
                    "character": {"kw": ["describe", "feel like", "sharp", "dull"],
                                  "hint": f"Can you describe what {chief} feels like?"},
                    "severity": {"kw": ["scale", "rate", "how bad", "out of ten"],
                                 "hint": "On a scale of 1 to 10, how bad is it?"},
                    "radiation": {"kw": ["radiate", "spread", "travel"],
                                  "hint": f"Does {chief} move or spread anywhere?"},
                    "exacerbating": {"kw": ["worse", "trigger", "aggravate"],
                                     "hint": "Does anything make it worse?"},
                    "relieving": {"kw": ["better", "relieve", "ease"],
                                  "hint": "Does anything make it better?"},
                    "progression": {"kw": ["constant", "come and go", "getting worse"],
                                    "hint": "Is it constant, or does it come and go?"},
                    "associated": {"kw": ["other symptoms", "anything else", "nausea"],
                                   "hint": "Have you noticed any other symptoms with it?"},
                },
            },
            2: {
                "name": "Past Medical History",
                "keywords": ["medical history", "conditions", "diagnosed", "operation"],
                "hints": ["Do you have any medical conditions I should know about?"],
            },
            3: {
                "name": "Medications & Allergies",
                "subitems": {
                    "meds": {"kw": ["medication", "medicine", "taking", "regularly"],
                             "hint": "Are you taking any medications at the moment?"},
                    "allergy": {"kw": ["allergy", "reaction", "sensitivity"],
                                "hint": "Do you have any allergies, especially to medicines?"},
                },
            },
            4: {
                "name": "Social & Family History",
                "subitems": {
                    "smoke": {"kw": ["smoke", "cigarette", "tobacco", "vape"],
                              "hint": "Do you smoke or vape?"},
                    "alcohol": {"kw": ["alcohol", "beer", "wine"],
                                "hint": "Do you drink alcohol?"},
                    "family": {"kw": ["family history", "run in your family"],
                               "hint": "Are there any major illnesses in your family?"},
                },
            },
        }

    def _sync_legacy_items(self) -> None:
        for key in self.coverage.covered:
            self.asked_items.update(_LEGACY_ITEM_BY_DOMAIN.get(key, ()))

    def _sync_injected_legacy_items(self) -> None:
        """Keep direct asked_items mutation working for older callers/tests."""
        for item in self.asked_items:
            key = _DOMAIN_BY_LEGACY_ITEM.get(item)
            if key:
                self.coverage.covered.add(key)
        observed = [
            domain_phase(domain) for domain in self.coverage.domains
            if domain.get("key") in self.coverage.resolved
        ]
        if observed:
            self.coverage.furthest_phase = max(
                self.coverage.furthest_phase, self.current_phase, max(observed)
            )

    def update_from_turn(self, text: str) -> set[str]:
        """Consume one learner transcript and return newly recognised domains."""
        new = self.coverage.update(text)
        self._sync_legacy_items()
        self.current_phase = max(self.current_phase, self.coverage.furthest_phase)
        return new

    def update_from_patient_turn(self, text: str) -> set[str]:
        """Use a clear patient answer to corroborate garbled learner ASR."""
        new = self.coverage.note_patient_turn(text)
        self.current_phase = max(self.current_phase, self.coverage.furthest_phase)
        return new

    def phase_progress(self, phase: int) -> dict:
        """Return independent evidence/completion state for one UI phase."""
        all_keys = {
            d.get("key", "") for d in self.coverage.domains
            if domain_phase(d) == phase and self.coverage._is_applicable(d)
            and d.get("core", True)
        }
        resolved = all_keys & self.coverage.resolved
        threshold = min(len(all_keys), _COMPLETION_THRESHOLD.get(phase, 1))
        complete = bool(threshold and len(resolved) >= threshold)
        if phase == self.current_phase:
            status = "active"
        elif phase < self.current_phase:
            status = "completed" if complete else ("visited" if resolved else "skipped")
        else:
            status = "not_started"
        return {
            "status": status,
            "covered": len(resolved),
            "total": len(all_keys),
            "complete": complete,
        }

    def get_rescue_hint_parts(self) -> "RescueHint":
        """The same hint as :meth:`get_rescue_hint`, kept split into its two parts.

        The UI fills the typing box with :attr:`RescueHint.question` alone and
        shows :attr:`RescueHint.category` as a separate label — the category is
        context for the learner, never something they should send to the patient.
        """
        self._sync_injected_legacy_items()
        hint = self.coverage.next_hint()
        if hint is None:
            return WRAP_UP_HINT
        questions = hint.get("questions") or [""]
        return RescueHint(
            category=_PHASE_LABELS.get(hint.get("_hint_phase", 1), "Next"),
            question=questions[0],
            reason=hint.get("_hint_reason", "continue"),
            domain_key=hint.get("key", ""),
        )

    def get_rescue_hint_options(self, limit: int = 3) -> list["RescueHint"]:
        """A short menu of things worth asking next rather than a single guess.

        The rules are far better at narrowing the field to a few open areas than
        at picking the one the learner wants, so committing to a single
        suggestion throws away most of what they know and makes every mis-rank
        feel like a failure. Each option carries the reason it is offered, which
        the UI shows as a grouping label ("the patient just mentioned this" /
        "next in order" / "you may have skipped this").
        """
        self._sync_injected_legacy_items()
        options: list[RescueHint] = []
        for hint in self.coverage.hint_options(limit):
            question = ((hint.get("questions") or [""])[0] or "").strip()
            if not question:
                continue
            options.append(RescueHint(
                category=_PHASE_LABELS.get(hint.get("_hint_phase", 1), "Next"),
                question=question,
                reason=hint.get("_hint_reason", "continue"),
                domain_key=hint.get("key", ""),
            ))
        return options or [WRAP_UP_HINT]

    def get_rescue_hint(self) -> str:
        """Legacy single-string form, kept for the callers that render it directly."""
        parts = self.get_rescue_hint_parts()
        return f"💡 {parts.category}: {parts.question}"
