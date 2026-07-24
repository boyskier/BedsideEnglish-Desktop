"""
Audio-based pronunciation analysis using Gemini.

Sends the student's buffered mic audio to Gemini 2.0 Flash along with
the session transcript as context.  Returns pronunciation corrections in
the same dict format as grammar/vocabulary corrections so they feed
straight into the existing SRS loop.

Gated on the 'pronunciation_analysis_enabled' setting (optional).
Requires headphones to avoid echo (mic captures speaker output).
Max audio buffer: _MAX_BYTES bytes inline (≈ 3 min at 16 kHz PCM16).
"""
import json
import os

# L1-specific focus areas (parallel to prompt_builder.L1_INTERFERENCE_PROFILES)
_L1_NAMES = {
    "ko": "Korean",
    "zh": "Mandarin Chinese",
    "es": "Spanish",
    "ar": "Arabic",
    "hi": "Hindi/Urdu",
    "tl": "Tagalog/Filipino",
}

_L1_FOCUS = {
    "ko": (
        "r/l confusion ('right'→'light', 'laboratory'→'labolatory'), "
        "f/p substitution ('coffee'→'coppy'), "
        "th→d/t ('the'→'de', 'three'→'tree'), "
        "final consonant release adding vowel (e.g. 'chest pain'→'chest-uh pain'), "
        "wrong stress on medical terms ('ABdomen' instead of 'abDOmen', 'LAboratory' instead of 'laBOratory')"
    ),
    "zh": (
        "final consonant dropping, l/n confusion, tone-based stress transfer, "
        "wrong syllable stress, vowel length, sh/s and zh/z distinctions"
    ),
    "es": (
        "vowel reduction (English schwa omitted), b/v conflation, "
        "epenthetic vowel before initial s+consonant ('especial'), "
        "word-final consonant cluster simplification"
    ),
    "ar": (
        "p/b confusion ('patient'→'batient'), "
        "vowel length distinction, "
        "th→s/z or th→d substitution, "
        "uvular vs velar consonant transfer"
    ),
    "hi": (
        "retroflex consonant transfer (dental vs retroflex d/t), "
        "aspirated vs unaspirated stops, vowel length, "
        "w/v confusion, schwa deletion"
    ),
    "tl": (
        "f/p confusion, vowel reduction, "
        "final consonant cluster simplification, "
        "ng- initial sound transfer"
    ),
}

_CLINICAL_PROMPT = """\
You are an expert medical English pronunciation coach.
The student's native language is {l1_name}.

Below is a transcript of what the student said during a medical practice session (for reference):
<transcript>
{transcript}
</transcript>

Listen to the audio recording and identify ONLY clear, clinically significant pronunciation \
errors caused by {l1_name} L1 interference.
Focus specifically on: {focus}

Rules:
- Only report errors that are noticeable and would impede understanding by a patient or examiner.
- Ignore minor accent features that do not affect intelligibility.
- Limit output to at most 5 items (the most impactful ones).
- If the audio is unclear, too short, or no significant errors found, return an empty array.

Return ONLY a valid JSON array, nothing else:
[
  {{
    "word": "<the word/phrase as pronounced>",
    "issue": "<brief description of the error>",
    "correction": "<how to say it correctly>",
    "severity": "minor|moderate|major"
  }}
]"""

_EVERYDAY_PROMPT = """\
You are an expert pronunciation and intelligibility coach for practical,
everyday spoken English. The learner's native language is {l1_name}.

Below is a transcript of what the learner said in an ordinary real-life
conversation (for reference):
<transcript>
{transcript}
</transcript>

Listen to the audio and identify ONLY clear pronunciation issues caused by
{l1_name} L1 interference that could make this specific everyday message hard
to understand. Focus on: {focus}

Rules:
- Judge intelligibility, not whether the learner sounds native.
- Do not introduce medical vocabulary, patients, examiners, or clinical advice.
- Ignore harmless accent features and report at most 5 useful items.
- If audio is unclear, too short, or no meaningful issue is audible, return [].

Return ONLY a valid JSON array, nothing else:
[
  {{
    "word": "<the word/phrase as pronounced>",
    "issue": "<brief description>",
    "correction": "<clearer pronunciation guidance>",
    "severity": "minor|moderate|major"
  }}
]"""

_EVERYDAY_KOREAN_FOCUS = (
    "r/l distinction ('right' vs 'light'), f/p distinction ('coffee'), "
    "th sounds ('three', 'this'), final consonants, consonant clusters, "
    "vowel insertion after final consonants, and word stress in common phrases"
)

# Cap inline audio at ~6 MB → ~3 min of 16 kHz PCM16 mono
MAX_AUDIO_BYTES = 6 * 1024 * 1024


def analyze_pronunciation(
    audio_bytes: bytes,
    transcript: list[dict],
    l1_lang: str = "ko",
    sample_rate: int = 16000,
    domain: str = "clinical",
) -> list[dict]:
    """
    Call Gemini with the session audio and return pronunciation corrections.
    Returns [] on any error (graceful degradation — pronunciation is optional).
    """
    if not audio_bytes or len(audio_bytes) < 3200:
        return []

    api_key = os.environ.get("GEMINI_API_KEY", "")
    if not api_key:
        return []

    try:
        import google.genai as genai
        from google.genai import types as gtypes
    except ImportError:
        return []

    # Trim to inline limit
    audio_data = audio_bytes[:MAX_AUDIO_BYTES]

    user_text = " … ".join(
        t.get("text", "") for t in transcript if t.get("role") == "user"
    )

    l1_name = _L1_NAMES.get(l1_lang, "unknown")
    everyday = str(domain or "").lower() in {"everyday", "survival"}
    focus = _L1_FOCUS.get(l1_lang, "general pronunciation clarity")
    if everyday and l1_lang == "ko":
        focus = _EVERYDAY_KOREAN_FOCUS
    prompt_template = _EVERYDAY_PROMPT if everyday else _CLINICAL_PROMPT
    prompt = prompt_template.format(
        l1_name=l1_name,
        transcript=user_text[:3000],
        focus=focus,
    )

    try:
        client = genai.Client(api_key=api_key)
        response = client.models.generate_content(
            model="gemini-2.0-flash",
            contents=[
                gtypes.Part(
                    inline_data=gtypes.Blob(
                        data=audio_data,
                        mime_type=f"audio/pcm;rate={sample_rate}",
                    )
                ),
                gtypes.Part(text=prompt),
            ],
        )
        raw = (response.text or "").strip()

        # Strip markdown fences if present
        if raw.startswith("```"):
            raw = raw.split("```")[1]
            if raw.startswith("json"):
                raw = raw[4:]
        raw = raw.strip()

        items = json.loads(raw)
        if not isinstance(items, list):
            return []

        corrections = []
        for item in items:
            if not isinstance(item, dict) or not item.get("word"):
                continue
            word = str(item.get("word", "")).strip()
            issue = str(item.get("issue", "")).strip()
            correction = str(item.get("correction", "")).strip()
            severity = item.get("severity", "moderate")
            if not word or not correction:
                continue
            corrections.append({
                "turn_index": None,
                "original": word,
                "corrected": correction,
                "explanation": f"[Pronunciation – {severity}] {issue}",
                "category": "pronunciation",
            })
        return corrections

    except Exception:
        return []
