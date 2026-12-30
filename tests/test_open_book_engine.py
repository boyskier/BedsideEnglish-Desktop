"""LOG-01 — the Open Book surface the vectors cannot reach.

`tests/golden/vectors/open_book_engine.golden.json` pins 74 cases against Kotlin:
the card, the two ladders, the text-shape handling for the four ways the library
writes an assessment, and the mic policy. All 15 deliberate mutations of this
module fail at least one of them.

What is left here is the seam with the rest of the desktop: the coverage rules
the checklist compiles into, and the `practice_aids` numbers LOG-21's prompt
block reads. Neither crosses the language boundary, so neither can be a vector.
"""
from __future__ import annotations

import json

import pytest

from app.analysis import coverage_engine, open_book_engine as ob


def case(**fields) -> str:
    return json.dumps({"id": "cardio_001", **fields})


def card(**fields):
    return ob.card_for(case(**fields))


# ── the checklist becomes live coverage rules ───────────────────────────────
def test_authored_domains_and_keywords_reach_the_coverage_engine():
    """The point of the compile step: a row ticks off ordinary speech.

    "Exertional trigger" would otherwise only tick when the learner said the
    word "exertional" — precisely the word a beginner will not use.
    """
    built = card(
        reference_soap={"assessment": "Stable Angina"},
        objective_cues=[{"objective": "Exertional trigger",
                         "domains": ["hpi_triggers"],
                         "keywords": ["walk", "uphill", "stairs"]}],
    )
    (rule,) = ob.rules_for(built)
    assert rule.objective == "Exertional trigger"
    assert "hpi_triggers" in rule.domains
    # The coverage engine stems authored keywords into `tokens`.
    assert "walk" in rule.tokens
    assert rule.authored


def test_one_domain_and_one_keyword_are_enough():
    """A row names the places an answer could come from, not a set to exhaust."""
    built = card(
        reference_soap={"assessment": "Stable Angina"},
        objective_cues=[{"objective": "Exertional trigger",
                         "domains": ["hpi_triggers", "hpi_timing", "hpi_severity"],
                         "keywords": ["walking", "uphill", "stairs"]}],
    )
    (rule,) = ob.rules_for(built)
    assert len(rule.domains) == 3 and rule.min_domains == 1
    assert len(rule.tokens) > 1 and rule.min_tokens == 1


def test_a_row_authoring_neither_falls_back_to_the_generic_rule():
    built = card(
        reference_soap={"assessment": "Stable Angina"},
        objective_cues=[{"objective": "Onset and duration"}],
    )
    (rule,) = ob.rules_for(built)
    assert rule == coverage_engine.rule_for("Onset and duration")


def test_rules_keep_card_order():
    """The objectives are the keys live ticks are stored under."""
    built = card(
        reference_soap={"assessment": "Stable Angina"},
        objective_cues=[{"objective": "First"}, {"objective": "Second"},
                        {"objective": "Third"}],
    )
    assert [rule.objective for rule in ob.rules_for(built)] == ["First", "Second", "Third"]
    assert ob.must_ask_objectives(built) == ["First", "Second", "Third"]


def test_a_card_with_no_checklist_compiles_to_no_rules():
    built = card(reference_soap={"assessment": "Contact Dermatitis"})
    assert ob.rules_for(built) == []


# ── what the finished session reports about itself ──────────────────────────
def test_an_unaided_session_reports_no_practice_aids():
    """An empty payload, not a payload of zeros.

    LOG-21's block fires on the presence of a key, so a zeroed entry would ask
    the evaluator to excuse scaffolding the learner never opened.
    """
    assert ob.practice_aids_payload(ob.aids_used(0, 0, False)) == {}


def test_each_kind_of_help_is_reported_separately():
    """Three numbers because they mean three different things — the diagnosis was
    handed over, the closing script was, or the whole case was briefed first."""
    payload = ob.practice_aids_payload(ob.aids_used(2, 1, True))
    assert payload == {"briefed": True, "sections_revealed": 2, "closing_revealed": 1}


def test_the_closing_ladder_can_be_the_only_help_taken():
    """The learner who worked the history out alone and froze on the ending.

    Reporting that as a fully scaffolded session would misdescribe exactly the
    thing the second ladder exists to distinguish.
    """
    payload = ob.practice_aids_payload(ob.aids_used(0, 2, False))
    assert payload == {"closing_revealed": 2}
    assert "sections_revealed" not in payload


def test_negative_levels_are_clamped_rather_than_reported():
    assert ob.practice_aids_payload(ob.aids_used(-3, -1, False)) == {}


def test_aids_any_is_false_only_when_nothing_was_opened():
    assert not ob.aids_used(0, 0, False).any
    assert ob.aids_used(1, 0, False).any
    assert ob.aids_used(0, 1, False).any
    assert ob.aids_used(0, 0, True).any


# ── the card accepts a parsed case as well as a JSON string ─────────────────
def test_card_for_accepts_an_already_parsed_case():
    """Desktop code holds cases as dicts; re-serialising to re-parse is waste."""
    parsed = {"id": "x", "reference_soap": {"assessment": "Iron Deficiency Anaemia"}}
    assert ob.card_for(parsed).diagnosis == "Iron Deficiency Anaemia"


def test_card_for_rejects_a_non_object_document():
    assert ob.card_for("[1, 2, 3]") is None
    assert ob.card_for("null") is None


# ── the ladders, as a caller walks them ─────────────────────────────────────
def test_walking_the_diagnosis_ladder_to_the_top_and_stopping():
    built = card(
        reference_soap={"assessment": "ACS until proven otherwise. DDx: STEMI, PE"},
        objective_cues=[{"objective": "Onset", "say": "When did it start?"}],
    )
    level = ob.OpenBookLevel.HIDDEN
    walked = []
    while True:
        level = built.next_level(level)
        if level is None:
            break
        walked.append(level)
    assert walked == [ob.OpenBookLevel.SHORTLIST, ob.OpenBookLevel.DIAGNOSIS,
                      ob.OpenBookLevel.CHECKLIST, ob.OpenBookLevel.SCRIPT]


def test_a_case_with_no_differentials_opens_straight_at_the_answer():
    """A one-item shortlist would just be the answer with extra taps."""
    built = card(reference_soap={"assessment": "Contact Dermatitis"})
    assert not built.has_shortlist
    assert built.next_level(ob.OpenBookLevel.HIDDEN) == ob.OpenBookLevel.DIAGNOSIS


def test_the_closing_ladder_is_independent_of_the_diagnosis_ladder():
    built = card(reference_soap={"assessment": "Contact Dermatitis",
                                 "plan": "Topical steroid twice daily for a week."})
    assert built.next_closing_level(ob.ClosingLevel.HIDDEN) == ob.ClosingLevel.FRAME
    assert built.next_closing_level(ob.ClosingLevel.FRAME) == ob.ClosingLevel.SCRIPT
    assert built.next_closing_level(ob.ClosingLevel.SCRIPT) is None


def test_a_derived_closing_leaves_the_clinical_content_blank():
    """Mechanically rewriting a chart plan into a sentence for a patient would
    have a preclinical learner reciting management they do not understand."""
    built = card(reference_soap={"assessment": "Rhabdomyolysis",
                                 "plan": "Aggressive IV hydration with Normal Saline."})
    plan_lines = built.closing.lines_for(ob.ClosingMove.PLAN)
    assert any(line.has_blank for line in plan_lines)
    assert any(line.chart_note == "Aggressive IV hydration with Normal Saline"
               for line in plan_lines)


def test_a_suspected_diagnosis_is_spoken_without_the_label():
    built = card(teaching={"diagnosis": "Suspected Biliary Colic"})
    explain = built.closing.lines_for(ob.ClosingMove.EXPLAIN)[0]
    assert explain.say == "Based on what you've told me, I think this is Biliary Colic."
    assert built.diagnosis == "Suspected Biliary Colic"


def test_a_derived_closing_always_makes_all_four_moves():
    built = card(reference_soap={"assessment": "Contact Dermatitis"})
    assert built.closing.moves == list(ob.ClosingMove)
    assert not built.closing.authored


@pytest.mark.parametrize("mode,supported", [
    ("encounter", True), ("survival", False), ("interview", False),
    ("teachback", False), ("listening", False),
])
def test_only_a_clinical_encounter_has_a_hidden_diagnosis_to_reveal(mode, supported):
    assert ob.is_supported_mode(mode) is supported
