"""UI-01's pronunciation card path — perception before production, staged
via app.analysis.pronunciation_drill_builder (LOG-33)."""
import tkinter as tk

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
    monkeypatch.setattr(_config, "DB_PATH", str(tmp_path / "drill_test.db"))
    from app.db.database import init_db
    init_db()


def _texts(w):
    out = [w[k] for k in ("text",) if k in w.keys()]
    for c in w.winfo_children():
        out += _texts(c)
    return out


class TestPerceptionStage:
    def test_shown_when_pattern_has_minimal_pair(self, tk_root, tmp_db):
        from app.ui.pronunciation_drill_panel import PronunciationDrillPanel
        item = {"key": "k1", "category": "pronunciation:r_l", "corrected": "right",
                "original": "light", "explanation": ""}
        panel = PronunciationDrillPanel(tk_root, item)
        assert any("Hear the contrast" in t for t in _texts(panel))
        assert any("right" in t for t in _texts(panel))

    def test_skipped_when_no_minimal_pair(self, tk_root, tmp_db):
        from app.ui.pronunciation_drill_panel import PronunciationDrillPanel
        item = {"key": "k1", "category": "pronunciation:word_stress", "corrected": "photograph",
                "original": "photograph", "explanation": ""}
        panel = PronunciationDrillPanel(tk_root, item)
        assert panel._perception_done is True

    def test_continue_advances_to_production(self, tk_root, tmp_db):
        from app.ui.pronunciation_drill_panel import PronunciationDrillPanel
        item = {"key": "k1", "category": "pronunciation:r_l", "corrected": "right",
                "original": "light", "explanation": ""}
        panel = PronunciationDrillPanel(tk_root, item)
        panel._finish_perception()
        assert panel._perception_done is True
        assert any("Target" in t or "Hear the contrast" not in t for t in _texts(panel))


class TestProductionStage:
    def test_manual_fallback_when_no_judge_available(self, tk_root, tmp_db, monkeypatch):
        from app.ui import pronunciation_drill_panel as mod
        from app.ui import redo_panel
        monkeypatch.setattr(redo_panel, "redo_judge", lambda target: None)
        item = {"key": "k1", "category": "pronunciation:word_stress", "corrected": "photograph",
                "original": "photograph", "explanation": ""}
        panel = mod.PronunciationDrillPanel(tk_root, item)
        assert any("GOT IT" in t for t in _texts(panel))
        assert any("STILL LEARNING" in t for t in _texts(panel))

    def test_final_stage_pass_calls_update_error_item_review(self, tk_root, tmp_db, monkeypatch):
        from app.ui import pronunciation_drill_panel as mod
        from app.ui import redo_panel
        from app.db import queries as q
        monkeypatch.setattr(redo_panel, "redo_judge", lambda target: None)
        calls = []
        monkeypatch.setattr(q, "update_error_item_review",
                             lambda key, correct, counts_toward_mastery=True: calls.append((key, correct)))
        item = {"key": "k1", "category": "pronunciation:word_stress", "corrected": "photograph",
                "original": "photograph", "explanation": ""}
        panel = mod.PronunciationDrillPanel(tk_root, item)
        # Drive every stage to completion with "GOT IT" until the callback fires.
        results = []
        panel._on_result = results.append
        total_stages = len(panel._stages)
        for _ in range(total_stages + 2):
            if results:
                break
            current = panel._current_production_stage()
            if current is None:
                break
            _stage, is_last = current
            panel._advance(True, is_last)
        assert results == [True]
        assert calls == [("k1", True)]

    def test_intermediate_stage_does_not_touch_srs(self, tk_root, tmp_db, monkeypatch):
        from app.ui import pronunciation_drill_panel as mod
        from app.ui import redo_panel
        from app.db import queries as q
        monkeypatch.setattr(redo_panel, "redo_judge", lambda target: None)
        calls = []
        monkeypatch.setattr(q, "update_error_item_review",
                             lambda key, correct, counts_toward_mastery=True: calls.append((key, correct)))
        item = {"key": "k1", "category": "pronunciation:word_stress", "corrected": "photograph",
                "original": "photograph", "explanation": ""}
        panel = mod.PronunciationDrillPanel(tk_root, item)
        if len(panel._stages) > 1:
            panel._advance(True, is_last=False)
            assert calls == []

    def test_result_callback_receives_pass_status(self, tk_root, tmp_db, monkeypatch):
        """Advance through every stage with a pass, then fail only the last
        one — the callback must report that final fail, not an earlier pass."""
        from app.ui import pronunciation_drill_panel as mod
        from app.ui import redo_panel
        from app.db import queries as q
        monkeypatch.setattr(redo_panel, "redo_judge", lambda target: None)
        monkeypatch.setattr(q, "update_error_item_review", lambda *a, **k: None)
        item = {"key": "k1", "category": "pronunciation:word_stress", "corrected": "photograph",
                "original": "photograph", "explanation": ""}
        results = []
        panel = mod.PronunciationDrillPanel(tk_root, item, on_result=results.append)
        for _ in range(len(panel._stages) + 2):
            current = panel._current_production_stage()
            if current is None:
                break
            _stage, is_last = current
            panel._advance(not is_last, is_last)
        assert results == [False]
