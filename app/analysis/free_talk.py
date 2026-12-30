"""Free Talk: an open chat about whatever the learner wants to talk about today.

Port of Android's ``analysis/FreeTalk.kt``, plus the pure launch logic Android
keeps inside ``PracticeScreen.kt``'s ``FreeTalkPanel`` (topic chips, case
composition) so a tkinter panel only has to call functions here.

It rides on the Lounge plumbing (case ``lounge_free_talk`` in
``data/cases/lounge/``, so mode "lounge", the everyday score domain, History's
Lounge filter and the mock script all apply unchanged) and differs in one thing:
the partner says as little as possible. A learner who says one sentence and gets
four back is being lectured, not practising, so the brevity rules live here in
code — appended to whatever persona the case JSON authors — rather than in
editable content where they could be dropped.

Scoring uses ``data/eval/free_talk.json`` (the same four everyday metric keys as
every other everyday rubric, re-anchored on carrying a conversation) plus
:func:`analysis_note`, which tells the evaluator the partner was muted on purpose
and hands it a deterministic talk-share measurement.

Public API
----------
* Identity: ``CASE_ID``, ``SCENARIO_TYPE``, ``EVAL_TEMPLATE``, ``TOPIC_FIELD``,
  :func:`is_free_talk`.
* Live prompt: :func:`build_prompt`; mid-session correction: :class:`BrevityGuard`,
  :func:`brevity_guard_for`, :func:`brevity_note`.
* Analysis: :class:`TalkShare`, :func:`compute_talk_share`, :func:`analysis_note`.
* Launch helpers (UI-free): :func:`load_scenario`, :func:`topic_suggestions`,
  :func:`surprise_topic`, :func:`clamp_topic`, :func:`session_case_name`,
  :func:`compose_session_case`.
"""
from __future__ import annotations

import json
import math
import os
import random
import re
import threading
import unicodedata
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Mapping, Sequence

from app.analysis.kotlin_text import trim_indent
from app.voice.scene_transition import NARRATOR_ROLE

CASE_ID = "lounge_free_talk"
SCENARIO_TYPE = "free_talk"
EVAL_TEMPLATE = "free_talk"

#: Where the chosen topic is kept on the session's case snapshot.
TOPIC_FIELD = "free_talk_topic"

#: A partner turn longer than this broke the brief; reported, never held against the learner.
LONG_PARTNER_TURN_WORDS = 16

MAX_BREVITY_NUDGES = 8

PARTNER_RULES_MARKER = "YOUR MOST IMPORTANT RULE"

PARTNER_RULES = trim_indent(f"""
        {PARTNER_RULES_MARKER} — SAY AS LITTLE AS POSSIBLE:
        The user is practising speaking. Every second you talk is a second they don't. Your only job is to keep them talking.
        - Each reply is ONE short sentence, ideally under 12 words. Never two full sentences. Never three.
        - The usual shape is a tiny reaction plus one short, open question: "Oh nice — what happened next?", "Really? Why?", "How did that feel?"
        - Sometimes a reaction alone is enough ("Ha, no way.", "Mm, I see.") — then stop and let them continue.
        - Never give your own story, long opinion, explanation, list, advice, or summary.
        - If they ask what you think, answer in a few words and hand it straight back: "I'd pick the beach — you?"
        - Never repeat or paraphrase what they just said back to them.
        - Never correct their English, never teach, and never comment on their English. Just chat like a friend.
        - If they give a very short answer, ask one simple, concrete question — do not fill the silence with talk of your own.
        - If they ask you to repeat or explain a word, do it in one short sentence, then stop.
        - If they ask how to say something in English, give just the phrase, then let them use it.
        - If they switch to another language, answer in English with one short line nudging them to try it in English.
        - When they say goodbye, reply with a short goodbye only.
        TOO LONG: "That sounds amazing! I love hiking too. The mountains are so peaceful and the fresh air really clears your head. Which trail did you take?"
        RIGHT: "Nice! Which trail?"
    """)

_DEFAULT_TEMPLATE = (
    "You are a relaxed, friendly conversation partner having an ordinary chat in English "
    "with the user.\n\n{context_text}"
)

# ── UI copy (English; translate at the UI edge) ─────────────────────────────

TILE_LABEL = "Free Talk"
TILE_DESCRIPTION = "Chat about anything — the AI keeps its replies to one short line"
PANEL_INTRO = (
    "Talk about anything you like. Your partner keeps every reply to one short line, "
    "so you do most of the talking."
)
TOPIC_FIELD_LABEL = "Today's topic (optional)"
TOPIC_FIELD_PLACEHOLDER = "e.g. What I did last weekend"
TOPIC_PICK_LABEL = "Or pick one"
SURPRISE_LABEL = "Surprise me"
SCORING_HINT = (
    "Scored on grammar, how much you develop your answers, how long you can keep talking, "
    "and how well you follow along."
)
START_LABEL = "Start Free Talk"

#: The topic box accepts at most this many characters.
TOPIC_MAX_CHARS = 200
#: The session title shows at most this many characters of the topic before an ellipsis.
TOPIC_TITLE_CHARS = 40


def _text(value: Any) -> str:
    return "" if value is None else str(value)


def is_free_talk(case_data: Mapping[str, Any] | None) -> bool:
    """True for the Free Talk case (by ``scenario_type`` or by id). Exact match after trimming."""
    if not isinstance(case_data, Mapping):
        return False
    scenario_type = case_data.get("scenario_type")
    case_id = case_data.get("id")
    return (
        (scenario_type is not None and _text(scenario_type).strip() == SCENARIO_TYPE)
        or (case_id is not None and _text(case_id).strip() == CASE_ID)
    )


def build_prompt(scenario: Mapping[str, Any], topic: str) -> str:
    """The full system prompt for the live partner.

    The case's authored persona (``prompt_template``) with the topic substituted
    for ``{context_text}``, then the brevity rules last, where the live models
    weigh them most. A blank ``topic`` tells the partner to ask what the learner
    wants to talk about.
    """
    template = scenario.get("prompt_template") if isinstance(scenario, Mapping) else None
    if not isinstance(template, str) or not template.strip():
        template = _DEFAULT_TEMPLATE
    clean_topic = _text(topic).strip()
    if clean_topic:
        topic_line = (
            f"TODAY'S TOPIC (chosen by the user): {clean_topic}\n"
            "Stay with this topic, but follow the user if they drift somewhere else."
        )
    else:
        topic_line = (
            "No topic was chosen. Ask the user what they'd like to talk about, or ask one short "
            "question about their day, and follow their lead."
        )
    return template.replace("{context_text}", topic_line).rstrip() + "\n\n" + PARTNER_RULES


@dataclass(frozen=True)
class TalkShare:
    """Words and turns on each side of a conversation. Deterministic; drives scoring context only."""

    learner_words: int
    learner_turns: int
    partner_words: int
    partner_turns: int
    longest_learner_turn_words: int
    long_partner_turns: int

    @property
    def learner_share(self) -> float:
        """The learner's fraction of all spoken words, 0.0–1.0."""
        total = self.learner_words + self.partner_words
        return 0.0 if total == 0 else self.learner_words / total

    @property
    def avg_learner_words_per_turn(self) -> float:
        return 0.0 if self.learner_turns == 0 else self.learner_words / self.learner_turns

    @property
    def avg_partner_words_per_turn(self) -> float:
        return 0.0 if self.partner_turns == 0 else self.partner_words / self.partner_turns


def brevity_note(words: int) -> str:
    """The hidden stage note seeded into the live context after an over-long partner turn."""
    return (
        "[STAGE NOTE — not said by the user. Never reply to it, never mention it.] Your last reply "
        f"was {words} words: far too long. Every reply must be ONE short sentence under 12 words "
        "— a tiny reaction and at most one short question — then stop and let the user talk."
    )


class BrevityGuard:
    """Mid-session correction for a partner that drifts long anyway.

    The brevity rules are only a prompt, and live voice models relax them as a
    chat warms up. After every partner turn over ``max_words``,
    :meth:`on_partner_turn` returns a stage note that the voice layer seeds into
    the provider's context as inert history (``VoiceClient.seed_history``): it
    triggers no reply, never reaches the app transcript, and so is neither shown
    to the learner nor graded. Capped per session so a model that ignores it
    cannot flood its own context.

    Thread-safe: the UI thread calls it while the voice thread may read the count.
    """

    def __init__(
        self,
        max_words: int = LONG_PARTNER_TURN_WORDS,
        max_nudges: int = MAX_BREVITY_NUDGES,
    ) -> None:
        self._max_words = max_words
        self._max_nudges = max_nudges
        self._nudges = 0
        self._lock = threading.Lock()

    @property
    def nudges_sent(self) -> int:
        with self._lock:
            return self._nudges

    def on_partner_turn(self, text: str) -> str | None:
        """Return the stage note to seed for this finished partner turn, or None when none is due."""
        words = _word_count(text)
        with self._lock:
            if words <= self._max_words or self._nudges >= self._max_nudges:
                return None
            self._nudges += 1
        return brevity_note(words)


def brevity_guard_for(case_data: Mapping[str, Any] | None) -> BrevityGuard | None:
    """A guard for a Free Talk session, or None for any other case."""
    return BrevityGuard() if is_free_talk(case_data) else None


# Java's `\s` is ASCII-only unless UNICODE_CHARACTER_CLASS is set.
_WHITESPACE = re.compile(r"\s+", re.ASCII)


def _is_letter_or_digit(char: str) -> bool:
    """Kotlin ``Char.isLetterOrDigit()``: Unicode letters (L*) and decimal digits (Nd) only."""
    category = unicodedata.category(char)
    return category.startswith("L") or category == "Nd"


def _word_count(text: str) -> int:
    return sum(
        1 for token in _WHITESPACE.split(_text(text))
        if any(_is_letter_or_digit(char) for char in token)
    )


def compute_talk_share(transcript_json: str) -> TalkShare | None:
    """Measure a transcript given as JSON text in the "user"/"model" role convention.

    ``transcript_json`` is ``[{"role": ..., "text": ...}, …]`` (see
    :func:`app.analysis.session_mapper.to_python_role_transcript_json`).
    ``user``/``learner``/``doctor`` turns are the learner's; app-authored
    narrator lines are nobody's speech and are skipped; every other role is the
    partner. Returns None for blank/unparseable input or when nobody spoke.
    """
    raw = _text(transcript_json)
    if not raw.strip():
        return None
    try:
        turns = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(turns, list):
        return None
    learner_words = learner_turns = partner_words = partner_turns = 0
    longest_learner = long_partner = 0
    for turn in turns:
        if not isinstance(turn, Mapping):
            continue
        words = _word_count(_text(turn.get("text")))
        if words == 0:
            continue
        role = _text(turn.get("role")).strip().lower()
        if role in ("user", "learner", "doctor"):
            learner_words += words
            learner_turns += 1
            longest_learner = max(longest_learner, words)
        elif role == NARRATOR_ROLE:
            continue
        else:
            partner_words += words
            partner_turns += 1
            if words > LONG_PARTNER_TURN_WORDS:
                long_partner += 1
    if learner_turns == 0 and partner_turns == 0:
        return None
    return TalkShare(
        learner_words, learner_turns, partner_words, partner_turns, longest_learner, long_partner
    )


def _fmt(value: float) -> str:
    """Java ``String.format(Locale.US, "%.1f", value)``.

    Java rounds the shortest decimal representation half-up, so 2.25 prints as
    "2.3"; Python's ``"%.1f"`` rounds the exact binary value half-even ("2.2").
    """
    return str(Decimal(repr(float(value))).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def analysis_note(case_data: Mapping[str, Any] | None, transcript_json: str) -> str:
    """Evaluator context for a Free Talk session.

    Blank for every other session, so callers can add it unconditionally.
    ``transcript_json`` is the same blob :func:`compute_talk_share` reads.
    """
    if not is_free_talk(case_data):
        return ""
    topic = _text(case_data.get(TOPIC_FIELD)).strip() if case_data else ""
    parts = [
        "FREE TALK NOTE: This was an open conversation"
        + (f" on a topic the learner chose (\"{topic}\")" if topic else "")
        + ". The partner was deliberately instructed to say as little as possible — one short "
        "sentence per turn — so that the learner carries the conversation. Never penalize the "
        "learner for the partner's short turns and never credit the partner's lines to the "
        "learner. Judge how well the learner used the space they were given: developing "
        "answers with reasons, examples and small stories; asking questions back; moving the "
        "topic forward unprompted; and sustaining connected multi-sentence turns. Bare "
        "one-to-three-word answers to open questions are weak evidence for 'interaction' and "
        "'fluency' even when they are grammatical. Prefer corrections and anki_cards that "
        "would help the learner say MORE (linkers, opinion frames, follow-up questions, ways "
        "to hold the turn), and name the single habit that would most lengthen their turns. "
        "This was NOT a transactional exchange: where the everyday note above says a concise "
        "answer can complete the task, that does not apply here — talking at length was the task."
    ]
    share = compute_talk_share(transcript_json)
    if share is not None:
        parts.append(
            "TALK SHARE (deterministic, counted from the transcript — measurements, not scores): "
            f"learner {share.learner_words} words in {share.learner_turns} turn(s), "
            f"avg {_fmt(share.avg_learner_words_per_turn)} words/turn, longest {share.longest_learner_turn_words}; "
            f"partner {share.partner_words} words in {share.partner_turns} turn(s), "
            f"avg {_fmt(share.avg_partner_words_per_turn)} words/turn. "
            # Math.round: half-up to a whole number.
            f"Learner share of all words: {int(math.floor(share.learner_share * 100 + 0.5))}%."
        )
        if share.long_partner_turns > 0:
            parts.append(
                f"The partner exceeded its brief in {share.long_partner_turns} turn(s) "
                f"(more than {LONG_PARTNER_TURN_WORDS} words). That cost the learner speaking "
                "time; do not lower the learner's scores for it."
            )
    return "\n".join(parts)


# ── Launch helpers (Android: FreeTalkPanel in PracticeScreen.kt) ────────────

def load_scenario(cases_dir: str | None = None) -> dict[str, Any] | None:
    """The authored Free Talk case (``<cases_dir>/lounge/free_talk.json``), or None if unreadable.

    ``cases_dir`` defaults to ``config.CASES_DIR``.
    """
    if cases_dir is None:
        import config

        cases_dir = config.CASES_DIR
    path = os.path.join(cases_dir, "lounge", "free_talk.json")
    try:
        with open(path, encoding="utf-8") as handle:
            scenario = json.load(handle)
    except (OSError, ValueError):
        return None
    return scenario if isinstance(scenario, dict) else None


def topic_suggestions(scenario: Mapping[str, Any] | None) -> list[str]:
    """The case's ``topic_suggestions`` chips: trimmed, blanks dropped, authored order kept."""
    raw = scenario.get("topic_suggestions") if isinstance(scenario, Mapping) else None
    if not isinstance(raw, (list, tuple)):
        return []
    return [text for text in (_text(item).strip() for item in raw) if text]


def surprise_topic(
    suggestions: Sequence[str],
    current: str = "",
    rng: random.Random | None = None,
) -> str:
    """"Surprise me": a random suggestion other than ``current`` (``current`` if there is no other)."""
    others = [suggestion for suggestion in suggestions if suggestion != current]
    if not others:
        return current
    return (rng or random).choice(others)


def toggle_topic(current: str, suggestion: str) -> str:
    """Tapping a topic chip selects it; tapping the selected chip clears the topic."""
    return "" if current == suggestion else suggestion


def clamp_topic(text: str) -> str:
    """The topic box's input cap (:data:`TOPIC_MAX_CHARS`)."""
    return _text(text)[:TOPIC_MAX_CHARS]


def session_case_name(scenario: Mapping[str, Any] | None, topic: str) -> str:
    """Session title: the case name, plus the topic (first 40 characters, then an ellipsis)."""
    name = scenario.get("name") if isinstance(scenario, Mapping) else None
    base_name = _text(name) if name is not None else "Free Talk"
    chosen = _text(topic).strip()
    if not chosen:
        return base_name
    shown = chosen[:TOPIC_TITLE_CHARS]
    return f"{base_name}: " + (f"{shown}…" if len(chosen) > TOPIC_TITLE_CHARS else shown)


def compose_session_case(
    scenario: Mapping[str, Any],
    topic: str = "",
    previewed: bool = False,
) -> tuple[str, str, dict[str, Any]]:
    """Everything a session needs to start Free Talk: ``(case_id, case_name, case)``.

    ``case`` is a copy of ``scenario`` with the built prompt in
    ``persona_override``, the title in ``case_name`` and the trimmed topic in
    :data:`TOPIC_FIELD` — the snapshot the analysis note later reads the topic
    from. Pass ``previewed=True`` when the learner opened the scene-phrases card
    before starting, so the phrasebook records the preview on the snapshot.
    Start the session in mode ``"lounge"`` with eval template
    :data:`EVAL_TEMPLATE`.
    """
    chosen = _text(topic).strip()
    case_name = session_case_name(scenario, chosen)
    case = json.loads(json.dumps(dict(scenario), ensure_ascii=False))
    case["persona_override"] = build_prompt(scenario, chosen)
    case["case_name"] = case_name
    case[TOPIC_FIELD] = chosen
    if previewed:
        from app.analysis import everyday_phrasebook

        case = json.loads(
            everyday_phrasebook.mark_previewed(json.dumps(case, ensure_ascii=False))
        )
    case_id = _text(scenario.get("id")) or CASE_ID
    return case_id, case_name, case
