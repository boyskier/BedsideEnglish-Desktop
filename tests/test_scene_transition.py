"""LOG-13 — the parts of the scene-transition feature the golden vectors cannot reach.

The protocol and the catalog's parsing, menus and errand facts are pinned to
Kotlin by `tests/golden/vectors/scene_transition*.golden.json`. What is left
needs either the filesystem (`SceneTransitionCatalog.load` takes a `Context` on
Android, so the Kotlin side cannot export it from a JVM unit test), a second
thread, or a constant no exported call happens to read. Those expectations are
taken directly off `voice/SceneTransition.kt` and `analysis/SceneTransitionCatalog.kt`
instead; each test names the rule it holds.
"""
import json
import threading

import pytest

import config
from app.analysis import scene_transition_catalog as catalog
from app.voice import scene_transition as st


@pytest.fixture(autouse=True)
def clear_catalog_cache():
    """The catalog memoizes a successful parse; every test starts cold."""
    catalog.reset_cache()
    yield
    catalog.reset_cache()


# ── the shipped data file ────────────────────────────────────────────────────

def test_shipped_catalog_parses_and_offers_every_kind():
    """`data/survival_transitions.json` (ledger CON-06) is not just well-formed.

    The golden vectors run against a small inline fixture, so nothing there would
    notice the real file losing a section — and a category with no errands hands
    the relay task nothing to work with.
    """
    loaded = catalog.load()
    menu = loaded.menu_for(None)
    assert menu.moves and menu.time_skips and menu.new_characters and menu.errands
    assert not menu.is_empty


def test_every_shipped_category_can_fill_its_errand_facts():
    """Each authored category must reach a non-empty fact list.

    A slot the JSON never defines is left as a literal `{name}`, which would
    reach the learner as the placeholder rather than a fact. This is the check
    that a new category cannot be added with a typo'd slot.
    """
    with open(config.SURVIVAL_TRANSITIONS_PATH, encoding="utf-8") as handle:
        raw = json.load(handle)
    loaded = catalog.load()
    for category in list(raw.get("categories", {})) + [None]:
        errands = loaded.menu_for(category).errands
        assert errands, f"{category}: no errands, so a solo errand has nothing to hand over"
        for errand in errands:
            facts = loaded.errand_facts(category, errand.place, 3, _Draws([0]))
            assert facts, f"{category}/{errand.id}: no facts"
            for fact in facts:
                assert "{" not in fact, f"{category}/{errand.id}: unfilled slot in {fact!r}"


def test_shipped_prompt_block_is_offered_for_every_category():
    with open(config.SURVIVAL_TRANSITIONS_PATH, encoding="utf-8") as handle:
        raw = json.load(handle)
    loaded = catalog.load()
    for category in list(raw.get("categories", {})) + [None]:
        block = loaded.prompt_block_for(category)
        assert block, f"{category}: empty prompt block, so the tool is never worth calling"
        assert "SEND THE USER OFF ALONE" in block


# ── load() and its cache ─────────────────────────────────────────────────────

def test_load_memoizes_a_successful_parse():
    first = catalog.load()
    assert catalog.load() is first


def test_a_failed_read_is_not_cached(monkeypatch, tmp_path):
    """The one rule `load`'s comment is written around.

    A transient read failure that got cached would leave every later solo errand
    in this process factless, and a factless errand is the outcome the relay task
    must never produce: the partner is told the learner is back with news they
    were never given.
    """
    missing = tmp_path / "nope.json"
    monkeypatch.setattr(catalog, "SURVIVAL_TRANSITIONS_PATH", str(missing))
    assert catalog.load() is catalog.EMPTY
    assert catalog._cached is None

    missing.write_text(json.dumps({"defaults": {"moves": [{"id": "m", "title": "Move?"}]}}))
    recovered = catalog.load()
    assert [option.id for option in recovered.menu_for(None).moves] == ["m"]


def test_a_malformed_file_is_cached():
    """Unlike a failed read: parse() already short-circuited it without raising."""
    parsed = catalog.parse("{ not json")
    assert parsed is catalog.EMPTY
    assert parsed.menu_for(None).is_empty


# ── the gate under concurrency ───────────────────────────────────────────────

def test_the_budget_holds_when_two_threads_race():
    """Kotlin guards `admit` with `synchronized`; the desktop voice thread is real.

    Without the lock, a check-then-increment across threads lets more proposals
    through than the conversation is allowed to show.
    """
    gate = st.SceneTransitionGate(max_proposals=5, cooldown_millis=0, lead_in_millis=0)
    admitted = []
    barrier = threading.Barrier(8)

    def attempt():
        barrier.wait()
        if gate.admit(st.SceneTransitionType.MOVE, 0).is_admitted:
            admitted.append(1)

    threads = [threading.Thread(target=attempt) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(admitted) == 5


def test_mark_session_start_is_idempotent_across_threads():
    gate = st.SceneTransitionGate()
    barrier = threading.Barrier(4)

    def start(at):
        barrier.wait()
        gate.mark_session_start(at)

    threads = [threading.Thread(target=start, args=(at,)) for at in (0, 100, 200, 300)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    # Whichever call won, a second one must not have moved it — the lead-in still
    # has to have elapsed measured from that single start.
    assert gate._started_at_millis in (0, 100, 200, 300)
    before = gate._started_at_millis
    gate.mark_session_start(999_999)
    assert gate._started_at_millis == before


# ── constants the UI layer reads ─────────────────────────────────────────────

def test_timeout_constants_match_kotlin():
    """No exported call reads these, so only this test stops them drifting.

    Values from `SceneTransitionGate`'s companion object. The blocking timeout is
    the one that matters most: on a session whose tool came up blocking, the model
    is genuinely mute until the response lands, so the ordinary 30 s is dead air.
    """
    assert st.PROPOSAL_TIMEOUT_MILLIS == 30_000
    assert st.PROPOSAL_TIMEOUT_BLOCKING_MILLIS == 8_000
    assert st.RELAY_READING_TIMEOUT_MILLIS == 45_000
    assert st.PROPOSAL_TIMEOUT_BLOCKING_MILLIS < st.PROPOSAL_TIMEOUT_MILLIS
    assert st.RELAY_READING_TIMEOUT_MILLIS > st.PROPOSAL_TIMEOUT_MILLIS


def test_gate_limit_constants_match_kotlin():
    assert st.MAX_PROPOSALS_PER_SESSION == 5
    assert st.COOLDOWN_MILLIS == 60_000
    assert st.LEAD_IN_MILLIS == 40_000
    assert st.RETURN_COOLDOWN_MILLIS == 15_000
    assert st.REQUESTED_COOLDOWN_MILLIS == 15_000


def test_the_shorter_cooldowns_are_capped_by_the_session_cooldown():
    """A deliberately loose gate (the offline demo's) must stay loose in both directions."""
    gate = st.SceneTransitionGate(cooldown_millis=5_000)
    assert gate._return_cooldown_millis == 5_000
    assert gate._requested_cooldown_millis == 5_000


def test_narrator_role_is_shared_with_the_session_mapper():
    """`session_mapper` declared this constant while LOG-13 was still TODO."""
    from app.analysis import session_mapper

    assert session_mapper.NARRATOR_ROLE is st.NARRATOR_ROLE
    assert st.NARRATOR_ROLE == "narrator"


class _Draws:
    """The vectors' scripted random, reused here so facts come out deterministically."""

    def __init__(self, draws):
        self._draws = list(draws)
        self._index = 0

    def next_int(self, bound: int) -> int:
        draw = self._draws[self._index % len(self._draws)]
        self._index += 1
        return draw % bound
