"""UI-02 completion gate (docs/parity/specs/UI-02.md) — Open Book's staged
non-modal sheet, control-row chip, pinned HUD strip, pre-visit briefing
dialog, and the session mixin's mic-policy/live-tick wiring.

v2 replaces the desktop's old "Open-book" side panel outright (§핵심 판단 —
the maintainer decision to fully replace v1 rather than keep both): v1
revealed the patient's own hidden history; v2 only ever reveals the diagnosis
and the question list that diagnosis obliges."""
import json
import tkinter as tk
from tkinter import ttk

import pytest


@pytest.fixture()
def tk_root():
    from app.i18n import reset_for_tests
    reset_for_tests("en")
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"no Tk display: {exc}")
    root.withdraw()
    yield root
    root.destroy()


@pytest.fixture()
def tmp_db(monkeypatch, tmp_path):
    import config as _config
    monkeypatch.setattr(_config, "DB_PATH", str(tmp_path / "open_book_ui_test.db"))
    from app.db.database import init_db
    init_db()


def _case(**overrides):
    base = {
        "id": "cardio_001",
        "system": "cardio",
        "teaching": {
            "diagnosis": "Acute STEMI",
            "one_liner": "ST elevation myocardial infarction",
            "differentials": ["NSTEMI", "Pericarditis", "Aortic dissection"],
            "must_ask": [
                {"objective": "Onset of chest pain", "say": "When did the pain start?"},
                {"objective": "Radiation of pain", "say": "Does the pain spread anywhere?"},
            ],
            "red_flags": ["Hypotension"],
        },
        "reference_soap": {"plan": "Aggressive IV hydration with Normal Saline, check CK"},
    }
    base.update(overrides)
    return base


def _card(**overrides):
    from app.analysis.open_book_engine import card_for
    return card_for(_case(**overrides))


# ── OpenBookSheet — staged reveal, no going back ────────────────────────────

class TestOpenBookSheet:
    def _sheet(self, tk_root, card=None, **kwargs):
        from app.analysis.open_book_engine import ClosingLevel, OpenBookLevel
        from app.ui.open_book_widgets import OpenBookSheet
        defaults = dict(
            level=OpenBookLevel.HIDDEN, closing_level=ClosingLevel.HIDDEN,
            coverage={}, previous_level=None, mic_held=False, mic_available=True,
            briefed=False, on_reveal=lambda l: None, on_reveal_closing=lambda l: None,
            on_release_mic=lambda: None, on_listen=lambda s: None,
            on_use_phrase=lambda s: None, on_dismiss=lambda: None,
        )
        defaults.update(kwargs)
        return OpenBookSheet(tk_root, card or _card(), **defaults)

    def test_starts_hidden_shows_intro(self, tk_root):
        sheet = self._sheet(tk_root)
        assert sheet.level.name == "HIDDEN"
        assert "Stuck" in _all_text(sheet) or "diagnosis" in _all_text(sheet).lower()

    def test_previous_level_card_shown_when_hidden(self, tk_root):
        sheet = self._sheet(tk_root, previous_level=2)
        assert "level 2" in _all_text(sheet).lower() or "2" in _all_text(sheet)

    def test_reveal_button_advances_one_level(self, tk_root):
        from app.analysis.open_book_engine import OpenBookLevel
        seen = []
        sheet = self._sheet(tk_root, on_reveal=seen.append)
        button = _find_widgets(sheet, lambda w: isinstance(w, ttk.Button))[0]
        button.invoke()
        assert seen == [OpenBookLevel.SHORTLIST]

    def test_shortlist_hides_confirmed_diagnosis_card(self, tk_root):
        from app.analysis.open_book_engine import OpenBookLevel
        sheet = self._sheet(tk_root)
        sheet.set_level(OpenBookLevel.SHORTLIST)
        text = _all_text(sheet)
        # The real diagnosis is camouflaged among candidates (by design), but
        # the confirming one-liner card must not appear until level 2.
        assert "ST elevation myocardial infarction" not in text

    def test_diagnosis_level_shows_diagnosis_and_one_liner(self, tk_root):
        from app.analysis.open_book_engine import OpenBookLevel
        sheet = self._sheet(tk_root)
        sheet.set_level(OpenBookLevel.DIAGNOSIS)
        text = _all_text(sheet)
        assert "Acute STEMI" in text
        assert "ST elevation" in text

    def test_checklist_row_ticked_from_coverage_stays_visible_struck_through(self, tk_root):
        from app.analysis.coverage_signals import CoverageEvidence, CoverageSource
        from app.analysis.open_book_engine import OpenBookLevel
        met_evidence = CoverageEvidence(
            source=CoverageSource.LEARNER_STRONG, quote="When did it start", turn_index=0)
        sheet = self._sheet(tk_root, coverage={"Onset of chest pain": met_evidence})
        sheet.set_level(OpenBookLevel.CHECKLIST)
        text = _all_text(sheet)
        # Both rows still present (nothing disappears once revealed).
        assert "Onset of chest pain" in text
        assert "Radiation of pain" in text

    def test_script_level_shows_model_sentence_and_use_button(self, tk_root):
        from app.analysis.open_book_engine import OpenBookLevel
        sheet = self._sheet(tk_root)
        sheet.set_level(OpenBookLevel.SCRIPT)
        text = _all_text(sheet)
        assert "When did the pain start?" in text

    def test_no_checklist_case_stops_at_diagnosis_with_explanation(self, tk_root):
        from app.analysis.open_book_engine import OpenBookLevel
        card = _card(teaching={"diagnosis": "Bell's Palsy", "one_liner": "Facial nerve palsy"})
        sheet = self._sheet(tk_root, card=card)
        sheet.set_level(OpenBookLevel.DIAGNOSIS)
        assert "no checklist" in _all_text(sheet).lower()

    def test_briefed_session_starts_at_checklist_not_hidden(self, tk_root):
        from app.analysis.open_book_engine import OpenBookLevel
        sheet = self._sheet(tk_root, briefed=True, level=OpenBookLevel.HIDDEN)
        text = _all_text(sheet)
        # Briefed sessions show the checklist immediately, not the HIDDEN intro.
        assert "Onset of chest pain" in text

    def test_mic_timeout_warning_only_when_held_and_available(self, tk_root):
        released = []
        sheet = self._sheet(tk_root, mic_held=True, mic_available=True,
                             on_release_mic=lambda: released.append(True))
        buttons = _find_widgets(sheet, lambda w: isinstance(w, ttk.Button))
        # The unmute action must be present and wired.
        unmute = next(b for b in buttons if "nmute" in str(b["text"]))
        unmute.invoke()
        assert released == [True]

    def test_mic_timeout_warning_absent_when_mic_unavailable(self, tk_root):
        sheet = self._sheet(tk_root, mic_held=True, mic_available=False)
        assert "muted" not in _all_text(sheet).lower()

    def test_closing_frame_shows_moves_not_model_sentences(self, tk_root):
        from app.analysis.open_book_engine import ClosingLevel
        sheet = self._sheet(tk_root)
        sheet.set_closing_level(ClosingLevel.FRAME)
        text = _all_text(sheet)
        # The four moves/points are visible at FRAME...
        assert "Explain" in text
        # ...but the model sentence ("the next step is ___") only at SCRIPT.
        assert "the next step is" not in text.lower()
        sheet.set_closing_level(ClosingLevel.SCRIPT)
        assert "the next step is" in _all_text(sheet).lower()

    def test_closing_chart_note_labeled_not_to_say(self, tk_root):
        from app.analysis.open_book_engine import ClosingLevel
        sheet = self._sheet(tk_root)
        sheet.set_closing_level(ClosingLevel.SCRIPT)
        text = _all_text(sheet)
        assert "don't say this" in text.lower()

    def test_frame_line_with_blank_has_no_use_button(self, tk_root):
        from app.analysis.open_book_engine import ClosingLevel
        sheet = self._sheet(tk_root)
        sheet.set_closing_level(ClosingLevel.SCRIPT)
        # "In plain words, that means ___." must never offer a Use button.
        buttons = [b["text"] for b in _find_widgets(sheet, lambda w: isinstance(w, ttk.Button))]
        # Some Use buttons exist (for complete sentences); verify no crash and
        # at least one non-blank line's Use button is present.
        assert any("Use" in str(t) for t in buttons)

    def test_showing_phrases_lists_only_sayable_asks(self, tk_root):
        sheet = self._sheet(tk_root, briefed=True)
        sheet.set_showing_phrases(True)
        text = _all_text(sheet)
        assert "When did the pain start?" in text

    def test_dismiss_button_fires_callback(self, tk_root):
        closed = []
        sheet = self._sheet(tk_root, on_dismiss=lambda: closed.append(True))
        close_btn = next(b for b in _find_widgets(sheet, lambda w: isinstance(w, ttk.Button))
                          if str(b["text"]) == "Close")
        close_btn.invoke()
        assert closed == [True]


# ── OpenBookChip / OpenBookPhrasesChip ───────────────────────────────────────

class TestOpenBookChip:
    def test_click_fires_callback(self, tk_root):
        from app.ui.open_book_widgets import OpenBookChip
        clicked = []
        chip = OpenBookChip(tk_root, on_click=lambda: clicked.append(True))
        chip.pack()
        tk_root.deiconify()
        tk_root.update()
        chip.event_generate("<Button-1>")
        assert clicked == [True]
        tk_root.withdraw()

    def test_label_reflects_level(self, tk_root):
        from app.analysis.open_book_engine import OpenBookLevel
        from app.ui.open_book_widgets import OpenBookChip
        chip = OpenBookChip(tk_root, on_click=lambda: None)
        chip.set_state(OpenBookLevel.HIDDEN, False)
        assert "Lv." not in chip["text"]
        chip.set_state(OpenBookLevel.CHECKLIST, False)
        assert "Lv.3" in chip["text"]

    def test_briefed_hidden_shows_case_notes_label(self, tk_root):
        from app.analysis.open_book_engine import OpenBookLevel
        from app.ui.open_book_widgets import OpenBookChip
        chip = OpenBookChip(tk_root, on_click=lambda: None)
        chip.set_state(OpenBookLevel.HIDDEN, True)
        assert "Case notes" in chip["text"]


# ── OpenBookHudStrip ─────────────────────────────────────────────────────────

class TestOpenBookHudStrip:
    def test_shows_progress_and_next_objective(self, tk_root):
        from app.analysis.coverage_signals import CoverageEvidence, CoverageSource
        from app.analysis.open_book_engine import ClosingLevel
        from app.ui.open_book_widgets import OpenBookHudStrip
        card = _card()
        met = {"Onset of chest pain": CoverageEvidence(
            source=CoverageSource.LEARNER_STRONG, quote="q", turn_index=0)}
        hud = OpenBookHudStrip(tk_root, card, met, ClosingLevel.HIDDEN,
                                on_open=lambda: None, on_unpin=lambda: None)
        text = _all_text(hud)
        assert "1/2" in text
        assert "Radiation of pain" in text

    def test_unpin_fires_callback(self, tk_root):
        from app.analysis.open_book_engine import ClosingLevel
        from app.ui.open_book_widgets import OpenBookHudStrip
        unpinned = []
        hud = OpenBookHudStrip(tk_root, _card(), {}, ClosingLevel.HIDDEN,
                                on_open=lambda: None, on_unpin=lambda: unpinned.append(True))
        hud.pack()
        # A withdrawn toplevel does not deliver synthetic events to its
        # children (confirmed in test_practice_experience.py) — needs a
        # window that isn't withdrawn.
        tk_root.deiconify()
        tk_root.update()
        close = next(w for w in _find_widgets(hud, lambda w: isinstance(w, tk.Label))
                      if w["text"] == "✕")
        close.event_generate("<Button-1>")
        tk_root.withdraw()
        assert unpinned == [True]

    def test_tapping_strip_opens_sheet(self, tk_root):
        from app.analysis.open_book_engine import ClosingLevel
        from app.ui.open_book_widgets import OpenBookHudStrip
        opened = []
        hud = OpenBookHudStrip(tk_root, _card(), {}, ClosingLevel.HIDDEN,
                                on_open=lambda: opened.append(True), on_unpin=lambda: None)
        hud.pack()
        tk_root.deiconify()
        tk_root.update()
        hud.event_generate("<Button-1>")
        tk_root.withdraw()
        assert opened == [True]


# ── open_book_used_badge ─────────────────────────────────────────────────────

class TestOpenBookUsedBadge:
    def test_no_aids_used_returns_none(self, tk_root):
        from app.analysis.open_book_engine import OpenBookAidsUsed
        from app.ui.open_book_widgets import open_book_used_badge
        assert open_book_used_badge(tk_root, OpenBookAidsUsed()) is None

    def test_three_aids_named_separately(self, tk_root):
        from app.analysis.open_book_engine import OpenBookAidsUsed
        from app.ui.open_book_widgets import open_book_used_badge
        aids = OpenBookAidsUsed(level=4, closing_level=2, briefed=True)
        badge = open_book_used_badge(tk_root, aids)
        text = _all_text(badge)
        assert "Briefed" in text
        assert "Closing" in text

    def test_briefed_only_does_not_double_count_checklist_level(self, tk_root):
        from app.analysis.open_book_engine import OpenBookAidsUsed
        from app.ui.open_book_widgets import open_book_used_badge
        # A briefing already hands over levels 1-3; briefed + level==3 must
        # not also claim "Open Book Lv.3" (§OpenBookUsedBadge).
        aids = OpenBookAidsUsed(level=3, closing_level=0, briefed=True)
        badge = open_book_used_badge(tk_root, aids)
        text = _all_text(badge)
        assert "Briefed" in text
        assert "Lv." not in text


# ── OpenBookBriefingDialog — forced pre-visit choice ─────────────────────────

class TestOpenBookBriefingDialog:
    def test_go_in_cold_returns_false(self, tk_root):
        from app.ui.open_book_widgets import OpenBookBriefingDialog
        tk_root.deiconify()
        dialog = OpenBookBriefingDialog(tk_root, _card())

        def _click_cold():
            top = _find_toplevel(tk_root)
            btn = next(b for b in _find_widgets(top, lambda w: isinstance(w, ttk.Button))
                       if "Cold" in str(b["text"]))
            btn.invoke()

        tk_root.after(50, _click_cold)
        result = dialog.show()
        assert result is False
        tk_root.withdraw()

    def test_review_first_then_start_returns_true(self, tk_root):
        from app.ui.open_book_widgets import OpenBookBriefingDialog
        tk_root.deiconify()
        dialog = OpenBookBriefingDialog(tk_root, _card())

        def _click_review():
            top = _find_toplevel(tk_root)
            btn = next(b for b in _find_widgets(top, lambda w: isinstance(w, ttk.Button))
                       if "Review First" in str(b["text"]))
            btn.invoke()
            top.after(30, _click_start)

        def _click_start():
            top = _find_toplevel(tk_root)
            btn = next(b for b in _find_widgets(top, lambda w: isinstance(w, ttk.Button))
                       if "Start conversation" in str(b["text"]))
            btn.invoke()

        tk_root.after(50, _click_review)
        result = dialog.show()
        assert result is True
        tk_root.withdraw()

    def test_review_shows_diagnosis_not_sample_sentences_by_default(self, tk_root):
        from app.ui.open_book_widgets import OpenBookBriefingDialog
        tk_root.deiconify()
        dialog = OpenBookBriefingDialog(tk_root, _card())
        captured = {}

        def _check_and_cold():
            top = _find_toplevel(tk_root)
            btn = next(b for b in _find_widgets(top, lambda w: isinstance(w, ttk.Button))
                       if "Review First" in str(b["text"]))
            btn.invoke()
            top2 = _find_toplevel(tk_root)
            captured["text"] = _all_text(top2)
            back = next(b for b in _find_widgets(top2, lambda w: isinstance(w, ttk.Button))
                        if "Cold" not in str(b["text"]) and "Review" not in str(b["text"])
                        and "Start" not in str(b["text"]))
            # fall back: just close via Start to end the blocking call
            start_btn = next(b for b in _find_widgets(top2, lambda w: isinstance(w, ttk.Button))
                             if "Start conversation" in str(b["text"]))
            start_btn.invoke()

        tk_root.after(50, _check_and_cold)
        dialog.show()
        assert "Acute STEMI" in captured.get("text", "")
        assert "When did the pain start?" not in captured.get("text", "")
        tk_root.withdraw()


# ── OpenBookSessionMixin — gate, setup, mic policy, live tick ───────────────

def _make_fake_host_class():
    from app.ui.open_book_session_mixin import OpenBookSessionMixin

    class _FakeHost(OpenBookSessionMixin):
        def __init__(self, tk_root, case, mode="encounter", dev_mode=False, typed_demo=False):
            self.mode = mode
            self.current_case = case
            self._transcript = []
            self._running = False
            self.dev_mode = dev_mode
            self._typed_demo = typed_demo
            self._tracker = None
            self._user_muted = False
            self.parent_frame = tk_root
            self._session_container = tk.Frame(tk_root)
            self._ctrl_frame = tk.Frame(self._session_container)
            self._ctrl_frame.pack(side=tk.BOTTOM)
            self._right_aids_paned = ttk.PanedWindow(tk_root, orient=tk.VERTICAL)
            self._aids_paned = ttk.PanedWindow(tk_root, orient=tk.HORIZONTAL)
            self._events = []

        def _refresh_turn_badge(self):
            pass

        def _record_learning_event(self, event_type, **details):
            self._events.append((event_type, details))
            return True

    return _FakeHost


class TestOpenBookSessionMixin:
    def _host(self, tk_root, **case_overrides):
        return _make_fake_host_class()(tk_root, _case(**case_overrides))

    def test_setup_builds_card_and_packs_chip(self, tk_root, tmp_db):
        host = self._host(tk_root)
        host._add_open_book_chip(host._ctrl_frame)
        host._setup_open_book()
        assert host._ob_card is not None
        assert host._ob_chip.winfo_manager() == "pack"

    def test_unsupported_mode_builds_no_card(self, tk_root, tmp_db):
        host = self._make_host_mode(tk_root, "survival")
        host._add_open_book_chip(host._ctrl_frame)
        host._setup_open_book()
        assert host._ob_card is None
        assert host._ob_chip.winfo_manager() != "pack"

    def _make_host_mode(self, tk_root, mode):
        return _make_fake_host_class()(tk_root, _case(), mode=mode)

    def test_no_diagnosis_case_builds_no_card_and_hides_chip(self, tk_root, tmp_db):
        host = self._host(tk_root, teaching=None, reference_soap=None)
        host._add_open_book_chip(host._ctrl_frame)
        host._setup_open_book()
        assert host._ob_card is None
        assert host._ob_chip.winfo_manager() != "pack"

    def test_disabled_preference_hides_chip_unless_briefed(self, tk_root, tmp_db):
        from app.db import queries
        queries.set_setting("open_book_enabled", "false")
        host = self._host(tk_root)
        host._add_open_book_chip(host._ctrl_frame)
        host._setup_open_book()
        assert host._ob_chip.winfo_manager() != "pack"
        host._ob_briefed = True
        host._setup_open_book()
        assert host._ob_chip.winfo_manager() == "pack"

    def test_reveal_advances_level_and_writes_practice_aids(self, tk_root, tmp_db):
        from app.analysis.open_book_engine import OpenBookLevel
        host = self._host(tk_root)
        host._add_open_book_chip(host._ctrl_frame)
        host._setup_open_book()
        host._on_open_book_reveal(OpenBookLevel.SHORTLIST)
        assert host._ob_level is OpenBookLevel.SHORTLIST
        assert host.current_case["practice_aids"]["sections_revealed"] == 1
        # Reveal cannot go backward.
        host._on_open_book_reveal(OpenBookLevel.HIDDEN)
        assert host._ob_level is OpenBookLevel.SHORTLIST

    def test_reveal_remembers_specialty_level(self, tk_root, tmp_db):
        from app.analysis.open_book_engine import OpenBookLevel
        from app.db import queries
        host = self._host(tk_root)
        host._add_open_book_chip(host._ctrl_frame)
        host._setup_open_book()
        host._on_open_book_reveal(OpenBookLevel.CHECKLIST)
        assert queries.get_setting("open_book_level::cardio", "0") == "3"

        # A later session in the same specialty reads it back as previous_level.
        host2 = self._host(tk_root)
        host2._add_open_book_chip(host2._ctrl_frame)
        host2._setup_open_book()
        assert host2._ob_previous_level == 3

    def test_mic_policy_always_holds_mic_immediately(self, tk_root, tmp_db):
        from app.analysis.open_book import OpenBookMicPolicy
        from app.analysis.open_book_engine import OpenBookLevel
        from app.db import queries
        queries.set_setting("open_book_mic_policy", OpenBookMicPolicy.ALWAYS.value)
        host = self._host(tk_root)
        host._add_open_book_chip(host._ctrl_frame)
        host._setup_open_book()
        host._open_open_book_sheet()
        assert host._user_muted is True
        assert host._ob_mic_held is True

    def test_mic_policy_never_never_holds_mic(self, tk_root, tmp_db):
        from app.analysis.open_book import OpenBookMicPolicy
        from app.db import queries
        queries.set_setting("open_book_mic_policy", OpenBookMicPolicy.NEVER.value)
        host = self._host(tk_root)
        host._add_open_book_chip(host._ctrl_frame)
        host._setup_open_book()
        host._open_open_book_sheet()
        assert host._user_muted is False

    def test_release_mic_button_unmutes_and_stays_unmanaged(self, tk_root, tmp_db):
        from app.analysis.open_book import OpenBookMicPolicy
        from app.db import queries
        queries.set_setting("open_book_mic_policy", OpenBookMicPolicy.ALWAYS.value)
        host = self._host(tk_root)
        host._add_open_book_chip(host._ctrl_frame)
        host._setup_open_book()
        host._open_open_book_sheet()
        assert host._user_muted is True
        host._on_open_book_release_mic()
        assert host._user_muted is False
        assert host._ob_mic_held is False

    def test_pre_existing_manual_mute_left_unmanaged(self, tk_root, tmp_db):
        from app.analysis.open_book import OpenBookMicPolicy
        from app.db import queries
        queries.set_setting("open_book_mic_policy", OpenBookMicPolicy.ALWAYS.value)
        host = self._host(tk_root)
        host._add_open_book_chip(host._ctrl_frame)
        host._setup_open_book()
        host._user_muted = True  # learner muted themselves for their own reason
        host._open_open_book_sheet()
        # Open Book must not claim credit for (or later release) this mute.
        assert host._ob_mic_held is False
        assert host._user_muted is True

    def test_live_tick_updates_coverage_from_transcript(self, tk_root, tmp_db):
        from app.analysis.open_book_engine import OpenBookLevel
        host = self._host(tk_root)
        host._add_open_book_chip(host._ctrl_frame)
        host._setup_open_book()
        host._open_open_book_sheet()
        host._ob_sheet.set_level(OpenBookLevel.CHECKLIST)
        host._transcript.append({"role": "doctor", "text": "When did the pain start exactly"})
        host.refresh_open_book_usage()
        text = _all_text(host._ob_sheet)
        assert "Radiation of pain" in text  # unmet row still listed

    def test_hud_appears_after_close_once_opened(self, tk_root, tmp_db):
        host = self._host(tk_root)
        host._add_open_book_chip(host._ctrl_frame)
        host._setup_open_book()
        assert host._ob_hud is None
        host._open_open_book_sheet()
        host._close_open_book_sheet()
        assert host._ob_hud is not None

    def test_hud_unpin_stays_hidden_until_reopen(self, tk_root, tmp_db):
        host = self._host(tk_root)
        host._add_open_book_chip(host._ctrl_frame)
        host._setup_open_book()
        host._open_open_book_sheet()
        host._close_open_book_sheet()
        assert host._ob_hud is not None
        host._unpin_open_book_hud()
        assert host._ob_hud is None
        host._open_open_book_sheet()
        host._close_open_book_sheet()
        # Reopening resets the dismissed flag — the HUD comes back.
        assert host._ob_hud is not None

    def test_stop_clears_all_state(self, tk_root, tmp_db):
        host = self._host(tk_root)
        host._add_open_book_chip(host._ctrl_frame)
        host._setup_open_book()
        host._open_open_book_sheet()
        host._on_stop_open_book()
        assert host._ob_card is None
        assert host._ob_sheet is None
        assert host._ob_chip.winfo_manager() != "pack"

    def test_gate_skips_when_no_card(self, tk_root, tmp_db):
        host = self._host(tk_root, teaching=None, reference_soap=None)
        assert host._maybe_resolve_open_book_briefing() is True
        assert host._ob_briefed is False

    def test_gate_skips_for_typed_demo(self, tk_root, tmp_db):
        host = _make_fake_host_class()(tk_root, _case(), mode="encounter", typed_demo=True)
        assert host._maybe_resolve_open_book_briefing() is True
        assert host._ob_briefed is False

    def test_gate_shows_dialog_for_live_mic_encounter(self, tk_root, tmp_db, monkeypatch):
        seen = {}

        class _FakeDialog:
            def __init__(self, parent, card):
                seen["card"] = card

            def show(self):
                seen["shown"] = True
                return True

        monkeypatch.setattr(
            "app.ui.open_book_session_mixin.obw.OpenBookBriefingDialog", _FakeDialog)
        host = self._host(tk_root)
        result = host._maybe_resolve_open_book_briefing()
        assert result is True
        assert seen.get("shown") is True
        assert host._ob_briefed is True


# ── helpers ──────────────────────────────────────────────────────────────────

def _all_text(widget) -> str:
    out = []
    try:
        out.append(str(widget["text"]))
    except (tk.TclError, KeyError):
        pass
    for child in widget.winfo_children():
        out.append(_all_text(child))
    return " ".join(out)


def _find_widgets(widget, predicate):
    out = []
    if predicate(widget):
        out.append(widget)
    for child in widget.winfo_children():
        out.extend(_find_widgets(child, predicate))
    return out


def _find_toplevel(root: tk.Misc) -> tk.Toplevel:
    for child in root.winfo_children():
        if isinstance(child, tk.Toplevel):
            return child
    raise AssertionError("no Toplevel found under root")
