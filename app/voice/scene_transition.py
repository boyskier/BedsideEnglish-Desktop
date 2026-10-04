"""Scene-transition protocol for "Survival English — Advanced Beta" — ledger LOG-13.

Port of Android's ``voice/SceneTransition.kt``.

The model proposes a scene change (walk somewhere, skip time, a new person joins,
or the learner runs an errand alone) through a Gemini Live **function call**; the
app turns that call into an on-screen chip, and the learner's tap becomes the
function *response*. Nothing here is wired into an ordinary Survival session: the
tool declaration is only emitted for a client that opted in, so removing the beta
path removes the feature.

Everything in this module is plain Python — no tkinter, no sockets — so the wire
shapes and the app-side rate limiting are covered by ordinary unit tests and by
the golden vectors exported from Kotlin.
"""
from __future__ import annotations

import json
import re
import threading
from dataclasses import dataclass
from enum import Enum
from typing import Any, Iterable, Mapping, Sequence

TOOL_NAME = "propose_scene_transition"

#: Gemini Live's asynchronous function-call mode. With the default (blocking)
#: behaviour the model stops speaking the instant it makes a call and stays mute
#: until the response arrives — which, in this feature, is however long the
#: learner leaves the chip on screen. The beta prompt tells the model to propose a
#: change "silently and keep talking as if nothing happened"; under blocking calls
#: that instruction is physically impossible to obey.
BEHAVIOR_NON_BLOCKING = "NON_BLOCKING"

#: ``scheduling`` value telling the model to absorb a response without reacting aloud.
SCHEDULING_SILENT = "SILENT"

#: Marker prefix for stage directions, both on the wire and in the saved transcript.
STAGE_PREFIX = "[SCENE CHANGE]"

#: Transcript role for the stage-direction lines a transition writes into the
#: session record. Deliberately a third role rather than a fake patient/doctor
#: turn: it must never be scored as something the learner or their partner said,
#: and it must never be counted as a spoken turn for cost or coverage purposes.
#: :mod:`app.analysis.session_mapper` re-exports this — it declared the constant
#: itself while this module was still ledger LOG-13 ``TODO``.
NARRATOR_ROLE = "narrator"

#: Longest an individual old turn may be once it has been folded into a digest.
DIGEST_TURN_CHARS = 110


def _is_not_blank(value: str) -> bool:
    """Kotlin's ``String.isNotBlank``."""
    return bool(value) and not value.isspace()


def _should_start_live_microphone(is_mock: bool, api_key: str) -> bool:
    """Mirror of ``VoiceSessionSafety.shouldStartLiveMicrophone``.

    Two lines of a module that is otherwise ledger LOG-29, brought over here the
    same way ``MicLevel``'s one function came over with LOG-30: the caller below
    is the only thing on the desktop that needs it, and leaving it out would mean
    shipping :func:`supports_scene_transitions` with its gate stubbed. The voice
    layer as a whole is still LOG-29.
    """
    return not is_mock and _is_not_blank(api_key)


def supports_scene_transitions(provider: str, is_mock: bool, api_key: str) -> bool:
    """Whether a session on this backend can actually carry the protocol.

    The beta prompt's rules block instructs the model to call
    ``propose_scene_transition``, so it may only be injected where that function
    is genuinely declared to the provider. Gemini Live declares it and the offline
    mock implements the proposal loop in process; OpenAI Realtime does neither,
    and a model told to call a tool it does not have will announce the suggestion
    out loud instead — the one behaviour this feature must never produce.

    Takes the inputs that decide which client actually gets built: with no API key,
    or in mock mode, the session runs on the mock whatever the provider says.
    """
    if not _should_start_live_microphone(is_mock, api_key):
        return True
    return provider.strip().lower() != "openai"


class SceneTransitionType(Enum):
    """The five kinds of scene change the protocol can carry."""

    #: Same person, new place — a stage direction, no reconnect.
    MOVE = "move"
    #: Same person, later moment — a stage direction, no reconnect.
    TIME_SKIP = "time_skip"
    #: A different person takes over — a reconnect with a new voice.
    NEW_CHARACTER = "new_character"
    #: The learner goes somewhere alone and comes back to report (the relay task).
    SOLO_ERRAND = "solo_errand"
    #: Back to the person the learner was talking to before a character switch.
    RETURN_TO_PREVIOUS = "return_to_previous"

    @property
    def wire(self) -> str:
        return self.value

    @property
    def requires_reconnect(self) -> bool:
        """True when applying this transition needs a fresh provider session."""
        return self in (SceneTransitionType.NEW_CHARACTER, SceneTransitionType.RETURN_TO_PREVIOUS)

    @classmethod
    def from_wire(cls, value: str | None) -> "SceneTransitionType | None":
        if value is None:
            return None
        target = value.strip().lower()
        for entry in cls:
            if entry.value == target:
                return entry
        return None


class SceneTransitionOutcome(Enum):
    """How a proposal ended, and therefore what the model is told.

    The three non-accepting outcomes were once a single ``declined``, which
    conflated things the model should treat very differently: a learner who tapped
    "Not now" has rejected that idea, while one who never looked at the chip has
    not rejected anything, and a proposal the app's own rate limit bounced was
    never even offered. The beta prompt tells the model to be reluctant after a
    refusal, so collapsing all three taught it to give up after a proposal nobody
    ever saw.
    """

    ACCEPTED = "accepted"
    #: The learner explicitly said no. The one outcome that should make the model back off.
    DECLINED_BY_USER = "declined_by_user"
    #: Nobody answered: the chip timed out, a newer one replaced it, or the session is ending.
    EXPIRED_UNANSWERED = "expired_unanswered"
    #: The gate bounced it before it ever reached the screen: too soon, not too many.
    RATE_LIMITED = "rate_limited"
    #: The session budget is spent — no proposal will be shown again this conversation.
    #: Split out of :attr:`RATE_LIMITED` because the two ask for opposite things.
    #: A rate limit is "not yet", and a model told that reasonably tries again
    #: later; a spent budget is "not ever again", and the same model kept calling a
    #: function that could no longer succeed — burning tokens on calls the app
    #: silently swallowed, while the learner saw nothing at all.
    BUDGET_EXHAUSTED = "budget_exhausted"
    #: The proposal contradicted the scene the session is actually in. See
    #: :func:`rejection_reason_for`; the specific reason travels with the response.
    NOT_APPLICABLE = "not_applicable"

    @property
    def wire(self) -> str:
        return self.value

    @property
    def is_accepted(self) -> bool:
        return self is SceneTransitionOutcome.ACCEPTED

    @property
    def note(self) -> str:
        """What the model should actually *do* about this outcome, sent alongside the wire word.

        The system prompt already explains what the outcome words mean, but a
        prompt written at setup competes with everything said since, while this
        arrives attached to the call it answers.
        """
        return _OUTCOME_NOTES[self]

    @property
    def scheduling(self) -> str:
        """How the model should react to this response frame on a non-blocking tool.

        Every outcome is SILENT, and deliberately so: the function response is
        bookkeeping between the app and the model, never something the character
        should remark on. The field exists per-outcome rather than as one constant
        because it is the natural place to tune if that ever stops being true.
        """
        return SCHEDULING_SILENT


_OUTCOME_NOTES: dict[SceneTransitionOutcome, str] = {
    SceneTransitionOutcome.ACCEPTED: (
        "The user accepted. A [SCENE CHANGE] stage direction follows immediately — treat it as "
        "real and continue in the new scene. Never mention this exchange."
    ),
    SceneTransitionOutcome.DECLINED_BY_USER: (
        "The user turned this idea down. Let it go, stay where you are, and be very reluctant "
        "to suggest another change."
    ),
    SceneTransitionOutcome.EXPIRED_UNANSWERED: (
        "Nobody refused this — the user never answered it. Carry on exactly as you are; a "
        "genuinely better moment later is still fair game."
    ),
    SceneTransitionOutcome.RATE_LIMITED: (
        "The app blocked this before the user saw it: it came too soon — either too early in "
        "the conversation or too close to the last suggestion. Nobody refused anything, "
        "and later suggestions are still welcome. Do not propose another change of your "
        "own for at least two minutes. If the user asks for one themselves, call this "
        "again straight away with requested_by_user=true."
    ),
    SceneTransitionOutcome.BUDGET_EXHAUSTED: (
        "This conversation has used up all the scene changes you may suggest on your own. "
        "Nobody refused anything, but no further idea of yours can reach the user in this "
        "conversation: stop proposing changes and stay in the scene you are in. The one "
        "exception is a change the user asks for themselves — that is still allowed, and "
        "still reaches them, so keep calling this with requested_by_user=true when they do."
    ),
    SceneTransitionOutcome.NOT_APPLICABLE: (
        "This does not fit the scene as it stands, so the user never saw it."
    ),
}


@dataclass(frozen=True)
class SceneTransitionProposal:
    """One pending transition the model asked for.

    ``id`` is the provider's function-call id and is what the accept/decline
    response must echo back; ``name`` is the declared function name, kept so the
    response frame can mirror it verbatim rather than assuming the constant.
    """

    id: str
    type: SceneTransitionType
    title: str
    description: str = ""
    new_character_role: str = ""
    place: str = ""
    #: The model's claim that the learner themselves just asked for this change,
    #: in English, in the conversation — "can we go inside?", "let's come back
    #: tomorrow". This is the beta's most valuable path: the utterance that earns
    #: the scene change *is* the practice, so a change the learner talked their way
    #: into must not be rationed the way one the model thought of is.
    #:
    #: A flag the model sets is a claim, not a fact, and it unlocks a limit — so
    #: nothing should act on it alone. The caller corroborates it against a final
    #: learner turn it saw for itself before passing it to the gate.
    requested_by_user: bool = False
    name: str = TOOL_NAME


def tools_declaration(non_blocking: bool = True) -> list[dict[str, Any]]:
    """The ``tools`` value for a Gemini Live setup message.

    Emitted **only** for a session that opted in — an ordinary Survival session's
    setup message is byte-for-byte what it always was.

    ``non_blocking`` is a parameter rather than a constant because the declaration
    and the responses have to agree for a whole session: a ``scheduling`` value
    only means anything on a call that was declared asynchronous, so whoever
    builds the setup message owns the decision and :func:`build_tool_response` is
    told what was chosen.
    """
    declaration: dict[str, Any] = {"name": TOOL_NAME}
    if non_blocking:
        declaration["behavior"] = BEHAVIOR_NON_BLOCKING
    declaration["description"] = (
        "Propose a change of scene when the conversation has reached a point where "
        "moving somewhere, skipping ahead in time, bringing in a different person, "
        "or sending the other person off on a short errand would happen naturally "
        "in real life. The user sees the proposal as a tappable card and decides. "
        "Never mention the proposal out loud. Carry on with the conversation "
        "immediately after calling this — the user's answer arrives later, or "
        "not at all, and nothing about the scene changes until it does."
    )
    declaration["parameters"] = {
        "type": "OBJECT",
        "properties": {
            "type": {
                "type": "STRING",
                "enum": [entry.wire for entry in SceneTransitionType],
                "description": "Which kind of scene change this is.",
            },
            "title": {
                "type": "STRING",
                "description": (
                    'A short English phrase shown on the card, e.g. '
                    '"Walk to the information desk?".'
                ),
            },
            "description": {
                "type": "STRING",
                "description": (
                    "One or two sentences describing the scene after the "
                    "change, written for the actors in it."
                ),
            },
            "new_character_role": {
                "type": "STRING",
                "description": (
                    'For type=new_character only: who the new person is, '
                    'e.g. "front desk staff".'
                ),
            },
            "place": {
                "type": "STRING",
                "description": (
                    'For type=move or type=solo_errand: where the scene '
                    'moves to, e.g. "the pharmacy counter".'
                ),
            },
            "requested_by_user": {
                "type": "BOOLEAN",
                "description": (
                    'True only when the user themselves just asked for '
                    'this change in the conversation, e.g. "can we '
                    'go inside?" or "let\'s come back tomorrow". '
                    "Their own requests are not rationed. Never set "
                    "it for an idea of your own."
                ),
            },
        },
        "required": ["type", "title", "description"],
    }
    return [{"functionDeclarations": [declaration]}]


def parse_tool_call(message: Mapping[str, Any]) -> list[SceneTransitionProposal]:
    """Parse a ``toolCall`` server message into proposals.

    Unknown function names and unknown transition types are dropped rather than
    guessed at — an unparseable call is answered with a decline by the caller,
    which keeps the model unblocked.
    """
    tool_call = _opt_mapping(message, "toolCall")
    if tool_call is None:
        return []
    calls = _opt_sequence(tool_call, "functionCalls")
    if calls is None:
        return []
    parsed: list[SceneTransitionProposal] = []
    for call in calls:
        if not isinstance(call, Mapping):
            continue
        name = _opt_str(call, "name").strip()
        if name != TOOL_NAME:
            continue
        call_id = _opt_str(call, "id").strip()
        if not call_id:
            continue
        args = _opt_mapping(call, "args") or {}
        transition_type = SceneTransitionType.from_wire(_opt_str(args, "type"))
        if transition_type is None:
            continue
        title = _opt_str(args, "title").strip()
        parsed.append(
            SceneTransitionProposal(
                id=call_id,
                type=transition_type,
                title=title or _default_title_for(transition_type),
                description=_opt_str(args, "description").strip(),
                new_character_role=_opt_str(args, "new_character_role").strip(),
                place=_opt_str(args, "place").strip(),
                requested_by_user=_opt_bool(args, "requested_by_user", False),
                name=name,
            )
        )
    return parsed


def parse_tool_call_cancellation(message: Mapping[str, Any]) -> list[str]:
    """Ids the provider withdrew before the learner answered."""
    cancellation = _opt_mapping(message, "toolCallCancellation")
    if cancellation is None:
        return []
    ids = _opt_sequence(cancellation, "ids")
    if ids is None:
        return []
    out = []
    for item in ids:
        text = _coerce_str(item).strip()
        if text:
            out.append(text)
    return out


def build_tool_response(
    id: str,
    name: str,
    outcome: SceneTransitionOutcome,
    non_blocking: bool,
    note: str | None = None,
) -> str:
    """The ``toolResponse`` frame answering one proposal.

    ``non_blocking`` must match what :func:`tools_declaration` declared for this
    session: ``scheduling`` is only meaningful on an asynchronous call, so it is
    omitted entirely when the tool was declared in the ordinary blocking mode.

    ``note`` is the plain-English instruction riding along with the outcome word.
    Callers override it only where the default cannot be specific enough — a
    ``NOT_APPLICABLE`` response carries the actual reason from
    :func:`rejection_reason_for`, which is what tells the model how to propose it
    correctly next time. Passing an explicitly blank note omits the field.
    """
    resolved_note = outcome.note if note is None else note
    response: dict[str, Any] = {"result": outcome.wire}
    trimmed = resolved_note.strip()
    if trimmed:
        response["note"] = trimmed
    if non_blocking:
        response["scheduling"] = outcome.scheduling
    frame = {
        "toolResponse": {
            "functionResponses": [
                {
                    "id": id,
                    "name": name if _is_not_blank(name) else TOOL_NAME,
                    "response": response,
                }
            ]
        }
    }
    return json.dumps(frame, ensure_ascii=False, separators=(",", ":"))


def rejection_reason_for(
    proposal: SceneTransitionProposal,
    is_with_stand_in_character: bool,
) -> str | None:
    """Why this proposal cannot be applied to the scene the session is in, or ``None``.

    Gemini Live fixes the tool declaration for the whole session, so all five
    types stay on offer however the scene moves — the app cannot narrow the menu
    the way it narrows the prompt. That makes two proposals reachable that
    describe something untrue:

    - a return trip when the learner never left. That type is the one the gate
      neither charges to the budget nor holds to the full cooldown, so an
      unguarded one is also the one a model could repeat every few seconds.
      Accepting it would reconnect as the character the learner is already with:
      a silent, pointless teardown of a working session.
    - a character switch that never says who to. ``new_character_role`` is not
      ``required`` in the declaration, because making it required for every type
      would force the model to invent one for a plain move; the cost is that a
      blank one reaches the switch, which builds a stand-in prompt around an
      unnamed person.

    Both are stated back to the model rather than silently swallowed, because both
    are things it can fix on the next attempt.
    """
    if proposal.type is SceneTransitionType.RETURN_TO_PREVIOUS and not is_with_stand_in_character:
        return (
            "There is nobody to go back to — the user is still with the person this scene started "
            "with and has not been handed to anyone else. Only propose return_to_previous once "
            "the user is talking to a different person."
        )
    if proposal.type is SceneTransitionType.NEW_CHARACTER and not _is_not_blank(
        proposal.new_character_role
    ):
        return (
            "A new_character transition needs new_character_role — who the new person is, for "
            'example "front desk staff". Propose it again with that field filled in.'
        )
    return None


def stage_direction_for(proposal: SceneTransitionProposal) -> str:
    """The text injected into the live conversation once a transition is accepted.

    Written as a stage direction to the actor, not as something the learner said.
    The solo-errand wording deliberately does NOT include the facts the learner was
    handed: the whole point of the relay task is that the counterpart was not there
    and has to be told.
    """
    scene = proposal.description.strip() or proposal.title.strip()
    scene_sentence = "" if not scene else f"{scene} "
    if proposal.type is SceneTransitionType.MOVE:
        return (
            f"{STAGE_PREFIX} {scene_sentence}You are both there now. "
            "Continue the conversation naturally in the new scene."
        )
    if proposal.type is SceneTransitionType.TIME_SKIP:
        return (
            f"{STAGE_PREFIX} {scene_sentence}Time has passed since your last exchange. "
            "Continue the conversation naturally in the new moment, as if that time really went by."
        )
    if proposal.type is SceneTransitionType.SOLO_ERRAND:
        place = proposal.place.strip() or "the place you suggested"
        # Kotlin trims only the *last* literal of the concatenation, so the scene
        # sentence loses its trailing space and an absent one loses the space
        # before it — while the two earlier literals keep theirs. Reproduced
        # exactly rather than trimming the whole string, which would differ.
        return (
            f"{STAGE_PREFIX} The user went to {place} alone and has just returned. "
            "They will now report what happened. You were not there — ask natural follow-up "
            + f"questions and react to their report. {scene_sentence}".strip()
        )
    if proposal.type is SceneTransitionType.NEW_CHARACTER:
        return (
            f"{STAGE_PREFIX} {scene_sentence}Continue the conversation naturally in the new scene."
        )
    return f"{STAGE_PREFIX} {scene_sentence}Continue the conversation naturally from here."


def transcript_line_for(
    proposal: SceneTransitionProposal,
    relay_facts: Sequence[str] = (),
) -> str:
    """The line written into the saved transcript so the record shows where the scene changed.

    ``relay_facts`` is appended for a solo errand so the grader can compare what
    the learner was told with what they actually reported back.
    """
    label = _TRANSCRIPT_LABELS[proposal.type]
    detail = proposal.description.strip() or proposal.title.strip()
    role = proposal.new_character_role.strip()
    parts = [f"{STAGE_PREFIX} {label}"]
    if role:
        parts.append(f"({role})")
    if detail:
        parts.append(f"— {detail}")
    head = " ".join(parts)
    if not relay_facts:
        return head
    return head + "\nThe learner was told: " + " | ".join(relay_facts)


_TRANSCRIPT_LABELS: dict[SceneTransitionType, str] = {
    SceneTransitionType.MOVE: "Moved",
    SceneTransitionType.TIME_SKIP: "Time skip",
    SceneTransitionType.NEW_CHARACTER: "New person",
    SceneTransitionType.SOLO_ERRAND: "Solo errand",
    SceneTransitionType.RETURN_TO_PREVIOUS: "Back to the previous person",
}


def scene_recap_for(proposals: Iterable[SceneTransitionProposal]) -> str:
    """A recap of the scene changes that are still true, for a reconnect that did not resume.

    The system prompt describes where the scene *started*, and the replayed turns
    rarely state outright that it moved, so without this the model quietly puts
    everyone back in the original setting.

    Only ``MOVE`` and ``TIME_SKIP`` belong here: they change where and when the
    scene is and stay true for the rest of it. A solo errand is deliberately
    excluded — "they have just returned and will report" describes a moment that
    has already passed, and replaying it would have the model ask for the same
    report a second time. The two reconnecting types need nothing either: a
    character switch rebuilds the system prompt itself.
    """
    scenes = []
    for proposal in proposals:
        if proposal.type not in (SceneTransitionType.MOVE, SceneTransitionType.TIME_SKIP):
            continue
        scene = proposal.description.strip() or proposal.title.strip()
        if scene:
            scenes.append(scene)
    if not scenes:
        return ""
    return (
        f"{STAGE_PREFIX} Where the scene stands now, after everything above: "
        + " ".join(scenes)
        + " Carry on from that point — do not restart the scene, re-introduce yourself, "
        "or go back to where the conversation began."
    )


def compress_seed_turns(
    turns: Sequence[tuple[str, str]],
    verbatim_turns: int,
    max_digest_chars: int,
    model_speaker_label: str,
) -> list[tuple[str, str]]:
    """Shrink a history replay to a verbatim tail plus one narrator digest of everything older.

    Replayed context is not paid for once. Gemini Live re-bills the whole
    conversation prefix on every subsequent turn, so each turn seeded into a fresh
    session is charged again for the rest of that session — which makes the seed
    the most expensive text the app sends, and makes the oldest turns the worst
    value in it. Folding them into one short digest keeps what a character needs
    to not sound lost while cutting what it is charged to carry.

    Deliberately deterministic string work, not an LLM summary: this runs on the
    scene-switch path, where a network round trip would sit between the learner's
    tap and the new person speaking.

    ``model_speaker_label`` names whoever produced the non-user turns, because that
    differs by caller: a reconnect replays the *current* character's own history
    back to it ("You"), while a character switch replays it to someone who was
    never there and must not read it as their own memory. Narrator lines keep their
    own wording — they are already stage directions.
    """
    turn_list = list(turns)
    if verbatim_turns < 0 or len(turn_list) <= verbatim_turns:
        return turn_list
    tail = turn_list[len(turn_list) - verbatim_turns:] if verbatim_turns else []
    head = turn_list[: len(turn_list) - len(tail)]
    entries: list[str] = []
    for role, text in head:
        condensed = _condense(text, DIGEST_TURN_CHARS)
        if not condensed:
            continue
        if role == NARRATOR_ROLE:
            entries.append(condensed)
        elif role in ("user", "doctor"):
            entries.append(f"The user: {condensed}")
        else:
            entries.append(f"{model_speaker_label}: {condensed}")
    total = sum(len(entry) + 1 for entry in entries)
    while entries and total > max_digest_chars:
        total -= len(entries.pop(0)) + 1
    if not entries:
        return tail
    digest = (
        f"{STAGE_PREFIX} What was already said before this point, in brief: " + " ".join(entries)
    )
    return [(NARRATOR_ROLE, digest)] + tail


#: Java's ``\s`` is ASCII-only while Python's is Unicode-aware, so the class is
#: spelled out. Written as ``" ".join(text.split())`` the desktop would also
#: collapse a non-breaking space that Kotlin leaves in the middle of a turn.
_WHITESPACE_RUN = re.compile(r"[ \t\n\x0b\f\r]+")


def _condense(text: str, max_chars: int) -> str:
    collapsed = _WHITESPACE_RUN.sub(" ", text).strip()
    if len(collapsed) <= max_chars:
        return collapsed
    cut = collapsed[:max_chars]
    last_space = cut.rfind(" ")
    kept = cut[:last_space] if last_space > max_chars // 2 else cut
    return kept.rstrip() + "…"


def _default_title_for(transition_type: SceneTransitionType) -> str:
    return _DEFAULT_TITLES[transition_type]


_DEFAULT_TITLES: dict[SceneTransitionType, str] = {
    SceneTransitionType.MOVE: "Move somewhere else?",
    SceneTransitionType.TIME_SKIP: "Skip ahead in time?",
    SceneTransitionType.NEW_CHARACTER: "Talk to someone else?",
    SceneTransitionType.SOLO_ERRAND: "Go and come back?",
    SceneTransitionType.RETURN_TO_PREVIOUS: "Go back to the previous person?",
}


class SceneTransitionAdmission(Enum):
    """What :meth:`SceneTransitionGate.admit` decided, and therefore what the model is told."""

    #: Show the chip. Recorded as shown, and charged to the budget where the type is charged.
    ADMITTED = "admitted"
    #: Too soon: the opening lead-in has not elapsed, or the previous proposal is
    #: still inside its cooldown. Later ones can still land.
    TOO_SOON = "too_soon"
    #: The session budget is spent; nothing else will be admitted.
    BUDGET_SPENT = "budget_spent"

    @property
    def is_admitted(self) -> bool:
        return self is SceneTransitionAdmission.ADMITTED

    @property
    def refusal_outcome(self) -> SceneTransitionOutcome:
        """How a refusal is answered back to the model. Never read for :attr:`ADMITTED`."""
        if self is SceneTransitionAdmission.BUDGET_SPENT:
            return SceneTransitionOutcome.BUDGET_EXHAUSTED
        return SceneTransitionOutcome.RATE_LIMITED


#: Scene changes one conversation may offer. Was 2, which turned out to be the
#: whole reason the feature felt broken rather than limited: two answered
#: proposals — accepted or turned down, both charge a slot — switched it off for
#: the rest of the session, and every later call the model made was swallowed.
MAX_PROPOSALS_PER_SESSION = 5

COOLDOWN_MILLIS = 60_000

#: How long a conversation runs before the first scene change may be offered.
#: Without it the first proposal was the only one nothing throttled, so it landed
#: whenever the model first thought of one — often before the scene had established
#: itself at all. Forty seconds is roughly where a Survival opening has got past
#: hello and into whatever the learner actually came for.
LEAD_IN_MILLIS = 40_000

#: Cooldown for the return trip only — long enough to bound a runaway model, no longer.
RETURN_COOLDOWN_MILLIS = 15_000

#: Cooldown for a change the learner asked for themselves. Shorter than
#: :data:`COOLDOWN_MILLIS` because that gap exists to stop the model interrupting,
#: and a learner asking is not an interruption. It is not zero because
#: ``requested_by_user`` is the model's word for what the learner said, and this is
#: the only limit still standing behind it.
REQUESTED_COOLDOWN_MILLIS = 15_000

#: How long a chip stays on screen before it auto-declines itself.
PROPOSAL_TIMEOUT_MILLIS = 30_000

#: The same timeout for a session whose tool came up **blocking** — one that lost
#: the non-blocking declaration because the server refused it. On such a session
#: the model is genuinely mute from the instant it proposes until the response
#: lands, so the ordinary timeout is not a chip sitting quietly on screen: it is up
#: to thirty seconds of dead air. Eight seconds is about as long as a
#: conversational pause can be explained away as thinking.
PROPOSAL_TIMEOUT_BLOCKING_MILLIS = 8_000

#: How long the learner gets to read a solo errand's facts before the scene resumes
#: without them. Longer than :data:`PROPOSAL_TIMEOUT_MILLIS` because this is reading
#: time for two or three concrete details, not a yes/no decision — but still
#: bounded, since the accepted function call stays unanswered until it elapses.
RELAY_READING_TIMEOUT_MILLIS = 45_000


class SceneTransitionGate:
    """App-side backstop for the three limits the beta prompt also asks the model to respect.

    An opening stretch with no scene changes at all, a gap between them, and a
    ceiling per conversation. A prompt is a request, not a guarantee — a model that
    proposes a transition every other turn would wreck the session and cost real
    tokens, so the same caps are enforced here and anything over the limit is
    auto-declined without ever reaching the screen.

    Refusals are not interchangeable: :class:`SceneTransitionAdmission` says which
    limit was hit, because "not yet" and "not again this conversation" are different
    instructions to the model.

    A return-trip proposal is treated as the closing half of a character switch the
    learner already accepted rather than a new detour: it never counts against the
    budget, and it waits only :data:`RETURN_COOLDOWN_MILLIS`. That shorter wait is
    load-bearing, not a nicety — the app offers no manual way back, so a return
    proposal blocked here can strand the learner with the new character for the rest
    of the session.
    """

    def __init__(
        self,
        max_proposals: int = MAX_PROPOSALS_PER_SESSION,
        cooldown_millis: int = COOLDOWN_MILLIS,
        return_cooldown_millis: int | None = None,
        lead_in_millis: int = LEAD_IN_MILLIS,
        requested_cooldown_millis: int | None = None,
    ) -> None:
        self._max_proposals = max_proposals
        self._cooldown_millis = cooldown_millis
        # Never longer than the session's own cooldown, so a deliberately loose
        # gate (the offline demo's) stays loose in both directions. Resolved here
        # rather than in the signature because both defaults read the *given*
        # cooldown, which a Python default cannot.
        self._return_cooldown_millis = (
            min(cooldown_millis, RETURN_COOLDOWN_MILLIS)
            if return_cooldown_millis is None
            else return_cooldown_millis
        )
        self._lead_in_millis = lead_in_millis
        self._requested_cooldown_millis = (
            min(cooldown_millis, REQUESTED_COOLDOWN_MILLIS)
            if requested_cooldown_millis is None
            else requested_cooldown_millis
        )
        self._lock = threading.RLock()
        self._counted = 0
        self._last_admitted_at_millis: int | None = None
        self._started_at_millis: int | None = None

    def mark_session_start(self, now_millis: int) -> None:
        """Start the session's opening stretch. Idempotent: the first call wins.

        A reconnect part-way through a conversation therefore cannot hand the model
        a fresh quiet period. Deliberately not the gate's construction time —
        nothing between building the voice manager and the provider actually being
        ready is conversation the learner took part in, and the point of the lead-in
        is to measure how long they have been *talking*.

        A gate nobody starts has no lead-in at all, which is what keeps every
        existing caller behaving exactly as it did.
        """
        with self._lock:
            if self._started_at_millis is None:
                self._started_at_millis = now_millis

    def admit(
        self,
        type: SceneTransitionType,
        now_millis: int,
        requested_by_user: bool = False,
    ) -> SceneTransitionAdmission:
        """Whether this proposal may be shown, and if not, why. Records it when it admits.

        ``now_millis`` must come from a monotonic clock, never wall time, which an
        NTP correction mid-session can move backwards or forwards.

        The lead-in is checked for everything except the return trip. Nothing
        rate-limits the *first* proposal of a session otherwise, so a model that
        found an excuse thirty seconds in got it waved straight through — which is
        exactly how the feature came across as hair-trigger at the start and inert
        later. A return trip is exempt because it closes out a character switch that
        already waited out the lead-in itself.
        """
        with self._lock:
            is_return = type is SceneTransitionType.RETURN_TO_PREVIOUS
            # Neither limit describes a change the learner asked for. The budget
            # rations how often the model may interrupt with an idea of its own, and
            # the lead-in buys time for a scene to exist before it can be changed —
            # but a learner who has just said "can we go inside?" has established
            # that scene by talking about it, and being told nothing happens is the
            # feature failing at exactly the moment it worked. Callers must
            # corroborate the claim first.
            exempt = is_return or requested_by_user
            if not exempt and self._counted >= self._max_proposals:
                return SceneTransitionAdmission.BUDGET_SPENT
            if not exempt and self._started_at_millis is not None:
                if now_millis - self._started_at_millis < self._lead_in_millis:
                    return SceneTransitionAdmission.TOO_SOON
            # A cooldown still applies to every kind, including the exempt ones:
            # back-to-back scene changes are incoherent however they were arrived
            # at, and it is the only thing bounding a model that sets the flag on
            # its own ideas.
            if is_return:
                applicable_cooldown = self._return_cooldown_millis
            elif requested_by_user:
                applicable_cooldown = self._requested_cooldown_millis
            else:
                applicable_cooldown = self._cooldown_millis
            if self._last_admitted_at_millis is not None:
                if now_millis - self._last_admitted_at_millis < applicable_cooldown:
                    return SceneTransitionAdmission.TOO_SOON
            if not exempt:
                self._counted += 1
            self._last_admitted_at_millis = now_millis
            return SceneTransitionAdmission.ADMITTED

    def refund_unanswered(
        self,
        type: SceneTransitionType,
        requested_by_user: bool = False,
    ) -> None:
        """Give back the budget slot :meth:`admit` charged for a proposal nobody answered.

        The budget is for *detours the learner actually took*, but it was being spent
        at the moment a chip appeared. Two proposals the learner did not happen to
        look at therefore switched the feature off for the rest of the session, which
        is precisely backwards: someone who ignored both got fewer chances, not more.

        The cooldown is deliberately not rewound with it. A chip that came and went
        still interrupted the learner once, and rewinding it would let the model
        re-propose the instant the first one expired.
        """
        with self._lock:
            # Mirrors what admit() charged: neither exempt kind ever spent a slot, so
            # refunding one would hand the session a slot it never had.
            if type is SceneTransitionType.RETURN_TO_PREVIOUS or requested_by_user:
                return
            if self._counted > 0:
                self._counted -= 1


def _opt_mapping(obj: Any, key: str) -> Mapping[str, Any] | None:
    """``org.json``'s ``optJSONObject``: ``None`` unless the value really is an object."""
    if not isinstance(obj, Mapping):
        return None
    value = obj.get(key)
    return value if isinstance(value, Mapping) else None


def _opt_sequence(obj: Any, key: str) -> list[Any] | None:
    """``org.json``'s ``optJSONArray``: ``None`` unless the value really is an array."""
    if not isinstance(obj, Mapping):
        return None
    value = obj.get(key)
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        return list(value)
    return None


def _opt_str(obj: Any, key: str) -> str:
    """``org.json``'s ``optString``: absent or null is ``""``, anything else stringifies."""
    if not isinstance(obj, Mapping):
        return ""
    return _coerce_str(obj.get(key))


def _opt_bool(obj: Any, key: str, default: bool) -> bool:
    """``org.json``'s ``optBoolean``: booleans, plus the exact words "true"/"false".

    Untrimmed and case-insensitive, matching ``JSONObject.toBoolean`` — a model
    that sends the string ``"true"`` for a BOOLEAN parameter is understood, and
    anything else falls back to the default rather than being read as truthy.
    """
    if not isinstance(obj, Mapping):
        return default
    value = obj.get(key)
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        if value.lower() == "true":
            return True
        if value.lower() == "false":
            return False
    return default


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
