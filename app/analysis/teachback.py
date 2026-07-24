"""Lecture Teach-back (Feynman mode) — personas, lecture condensing, case building.

A pre-clinical student pastes today's lecture material (notes, slide text, or a
YouTube transcript), optionally condenses it, picks a persona (confused
classmate / viva professor / friendly tutor), and teaches the material aloud.

Condensing has two paths so the student controls API spend:
1. ``condense_via_api`` — one cheap text call on the user's configured
   feedback backend (the same key the post-session analysis already uses).
2. ``build_clipboard_prompt`` — a ready-made prompt the student copies into
   their own AI subscription (ChatGPT/Claude/Gemini chat); they paste the
   resulting outline back into the app. Zero API cost.

Either way the realtime voice session only ever receives the condensed
outline, keeping the live system prompt far inside the realtime models'
context budgets regardless of how huge the original lecture was.
"""
import json
import os

import config

# Material longer than this (chars) almost certainly wants condensing before a
# voice session; the UI warns above it. ~12k chars ≈ 3-4k tokens of prompt.
CONDENSE_RECOMMENDED_OVER = 12_000

# Cap what we store on the case / inject into the persona, so a student who
# insists on starting with raw material can't blow up the live session prompt.
MAX_MATERIAL_CHARS = 24_000

CONDENSE_INSTRUCTIONS = """You are helping a first-year medical student prepare to TEACH a lecture aloud in English (Feynman technique). Condense the lecture material below into a compact teaching outline, in English, under 600 words, with exactly these sections:

TOPIC: one line naming the topic.
BIG PICTURE: 2-3 sentences a student should open with.
KEY CONCEPTS: 5-10 numbered concepts; for each, 1-2 plain-English sentences capturing the mechanism or idea (keep essential technical terms, define them briefly).
KEY FACTS & NUMBERS: the must-know values, classifications, or named items as short bullets.
LIKELY EXAM QUESTIONS: 6-10 short questions an examiner would ask, ordered from basic recall to deeper 'why/what-if'.

Output plain text only (no markdown tables, no commentary before or after)."""


# ── Personas ──────────────────────────────────────────────────────────────────

def load_personas() -> list[dict]:
    """Teach-back personas from data/cases/teachback/, sorted by name."""
    personas = []
    if not os.path.isdir(config.TEACHBACK_DIR):
        return personas
    for fname in sorted(os.listdir(config.TEACHBACK_DIR)):
        if not fname.endswith(".json"):
            continue
        try:
            with open(os.path.join(config.TEACHBACK_DIR, fname), encoding="utf-8") as f:
                data = json.load(f)
            if data.get("persona_template"):
                personas.append(data)
        except Exception:
            pass
    personas.sort(key=lambda p: p.get("name", ""))
    return personas


def build_teachback_case(persona: dict, material: str) -> dict:
    """Dynamic case dict compatible with SessionBase.

    The material is substituted into the persona and also stored on the case
    (``lecture_material``) so the post-session analysis sees it as ground truth
    via raw_case_json.
    """
    material = (material or "").strip()[:MAX_MATERIAL_CHARS]
    # str.replace, not .format — lecture text routinely contains braces.
    persona_text = persona["persona_template"].replace("{material}", material)
    return {
        "id": persona.get("id", "teachback"),
        "system": "teachback",
        "difficulty": "beginner",
        "eval_template": persona.get("eval_template", "teachback"),
        "learner_level": "preclinical",
        "coaching_mode": bool(persona.get("coaching_mode")),
        "patient_name": persona.get("name", "Teach-back"),
        "chief_complaint": "Lecture teach-back — explain your own study material aloud",
        "persona_override": persona_text,
        "kickoff_text": persona.get("kickoff_text"),
        "lecture_material": material,
        "suggested_questions": [],
        "phrase_categories": [
            {
                "name": "Teaching moves",
                "phrases": [
                    "The big picture is…",
                    "In simple terms, that means…",
                    "Think of it like…  (analogy)",
                    "The reason this happens is…",
                    "Let me put that another way.",
                    "To sum up the whole topic…",
                ],
            }
        ],
    }


def load_teachback_eval() -> dict | None:
    path = os.path.join(config.EVAL_DIR, "teachback.json")
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


# ── Condensing ────────────────────────────────────────────────────────────────

def build_clipboard_prompt(material: str) -> str:
    """The full prompt the student pastes into their own AI subscription."""
    return (
        f"{CONDENSE_INSTRUCTIONS}\n\n"
        "LECTURE MATERIAL:\n"
        f"{(material or '').strip()}"
    )


def condense_via_api(material: str) -> tuple[str, dict]:
    """Condense the lecture with the user's configured feedback backend.

    Returns ``(outline_text, usage)``. Raises ValueError for missing key/SDK
    (same contract as the analysis call) so the UI can show the message.
    """
    from app.analysis.analysis_providers import call_analysis
    from app.analysis.feedback_engine import _resolve_feedback_backend
    backend = _resolve_feedback_backend()
    # All three providers are driven in JSON mode, so wrap the plain-text
    # outline in a one-key JSON object.
    prompt = (
        f"{CONDENSE_INSTRUCTIONS}\n\n"
        'Return ONLY a valid JSON object: {"outline": "<the plain-text outline>"}\n\n'
        "LECTURE MATERIAL:\n"
        f"{(material or '').strip()}"
    )
    raw_text, usage = call_analysis(backend, prompt)
    try:
        outline = json.loads(raw_text).get("outline", "")
    except (ValueError, TypeError):
        outline = ""
    if not isinstance(outline, str) or not outline.strip():
        # Model ignored the JSON wrapper but may still have produced a usable
        # outline — fall back to the raw text rather than failing.
        outline = raw_text
    return outline.strip(), usage
