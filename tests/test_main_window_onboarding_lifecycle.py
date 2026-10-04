"""Logic-level tests for the first-run MainWindow lifecycle (no real Tk)."""

from unittest.mock import Mock, patch

from app.ui.main_window import MainWindow


class _Root:
    def __init__(self, events):
        self.events = events

    def after(self, delay, callback):
        self.events.append(("after", delay, callback))

    def after_idle(self, callback):
        self.events.append(("after_idle", callback))

    def deiconify(self):
        self.events.append("deiconify")

    def destroy(self):
        self.events.append("destroy")


def _window(events=None):
    events = events if events is not None else []
    win = MainWindow.__new__(MainWindow)
    win.root = _Root(events)
    return win, events


def test_build_app_ui_schedules_updates_only_after_one_successful_build():
    win, events = _window()
    win._ui_built = False
    win._build_notebook = lambda: events.append("build")
    win._auto_update_check = Mock()
    win._maybe_show_home_tour = Mock()  # UI-14: scheduled alongside the update check
    win._maybe_show_practice_experience_prompt = Mock()  # UI-15: scheduled after the home tour

    win._build_app_ui()
    win._build_app_ui()

    assert events[0] == "build"
    assert events[1][0:2] == ("after", 3000)
    assert events[2][0:2] == ("after", 600)
    assert events[3][0:2] == ("after", 1400)
    assert len(events) == 4


def test_legacy_user_with_sessions_skips_onboarding_and_is_marked_complete():
    win, _events = _window()
    with (
        patch("app.ui.main_window.get_setting", return_value=None),
        patch("app.ui.main_window.set_setting") as set_setting,
        patch("app.db.queries.get_total_sessions_analyzed", return_value=3),
    ):
        assert win._needs_onboarding() is False

    set_setting.assert_called_once_with("onboarding_complete", "true")


def test_brand_new_user_needs_onboarding():
    win, _events = _window()
    with (
        patch("app.ui.main_window.get_setting", return_value=None),
        patch("app.db.queries.get_total_sessions_analyzed", return_value=0),
    ):
        assert win._needs_onboarding() is True


def test_onboarding_receives_cancel_callback():
    win, _events = _window()
    with patch("app.ui.onboarding_window.OnboardingWindow") as onboarding:
        win._show_onboarding()

    onboarding.assert_called_once_with(
        win.root,
        on_complete=win._on_onboarding_complete,
        on_cancel=win._on_onboarding_cancel,
    )


def test_demo_completion_prepares_warmup_before_revealing_root():
    win, events = _window()
    win._build_app_ui = lambda: events.append("build")
    win.dashboard_tab = Mock()
    win.encounter_tab = Mock()
    win.encounter_tab._running = False
    win._select_tab = lambda tab: events.append(("select", tab))
    win._auto_start_first_demo = Mock()

    win.encounter_tab.select_case.side_effect = (
        lambda system, case_id: events.append(("case", system, case_id))
    )
    with (
        patch("app.ui.main_window.get_setting", return_value="demo"),
        patch("app.db.queries.get_total_sessions_analyzed", return_value=0),
    ):
        win._on_onboarding_complete()

    assert events[0] == "build"
    assert events[1] == ("case", "foundations", "warmup_chat")
    assert events[2] == ("select", win.encounter_tab)
    assert events[3] == "deiconify"
    assert events[4] == ("after_idle", win._auto_start_first_demo)
    win.dashboard_tab.refresh.assert_not_called()


def test_live_completion_lands_on_refreshed_dashboard():
    win, events = _window()
    win._build_app_ui = lambda: events.append("build")
    win.dashboard_tab = Mock()
    win.encounter_tab = Mock()
    win._select_tab = lambda tab: events.append(("select", tab))

    with (
        patch("app.ui.main_window.get_setting", return_value="gemini"),
        patch("app.db.queries.get_total_sessions_analyzed", return_value=0),
    ):
        win._on_onboarding_complete()

    assert events == ["build", ("select", win.dashboard_tab), "deiconify"]
    win.dashboard_tab.refresh.assert_called_once_with()
    win.encounter_tab.select_case.assert_not_called()


def test_onboarding_cancel_destroys_hidden_root():
    win, events = _window()
    win._on_onboarding_cancel()
    assert events == ["destroy"]


def test_failed_demo_auto_start_keeps_manual_fallback_and_reports_error():
    win, _events = _window()
    win.encounter_tab = Mock()
    win.encounter_tab._running = False
    error = RuntimeError("boom")
    win.encounter_tab.start_session_if_ready.side_effect = error

    with patch("app.telemetry.track_error") as track_error, \
         patch("app.db.database.log_event") as log_event, \
         patch(
             "app.ui.main_window.t",
             return_value="The warm-up did not start automatically. Click Start to try again.",
         ):
        win._auto_start_first_demo()

    track_error.assert_called_once_with("first_demo_auto_start", error)
    log_event.assert_called_once()
    win.encounter_tab.recover_failed_start.assert_called_once_with()
    message = win.encounter_tab._append_system_message.call_args.args[0]
    assert "click start" in message.lower()
