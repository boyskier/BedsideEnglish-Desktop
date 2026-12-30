"""Free Talk — port of Android's ``FreeTalkTest.kt`` plus the desktop launch helpers."""
from __future__ import annotations

import json
import os
import random
import re
import unicodedata

import config
from app.analysis import free_talk, score_domains
from app.analysis.prompt_builder import build_analysis_prompt, build_lounge_prompt
from app.voice import mock_client

CASE_FILE = os.path.join(config.CASES_DIR, "lounge", "free_talk.json")
EVAL_FILE = os.path.join(config.EVAL_DIR, "free_talk.json")


def _shipped_case() -> dict:
    with open(CASE_FILE, encoding="utf-8") as handle:
        return json.load(handle)


def _shipped_eval() -> dict:
    with open(EVAL_FILE, encoding="utf-8") as handle:
        return json.load(handle)


def _words(text: str) -> int:
    return sum(
        1 for token in re.split(r"\s+", text)
        if any(unicodedata.category(ch)[0] == "L" or unicodedata.category(ch) == "Nd" for ch in token)
    )


def test_shipped_case_is_an_everyday_lounge_case_with_its_own_rubric():
    case = _shipped_case()
    assert case["id"] == free_talk.CASE_ID
    assert case["scenario_type"] == free_talk.SCENARIO_TYPE
    assert case["eval_template"] == free_talk.EVAL_TEMPLATE
    assert "{context_text}" in case["prompt_template"]
    assert len(case["topic_suggestions"]) > 0
    assert free_talk.is_free_talk(case)
    assert score_domains.is_everyday_case(case)
    assert os.path.exists(os.path.join(config.EVAL_DIR, f"{case['eval_template']}.json"))


def test_kickoff_asks_for_a_single_short_opener():
    assert "ONE short sentence" in _shipped_case()["kickoff_text"]


def test_rubric_scores_the_four_everyday_keys():
    eval_data = _shipped_eval()
    assert set(eval_data["metrics"]) == {"naturalness", "interaction", "fluency", "comprehension_repair"}
    assert score_domains.infer_analysis_domain(
        _shipped_case(), eval_data, mode="lounge", eval_template=free_talk.EVAL_TEMPLATE
    ) == "everyday"
    # The rubric's own name is enough to route a session to the everyday domain.
    assert score_domains.infer_analysis_domain(None, {"name": "Free Talk Eval"}) == "everyday"


def test_prompt_carries_topic_and_ends_with_the_brevity_rules():
    prompt = free_talk.build_prompt(_shipped_case(), "  my trip to Busan  ")
    assert "TODAY'S TOPIC (chosen by the user): my trip to Busan" in prompt
    assert "{context_text}" not in prompt
    assert prompt.rstrip().endswith(free_talk.PARTNER_RULES.rstrip())
    assert "ONE short sentence" in prompt


def test_prompt_without_topic_lets_the_learner_lead():
    prompt = free_talk.build_prompt(_shipped_case(), "")
    assert "No topic was chosen" in prompt
    assert free_talk.PARTNER_RULES_MARKER in prompt


def test_a_case_without_a_template_gets_the_default_persona():
    prompt = free_talk.build_prompt({"prompt_template": "   "}, "")
    assert prompt.startswith("You are a relaxed, friendly conversation partner")
    assert free_talk.PARTNER_RULES_MARKER in prompt


def test_partner_rules_are_flush_left_and_complete():
    lines = free_talk.PARTNER_RULES.split("\n")
    assert lines[0] == "YOUR MOST IMPORTANT RULE — SAY AS LITTLE AS POSSIBLE:"
    assert lines[-1] == 'RIGHT: "Nice! Which trail?"'
    assert len(lines) == 16
    assert not any(line.startswith(" ") for line in lines)


def test_system_prompt_uses_the_built_override_and_falls_back_to_free_talk_rules():
    case = _shipped_case()
    built = free_talk.build_prompt(case, "cooking")
    with_override = dict(case, persona_override=built)
    assert build_lounge_prompt(with_override, "ignored").startswith(built)

    # A snapshot that lost its override must still get the brevity rules.
    bare = dict(case, **{free_talk.TOPIC_FIELD: "cooking"})
    fallback = build_lounge_prompt(bare, "")
    assert free_talk.PARTNER_RULES_MARKER in fallback
    assert "cooking" in fallback

    # Picked from the plain lounge list: the context box is the topic.
    from_lounge_list = build_lounge_prompt(case, "my weekend")
    assert "TODAY'S TOPIC (chosen by the user): my weekend" in from_lounge_list
    assert free_talk.PARTNER_RULES_MARKER in from_lounge_list

    # Other lounge scenarios are untouched.
    other = {"id": "lounge_watercooler", "title": "Break"}
    assert free_talk.PARTNER_RULES_MARKER not in build_lounge_prompt(other, "anything")


def test_talk_share_counts_each_side_and_skips_narration():
    transcript = json.dumps([
        {"role": "model", "text": "Hey! What's up today?"},
        {"role": "user", "text": "I went hiking with my friends on Saturday and it was great."},
        {"role": "narrator", "text": "[SCENE CHANGE] later that day"},
        {"role": "model", "text": "Nice! Which trail?"},
        {"role": "user", "text": "Bukhansan."},
    ])
    share = free_talk.compute_talk_share(transcript)
    assert share is not None
    assert share.learner_words == 13
    assert share.learner_turns == 2
    assert share.partner_words == 7
    assert share.partner_turns == 2
    assert share.longest_learner_turn_words == 12
    assert share.long_partner_turns == 0
    assert abs(share.learner_share - 13.0 / 20.0) < 1e-9
    assert share.avg_learner_words_per_turn == 6.5
    assert share.avg_partner_words_per_turn == 3.5


def test_talk_share_is_none_when_nobody_spoke():
    for raw in ("", "   ", "not json", "{}", "[]", '[{"role":"narrator","text":"Scene changes"}]',
                '[{"role":"user","text":"— …"}]'):
        assert free_talk.compute_talk_share(raw) is None, raw


def test_analysis_note_is_blank_outside_free_talk():
    transcript = '[{"role":"user","text":"Hello there"}]'
    assert free_talk.analysis_note({"id": "lounge_watercooler"}, transcript) == ""
    assert free_talk.analysis_note(None, transcript) == ""


def test_analysis_note_explains_the_muted_partner_and_reports_talk_share():
    long_turn = " ".join(["word"] * 25)
    transcript = json.dumps([
        {"role": "model", "text": long_turn},
        {"role": "user", "text": "one two three four five"},
    ])
    note = free_talk.analysis_note(
        {"id": free_talk.CASE_ID, "scenario_type": "free_talk", free_talk.TOPIC_FIELD: "movies"},
        transcript,
    )
    assert "FREE TALK NOTE" in note
    assert '"movies"' in note
    assert "Never penalize the learner for the partner's short turns" in note
    assert "Learner share of all words: 17%" in note
    assert "exceeded its brief in 1 turn(s)" in note
    assert "avg 5.0 words/turn, longest 5; partner 25 words in 1 turn(s), avg 25.0 words/turn." in note


def test_averages_round_half_up_like_java_format():
    # 9 words over 4 turns is 2.25: Java's %.1f prints 2.3, Python's would print 2.2.
    transcript = json.dumps(
        [{"role": "user", "text": "a b c"}, {"role": "user", "text": "a b"},
         {"role": "user", "text": "a b"}, {"role": "user", "text": "a b"}]
    )
    note = free_talk.analysis_note({"id": free_talk.CASE_ID}, transcript)
    assert "learner 9 words in 4 turn(s), avg 2.3 words/turn" in note
    assert free_talk._fmt(0.25) == "0.3"
    assert free_talk._fmt(3.0) == "3.0"


def test_analysis_note_overrides_the_concise_answer_everyday_rule():
    note = free_talk.analysis_note(_shipped_case(), "[]")
    assert "NOT a transactional exchange" in note
    assert "TALK SHARE" not in note


def test_the_analysis_prompt_carries_the_note_only_for_free_talk():
    transcript = [
        {"turn_index": 0, "role": "assistant", "text": "Hey! What's up?"},
        {"turn_index": 1, "role": "user", "text": "I went hiking on Saturday."},
    ]
    case = dict(_shipped_case(), **{free_talk.TOPIC_FIELD: "hiking"})
    prompt = build_analysis_prompt(transcript, case, _shipped_eval())
    assert "FREE TALK NOTE" in prompt
    assert '"hiking"' in prompt
    assert "learner 5 words in 1 turn(s)" in prompt
    assert "partner 3 words in 1 turn(s)" in prompt
    # Before the output schema, after the transcript.
    assert prompt.index("TRANSCRIPT:") < prompt.index("FREE TALK NOTE") < prompt.index("Return ONLY a valid JSON object")

    other = build_analysis_prompt(transcript, {"id": "lounge_watercooler", "system": "lounge"}, _shipped_eval())
    assert "FREE TALK NOTE" not in other


def test_offline_demo_partner_also_keeps_it_short():
    lines = mock_client.lounge_script(_shipped_case())
    assert lines
    for line in lines:
        assert _words(line) <= 8, f"too long: {line}"
    script, _user_lines = mock_client.MockVoiceClient._lounge_script(_shipped_case())
    assert script == lines
    # Other lounge scenarios keep their own scripts.
    assert mock_client.lounge_script({"scenario_type": "debate"})[0].startswith("All right")


def test_brevity_guard_ignores_short_turns_and_flags_long_ones():
    guard = free_talk.BrevityGuard()
    assert guard.on_partner_turn("Oh nice — which trail did you take?") is None
    long_turn = (
        "That sounds amazing! I love hiking too. The mountains are so peaceful and the "
        "fresh air really clears your head. Which trail did you take?"
    )
    note = guard.on_partner_turn(long_turn)
    assert note is not None
    assert "ONE short sentence" in note
    assert "Never reply to it" in note
    assert "was 25 words" in note
    assert guard.nudges_sent == 1


def test_brevity_guard_boundary_is_strictly_more_than_sixteen_words():
    guard = free_talk.BrevityGuard()
    assert guard.on_partner_turn(" ".join(["word"] * 16)) is None
    assert guard.on_partner_turn(" ".join(["word"] * 17)) is not None


def test_brevity_guard_stops_after_its_cap():
    guard = free_talk.BrevityGuard(max_words=3, max_nudges=2)
    long_turn = "one two three four five"
    assert guard.on_partner_turn(long_turn) is not None
    assert guard.on_partner_turn(long_turn) is not None
    assert guard.on_partner_turn(long_turn) is None
    assert guard.nudges_sent == 2


def test_brevity_guard_only_for_free_talk():
    assert free_talk.brevity_guard_for(_shipped_case()) is not None
    assert free_talk.brevity_guard_for({"id": "lounge_watercooler"}) is None
    assert free_talk.brevity_guard_for(None) is None


def test_is_free_talk_matches_exactly_after_trimming():
    assert free_talk.is_free_talk({"scenario_type": "free_talk"})
    assert free_talk.is_free_talk({"id": " lounge_free_talk "})
    assert not free_talk.is_free_talk({"scenario_type": "FREE_TALK"})
    assert not free_talk.is_free_talk({})
    assert not free_talk.is_free_talk(None)


# ── Launch helpers (Android: FreeTalkPanel) ─────────────────────────────────

def test_load_scenario_reads_the_shipped_case():
    assert free_talk.load_scenario() == _shipped_case()
    assert free_talk.load_scenario(os.path.join(config.DATA_DIR, "no_such_dir")) is None


def test_topic_suggestions_are_trimmed_and_blank_free():
    assert free_talk.topic_suggestions(_shipped_case()) == _shipped_case()["topic_suggestions"]
    assert free_talk.topic_suggestions({"topic_suggestions": [" a ", "", None, "b"]}) == ["a", "b"]
    assert free_talk.topic_suggestions({}) == []
    assert free_talk.topic_suggestions(None) == []


def test_surprise_me_never_repeats_the_current_topic():
    suggestions = ["a", "b", "c"]
    rng = random.Random(7)
    for _ in range(30):
        assert free_talk.surprise_topic(suggestions, "b", rng) in ("a", "c")
    assert free_talk.surprise_topic(["only"], "only") == "only"
    assert free_talk.surprise_topic([], "typed") == "typed"


def test_topic_chip_toggles_and_the_box_is_capped():
    assert free_talk.toggle_topic("", "My hobbies") == "My hobbies"
    assert free_talk.toggle_topic("My hobbies", "My hobbies") == ""
    assert len(free_talk.clamp_topic("x" * 500)) == free_talk.TOPIC_MAX_CHARS == 200


def test_session_case_name_shows_at_most_forty_characters_of_the_topic():
    case = _shipped_case()
    assert free_talk.session_case_name(case, "  ") == "Free Talk"
    assert free_talk.session_case_name(case, " cooking ") == "Free Talk: cooking"
    assert free_talk.session_case_name(case, "x" * 40) == "Free Talk: " + "x" * 40
    assert free_talk.session_case_name(case, "x" * 41) == "Free Talk: " + "x" * 40 + "…"
    assert free_talk.session_case_name({}, "") == "Free Talk"


def test_compose_session_case_carries_prompt_title_and_topic():
    scenario = _shipped_case()
    case_id, case_name, case = free_talk.compose_session_case(scenario, "  my trip to Busan ")
    assert case_id == free_talk.CASE_ID
    assert case_name == "Free Talk: my trip to Busan"
    assert case["case_name"] == case_name
    assert case[free_talk.TOPIC_FIELD] == "my trip to Busan"
    assert case["persona_override"] == free_talk.build_prompt(scenario, "my trip to Busan")
    # The authored scenario is untouched, and the snapshot still routes and scores as Free Talk.
    assert "persona_override" not in scenario
    assert free_talk.is_free_talk(case)
    assert build_lounge_prompt(case, "") == case["persona_override"].strip()
    assert score_domains.infer_analysis_domain(case, _shipped_eval(), mode="lounge") == "everyday"


def test_compose_session_case_records_an_opened_phrase_preview():
    from app.analysis import everyday_phrasebook

    scenario = _shipped_case()
    _, _, plain = free_talk.compose_session_case(scenario, "")
    _, _, previewed = free_talk.compose_session_case(scenario, "", previewed=True)
    assert previewed == json.loads(
        everyday_phrasebook.mark_previewed(json.dumps(plain, ensure_ascii=False))
    )
    assert previewed != plain
