"""LOG-21 — the evidence rules and two-schema branch of the analysis prompt.

Port of Android `analysis/EvalPromptBuilder.kt`.

Android built this file *from* the desktop's `prompt_builder.py`, then grew the
half the desktop never got: the correction-evidence contract, the clinical
misconception contract, and the per-field schema (`pattern_id`, `feedback_type`,
`confidence`, `l1_hypothesis`, `error_opportunities`, `misconception_review`)
those contracts are written against.

That gap had teeth. `correction_evidence.py`, `misconception_review.py` and
`session_evaluation_mapper.py` all *read* those fields — LOG-07, LOG-08 and
LOG-27 ported the consumers — but nothing on the desktop ever asked a model to
produce them. Every one of those code paths was reading an absent key.

`build_eval_prompts` is the Android call shape, kept whole so it can be pinned
against Kotlin. The desktop's own richer, rubric-driven prompt
(`prompt_builder.build_analysis_prompt`) stays the production path and imports
the rule blocks from here, so the two never drift into two wordings.
"""
from __future__ import annotations

import json
from typing import Any, Mapping, Sequence

from app.analysis import l1_interference_catalog

DOMAIN_CLINICAL = "clinical"
DOMAIN_EVERYDAY = "everyday"

#: Bumped whenever the evidence contract changes, so a stored evaluation can be
#: read against the rules that produced it.
PROMPT_VERSION = "gec-evidence-v6-subjective-subsections"

CLINICAL_SYSTEM_HEADER = (
    "You are an expert medical educator, communication evaluator, and senior attending physician.\n"
    "Evaluate the following transcript of a learner taking a medical history from a simulated patient.\n"
    "The target case is specified in the CASE DETAILS."
)

EVERYDAY_SYSTEM_HEADER = (
    "You are an expert second-language conversation coach assessing an adult learner's everyday\n"
    "spoken English. This was ordinary real-life conversation practice (survival English or a free\n"
    "English lounge chat) — NOT a clinical encounter or medical examination. Analyse only the\n"
    "transcript evidence and the everyday rubric below. Be rigorous, practical, and constructive;\n"
    "do not inflate grades. Never request clinical reasoning, medical vocabulary, patient\n"
    "counselling, SOAP structure, or clinical signposting — a short answer can be excellent when\n"
    "it completes the real-life task."
)

CLINICAL_SCHEMA = """{
  "grammar_score": 0 to 100 integer,
  "medical_accuracy_score": 0 to 100 integer,
  "clinical_reasoning_score": 0 to 100 integer,
  "professionalism_score": 0 to 100 integer,
  "fluency_score": 0 to 100 integer,
  "summary_feedback": "Short constructive paragraph summarizing strengths and weaknesses",
  "history_completeness": 0.0 to 1.0 number,
  "ice_elicited": true or false,
  "shared_plan": {
    "next_step": "agreed next step, or empty string",
    "monitoring_interval": "agreed monitoring/follow-up timing, or empty string",
    "safety_net": "warning signs and escalation plan, or empty string",
    "understanding_check": "teach-back or other understanding check, or empty string"
  },
  "empathy_markers_found": ["short marker or transcript quote"],
  "soap_note": {
    "subjective": {
      "cc": "chief complaint as the patient gave it, or exactly Not elicited",
      "hpi": "story of the present illness the learner actually drew out, or exactly Not elicited",
      "pmhx": "past medical history including medications, allergies and past surgery when asked, or exactly Not elicited",
      "fhx": "family history the learner actually asked about, or exactly Not elicited",
      "shx": "social history (smoking, alcohol, occupation, living situation, …) the learner actually asked about, or exactly Not elicited",
      "ros": "review of systems the learner actually asked about, or exactly Not elicited"
    },
    "objective": "objective information supported by the case/transcript",
    "assessment": "assessment supported by the encounter",
    "plan": "plan supported by the encounter"
  },
  "misconception_review": [
    {
      "turn_index": 0,
      "learner_claim": "exact clinical claim copied from that learner turn",
      "classification": "incorrect_claim or faulty_reasoning or unsafe_recommendation or overgeneralization or terminology_confusion",
      "topic": "short stable clinical topic",
      "severity": "low or moderate or high or critical",
      "verdict": "incorrect_for_this_case or misleading or unsafe",
      "correct_concept": "brief corrected clinical concept",
      "why_in_this_patient": ["case-specific clue or reasoning step"],
      "reasoning_repair": "the safer reasoning sequence to use next time",
      "score_impact": ["medical_accuracy or clinical_reasoning"],
      "confidence": 0.0 to 1.0 number
    }
  ],
  "corrections": [
    {
      "turn_index": 0,
      "original": "exact erroneous word or phrase from that learner turn",
      "corrected": "the smallest replacement that fixes this one issue",
      "explanation": "brief rule-based explanation; distinguish an error from an optional style improvement",
      "category": "Must be exactly one of: articles, plurals, verb_tense, prepositions, word_order, word_choice, konglish, register, other",
      "pattern_id": "stable lowercase rule id such as articles.missing_indefinite, verb_tense.missing_auxiliary, prepositions.allergic_to, or konglish.hand_phone",
      "feedback_type": "error or style",
      "confidence": 0.0 to 1.0 number,
      "l1_hypothesis": "short probable L1 influence, or null when unsupported"
    }
  ],
  "error_opportunities": {
    "articles": 0,
    "plurals": 0,
    "verb_tense": 0,
    "prepositions": 0,
    "word_order": 0,
    "word_choice": 0,
    "konglish": 0,
    "register": 0
  },
  "checklist_results": [
    {
      "item": "name of checklist/rubric item from the case",
      "required": true or false,
      "passed": true or false,
      "status": "passed or failed or not_applicable",
      "evidence": "short direct transcript quote, or null"
    }
  ],
  "commitment_results": [
    {
      "id": 0,
      "commitment": "the supplied commitment text",
      "result": "kept or missed or not_applicable",
      "evidence": "short transcript quote or reason"
    }
  ]
}"""

# Keys match score_domains' survival metric keys ("naturalness", "interaction",
# "comprehension_repair", "fluency") with a _score suffix, matching the clinical
# schema's *_score keys.
EVERYDAY_SCHEMA = """{
  "naturalness_score": 0 to 100 integer,
  "interaction_score": 0 to 100 integer,
  "comprehension_repair_score": 0 to 100 integer,
  "fluency_score": 0 to 100 integer,
  "summary_feedback": "Short constructive paragraph summarizing strengths and weaknesses, including one concrete 10-minute everyday speaking/listening drill",
  "corrections": [
    {
      "turn_index": 0,
      "original": "exact erroneous word or phrase from that learner turn",
      "corrected": "the smallest replacement that fixes this one issue",
      "explanation": "brief rule-based explanation; distinguish an error from an optional style improvement",
      "category": "Must be exactly one of: articles, plurals, verb_tense, prepositions, word_order, word_choice, konglish, register, other",
      "pattern_id": "stable lowercase rule id such as articles.missing_indefinite, verb_tense.missing_auxiliary, prepositions.allergic_to, or konglish.hand_phone",
      "feedback_type": "error or style",
      "confidence": 0.0 to 1.0 number,
      "l1_hypothesis": "short probable L1 influence, or null when unsupported"
    }
  ],
  "error_opportunities": {
    "articles": 0,
    "plurals": 0,
    "verb_tense": 0,
    "prepositions": 0,
    "word_order": 0,
    "word_choice": 0,
    "konglish": 0,
    "register": 0
  },
  "checklist_results": [
    {
      "item": "name of an everyday task/rubric item",
      "required": true or false,
      "passed": true or false,
      "evidence": "short direct transcript quote, or null"
    }
  ]
}"""

#: What separates a correction from an opinion. The adversarial second check is
#: the load-bearing line: a first-pass detector fires on anything unusual, and
#: without a second, independent audit the learner is handed style preferences
#: labelled as errors.
CORRECTION_EVIDENCE_RULES = """CORRECTION EVIDENCE RULES:
- Corrections may target learner/user turns only. turn_index must match a supplied [turn N] label.
- original must be copied verbatim from that turn. Never reconstruct or paraphrase it.
- Make one atomic correction per item and use the smallest edit that fixes that one issue.
- feedback_type="error" only when the original is unacceptable or meaningfully misleading.
  Use feedback_type="style" for an acceptable sentence that merely has a more natural alternative.
- Before returning an item, run an adversarial second check: could the original be
  acceptable in this exact context, a transcript artifact, or merely less natural?
  Retain it as an error only when the detection and this audit independently agree.
- Omit uncertain findings and any item with confidence below 0.70.
- Never infer pronunciation from a transcript. Pronunciation is evaluated separately from audio.
- L1 is a hypothesis, not evidence. Set l1_hypothesis to null unless the observed form supports it.
- pattern_id identifies the reusable rule, not the sentence. Keep it stable across examples.
- Count error_opportunities independently of errors: how many learner contexts genuinely
  required or attempted each structure. Use 0 when a category is not measurable.
- Return no more than 12 validated corrections. The app chooses a smaller teaching set;
  do not hide repeated evidence merely to reduce cognitive load."""

#: What may go into the six Subjective subsections, and — the load-bearing half —
#: what may not. The case JSON is in the same prompt as the answer key for
#: scoring; without this block the model happily writes the patient's real
#: history into a note the learner never actually elicited, which turns the SOAP
#: note from a record of the encounter into a record of the case file.
CLINICAL_SUBJECTIVE_RULES = """SUBJECTIVE / HISTORY-TAKING RULES (clinical encounters only — treat these as strict):
- soap_note.subjective must always contain exactly these six keys, in this order:
  cc, hpi, pmhx, fhx, shx, ros. Never rename, merge, split, add or drop one.
- Each subsection records ONLY what the learner elicited in THIS transcript. The CASE GROUND TRUTH block is the answer key for scoring; it is NOT a source for the note.
  Never copy a fact into the note that the learner did not actually obtain from the patient.
- When the learner never asked about an area and the patient never volunteered it, write the
  exact string "Not elicited" and nothing else for that subsection. Do not soften it
  ("unknown", "not documented", "N/A") and do not explain it.
- A denial is not a gap. If the learner asked and the patient denied it, record the denial
  ("denies smoking", "no family history of MI") — that is elicited information. Only a
  question that was never asked becomes "Not elicited".
- Partially covered area: record what was actually elicited, then append
  "; remainder not elicited". Never pad the covered part with case facts.
- Fold medications, allergies and past surgical history into pmhx when the learner elicited
  them; do not create extra subsections for them.
- Write plain text only. No markdown, colour, emphasis, emoji or bracketed annotations —
  the app styles the "Not elicited" marker itself."""

#: Why a clinical score was deducted, quoted from what the learner actually said.
#: "Silence is not proof" exists because the alternative — inferring a
#: misconception from an omission — invents a belief the learner never expressed
#: and then teaches against it.
MISCONCEPTION_RULES = """CLINICAL MISCONCEPTION RULES (clinical encounters only):
- misconception_review explains concrete medical-accuracy or clinical-reasoning deductions.
- Include only a clinical claim the learner actually made. learner_claim must be an exact
  contiguous quote from the learner turn named by turn_index.
- Silence, an omitted question, an omitted differential, uncertainty, or ending the encounter
  early is NOT proof of a misconception. Report omissions only through checklist_results.
- Do not turn an acceptable alternative approach, local-practice variation, or optional detail
  into an error. Omit findings below 0.80 confidence.
- Use the case's clinical_knowledge as the preferred ground truth when present. If absent,
  derive cautiously from the supplied case details, teaching data, reference SOAP and rubric;
  do not invent patient facts, guideline citations, doses, or unsupported exceptions.
- Separate factual error from faulty reasoning. severity=critical only for advice that could
  plausibly cause immediate serious harm in this encounter.
- why_in_this_patient must connect the correction to supplied patient clues, not provide a
  generic disease essay. score_impact may contain only medical_accuracy or clinical_reasoning.
- Return no more than 5 high-value findings. An empty array is correct when no grounded
  misconception was spoken, even if the learner missed checklist items or received a low score."""

_LEARNER_ROLES = ("user", "learner", "doctor")
_PARTNER_ROLES = ("model", "ai", "patient")

#: Kotlin builds both prompts from a raw string whose `trimIndent()` is defeated
#: by its own interpolations: an interpolated block contributes flush-left lines,
#: so the minimum indent across the template is 0 and *nothing* is stripped. The
#: twelve spaces in front of every literal line therefore reach the model.
#:
#: Reproduced rather than cleaned up. The prompt text is the contract these two
#: apps are supposed to share, and "the desktop sends a tidier version" is a
#: difference in what the evaluator reads — exactly the kind of quiet divergence
#: the golden vectors exist to catch. Fixing it means fixing Kotlin first.
_TEMPLATE_INDENT = " " * 12


def _literal(block: str) -> str:
    """A multi-line literal as the Kotlin template renders it: every line indented."""
    return "\n".join(
        f"{_TEMPLATE_INDENT}{line}" if line else "" for line in block.split("\n")
    )


def _interpolated(value: str) -> str:
    """An interpolated value: first line lands in the indented slot, rest flush-left."""
    return f"{_TEMPLATE_INDENT}{value}"


def is_everyday_domain(domain: str | None) -> bool:
    return (domain if domain is not None else DOMAIN_CLINICAL).lower() == DOMAIN_EVERYDAY


def build_eval_prompts(
    transcript: str,
    case_json: str,
    native_language: str,
    domain: str = DOMAIN_CLINICAL,
    rubric_context: str = "",
) -> tuple[str, str]:
    """``(system_prompt, user_prompt)``, branched on ``domain``.

    ``rubric_context`` is the additive block from
    :func:`app.analysis.prompt_builder.build_rubric_context`. When non-empty it
    goes in before the final instruction, so the evaluator scores against the
    real per-case rubric rather than the case JSON alone.
    """
    if domain not in (DOMAIN_CLINICAL, DOMAIN_EVERYDAY):
        raise ValueError(f"Invalid analysis domain: {domain}")
    everyday = is_everyday_domain(domain)
    header = EVERYDAY_SYSTEM_HEADER if everyday else CLINICAL_SYSTEM_HEADER
    schema = EVERYDAY_SCHEMA if everyday else CLINICAL_SCHEMA
    context_label = "EVERYDAY SESSION CONTEXT" if everyday else "CASE GROUND TRUTH"
    # An everyday chat has no history to take, and the six subsections are not
    # in its schema — asking for them would only invite an invented SOAP note.
    # Kotlin interpolates `""` there, which still emits the indented blank line
    # below; reproduced so both apps send byte-identical prompts.
    subjective_rules = "" if everyday else f"{CLINICAL_SUBJECTIVE_RULES}\n"

    system_prompt = "\n".join([
        _interpolated(header),
        "",
        _literal(
            "You MUST analyze the encounter and return a structured JSON response "
            "matching this EXACT schema:"
        ),
        _interpolated(schema),
        "",
        _literal(CORRECTION_EVIDENCE_RULES),
        "",
        _interpolated(subjective_rules),
        _literal(MISCONCEPTION_RULES),
    ])

    normalized_transcript = normalize_transcript(transcript)
    rubric_block = f"\n{rubric_context}\n" if rubric_context.strip() else ""
    # Every supported L1 gets the same evidence-first catalog contract.
    l1_note = l1_interference_catalog.prompt_note(native_language)
    l1_block = f"\n{l1_note}\n" if l1_note.strip() else ""
    user_prompt = "\n".join([
        _literal(f"NATIVE LANGUAGE OF LEARNER: {native_language}"),
        _interpolated(l1_block),
        _literal(f"{context_label}:"),
        _interpolated(case_json),
        "",
        _literal("TRANSCRIPT OF ENCOUNTER:"),
        _interpolated(normalized_transcript),
        _interpolated(rubric_block),
        _literal(
            "Evaluate this encounter and output the JSON feedback. Do not include any "
            "markdown format around the JSON, return ONLY a valid JSON string."
        ),
    ])
    return system_prompt, user_prompt


def normalize_transcript(raw: str) -> str:
    """Label every turn with its index and a two-valued role.

    The index is what makes a correction checkable: `original` has to be copied
    from the turn `turn_index` names, and a transcript without stable labels
    leaves the evaluator free to attribute a quote to whichever turn suits it.

    JSON first, then a tolerant line parser for pasted text (LOG-19 imports),
    then the raw string — a transcript that cannot be labelled is still better
    analysed than dropped.
    """
    try:
        array = json.loads(raw)
    except Exception:
        array = None
    if isinstance(array, list):
        indexed: list[str] = []
        for index, item in enumerate(array):
            if not isinstance(item, Mapping):
                continue
            turn_text = str(item.get("text") or "").strip()
            if not turn_text:
                continue
            raw_role = str(item.get("role") or "").strip().lower()
            if raw_role in _LEARNER_ROLES:
                role = "learner"
            elif raw_role in _PARTNER_ROLES:
                role = "partner"
            else:
                role = raw_role or "unknown"
            indexed.append(f"[turn {index}] {role}: {turn_text}")
        if indexed:
            return "\n".join(indexed)

    normalized: list[str] = []
    for index, line in enumerate(raw.split("\n")):
        trimmed = line.strip()
        if not trimmed:
            continue
        lower = trimmed.lower()
        if any(lower.startswith(f"{name}:") for name in _LEARNER_ROLES):
            role = "learner"
        elif any(lower.startswith(f"{name}:") for name in _PARTNER_ROLES):
            role = "partner"
        else:
            role = "unknown"
        colon_index = trimmed.find(":")
        turn_text = trimmed[colon_index + 1:].strip() if colon_index >= 0 else trimmed
        normalized.append(f"[turn {index}] {role}: {turn_text}")
    return "\n".join(normalized) if normalized else raw


def transcript_to_json(turns: Sequence[Mapping[str, Any]]) -> str:
    """Desktop transcript rows in the JSON shape :func:`normalize_transcript` reads."""
    return json.dumps(
        [{"role": turn.get("role"), "text": turn.get("text")} for turn in turns],
        ensure_ascii=False,
    )


__all__ = [
    "CLINICAL_SCHEMA",
    "CLINICAL_SUBJECTIVE_RULES",
    "CLINICAL_SYSTEM_HEADER",
    "CORRECTION_EVIDENCE_RULES",
    "DOMAIN_CLINICAL",
    "DOMAIN_EVERYDAY",
    "EVERYDAY_SCHEMA",
    "EVERYDAY_SYSTEM_HEADER",
    "MISCONCEPTION_RULES",
    "PROMPT_VERSION",
    "build_eval_prompts",
    "is_everyday_domain",
    "normalize_transcript",
    "transcript_to_json",
]
