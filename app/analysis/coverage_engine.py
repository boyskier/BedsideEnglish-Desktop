"""Deterministic evaluation of a case's ``learning_objectives`` — ledger LOG-09.

Port of Android's `analysis/CoverageEngine.kt`. The engine behind the checklist
strip under the conversation: no network, no LLM, no cost.

Android used to send the whole transcript to a model after every learner turn
(10-30+ calls per session) and ask which objectives had been met. That was the
most expensive call in the app *and* the least accurate: because it ran so often
it was routed to a low-tier fallback model, its prompt asked whether each
objective had been "elicited or addressed" (so information the patient
volunteered counted as the learner's own work), and the caller only ever merged
``true`` values — so a single hallucinated tick from a cheap model stuck for the
rest of the session. Ticks appearing for questions the learner never asked were
the direct result.

The replacement is rules the learner can predict, argue with, and correct:

- objectives map onto the same history-domain keys the hint engine uses, via the
  concept lexicon below, so the checklist and "Stuck? Question idea" can no
  longer contradict each other;
- anything the lexicon doesn't recognise falls back to content-word overlap with
  what the learner actually said;
- every tick carries the transcript line that justifies it and how strong that
  evidence is, so the UI can show its reasoning instead of demanding trust.

Live coverage is a navigation aid, deliberately not a grade. The authoritative
judgement is still the once-per-session post-encounter analysis, which sees the
full transcript and uses the model the learner actually chose.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence

from app.analysis.coverage_signals import CoverageEvidence, CoverageSource, short_quote
from app.analysis.interview_rules import normalize_transcript


@dataclass(frozen=True)
class ObjectiveRule:
    """How one objective can be satisfied.

    Either path alone is enough: an objective that maps onto clinical domains is
    checked through the shared coverage rules, and a free-text objective
    ("Practise everyday symptom vocabulary: runny nose, sore throat, cough")
    falls back to its own content words appearing in the learner's speech.
    """

    objective: str
    #: History-domain keys that count toward this objective.
    domains: tuple[str, ...] = ()
    #: How many of :attr:`domains` must resolve before the objective counts as met.
    min_domains: int = 0
    #: Stemmed content words drawn from the objective text (see :func:`content_tokens`).
    tokens: tuple[str, ...] = ()
    #: How many distinct :attr:`tokens` the learner must have used.
    min_tokens: int = 0
    #: True when a case author explicitly selected the keywords/threshold.
    authored: bool = False

    @property
    def propagates_manual_tick(self) -> bool:
        """True when a learner tick on this row can be pushed into the domain tracker.

        Only single-domain objectives qualify: one tap saying "I did ask about
        allergies" is unambiguous, whereas one tap on "Elicit cardiac history
        using SOCRATES" must not silently mark eight separate areas as asked.
        """
        return len(self.domains) == 1


@dataclass(frozen=True)
class _Concept:
    pattern: re.Pattern[str]
    domains: tuple[str, ...]
    min: int


def _ci(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.IGNORECASE)


_SOCRATES_DOMAINS = (
    "onset_duration", "location", "character", "severity",
    "radiation", "aggravating", "relieving", "progression",
)

#: Objective phrasing → the clinical domains that satisfy it.
#:
#: Written against how case authors actually phrase objectives across
#: ``data/cases/`` ("elicit ... using SOCRATES", "address the patient's ICE",
#: "explore cardiac risk factors"). ``min`` is the floor for how many of the
#: listed domains must be resolved; the effective requirement is raised to half
#: the matched set in :func:`rule_for`, so a broad objective can't be satisfied
#: by one lucky match.
_CONCEPTS: tuple[_Concept, ...] = (
    _Concept(_ci(r"\bsocrates\b|\bhistory\s+of\s+present\s+illness\b|\bhpi\b"), _SOCRATES_DOMAINS, 4),
    _Concept(_ci(r"\bpain\s+history\b|\bcharacteri[sz]e\s+the\s+(?:pain|symptom)"), _SOCRATES_DOMAINS, 3),
    _Concept(_ci(r"\bice\b|\bideas,?\s+concerns|\bpatient(?:'s)?\s+perspective\b"), ("ideas", "concerns", "expectations"), 2),
    _Concept(_ci(r"\brisk\s+factors?\b"), ("smoking", "alcohol", "family_hx", "pmh"), 2),
    _Concept(_ci(r"\bsocial\s+history\b|\blifestyle\b"), ("smoking", "alcohol", "living_work"), 2),
    _Concept(_ci(r"\bred\s+flags?\b|\bassociated\s+symptoms?\b|\bsystems?\s+review\b"), ("associated_symptoms",), 1),
    _Concept(_ci(r"\bpast\s+medical\b|\bcomorbidit|\bmedical\s+background\b|\bpmh\b"), ("pmh",), 1),
    _Concept(_ci(r"\bmedications?\b|\bdrug\s+history\b|\bwhat\s+they(?:'re| are)\s+taking\b"), ("medications",), 1),
    _Concept(_ci(r"\ballerg"), ("allergies",), 1),
    _Concept(_ci(r"\bfamily\s+(?:history|hx)\b"), ("family_hx",), 1),
    _Concept(_ci(r"\bsmoking\b|\bsmoker\b|\btobacco\b"), ("smoking",), 1),
    _Concept(_ci(r"\balcohol\b|\bdrinking\b"), ("alcohol",), 1),
    _Concept(_ci(r"\brecreational\s+drugs?\b|\bsubstance\s+use\b"), ("substances",), 1),
    _Concept(_ci(r"\boccupation\b|\bliving\s+situation\b|\bhome\s+circumstances\b|\bwho\s+they\s+live\s+with\b"), ("living_work",), 1),
    _Concept(_ci(r"\bonset\b|\bduration\b|\btimeline\b|\bhow\s+long\b"), ("onset_duration",), 1),
    _Concept(_ci(r"\bseverity\b|\bpain\s+score\b"), ("severity",), 1),
    _Concept(_ci(r"\bradiation\b|\bradiat"), ("radiation",), 1),
    _Concept(_ci(r"\bconcerns?\b|\bworr(?:y|ies|ied)\b|\bfears?\b|\banxiet"), ("concerns",), 1),
    _Concept(_ci(r"\bexpectations?\b|\bhoping\s+for\b|\bwhat\s+they\s+want\b"), ("expectations",), 1),
    _Concept(_ci(r"\bideas?\s+about\b|\bwhat\s+they\s+think\b|\bhealth\s+beliefs?\b"), ("ideas",), 1),
    _Concept(_ci(r"\bgreet\b|\bintroduce\b|\brapport\b|\bopen(?:ing|\s+the\s+consultation)?\b|\bopen[\s-]ended\b|\bchief\s+complaint\b|\bpresenting\s+complaint\b"), ("opening",), 1),
    _Concept(_ci(r"\bsummari[sz]|\bclosing\b|\bclose\s+the\s+consultation\b|\bsafety[\s-]net"), ("summary_closing",), 1),
)

#: Words that carry no matching value: ordinary English function words plus the
#: pedagogical verbs and nouns every objective is built from ("elicit",
#: "demonstrate", "appropriately"). If these counted, two unrelated objectives
#: would look identical to the token matcher.
_STOPWORDS: frozenset[str] = frozenset({
    "the", "and", "for", "with", "that", "this", "from", "into", "about", "their", "them",
    "they", "you", "your", "his", "her", "its", "our", "are", "was", "were", "have", "has",
    "had", "not", "any", "all", "can", "will", "would", "should", "when", "what", "which",
    "who", "why", "how", "then", "than", "such", "each", "other", "more", "most", "some",
    "using", "use", "used", "via", "per", "own", "one", "two", "first", "also", "well",
    "elicit", "explore", "address", "identify", "obtain", "gather", "ask", "asking", "take",
    "taking", "demonstrate", "practise", "practice", "perform", "verbalise", "verbalize",
    "discuss", "describe", "explain", "check", "confirm", "cover", "manage", "handle",
    "communicate", "respond", "recognise", "recognize", "acknowledge", "establish", "build",
    "show", "give", "provide", "ensure", "make", "let", "keep", "systematically", "clearly",
    "appropriately", "effectively", "properly", "correctly", "patient", "patients", "doctor",
    "history", "question", "questions", "information", "detail", "details", "way", "words",
    "everyday", "common", "basic", "simple", "relevant", "important", "key", "main",
})

_TOKEN_SPLIT_RE = re.compile(r"[^a-z0-9]+")

_NEGATION_RE = _ci(
    r"\b(?:not|never|no|don't|doesn't|didn't|won't|wouldn't|shouldn't|can't|cannot)\b"
)


def _stem(word: str) -> str:
    # "allergies"/"allergy", "worries"/"worry", "injuries"/"injury" — the plural
    # pattern that actually shows up in clinical objectives.
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 5 and word.endswith("ing"):
        return word[:-3]
    if len(word) > 5 and word.endswith("ed"):
        return word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss") and not word.endswith("us"):
        return word[:-1]
    return word


def content_tokens(text: str) -> list[str]:
    """Split text into distinct, stemmed content words.

    Both the objective and the learner's speech go through this same function, so
    the crude stemming only has to be *consistent* — "allergies" and "allergy"
    need to land on the same token, not on a linguistically correct one.
    """
    normalized = normalize_transcript(text)
    out: list[str] = []
    seen: set[str] = set()
    for raw in _TOKEN_SPLIT_RE.split(normalized):
        if len(raw) < 3 or raw in _STOPWORDS:
            continue
        token = _stem(raw)
        if len(token) < 3 or token in _STOPWORDS or token in seen:
            continue
        seen.add(token)
        out.append(token)
    return out


def _token_threshold(token_count: int) -> int:
    """How many of an objective's content words the learner must have used.

    Short objectives need all of them (there is nothing to spare); longer ones
    need about half, capped so a wordy objective doesn't become unreachable.
    """
    if token_count == 0:
        return 0
    if token_count <= 2:
        return token_count
    return min(4, max(2, (token_count + 1) // 2))


def _strings(value: Any) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return []
    return [str(item) for item in value if str(item).strip()]


def _authored_rule(objective: str, spec: Mapping[str, Any]) -> ObjectiveRule:
    domains = _strings(spec.get("domains"))
    phrases = _strings(spec.get("keywords"))
    if phrases:
        tokens: list[str] = []
        for phrase in phrases:
            for token in content_tokens(phrase):
                if token not in tokens:
                    tokens.append(token)
    else:
        tokens = content_tokens(objective)

    if not domains:
        min_domains = 0
    elif "min_domains" in spec:
        min_domains = min(len(domains), max(1, _int(spec.get("min_domains"), 1)))
    else:
        min_domains = len(domains)

    if not tokens:
        min_tokens = 0
    elif "min_keywords" in spec:
        min_tokens = min(len(tokens), max(1, _int(spec.get("min_keywords"), 1)))
    else:
        min_tokens = _token_threshold(len(tokens))

    return ObjectiveRule(
        objective=objective,
        domains=tuple(domains),
        min_domains=min_domains,
        tokens=tuple(tokens),
        min_tokens=min_tokens,
        authored=True,
    )


def _int(value: Any, fallback: int) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return fallback
    return int(value)


def rule_for(objective: str, authored: Mapping[str, Any] | None = None) -> ObjectiveRule:
    """Build the rule for one objective.

    Authored overrides first, then the concept lexicon, then content-word overlap
    as the catch-all.
    """
    if authored is not None:
        return _authored_rule(objective, authored)

    matched = [c for c in _CONCEPTS if c.pattern.search(objective)]
    domains: list[str] = []
    for concept in matched:
        for key in concept.domains:
            if key not in domains:
                domains.append(key)

    if not domains:
        min_domains = 0
    else:
        # Raise a broad objective's bar to half its domains so one incidental
        # match can't satisfy "elicit the full pain history".
        declared = max(c.min for c in matched)
        min_domains = min(len(domains), max(declared, (len(domains) + 1) // 2))

    tokens = content_tokens(objective)
    return ObjectiveRule(
        objective=objective,
        domains=tuple(domains),
        min_domains=min_domains,
        tokens=tuple(tokens),
        min_tokens=_token_threshold(len(tokens)),
    )


def rules_for(case_json: str, objectives: Sequence[str] | None) -> list[ObjectiveRule]:
    """Build rules for every objective in a case.

    A case may override any objective by shipping an ``objective_rules`` array of
    ``{objective, domains: [...], min_domains: n, keywords: [...], min_keywords: n}``.
    That is additive to the existing case schema, so the same JSON keeps loading
    everywhere it is used.
    """
    authored_by_objective: dict[str, Mapping[str, Any]] = {}
    try:
        root = json.loads(case_json or "{}")
        entries = root.get("objective_rules") if isinstance(root, Mapping) else None
        for entry in entries or []:
            if not isinstance(entry, Mapping):
                continue
            key = str(entry.get("objective") or "").strip()
            if key:
                authored_by_objective[key] = entry
    except (ValueError, TypeError, AttributeError):
        pass
    return [rule_for(o, authored_by_objective.get(o)) for o in (objectives or [])]


@dataclass(frozen=True)
class _LearnerTurnTokens:
    index: int
    text: str
    tokens: frozenset[str] = field(default_factory=frozenset)


def evaluate(
    rules: Sequence[ObjectiveRule],
    tracker: Any,
    transcript: Iterable[Any] | None,
) -> dict[str, CoverageEvidence]:
    """Evaluate every rule against the current session state.

    ``tracker`` is the encounter's domain tracker (``None`` for modes with no
    clinical history to track, where only the token path applies). ``transcript``
    is the full role/text session log.

    Returns one :class:`CoverageEvidence` per objective, whose ``source`` records
    how it was established: the learner asking outright, a bare keyword, or the
    patient volunteering it.
    """
    rules = list(rules or [])
    if not rules:
        return {}

    # This runs after every turn, so each learner line is tokenized once here and
    # shared across all objectives rather than re-tokenized per rule.
    learner_turns: list[_LearnerTurnTokens] = []
    if any(rule.tokens for rule in rules):
        for index, turn in enumerate(transcript or []):
            role, text = _role_text(turn)
            if role == "doctor":
                learner_turns.append(
                    _LearnerTurnTokens(index, text, frozenset(content_tokens(text)))
                )

    return {
        rule.objective: _evaluate_domains(rule, tracker).merged_with(
            _evaluate_tokens(rule, learner_turns)
        )
        for rule in rules
    }


def _role_text(turn: Any) -> tuple[str, str]:
    if isinstance(turn, Mapping):
        return str(turn.get("role") or ""), str(turn.get("text") or "")
    role, text = turn
    return str(role or ""), str(text or "")


def _evaluate_domains(rule: ObjectiveRule, tracker: Any) -> CoverageEvidence:
    if tracker is None or not rule.domains or rule.min_domains <= 0:
        return CoverageEvidence()
    met = [e for e in (tracker.evidence_for(key) for key in rule.domains) if e.is_met]
    if len(met) < rule.min_domains:
        return CoverageEvidence()

    # An objective is only as solid as the weakest evidence it leans on, so take
    # its strongest contributors and report the weakest of *those* — the honest
    # floor for the whole row.
    contributors = sorted(met, key=lambda e: e.source, reverse=True)[:rule.min_domains]
    floor = min(contributors, key=lambda e: e.source)
    # Quote the most recent contributing line: it is the one that completed the
    # objective, and the one the learner is most likely to still remember saying.
    newest = max(contributors, key=lambda e: e.turn_index)
    return CoverageEvidence(source=floor.source, turn_index=newest.turn_index, quote=newest.quote)


def _evaluate_tokens(
    rule: ObjectiveRule, learner_turns: Sequence[_LearnerTurnTokens]
) -> CoverageEvidence:
    if not rule.tokens or rule.min_tokens <= 0:
        return CoverageEvidence()
    wanted = set(rule.tokens)
    seen: set[str] = set()
    for turn in learner_turns:
        hits = turn.tokens & wanted
        if not hits:
            continue
        # An authored rule has already been reviewed by the case designer. When
        # its full threshold occurs in one coherent learner turn, that is strong
        # navigation evidence; cross-turn accumulation remains only "possible".
        # Explicit negation keeps even a same-turn match tentative ("I would not
        # increase it" must not look like a confirmed treatment plan merely
        # because both keywords appeared).
        if rule.authored and len(hits) >= rule.min_tokens:
            negated = bool(_NEGATION_RE.search(turn.text))
            return CoverageEvidence(
                source=CoverageSource.LEARNER_WEAK if negated else CoverageSource.LEARNER_STRONG,
                turn_index=turn.index,
                quote=short_quote(turn.text),
            )
        seen |= hits
        if len(seen) >= rule.min_tokens:
            # Word overlap is suggestive, never proof of a well-formed question,
            # so it can only ever produce a "possibly covered" tick the learner is
            # invited to confirm.
            return CoverageEvidence(
                source=CoverageSource.LEARNER_WEAK,
                turn_index=turn.index,
                quote=short_quote(turn.text),
            )
    return CoverageEvidence()


# ── UI-18 Live Checklist Card — 4-state row classification ─────────────────
#
# "무엇을 아는지가 아니라 어떻게 아는지를 말한다": the card shows *how* each
# tick was established, not just whether. These are display-layer groupings
# over CoverageEvidence.source, not new coverage logic.

CONFIDENT = "confident"
POSSIBLE = "possible"
PATIENT_VOLUNTEERED = "patient_volunteered"
NOT_ASKED = "not_asked"


def _row_state(evidence: CoverageEvidence) -> str:
    if evidence.source == CoverageSource.NONE:
        return NOT_ASKED
    if evidence.source == CoverageSource.PATIENT_VOLUNTEERED:
        return PATIENT_VOLUNTEERED
    if evidence.is_confident:
        return CONFIDENT
    return POSSIBLE


def checklist_rows(
    objectives: Sequence[str], evidence: Mapping[str, CoverageEvidence],
) -> list[dict]:
    """One row per objective, in the case's original order, classified into
    the Live Checklist Card's 4 display states."""
    rows = []
    for objective in objectives:
        ev = evidence.get(objective, CoverageEvidence())
        rows.append({
            "objective": objective,
            "state": _row_state(ev),
            "quote": ev.quote,
        })
    return rows


def condensed_checklist_rows(rows: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """Default view: confirmed + possible + patient-volunteered rows, plus
    exactly the *next* not-yet-asked row — never the full not-yet-asked tail.

    Preserves the objectives' original order (including where that one
    not-yet-asked row falls) rather than grouping by state, so "Show more"
    only ever adds rows, it never reshuffles the ones already visible.
    """
    shown = []
    included_next_unasked = False
    for row in rows:
        if row["state"] != NOT_ASKED:
            shown.append(row)
        elif not included_next_unasked:
            shown.append(row)
            included_next_unasked = True
    return shown
