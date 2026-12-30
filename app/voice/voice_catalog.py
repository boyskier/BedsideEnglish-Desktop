"""LOG-29a — which prebuilt voice a session speaks with.

Port of Android ``voice/VoiceCatalog.kt``.

Without this every conversation sounds like the same person regardless of the
accent and delivery instructions in the prompt: those change *how* a fixed voice
talks, never which voice it is. Twelve encounters with twelve different patients
in one voice is not listening practice.

The gender labels are this app's own best-effort classification from each
provider's public voice-style descriptions and widely reported listening
comparisons. Neither Google nor OpenAI publishes an official gender label for
their prebuilt voices, so this is not a vendor guarantee — it is used only to
avoid giving a female patient a male voice, and to honour the learner's choice
in gender-sensitive Survival scenarios.
"""
from __future__ import annotations

import json
import random
from dataclasses import dataclass
from enum import Enum
from typing import Any, Mapping, Sequence


class VoiceGender(Enum):
    MALE = "male"
    FEMALE = "female"


@dataclass(frozen=True)
class VoiceOption:
    name: str
    gender: VoiceGender


#: Gemini Live prebuilt voices. The original eight are guaranteed on every Live
#: model generation; the rest of the 30-voice TTS set is exposed by the
#: native-audio Live models this app targets.
GEMINI_VOICES: list[VoiceOption] = [
    VoiceOption("Zephyr", VoiceGender.FEMALE),
    VoiceOption("Puck", VoiceGender.MALE),
    VoiceOption("Charon", VoiceGender.MALE),
    VoiceOption("Kore", VoiceGender.FEMALE),
    VoiceOption("Fenrir", VoiceGender.MALE),
    VoiceOption("Leda", VoiceGender.FEMALE),
    VoiceOption("Orus", VoiceGender.MALE),
    VoiceOption("Aoede", VoiceGender.FEMALE),
    VoiceOption("Callirrhoe", VoiceGender.FEMALE),
    VoiceOption("Autonoe", VoiceGender.FEMALE),
    VoiceOption("Enceladus", VoiceGender.MALE),
    VoiceOption("Iapetus", VoiceGender.MALE),
    VoiceOption("Umbriel", VoiceGender.MALE),
    VoiceOption("Algieba", VoiceGender.MALE),
    VoiceOption("Despina", VoiceGender.FEMALE),
    VoiceOption("Erinome", VoiceGender.FEMALE),
    VoiceOption("Algenib", VoiceGender.MALE),
    VoiceOption("Rasalgethi", VoiceGender.MALE),
    VoiceOption("Laomedeia", VoiceGender.FEMALE),
    VoiceOption("Achernar", VoiceGender.FEMALE),
    VoiceOption("Alnilam", VoiceGender.MALE),
    VoiceOption("Schedar", VoiceGender.MALE),
    VoiceOption("Gacrux", VoiceGender.FEMALE),
    VoiceOption("Pulcherrima", VoiceGender.FEMALE),
    VoiceOption("Achird", VoiceGender.MALE),
    VoiceOption("Zubenelgenubi", VoiceGender.MALE),
    VoiceOption("Vindemiatrix", VoiceGender.FEMALE),
    VoiceOption("Sadachbia", VoiceGender.MALE),
    VoiceOption("Sadaltager", VoiceGender.MALE),
    VoiceOption("Sulafat", VoiceGender.FEMALE),
]

#: OpenAI Realtime voices. fable/onyx/nova exist on the older TTS endpoint but
#: are not offered on the Realtime models, so they are excluded.
OPENAI_VOICES: list[VoiceOption] = [
    VoiceOption("alloy", VoiceGender.MALE),
    VoiceOption("ash", VoiceGender.MALE),
    VoiceOption("ballad", VoiceGender.MALE),
    VoiceOption("cedar", VoiceGender.MALE),
    VoiceOption("coral", VoiceGender.FEMALE),
    VoiceOption("echo", VoiceGender.MALE),
    VoiceOption("marin", VoiceGender.FEMALE),
    VoiceOption("sage", VoiceGender.FEMALE),
    VoiceOption("shimmer", VoiceGender.FEMALE),
    VoiceOption("verse", VoiceGender.MALE),
]


def voices_for(provider: str) -> list[VoiceOption]:
    return OPENAI_VOICES if provider == "openai" else GEMINI_VOICES


def random_voice(provider: str, gender: VoiceGender | None = None) -> VoiceOption:
    """A random voice, constrained to ``gender`` when the pool allows it.

    Falls back to the full pool rather than raising: a provider whose voices are
    all one gender must still return a voice, because the alternative is a
    session that cannot start.
    """
    pool = voices_for(provider)
    candidates = [v for v in pool if v.gender == gender] if gender is not None else pool
    return random.choice(candidates or pool)


def voice_for_key(
    provider: str, seed_key: str, gender: VoiceGender | None = None
) -> VoiceOption:
    """The same voice every time for the same key.

    Used where a cached clip and a freshly synthesized one for the same key must
    agree — Listening Lab narration keyed by drill+accent+gender. A random pick
    there would silently re-roll the voice between the cache write and the next
    read, and the learner would hear two narrators for one drill.
    """
    pool = voices_for(provider)
    candidates = [v for v in pool if v.gender == gender] if gender is not None else pool
    candidates = candidates or pool
    return candidates[_java_string_hash(seed_key) % len(candidates)]


def parse_gender(raw: str | None) -> VoiceGender | None:
    value = (raw or "").strip().lower()
    if value in ("male", "m"):
        return VoiceGender.MALE
    if value in ("female", "f"):
        return VoiceGender.FEMALE
    return None


def gender_constraint_for(mode: str, case_json: str | Mapping[str, Any]) -> VoiceGender | None:
    """The gender this session's voice should be constrained to, if any.

    An Encounter or Follow-up case's own ``gender`` (so a female patient does not
    get a male voice), or a Survival case's learner-chosen
    ``voice_gender_preference``. Every other mode is unconstrained.
    """
    if isinstance(case_json, Mapping):
        data: Any = case_json
    else:
        try:
            data = json.loads(case_json or "")
        except Exception:
            return None
    if not isinstance(data, Mapping):
        return None
    if mode == 'kmle_cpx':
        from app.analysis.kmle_cpx import speaker_gender
        raw = speaker_gender(data)
    elif mode in ("encounter", "follow_up"):
        raw = data.get("gender")
    elif mode == "survival":
        raw = data.get("voice_gender_preference")
    else:
        raw = ""
    return parse_gender(raw if isinstance(raw, str) else "")


def _java_string_hash(value: str) -> int:
    """`String.hashCode()` with JVM's 32-bit wrap, then Kotlin's `floorMod`.

    Python's own `hash()` is salted per process, so using it would give a
    *different* voice on every launch for the same key — the exact failure this
    function exists to prevent. The wrap has to be reproduced too, or a long
    seed key picks a different voice than Android does.
    """
    result = 0
    for char in value:
        result = (result * 31 + ord(char)) & 0xFFFFFFFF
    if result >= 0x80000000:
        result -= 0x100000000
    return result


def catalog_names(provider: str) -> Sequence[str]:
    return [voice.name for voice in voices_for(provider)]


__all__ = [
    "GEMINI_VOICES",
    "OPENAI_VOICES",
    "VoiceGender",
    "VoiceOption",
    "catalog_names",
    "gender_constraint_for",
    "parse_gender",
    "random_voice",
    "voice_for_key",
    "voices_for",
]
