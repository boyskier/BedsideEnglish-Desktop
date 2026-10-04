"""LOG-04 turn wiring — the orchestration the pronunciation vectors cannot reach.

`tests/golden/vectors/pronunciation_lab_*.golden.json` pin the engine: prompts,
parsing, the blind gate, the Azure grounding rules. None of them can say
anything about *which turns reach the engine at all*, because that is decided by
a session, a spool directory, and two credentials.

That gap is exactly where this item was unfinished — LOG-30 ported the spool and
nothing produced into it — so these are the tests that hold the wiring shut.
"""
from __future__ import annotations

import pytest

from app.analysis import pronunciation_session as ps
from app.analysis.pronunciation_lab import (
    BlindIntelligibilityObservation,
    PronunciationAnalysisResult,
    PronunciationCorrection,
)


def transcript(*roles_and_texts: tuple[str, str]) -> list[dict]:
    return [{"role": role, "text": text} for role, text in roles_and_texts]


def fake_io(existing: set[str], size: int = 8_000):
    return {
        "exists": lambda path: path in existing,
        "size_of": lambda path: size,
        "read_bytes": lambda path: b"\x00" * size,
    }


# ── build_sources: which turns are allowed to reach the engine ───────────────
def test_build_sources_pairs_file_with_its_learner_turn():
    turns = transcript(("patient", "What brings you in?"), ("user", "Chest pain"))
    sources = ps.build_sources({1: "t1.wav"}, turns, **fake_io({"t1.wav"}))
    assert [s.turn_index for s in sources] == [1]
    assert sources[0].transcript_text == "Chest pain"
    assert sources[0].byte_size == 8_000


def test_build_sources_drops_a_file_whose_turn_is_not_the_learner():
    """A patient turn has no *intended* text from the learner to compare against.

    Sending it would ask the engine whether the AI's own synthesized voice was
    pronounced clearly, and every finding from that is noise charged to the
    learner.
    """
    turns = transcript(("patient", "Take a deep breath"))
    assert ps.build_sources({0: "t0.wav"}, turns, **fake_io({"t0.wav"})) == []


def test_build_sources_drops_a_file_with_no_transcript_text():
    turns = transcript(("user", "   "))
    assert ps.build_sources({0: "t0.wav"}, turns, **fake_io({"t0.wav"})) == []


def test_build_sources_drops_a_file_that_is_gone():
    """The spool is swept after every analysis; a retry re-enters with dead paths.

    Dropping them here is what makes that retry fall back to the whole-session
    buffer instead of raising inside the worker thread.
    """
    turns = transcript(("user", "Chest pain"))
    assert ps.build_sources({0: "t0.wav"}, turns, **fake_io(set())) == []


def test_build_sources_drops_an_index_past_the_transcript():
    turns = transcript(("user", "Chest pain"))
    assert ps.build_sources({7: "t7.wav"}, turns, **fake_io({"t7.wav"})) == []
    assert ps.build_sources({-1: "tneg.wav"}, turns, **fake_io({"tneg.wav"})) == []


def test_build_sources_is_ordered_by_turn_index():
    turns = transcript(("user", "one"), ("patient", "ok"), ("user", "two"),
                       ("patient", "ok"), ("user", "three"))
    files = {4: "d.wav", 0: "a.wav", 2: "c.wav"}
    sources = ps.build_sources(files, turns, **fake_io(set(files.values())))
    assert [s.turn_index for s in sources] == [0, 2, 4]


def test_build_sources_binds_each_lambda_to_its_own_path():
    """The late-binding closure bug this loop is one line away from.

    Without the default-argument capture every source would load the *last*
    file, so every finding in the session would be grounded in the same audio.
    """
    turns = transcript(("user", "one"), ("patient", "ok"), ("user", "two"))
    read = {"a.wav": b"A" * 8_000, "c.wav": b"C" * 8_000}
    sources = ps.build_sources(
        {0: "a.wav", 2: "c.wav"}, turns,
        exists=lambda p: True, size_of=lambda p: 8_000,
        read_bytes=lambda p: read[p],
    )
    assert [s.load_audio()[:1] for s in sources] == [b"A", b"C"]


# ── quality_note: what the learner is told about turns that never ran ────────
def test_quality_note_is_empty_without_warnings():
    assert ps.quality_note({}) == ""


def test_quality_note_counts_every_turn_but_names_two_reasons():
    note = ps.quality_note({1: "Too quiet.", 2: "Clipped.", 3: "Too short.", 4: "Noisy."})
    assert "4 learner turn(s)" in note
    assert "Too quiet." in note and "Clipped." in note
    assert "Too short." not in note and "Noisy." not in note


def test_quality_note_deduplicates_reasons_before_taking_two():
    """Four turns rejected for one reason should not print that reason twice."""
    note = ps.quality_note({1: "Too quiet.", 2: "Too quiet.", 3: "Clipped."})
    assert note.count("Too quiet.") == 1
    assert "Clipped." in note


def test_quality_note_survives_blank_reasons():
    note = ps.quality_note({1: "", 2: "   "})
    assert "2 learner turn(s)" in note
    assert note.endswith("check.")


# ── run_pronunciation_analysis: route choice and the shared budget ───────────
class Recorder:
    def __init__(self, result: PronunciationAnalysisResult | Exception):
        self.result = result
        self.calls: list[dict] = []

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def observation(turn_index: int = 0) -> BlindIntelligibilityObservation:
    return BlindIntelligibilityObservation(
        turn_index=turn_index, expected_transcript="chest pain",
        heard_transcript="chest pain", uncertain_words=[], comprehensibility=90,
        confidence=0.9, critical_items_clear=True, word_match_rate=1.0,
        critical_differences=[], outcome="comfortable",
    )


def one_source():
    turns = transcript(("user", "Chest pain"))
    return ps.build_sources({0: "t0.wav"}, turns, **fake_io({"t0.wav"}))


@pytest.fixture
def routes(monkeypatch):
    def install(azure, gemini):
        azure_recorder = Recorder(azure)
        gemini_recorder = Recorder(gemini)
        monkeypatch.setattr(
            ps, "analyze_pronunciation_segments_with_azure_detailed", azure_recorder)
        monkeypatch.setattr(
            ps, "analyze_pronunciation_segments_detailed", gemini_recorder)
        return azure_recorder, gemini_recorder
    return install


def test_no_sources_calls_nothing(routes):
    azure, gemini = routes(PronunciationAnalysisResult(), PronunciationAnalysisResult())
    assert ps.run_pronunciation_analysis([], azure_key="k", azure_region="r",
                                         gemini_key="g").corrections == []
    assert azure.calls == [] and gemini.calls == []


def test_azure_wins_when_it_produced_observations(routes):
    azure, gemini = routes(
        PronunciationAnalysisResult(blind_observations=[observation()]),
        PronunciationAnalysisResult(),
    )
    result = ps.run_pronunciation_analysis(
        one_source(), azure_key="k", azure_region="r", gemini_key="g")
    assert len(azure.calls) == 1 and gemini.calls == []
    assert len(result.blind_observations) == 1


def test_azure_with_no_observations_falls_through_to_gemini(routes):
    """A recognizer that heard nothing has not established the learner was clear.

    Keeping that empty result would silently report "no pronunciation findings",
    which reads to a learner as a pass.
    """
    azure, gemini = routes(
        PronunciationAnalysisResult(),
        PronunciationAnalysisResult(blind_observations=[observation()]),
    )
    result = ps.run_pronunciation_analysis(
        one_source(), azure_key="k", azure_region="r", gemini_key="g")
    assert len(azure.calls) == 1 and len(gemini.calls) == 1
    assert len(result.blind_observations) == 1


def test_azure_failure_falls_through_to_gemini(routes):
    azure, gemini = routes(
        RuntimeError("azure down"),
        PronunciationAnalysisResult(blind_observations=[observation()]),
    )
    result = ps.run_pronunciation_analysis(
        one_source(), azure_key="k", azure_region="r", gemini_key="g")
    assert len(gemini.calls) == 1
    assert len(result.blind_observations) == 1


def test_blank_azure_credentials_skip_the_azure_route(routes):
    azure, gemini = routes(PronunciationAnalysisResult(), PronunciationAnalysisResult())
    ps.run_pronunciation_analysis(one_source(), azure_key="  ", azure_region="r",
                                  gemini_key="g")
    assert azure.calls == [] and len(gemini.calls) == 1


def test_no_gemini_key_and_no_azure_returns_empty(routes):
    azure, gemini = routes(PronunciationAnalysisResult(), PronunciationAnalysisResult())
    result = ps.run_pronunciation_analysis(one_source(), gemini_key="")
    assert azure.calls == [] and gemini.calls == []
    assert result.corrections == [] and result.blind_observations == []


def test_both_routes_share_one_budget(routes):
    """The point of the shared budget: a slow Azure attempt shortens Gemini's.

    Passing a fresh budget to the fallback would let one supplementary signal
    hold the feedback window for two full provider chains back to back.
    """
    azure, gemini = routes(PronunciationAnalysisResult(), PronunciationAnalysisResult())
    ps.run_pronunciation_analysis(one_source(), azure_key="k", azure_region="r",
                                  gemini_key="g")
    assert azure.calls[0]["_budget"] is gemini.calls[0]["_budget"]


def test_budget_starts_at_the_android_constant(routes):
    azure, gemini = routes(PronunciationAnalysisResult(), PronunciationAnalysisResult())
    ticks = iter([0.0, 0.0, 0.0])
    ps.run_pronunciation_analysis(one_source(), gemini_key="g",
                                  clock=lambda: next(ticks))
    assert ps.PRONUNCIATION_ANALYSIS_BUDGET_MS == 45_000
    assert gemini.calls[0]["_budget"].remaining_ms() == pytest.approx(45_000)


# ── the merge back into the evaluation ──────────────────────────────────────
def correction(pattern: str = "vowel_length") -> PronunciationCorrection:
    return PronunciationCorrection(
        original="beat", corrected="bit", explanation="shorter vowel",
        turn_index=2, pattern=pattern, confidence=0.8, start_ms=100, end_ms=400,
    )


def test_correction_dicts_carry_the_pattern_in_the_category():
    item = ps.correction_dicts(PronunciationAnalysisResult([correction()]))[0]
    assert item["category"] == "pronunciation:vowel_length"
    assert item["evidence_source"] == "audio"
    assert item["feedback_type"] == "error"
    assert item["decision"] == "pending"
    assert item["pattern_id"]
    assert (item["start_ms"], item["end_ms"], item["turn_index"]) == (100, 400, 2)


def test_correction_dicts_omit_absent_timings():
    bare = PronunciationCorrection(original="a", corrected="b", explanation="c")
    item = ps.correction_dicts(PronunciationAnalysisResult([bare]))[0]
    assert "start_ms" not in item and "end_ms" not in item and "turn_index" not in item


def test_merge_appends_rather_than_replacing_existing_corrections():
    result = {"corrections": [{"original": "x", "corrected": "y"}]}
    ps.merge_into_result(result, PronunciationAnalysisResult([correction()]), {})
    assert len(result["corrections"]) == 2
    assert result["corrections"][0]["original"] == "x"


def test_merge_lets_measured_acoustics_win_over_inferred_metrics():
    """Both sides describe intelligibility; only one of them heard the audio."""
    result = {"intelligibility": {"acoustic_grade": "inferred from text", "jargon": 3}}
    analysis = PronunciationAnalysisResult(blind_observations=[observation()])
    ps.merge_into_result(result, analysis, {})
    assert result["intelligibility"]["jargon"] == 3
    assert result["intelligibility"]["acoustic_grade"].startswith("Comfortably understood")
    assert result["intelligibility"]["acoustic_measured"] is True


def test_merge_appends_the_quality_note_to_an_existing_summary():
    result = {"summary_feedback": "Good history."}
    ps.merge_into_result(result, None, {1: "Too quiet."})
    assert result["summary_feedback"].startswith("Good history.")
    assert "1 learner turn(s)" in result["summary_feedback"]


def test_merge_writes_the_note_even_when_the_pass_never_ran():
    """Every turn rejected by the gate is the case that most needs the note.

    There is no analysis to merge, so without this the learner sees an empty
    pronunciation section and no reason for it.
    """
    result = {}
    ps.merge_into_result(result, None, {1: "Too quiet.", 2: "Too quiet."})
    assert "2 learner turn(s)" in result["summary_feedback"]
    assert "corrections" not in result


def test_merge_is_a_no_op_without_findings_or_warnings():
    result = {"summary_feedback": "Good history."}
    ps.merge_into_result(result, PronunciationAnalysisResult(), {})
    assert result == {"summary_feedback": "Good history."}


# ── the producer: the half that was missing until now ───────────────────────
class FakeSession:
    """Just enough of `SessionBase` for the two spool methods to run.

    Constructing the real class needs a Tk root, a case, and a voice backend.
    The methods under test read four attributes and call one module, so binding
    them to a stub keeps the wiring testable without a display.
    """

    def __init__(self, session_id=7, enabled=True):
        self._session_id = session_id
        self._pron_capture_enabled = enabled
        self._pron_turn_files = {}
        self._pron_quality_warnings = {}

    spool = None  # bound below


def bind(method_name):
    from app.ui.session_base import SessionBase
    return getattr(SessionBase, method_name)


def install_spool(monkeypatch, result, cleaned=None):
    from app.voice import pronunciation_audio_store

    def fake_spool(session_id, transcript_index, raw_pcm):
        return result

    monkeypatch.setattr(pronunciation_audio_store, "spool_turn", fake_spool)
    if cleaned is not None:
        monkeypatch.setattr(
            pronunciation_audio_store, "cleanup_session", lambda sid: cleaned.append(sid))


def test_accepted_turn_is_recorded_as_a_file(monkeypatch):
    install_spool(monkeypatch, {"file": "/spool/turn_002.wav", "quality": {"accepted": True}})
    session = FakeSession()
    bind("_spool_pronunciation_turn")(session, 2, b"\x01\x02")
    assert session._pron_turn_files == {2: "/spool/turn_002.wav"}
    assert session._pron_quality_warnings == {}


def test_rejected_turn_is_recorded_as_a_reason(monkeypatch):
    """The gate's verdict is kept even though nothing was written.

    This is the difference between "we did not look at that turn" and "we looked
    and found nothing", and only the first one is honest here.
    """
    install_spool(monkeypatch, {"file": None,
                                "quality": {"accepted": False, "reason": "Too quiet."}})
    session = FakeSession()
    bind("_spool_pronunciation_turn")(session, 3, b"\x01\x02")
    assert session._pron_turn_files == {}
    assert session._pron_quality_warnings == {3: "Too quiet."}


def test_nothing_is_spooled_when_the_preference_is_off(monkeypatch):
    calls = []
    from app.voice import pronunciation_audio_store
    monkeypatch.setattr(pronunciation_audio_store, "spool_turn",
                        lambda *a: calls.append(a) or {"file": None, "quality": {}})
    session = FakeSession(enabled=False)
    bind("_spool_pronunciation_turn")(session, 0, b"\x01\x02")
    assert calls == []


def test_nothing_is_spooled_without_a_session_row(monkeypatch):
    """A spool directory is named after a session id; there is no id yet."""
    calls = []
    from app.voice import pronunciation_audio_store
    monkeypatch.setattr(pronunciation_audio_store, "spool_turn",
                        lambda *a: calls.append(a) or {"file": None, "quality": {}})
    session = FakeSession(session_id=None)
    bind("_spool_pronunciation_turn")(session, 0, b"\x01\x02")
    assert calls == []


def test_a_failing_spool_does_not_break_the_turn(monkeypatch):
    """The transcript handler runs on the Tk thread and must not raise.

    A disk error here would otherwise take down the turn that produced it — the
    learner would lose a transcript line over a working copy nobody will keep.
    """
    from app.voice import pronunciation_audio_store

    def boom(*args):
        raise OSError("disk full")

    monkeypatch.setattr(pronunciation_audio_store, "spool_turn", boom)
    session = FakeSession()
    bind("_spool_pronunciation_turn")(session, 1, b"\x01\x02")
    assert session._pron_turn_files == {} and session._pron_quality_warnings == {}


def test_reset_sweeps_the_spool_for_the_session_it_is_given(monkeypatch):
    cleaned = []
    install_spool(monkeypatch, {"file": None, "quality": {}}, cleaned)
    session = FakeSession(session_id=None)
    session._pron_turn_files = {1: "a.wav"}
    session._pron_quality_warnings = {2: "Too quiet."}
    bind("_reset_pronunciation_capture")(session, 42)
    assert cleaned == [42]
    assert session._pron_turn_files == {} and session._pron_quality_warnings == {}


def test_reset_falls_back_to_the_live_session_id(monkeypatch):
    cleaned = []
    install_spool(monkeypatch, {"file": None, "quality": {}}, cleaned)
    session = FakeSession(session_id=9)
    bind("_reset_pronunciation_capture")(session)
    assert cleaned == [9]
