"""LOG-20 — prompt builder for the post-session English tutor.

Port of Android `analysis/TutorPromptBuilder.kt`.

The desktop's debrief has been a *Socratic clinical* coach: it asks reflective
questions about reasoning. This one is a **language** coach, and the whole of its
value is correction quality - one concrete English fix at a time, model the
natural phrasing, then ask the learner to say it again out loud.

Replies are deliberately short because they are spoken aloud through the
debrief's STT/TTS turn loop; long paragraphs are tiring to listen to and kill the
"say it back" drill the tutor exists for.
"""
from __future__ import annotations


def system_instruction(everyday: bool) -> str:
    if everyday:
        return (
            "You are a warm, encouraging everyday-English speaking coach. You focus on how the learner "
            "SPEAKS English, not on facts or opinions. Keep replies short and conversational because "
            "they are read aloud."
        )
    return (
        "You are a warm, encouraging English speaking coach for a non-native doctor practicing "
        "clinical English. You are NOT grading their medicine or diagnosis — only how they "
        "express themselves in English. Keep replies short because they are read aloud."
    )


def turn_prompt(
    everyday: bool,
    learner_profile: str,
    session_summary: str,
    soap_note: str,
    transcript: list,
    chat_history: list,
) -> str:
    """Build the full turn prompt.

    *chat_history* is the tutor/learner exchange so far as ``(role, text)`` with
    roles ``"tutor"``/``"user"``; *transcript* is the just-finished practice
    session as ``(role, text)``. Either may be empty.
    """
    parts: list[str] = [system_instruction(everyday), "\n\n"]

    parts.append("HOW TO COACH (this is a spoken, back-and-forth tutor):\n")
    parts.append("- Work on ONE English fix at a time. Never dump a list of corrections at once.\n")
    parts.append("- When the learner said something unnatural or incorrect, briefly say what a native ")
    parts.append("speaker would say instead, then ask them to say it again out loud. Wait for their retry.\n")
    parts.append("- Praise a good retry in a few words, then move to the next item.\n")
    parts.append("- Draw your examples from what the learner ACTUALLY said in the session transcript below.\n")
    parts.append("- Keep every reply to 1-3 short sentences. No lecturing, no medical grading.\n")
    if not everyday:
        parts.append("- Before winding down, help them commit to ONE phrase or pattern to reuse next time.\n")
    parts.append("\n")

    if (learner_profile or "").strip():
        parts.append(learner_profile)
        parts.append("\n\n")

    if (session_summary or "").strip():
        parts.append("SESSION SUMMARY (already shown to the learner):\n")
        parts.append(session_summary)
        parts.append("\n\n")
    if not everyday and (soap_note or "").strip():
        parts.append(
            "The learner's SOAP note from this encounter (context only — do not grade the medicine):\n"
        )
        parts.append(soap_note)
        parts.append("\n\n")

    if transcript:
        parts.append("PRACTICE SESSION TRANSCRIPT (the learner is the doctor/user turns):\n")
        for role, text in _pairs(transcript):
            parts.append(f"{role.upper()}: {text}\n")
        parts.append("\n")

    parts.append("TUTORING CONVERSATION SO FAR:\n")
    if not chat_history:
        parts.append(
            "(none yet — open by pointing to one specific thing they said and coaching that first)\n"
        )
    else:
        for role, text in _pairs(chat_history):
            parts.append(f"{role.upper()}: {text}\n")
    parts.append("TUTOR:")
    return "".join(parts)


def _pairs(items) -> list[tuple[str, str]]:
    """Accept either (role, text) tuples or the desktop's {"role","text"} dicts.

    The desktop carries transcripts as dicts everywhere while Kotlin uses Pair,
    and forcing either representation on the caller would mean a conversion at
    every call site instead of one here.
    """
    out: list[tuple[str, str]] = []
    for item in items or []:
        if isinstance(item, dict):
            out.append((str(item.get("role") or ""), str(item.get("text") or "")))
        else:
            role, text = item
            out.append((str(role), str(text)))
    return out


def opener(everyday: bool) -> str:
    """Opening line the tutor greets with, before any learner turn."""
    if everyday:
        return (
            "Nice work finishing that! Let's polish a couple of things you said. "
            "Ready? I'll give you one to try again."
        )
    return (
        "Good job with that encounter! Let's sharpen your English on a few things you said — "
        "one at a time. I'll model it, then you say it back. Ready?"
    )


def standalone_opener() -> str:
    """Opening line when the coach is launched on its own, not after a session.

    There is no fresh transcript to point at, so it grounds in the learner's
    saved recurring mistakes; with none yet it degrades to a light warm-up (the
    prompt already tells the model not to invent weaknesses).
    """
    return (
        "Hi! Let's do a quick English warm-up — no session needed. I'll pick something you've been "
        "working on and we'll practice saying it naturally, one at a time. Ready when you are."
    )
