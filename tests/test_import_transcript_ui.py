"""UI-08 completion gate (docs/parity/specs/UI-08.md): the import orchestration
(app.analysis.transcript_import) and the paste-and-analyze tab UI."""
import tkinter as tk

import pytest

from app.analysis import transcript_import
from app.analysis import transcript_import_parser as parser


@pytest.fixture()
def tmp_db(monkeypatch, tmp_path):
    import config as _config
    monkeypatch.setattr(_config, "DB_PATH", str(tmp_path / "import_test.db"))
    from app.db.database import init_db
    init_db()
    from app.db import queries
    queries.set_setting("feedback_backend", "demo")
    queries.set_setting("voice_backend", "demo")


LABELLED_CONVERSATION = (
    "You: I've had this cough for about a week, mostly dry.\n"
    "AI: Any fever, shortness of breath, or chest pain?\n"
    "You: No fever, but I feel short of breath climbing stairs.\n"
    "AI: Understood, let's check your oxygen levels."
)


class TestImportOrchestration:
    def test_full_import_returns_session_id_and_analysis(self, tmp_db):
        result = transcript_import.import_transcript(
            transcript_import.CLINICAL, LABELLED_CONVERSATION)
        assert "session_id" in result
        assert isinstance(result["session_id"], int)
        assert "overall_scores" in result["analysis"]

    def test_session_is_persisted_with_imported_voice_backend(self, tmp_db):
        from app.db import queries

        result = transcript_import.import_transcript(
            transcript_import.CLINICAL, LABELLED_CONVERSATION)
        session = queries.get_session(result["session_id"])
        assert session["voice_backend"] == "imported"
        assert session["mode"] == "encounter"

    def test_transcript_turns_are_persisted(self, tmp_db):
        import json
        from app.db import queries

        result = transcript_import.import_transcript(
            transcript_import.CLINICAL, LABELLED_CONVERSATION)
        session = queries.get_session(result["session_id"])
        turns = json.loads(session["raw_transcript"])
        assert len(turns) == 4
        assert turns[0]["role"] == "user"
        assert "cough" in turns[0]["text"]

    def test_survival_domain_uses_survival_mode_and_eval(self, tmp_db):
        from app.db import queries

        result = transcript_import.import_transcript(
            transcript_import.SURVIVAL, LABELLED_CONVERSATION)
        session = queries.get_session(result["session_id"])
        assert session["mode"] == "survival"
        assert session["eval_template"] == "survival"

    def test_interview_domain_uses_residency_interview_eval(self, tmp_db):
        from app.db import queries

        result = transcript_import.import_transcript(
            transcript_import.INTERVIEW, LABELLED_CONVERSATION)
        session = queries.get_session(result["session_id"])
        assert session["mode"] == "interview"
        assert session["eval_template"] == "residency_interview"

    def test_no_learner_turn_returns_error_without_creating_a_session(self, tmp_db):
        from app.db import queries

        result = transcript_import.import_transcript(
            transcript_import.CLINICAL, "just one lonely paragraph with no structure")
        assert result == {"error": transcript_import.NO_CONVERSATION_ERROR}
        assert queries.list_sessions() == []

    def test_empty_text_returns_error(self, tmp_db):
        result = transcript_import.import_transcript(transcript_import.CLINICAL, "")
        assert "error" in result

    def test_fluency_metrics_have_no_words_per_minute(self, tmp_db):
        # No real speech timing exists for a pasted transcript (§목적) — the
        # key stays present (add_wpm only ever fills it in, never removes it)
        # but unset, rather than guessed from an invented duration.
        result = transcript_import.import_transcript(
            transcript_import.CLINICAL, LABELLED_CONVERSATION)
        fm = result["analysis"].get("fluency_metrics") or {}
        assert fm.get("words_per_minute") is None

    def test_speaker_order_toggle_changes_who_is_scored(self, tmp_db):
        import json
        from app.db import queries

        unlabelled = ("I have had a cough for a week.\n\n"
                     "Have you had any fever recently?\n\n"
                     "No fever, but some shortness of breath.")
        result = transcript_import.import_transcript(
            transcript_import.CLINICAL, unlabelled, speaker_order=parser.OTHER_FIRST)
        session = queries.get_session(result["session_id"])
        turns = json.loads(session["raw_transcript"])
        assert turns[0]["role"] == parser.OTHER_ROLE  # other party spoke first


@pytest.fixture()
def tk_root(tmp_db):
    from app.i18n import reset_for_tests
    reset_for_tests("en")
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"no Tk display: {exc}")
    root.withdraw()
    yield root
    root.destroy()


def _labels(widget):
    found = []
    if isinstance(widget, tk.Label):
        text = widget.cget("text")
        if text:
            found.append(text)
    for child in widget.winfo_children():
        found.extend(_labels(child))
    return found


class TestImportTab:
    def _make_tab(self, tk_root):
        from tkinter import ttk
        from app.ui.import_transcript_screen import ImportTranscriptTab
        nb = ttk.Notebook(tk_root)
        return ImportTranscriptTab(nb, dev_mode=True)

    def test_analyze_button_disabled_when_empty(self, tk_root):
        tab = self._make_tab(tk_root)
        tk_root.update_idletasks()
        assert str(tab._analyze_btn.cget("state")) == "disabled"

    def test_analyze_button_enabled_after_paste(self, tk_root):
        tab = self._make_tab(tk_root)
        tab._paste_text.set_text(LABELLED_CONVERSATION)
        tab._on_text_change()
        tk_root.update_idletasks()
        assert str(tab._analyze_btn.cget("state")) == "normal"

    def test_speaker_panel_hidden_when_text_has_speaker_labels(self, tk_root):
        tab = self._make_tab(tk_root)
        tab._paste_text.set_text(LABELLED_CONVERSATION)
        tab._on_text_change()
        tk_root.update_idletasks()
        assert tab._speaker_panel.winfo_manager() != "pack"

    def test_speaker_panel_shown_with_preview_when_labels_absent(self, tk_root):
        tab = self._make_tab(tk_root)
        unlabelled = ("I have had a cough for a week.\n\n"
                     "Have you had any fever recently?\n\n"
                     "No fever, but some shortness of breath.")
        tab._paste_text.set_text(unlabelled)
        tab._on_text_change()
        tk_root.update_idletasks()
        assert tab._speaker_panel.winfo_manager() == "pack"
        labels = _labels(tab.frame)
        assert any(lbl.startswith("Me: ") for lbl in labels)
        assert any(lbl.startswith("Them: ") for lbl in labels)

    def test_speaker_panel_disappears_again_once_labels_are_added(self, tk_root):
        tab = self._make_tab(tk_root)
        tab._paste_text.set_text("just one paragraph, no structure at all here")
        tab._on_text_change()
        tk_root.update_idletasks()
        assert tab._speaker_panel.winfo_manager() == "pack"

        tab._paste_text.set_text(LABELLED_CONVERSATION)
        tab._on_text_change()
        tk_root.update_idletasks()
        assert tab._speaker_panel.winfo_manager() != "pack"

    def test_domain_change_tints_selected_card(self, tk_root):
        tab = self._make_tab(tk_root)
        tk_root.update_idletasks()
        p_from_theme = __import__("app.ui.theme", fromlist=["PALETTE"]).PALETTE
        selected_card = tab._domain_cards[transcript_import.CLINICAL]
        assert selected_card.cget("bg") == p_from_theme["brand_tint"]
        other_card = tab._domain_cards[transcript_import.SURVIVAL]
        assert other_card.cget("bg") == p_from_theme["bg"]

    @staticmethod
    def _run_worker_threads_synchronously(monkeypatch):
        """`.after(0, ...)` scheduled from a background thread requires a real
        ``mainloop()`` to actually dispatch — this test harness only polls
        ``update()``, which a real app never does (it always runs a genuine
        mainloop). Running the worker inline sidesteps that harness gap
        without weakening what's being verified: the worker body itself,
        including its `.after(0, ...)` hand-back, still runs for real."""
        import app.ui.import_transcript_screen as module

        class _ImmediateThread:
            def __init__(self, target, daemon=None):
                self._target = target

            def start(self):
                self._target()

        monkeypatch.setattr(module.threading, "Thread", _ImmediateThread)

    def test_analyze_opens_feedback_window_on_success(self, tk_root, monkeypatch):
        tab = self._make_tab(tk_root)
        tab._paste_text.set_text(LABELLED_CONVERSATION)
        tab._on_text_change()
        tk_root.update_idletasks()
        self._run_worker_threads_synchronously(monkeypatch)

        opened = {}

        def _fake_open_feedback(self, session_id, analysis):
            opened["session_id"] = session_id
            opened["analysis"] = analysis

        from app.ui.import_transcript_screen import ImportTranscriptTab
        monkeypatch.setattr(ImportTranscriptTab, "_open_feedback", _fake_open_feedback)

        tab._on_analyze()
        tk_root.update()  # dispatches the .after(0, ...) queued above
        assert "session_id" in opened

    def test_analyze_shows_error_and_stays_on_tab_when_no_conversation_found(
        self, tk_root, monkeypatch,
    ):
        tab = self._make_tab(tk_root)
        tab._paste_text.set_text("no structure paragraph")
        tab._on_text_change()
        tk_root.update_idletasks()
        self._run_worker_threads_synchronously(monkeypatch)

        tab._on_analyze()
        tk_root.update()
        assert tab._error_text == transcript_import.NO_CONVERSATION_ERROR
        assert transcript_import.NO_CONVERSATION_ERROR in _labels(tab.frame)
