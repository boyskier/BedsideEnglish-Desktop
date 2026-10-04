"""Reader for ``data/survival_transitions.json`` — ledger LOG-13.

Port of Android's ``analysis/SceneTransitionCatalog.kt``.

The file is the per-category menu of scene changes the "Survival English —
Advanced Beta" prompt is allowed to propose from, plus the errand fact templates
behind the relay card. Only the beta path touches it: an ordinary Survival
session never calls anything here, and the file is new (ledger CON-06), so no
existing scenario data or schema changed.

:func:`parse` takes the JSON **text** rather than a path so the whole thing is
exercised by plain unit tests; :func:`load` is the only filesystem-aware
function, mirroring the Kotlin split where only ``load`` is Android-aware.
"""
from __future__ import annotations

import json
import random as _random
import re
from dataclasses import dataclass
from typing import Any, Mapping, Protocol, Sequence

from config import SURVIVAL_TRANSITIONS_PATH

#: Both braces escaped on Android because its ICU regex rejects a bare ``}``.
#: Python's ``re`` accepts either; the pattern is kept character-identical so a
#: future change to the slot syntax is one edit in two files, not a hunt.
_SLOT_PATTERN = re.compile(r"\{([a-z_]+)\}")


class SceneRandom(Protocol):
    """The single method this module needs from a source of randomness.

    Kotlin takes a ``kotlin.random.Random``; the desktop takes anything with
    ``next_int``. It is an injected object rather than a module-level
    :mod:`random` call because the golden vectors drive it with a scripted
    sequence — two languages' PRNGs never agree, but the *order* in which this
    module consumes draws is behaviour worth pinning.
    """

    def next_int(self, bound: int) -> int:
        """A uniform integer in ``[0, bound)``."""


class _DefaultRandom:
    """Stand-in for Kotlin's ``Random.Default``."""

    def next_int(self, bound: int) -> int:
        return _random.randrange(bound)


DEFAULT_RANDOM: SceneRandom = _DefaultRandom()


def shuffled(items: Sequence[Any], random: SceneRandom) -> list[Any]:
    """Kotlin's ``shuffled(random)``, spelled out.

    Both standard libraries happen to use the same downward Fisher-Yates, but
    relying on that would make the vectors depend on an implementation detail of
    :func:`random.shuffle` rather than on this module. Written out, the draw
    order is part of the port and the golden cases pin it.
    """
    out = list(items)
    for i in range(len(out) - 1, 0, -1):
        j = random.next_int(i + 1)
        out[i], out[j] = out[j], out[i]
    return out


@dataclass(frozen=True)
class Option:
    """One scene change the model may propose, as authored in the JSON."""

    id: str
    title: str
    description: str = ""
    place: str = ""
    role: str = ""
    fact_templates: tuple[str, ...] = ()


@dataclass(frozen=True)
class CategoryMenu:
    """The four kinds of scene change offered for one situation category."""

    moves: tuple[Option, ...] = ()
    time_skips: tuple[Option, ...] = ()
    new_characters: tuple[Option, ...] = ()
    errands: tuple[Option, ...] = ()

    @property
    def is_empty(self) -> bool:
        return not (self.moves or self.time_skips or self.new_characters or self.errands)


class Catalog:
    """A parsed ``survival_transitions.json``."""

    def __init__(
        self,
        defaults: CategoryMenu,
        by_category: Mapping[str, CategoryMenu],
        fact_slots: Mapping[str, tuple[str, ...]],
    ) -> None:
        self._defaults = defaults
        self._by_category = dict(by_category)
        self._fact_slots = dict(fact_slots)

    def menu_for(self, category: str | None) -> CategoryMenu:
        """The menu for ``category``, falling back to the shared defaults.

        The fallback is per-list, not whole-menu: a category that authors its own
        moves but no errands still gets the default errands.
        """
        specific = self._by_category.get((category or "").strip())
        if specific is None:
            return self._defaults
        return CategoryMenu(
            moves=specific.moves or self._defaults.moves,
            time_skips=specific.time_skips or self._defaults.time_skips,
            new_characters=specific.new_characters or self._defaults.new_characters,
            errands=specific.errands or self._defaults.errands,
        )

    def errand_facts(
        self,
        category: str | None,
        place: str,
        count: int = 3,
        random: SceneRandom = DEFAULT_RANDOM,
    ) -> list[str]:
        """The 2–3 concrete facts the learner is handed for a solo errand.

        Deliberately template composition rather than an LLM call: this runs
        mid-session, must be instant and free, and the grader has to be able to
        compare the learner's report against an exact known list.
        """
        errands = self.menu_for(category).errands
        if not errands:
            return []
        normalized_place = place.strip().lower()
        errand: Option | None = None
        for option in errands:
            option_place = option.place.lower()
            # Both sides must be non-empty: `"anything" in ""` is always true, so
            # an errand authored without a `place` would otherwise match every
            # proposal and win ahead of the one that genuinely describes where
            # the learner was sent.
            if normalized_place and option_place and (
                normalized_place in option_place or option_place in normalized_place
            ):
                errand = option
                break
        if errand is None:
            errand = errands[random.next_int(len(errands))]
        if not errand.fact_templates:
            return []
        picked = shuffled(errand.fact_templates, random)[: max(count, 1)]
        return [self.fill_slots(template, random) for template in picked]

    def fill_slots(self, template: str, random: SceneRandom) -> str:
        """Replace each ``{slot}`` with one of its authored values.

        A slot with no values is left as written and consumes no draw — which is
        what keeps a typo in the JSON from silently shifting every later pick.
        """

        def substitute(match: re.Match[str]) -> str:
            values = self._fact_slots.get(match.group(1))
            if not values:
                return match.group(0)
            return values[random.next_int(len(values))]

        return _SLOT_PATTERN.sub(substitute, template)

    def prompt_block_for(self, category: str | None) -> str:
        """The "only propose from this list" block for the beta system prompt.

        Empty when the category has nothing to offer, in which case the prompt
        omits the section entirely and the tool is never worth calling.
        """
        menu = self.menu_for(category)
        if menu.is_empty:
            return ""
        lines: list[str] = []

        def section(header: str, type_: str, options: Sequence[Option]) -> None:
            if not options:
                return
            lines.append(header)
            for option in options:
                extras = []
                if option.place:
                    extras.append(f'place="{option.place}"')
                if option.role:
                    extras.append(f'new_character_role="{option.role}"')
                suffix = f" [{', '.join(extras)}]" if extras else ""
                lines.append(
                    f'  - type="{type_}", title="{option.title}": {option.description}{suffix}'
                )

        section("MOVE TO A NEARBY PLACE:", "move", menu.moves)
        section("SKIP AHEAD IN TIME:", "time_skip", menu.time_skips)
        section("A DIFFERENT PERSON TAKES OVER:", "new_character", menu.new_characters)
        section(
            "SEND THE USER OFF ALONE, THEN HAVE THEM REPORT BACK:",
            "solo_errand",
            menu.errands,
        )
        return "\n".join(lines)


EMPTY = Catalog(CategoryMenu(), {}, {})

_cached: Catalog | None = None


def load() -> Catalog:
    """The parsed catalog from ``data/``; empty (and harmless) if unreadable.

    A failed *read* is deliberately not cached. A transient filesystem error
    would otherwise leave every later solo errand in this process factless, and a
    factless errand is the one outcome the relay task must never produce — the
    partner is told the learner is back with news they were never given. A
    genuinely malformed file still short-circuits cheaply, because :func:`parse`
    returns :data:`EMPTY` without raising and that result *is* cached.
    """
    global _cached
    if _cached is not None:
        return _cached
    try:
        with open(SURVIVAL_TRANSITIONS_PATH, encoding="utf-8") as handle:
            text = handle.read()
    except OSError:
        return EMPTY
    parsed = parse(text)
    _cached = parsed
    return parsed


def reset_cache() -> None:
    """Drop the memoized catalog. For tests and for a content hot-reload."""
    global _cached
    _cached = None


def parse(text: str) -> Catalog:
    """Parse the catalog JSON. Malformed input yields :data:`EMPTY`, never raises."""
    try:
        root = json.loads(text)
    except (ValueError, TypeError):
        return EMPTY
    if not isinstance(root, Mapping):
        return EMPTY
    slots: dict[str, tuple[str, ...]] = {}
    raw_slots = root.get("fact_slots")
    if isinstance(raw_slots, Mapping):
        for key, value in raw_slots.items():
            slots[str(key)] = _string_list(value)
    defaults = _parse_menu(root.get("defaults"))
    categories: dict[str, CategoryMenu] = {}
    raw_categories = root.get("categories")
    if isinstance(raw_categories, Mapping):
        for key, value in raw_categories.items():
            categories[str(key)] = _parse_menu(value)
    return Catalog(defaults, categories, slots)


def _parse_menu(obj: Any) -> CategoryMenu:
    if not isinstance(obj, Mapping):
        return CategoryMenu()
    return CategoryMenu(
        moves=_parse_options(obj.get("moves")),
        time_skips=_parse_options(obj.get("time_skips")),
        new_characters=_parse_options(obj.get("new_characters")),
        errands=_parse_options(obj.get("errands")),
    )


def _parse_options(array: Any) -> tuple[Option, ...]:
    if not isinstance(array, Sequence) or isinstance(array, (str, bytes)):
        return ()
    out: list[Option] = []
    for index, item in enumerate(array):
        if not isinstance(item, Mapping):
            continue
        title = _opt_str(item, "title").strip()
        if not title:
            continue
        # The fallback numbers the *source* position, not the kept one, so an id
        # stays stable when an earlier entry is later given a title.
        out.append(
            Option(
                id=_opt_str(item, "id").strip() or f"option_{index}",
                title=title,
                description=_opt_str(item, "description").strip(),
                place=_opt_str(item, "place").strip(),
                role=_opt_str(item, "role").strip(),
                fact_templates=_string_list(item.get("fact_templates")),
            )
        )
    return tuple(out)


def _string_list(array: Any) -> tuple[str, ...]:
    if not isinstance(array, Sequence) or isinstance(array, (str, bytes)):
        return ()
    out = []
    for item in array:
        text = _coerce_str(item).strip()
        if text:
            out.append(text)
    return tuple(out)


def _opt_str(obj: Mapping[str, Any], key: str) -> str:
    """``org.json``'s ``optString``: absent or null is ``""``, anything else stringifies."""
    return _coerce_str(obj.get(key))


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
