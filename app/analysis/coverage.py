"""
Rule-based history-coverage tracking — no API calls.

Drives the encounter navigation aids:
- the open-book panel's live "what to ask" checklist,
- the unified "Help me continue" button,
- the five-stage interview progress bar,
- the guided-script fallback when a case ships no script of its own.

Matching uses shared flexible intent rules rather than exact model sentences.
Patient-answer corroboration supplies a deterministic ASR safety net: if the
learner question is garbled but the patient clearly says "I take metformin",
medications are treated as resolved without pretending the learner transcript
itself was recognised.
"""
from __future__ import annotations

import json

import config
from app.analysis.interview_rules import (
    DOMAIN_PATTERNS,
    kw_hit,
    normalize_transcript,
    patient_domain_evidence,
    student_domain_hit,
)


# Compatibility name used by older tests/imports.  The actual rule table is
# shared with InterviewPhaseTracker.
_RE_PATTERNS = DOMAIN_PATTERNS


_PHASE_BY_KEY = {
    "opening": 0,
    "onset_duration": 1,
    "location": 1,
    "character": 1,
    "severity": 1,
    "radiation": 1,
    "aggravating": 1,
    "relieving": 1,
    "aggravating_relieving": 1,
    "progression": 1,
    "associated_symptoms": 1,
    "pmh": 2,
    "medications": 3,
    "allergies": 3,
    "smoking": 4,
    "alcohol": 4,
    "substances": 4,
    "living_work": 4,
    "family_hx": 4,
    "social_hx": 4,
    "ideas": 4,
    "concerns": 4,
    "expectations": 4,
    "summary_closing": 4,
}


def domain_phase(domain: dict) -> int:
    """Return the five-stage UI phase for one coverage-domain definition."""
    try:
        return max(0, min(4, int(domain.get("phase"))))
    except (TypeError, ValueError):
        return _PHASE_BY_KEY.get(domain.get("key", ""), 1)

# Known placeholder strings in history_domains.json questions → replacement templates.
_SYMPTOM_SUBS: list[tuple[str, str]] = [
    ("symptoms",                          "{chief}"),
    ("How long have you had this?",       "How long have you had {chief}?"),
    ("Can you describe what it feels like?", "Can you describe what {chief} feels like?"),
    ("Where exactly do you feel it?",     "Where exactly do you feel {chief}?"),
]


def supports_history_coverage(case: dict | None) -> bool:
    """History domains only make sense for standard patient encounters, not
    free-form skill drills / handovers / personalised review personas."""
    return bool(case) and not case.get("persona_override")


def load_domains() -> list[dict]:
    try:
        with open(config.HISTORY_DOMAINS_PATH, encoding="utf-8") as f:
            return json.load(f).get("domains", [])
    except Exception:
        return []


# Context-bias tuning. Each patient cue match adds CUE_HIT to that domain's
# score; before crediting a new turn the whole table decays by CUE_DECAY so a
# cue from several turns ago fades instead of biasing the hint forever. A
# domain must clear CUE_MIN to be treated as a "natural follow-up" (this keeps a
# single stale fractional score from jumping the queue).
CUE_HIT = 1.0
CUE_DECAY = 0.5
CUE_MIN = 0.75


class CoverageTracker:
    """Tracks which history domains the student's turns have touched, and which
    domains the patient's recent answers make a natural next question."""

    def __init__(self, domains: list[dict] | None = None, case: dict | None = None):
        self.domains = domains if domains is not None else load_domains()
        self.covered: set[str] = set()
        self.volunteered: set[str] = set()
        self._suggested: set[str] = set()
        self._chief: str = ""
        self.furthest_phase: int = 0
        self.last_phase: int = 0
        # Context bias: how strongly each domain feels like the natural NEXT
        # question, based on cues the patient has recently volunteered.  Decays
        # every patient turn so a stale cue can't dominate the whole encounter.
        self._cue_score: dict[str, float] = {}
        if case:
            self._set_chief(case)

    def _set_chief(self, case: dict) -> None:
        raw = case.get("chief_complaint", "")
        self._chief = raw.split(" for ")[0].split(" since ")[0].strip() if raw else ""

    def reset(self, case: dict | None = None) -> None:
        if case is not None:
            self._set_chief(case)
        self.covered.clear()
        self.volunteered.clear()
        self._suggested.clear()
        self._cue_score.clear()
        self.furthest_phase = 0
        self.last_phase = 0

    @property
    def resolved(self) -> set[str]:
        """Information already obtained, whether asked or volunteered."""
        return self.covered | self.volunteered

    def _is_applicable(self, domain: dict) -> bool:
        chief_terms = domain.get("chief_terms") or []
        if not chief_terms or not self._chief or self._chief in ("the symptoms", "symptoms"):
            return True
        chief = normalize_transcript(self._chief)
        return any(normalize_transcript(term) in chief for term in chief_terms)

    def phase_items(self, phase: int, *, resolved_only: bool = False) -> set[str]:
        keys = {
            d.get("key", "") for d in self.domains
            if self._is_applicable(d) and domain_phase(d) == phase
        }
        return (keys & self.resolved) if resolved_only else keys

    def _contextualize(self, question: str) -> str:
        if not self._chief:
            return question
        result = question
        for placeholder, template in _SYMPTOM_SUBS:
            if placeholder in result:
                result = result.replace(placeholder, template.replace("{chief}", self._chief))
        return result

    def update(self, user_text: str) -> set[str]:
        """Mark domains matched by this student turn; returns newly covered keys."""
        text = normalize_transcript(user_text)
        if not text:
            return set()
        new: set[str] = set()
        for d in self.domains:
            key = d.get("key", "")
            if key in self.covered or not self._is_applicable(d):
                continue
            if student_domain_hit(key, text, d.get("keywords", [])):
                self.covered.add(key)
                new.add(key)
        if new:
            phases = [domain_phase(d) for d in self.domains if d.get("key") in new]
            self.last_phase = max(phases)
            self.furthest_phase = max(self.furthest_phase, self.last_phase)
        return new

    def note_patient_turn(self, patient_text: str) -> set[str]:
        """Read the patient's answer and bias the next hint toward whatever the
        patient just volunteered. Strong domain-specific evidence also resolves
        information after a garbled learner transcript. No API calls."""
        text = normalize_transcript(patient_text)
        # Fade prior cues first; the freshest turn should weigh most.
        for k in list(self._cue_score):
            self._cue_score[k] *= CUE_DECAY
            if self._cue_score[k] < 0.01:
                del self._cue_score[k]
        if not text.strip():
            return set()
        newly_resolved: set[str] = set()
        for d in self.domains:
            key = d.get("key", "")
            if not key or not self._is_applicable(d):
                continue
            if key not in self.resolved and patient_domain_evidence(key, text):
                self.volunteered.add(key)
                newly_resolved.add(key)
            if key in self.resolved:
                continue
            cues = d.get("follow_cues") or []
            if any(kw_hit(text, normalize_transcript(c)) for c in cues):
                self._cue_score[key] = self._cue_score.get(key, 0.0) + CUE_HIT
        if newly_resolved:
            phases = [domain_phase(d) for d in self.domains if d.get("key") in newly_resolved]
            self.last_phase = max(phases)
            self.furthest_phase = max(self.furthest_phase, self.last_phase)
        return newly_resolved

    def _cued_uncovered(self) -> list[dict]:
        """Uncovered domains the patient's recent answers point to, strongest
        first. Empty when no cue has cleared CUE_MIN (then fall back to order)."""
        scored = [
            (self._cue_score.get(d.get("key", ""), 0.0), i, d)
            for i, d in enumerate(self.domains)
            if self._is_applicable(d)
            and d.get("key") not in self.resolved
            and self._cue_score.get(d.get("key", ""), 0.0) >= CUE_MIN
        ]
        # Highest score wins; ties resolve by domain order (stable, deterministic).
        scored.sort(key=lambda t: (-t[0], t[1]))
        return [d for _, _, d in scored]

    def next_hint(self) -> dict | None:
        """Return a context-first continuation hint without early-stage lock-in.

        Ranking is: fresh patient cue, unresolved area in the current/future
        phase, then an earlier important omission.  Once substantive history is
        underway, an ASR-missed opening is obsolete as a *next* question and is
        left visible only in the detailed checklist.
        """
        underway = self.furthest_phase >= 1 or any(
            domain_phase(d) == 1 and d.get("key") in self.resolved for d in self.domains
        )
        uncovered = [
            d for d in self.domains
            if self._is_applicable(d)
            and d.get("key") not in self.resolved
            and not (underway and d.get("key") == "opening")
        ]
        if not uncovered:
            return None
        # 1) Context-aware: surface the strongest patient-cued domain we haven't
        #    just suggested. (A cued domain is worth repeating eventually, so we
        #    only skip it while a fresher un-suggested cue exists.)
        for d in self._cued_uncovered():
            if d in uncovered and d.get("key") not in self._suggested:
                self._suggested.add(d["key"])
                return self._with_hint_reason(d, "follow_up")
        # 2) Continue from the furthest confidently observed phase. Earlier
        # transcript gaps cannot monopolise assistance after a phase jump.
        forward = [d for d in uncovered if domain_phase(d) >= self.furthest_phase]
        earlier = [d for d in uncovered if domain_phase(d) < self.furthest_phase]
        ordered = forward + earlier
        for d in ordered:
            if d.get("key") not in self._suggested:
                self._suggested.add(d["key"])
                reason = "continue" if d in forward else "catch_up"
                return self._with_hint_reason(d, reason)
        # 3) Everything suggested already — reset and start over, preferring a
        #    still-relevant cued domain if one exists.
        self._suggested.clear()
        nxt = next((d for d in self._cued_uncovered() if d in uncovered), ordered[0])
        self._suggested.add(nxt["key"])
        reason = "follow_up" if nxt in self._cued_uncovered() else (
            "continue" if nxt in forward else "catch_up"
        )
        return self._with_hint_reason(nxt, reason)

    def _with_hint_reason(self, domain: dict, reason: str) -> dict:
        result = self._with_contextualized_question(domain)
        return {**result, "_hint_reason": reason, "_hint_phase": domain_phase(domain)}

    def _with_contextualized_question(self, d: dict) -> dict:
        if not self._chief or not d.get("questions"):
            return d
        first_q = self._contextualize(d["questions"][0])
        if first_q == d["questions"][0]:
            return d
        return {**d, "questions": [first_q, *d["questions"][1:]]}


def build_guided_script(case: dict) -> list[dict]:
    """Ordered list of {domain, label, question} steps for guided-script mode.

    A case may ship its own ``guided_script`` (list of strings or of
    {question, domain} dicts); otherwise one model question per generic
    history domain is used.
    """
    custom = case.get("guided_script")
    if custom:
        steps = []
        for i, entry in enumerate(custom):
            if isinstance(entry, str):
                steps.append({"domain": f"step_{i}", "label": f"Step {i + 1}", "question": entry})
            else:
                steps.append({
                    "domain": entry.get("domain", f"step_{i}"),
                    "label": entry.get("label", f"Step {i + 1}"),
                    "question": entry.get("question", ""),
                })
        return steps
    return [
        {"domain": d["key"], "label": d.get("label", d["key"]), "question": d["questions"][0]}
        for d in load_domains() if d.get("questions")
    ]
