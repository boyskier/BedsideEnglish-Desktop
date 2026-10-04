"""Tests for the Survival English feature — situation bank, prompts, analysis notes."""
import collections
import json
import random

import config
from app.analysis.prompt_builder import (
    LISTENING_ACCENTS,
    SPEECH_CLARITY_STYLES,
    build_analysis_prompt,
    build_survival_prompt,
    listening_accent_instruction,
    speech_clarity_instruction,
)
from app.analysis.survival_composer import (
    DEFAULT_ROLE,
    choose_novel_situation,
    compose_novel_survival_situation,
    compose_survival_situation,
    estimate_survival_variant_counts,
    public_brief_for,
    validate_survival_realization,
)


def load_bank() -> dict:
    with open(config.SURVIVAL_SITUATIONS_PATH, encoding="utf-8") as f:
        return json.load(f)


def load_personas() -> dict:
    with open(config.SURVIVAL_PERSONAS_PATH, encoding="utf-8") as f:
        return json.load(f)


def load_roles() -> dict:
    with open(config.SURVIVAL_ROLES_PATH, encoding="utf-8") as f:
        return json.load(f)


def load_goals() -> dict:
    with open(config.SURVIVAL_GOALS_PATH, encoding="utf-8") as f:
        return json.load(f)


def load_twists() -> dict:
    with open(config.SURVIVAL_TWISTS_PATH, encoding="utf-8") as f:
        return json.load(f)


def load_user_states() -> dict:
    with open(config.SURVIVAL_USER_STATES_PATH, encoding="utf-8") as f:
        return json.load(f)


# ── data bank ──────────────────────────────────────────────────────────────────

# Every situation carries these; the composer relies on all of them.
SITUATION_CORE_FIELDS = (
    "id", "category", "title", "setting", "opener", "followups",
    "public_brief", "surprise_reveal", "counterpart_role", "hidden_scene",
    "ai_private", "setting_tags",
    "interaction_goal_ids", "twist_candidate_ids", "user_state_ids",
)

# Axes a situation may decline. "Hangouts & Long Talks" frames are open-ended
# conversations with no alternate counterpart role and no scripted user variant;
# `persona` is likewise optional because the composer draws one from the shared
# persona bank when a frame does not pin its own. `survival_composer` reads all
# three through `.get(...) or []`, and the realization stress test below proves
# every frame still composes.
SITUATION_OPTIONAL_FIELDS = ("persona", "user_variants", "role_candidate_ids")

# One title collision exists upstream (two distinct frames, distinct ids).
# Titles are display-only, so this is cosmetic -- but the allowlist keeps a
# *new* collision failing.
KNOWN_DUPLICATE_TITLES = {"Overcoming Self-Doubt"}

# ── Known upstream content defect, measured 2026-08-16 ────────────────────────
# A newer generation of situations was authored against an axis vocabulary the
# shipped banks never gained: role_peer/role_staff/role_stranger/role_friend,
# goal_casual/goal_get_help/goal_express_preference/goal_build_rapport,
# twist_time_pressure/twist_misunderstanding, state_calm/state_hurried. Those
# frames also write `user_variants` as {label, prompt} instead of the composer's
# {id, public_user_context, ai_private}.
#
# Both engines intersect candidate ids with the banks, so nothing crashes -- the
# frames simply fall back to the default role/twist/state every time. The cost is
# silent: 18% of the bank loses the persona/twist variety Survival v3 exists to
# provide, on Android as much as here, because data/ is shared.
#
# These ceilings freeze the defect at its measured size. They are not approval:
# fixing it means either adding the ids to the banks or re-authoring the frames,
# tracked as CON-13 in docs/parity/PARITY_LEDGER.md.
DANGLING_AXIS_SITUATION_CEILING = 473
LEGACY_USER_VARIANT_CEILING = 1419


def test_situations_have_required_fields():
    bank = load_bank()
    situations = bank["situations"]
    assert len(situations) >= 2000, "want a large bank of random situations"
    for s in situations:
        for field in SITUATION_CORE_FIELDS:
            assert field in s, f"situation {s.get('id', '?')} missing {field}"
        assert len(s["opener"]) > 10
        assert isinstance(s["followups"], list) and s["followups"]
        for variant in s.get("user_variants") or []:
            if set(variant) == {"label", "prompt"}:
                continue  # legacy shape; see LEGACY_USER_VARIANT_CEILING
            assert "id" in variant
            assert "public_user_context" in variant
            assert "ai_private" in variant
        assert isinstance(s["setting_tags"], list) and s["setting_tags"]
        for field in ("role_candidate_ids", "user_variants"):
            if field in s:
                assert isinstance(s[field], list) and s[field], \
                    f"situation {s['id']}: {field} present but empty"
        assert isinstance(s["interaction_goal_ids"], list) and s["interaction_goal_ids"]
        assert isinstance(s["twist_candidate_ids"], list) and s["twist_candidate_ids"]
        assert isinstance(s["user_state_ids"], list) and s["user_state_ids"]


def test_optional_axes_are_the_documented_exception_not_the_rule():
    """Guards against an upstream export that silently drops an axis wholesale."""
    situations = load_bank()["situations"]
    for field in SITUATION_OPTIONAL_FIELDS:
        present = sum(1 for s in situations if s.get(field))
        assert present > len(situations) * 0.4, \
            f"only {present}/{len(situations)} situations carry '{field}'"


def test_situation_ids_and_titles_unique():
    situations = load_bank()["situations"]
    ids = [s["id"] for s in situations]
    assert len(ids) == len(set(ids))

    counts = collections.Counter(s["title"] for s in situations)
    duplicates = {title for title, n in counts.items() if n > 1}
    assert duplicates <= KNOWN_DUPLICATE_TITLES, \
        f"new duplicate situation titles upstream: {sorted(duplicates - KNOWN_DUPLICATE_TITLES)}"


def test_multiple_categories():
    cats = {s["category"] for s in load_bank()["situations"]}
    assert len(cats) >= 6


def test_rapid_fire_pool_is_rich():
    pool = load_bank()["rapid_fire_questions"]
    assert len(pool) >= 30
    assert all(isinstance(q, str) and q.strip() for q in pool)


def test_persona_bank_is_rich_and_valid():
    personas = load_personas()["personas"]
    assert len(personas) >= 40
    ids = [p["id"] for p in personas]
    assert len(ids) == len(set(ids))
    for p in personas:
        for field in (
            "id", "label", "persona_profile", "speaking_style",
            "behavior", "compatible_categories",
        ):
            assert field in p, f"persona {p.get('id', '?')} missing {field}"
        assert p["persona_profile"].strip()
        assert isinstance(p["compatible_categories"], list) and p["compatible_categories"]


def test_v3_composition_banks_are_valid():
    banks = {
        "roles": (load_roles()["roles"], ("id", "label", "counterpart_role", "role_behavior", "compatible_categories")),
        "goals": (load_goals()["goals"], ("id", "label", "instruction", "compatible_categories")),
        "twists": (load_twists()["twists"], ("id", "label", "instruction", "compatible_categories")),
        "user_states": (load_user_states()["user_states"], ("id", "label", "public_user_context", "ai_private", "compatible_categories")),
    }
    for name, (items, fields) in banks.items():
        assert len(items) >= 15, f"{name} bank should be reusable and rich"
        ids = [item["id"] for item in items]
        assert len(ids) == len(set(ids)), f"{name} IDs must be unique"
        for item in items:
            for field in fields:
                assert field in item, f"{name} item {item.get('id', '?')} missing {field}"
            assert isinstance(item["compatible_categories"], list) and item["compatible_categories"]


def test_situation_candidate_ids_resolve_to_banks():
    role_ids = {r["id"] for r in load_roles()["roles"]}
    goal_ids = {g["id"] for g in load_goals()["goals"]}
    twist_ids = {t["id"] for t in load_twists()["twists"]}
    state_ids = {s["id"] for s in load_user_states()["user_states"]}

    banks = {
        "role_candidate_ids": role_ids,
        "interaction_goal_ids": goal_ids,
        "twist_candidate_ids": twist_ids,
        "user_state_ids": state_ids,
    }

    affected = set()
    dangling: dict[str, set[str]] = {field: set() for field in banks}
    for s in load_bank()["situations"]:
        for field, known in banks.items():
            # role_candidate_ids is optional (see SITUATION_OPTIONAL_FIELDS).
            unknown = set(s.get(field) or []) - known
            if unknown:
                affected.add(s["id"])
                dangling[field] |= unknown

    assert len(affected) <= DANGLING_AXIS_SITUATION_CEILING, (
        f"{len(affected)} situations now reference ids that exist in no bank "
        f"(ceiling {DANGLING_AXIS_SITUATION_CEILING}). New dangling ids: "
        f"{ {k: sorted(v) for k, v in dangling.items() if v} }"
    )


def test_legacy_user_variant_shape_does_not_spread():
    legacy = sum(
        1
        for s in load_bank()["situations"]
        for v in (s.get("user_variants") or [])
        if set(v) == {"label", "prompt"}
    )
    assert legacy <= LEGACY_USER_VARIANT_CEILING, (
        f"{legacy} user_variants use the composer-invisible {{label, prompt}} shape "
        f"(ceiling {LEGACY_USER_VARIANT_CEILING})"
    )


def test_dangling_axis_references_never_reach_the_prompt():
    """The defect must stay inert: a frame with unknown ids still composes safely."""
    role_ids = {r["id"] for r in load_roles()["roles"]}
    situations = load_bank()["situations"]
    offenders = [
        s for s in situations
        if set(s.get("role_candidate_ids") or []) - role_ids
    ]
    assert offenders, "expected the known upstream defect to still be present"

    for index, situation in enumerate(offenders[:200]):
        composed = compose_survival_situation(situation, rng=random.Random(index))
        assert validate_survival_realization(situation, composed) == [], situation["id"]
        assert composed["role_id"] in role_ids or composed["role_id"] == DEFAULT_ROLE["id"]


# ── prompt building ────────────────────────────────────────────────────────────

def _sample_situation() -> dict:
    return load_bank()["situations"][0]


def test_survival_prompt_contains_scene():
    s = _sample_situation()
    prompt = build_survival_prompt(s, accent="us", style="clear")
    assert s["opener"] in prompt
    assert s["persona"] in prompt
    assert public_brief_for(s) in prompt
    assert "NOT a medical scenario" in prompt
    assert "PUBLIC SCENE" in prompt
    assert "DISCLOSURE BOUNDARY" in prompt


def test_composed_survival_prompt_records_persona_and_variant():
    s = _sample_situation()
    personas = load_personas()["personas"]
    composed = compose_survival_situation(
        s,
        personas=personas,
        roles=load_roles()["roles"],
        goals=load_goals()["goals"],
        twists=load_twists()["twists"],
        user_states=load_user_states()["user_states"],
        rng=random.Random(7),
    )
    prompt = build_survival_prompt(composed, accent="us", style="clear")
    assert composed["persona_id"]
    assert composed["persona_label"]
    assert composed["role_id"]
    assert composed["interaction_goal_id"]
    assert composed["twist_id"]
    assert composed["user_variant_id"]
    assert composed["counterpart_role"] in prompt
    assert composed["persona_profile"] in prompt
    assert composed["role_behavior"] in prompt
    assert composed["interaction_goal_instruction"] in prompt
    assert composed["user_variant_private"] in prompt
    assert composed["public_brief"] in prompt
    if composed["twist_instruction"]:
        assert composed["twist_instruction"] in prompt


def test_variant_count_estimate_counts_semantically_reachable_realizations():
    counts = estimate_survival_variant_counts(
        load_bank()["situations"],
        personas=load_personas()["personas"],
        roles=load_roles()["roles"],
        goals=load_goals()["goals"],
        twists=load_twists()["twists"],
        user_states=load_user_states()["user_states"],
        accent_count=len(LISTENING_ACCENTS),
        style_count=len(SPEECH_CLARITY_STYLES),
    )
    assert counts["scenario_frames"] >= 200
    assert counts["scene_variants"] > counts["scenario_frames"]
    # Persona and twist are alternative challenge axes and alternate roles need
    # a matching opener, so this must not regress to the old Cartesian headline.
    assert counts["scene_variants"] < 1_000_000
    assert counts["listening_variants"] > counts["scene_variants"]


def test_random_picker_prioritizes_least_practised_frames():
    situations = [
        {"id": "seen_often"},
        {"id": "seen_once"},
        {"id": "never_seen"},
    ]
    picked = choose_novel_situation(
        situations,
        practice_counts={"seen_often": 9, "seen_once": 1},
        rng=random.Random(2),
    )
    assert picked["id"] == "never_seen"


def test_composer_avoids_an_already_seen_variant():
    situation = _sample_situation()
    kwargs = {
        "personas": load_personas()["personas"],
        "roles": load_roles()["roles"],
        "goals": load_goals()["goals"],
        "twists": load_twists()["twists"],
        "user_states": load_user_states()["user_states"],
    }
    first = compose_survival_situation(
        situation, rng=random.Random(7), **kwargs,
    )
    from app.analysis.survival_composer import survival_variant_key
    second = compose_novel_survival_situation(
        situation,
        seen_variant_keys={survival_variant_key(first)},
        rng=random.Random(7),
        **kwargs,
    )
    assert survival_variant_key(second) != survival_variant_key(first)


def test_default_accent_and_style_add_nothing():
    assert listening_accent_instruction("us") == ""
    assert speech_clarity_instruction("clear") == ""
    assert listening_accent_instruction("nonsense") == ""  # falls back to us


def test_accent_and_style_are_appended():
    s = _sample_situation()
    prompt = build_survival_prompt(s, accent="in", style="street")
    assert "Indian English accent" in prompt
    assert "HARD MODE" in prompt


def test_every_accent_has_name_and_instruction_shape():
    for key, (name, instruction) in LISTENING_ACCENTS.items():
        assert name
        if key != "us":
            assert "accent" in instruction.lower()
            assert "caricature" in instruction.lower()


def test_every_style_has_label():
    for key, (name, _) in SPEECH_CLARITY_STYLES.items():
        assert name


def test_rapid_fire_prompt_embeds_sampled_questions():
    situation = {
        "scenario_type": "rapid_fire",
        "question_samples": ["What beer do you want?", "Coffee or tea?"],
    }
    prompt = build_survival_prompt(situation)
    assert '"What beer do you want?"' in prompt
    assert '"Coffee or tea?"' in prompt
    assert "speed small talk" in prompt


def test_hidden_live_turn_is_still_persisted_in_memory():
    """Ear-only UI policy must never remove a turn from analysis history."""
    from app.ui.session_base import SessionBase

    session = SessionBase.__new__(SessionBase)
    session._pron_audio_buffer = bytearray()
    session._session_id = None
    session._transcript = []
    displayed = []
    session._should_display_transcript_turn = lambda *args: False
    session._append_transcript_turn = lambda *args, **kwargs: displayed.append(args)
    session._on_patient_turn = lambda text: None
    session._on_user_turn = lambda text: None
    session._update_phase_tracking_from_user_turn = lambda text: None

    session._handle_event({
        "type": "transcript", "role": "patient", "text": "Gate B12.", "turn_index": 0,
    })

    assert session._transcript[0]["text"] == "Gate B12."
    assert displayed == []


def test_survival_ear_only_hides_real_voice_but_not_typed_demo(monkeypatch):
    from app.ui.survival_tab import SurvivalTab

    class Flag:
        def get(self):
            return True

    class Status:
        def set(self, value):
            self.value = value

    tab = SurvivalTab.__new__(SurvivalTab)
    tab.dev_mode = False
    tab._ear_only_var = Flag()
    tab._listening_status_var = Status()

    monkeypatch.setattr("app.ui.survival_tab.queries.get_setting", lambda *args: "gemini")
    assert tab._should_display_transcript_turn("patient", "Gate B12.", 3) is False
    assert tab._last_hidden_ai_turn == (3, "Gate B12.")

    monkeypatch.setattr("app.ui.survival_tab.queries.get_setting", lambda *args: "demo")
    assert tab._should_display_transcript_turn("patient", "Visible typed line.", 4) is True


def test_survival_reveal_records_assistance_event():
    from app.ui.survival_tab import SurvivalTab

    class Status:
        def set(self, value):
            self.value = value

    tab = SurvivalTab.__new__(SurvivalTab)
    tab._running = True
    tab._last_hidden_ai_turn = (7, "Platform four, not fourteen.")
    tab._listening_status_var = Status()
    tab._append_system_message = lambda message: None
    events = []
    tab._record_learning_event = lambda event_type, **details: events.append(
        (event_type, details)
    )

    tab._reveal_last_line()

    assert events == [(
        "transcript_reveal",
        {"turn_index": 7, "source": "survival_ear_only_last_line"},
    )]
    assert tab._last_hidden_ai_turn is None
    tab._reveal_last_line()
    assert len(events) == 1


# ── analysis-side notes ────────────────────────────────────────────────────────

def _analysis_for(case: dict) -> str:
    transcript = [{"turn_index": 0, "role": "user", "text": "Hello"}]
    eval_data = {"output_sections": ["scores", "summary"], "metrics": {}}
    return build_analysis_prompt(transcript, case, eval_data)


def test_analysis_notes_for_survival_session():
    case = {
        "id": "lab_after_experiment",
        "survival_mode": True,
        "listening_accent": "aus",
        "speech_style": "street",
    }
    prompt = _analysis_for(case)
    assert "SURVIVAL ENGLISH NOTE" in prompt
    assert "Australian English accent" in prompt
    assert "comprehension-repair" in prompt.lower()


def test_analysis_marks_transcript_reveal_as_listening_assistance():
    prompt = _analysis_for({
        "id": "mailroom",
        "survival_mode": True,
        "learning_events": [
            {"event_type": "transcript_reveal", "turn_index": 2},
            {"event_type": "transcript_reveal", "turn_index": 5},
        ],
    })
    assert "LISTENING ASSISTANCE NOTE" in prompt
    assert "2 time(s)" in prompt
    assert "unaided listening comprehension" in prompt


def test_analysis_uses_live_speed_change_evidence():
    prompt = _analysis_for({
        "id": "mailroom",
        "survival_mode": True,
        "playback_speed": 1.0,
        "learning_events": [{
            "event_type": "playback_speed_change",
            "requested_speed": 1.5,
        }],
    })
    assert "changed during the session (1.00x → 1.50x)" in prompt


def test_analysis_does_not_reinject_live_role_prompt_as_instructions():
    prompt = _analysis_for({
        "id": "mailroom",
        "survival_mode": True,
        "system_prompt_snapshot": "UNIQUE_LIVE_INSTRUCTION never correct grammar",
    })
    assert "UNIQUE_LIVE_INSTRUCTION" not in prompt


def test_lounge_eval_uses_everyday_not_clinical_metric_keys():
    with open(config.EVAL_DIR + "/lounge.json", encoding="utf-8") as handle:
        metrics = json.load(handle)["metrics"]
    assert set(metrics) == {
        "naturalness", "interaction", "comprehension_repair", "fluency",
    }
    assert "medical_accuracy" not in metrics
    assert "clinical_reasoning" not in metrics


def test_no_survival_notes_for_regular_case():
    prompt = _analysis_for({"id": "cardio_001"})
    assert "SURVIVAL ENGLISH NOTE" not in prompt


def test_us_accent_gets_no_accent_note():
    prompt = _analysis_for({"survival_mode": True, "listening_accent": "us"})
    assert "accent as" not in prompt  # no accent NOTE paragraph


def test_analysis_records_deterministic_playback_speed_challenge():
    prompt = _analysis_for({"survival_mode": True, "playback_speed": 2.25})
    assert "2.25x speed" in prompt
    assert "deterministic" in prompt


# ── eval template ──────────────────────────────────────────────────────────────

def test_survival_eval_template_uses_only_everyday_metric_keys():
    import os
    path = os.path.join(config.EVAL_DIR, "survival.json")
    with open(path, encoding="utf-8") as f:
        tpl = json.load(f)
    assert set(tpl["metrics"].keys()) == {
        "naturalness", "interaction", "comprehension_repair", "fluency"
    }
    assert "medical_accuracy" not in tpl["metrics"]
    assert "clinical_reasoning" not in tpl["metrics"]
    assert "summary" in tpl["output_sections"]


def test_survival_analysis_prompt_is_everyday_not_medical():
    prompt = _analysis_for({"survival_mode": True, "id": "survival_test"})
    assert "expert second-language conversation coach" in prompt
    assert "expert medical education evaluator" not in prompt
    assert "US-style clinical learning environments" not in prompt
    assert "patient-friendly explanations" not in prompt
    assert "everyday-english" in prompt


def test_regular_analysis_prompt_remains_clinical():
    prompt = _analysis_for({"id": "cardio_001"})
    assert "expert medical education evaluator" in prompt
    assert "US-style" in prompt
    assert "clinical learning environments" in prompt
