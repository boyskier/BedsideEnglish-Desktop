"""Semantic invariants for believable Survival English composition."""
import json
import random

import config
from app.analysis.survival_composer import (
    DEFAULT_PERSONA,
    DEFAULT_ROLE,
    DEFAULT_TWIST,
    compose_survival_situation,
    validate_survival_realization,
)


def _load(path: str, key: str) -> list[dict]:
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)[key]


def _banks() -> dict:
    return {
        "personas": _load(config.SURVIVAL_PERSONAS_PATH, "personas"),
        "roles": _load(config.SURVIVAL_ROLES_PATH, "roles"),
        "goals": _load(config.SURVIVAL_GOALS_PATH, "goals"),
        "twists": _load(config.SURVIVAL_TWISTS_PATH, "twists"),
        "user_states": _load(config.SURVIVAL_USER_STATES_PATH, "user_states"),
    }


def test_ten_thousand_seeded_realizations_preserve_frame_invariants():
    situations = _load(config.SURVIVAL_SITUATIONS_PATH, "situations")
    banks = _banks()
    # Every frame must be exercised, and at least 10,000 realizations overall.
    # The seed count is derived rather than fixed: the bank grew from 244 frames
    # to 2,637 with the CON-05 content sync, and a hardcoded 50 would have made
    # this a 131,850-realization test.
    seeds_per_frame = max(4, -(-10_000 // len(situations)))
    sampled = 0
    for frame_index, situation in enumerate(situations):
        for seed_offset in range(seeds_per_frame):
            composed = compose_survival_situation(
                situation,
                rng=random.Random(frame_index * 1000 + seed_offset),
                **banks,
            )
            assert validate_survival_realization(situation, composed) == [], situation["id"]
            # The legacy bank has no role-specific opener realizations, so the
            # concrete scenario counterpart must remain intact.
            assert composed["role_id"] == DEFAULT_ROLE["id"]
            assert composed["counterpart_role"] == situation["counterpart_role"]
            assert composed["setting_tags"] == sorted(composed["setting_tags"])
            sampled += 1
    assert sampled >= 10_000
    assert sampled == len(situations) * seeds_per_frame


def test_ordinary_scene_is_modal_and_challenge_axes_never_stack():
    situations = _load(config.SURVIVAL_SITUATIONS_PATH, "situations")
    banks = _banks()
    samples = []
    for index in range(5000):
        situation = situations[index % len(situations)]
        samples.append(compose_survival_situation(
            situation,
            rng=random.Random(index + 91_000),
            **banks,
        ))

    twists = [item for item in samples if item["twist_id"] != DEFAULT_TWIST["id"]]
    personas = [item for item in samples if item["persona_id"] != DEFAULT_PERSONA["id"]]
    stacked = [
        item for item in samples
        if item["twist_id"] != DEFAULT_TWIST["id"]
        and item["persona_id"] != DEFAULT_PERSONA["id"]
    ]
    ordinary = [item for item in samples if item["composition_challenge_axis"] == "ordinary"]

    assert stacked == []
    assert len(twists) / len(samples) <= 0.20
    assert len(personas) / len(samples) <= 0.30
    assert len(ordinary) / len(samples) >= 0.55


def test_alternate_role_requires_and_uses_its_own_opener():
    situation = {
        "id": "role-variant",
        "category": "Travel & Transit",
        "counterpart_role": "a fellow passenger",
        "public_brief": "A passenger checks a platform with you.",
        "surprise_reveal": "A passenger asks about the platform.",
        "opener": "Did they say platform five?",
        "followups": ["checking the board"],
        "setting_tags": ["travel", "directions"],
        "role_variants": {
            "gate_or_station_staff": {
                "opener": "Tickets, please. Which train are you taking?",
                "counterpart_role": "a station employee checking tickets",
            }
        },
        "user_variants": [{"id": "open", "public_user_context": "", "ai_private": ""}],
        "interaction_goal_ids": [],
        "twist_candidate_ids": ["no_extra_twist"],
        "composition_weights": {"persona": 0, "twist": 0, "goal": 0},
    }
    roles = _load(config.SURVIVAL_ROLES_PATH, "roles")
    composed = compose_survival_situation(
        situation,
        roles=roles,
        rng=random.Random(0),
    )
    assert composed["role_id"] == "gate_or_station_staff"
    assert composed["opener"] == "Tickets, please. Which train are you taking?"
    assert composed["counterpart_role"] == "a station employee checking tickets"
    assert validate_survival_realization(situation, composed) == []


def test_rapid_fire_bank_uses_lived_questions_not_hypothetical_icebreakers():
    with open(config.SURVIVAL_SITUATIONS_PATH, encoding="utf-8") as handle:
        questions = json.load(handle)["rapid_fire_questions"]
    joined = " ".join(questions).lower()
    banned = (
        "if you could teleport",
        "would you rather",
        "if you won the lottery",
        "dinner with anyone",
        "be able to fly",
    )
    assert len(questions) >= 40
    assert all(phrase not in joined for phrase in banned)
    assert sum("today" in question.lower() for question in questions) >= 3
