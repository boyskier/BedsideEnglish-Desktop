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
from app.analysis.coverage_signals import (
    OPENING_STALE_AFTER_LEARNER_TURNS,
    CoverageEvidence,
    CoverageSource,
    learner_source,
    patient_evidence,
    short_quote,
)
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
        # Per-domain justification for what is ticked: which transcript line
        # matched, and how strongly.  The UI reads this to show the learner *why*
        # something is ticked rather than asking them to trust the matcher, which
        # is the only honest way to present rules that will sometimes miss.
        self._evidence_by_domain: dict[str, CoverageEvidence] = {}
        # Rows the learner ticked or cleared by hand.  Once set, their judgement
        # is final for that domain: True keeps it ticked even if no rule ever
        # fires, False keeps it clear even if one does.  This is what makes an
        # occasional wrong match a one-tap correction instead of a reason to
        # distrust the whole panel.
        self._manual_overrides: dict[str, bool] = {}
        # Learner turns seen so far.  Unlike every other signal here this one
        # cannot fail to be observed, which is exactly why the opening question is
        # retired on it — see OPENING_STALE_AFTER_LEARNER_TURNS.
        self.learner_turns: int = 0
        # normalize_transcript runs NFKC plus several regex passes.  The chief
        # complaint and each domain's chief_terms/follow_cues are fixed for the
        # whole encounter, but _is_applicable() runs for every domain on every
        # pass, so their normalized forms are derived once and reused.
        self._normalized_chief: str = ""
        self._normalized_chief_terms: dict[str, list[str]] = {}
        self._normalized_follow_cues: dict[str, list[str]] = {}
        if case:
            self._set_chief(case)

    def _set_chief(self, case: dict) -> None:
        raw = case.get("chief_complaint", "")
        self._chief = raw.split(" for ")[0].split(" since ")[0].strip() if raw else ""
        self._normalized_chief = normalize_transcript(self._chief)

    def reset(self, case: dict | None = None) -> None:
        if case is not None:
            self._set_chief(case)
        # The domain definitions don't change across a reset, so the normalized
        # chief_terms/follow_cues caches stay valid and are deliberately kept.
        self.covered.clear()
        self.volunteered.clear()
        self._suggested.clear()
        self._cue_score.clear()
        self._evidence_by_domain.clear()
        self._manual_overrides.clear()
        self.learner_turns = 0
        self.furthest_phase = 0
        self.last_phase = 0

    @property
    def resolved(self) -> set[str]:
        """Information already obtained, whether asked, volunteered, or ticked.

        This builds a fresh merged set on every read, so callers needing it per
        domain inside a loop should use :meth:`_is_resolved` instead.
        """
        out = {
            key for key in (self.covered | self.volunteered)
            if self._manual_overrides.get(key) is not False
        }
        out |= {key for key, ticked in self._manual_overrides.items() if ticked}
        return out

    def _is_resolved(self, key: str) -> bool:
        """Allocation-free equivalent of ``key in resolved``, for per-domain loops."""
        manual = self._manual_overrides.get(key)
        if manual is not None:
            return manual
        return key in self.covered or key in self.volunteered

    def evidence_for(self, key: str) -> CoverageEvidence:
        """How this domain came to be ticked.

        The learner asking it outright, a bare keyword, the patient volunteering
        it, or the learner ticking the row themselves.
        """
        manual = self._manual_overrides.get(key)
        if manual is not None:
            return CoverageEvidence(
                source=CoverageSource.MANUAL if manual else CoverageSource.NONE
            )
        observed = self._evidence_by_domain.get(key)
        if observed is not None:
            return observed
        # Fallback for keys pushed straight into the sets rather than observed
        # through a turn (phase_tracker does this when replaying a session).
        if key in self.covered:
            return CoverageEvidence(source=CoverageSource.LEARNER_STRONG)
        if key in self.volunteered:
            return CoverageEvidence(source=CoverageSource.PATIENT_VOLUNTEERED)
        return CoverageEvidence()

    def set_manual_override(self, key: str, covered: bool | None) -> None:
        """Record the learner's own verdict: True ticked, False cleared, None back to the rules."""
        if covered is None:
            self._manual_overrides.pop(key, None)
        else:
            self._manual_overrides[key] = covered

    def manual_override_for(self, key: str) -> bool | None:
        return self._manual_overrides.get(key)

    def _opening_is_bygone(self) -> bool:
        """True once the opening question has been overtaken by the encounter.

        Either substantive history is already underway, or enough learner turns
        have gone by that suggesting an opener would be absurd regardless of what
        the rules managed to recognise.
        """
        return (
            self.learner_turns >= OPENING_STALE_AFTER_LEARNER_TURNS
            or self.furthest_phase >= 1
            or any(
                domain_phase(d) == 1 and self._is_resolved(d.get("key", ""))
                for d in self.domains
            )
        )

    def _suggestable_uncovered(self) -> list[dict]:
        """Domains that still make sense to suggest as the *next* thing to ask."""
        bygone = self._opening_is_bygone()
        return [
            d for d in self.domains
            if self._is_applicable(d)
            and not self._is_resolved(d.get("key", ""))
            and not (bygone and domain_phase(d) == 0)
        ]

    def _normalized_chief_terms_for(self, domain: dict) -> list[str]:
        key = domain.get("key", "")
        cached = self._normalized_chief_terms.get(key)
        if cached is None:
            cached = [normalize_transcript(t) for t in (domain.get("chief_terms") or [])]
            self._normalized_chief_terms[key] = cached
        return cached

    def _normalized_follow_cues_for(self, domain: dict) -> list[str]:
        key = domain.get("key", "")
        cached = self._normalized_follow_cues.get(key)
        if cached is None:
            cached = [normalize_transcript(c) for c in (domain.get("follow_cues") or [])]
            self._normalized_follow_cues[key] = cached
        return cached

    def _is_applicable(self, domain: dict) -> bool:
        chief_terms = domain.get("chief_terms") or []
        if not chief_terms or not self._chief or self._chief in ("the symptoms", "symptoms"):
            return True
        return any(term in self._normalized_chief for term in self._normalized_chief_terms_for(domain))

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

    def update(self, user_text: str, turn_index: int = -1) -> set[str]:
        """Mark domains matched by this student turn; returns newly covered keys.

        ``turn_index`` is this turn's position in the session transcript, so a
        tick can point back at the sentence that produced it. Pass -1 when there
        is no transcript to point into.

        Already-covered domains are re-checked, but only so a later unambiguous
        question can upgrade a tick first made on a bare keyword. They are never
        re-reported as newly covered.
        """
        text = normalize_transcript(user_text)
        # Counted before the blank guard: an unrecognised turn is still a turn,
        # which is the whole point of retiring the opener on this number.
        self.learner_turns += 1
        if not text:
            return set()
        quote = short_quote(user_text)
        new: set[str] = set()
        for d in self.domains:
            key = d.get("key", "")
            if not self._is_applicable(d):
                continue
            already_covered = key in self.covered
            # Nothing to gain from re-matching a domain already ticked at full strength.
            if already_covered and self.evidence_for(key).source >= CoverageSource.LEARNER_STRONG:
                continue
            source = learner_source(key, text, d.get("keywords", []))
            if source == CoverageSource.NONE:
                continue
            observed = CoverageEvidence(source=source, turn_index=turn_index, quote=quote)
            existing = self._evidence_by_domain.get(key)
            self._evidence_by_domain[key] = existing.merged_with(observed) if existing else observed
            if not already_covered:
                self.covered.add(key)
                new.add(key)
        if new:
            phases = [domain_phase(d) for d in self.domains if d.get("key") in new]
            self.last_phase = max(phases)
            self.furthest_phase = max(self.furthest_phase, self.last_phase)
        return new

    def note_patient_turn(self, patient_text: str, turn_index: int = -1) -> set[str]:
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
        quote = short_quote(patient_text)
        newly_resolved: set[str] = set()
        # A patient narrating their complaint is only evidence that the
        # consultation got opened while the consultation is *still* opening. Once
        # it has moved on, the same phrasing is just the patient elaborating, and
        # letting it resolve the opening retroactively would re-introduce the
        # over-ticking this whole layer exists to remove.
        opening_bygone = self._opening_is_bygone()
        for d in self.domains:
            key = d.get("key", "")
            if not key or not self._is_applicable(d):
                continue
            if opening_bygone and domain_phase(d) == 0:
                continue
            if not self._is_resolved(key) and patient_evidence(key, text):
                self.volunteered.add(key)
                newly_resolved.add(key)
                observed = CoverageEvidence(
                    source=CoverageSource.PATIENT_VOLUNTEERED,
                    turn_index=turn_index,
                    quote=quote,
                )
                existing = self._evidence_by_domain.get(key)
                self._evidence_by_domain[key] = (
                    existing.merged_with(observed) if existing else observed
                )
            if self._is_resolved(key):
                continue
            if any(kw_hit(text, c) for c in self._normalized_follow_cues_for(d)):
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
            and not self._is_resolved(d.get("key", ""))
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
        uncovered = self._suggestable_uncovered()
        if not uncovered:
            return None
        uncovered_keys = {d.get("key", "") for d in uncovered}
        # 1) Context-aware: surface the strongest patient-cued domain we haven't
        #    just suggested. (A cued domain is worth repeating eventually, so we
        #    only skip it while a fresher un-suggested cue exists.)
        cued = self._cued_uncovered()
        for d in cued:
            if d.get("key", "") in uncovered_keys and d.get("key") not in self._suggested:
                self._suggested.add(d["key"])
                return self._with_hint_reason(d, "follow_up")
        # 2) Continue from the furthest confidently observed phase. Earlier
        # transcript gaps cannot monopolise assistance after a phase jump.
        forward = [d for d in uncovered if domain_phase(d) >= self.furthest_phase]
        earlier = [d for d in uncovered if domain_phase(d) < self.furthest_phase]
        forward_keys = {d.get("key", "") for d in forward}
        ordered = forward + earlier
        for d in ordered:
            if d.get("key") not in self._suggested:
                self._suggested.add(d["key"])
                reason = "continue" if d.get("key", "") in forward_keys else "catch_up"
                return self._with_hint_reason(d, reason)
        # 3) Everything suggested already — reset and start over, preferring a
        #    still-relevant cued domain if one exists.  The cue list from step 1
        #    is reused rather than recomputed: nothing above it has changed, and
        #    recomputing would let the reason disagree with the choice.
        self._suggested.clear()
        nxt = next((d for d in cued if d.get("key", "") in uncovered_keys), ordered[0])
        self._suggested.add(nxt["key"])
        if any(d.get("key") == nxt.get("key") for d in cued):
            reason = "follow_up"
        else:
            reason = "continue" if nxt.get("key", "") in forward_keys else "catch_up"
        return self._with_hint_reason(nxt, reason)

    def hint_options(self, limit: int = 3) -> list[dict]:
        """The top few things worth asking next, best first, for a picker.

        Ranking a whole list instead of committing to one answer is the point: the
        rules can be confident about *which handful* of areas are still open long
        before they can be confident about which single one the learner most
        wants, so offering a short menu turns a wrong first guess from a dead end
        into a second row on the same sheet. The mix is capped per reason so the
        learner always sees a genuine choice — a patient follow-up, the next area
        in order, and one earlier gap — instead of three variations of the same
        suggestion.

        Unlike :meth:`next_hint` this is read-only: it never consumes the
        suggestion rotation, so opening the picker twice without saying anything
        shows the same options both times.
        """
        if limit <= 0:
            return []
        uncovered = self._suggestable_uncovered()
        if not uncovered:
            return []
        uncovered_keys = {d.get("key", "") for d in uncovered}

        picked: dict[str, dict] = {}

        def take(candidates: list[dict], reason: str, max_count: int) -> None:
            used = 0
            for d in candidates:
                if used >= max_count or len(picked) >= limit:
                    return
                key = d.get("key", "")
                if key in picked:
                    continue
                picked[key] = self._with_hint_reason(d, reason)
                used += 1

        take([d for d in self._cued_uncovered() if d.get("key", "") in uncovered_keys],
             "follow_up", 1)
        take([d for d in uncovered if domain_phase(d) >= self.furthest_phase], "continue", 2)
        take([d for d in uncovered if domain_phase(d) < self.furthest_phase], "catch_up", 1)
        # Whatever is left over, in domain order, if the caps left room.
        for d in uncovered:
            if len(picked) >= limit:
                break
            key = d.get("key", "")
            if key in picked:
                continue
            picked[key] = self._with_hint_reason(
                d, "catch_up" if domain_phase(d) < self.furthest_phase else "continue"
            )
        return list(picked.values())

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
