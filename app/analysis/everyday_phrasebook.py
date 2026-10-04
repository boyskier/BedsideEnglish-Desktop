"""The Everyday Phrasebook — Open Book's counterpart for the everyday modes.

Port of Android ``analysis/EverydayPhrasebook.kt`` — ledger LOG-02.

The two scaffolds answer two different kinds of stuck.  Open Book exists for the
learner whose *clinical* knowledge runs out: told "chest pain radiating to the
left arm" they have nothing to ask next.  In Survival, Lounge and Listening
there is no diagnosis to hand over — what runs out is the *sentence*.  The
learner knows exactly what they want to do ("ask them to say that again", "turn
the invitation down without sounding cold") and has no English for it, so the
conversation stops on a move they could have made in their own language without
thinking.

So the unit here is a conversational **function**, not a place.  A phrasebook
organised by situation ("at the cafe", "at the bank") is a travel guide; the
block a learner actually hits is the same handful of moves in every situation,
which is what makes them worth drilling.

The reveal is staged for the same reason Open Book's is — a screen of model
sentences turns a speaking exercise into reading practice:

* :attr:`PhrasebookLevel.FUNCTION` — what this move *does*, and nothing else, so
  the learner tries their own English first
* :attr:`PhrasebookLevel.SKELETON` — the frame with a blank where their own
  words go
* :attr:`PhrasebookLevel.SENTENCE` — the complete sentence, last, and offered as
  something to say aloud rather than to paste into the box

Pure logic: no network, no LLM.  A card is JSON parsing and costs nothing.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, replace
from enum import Enum
from typing import Any, Callable, Iterable, Mapping, Sequence

from app.analysis import coverage_engine, error_identity, phrase_blanks
from app.analysis.coverage_engine import ObjectiveRule
from app.analysis.open_book import OpenBookMicPolicy


class PhrasebookLevel(Enum):
    """How far the sheet has been opened."""

    HIDDEN = 0
    FUNCTION = 1
    SKELETON = 2
    SENTENCE = 3

    @property
    def step(self) -> int:
        return self.value

    @classmethod
    def of(cls, step: int) -> "PhrasebookLevel":
        """The highest level at or below *step*; below zero reads as HIDDEN."""
        match = None
        for entry in cls:
            if entry.value <= step:
                match = entry
        return match if match is not None else cls.HIDDEN


class PhraseRegister(Enum):
    """How formal a line is.

    Carried per phrase because register, not grammar, is what everyday English
    fails on: the learner who says "I would be delighted to accompany you" to a
    labmate and "give me that" to a professor has made no grammatical error at
    all.  Shown as a badge so the choice is visible at a glance.
    """

    CASUAL = "casual"
    NEUTRAL = "neutral"
    POLITE = "polite"

    @property
    def key(self) -> str:
        return self.value

    @classmethod
    def of(cls, key: str | None) -> "PhraseRegister | None":
        if key is None:
            return None
        target = key.strip().lower()
        for entry in cls:
            if entry.value == target:
                return entry
        return None


@dataclass(frozen=True)
class EverydayPhrase:
    """One model expression.

    :attr:`function` is the level-1 reveal and is deliberately the only thing
    shown there.  :attr:`gloss` is the same idea in the learner's own language,
    so level 1 is usable by someone who cannot yet read the English label.
    :attr:`skeleton` is the level-2 frame — authored when the phrase ships one,
    derived by :func:`skeleton_for` otherwise.
    """

    en: str
    function: str
    gloss: str | None
    register: PhraseRegister | None
    why: str | None
    skeleton: str
    #: Words that count as having used this line, for the live tick. Never graded.
    keywords: tuple[str, ...] = ()
    category_id: str = ""
    category_name: str = ""
    #: True when the scene authored this line itself, rather than it coming from
    #: the function bank.
    scene_specific: bool = False

    @property
    def id(self) -> str:
        """Stable identity for progress/usage keys — the sentence itself, normalized."""
        return error_identity.normalize(self.en)


@dataclass(frozen=True)
class EverydayPhraseCategory:
    """One function of the shared bank ("When you didn't catch it")."""

    id: str
    name: str
    goal: str | None
    phrases: tuple[EverydayPhrase, ...]


@dataclass(frozen=True)
class PhrasebookCard:
    """Everything the phrasebook can show for one everyday session.

    Scene lines come first and are marked as such: a line the scenario author
    wrote for *this* conversation is worth more than a generic one, and the
    learner should be able to tell which is which.
    """

    title: str
    entries: tuple[EverydayPhrase, ...]

    @property
    def scene_entries(self) -> list[EverydayPhrase]:
        return [p for p in self.entries if p.scene_specific]

    @property
    def function_entries(self) -> list[EverydayPhrase]:
        return [p for p in self.entries if not p.scene_specific]

    @property
    def is_empty(self) -> bool:
        return not self.entries

    def next_level(self, current: PhrasebookLevel) -> PhrasebookLevel | None:
        """The next level up, or None once the sheet is fully open."""
        for entry in PhrasebookLevel:
            if entry.step > current.step:
                return entry
        return None


@dataclass(frozen=True)
class PhrasebookAidsUsed:
    """How much phrase help a finished everyday session actually had.

    :attr:`previewed` and :attr:`level` are separate numbers because they
    describe two different learners: one read three expressions on the start
    screen and then closed the card, the other opened the sheet mid-conversation
    because they were stuck.  Collapsing them would report both as "used help".
    """

    level: int = 0
    previewed: bool = False
    #: Full immutable snapshots, so feedback/history can drill the exact lines
    #: that were offered.
    offered: tuple[EverydayPhrase, ...] = ()
    #: Expressions the learner actually produced, out of :attr:`offered`.
    used: tuple[str, ...] = ()

    @property
    def any(self) -> bool:
        return self.level > 0 or self.previewed

    @property
    def unused(self) -> list[EverydayPhrase]:
        used_ids = {error_identity.normalize(text) for text in self.used}
        return [p for p in self.offered if p.id not in used_ids]


@dataclass(frozen=True)
class PhrasebookSessionSnapshot:
    """Durable, language-resolved snapshot stored inside a session's raw case JSON."""

    title: str
    offered: tuple[EverydayPhrase, ...]
    used_ids: frozenset[str]

    @property
    def used(self) -> list[str]:
        return [p.en for p in self.offered if p.id in self.used_ids]

    @property
    def unused(self) -> list[EverydayPhrase]:
        return [p for p in self.offered if p.id not in self.used_ids]


#: The shared function bank, merged into the APK's assets from ``data/``.
ASSET = "everyday_phrases.json"

#: A scene's own lines, in ``survival_situations.json`` or the lounge case JSON.
SCENE_FIELD = "key_expressions"

#: Session-owned payload. Kept in the raw case JSON to avoid a parallel
#: persistence lifecycle.
SESSION_FIELD = "phrasebook_session"

#: How many expressions the pre-start card offers.
#:
#: Three, and the cap is the feature. A start screen listing ten model sentences
#: is read once, remembered as none, and delays the thing the learner came to
#: do; three can actually be carried into the conversation.
PREVIEW_MAX = 3

#: How many the in-session sheet holds. Past this it stops being a glance.
CARD_MAX = 6

#: The blank a skeleton leaves for the learner — the run :mod:`phrase_blanks`
#: already handles.
BLANK = "___"

_TRAILING_PUNCTUATION = re.compile(r"[.!?,;:]+$")

#: Java's ``\s`` is ASCII-only; spelled out so a non-breaking space inside a
#: sentence splits on Android and here alike (it splits on neither).
_WHITESPACE_RUN = re.compile(r"[ \t\n\x0b\f\r]+")

_SUPPORTED_MODES = frozenset({"survival", "lounge", "listening"})


def is_supported_mode(mode: str) -> bool:
    """The phrasebook answers "how do I say this in English", which is the whole
    difficulty of the everyday modes and none of the difficulty of an encounter
    — a clinical case has Open Book, and stacking both would put two competing
    answer sheets behind one conversation."""
    return mode in _SUPPORTED_MODES


# --- org.json compatibility -------------------------------------------------


def _coerce_str(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, (int, float)):
        return str(value)
    return ""


def _opt_str(obj: Any, key: str) -> str:
    """``org.json``'s ``optString``: absent or null is ``""``, anything else
    stringifies."""
    if not isinstance(obj, Mapping):
        return ""
    return _coerce_str(obj.get(key))


def _opt_mapping(obj: Any, key: str) -> dict[str, Any] | None:
    """``org.json``'s ``optJSONObject``: None unless the value really is an object."""
    if not isinstance(obj, Mapping):
        return None
    value = obj.get(key)
    return dict(value) if isinstance(value, Mapping) else None


def _opt_sequence(obj: Any, key: str) -> list[Any] | None:
    """``org.json``'s ``optJSONArray``: None unless the value really is an array."""
    if not isinstance(obj, Mapping):
        return None
    value = obj.get(key)
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        return list(value)
    return None


def _opt_int(obj: Any, key: str, fallback: int) -> int:
    """``org.json``'s ``optInt``: numbers, plus strings that parse as numbers."""
    if not isinstance(obj, Mapping):
        return fallback
    value = obj.get(key)
    if isinstance(value, bool) or value is None:
        return fallback
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str):
        try:
            return int(float(value.strip()))
        except ValueError:
            return fallback
    return fallback


def _opt_bool(obj: Any, key: str, fallback: bool) -> bool:
    """``org.json``'s ``optBoolean``: booleans, plus the words "true"/"false"."""
    if not isinstance(obj, Mapping):
        return fallback
    value = obj.get(key)
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.lower()
        if lowered == "true":
            return True
        if lowered == "false":
            return False
    return fallback


def _parse_object(text: str) -> dict[str, Any] | None:
    """``JSONObject(text.ifBlank { "{}" })``, or None where Kotlin would throw.

    A payload that parses as an array or a scalar is a throw on Android, not an
    empty object, so it has to fail here too — several callers return the input
    unchanged on that path.
    """
    try:
        parsed = json.loads(text if text.strip() else "{}")
    except (ValueError, TypeError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _dump(root: Mapping[str, Any]) -> str:
    """``JSONObject.toString()``: compact, no spaces, non-ASCII left as-is."""
    return json.dumps(root, ensure_ascii=False, separators=(",", ":"))


def _string_list(array: Any) -> tuple[str, ...]:
    if array is None:
        return ()
    return tuple(
        text
        for text in (_coerce_str(item).strip() for item in array)
        if text
    )


# --- parsing ----------------------------------------------------------------


def parse_bank(raw_json: str, language: str = "en") -> list[EverydayPhraseCategory]:
    """Parse the shared function bank.

    *language* selects the gloss; English is the fallback, so a bank that has
    not been translated yet still yields usable entries rather than none.
    """
    root = _parse_object(raw_json)
    if root is None:
        return []
    categories = _opt_sequence(root, "categories")
    if categories is None:
        return []
    out: list[EverydayPhraseCategory] = []
    for entry in categories:
        if not isinstance(entry, Mapping):
            continue
        name = _opt_str(entry, "name").strip()
        if not name:
            continue
        identifier = _opt_str(entry, "id").strip() or name
        phrases = _phrases_from(
            array=_opt_sequence(entry, "phrases"),
            language=language,
            category_id=identifier,
            category_name=name,
            scene_specific=False,
        )
        if not phrases:
            continue
        out.append(
            EverydayPhraseCategory(
                id=identifier,
                name=name,
                goal=_opt_str(entry, "goal").strip() or None,
                phrases=phrases,
            )
        )
    return out


def scene_expressions(case_json: str, language: str = "en") -> tuple[EverydayPhrase, ...]:
    """The scene's own lines, if its JSON authored any."""
    root = _parse_object(case_json)
    if root is None:
        return ()
    return _phrases_from(
        array=_opt_sequence(root, SCENE_FIELD),
        language=language,
        category_id="scene",
        category_name=(
            _opt_str(root, "case_name").strip() or _opt_str(root, "patient_name").strip()
        ),
        scene_specific=True,
    )


def _phrases_from(
    array: Sequence[Any] | None,
    language: str,
    category_id: str,
    category_name: str,
    scene_specific: bool,
) -> tuple[EverydayPhrase, ...]:
    """Read a phrase array, accepting both the rich object form and a bare string.

    The string form is what ``foundations_phrases.json`` has always used, and the
    everyday drill shares that loader — so accepting both here is what lets one
    screen read either bank without a schema migration of content that is also
    used outside the app.
    """
    if array is None:
        return ()
    out: list[EverydayPhrase] = []
    for raw in array:
        if isinstance(raw, str):
            text = raw.strip()
            if not text:
                continue
            out.append(
                EverydayPhrase(
                    en=text,
                    function="",
                    gloss=None,
                    register=None,
                    why=None,
                    skeleton=skeleton_for(text),
                    category_id=category_id,
                    category_name=category_name,
                    scene_specific=scene_specific,
                )
            )
        elif isinstance(raw, Mapping):
            en = _opt_str(raw, "en").strip()
            if not en:
                continue
            authored_skeleton = _opt_str(raw, "skeleton").strip()
            out.append(
                EverydayPhrase(
                    en=en,
                    function=_opt_str(raw, "function").strip(),
                    gloss=gloss_for(raw.get("gloss"), language),
                    register=PhraseRegister.of(_opt_str(raw, "register")),
                    why=_opt_str(raw, "why").strip() or None,
                    skeleton=authored_skeleton or skeleton_for(en),
                    keywords=_string_list(_opt_sequence(raw, "keywords")),
                    category_id=category_id,
                    category_name=category_name,
                    scene_specific=scene_specific,
                )
            )
    return tuple(out)


def gloss_for(raw: Any, language: str) -> str | None:
    """Resolve a gloss for *language*.

    Accepts a plain string (one language, as the desktop-era content writes it)
    or a map keyed by language code.
    """
    if isinstance(raw, str):
        return raw.strip() or None
    if isinstance(raw, Mapping):
        code = language.strip().lower().split("-", 1)[0]
        return (_opt_str(raw, code).strip() or _opt_str(raw, "en").strip()) or None
    return None


# --- the card ---------------------------------------------------------------


def _distinct_by_id(phrases: Iterable[EverydayPhrase]) -> list[EverydayPhrase]:
    seen: set[str] = set()
    out: list[EverydayPhrase] = []
    for phrase in phrases:
        if phrase.id in seen:
            continue
        seen.add(phrase.id)
        out.append(phrase)
    return out


def card_for(
    case_json: str,
    bank: Sequence[EverydayPhraseCategory],
    language: str = "en",
    title: str = "",
    limit: int = CARD_MAX,
) -> PhrasebookCard | None:
    """Build the card for a running session: the scene's own lines first, then
    enough of the function bank to fill *limit*.

    The bank contribution is spread across categories rather than taken in file
    order, because three ways of asking someone to repeat themselves is one
    move, not three, and a learner who opens the sheet mid-conversation needs
    breadth far more than depth.
    """
    scene = scene_expressions(case_json, language)
    seed = seed_of(case_json)
    filler = spread_across_categories(bank, seed, limit)
    entries = _distinct_by_id(list(scene) + list(filler))[:limit]
    if not entries:
        return None
    return PhrasebookCard(
        title=title if title.strip() else (scene[0].category_name if scene else ""),
        entries=tuple(entries),
    )


def preview(
    bank: Sequence[EverydayPhraseCategory],
    case_json: str = "",
    language: str = "en",
    limit: int = PREVIEW_MAX,
) -> list[EverydayPhrase]:
    """The pre-start card: *limit* expressions, chosen the same deterministic
    way, so what the learner reads on the start screen is what the sheet opens
    on once they are inside."""
    scene = scene_expressions(case_json, language)
    seed = seed_of(case_json)
    combined = list(scene) + list(spread_across_categories(bank, seed, limit))
    return _distinct_by_id(combined)[:limit]


def mark_previewed(case_json: str) -> str:
    """Mark the concrete case that will actually start; no global pending flag
    can leak to another case."""

    def mutate(root: dict[str, Any]) -> None:
        aids = _opt_mapping(root, "practice_aids") or {}
        aids["phrasebook_previewed"] = True
        root["practice_aids"] = aids

    return _mutate_root(case_json, mutate)


def with_session_snapshot(case_json: str, card: PhrasebookCard | None) -> str:
    """Persist the exact resolved card at session creation, including rich
    display/drill metadata."""
    if card is None:
        return case_json

    def mutate(root: dict[str, Any]) -> None:
        root[SESSION_FIELD] = {
            "version": 1,
            "title": card.title,
            "offered": [_phrase_to_json(p) for p in card.entries],
            "used_ids": [],
        }

    return _mutate_root(case_json, mutate)


def with_session_usage(case_json: str, used_english: Iterable[str]) -> str:
    """Update only usage while retaining the immutable offered snapshots."""
    probe = _parse_object(case_json)
    has_session = probe is not None and _opt_mapping(probe, SESSION_FIELD) is not None
    if not has_session:
        return case_json

    def mutate(root: dict[str, Any]) -> None:
        session = _opt_mapping(root, SESSION_FIELD)
        if session is None:
            return
        ids: list[str] = []
        for text in used_english:
            normalized = error_identity.normalize(text)
            if not normalized.strip() or normalized in ids:
                continue
            ids.append(normalized)
        session["used_ids"] = ids
        root[SESSION_FIELD] = session

    return _mutate_root(case_json, mutate)


def session_snapshot(case_json: str) -> PhrasebookSessionSnapshot | None:
    """Rehydrate feedback/history without consulting a mutable asset bank."""
    root = _parse_object(case_json)
    if root is None:
        return None
    session = _opt_mapping(root, SESSION_FIELD)
    if session is None:
        return None
    offered_array = _opt_sequence(session, "offered")
    if offered_array is None:
        return None
    parsed = _phrases_from(
        array=offered_array,
        language="en",
        category_id="",
        category_name="",
        scene_specific=False,
    )
    offered = []
    for index, phrase in enumerate(parsed):
        # Android indexes the *raw* array with the position of the *parsed*
        # entry. A row it dropped (a bare string, or an object with no `en`)
        # shifts every later phrase onto the wrong raw row, so category and
        # scene_specific come from a neighbour. Kept: it is what the phone
        # writes into feedback, and only a hand-edited snapshot can trigger it.
        raw = offered_array[index] if index < len(offered_array) else None
        if not isinstance(raw, Mapping):
            offered.append(phrase)
            continue
        offered.append(
            replace(
                phrase,
                category_id=_opt_str(raw, "category_id"),
                category_name=_opt_str(raw, "category_name"),
                scene_specific=_opt_bool(raw, "scene_specific", False),
            )
        )
    if not offered:
        return None
    return PhrasebookSessionSnapshot(
        title=_opt_str(session, "title"),
        offered=tuple(offered),
        used_ids=frozenset(_string_list(_opt_sequence(session, "used_ids"))),
    )


def aids_from_case_json(case_json: str) -> PhrasebookAidsUsed:
    snapshot = session_snapshot(case_json)
    root = _parse_object(case_json)
    aids = _opt_mapping(root, "practice_aids") if root is not None else None
    return PhrasebookAidsUsed(
        level=_opt_int(aids, "phrasebook_revealed", 0),
        previewed=_opt_bool(aids, "phrasebook_previewed", False),
        offered=snapshot.offered if snapshot is not None else (),
        used=tuple(snapshot.used) if snapshot is not None else (),
    )


def _phrase_to_json(phrase: EverydayPhrase) -> dict[str, Any]:
    return {
        "en": phrase.en,
        "function": phrase.function,
        "gloss": phrase.gloss,
        "register": phrase.register.key if phrase.register is not None else None,
        "why": phrase.why,
        "skeleton": phrase.skeleton,
        "keywords": list(phrase.keywords),
        "category_id": phrase.category_id,
        "category_name": phrase.category_name,
        "scene_specific": phrase.scene_specific,
    }


def _mutate_root(case_json: str, mutate: Callable[[dict[str, Any]], None]) -> str:
    root = _parse_object(case_json)
    if root is None:
        return case_json
    mutate(root)
    return _dump(root)


# --- deterministic selection ------------------------------------------------


def _int32(value: int) -> int:
    """Kotlin ``Int`` arithmetic — wraps at 32 bits, signed.

    Python integers do not overflow, so a seed built here would diverge from the
    phone's on any string past a handful of characters and the two apps would
    offer different expressions for the same scene.
    """
    return ((value + 0x80000000) & 0xFFFFFFFF) - 0x80000000


def spread_across_categories(
    bank: Sequence[EverydayPhraseCategory],
    seed: int,
    limit: int,
) -> list[EverydayPhrase]:
    """One phrase from each category in turn, cycling until *limit* is reached.

    Deterministic in *seed* rather than random: the same scene must offer the
    same expressions on every redraw and after a restart, or the sheet a learner
    half-read would come back different.  Seeding by the case keeps different
    scenes from all showing the same first three lines.
    """
    if not bank or limit <= 0:
        return []
    picked: list[EverydayPhrase] = []
    picked_ids: set[str] = set()
    rounds = max(len(c.phrases) for c in bank)
    for round_index in range(rounds):
        for category_index in range(len(bank)):
            if len(picked) >= limit:
                return picked
            # Rotate the category order as well as the phrase within it. Without
            # this, categories after CARD_MAX could never reach a preview/card,
            # no matter which concrete scene seeded it.
            category = bank[_int32(seed + category_index) % len(bank)]
            if round_index >= len(category.phrases):
                continue
            offset = _int32(seed + category_index) % len(category.phrases)
            phrase = category.phrases[(offset + round_index) % len(category.phrases)]
            if phrase.id not in picked_ids:
                picked.append(phrase)
                picked_ids.add(phrase.id)
    return picked


def seed_of(case_json: str) -> int:
    """Stable per-case seed, so the pre-start card and the in-session sheet agree.

    Hashes UTF-16 code units, like Kotlin's ``Char``: an emoji in a case name
    counts as its two surrogates, and encoding first is what makes the phone and
    the desktop land on the same number.
    """
    root = _parse_object(case_json)
    if root is None:
        identifier = ""
    else:
        # `ifBlank`, not `ifEmpty` — an id of "   " falls through to the name.
        identifier = _opt_str(root, "id")
        if not identifier.strip():
            identifier = _opt_str(root, "case_name")
    value = 17
    units = identifier.encode("utf-16-le")
    for index in range(0, len(units), 2):
        unit = units[index] | (units[index + 1] << 8)
        value = _int32(value * 31 + unit)
    return value


# --- level 2 ----------------------------------------------------------------


def skeleton_for(sentence: str) -> str:
    """The frame for *sentence*: the opening kept, the tail replaced by a blank.

    Front-loaded on purpose.  English carries the *move* in the opening words
    ("Sorry, did you say…", "I'd love to, but…") and the situation-specific
    content in the tail, which is exactly the split level 2 wants — the learner
    is handed the part they cannot invent and asked to supply the part they can.
    """
    trimmed = sentence.strip()
    if not trimmed:
        return ""
    if phrase_blanks.has_blank(trimmed):
        return trimmed
    match = _TRAILING_PUNCTUATION.search(trimmed)
    punctuation = match.group(0) if match is not None else ""
    body = trimmed[: len(trimmed) - len(punctuation)] if punctuation else trimmed
    body = body.strip()
    words = [w for w in _WHITESPACE_RUN.split(body) if w]
    if len(words) < 3:
        return trimmed
    keep = min(max(2, (len(words) + 1) // 2), len(words) - 1)
    head = " ".join(words[:keep]).rstrip(",;:—-")
    return f"{head} {BLANK}{punctuation}"


# --- the live tick ----------------------------------------------------------


def rules_for(card: PhrasebookCard) -> list[ObjectiveRule]:
    """Compile the card into coverage rules, so a line the learner actually says
    ticks itself off instead of sitting on the sheet as something they read once.

    This is the half that keeps the phrasebook from becoming scrollable content:
    help that is never observed being used is indistinguishable from help that
    was never useful.  The ticks are advisory and are never graded — a missed one
    costs the learner nothing.
    """
    out: list[ObjectiveRule] = []
    for phrase in card.entries:
        if not phrase.keywords:
            out.append(coverage_engine.rule_for(phrase.en))
        else:
            out.append(
                coverage_engine.rule_for(phrase.en, {"keywords": list(phrase.keywords)})
            )
    return out


def should_hold_mic(policy: OpenBookMicPolicy, level: PhrasebookLevel) -> bool:
    """Whether the sheet should be holding the microphone muted right now.

    Shares the Open Book policy rather than adding a second setting: the
    learner's answer to "may a scaffold mute me while I read it" is one
    preference, not one per scaffold.  Under the default policy the ladder
    splits the same way — the function and the frame are read, while the finished
    sentence is there to be said out loud off the screen, so holding the mic
    there would force a toggle per sentence.
    """
    if policy is OpenBookMicPolicy.NEVER:
        return False
    if policy is OpenBookMicPolicy.ALWAYS:
        return True
    return level.step < PhrasebookLevel.SENTENCE.step


# --- desktop plumbing -------------------------------------------------------


def load_bank(language: str = "en") -> list[EverydayPhraseCategory]:
    """Read the shared bank off disk.

    The only filesystem-aware function here, mirroring the Kotlin split where
    the asset is loaded by the caller and :func:`parse_bank` stays pure — which
    is also what keeps everything above it exercised by plain unit tests.
    """
    from config import EVERYDAY_PHRASES_PATH

    try:
        with open(EVERYDAY_PHRASES_PATH, "r", encoding="utf-8") as handle:
            return parse_bank(handle.read(), language)
    except OSError:
        return []
