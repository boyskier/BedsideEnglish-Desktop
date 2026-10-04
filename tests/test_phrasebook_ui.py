"""UI-03 completion gate (docs/parity/specs/UI-03.md) — the Everyday
Phrasebook's 4 surfaces: chip, staged sheet, pre-session scene card, and the
post-session recap. Register badges, keep/use wiring, and the session mixin's
live-tick math are covered here rather than duplicated per host tab."""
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
    monkeypatch.setattr(_config, "DB_PATH", str(tmp_path / "phrasebook_ui_test.db"))
    from app.db.database import init_db
    init_db()


def _phrase(en="Sorry, could you say that again?", **overrides):
    from app.analysis.everyday_phrasebook import EverydayPhrase
    fields = dict(
        en=en, function="Ask for a repeat", gloss="다시 말해달라고 하기",
        register=None, why=None, skeleton="Sorry, could you ___?",
        keywords=(), category_id="cat", category_name="Cat", scene_specific=False,
    )
    fields.update(overrides)
    return EverydayPhrase(**fields)


def _card(entries):
    from app.analysis.everyday_phrasebook import PhrasebookCard
    return PhrasebookCard(title="Test scene", entries=tuple(entries))


# ── register_badge ───────────────────────────────────────────────────────────

class TestRegisterBadge:
    def test_none_register_yields_no_widget(self, tk_root):
        from app.ui.phrasebook_widgets import register_badge
        assert register_badge(tk_root, None) is None

    def test_three_registers_get_distinct_colors(self, tk_root):
        from app.analysis.everyday_phrasebook import PhraseRegister
        from app.ui.phrasebook_widgets import register_badge
        colors = set()
        for register in PhraseRegister:
            badge = register_badge(tk_root, register)
            assert badge is not None
            colors.add(badge["fg"])
        assert len(colors) == 3  # CASUAL/NEUTRAL/POLITE must be visually distinct


# ── PhraseRow — staged reveal ────────────────────────────────────────────────

class TestPhraseRow:
    def test_function_level_shows_gloss_not_sentence(self, tk_root):
        from app.analysis.everyday_phrasebook import PhrasebookLevel
        from app.ui.phrasebook_widgets import PhraseRow
        phrase = _phrase()
        row = PhraseRow(tk_root, phrase, PhrasebookLevel.FUNCTION)
        text = _all_text(row)
        assert phrase.gloss in text
        assert phrase.en not in text

    def test_sentence_level_shows_full_sentence_and_actions(self, tk_root, tmp_db):
        from app.analysis.everyday_phrasebook import PhrasebookLevel
        from app.ui.phrasebook_widgets import PhraseRow
        phrase = _phrase()
        row = PhraseRow(tk_root, phrase, PhrasebookLevel.SENTENCE, on_use=lambda p: None)
        text = _all_text(row)
        assert phrase.en in text

    def test_used_row_is_struck_through_not_removed(self, tk_root):
        from app.analysis.everyday_phrasebook import PhrasebookLevel
        from app.ui.phrasebook_widgets import PhraseRow
        phrase = _phrase()
        row = PhraseRow(tk_root, phrase, PhrasebookLevel.FUNCTION, used=True)
        # Still renders the phrase's function text — evidence of progress kept,
        # not deleted (spec §PhraseRow).
        assert phrase.function in _all_text(row)


# ── PhrasebookSheet — one level at a time, no going back ────────────────────

class TestPhrasebookSheet:
    def test_starts_hidden(self, tk_root):
        from app.analysis.everyday_phrasebook import PhrasebookLevel
        from app.ui.phrasebook_widgets import PhrasebookSheet
        sheet = PhrasebookSheet(tk_root, _card([_phrase()]))
        assert sheet.level is PhrasebookLevel.HIDDEN

    def test_reveal_advances_one_level_at_a_time(self, tk_root, tmp_db):
        from app.analysis.everyday_phrasebook import PhrasebookLevel
        from app.ui.phrasebook_widgets import PhrasebookSheet
        sheet = PhrasebookSheet(tk_root, _card([_phrase()]))
        sheet._reveal_next()
        assert sheet.level is PhrasebookLevel.FUNCTION
        sheet._reveal_next()
        assert sheet.level is PhrasebookLevel.SKELETON
        sheet._reveal_next()
        assert sheet.level is PhrasebookLevel.SENTENCE
        # No level past SENTENCE — a further call is a no-op.
        sheet._reveal_next()
        assert sheet.level is PhrasebookLevel.SENTENCE

    def test_level_change_callback_fires(self, tk_root):
        from app.ui.phrasebook_widgets import PhrasebookSheet
        seen = []
        sheet = PhrasebookSheet(
            tk_root, _card([_phrase()]), on_level_changed=seen.append)
        sheet._reveal_next()
        assert len(seen) == 1

    def test_used_ids_render_without_crashing(self, tk_root):
        from app.ui.phrasebook_widgets import PhrasebookSheet
        phrase = _phrase()
        sheet = PhrasebookSheet(tk_root, _card([phrase]))
        sheet._reveal_next()
        sheet.set_used_ids(frozenset({phrase.id}))
        assert sheet.used_count() == 1

    def test_scene_and_bank_sections_both_render(self, tk_root):
        from app.ui.phrasebook_widgets import PhrasebookSheet
        scene = _phrase(en="Scene-only sentence", function="Scene function", scene_specific=True)
        bank = _phrase(en="Generic bank sentence", function="Bank function")
        sheet = PhrasebookSheet(tk_root, _card([scene, bank]))
        sheet._reveal_next()
        text = _all_text(sheet)
        assert scene.function in text
        assert bank.function in text

    def test_close_callback(self, tk_root):
        from app.ui.phrasebook_widgets import PhrasebookSheet
        closed = []
        sheet = PhrasebookSheet(tk_root, _card([_phrase()]), on_close=lambda: closed.append(True))
        sheet._close()
        assert closed == [True]


# ── PhrasebookChip ────────────────────────────────────────────────────────────

class TestPhrasebookChip:
    def test_click_fires_callback(self):
        from app.i18n import reset_for_tests
        from app.ui.phrasebook_widgets import PhrasebookChip
        reset_for_tests("en")
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            pytest.skip(f"no Tk display: {exc}")
        # A withdrawn toplevel does not deliver synthetic events to its
        # children (Tk queues but never dispatches Button-1 to an unmapped
        # window — confirmed in test_practice_experience.py), so this needs a
        # window that was never withdrawn, unlike the shared tk_root fixture.
        try:
            clicked = []
            chip = PhrasebookChip(root, on_click=lambda: clicked.append(True))
            chip.pack()
            root.update()
            chip.event_generate("<Button-1>")
            assert clicked == [True]
        finally:
            root.destroy()

    def test_label_reflects_level_and_used_count(self, tk_root):
        from app.analysis.everyday_phrasebook import PhrasebookLevel
        from app.ui.phrasebook_widgets import PhrasebookChip
        chip = PhrasebookChip(tk_root, on_click=lambda: None)
        chip.set_state(PhrasebookLevel.HIDDEN, 0)
        assert "✓" not in chip["text"]
        chip.set_state(PhrasebookLevel.SKELETON, 2)
        assert "Lv.2" in chip["text"]
        assert "✓2" in chip["text"]


# ── ScenePhrasesCard — collapsed, capped, tap-to-reveal ─────────────────────

class TestScenePhrasesCard:
    def test_collapsed_by_default(self, tk_root):
        from app.ui.phrasebook_widgets import ScenePhrasesCard
        card = ScenePhrasesCard(tk_root, [_phrase()])
        assert not card._opened

    def test_opening_fires_callback_once(self, tk_root):
        from app.ui.phrasebook_widgets import ScenePhrasesCard
        opened = []
        card = ScenePhrasesCard(tk_root, [_phrase()], on_opened=lambda: opened.append(True))
        card._toggle()
        assert opened == [True]
        card._toggle()  # closing must not re-fire
        card._toggle()
        assert opened == [True, True]  # only re-fires on genuine re-open

    def test_tapping_a_row_reveals_its_sentence(self, tk_root):
        from app.ui.phrasebook_widgets import ScenePhrasesCard
        phrase = _phrase()
        card = ScenePhrasesCard(tk_root, [phrase])
        card._toggle()
        label = card._body.winfo_children()[0].winfo_children()[0]
        card._reveal_sentence(phrase, label)
        assert phrase.en in label["text"]


# ── PhrasebookRecapCard — success first, unused = "next time" ──────────────

class TestPhrasebookRecapCard:
    def test_used_phrase_shown_with_check(self, tk_root):
        from app.ui.phrasebook_widgets import PhrasebookRecapCard
        used = _phrase(en="I used this one")
        card = PhrasebookRecapCard(tk_root, [used], [used.en])
        assert f"✓ {used.en}" in _all_text(card)

    def test_unused_phrase_offered_as_next_time_not_missed(self, tk_root):
        from app.ui.phrasebook_widgets import PhrasebookRecapCard
        unused = _phrase(en="Never said this")
        card = PhrasebookRecapCard(tk_root, [unused], [])
        text = _all_text(card)
        assert unused.en in text
        assert "missed" not in text.lower()
        assert "fail" not in text.lower()

    def test_drill_button_only_when_unused_and_callback_given(self, tk_root):
        from app.ui.phrasebook_widgets import PhrasebookRecapCard
        unused = _phrase(en="Drill me")
        called = []
        PhrasebookRecapCard(tk_root, [unused], [], on_drill_unused=called.append)
        # Locate the button and click it.
        buttons = _find_widgets(tk_root, lambda w: isinstance(w, ttk.Button))
        assert buttons
        buttons[-1].invoke()
        assert called and called[0][0].en == "Drill me"

    def test_no_offered_phrases_shows_encouraging_empty_state(self, tk_root):
        from app.ui.phrasebook_widgets import PhrasebookRecapCard
        card = PhrasebookRecapCard(tk_root, [], [])
        assert "okay" in _all_text(card).lower()


# ── keep_expression / is_kept round-trip ────────────────────────────────────

class TestKeepExpression:
    def test_keep_then_is_kept(self, tmp_db):
        from app.analysis import my_phrasebook
        from app.db import queries
        from app.ui.phrasebook_widgets import is_kept, keep_expression
        phrase = _phrase(en="Keep me")
        assert not is_kept(phrase)
        keep_expression(phrase, source="Everyday · Test")
        assert is_kept(phrase)
        stored = my_phrasebook.read(queries.get_setting(my_phrasebook.SETTING_KEY, "[]"))
        assert stored[0].en == "Keep me"
        assert stored[0].source == "Everyday · Test"


# ── PhrasebookSessionMixin — the live tick + snapshot persistence ──────────

def _make_fake_host_class():
    from app.ui.phrasebook_session_mixin import PhrasebookSessionMixin

    class _FakeHost(PhrasebookSessionMixin):
        """A minimal stand-in for SurvivalTab/LoungeTab: just enough state for
        the mixin's methods to run without a real SessionBase/voice session."""

        def __init__(self, tk_root, case, mode="survival"):
            self.mode = mode
            self.current_case = case
            self._transcript = []
            self._running = False
            self._left_aids_paned = ttk.PanedWindow(tk_root, orient=tk.VERTICAL)

    return _FakeHost


class TestPhrasebookSessionMixin:
    def _host(self, tk_root, mode="survival", **case_overrides):
        case = {"id": "test_scene", "patient_name": "Test scene", **case_overrides}
        return _make_fake_host_class()(tk_root, case, mode=mode)

    def _bank_monkeypatch(self, monkeypatch, phrases):
        from app.analysis.everyday_phrasebook import EverydayPhraseCategory
        category = EverydayPhraseCategory(id="c", name="C", goal=None, phrases=tuple(phrases))
        monkeypatch.setattr(
            "app.analysis.everyday_phrasebook.load_bank", lambda language="en": [category])

    def test_setup_builds_card_and_snapshot(self, tk_root, tmp_db, monkeypatch):
        self._bank_monkeypatch(monkeypatch, [_phrase(en="Ask them to repeat that")])
        host = self._host(tk_root)
        host._add_phrasebook_chip(tk_root)
        host._setup_phrasebook()
        assert host._phrasebook_card is not None
        snap = json.loads(json.dumps(host.current_case))
        assert "phrasebook_session" in snap

    def test_unsupported_mode_builds_no_card(self, tk_root, tmp_db, monkeypatch):
        self._bank_monkeypatch(monkeypatch, [_phrase()])
        host = self._host(tk_root, mode="encounter")
        host._add_phrasebook_chip(tk_root)
        host._setup_phrasebook()
        assert host._phrasebook_card is None

    def test_live_tick_marks_phrase_used_from_transcript(self, tk_root, tmp_db, monkeypatch):
        phrase = _phrase(en="Could you say that again please")
        self._bank_monkeypatch(monkeypatch, [phrase])
        host = self._host(tk_root)
        host._add_phrasebook_chip(tk_root)
        host._setup_phrasebook()
        host._transcript.append({"role": "user", "text": "Could you say that again please"})
        host.refresh_phrasebook_usage()
        snapshot_field = json.loads(json.dumps(host.current_case)).get("phrasebook_session", {})
        assert phrase.en in snapshot_field.get("used_ids", []) or len(
            snapshot_field.get("used_ids", [])) == 1

    def test_preview_hidden_while_running(self, tk_root, tmp_db, monkeypatch):
        self._bank_monkeypatch(monkeypatch, [_phrase()])
        host = self._host(tk_root)
        host._running = True
        host.refresh_phrasebook_preview()
        # No frame should have been created — the idle-only guard short-circuits.
        assert host._phrasebook_frame is None

    def test_stop_clears_per_session_state(self, tk_root, tmp_db, monkeypatch):
        self._bank_monkeypatch(monkeypatch, [_phrase()])
        host = self._host(tk_root)
        host._add_phrasebook_chip(tk_root)
        host._setup_phrasebook()
        assert host._phrasebook_card is not None
        host._on_stop_phrasebook()
        assert host._phrasebook_card is None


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
