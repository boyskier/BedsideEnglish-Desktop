"""LOG-06 — the redo/transfer surface the vectors do not describe.

`tests/golden/vectors/redo_transfer.golden.json` pins both engines against
Kotlin. What is left here is the *shape* of the frame pools rather than any one
frame's text: those are content invariants the two apps must keep agreeing on,
and a vector comparing one pool at a time would not notice a duplicate id or a
frame that stopped fitting its function.
"""
from __future__ import annotations

import pytest

from app.analysis import redo_transfer as rt


def target(original: str, corrected: str) -> rt.RedoTarget:
    return rt.RedoTarget(original=original, corrected=corrected,
                         explanation="why", category="grammar")


# ── frame pool invariants ────────────────────────────────────────────────────
def _all_pools() -> list[tuple[str, str, list[tuple[str, str]]]]:
    pools = []
    for domain in ("clinical", "everyday"):
        for function in (rt.QUESTION, rt.INSTRUCTION, rt.EMPATHY, rt.STATEMENT):
            pools.append((domain, function, rt.function_frames(domain, function)))
    return pools


def test_every_pool_has_at_least_one_frame():
    """An empty pool would divide by zero when the variant index is applied."""
    for domain, function, pool in _all_pools():
        assert pool, f"{domain}/{function} pool is empty"


def test_frame_ids_are_unique_across_every_pool():
    """Ids are logged and asserted on; a collision makes two situations
    indistinguishable in the record."""
    seen: dict[str, str] = {}
    for domain, function, pool in _all_pools():
        for frame_id, _text in pool:
            where = f"{domain}/{function}"
            assert frame_id not in seen or seen[frame_id] == where, (
                f"frame id {frame_id!r} appears in both {seen.get(frame_id)} and {where}"
            )
            seen[frame_id] = where


def test_no_frame_text_is_blank():
    for domain, function, pool in _all_pools():
        for frame_id, text in pool:
            assert text.strip(), f"{domain}/{function}/{frame_id} has no text"


def test_the_statement_pools_are_the_broad_ones():
    """A statement can be almost anything, so its pool carries the variety; the
    other three functions get two purpose-built frames each."""
    assert len(rt.function_frames("clinical", rt.STATEMENT)) == len(rt.CLINICAL_FRAMES)
    assert len(rt.function_frames("everyday", rt.STATEMENT)) == len(rt.EVERYDAY_FRAMES)
    for function in (rt.QUESTION, rt.INSTRUCTION, rt.EMPATHY):
        assert len(rt.function_frames("clinical", function)) == 2
        assert len(rt.function_frames("everyday", function)) == 2


def test_clinical_and_everyday_pools_never_share_a_frame():
    clinical: set = set()
    everyday: set = set()
    for domain, _function, pool in _all_pools():
        (clinical if domain == "clinical" else everyday).update(pool)
    assert not clinical & everyday


def test_an_unknown_function_falls_back_to_the_statement_pool():
    assert rt.function_frames("clinical", "NOT_A_FUNCTION") == \
        rt.function_frames("clinical", rt.STATEMENT)


# ── rotation covers the whole pool ───────────────────────────────────────────
@pytest.mark.parametrize("domain", ["clinical", "everyday"])
def test_rotation_visits_every_frame_before_repeating(domain):
    """The point of variant_index is that a learner reviewing the same mistake
    ten times does not get the same situation twice in a row."""
    pool = rt.function_frames(domain, rt.STATEMENT)
    seen = [
        rt.build_transfer_prompt("I went to the hospital", domain=domain, variant_index=i).frame_id
        for i in range(len(pool))
    ]
    assert sorted(seen) == sorted(frame_id for frame_id, _ in pool)


def test_rotation_wraps_rather_than_running_off_the_end():
    pool = rt.function_frames("clinical", rt.STATEMENT)
    first = rt.build_transfer_prompt("statement", variant_index=0).frame_id
    wrapped = rt.build_transfer_prompt("statement", variant_index=len(pool)).frame_id
    assert first == wrapped


def test_a_large_negative_index_is_still_in_range():
    frame_id = rt.build_transfer_prompt("statement", variant_index=-999).frame_id
    assert frame_id in {fid for fid, _ in rt.function_frames("clinical", rt.STATEMENT)}


# ── the instruction always names the form to preserve ────────────────────────
def test_the_instruction_quotes_the_target_and_names_the_task():
    prompt = rt.build_transfer_prompt("I went to the hospital yesterday")
    assert '"I went to the hospital yesterday"' in prompt.instruction
    assert prompt.instruction.startswith("Respond out loud in this situation.")
    assert prompt.target_phrase == "I went to the hospital yesterday"


def test_a_blank_target_still_produces_a_usable_prompt():
    """A blank correction should not crash the drill; it just has nothing to quote."""
    prompt = rt.build_transfer_prompt("   ")
    assert prompt.target_phrase == ""
    assert prompt.scenario


# ── redo selection ───────────────────────────────────────────────────────────
def test_redo_keeps_the_analysis_importance_order():
    """This filters; it never reorders. The analysis already ranked them."""
    candidates = [target(f"origin {i}", f"corrected number {i}") for i in range(5)]
    selected = rt.select_redo_targets(candidates, 3)
    assert [t.corrected for t in selected] == [
        "corrected number 0", "corrected number 1", "corrected number 2",
    ]


def test_redo_skips_unusable_candidates_without_spending_a_slot():
    candidates = [
        target("same thing", "Same thing!"),        # no-op after normalization
        target("", "orphan"),                        # empty side
        target("origin one", "corrected number one"),
        target("origin two", "corrected number two"),
    ]
    selected = rt.select_redo_targets(candidates, 2)
    assert [t.corrected for t in selected] == ["corrected number one", "corrected number two"]


def test_redo_default_cap_is_three():
    candidates = [target(f"origin {i}", f"corrected number {i}") for i in range(6)]
    assert len(rt.select_redo_targets(candidates)) == rt.DEFAULT_MAX_TARGETS == 3


def test_redo_preserves_the_explanation_and_category():
    selected = rt.select_redo_targets([rt.RedoTarget(
        original="I go hospital", corrected="I went to the hospital",
        explanation="past tense", category="grammar:tense",
    )])
    assert selected[0].explanation == "past tense"
    assert selected[0].category == "grammar:tense"
