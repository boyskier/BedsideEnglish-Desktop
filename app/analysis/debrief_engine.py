"""Mine the Debrief-with-Tutor conversation for learning-loop signal.

The debrief chat is itself English production practice AND the only place the
student states, in their own words, what they intend to do differently. Until
now that data was stored (``sessions.debrief_chat``) but never used. This
module closes the loop:

  1. When a debrief ends, one extraction call turns the chat into structured
     insights: language corrections, self-authored commitments, key takeaways.
  2. Corrections feed the SAME SRS error tracker as encounter corrections
     (fuzzy identity, spaced review, mastery) — a mistake made while talking
     to the tutor is as real as one made with the patient.
  3. Commitments are persisted (``debrief_commitments``) and checked by the
     NEXT session's analysis prompt, so "I'll ask about the patient's ideas
     earlier" becomes a tracked kept/missed habit instead of a forgotten
     good intention.

Everything here is best-effort: extraction failures must never break the
debrief window or lose the chat (which is already saved turn-by-turn).
"""
from __future__ import annotations

import json
from typing import Optional

from app.db.database import log_event

# Debrief turns are conversational; a student who only said "ok thanks" has
# produced nothing worth mining. Require some real engagement first.
MIN_LEARNER_TURNS = 2
MIN_LEARNER_CHARS = 60

_EXTRACTION_PROMPT = """You are a medical education data analyst. Below is a Socratic debrief conversation between an AI attending-physician tutor and a medical student (an international medical graduate improving their spoken English), which took place right after a simulated clinical encounter.

Mine the STUDENT's messages for durable learning signal.

=== DEBRIEF CONVERSATION ===
{chat_text}

=== FEEDBACK THE STUDENT RECEIVED BEFORE THE DEBRIEF (context only) ===
{analysis_summary}

Return ONLY valid JSON with exactly this schema:
{{
  "corrections": [
    {{
      "original": "<exact flawed English the STUDENT wrote/said in the debrief>",
      "corrected": "<natural professional English version>",
      "explanation": "<one sentence: why the corrected form is better>",
      "category": "<grammar|vocabulary|natural-phrasing|register>"
    }}
  ],
  "commitments": [
    {{
      "text": "<one concrete, observable behavior the student agreed or resolved to do differently in a future encounter, phrased as an imperative, e.g. 'Ask about the patient's own ideas and concerns before presenting the plan'>",
      "focus_area": "<communication|clinical_reasoning|language|empathy|structure>"
    }}
  ],
  "key_insights": ["<up to 3 short takeaways the student reached during the debrief>"],
  "reflection_quality": "<low|medium|high — how specifically and honestly the student reflected>",
  "reflection_summary": "<1-2 sentences summarizing what the student realized>"
}}

Rules:
- corrections: only REAL English-language mistakes present in the student's debrief messages (max 5, most impactful first). Never invent one; return [] if their English was clean. Ignore casual chat register — the debrief is informal, so only flag wording a US colleague would actually find wrong or confusing.
- commitments: only include intentions the STUDENT expressed or explicitly agreed to (max 3). A tutor suggestion the student ignored is NOT a commitment. Each must be checkable from a future transcript.
- Write commitments in English regardless of the language the student used.
- If the conversation contains no usable signal, return the schema with empty lists.
"""


def _format_chat(messages: list[dict]) -> str:
    """Linearize the stored chat, skipping the injected kickoff turn."""
    lines = []
    for msg in messages or []:
        if not isinstance(msg, dict):
            continue
        role = msg.get("role")
        text = str(msg.get("content") or "").strip()
        if not text:
            continue
        if role == "user":
            lines.append(f"STUDENT: {text}")
        elif role == "assistant":
            lines.append(f"TUTOR: {text}")
    return "\n".join(lines)


def learner_engagement(messages: list[dict], kickoff_message: str = "") -> tuple[int, int]:
    """(real learner turn count, total learner chars) excluding the kickoff."""
    turns = 0
    chars = 0
    for msg in messages or []:
        if not isinstance(msg, dict) or msg.get("role") != "user":
            continue
        text = str(msg.get("content") or "").strip()
        if not text or (kickoff_message and text == kickoff_message):
            continue
        turns += 1
        chars += len(text)
    return turns, chars


def worth_extracting(messages: list[dict], kickoff_message: str = "") -> bool:
    turns, chars = learner_engagement(messages, kickoff_message)
    return turns >= MIN_LEARNER_TURNS and chars >= MIN_LEARNER_CHARS


def build_extraction_prompt(messages: list[dict], analysis: Optional[dict]) -> str:
    summary = ""
    if isinstance(analysis, dict):
        summary_parts = {}
        if analysis.get("summary_feedback"):
            summary_parts["summary_feedback"] = analysis["summary_feedback"]
        if analysis.get("overall_scores"):
            summary_parts["overall_scores"] = analysis["overall_scores"]
        summary = json.dumps(summary_parts, indent=2, ensure_ascii=False)
    chat_text = _format_chat(messages)
    # The chat is student-paced and can grow long; keep the freshest part —
    # commitments overwhelmingly appear near the end of a debrief.
    if len(chat_text) > 12000:
        chat_text = "…(earlier turns truncated)…\n" + chat_text[-12000:]
    return _EXTRACTION_PROMPT.format(
        chat_text=chat_text or "(empty)",
        analysis_summary=summary or "(not available)",
    )


def _sanitize_insights(raw: dict) -> dict:
    """Clamp and type-check the model output so downstream code can trust it."""
    insights: dict = {
        "corrections": [],
        "commitments": [],
        "key_insights": [],
        "reflection_quality": "",
        "reflection_summary": "",
    }
    if not isinstance(raw, dict):
        return insights
    for c in (raw.get("corrections") or [])[:5]:
        if not isinstance(c, dict):
            continue
        corrected = str(c.get("corrected") or "").strip()
        if not corrected:
            continue
        insights["corrections"].append({
            "original": str(c.get("original") or "").strip(),
            "corrected": corrected,
            "explanation": str(c.get("explanation") or "").strip(),
            "category": str(c.get("category") or "other").strip(),
        })
    for c in (raw.get("commitments") or [])[:3]:
        if not isinstance(c, dict):
            continue
        text = str(c.get("text") or "").strip()
        if not text:
            continue
        insights["commitments"].append({
            "text": text,
            "focus_area": str(c.get("focus_area") or "").strip(),
        })
    insights["key_insights"] = [
        str(k).strip() for k in (raw.get("key_insights") or [])[:3]
        if str(k or "").strip()
    ]
    quality = str(raw.get("reflection_quality") or "").strip().lower()
    if quality in ("low", "medium", "high"):
        insights["reflection_quality"] = quality
    insights["reflection_summary"] = str(raw.get("reflection_summary") or "").strip()
    return insights


def _mock_insights(messages: list[dict]) -> dict:
    """Deterministic dev-mode result so the whole loop is testable offline."""
    return _sanitize_insights({
        "corrections": [{
            "original": "I think I did explain good the diagnosis.",
            "corrected": "I think I explained the diagnosis well.",
            "explanation": "'Explain well' (adverb) is the natural form; 'did explain good' mixes emphasis with an adjective.",
            "category": "grammar",
        }],
        "commitments": [{
            "text": "Summarize the plan back to the patient and check their understanding before ending the visit",
            "focus_area": "communication",
        }],
        "key_insights": ["Closing the visit with a teach-back check prevents misunderstandings."],
        "reflection_quality": "medium",
        "reflection_summary": "The student recognized they ended the encounter without confirming patient understanding.",
    })


def extract_debrief_insights(
    messages: list[dict],
    analysis: Optional[dict],
    backend: str,
) -> dict:
    """One LLM pass over the debrief chat → sanitized insights dict. Raises on failure."""
    if backend == "demo":
        return _mock_insights(messages)
    from app.analysis.analysis_providers import call_analysis
    from app.analysis.feedback_engine import _parse_analysis_json
    prompt = build_extraction_prompt(messages, analysis)
    raw_text, _usage = call_analysis(backend, prompt, domain="clinical")
    return _sanitize_insights(_parse_analysis_json(raw_text))


def ingest_debrief_insights(session_id: Optional[int], insights: dict) -> None:
    """Feed sanitized insights into the persistent learning loop.

    Corrections go through the same fuzzy-identity SRS upsert as encounter
    corrections. Absence credit is deliberately NOT registered here: a debrief
    is a short reflective chat, and not repeating a tracked mistake in it is
    weak evidence compared to a full encounter.
    """
    if not insights:
        return
    try:
        from app.analysis.srs_engine import ingest_corrections
        ingest_corrections(insights.get("corrections") or [], session_id)
    except Exception:
        pass
    try:
        from app.db import queries
        for c in insights.get("commitments") or []:
            queries.add_debrief_commitment(
                session_id, c.get("text", ""), c.get("focus_area", "")
            )
    except Exception:
        pass
    if session_id:
        try:
            from app.db import queries
            queries.save_debrief_insights(session_id, json.dumps(insights))
        except Exception:
            pass


def run_debrief_extraction(
    session_id: Optional[int],
    messages: list[dict],
    analysis: Optional[dict],
    kickoff_message: str = "",
) -> Optional[dict]:
    """Extract + ingest at debrief close. Never raises; returns insights or None."""
    try:
        if not worth_extracting(messages, kickoff_message):
            return None
        from app.analysis.feedback_engine import _resolve_feedback_backend
        backend = _resolve_feedback_backend()
        insights = extract_debrief_insights(messages, analysis, backend)
        # Record how much conversation the extraction covered so re-opening
        # the same debrief and closing it unchanged can skip a duplicate call.
        turns, _ = learner_engagement(messages, kickoff_message)
        insights["extracted_from_turns"] = turns
        ingest_debrief_insights(session_id, insights)
        log_event(
            "INFO",
            "Debrief insights extracted: "
            f"{len(insights.get('corrections') or [])} correction(s), "
            f"{len(insights.get('commitments') or [])} commitment(s)",
            session_id=session_id,
        )
        return insights
    except Exception as exc:
        log_event("WARNING", f"Debrief extraction failed (non-fatal): {exc}",
                  session_id=session_id)
        return None


def already_extracted(session: dict, messages: list[dict], kickoff_message: str = "") -> bool:
    """True if saved insights already cover the current conversation length."""
    try:
        saved = json.loads(session.get("debrief_insights") or "null")
    except (TypeError, ValueError):
        return False
    if not isinstance(saved, dict):
        return False
    turns, _ = learner_engagement(messages, kickoff_message)
    return int(saved.get("extracted_from_turns") or -1) >= turns
