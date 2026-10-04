"""The learner's own collected expressions — ledger LOG-02.

Port of Android ``analysis/MyPhrasebook.kt``.

Everything else in the phrasebook is a bank someone else authored.  This is the
return path: a session ends, the feedback names a line the learner said awkwardly
and a better way to say it, and that better way lands here — where "Say It:
Everyday" then drills it like any other phrase.

That loop is the point.  A phrasebook the learner only ever reads is scrollable
content; a phrasebook fed by their own mistakes is the thing they came back for.
Kept as one compact settings value next to :mod:`app.analysis.say_it`'s phrase
progress, which already keys on ``category|phrase`` — so a kept expression
drills, records takes and schedules reviews with no further plumbing, under the
category :data:`CATEGORY`.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, replace
from typing import Any, Mapping, Sequence

from app.analysis import error_identity, everyday_phrasebook
from app.analysis.everyday_phrasebook import EverydayPhrase, EverydayPhraseCategory

SETTING_KEY = "my_phrasebook_v1"

#: The Say It category kept expressions drill under. Part of every stored
#: progress key.
CATEGORY = "My expressions"

#: Ceiling on kept expressions.
#:
#: A collection is only useful while the learner can still see the whole of it.
#: Past this the oldest untouched entries are dropped rather than growing an
#: archive nobody drills — the same bounded-on-purpose reasoning as the Say It
#: take log.
MAX_ENTRIES = 60


@dataclass(frozen=True)
class MyPhrase:
    """One expression the learner kept from their own conversation."""

    #: The better way to say it — the sentence they will drill.
    en: str
    #: What they actually said, kept as the reason this line is here.
    original: str = ""
    #: One line on why the replacement is better, from the correction it came from.
    note: str = ""
    #: Where it came from ("Everyday · At the lab"), for the drill list.
    source: str = ""
    added_at: int = 0


def _opt_str(obj: Mapping[str, Any], key: str) -> str:
    """``org.json``'s ``optString``: absent or null is ``""``, anything else
    stringifies."""
    value = obj.get(key)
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


def _opt_long(obj: Mapping[str, Any], key: str, fallback: int) -> int:
    """``org.json``'s ``optLong``: numbers, plus strings that parse as numbers."""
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


def read(raw_json: str) -> list[MyPhrase]:
    try:
        array = json.loads(raw_json if raw_json.strip() else "[]")
    except (ValueError, TypeError):
        return []
    if not isinstance(array, list):
        # `JSONArray(text)` throws on an object or a scalar; a malformed setting
        # reads as "nothing kept", never as a partial list.
        return []
    out: list[MyPhrase] = []
    for entry in array:
        if not isinstance(entry, Mapping):
            continue
        en = _opt_str(entry, "en").strip()
        if not en:
            continue
        out.append(
            MyPhrase(
                en=en,
                original=_opt_str(entry, "original").strip(),
                note=_opt_str(entry, "note").strip(),
                source=_opt_str(entry, "source").strip(),
                added_at=max(_opt_long(entry, "addedAt", 0), 0),
            )
        )
    return out


def write(phrases: Sequence[MyPhrase]) -> str:
    return json.dumps(
        [
            {
                "en": phrase.en,
                "original": phrase.original,
                "note": phrase.note,
                "source": phrase.source,
                "addedAt": phrase.added_at,
            }
            for phrase in phrases
        ],
        ensure_ascii=False,
        separators=(",", ":"),
    )


def add(phrases: Sequence[MyPhrase], phrase: MyPhrase) -> list[MyPhrase]:
    """Add one expression, newest first.

    Re-adding a line the learner already kept updates it in place rather than
    duplicating it: the same wording is worth correcting twice — that is what
    makes it worth drilling — but two identical cards in the drill list only ever
    read as a bug.  The existing entry keeps its position so a phrase they are
    already working through does not jump to the top on every repeat offence.
    """
    existing_list = list(phrases)
    if not phrase.en.strip():
        return existing_list
    key = error_identity.normalize(phrase.en)
    for index, candidate in enumerate(existing_list):
        if error_identity.normalize(candidate.en) != key:
            continue
        kept_added_at = candidate.added_at if candidate.added_at > 0 else phrase.added_at
        existing_list[index] = replace(phrase, added_at=kept_added_at)
        return existing_list
    return ([phrase] + existing_list)[:MAX_ENTRIES]


def remove(phrases: Sequence[MyPhrase], en: str) -> list[MyPhrase]:
    """Forget one expression. Matching is normalized so the UI can pass the
    displayed text back."""
    key = error_identity.normalize(en)
    return [p for p in phrases if error_identity.normalize(p.en) != key]


def contains(phrases: Sequence[MyPhrase], en: str) -> bool:
    key = error_identity.normalize(en)
    return any(error_identity.normalize(p.en) == key for p in phrases)


def as_category(phrases: Sequence[MyPhrase]) -> EverydayPhraseCategory | None:
    """The kept expressions as a phrasebook category, so the drill screen reads
    one shape."""
    if not phrases:
        return None
    return EverydayPhraseCategory(
        id="mine",
        name=CATEGORY,
        goal=None,
        phrases=tuple(
            EverydayPhrase(
                en=phrase.en,
                function=phrase.source,
                gloss=phrase.note if phrase.note.strip() else None,
                register=None,
                why=phrase.original if phrase.original.strip() else None,
                skeleton=everyday_phrasebook.skeleton_for(phrase.en),
                category_id="mine",
                category_name=CATEGORY,
            )
            for phrase in phrases
        ),
    )
