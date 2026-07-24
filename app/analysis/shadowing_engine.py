"""
Shadowing material generator.

1. Picks 1-3 student turns where language improvement would have most impact.
2. Rewrites each with a domain-specific clinical or everyday-speaking prompt.
3. Offers TTS synthesis (OpenAI tts-1) so the student can *listen then imitate*.

The text generation is free-choice: whichever feedback backend is configured.
TTS synthesis requires an OpenAI API key and is attempted lazily (on button click).
"""
import json
import os
import wave
import io
import tempfile
from typing import Optional, Tuple

_CLINICAL_SHADOW_PROMPT = """\
You are a senior attending physician and expert medical English coach.

Read the following transcript from a medical student's practice session.
Select the 1 to 3 student turns where improving the English would make the
BIGGEST difference to how professional and clear they sound.

For each selected turn, write an ideal attending-level restatement:
- Natural, empathetic, confident English (not textbook stiff).
- Keep each restatement under 60 words.
- Prioritise turns with grammar errors, Konglish, awkward phrasing, or missed
  rapport-building opportunities.

Return ONLY a valid JSON array, nothing else:
[
  {{
    "turn_index": <int from the transcript>,
    "student_said": "<exact student text>",
    "ideal_version": "<ideal attending restatement>",
    "why": "<one sentence: what makes the ideal version better>"
  }}
]

Transcript:
{transcript_text}
"""

_EVERYDAY_SHADOW_PROMPT = """\
You are an expert coach for practical, everyday spoken English for adults.

Read this transcript from an ordinary real-life conversation. Select the 1 to
3 USER turns where a small change would most improve real-world communication.

For each selected turn, write a natural alternative that a person could
actually say in that moment:
- Preserve the user's intended meaning and the immediate conversational job.
- A short answer, clarification request, polite refusal, or exit can be ideal;
  never make it longer merely to sound advanced.
- Prefer common, easy-to-retrieve wording over idioms or impressive vocabulary.
- Keep each alternative under 35 words and do not introduce medical content.

Return ONLY a valid JSON array, nothing else:
[
  {{
    "turn_index": <int from the transcript>,
    "student_said": "<exact user text>",
    "ideal_version": "<natural everyday alternative>",
    "why": "<one sentence: why it fits this real-life moment better>"
  }}
]

Transcript:
{transcript_text}
"""


def generate_shadowing_items(
    transcript: list[dict],
    corrections: list[dict],
    feedback_backend: str = "claude",
    domain: str = "clinical",
) -> list[dict]:
    """
    Generate 1-3 shadowing items from the session transcript.
    Returns [] on failure (shadowing is supplementary, never blocks feedback).
    """
    try:
        if transcript is None:
            return []
        
        user_turns = []
        for t in transcript:
            if not t or not isinstance(t, dict):
                continue
            if t.get("role") == "user":
                if "text" not in t:
                    continue
                user_turns.append(t)

        if len(user_turns) < 2:
            return []

        transcript_text_parts = []
        for i, t in enumerate(transcript):
            if not t or not isinstance(t, dict):
                continue
            role = t.get("role")
            text = t.get("text")
            if role is None or text is None:
                continue
            turn_idx = t.get("turn_index", i)
            transcript_text_parts.append(f"[{turn_idx}] {role.upper()}: {text}")

        transcript_text = "\n".join(transcript_text_parts)
        prompt_template = (
            _EVERYDAY_SHADOW_PROMPT
            if str(domain or "").lower() in {"everyday", "survival"}
            else _CLINICAL_SHADOW_PROMPT
        )
        prompt = prompt_template.format(transcript_text=transcript_text[:4500])

        raw = _call_llm(prompt, feedback_backend)

        if raw.startswith("```"):
            raw = raw.split("```")[1]
            if raw.startswith("json"):
                raw = raw[4:]
        items = json.loads(raw.strip())
        if not isinstance(items, list):
            return []
        valid = []
        for item in items:
            if isinstance(item, dict) and item.get("ideal_version"):
                valid.append({
                    "turn_index": item.get("turn_index"),
                    "student_said": str(item.get("student_said", "")).strip(),
                    "ideal_version": str(item.get("ideal_version", "")).strip(),
                    "why": str(item.get("why", "")).strip(),
                })
        return valid[:3]
    except Exception:
        return []


def _call_llm(prompt: str, backend: str) -> str:
    if backend == "gemini":
        import google.genai as genai
        client = genai.Client(api_key=os.environ.get("GEMINI_API_KEY", ""))
        resp = client.models.generate_content(model="gemini-2.0-flash", contents=prompt)
        return resp.text or ""

    if backend == "openai":
        from openai import OpenAI
        client = OpenAI(api_key=os.environ.get("OPENAI_API_KEY", ""))
        resp = client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[{"role": "user", "content": prompt}],
            max_tokens=1024,
        )
        return resp.choices[0].message.content or ""

    # Default: Claude Haiku (fast + cheap for this supplementary task)
    import anthropic
    client = anthropic.Anthropic(api_key=os.environ.get("ANTHROPIC_API_KEY", ""))
    msg = client.messages.create(
        model="claude-haiku-4-5-20251001",
        max_tokens=1024,
        messages=[{"role": "user", "content": prompt}],
    )
    if not getattr(msg, "content", None):
        raise ValueError("Claude API returned an empty content list (possible safety or billing block).")
    return msg.content[0].text


def synthesize_tts(text: str) -> Optional[Tuple[Optional[bytes], int]]:
    """
    Generate TTS audio via the user's preferred backend.
    Returns a tuple of (raw PCM16 bytes, sample_rate).
    Returns None if generation fails.
    """
    from app.db.queries import get_setting
    backend = get_setting("tts_backend", "windows")
    
    if backend == "openai":
        return _synthesize_openai(text)
    elif backend == "gemini":
        return _synthesize_gemini(text)
    else:
        return _synthesize_windows(text)

def _synthesize_windows(text: str) -> Optional[Tuple[Optional[bytes], int]]:
    try:
        import pyttsx3
        engine = pyttsx3.init()
        engine.setProperty('rate', 160) # slightly faster than default 200 is too fast, 160 is okay. wait, default is 200 on windows.
        
        fd, temp_path = tempfile.mkstemp(suffix=".wav")
        os.close(fd)
        
        engine.save_to_file(text, temp_path)
        engine.runAndWait()
        
        with wave.open(temp_path, 'rb') as wf:
            frames = wf.readframes(wf.getnframes())
            rate = wf.getframerate()
            
        os.remove(temp_path)
        return frames, rate
    except Exception as e:
        print(f"Windows TTS error: {e}")
        return None

def _synthesize_openai(text: str) -> Optional[Tuple[Optional[bytes], int]]:
    api_key = os.environ.get("OPENAI_API_KEY", "")
    if not api_key:
        return None
    try:
        from openai import OpenAI
        client = OpenAI(api_key=api_key)
        response = client.audio.speech.create(
            model="tts-1",
            voice="onyx",
            input=text[:500],
            response_format="pcm",
        )
        return response.content, 24000
    except Exception as e:
        print(f"OpenAI TTS error: {e}")
        return None

def _synthesize_gemini(text: str) -> Optional[Tuple[Optional[bytes], int]]:
    api_key = os.environ.get("GEMINI_API_KEY", "")
    if not api_key:
        return None
    try:
        import google.genai as genai
        from google.genai import types
        client = genai.Client(api_key=api_key)
        
        resp = client.models.generate_content(
            model="gemini-2.0-flash",
            contents=f"Read this sentence clearly and naturally, as a doctor speaking to a patient. Output ONLY the audio for this text, absolutely nothing else: {text}",
            config=types.GenerateContentConfig(
                response_modalities=["AUDIO"],
            )
        )
        
        for part in resp.candidates[0].content.parts:
            if part.inline_data:
                audio_bytes = part.inline_data.data
                try:
                    with wave.open(io.BytesIO(audio_bytes), 'rb') as wf:
                        frames = wf.readframes(wf.getnframes())
                        rate = wf.getframerate()
                        return frames, rate
                except wave.Error:
                    # If it's raw PCM 24kHz
                    return audio_bytes, 24000
        return None
    except Exception as e:
        print(f"Gemini TTS error: {e}")
        return None
