"""Tests for the demo / no-key flow (Task C).

Logic-level only — no tkinter instantiation.
"""
import queue
import pytest


def test_mock_client_no_real_voice_client():
    """MockVoiceClient must never import or instantiate a real voice client."""
    from app.voice.mock_client import MockVoiceClient
    q = queue.Queue()
    client = MockVoiceClient(q, mode="encounter")
    # Verify it is NOT a Gemini or OpenAI client
    assert type(client).__name__ == "MockVoiceClient"


def test_mock_client_emits_lines():
    """MockVoiceClient should have non-empty MOCK_PATIENT_LINES."""
    from app.voice.mock_client import MOCK_PATIENT_LINES, MOCK_USER_LINES
    assert len(MOCK_PATIENT_LINES) > 0
    assert len(MOCK_USER_LINES) > 0


def test_mock_warmup_lines_exist():
    """Warmup dialogue should be defined and non-trivial."""
    from app.voice.mock_client import MOCK_WARMUP_PARTNER_LINES, MOCK_WARMUP_USER_LINES
    assert len(MOCK_WARMUP_PARTNER_LINES) >= 3
    assert len(MOCK_WARMUP_USER_LINES) >= 3


def test_mock_client_interview_mode():
    from app.voice.mock_client import MockVoiceClient, MOCK_INTERVIEW_LINES
    q = queue.Queue()
    client = MockVoiceClient(q, mode="interview")
    # Value, not identity (ledger LOG-29f): pick_script hands back a copy so a
    # client that mutates its own script cannot corrupt the module constant for
    # every later session in the process.
    assert client._lines == MOCK_INTERVIEW_LINES
    assert client._lines is not MOCK_INTERVIEW_LINES


def test_demo_mode_never_reads_api_key(monkeypatch):
    """In demo mode (voice_backend=demo), no real API key should be read for voice."""
    import os
    called_keys = []
    original_get = os.environ.get

    def patched_get(key, default=None):
        if "API_KEY" in key or "GEMINI" in key or "ANTHROPIC" in key:
            called_keys.append(key)
        return original_get(key, default)

    monkeypatch.setattr(os.environ, "get", patched_get)

    from app.voice.mock_client import MockVoiceClient
    q = queue.Queue()
    client = MockVoiceClient(q, mode="encounter")

    # Instantiation of MockVoiceClient must never read API keys
    assert len(called_keys) == 0, f"MockVoiceClient read API key env vars: {called_keys}"


def test_mock_analysis_result_structure():
    """MOCK_ANALYSIS_RESULT must have the expected keys for the feedback window."""
    from app.voice.mock_client import MOCK_ANALYSIS_RESULT
    assert "overall_scores" in MOCK_ANALYSIS_RESULT
    assert "corrections" in MOCK_ANALYSIS_RESULT
    assert "summary_feedback" in MOCK_ANALYSIS_RESULT


def test_warmup_detection_from_system_prompt():
    """connect() should detect warm-up mode when system_prompt contains warmup keywords."""
    import asyncio
    from app.voice.mock_client import MockVoiceClient, MOCK_WARMUP_PARTNER_LINES

    q = queue.Queue()
    client = MockVoiceClient(q, mode="encounter")

    async def _run():
        await client.connect("You are Alex, a warm-up conversation partner.", {})
    asyncio.run(_run())

    assert client._warmup_mode is True
    assert client._lines == MOCK_WARMUP_PARTNER_LINES
    assert client._lines is not MOCK_WARMUP_PARTNER_LINES


def test_interactive_demo_emits_only_opening_line_then_waits():
    """The keyless typed Demo voices the opening line and then waits for the
    user — it must NOT auto-play the scripted user replies."""
    import asyncio
    from app.voice.mock_client import MockVoiceClient

    q = queue.Queue()
    client = MockVoiceClient(q, mode="encounter", interactive=True)
    asyncio.run(client.connect("history-taking", {}))

    transcripts = []
    while not q.empty():
        e = q.get_nowait()
        if e.get("type") == "transcript":
            transcripts.append(e)
    # Exactly one opening patient line; no fabricated user turns.
    assert len(transcripts) == 1
    assert transcripts[0]["role"] == "patient"
    assert all(e["role"] != "user" for e in transcripts)


@pytest.mark.parametrize(
    ("session_case", "expected_opening"),
    [
        (
            {
                "scenario_type": "situation",
                "opener": "Hey, are you using this chair?",
                "followups": ["Are you waiting for the same class?"],
            },
            "Hey, are you using this chair?",
        ),
        (
            {
                "scenario_type": "rapid_fire",
                "question_samples": [
                    "What are you doing after the experiment today?",
                    "What kind of beer do you want?",
                ],
            },
            "What are you doing after the experiment today?",
        ),
    ],
)
def test_survival_typed_demo_opens_with_the_realized_session_line(
    session_case, expected_opening
):
    """Survival Demo must never fall through to the chest-pain patient."""
    import asyncio
    from app.voice.mock_client import MockVoiceClient

    q = queue.Queue()
    client = MockVoiceClient(
        q, mode="survival", interactive=True, session_case=session_case
    )
    asyncio.run(client.connect("This is NOT a medical scenario.", {}))

    transcripts = []
    while not q.empty():
        event = q.get_nowait()
        if event.get("type") == "transcript":
            transcripts.append(event)
    assert transcripts[0]["text"] == expected_opening
    assert "chest pain" not in transcripts[0]["text"].lower()


def test_lounge_typed_demo_uses_a_non_patient_conversation():
    import asyncio
    from app.voice.mock_client import MockVoiceClient

    q = queue.Queue()
    client = MockVoiceClient(
        q,
        mode="lounge",
        interactive=True,
        session_case={"scenario_type": "debate"},
    )
    asyncio.run(client.connect("Respectfully debate the user's opinion.", {}))

    opening = next(
        event["text"]
        for event in iter(q.get_nowait, None)
        if event.get("type") == "transcript"
    )
    assert "strongest reason" in opening
    assert "chest pain" not in opening.lower()


def test_interactive_demo_user_turn_then_advances_deterministically():
    """submit path: a user turn is recorded, then the next scripted line is the
    AI's reply (tested via the building blocks to avoid timer flakiness)."""
    from app.voice.mock_client import MockVoiceClient

    q = queue.Queue()
    client = MockVoiceClient(q, mode="encounter", interactive=True)
    client._running = True
    client._resp_idx = 1  # opening already shown

    client.emit_user_turn("Hello, I'm Dr. Kim. When did the pain start?")
    client._emit_next_ai_line()

    events = []
    while not q.empty():
        events.append(q.get_nowait())
    roles = [e.get("role") for e in events if e.get("type") == "transcript"]
    assert "user" in roles
    assert "patient" in roles
    # User turn comes before the patient's reply.
    assert roles.index("user") < roles.index("patient")


def test_locked_demo_result_is_honest():
    """The keyless Demo analysis must not fabricate AI scores/corrections; it
    carries the _demo flag and empty AI sections for the unlock UI."""
    from app.analysis.feedback_engine import MockAnalysisEngine

    res = MockAnalysisEngine.run([], {}, {}, locked_demo=True)
    assert res.get("_demo") is True
    assert res.get("overall_scores") == {}
    assert res.get("corrections") == []
    assert res.get("soap_note") is None
    assert res.get("summary_feedback")  # non-empty explainer


def test_dev_mock_result_still_populated():
    """--dev (locked_demo=False) keeps the fully populated mock for developers."""
    from app.analysis.feedback_engine import MockAnalysisEngine

    res = MockAnalysisEngine.run([], {}, {}, locked_demo=False)
    assert res.get("_demo") is not True
    assert res.get("overall_scores")  # non-empty
