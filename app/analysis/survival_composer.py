"""Composable Survival English scenario assembly.

The data files define scenario frames and persona overlays separately. This
module combines them into one concrete per-session prompt payload while keeping
the user-facing disclosure separate from AI-private instructions.
"""
from __future__ import annotations

import copy
import random
from typing import Any


DEFAULT_USER_VARIANT = {
    "id": "open",
    "public_user_context": "",
    "ai_private": (
        "Do not assume whether the user is local, affected, knowledgeable, or "
        "confused. Let the user's first response establish their position and "
        "adapt naturally."
    ),
}

DEFAULT_PERSONA = {
    "id": "scenario_default",
    "label": "Scenario default",
    "persona_profile": "Use the counterpart role exactly as written in the scenario.",
    "speaking_style": "Natural, concise everyday speech.",
    "behavior": "React to the user's actual answer and keep the interaction grounded.",
    "compatible_categories": ["*"],
}

DEFAULT_ROLE = {
    "id": "scenario_default_role",
    "label": "Scenario-defined counterpart",
    "counterpart_role": "{scenario_role}",
    "role_behavior": "Use the scenario's concrete counterpart role exactly.",
    "compatible_categories": ["*"],
}

DEFAULT_GOAL = {
    "id": "scenario_followups",
    "label": "Scenario follow-ups",
    "instruction": "Let the conversation follow the scenario's natural follow-up directions.",
    "compatible_categories": ["*"],
}

DEFAULT_TWIST = {
    "id": "no_extra_twist",
    "label": "No extra twist",
    "instruction": "",
    "compatible_categories": ["*"],
}


# Composition is deliberately conservative.  The old implementation sampled
# every category-compatible bank independently, which allowed a gate agent to
# inherit a passenger's fixed seat-recline opener and made an extra twist the
# default in practice.  These defaults make the ordinary base scene modal while
# still permitting one controlled overlay per session.
DEFAULT_COMPOSITION_WEIGHTS = {
    "persona": 0.25,
    "twist": 0.15,
    "goal": 0.35,
    "open_user_state": 0.60,
}

# Personas without explicit tag constraints are only considered globally safe
# when they describe conversational style rather than a different occupation or
# backstory.  More specific personas must opt in with compatible/requires tags.
GENERAL_PERSONA_IDS = {
    "warm_question_asker",
    "blunt_kind_solver",
    "distracted_multitasker",
    "sarcastic_deadpan",
    "shy_apologetic",
    "dramatic_low_stakes",
    "overly_formal",
    "quiet_observer",
    "jokey_deflector",
    "embarrassed_recoverer",
    "detail_clarifier",
    "easily_impressed",
    "soft_spoken_mumbler",
}

GOAL_REQUIRED_ANY_TAGS = {
    "keep_smalltalk_alive": {"social", "peer", "group", "waiting", "campus", "food"},
    "confirm_information": {"numbers", "time", "schedule", "announcement", "directions", "price", "policy", "names"},
    "repair_misunderstanding": {"misunderstanding", "names", "numbers", "unexpected"},
    "joint_problem_solving": {"shared_space", "housing", "travel", "workplace", "service", "unexpected"},
    "polite_refusal_practice": {"boundary", "service", "invitation", "social"},
    "boundary_or_space_negotiation": {"boundary", "shared_space", "housing"},
    "ask_for_or_give_directions": {"directions", "travel", "campus", "hospital"},
    "choose_between_options": {"options", "preference", "ordering", "food", "service"},
    "clarify_price_or_terms": {"price", "money", "policy", "service"},
    "readback_numbers_or_codes": {"numbers", "readback", "phone_call", "time", "price"},
    "correct_wrong_assumption": {"misunderstanding", "names", "unexpected"},
    "make_or_decline_invitation": {"invitation", "social", "group", "peer"},
    "explain_simple_system": {"policy", "service", "ordering", "travel", "campus", "hospital"},
    "recover_from_awkwardness": {"social", "unexpected", "names", "group"},
    "ask_preference": {"preference", "options", "ordering", "food"},
    "apologize_and_fix": {"unexpected", "misunderstanding", "shared_space", "service"},
    "schedule_or_coordinate": {"schedule", "time", "workplace", "campus"},
    "soft_exit_practice": {"social", "boundary", "service", "group"},
}

TWIST_REQUIRED_ANY_TAGS = {
    "misheard_detail": {"numbers", "names", "time", "announcement", "directions", "misunderstanding"},
    "wrong_name_or_identity": {"names", "unexpected", "service"},
    "numbers_too_fast": {"numbers", "time", "price", "phone_call", "readback"},
    "app_or_machine_failure": {"service", "travel", "ordering", "housing"},
    "time_pressure": {"time", "schedule", "travel", "ordering", "service", "workplace"},
    "policy_confusion": {"policy", "service", "travel", "housing"},
    "overconfident_wrong": {"misunderstanding", "numbers", "names"},
    "partial_information": {"numbers", "names", "time", "directions", "announcement", "policy"},
    "unexpected_upsell": {"service", "price", "ordering"},
    "tiny_spill_or_mess": {"food", "shared_space", "housing", "workplace"},
    "shared_resource_shortage": {"shared_space", "workplace", "food", "housing"},
    "too_many_options": {"options", "ordering", "preference", "service"},
    "missing_receipt_or_proof": {"proof", "service", "price"},
    "awkward_social_pressure": {"social", "group", "invitation", "boundary"},
    "public_attention": {"social", "group", "unexpected"},
    "spelling_or_pronunciation": {"names", "numbers", "phone_call"},
    "weather_or_delay": {"travel", "schedule", "time"},
    "unclear_ownership": {"shared_space", "housing", "ordering", "unexpected"},
    "harmless_secret_or_surprise": {"social", "invitation", "group", "unexpected"},
    "needs_polite_exit": {"social", "boundary", "service", "group"},
    "culture_or_custom_question": {"social", "food", "housing", "campus"},
}


def public_brief_for(situation: dict[str, Any]) -> str:
    """Return the user-visible setup for non-surprise mode."""
    return (
        situation.get("public_brief")
        or situation.get("setting")
        or "A real-life situation starts around you."
    )


def surprise_reveal_for(situation: dict[str, Any]) -> str:
    """Return the short reveal shown after the AI's first line."""
    return (
        situation.get("surprise_reveal")
        or situation.get("public_brief")
        or situation.get("setting")
        or "A real-life situation just started."
    )


def _setting_tags(situation: dict[str, Any]) -> set[str]:
    tags = set(situation.get("setting_tags") or [])
    tags.update(situation.get("goal_tags") or [])
    tags.update(situation.get("twist_tags") or [])
    return tags


def _matches_category(item: dict[str, Any], category: str | None) -> bool:
    compatible = item.get("compatible_categories") or ["*"]
    return "*" in compatible or (category in compatible)


def _matches_tags(item: dict[str, Any], situation: dict[str, Any]) -> bool:
    tags = _setting_tags(situation)
    requires_any = set(item.get("requires_any_tags") or [])
    if requires_any and not (tags & requires_any):
        return False
    excludes_any = set(item.get("excludes_any_tags") or [])
    if excludes_any and (tags & excludes_any):
        return False
    compatible_tags = set(item.get("compatible_tags") or [])
    if compatible_tags and not (tags & compatible_tags):
        return False
    return True


def _compatible(item: dict[str, Any], situation: dict[str, Any]) -> bool:
    return _matches_category(item, situation.get("category")) and _matches_tags(item, situation)


def _id_tag_compatible(
    item: dict[str, Any],
    situation: dict[str, Any],
    requirements: dict[str, set[str]],
) -> bool:
    """Apply semantic requirements for legacy bank rows with no tag metadata."""
    required = requirements.get(str(item.get("id") or ""), set())
    return not required or bool(required & _setting_tags(situation))


def _composition_weight(situation: dict[str, Any], name: str) -> float:
    configured = situation.get("composition_weights") or {}
    raw = configured.get(name, DEFAULT_COMPOSITION_WEIGHTS[name])
    try:
        return min(1.0, max(0.0, float(raw)))
    except (TypeError, ValueError):
        return DEFAULT_COMPOSITION_WEIGHTS[name]


def _role_variant_map(situation: dict[str, Any]) -> dict[str, dict[str, Any]]:
    variants = situation.get("role_variants") or {}
    if isinstance(variants, dict):
        return {
            str(role_id): dict(value)
            for role_id, value in variants.items()
            if isinstance(value, dict)
        }
    if isinstance(variants, list):
        return {
            str(value.get("role_id")): dict(value)
            for value in variants
            if isinstance(value, dict) and value.get("role_id")
        }
    return {}


def _by_id(items: list[dict[str, Any]] | None) -> dict[str, dict[str, Any]]:
    return {item.get("id"): item for item in (items or []) if item.get("id")}


def _bank_candidates(
    situation: dict[str, Any],
    items: list[dict[str, Any]] | None,
    ids: list[str] | None,
) -> list[dict[str, Any]]:
    if not items:
        return []
    index = _by_id(items)
    if ids:
        pool = [index[i] for i in ids if i in index]
    else:
        pool = list(index.values())
    return [item for item in pool if _compatible(item, situation)]


def compatible_personas(
    situation: dict[str, Any],
    personas: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    """Return semantically safe persona overlays for this frame.

    Legacy persona rows were category-only, so occupational/backstory personas
    could silently replace the meaning of a scene.  General speaking-style
    overlays remain available; specific personas must carry tag constraints.
    """
    if not personas:
        return [DEFAULT_PERSONA]
    matches = [
        p for p in personas
        if _compatible(p, situation)
        and (
            p.get("id") in GENERAL_PERSONA_IDS
            or p.get("compatible_tags")
            or p.get("requires_any_tags")
            or p.get("excludes_any_tags")
        )
    ]
    return matches or [DEFAULT_PERSONA]


def compatible_roles(
    situation: dict[str, Any],
    roles: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    """Return roles whose frame provides a matching opener realization.

    The scenario-defined role is always safe.  An alternate role is opt-in and
    must have a ``role_variants`` entry with its own opener, preventing a role
    swap from inheriting dialogue that only the original counterpart could say.
    """
    index = _by_id(roles)
    default = index.get(DEFAULT_ROLE["id"], DEFAULT_ROLE)
    matches = [default]
    for role_id, realization in _role_variant_map(situation).items():
        item = index.get(role_id)
        if (
            item
            and role_id != DEFAULT_ROLE["id"]
            and realization.get("opener")
            and _compatible(item, situation)
        ):
            matches.append(item)
    return matches


def compatible_goals(
    situation: dict[str, Any],
    goals: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    ids = situation.get("interaction_goal_ids") or []
    matches = [
        item for item in _bank_candidates(situation, goals, ids)
        if _id_tag_compatible(item, situation, GOAL_REQUIRED_ANY_TAGS)
    ]
    return matches or [DEFAULT_GOAL]


def compatible_twists(
    situation: dict[str, Any],
    twists: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    ids = situation.get("twist_candidate_ids") or ["no_extra_twist"]
    matches = [
        item for item in _bank_candidates(situation, twists, ids)
        if item.get("id") == DEFAULT_TWIST["id"]
        or _id_tag_compatible(item, situation, TWIST_REQUIRED_ANY_TAGS)
    ]
    return matches or [DEFAULT_TWIST]


def compatible_user_states(
    situation: dict[str, Any],
    user_states: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    # Frame-local states are written against the concrete opener and therefore
    # take precedence over the old category-wide bank.  Reusable states remain
    # available to new frames that do not define local variants.
    local = situation.get("user_variants") or []
    if local:
        return [copy.deepcopy(v) for v in local]
    ids = situation.get("user_state_ids") or []
    matches = _bank_candidates(situation, user_states, ids)
    return matches or [DEFAULT_USER_VARIANT]


def _choice(items: list[dict[str, Any]], rng=random) -> dict[str, Any]:
    if not items:
        return {}
    return copy.deepcopy(rng.choice(items))


def _choose_user_state(
    situation: dict[str, Any],
    candidates: list[dict[str, Any]],
    rng=random,
) -> dict[str, Any]:
    if not candidates:
        return copy.deepcopy(DEFAULT_USER_VARIANT)
    open_states = [item for item in candidates if item.get("id") == "open"]
    if open_states and rng.random() < _composition_weight(situation, "open_user_state"):
        return copy.deepcopy(open_states[0])
    alternatives = [item for item in candidates if item.get("id") != "open"]
    return _choice(alternatives or candidates, rng)


def _choose_goal(
    situation: dict[str, Any],
    candidates: list[dict[str, Any]],
    rng=random,
) -> dict[str, Any]:
    non_default = [item for item in candidates if item.get("id") != DEFAULT_GOAL["id"]]
    if non_default and rng.random() < _composition_weight(situation, "goal"):
        return _choice(non_default, rng)
    return copy.deepcopy(DEFAULT_GOAL)


def _choose_single_overlay(
    situation: dict[str, Any],
    persona_candidates: list[dict[str, Any]],
    twist_candidates: list[dict[str, Any]],
    rng=random,
) -> tuple[dict[str, Any], dict[str, Any], str]:
    """Choose at most one persona/twist challenge axis."""
    personas = [p for p in persona_candidates if p.get("id") != DEFAULT_PERSONA["id"]]
    twists = [t for t in twist_candidates if t.get("id") != DEFAULT_TWIST["id"]]
    persona_weight = _composition_weight(situation, "persona") if personas else 0.0
    twist_weight = _composition_weight(situation, "twist") if twists else 0.0
    total = persona_weight + twist_weight
    if total > 0.95:
        scale = 0.95 / total
        persona_weight *= scale
        twist_weight *= scale

    roll = rng.random()
    if roll < persona_weight:
        return _choice(personas, rng), copy.deepcopy(DEFAULT_TWIST), "persona"
    if roll < persona_weight + twist_weight:
        return copy.deepcopy(DEFAULT_PERSONA), _choice(twists, rng), "twist"
    return copy.deepcopy(DEFAULT_PERSONA), copy.deepcopy(DEFAULT_TWIST), "ordinary"


def _render_counterpart_role(role: dict[str, Any], scenario_role: str) -> str:
    template = role.get("counterpart_role") or "{scenario_role}"
    return template.replace("{scenario_role}", scenario_role)


def _count(items: list[dict[str, Any]]) -> int:
    return max(1, len(items))


def estimate_survival_variant_counts(
    situations: list[dict[str, Any]],
    personas: list[dict[str, Any]] | None = None,
    roles: list[dict[str, Any]] | None = None,
    goals: list[dict[str, Any]] | None = None,
    twists: list[dict[str, Any]] | None = None,
    user_states: list[dict[str, Any]] | None = None,
    accent_count: int = 1,
    style_count: int = 1,
) -> dict[str, int]:
    """Count realizations the semantic composer can actually produce.

    Persona and twist are mutually exclusive challenge axes, so they are added
    rather than multiplied.  The ordinary/default goal is counted explicitly.
    This intentionally replaces the old inflated Cartesian-product headline.
    """
    scene_variants = 0
    for situation in situations:
        if situation.get("scenario_type") == "rapid_fire":
            continue
        persona_count = len([
            p for p in compatible_personas(situation, personas)
            if p.get("id") != DEFAULT_PERSONA["id"]
        ]) if _composition_weight(situation, "persona") > 0 else 0
        twist_count = len([
            t for t in compatible_twists(situation, twists)
            if t.get("id") != DEFAULT_TWIST["id"]
        ]) if _composition_weight(situation, "twist") > 0 else 0
        goal_count = len([
            g for g in compatible_goals(situation, goals)
            if g.get("id") != DEFAULT_GOAL["id"]
        ]) if _composition_weight(situation, "goal") > 0 else 0
        overlay_count = 1 + persona_count + twist_count
        scene_variants += (
            _count(compatible_roles(situation, roles))
            * _count(compatible_user_states(situation, user_states))
            * (1 + goal_count)
            * overlay_count
        )
    accent_count = max(1, int(accent_count or 1))
    style_count = max(1, int(style_count or 1))
    return {
        "scenario_frames": len([s for s in situations if s.get("scenario_type") != "rapid_fire"]),
        "scene_variants": scene_variants,
        "listening_variants": scene_variants * accent_count * style_count,
    }


def survival_variant_key(case: dict[str, Any], include_listening: bool = False) -> str:
    """Stable key for counting unique Survival combinations already practised."""
    parts = [
        case.get("id", ""),
        case.get("ai_role_id") or case.get("role_id") or "",
        case.get("ai_persona_id") or case.get("persona_id") or "",
        case.get("user_state_id") or case.get("user_variant_id") or "",
        case.get("interaction_goal_id") or "",
        case.get("twist_id") or "",
    ]
    if include_listening:
        parts.extend([case.get("listening_accent", ""), case.get("speech_style", "")])
    return "|".join(str(p) for p in parts)


def choose_novel_situation(
    situations: list[dict[str, Any]],
    practice_counts: dict[str, int] | None = None,
    exclude_ids: set[str] | None = None,
    preferred_tags: set[str] | None = None,
    rng=random,
) -> dict[str, Any]:
    """Choose a least-practised scenario frame, breaking ties randomly.

    A large bank is not useful if unconstrained randomness keeps resurfacing the
    same few frames.  This keeps selection unpredictable while giving unseen
    situations priority.  ``exclude_ids`` is best-effort: if it would empty the
    pool (for example a one-item category), the original pool is used.
    """
    pool = [
        item for item in situations
        if item.get("scenario_type") != "rapid_fire"
    ]
    if not pool:
        return {}

    excluded = set(exclude_ids or ())
    without_recent = [item for item in pool if item.get("id") not in excluded]
    if without_recent:
        pool = without_recent

    counts = practice_counts or {}
    lowest_count = min(counts.get(str(item.get("id", "")), 0) for item in pool)
    least_practised = [
        item for item in pool
        if counts.get(str(item.get("id", "")), 0) == lowest_count
    ]
    wanted = {str(tag) for tag in (preferred_tags or set())}
    if wanted:
        focused = [item for item in least_practised if _setting_tags(item) & wanted]
        if focused:
            least_practised = focused
    return copy.deepcopy(rng.choice(least_practised))


def compose_survival_situation(
    situation: dict[str, Any],
    personas: list[dict[str, Any]] | None = None,
    roles: list[dict[str, Any]] | None = None,
    goals: list[dict[str, Any]] | None = None,
    twists: list[dict[str, Any]] | None = None,
    user_states: list[dict[str, Any]] | None = None,
    rng=random,
) -> dict[str, Any]:
    """Build a concrete Survival English scenario for one session.

    The returned dict is safe to pass to ``build_survival_prompt`` and to store
    as ``raw_case_json``. It preserves legacy keys while adding the exact
    persona/user-variant choices used this time.
    """
    if situation.get("scenario_type") == "rapid_fire":
        return copy.deepcopy(situation)

    composed = copy.deepcopy(situation)
    role = _choice(compatible_roles(situation, roles), rng) or DEFAULT_ROLE
    goal = _choose_goal(situation, compatible_goals(situation, goals), rng)
    variant = _choose_user_state(
        situation, compatible_user_states(situation, user_states), rng,
    )
    persona, twist, challenge_axis = _choose_single_overlay(
        situation,
        compatible_personas(situation, personas),
        compatible_twists(situation, twists),
        rng,
    )

    # Backward-compatible scenario role. Older data used ``persona`` for the
    # whole counterpart; new data uses it as the role, then overlays a personality.
    scenario_role = (
        situation.get("counterpart_role")
        or situation.get("persona")
        or "a person in this real-life scene"
    )
    role_variant = _role_variant_map(situation).get(str(role.get("id") or ""), {})
    counterpart_role = (
        role_variant.get("counterpart_role")
        or _render_counterpart_role(role, scenario_role)
    )
    if role.get("id") != DEFAULT_ROLE["id"]:
        composed["opener"] = role_variant["opener"]
        if role_variant.get("followups"):
            composed["followups"] = list(role_variant["followups"])
        if role_variant.get("public_brief"):
            composed["public_brief"] = role_variant["public_brief"]

    composed["counterpart_role"] = counterpart_role
    composed["scenario_counterpart_role"] = scenario_role
    composed["public_brief"] = role_variant.get("public_brief") or public_brief_for(situation)
    composed["surprise_reveal"] = (
        role_variant.get("surprise_reveal") or surprise_reveal_for(situation)
    )
    composed.setdefault("hidden_scene", "")
    composed.setdefault("ai_private", situation.get("spice", ""))
    composed["composition_schema_version"] = 4
    composed["composition_challenge_axis"] = challenge_axis
    # Stable ordering is part of the persisted realization/hash contract.
    composed["setting_tags"] = sorted(_setting_tags(situation))

    composed["role_id"] = role.get("id", DEFAULT_ROLE["id"])
    composed["role_label"] = role.get("label", DEFAULT_ROLE["label"])
    composed["role_behavior"] = role.get("role_behavior", "")

    composed["persona_id"] = persona.get("id", DEFAULT_PERSONA["id"])
    composed["persona_label"] = persona.get("label", DEFAULT_PERSONA["label"])
    composed["persona_profile"] = persona.get("persona_profile", "")
    composed["persona_speaking_style"] = persona.get("speaking_style", "")
    composed["persona_behavior"] = persona.get("behavior", "")

    composed["user_state_id"] = variant.get("id", DEFAULT_USER_VARIANT["id"])
    composed["user_state_label"] = variant.get("label", composed["user_state_id"])
    # Keep legacy name for older analysis/session code.
    composed["user_variant_id"] = composed["user_state_id"]
    composed["public_user_context"] = variant.get("public_user_context", "")
    composed["user_variant_private"] = variant.get("ai_private", "")

    composed["interaction_goal_id"] = goal.get("id", DEFAULT_GOAL["id"])
    composed["interaction_goal_label"] = goal.get("label", DEFAULT_GOAL["label"])
    composed["interaction_goal_instruction"] = goal.get("instruction", "")
    goal_followups = goal.get("followups") or []
    if goal_followups:
        composed["followups"] = list(composed.get("followups") or []) + list(goal_followups)

    composed["twist_id"] = twist.get("id", DEFAULT_TWIST["id"])
    composed["twist_label"] = twist.get("label", DEFAULT_TWIST["label"])
    composed["twist_instruction"] = twist.get("instruction", "")
    tags = set(composed.get("setting_tags") or [])
    receptive_axes = {
        "numbers", "directions", "announcement", "phone_call", "schedule",
        "time", "price", "money", "ordering", "travel", "unexpected",
        "names", "misunderstanding", "policy", "options",
    }
    composed["receptive_skill_tags"] = sorted(tags & receptive_axes)
    composed["productive_skill_tags"] = sorted({
        str(composed.get("interaction_goal_id") or "conversation"),
        *(str(tag) for tag in tags if tag in {
            "boundary", "negotiation", "social", "preference", "peer",
            "invitation", "group", "service", "shared_space",
        }),
    })
    invariant_errors = validate_survival_realization(situation, composed)
    if invariant_errors:
        raise ValueError(
            f"Invalid Survival realization for {situation.get('id', '?')}: "
            + "; ".join(invariant_errors)
        )
    return composed


def validate_survival_realization(
    situation: dict[str, Any],
    composed: dict[str, Any],
) -> list[str]:
    """Return structural/semantic invariant violations for one realization."""
    errors: list[str] = []
    if not str(composed.get("opener") or "").strip():
        errors.append("missing opener")
    if not str(composed.get("counterpart_role") or "").strip():
        errors.append("missing counterpart role")
    if not str(composed.get("public_brief") or "").strip():
        errors.append("missing public brief")

    role_id = str(composed.get("role_id") or DEFAULT_ROLE["id"])
    if role_id != DEFAULT_ROLE["id"]:
        role_variant = _role_variant_map(situation).get(role_id)
        if not role_variant or not role_variant.get("opener"):
            errors.append("alternate role has no role-specific opener")
        elif composed.get("opener") != role_variant.get("opener"):
            errors.append("alternate role inherited the wrong opener")

    persona_id = str(composed.get("persona_id") or DEFAULT_PERSONA["id"])
    twist_id = str(composed.get("twist_id") or DEFAULT_TWIST["id"])
    if persona_id != DEFAULT_PERSONA["id"] and twist_id != DEFAULT_TWIST["id"]:
        errors.append("persona and twist challenge axes were stacked")

    tags = _setting_tags(situation)
    goal_required = GOAL_REQUIRED_ANY_TAGS.get(
        str(composed.get("interaction_goal_id") or ""), set(),
    )
    if goal_required and not (tags & goal_required):
        errors.append("interaction goal is incompatible with frame tags")
    twist_required = TWIST_REQUIRED_ANY_TAGS.get(twist_id, set())
    if twist_required and not (tags & twist_required):
        errors.append("twist is incompatible with frame tags")

    local_states = {
        str(item.get("id"))
        for item in (situation.get("user_variants") or [])
        if item.get("id")
    }
    if local_states and str(composed.get("user_state_id") or "") not in local_states:
        errors.append("user state is not defined for this frame")
    return errors


def compose_novel_survival_situation(
    situation: dict[str, Any],
    personas: list[dict[str, Any]] | None = None,
    roles: list[dict[str, Any]] | None = None,
    goals: list[dict[str, Any]] | None = None,
    twists: list[dict[str, Any]] | None = None,
    user_states: list[dict[str, Any]] | None = None,
    seen_variant_keys: set[str] | None = None,
    attempts: int = 32,
    rng=random,
) -> dict[str, Any]:
    """Compose an unseen variant when possible, with a bounded fallback.

    The combinatorial bank is intentionally huge, so a few cheap samples are
    enough to avoid accidental repeats in normal use.  The bounded loop keeps
    this safe even for a tiny custom bank whose every combination was seen.
    """
    if situation.get("scenario_type") == "rapid_fire":
        return copy.deepcopy(situation)

    seen = set(seen_variant_keys or ())
    fallback: dict[str, Any] = {}
    for _ in range(max(1, int(attempts or 1))):
        candidate = compose_survival_situation(
            situation,
            personas=personas,
            roles=roles,
            goals=goals,
            twists=twists,
            user_states=user_states,
            rng=rng,
        )
        fallback = candidate
        if survival_variant_key(candidate) not in seen:
            return candidate
    return fallback
