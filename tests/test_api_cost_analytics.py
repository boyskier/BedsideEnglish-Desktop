"""UI-06 completion gate (docs/parity/specs/UI-06.md) — the API Cost
Analytics window: KPI cards, token card, other-API-calls card, session list
with expand/collapse, provider badges (incl. the demo-vs-skipped nuance),
and the pricing reference dialog."""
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
    monkeypatch.setattr(_config, "DB_PATH", str(tmp_path / "cost_test.db"))
    from app.db.database import init_db
    init_db()


def _make_session(q, **overrides):
    sid = q.create_session(mode="encounter", case_name=overrides.pop("case_name", "Test Case"),
                            case_id="c1", eval_template="history_taking",
                            voice_backend=overrides.pop("voice_backend", "gemini"),
                            raw_case_json={}, raw_eval_json=None)
    fields = {
        "summary_feedback": "Good", "analysis_model": "claude-sonnet-5",
        "claude_input_tokens": 1000, "claude_output_tokens": 500,
        "claude_cost_usd": 0.01, "voice_cost_usd": 0.02, "total_cost_usd": 0.03,
        "duration_seconds": 120, "cost_estimated": 1, "voice_usage_exact": 0,
    }
    fields.update(overrides)
    set_clause = ", ".join(f"{k}=?" for k in fields)
    conn = q.get_connection()
    conn.execute(f"UPDATE sessions SET {set_clause} WHERE id=?",
                 (*fields.values(), sid))
    conn.commit()
    conn.close()
    return sid


def _texts(w):
    out = [w[k] for k in ("text",) if k in w.keys()]
    for c in w.winfo_children():
        out += _texts(c)
    return out


class TestProviderOf:
    def test_recognized_analysis_model_maps_to_provider(self, tmp_db):
        from app.ui.api_cost_analytics_window import _provider_of
        assert _provider_of({"analysis_model": "claude-sonnet-5"}) == "claude"
        assert _provider_of({"analysis_model": "gemini-3.5-flash"}) == "gemini"
        assert _provider_of({"analysis_model": "gpt-5.1"}) == "openai"

    def test_no_analysis_but_real_voice_cost_is_skipped_not_demo(self, tmp_db):
        """The spec's key nuance: a demo *analysis* on top of a real, paid
        voice backend must not read as "this whole session was free"."""
        from app.ui.api_cost_analytics_window import _provider_of
        session = {"voice_backend": "gemini", "total_cost_usd": 0.02}
        assert _provider_of(session) == "skipped"

    def test_no_analysis_and_no_voice_cost_is_demo(self, tmp_db):
        from app.ui.api_cost_analytics_window import _provider_of
        session = {"voice_backend": "demo", "total_cost_usd": 0}
        assert _provider_of(session) == "demo"

    def test_analysis_ran_with_unrecognized_model_defaults_claude(self, tmp_db):
        from app.ui.api_cost_analytics_window import _provider_of
        session = {"summary_feedback": "x", "analysis_model": "some-future-model"}
        assert _provider_of(session) == "claude"


class TestIsReportable:
    def test_has_summary_feedback_is_reportable(self, tmp_db):
        from app.ui.api_cost_analytics_window import _is_reportable
        assert _is_reportable({"summary_feedback": "x"}) is True

    def test_real_voice_backend_with_duration_is_reportable(self, tmp_db):
        from app.ui.api_cost_analytics_window import _is_reportable
        assert _is_reportable({"voice_backend": "openai", "duration_seconds": 30}) is True

    def test_demo_backend_no_analysis_is_not_reportable(self, tmp_db):
        from app.ui.api_cost_analytics_window import _is_reportable
        assert _is_reportable({"voice_backend": "demo", "duration_seconds": 30}) is False

    def test_zero_duration_real_backend_not_reportable(self, tmp_db):
        from app.ui.api_cost_analytics_window import _is_reportable
        assert _is_reportable({"voice_backend": "gemini", "duration_seconds": 0}) is False


class TestWindowRendering:
    def test_no_sessions_shows_empty_state(self, tk_root, tmp_db):
        from app.ui.api_cost_analytics_window import ApiCostAnalyticsWindow
        win = ApiCostAnalyticsWindow(tk_root)
        try:
            assert any("No costed sessions" in t for t in _texts(win.top))
        finally:
            win.top.destroy()

    def test_kpi_cards_show_total_cost(self, tk_root, tmp_db):
        from app.db import queries as q
        _make_session(q)
        from app.ui.api_cost_analytics_window import ApiCostAnalyticsWindow
        win = ApiCostAnalyticsWindow(tk_root)
        try:
            all_text = _texts(win.top)
            assert any("$0.0300" in t for t in all_text)
        finally:
            win.top.destroy()

    def test_estimated_session_shows_estimated_label(self, tk_root, tmp_db):
        from app.db import queries as q
        _make_session(q, cost_estimated=1)
        from app.ui.api_cost_analytics_window import ApiCostAnalyticsWindow
        win = ApiCostAnalyticsWindow(tk_root)
        try:
            assert any("Estimated" in t for t in _texts(win.top))
        finally:
            win.top.destroy()

    def test_session_card_shows_case_name(self, tk_root, tmp_db):
        from app.db import queries as q
        _make_session(q, case_name="Chest pain case")
        from app.ui.api_cost_analytics_window import ApiCostAnalyticsWindow
        win = ApiCostAnalyticsWindow(tk_root)
        try:
            assert any("Chest pain case" in t for t in _texts(win.top))
        finally:
            win.top.destroy()

    def test_toggle_expands_session_detail(self, tk_root, tmp_db):
        from app.db import queries as q
        sid = _make_session(q, duration_seconds=125)
        from app.ui.api_cost_analytics_window import ApiCostAnalyticsWindow
        win = ApiCostAnalyticsWindow(tk_root)
        try:
            assert not any("Session length" in t for t in _texts(win.top))
            win._toggle_session(sid)
            assert any("2:05" in t for t in _texts(win.top))
            win._toggle_session(sid)
            assert not any("Session length" in t for t in _texts(win.top))
        finally:
            win.top.destroy()

    def test_other_api_events_card_shown_when_events_exist(self, tk_root, tmp_db):
        from app.db import queries as q
        q.insert_api_usage_event(created_at="2026-08-22T10:00:00", provider="gemini",
                                  model="gemini-3.5-flash", operation="pronunciation_check",
                                  cost_usd=0.002, estimated=True)
        from app.ui.api_cost_analytics_window import ApiCostAnalyticsWindow
        win = ApiCostAnalyticsWindow(tk_root)
        try:
            assert any("pronunciation_check" in t for t in _texts(win.top))
        finally:
            win.top.destroy()

    def test_pricing_dialog_opens_without_error(self, tk_root, tmp_db):
        from app.ui.api_cost_analytics_window import ApiCostAnalyticsWindow
        win = ApiCostAnalyticsWindow(tk_root)
        try:
            win._open_pricing_dialog()  # must not raise
        finally:
            win.top.destroy()
