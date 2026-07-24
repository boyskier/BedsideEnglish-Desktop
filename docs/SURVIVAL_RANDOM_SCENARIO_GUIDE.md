# Survival Random Scenario Generation Guide

This guide is for future agents or maintainers expanding the Survival English
random mode. The goal is not just "more scenarios"; the goal is composable
real-life variety:

`scenario frame x role archetype x persona overlay x user-state x interaction goal x twist x accent/delivery`

The user should only see what they could realistically know in the moment.
Everything else should emerge through conversation.

## Files

- `data/survival_situations.json`
  Scenario frames. These define where the learner is, what collision starts the
  interaction, what the AI opens with, and what information is public vs private.

- `data/survival_personas.json`
  Persona overlays. These describe speaking style, behavior, and personality.
  They do not replace the scenario role. The code combines the scenario's
  `counterpart_role` with one compatible persona overlay each session.

- `data/survival_roles.json`
  Reusable counterpart-role archetypes. Most preserve `{scenario_role}` so
  existing scenarios keep their concrete role, while new scenarios can opt into
  reusable staff / visitor / bystander / authority roles.

- `data/survival_interaction_goals.json`
  Reusable conversation goals such as confirming information, polite refusal,
  read-back of numbers, directions, small talk, or negotiation.

- `data/survival_twists.json`
  Reusable low-stakes real-life complications. Include `no_extra_twist` in
  candidate lists so scenes do not always become weird.

- `data/survival_user_states.json`
  Reusable user positions: open-ended, directly affected, nearby bystander,
  new here, customer decision, hospital insider, etc.

- `app/analysis/survival_composer.py`
  Chooses compatible role, persona, user-state, interaction goal, and twist,
  then returns one concrete per-session dict.

- `app/analysis/prompt_builder.py`
  Turns the composed dict into the live AI system prompt.

## Scenario Schema

Every `situations[]` entry should have:

```json
{
  "id": "airport_delay_announcement",
  "category": "Travel & Transit",
  "title": "Delay announcement confusion",
  "setting": "At an airport gate, an announcement was hard to hear.",
  "public_brief": "At an airport gate, an announcement was hard to hear and the person beside you turns to you.",
  "surprise_reveal": "Airport gate: the person beside you is trying to confirm a hard-to-hear announcement.",
  "counterpart_role": "a fellow passenger at the gate",
  "setting_tags": ["travel", "announcement", "numbers"],
  "role_candidate_ids": ["scenario_default_role", "fellow_passenger", "gate_or_station_staff"],
  "interaction_goal_ids": ["confirm_information", "readback_numbers_or_codes", "joint_problem_solving"],
  "twist_candidate_ids": ["no_extra_twist", "misheard_detail", "numbers_too_fast"],
  "user_state_ids": ["open", "also_affected", "not_directly_affected"],
  "opener": "Wait, did they say our flight is delayed, or did they move the gate?",
  "followups": [
    "checking the departure board",
    "whether the user is on the same flight",
    "reading back the gate number",
    "asking staff instead of guessing"
  ],
  "hidden_scene": "The announcement involved a delay and a possible gate change, but the user may or may not know that yet.",
  "ai_private": "You may have misheard the gate number. Do not reveal the correct answer unless the user checks, asks, or reads it back.",
  "user_variants": [
    {
      "id": "open",
      "public_user_context": "",
      "ai_private": "Let the user's first answer establish whether they are on the same flight."
    },
    {
      "id": "also_affected",
      "public_user_context": "You may be affected by the same travel problem.",
      "ai_private": "Push toward joint problem-solving and confirmation."
    }
  ]
}
```

Keep legacy `setting` and `persona` fields if editing older entries; the code
still supports them. New entries should prefer:

- `counterpart_role` for the concrete scene role;
- `role_candidate_ids` for allowed reusable role archetypes;
- `interaction_goal_ids` for what the conversation trains;
- `twist_candidate_ids` for reusable complications;
- `user_state_ids` for the learner's possible stake or knowledge.

## Disclosure Rules

- `public_brief`: shown before the session in normal mode. Use only what the
  learner would realistically know before anyone talks.

- `surprise_reveal`: shown after the AI's first line in surprise mode. Keep it
  shorter than `public_brief`.

- `public_user_context`: optional. Use only when the learner must know their
  own position for the scene to make sense.

- `hidden_scene`: AI-only facts about what is really going on.

- `ai_private`: AI-only behavioral instructions and twists. Never put text here
  that the user must see before speaking.

Good disclosure:

- Public: "A stranger at the gate asks what the announcement said."
- Private: "They misheard D12 as B12 and are anxious."

Bad disclosure:

- Public: "The stranger is wrong and will lead you to the wrong gate."

## How Specific Should User Context Be?

Use three levels.

1. Open-ended:
   Use when the user's answer can naturally establish the reality.
   Example: subway directions, coffee cup mix-up, party small talk.

2. Light public context:
   Use when the user needs a small orientation.
   Example: "You live in this building", "You are part of this event".

3. Strong user-state variant:
   Use when the conversation changes completely depending on the user's stake.
   Example: same delayed flight vs different flight, your package vs someone
   else's package, roommate conflict where you share responsibility.

Do not over-script the user's backstory. This mode should feel like real life,
not a role-play exam.

## Persona Overlay Rules

Add persona overlays to `data/survival_personas.json` when you want more variety
without writing more scenarios.

Required persona fields:

```json
{
  "id": "confident_mishearer",
  "label": "Confident mishearer",
  "persona_profile": "You misheard something and are weirdly confident about the wrong version.",
  "speaking_style": "Ask confirmation questions that reveal your misunderstanding.",
  "behavior": "Let the user correct you; if they do not, continue briefly down the wrong path.",
  "compatible_categories": ["Travel & Transit", "Food & Drink", "Shops & Services"]
}
```

Persona overlays should be behaviorally distinct. Avoid adding ten versions of
"friendly chatty person." Useful axes:

- anxious vs calm
- overconfident vs unsure
- soft-spoken vs fast-talking
- blunt vs overly polite
- local insider vs confused visitor
- number/detail heavy vs vibe-based
- boundary-testing vs boundary-respecting
- socially smooth vs awkward

Do not make personas abusive, cruel, sexually aggressive, discriminatory, or
medically unsafe. Awkward and annoying is fine; hostile is not the goal.

## Role / Goal / Twist Rules

Roles, goals, twists, and user states are reusable banks. A scenario should
normally reference 3-7 candidates from each relevant bank. Do not reference the
entire bank unless every item is genuinely coherent.

### Schema v4 semantic composition

Category compatibility is only a coarse pre-filter. Runtime composition now
adds four stricter guarantees:

- The scenario-defined counterpart role is used by default.
- An alternate role is eligible only when the frame has a matching
  `role_variants.<role_id>.opener`; a fixed opener is never inherited by a
  different occupation or relationship.
- Frame-local `user_variants` take priority over category-wide user states.
- Persona and twist are mutually exclusive challenge axes. The ordinary scene
  is the modal result; a session does not stack both overlays.

Example of an allowed role variation:

```json
"role_variants": {
  "gate_or_station_staff": {
    "counterpart_role": "a station employee checking tickets",
    "opener": "Tickets, please. Which train are you taking?",
    "followups": ["the departure time", "the correct platform"]
  }
}
```

Optional frame-level probabilities live under `composition_weights`:

```json
"composition_weights": {
  "persona": 0.25,
  "twist": 0.15,
  "goal": 0.35,
  "open_user_state": 0.60
}
```

`persona + twist` is capped below 1.0 so a neutral realization always remains
possible. New bank entries that represent a particular backstory or occupation
must declare `compatible_tags`, `requires_any_tags`, or `excludes_any_tags`;
category-only matching is not sufficient.

Good role candidates:

```json
"role_candidate_ids": [
  "scenario_default_role",
  "fellow_passenger",
  "gate_or_station_staff",
  "confused_visitor"
]
```

Bad role candidates:

```json
"role_candidate_ids": ["*"]
```

Good goal candidates:

```json
"interaction_goal_ids": [
  "confirm_information",
  "readback_numbers_or_codes",
  "joint_problem_solving"
]
```

Good twist candidates:

```json
"twist_candidate_ids": [
  "no_extra_twist",
  "misheard_detail",
  "numbers_too_fast",
  "time_pressure"
]
```

Always include `no_extra_twist` unless the scenario is built around a mandatory
twist. Real life is random, but not every moment needs an extra complication.

Use `setting_tags` to help future compatibility filters. Useful tags include:

- `travel`, `announcement`, `numbers`, `directions`, `phone_call`
- `food`, `ordering`, `preference`, `price`, `money`
- `housing`, `shared_space`, `routine`
- `campus`, `peer`, `schedule`
- `hospital`, `workplace`, `nonclinical`
- `social`, `group`, `invitation`
- `unexpected`, `stranger`, `boundary`

## Writing Good Scenario Frames

Prefer "collision" over "plot."

Good:

- "Two people reach for the same coffee cup."
- "A neighbor asks about a package that may be yours."
- "A passenger asks whether the announcement said B12 or D12."

Bad:

- "The user must explain X, then the AI must say Y, then they become friends."

A strong scenario usually has:

- a first line someone would actually say;
- one immediate practical reason to respond;
- enough ambiguity that the user can help, decline, clarify, or joke;
- follow-up directions, not a fixed ending;
- optional private twist.

## Category Names

Use the existing category names unless there is a strong reason to add one:

- `Campus & Lab`
- `Food & Drink`
- `Travel & Transit`
- `Parties & Social`
- `Shops & Services`
- `Housing & Daily Life`
- `Hospital Hallway`
- `Unexpected Moments`

## Expansion Checklist

After editing data, run:

```bash
python -m json.tool data/survival_situations.json
python -m json.tool data/survival_personas.json
python -m json.tool data/survival_roles.json
python -m json.tool data/survival_interaction_goals.json
python -m json.tool data/survival_twists.json
python -m json.tool data/survival_user_states.json
python -m pytest tests/test_survival.py
```

Before finishing, verify:

- situation IDs are unique;
- titles are unique;
- each scenario has `public_brief`, `surprise_reveal`, `counterpart_role`,
  `hidden_scene`, `ai_private`, and non-empty `user_variants`;
- each scenario has `setting_tags`, `role_candidate_ids`,
  `interaction_goal_ids`, `twist_candidate_ids`, and `user_state_ids`;
- every candidate ID resolves to the matching bank;
- persona IDs are unique;
- each persona has a distinct behavior, not just a synonym of friendly;
- public fields do not reveal private twists;
- the first line is natural spoken English.
