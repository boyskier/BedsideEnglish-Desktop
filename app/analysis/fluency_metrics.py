"""
Confidence and fluency signals derived purely from the transcript.
No API calls — fast, cheap, always runs.

Metrics returned by compute_fluency_metrics():
  user_word_count          total words spoken by the user
  user_turn_count          number of user turns
  words_per_minute         ts-based WPM (None when timestamps absent)
  filler_rate              fillers per 100 words
  talk_time_ratio          user words / (user + AI words)
  avg_response_gap_seconds mean gap between AI turn end and next user turn (proxy for
                           hesitation onset — NOT true speech-onset latency)
  very_short_turn_count    user turns with <= 3 words (freezing signal)
  confidence_band          friendly label: "finding your voice" / "warming up" / "speaking freely"

Backward-compatible aliases kept for callers that used the old schema:
  filler_count             raw filler word count
  filler_density           same value as filler_rate (per 100 words)
  avg_turn_length          average words per user turn
"""
import re

# Conservative filler set (word-boundary matched, case-insensitive).
# Listed from longest to shortest so multi-word fillers win in the regex.
_FILLERS = [
    "you know", "i mean", "sort of", "kind of",
    "um", "uh", "er", "erm",
    "like", "basically", "actually",
]

_FILLER_RE = re.compile(
    r'\b(' + '|'.join(re.escape(f) for f in _FILLERS) + r')\b',
    re.IGNORECASE,
)


def _is_partner_turn(turn: dict) -> bool:
    """A turn the conversation's *other side* actually said.

    "Not the learner" is not the same as "the partner". A Survival scene-change
    transcript also carries ``narrator`` turns — the app's own "[SCENE CHANGE]"
    stage directions, spoken by nobody. Counting those as partner speech inflates
    the AI word total, so a learner's talk-time ratio would fall *because* they
    accepted a scene change. Mirrors `FluencyMetrics.isPartnerTurn` on Android
    (ledger LOG-27 finding 17, prerequisite of LOG-13).
    """
    from app.analysis.session_mapper import NARRATOR_ROLE

    role = turn.get("role")
    return role != "user" and role != NARRATOR_ROLE


def compute_fluency_metrics(transcript: list[dict]) -> dict:
    """Confidence/fluency signals from the user's turns only.
    Rule-based, no LLM. Returns {} for empty/no-user transcripts."""
    if not transcript:
        return {}

    user_turns = [t for t in transcript if t.get("role") == "user"]
    if not user_turns:
        return {}

    combined = " ".join(t.get("text", "") for t in user_turns)
    words = combined.split()
    word_count = len(words)
    if word_count == 0:
        return {}

    filler_count = len(_FILLER_RE.findall(combined))
    filler_rate = round(filler_count / word_count * 100, 1)

    all_turns = transcript
    ai_words = sum(
        len(t.get("text", "").split())
        for t in all_turns
        if _is_partner_turn(t)
    )
    talk_time_ratio = round(word_count / max(word_count + ai_words, 1), 2)

    very_short_turn_count = sum(
        1 for t in user_turns if len(t.get("text", "").split()) <= 3
    )

    # ts-based metrics (only when timestamps present)
    words_per_minute = None
    avg_response_gap_seconds = None

    ai_role_turns = [t for t in all_turns if _is_partner_turn(t) and t.get("ts")]
    user_ts_turns = [t for t in user_turns if t.get("ts")]

    if user_ts_turns:
        first_ts = user_ts_turns[0]["ts"]
        last_ts = user_ts_turns[-1]["ts"]
        span = last_ts - first_ts
        if span > 0:
            words_per_minute = round(word_count / (span / 60), 1)

    if ai_role_turns and len(user_ts_turns) >= 1:
        gaps = []
        for ai_turn in ai_role_turns:
            ai_ts = ai_turn.get("ts")
            if ai_ts is None:
                continue
            # Find the next user turn after this AI turn
            next_user = next(
                (u for u in user_ts_turns if u["ts"] > ai_ts),
                None,
            )
            if next_user:
                gap = next_user["ts"] - ai_ts
                if 0 < gap < 60:  # ignore implausible gaps
                    gaps.append(gap)
        if gaps:
            avg_response_gap_seconds = round(sum(gaps) / len(gaps), 2)

    band = _confidence_band(word_count, filler_rate, very_short_turn_count, len(user_turns))

    return {
        "user_word_count": word_count,
        "user_turn_count": len(user_turns),
        "words_per_minute": words_per_minute,
        "filler_rate": filler_rate,
        "talk_time_ratio": talk_time_ratio,
        "avg_response_gap_seconds": avg_response_gap_seconds,
        "very_short_turn_count": very_short_turn_count,
        "confidence_band": band,
        # backward-compat aliases
        "filler_count": filler_count,
        "filler_density": filler_rate,
        "avg_turn_length": round(word_count / len(user_turns), 1),
    }


def _confidence_band(word_count: int, filler_rate: float,
                     very_short: int, turn_count: int) -> str:
    """Map raw signals to a friendly confidence label.
    Never uses letter grades (A2, B1) or exam-style labels.
    """
    short_ratio = very_short / max(turn_count, 1)
    if word_count >= 120 and filler_rate <= 8 and short_ratio <= 0.25:
        return "speaking freely"
    if word_count >= 50 and filler_rate <= 15 and short_ratio <= 0.5:
        return "warming up"
    return "finding your voice"


def add_wpm(metrics: dict, duration_seconds: int) -> dict:
    """Inject duration-based wpm into metrics dict in-place.
    Used as a fallback when per-turn timestamps are absent."""
    try:
        if duration_seconds is not None:
            duration_seconds = float(duration_seconds)
    except (TypeError, ValueError):
        duration_seconds = None

    if duration_seconds is not None and duration_seconds > 0:
        if (metrics.get("words_per_minute") is None
                and metrics.get("user_word_count", 0) > 0):
            metrics["words_per_minute"] = round(
                metrics["user_word_count"] / duration_seconds * 60, 1
            )
            # keep legacy key too
            metrics["wpm"] = metrics["words_per_minute"]
        elif metrics.get("words_per_minute") is not None:
            metrics["wpm"] = metrics["words_per_minute"]
    else:
        if metrics.get("words_per_minute") is not None:
            metrics["wpm"] = metrics["words_per_minute"]
    return metrics


def fluency_grade(metrics: dict) -> tuple[str, str]:
    """Return (label, color) for the overall fluency rating."""
    wpm = metrics.get("words_per_minute") if metrics.get("words_per_minute") is not None else metrics.get("wpm", 0)
    filler = metrics.get("filler_rate") if metrics.get("filler_rate") is not None else metrics.get("filler_density", 100)

    if wpm >= 110 and filler <= 5:
        return "Fluent", "#16a34a"
    if wpm >= 80 and filler <= 10:
        return "Developing", "#d97706"
    return "Needs Work", "#dc2626"
