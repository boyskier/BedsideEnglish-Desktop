"""Small logic guards for the zero-session / DEMO-stage Dashboard experience
(UI-16 DashStage: NEW and DEMO both skip Mission/SRS actions and every
insight group — only RETURNING/POWER get the full refresh)."""
from unittest.mock import Mock, patch

from app.ui.dashboard_tab import DashboardTab

_EXPENSIVE = [
    "_refresh_confidence_card",
    "_refresh_profile_and_genome",
    "_refresh_progress_report",
    "_refresh_guided_path",
    "_refresh_roadmap",
    "_refresh_vocabulary",
]


def _stubbed_tab(total_analyzed: int) -> DashboardTab:
    tab = DashboardTab.__new__(DashboardTab)
    tab._refresh_hero = Mock(return_value=total_analyzed)
    tab._hide_action_cards = Mock()
    tab._refresh_import_card = Mock()
    tab._refresh_presentation_nudge = Mock()
    tab._layout_action_cards = Mock()
    tab._apply_insight_default_expand = Mock()
    for name in _EXPENSIVE:
        setattr(tab, name, Mock())
    tab._ensure_trend_chart = Mock(return_value=False)
    tab._ensure_category_chart = Mock(return_value=False)
    tab._draw_categories = Mock()
    tab._draw_trend = Mock()
    return tab


def test_zero_session_refresh_skips_everything(monkeypatch):
    tab = _stubbed_tab(0)
    monkeypatch.setattr(
        "app.ui.dashboard_tab.queries.get_setting", lambda *a, **k: "gemini")

    tab.refresh()

    tab._refresh_hero.assert_called_once_with()
    tab._hide_action_cards.assert_called_once_with()
    tab._layout_action_cards.assert_not_called()
    for name in _EXPENSIVE:
        getattr(tab, name).assert_not_called()
    tab._draw_categories.assert_not_called()
    tab._draw_trend.assert_not_called()


def test_demo_stage_skips_everything_even_with_sessions(monkeypatch):
    """DashStage checks isDemo *before* sessions.isEmpty — a demo tour that
    has already produced analyzed sessions still gets the DEMO treatment."""
    tab = _stubbed_tab(5)
    monkeypatch.setattr(
        "app.ui.dashboard_tab.queries.get_setting", lambda *a, **k: "demo")

    tab.refresh()

    tab._hide_action_cards.assert_called_once_with()
    tab._layout_action_cards.assert_not_called()
    for name in _EXPENSIVE:
        getattr(tab, name).assert_not_called()


def test_returning_user_refreshes_full_dashboard(monkeypatch):
    tab = _stubbed_tab(3)
    monkeypatch.setattr(
        "app.ui.dashboard_tab.queries.get_setting", lambda *a, **k: "gemini")

    tab.refresh()

    tab._hide_action_cards.assert_not_called()
    tab._refresh_import_card.assert_called_once_with()
    tab._refresh_presentation_nudge.assert_called_once_with()
    tab._layout_action_cards.assert_called_once_with()
    for name in _EXPENSIVE:
        getattr(tab, name).assert_called_once_with()
    tab._apply_insight_default_expand.assert_called_once_with(3)
    tab._ensure_trend_chart.assert_called_once_with()
    tab._ensure_category_chart.assert_called_once_with()


def test_insight_default_expand_applied_once_and_respects_power_threshold():
    tab = DashboardTab.__new__(DashboardTab)
    tab._insight_default_applied = False
    tab._group_practice = Mock()
    tab._group_standing = Mock()
    tab._group_weakspots = Mock()

    tab._apply_insight_default_expand(2)  # below habit threshold -> collapsed
    for group in (tab._group_practice, tab._group_standing, tab._group_weakspots):
        group.set_expanded.assert_called_once_with(False)

    # Already applied once this window — a second call (e.g. next refresh)
    # must not fight a learner who has since toggled a group themselves.
    for group in (tab._group_practice, tab._group_standing, tab._group_weakspots):
        group.set_expanded.reset_mock()
    tab._apply_insight_default_expand(20)
    for group in (tab._group_practice, tab._group_standing, tab._group_weakspots):
        group.set_expanded.assert_not_called()


def test_insight_default_expand_habit_threshold_and_power_override():
    below = DashboardTab.__new__(DashboardTab)
    below._insight_default_applied = False
    below._group_practice = Mock()
    below._group_standing = Mock()
    below._group_weakspots = Mock()
    below._apply_insight_default_expand(3)
    below._group_practice.set_expanded.assert_called_once_with(False)

    habit = DashboardTab.__new__(DashboardTab)
    habit._insight_default_applied = False
    habit._group_practice = Mock()
    habit._group_standing = Mock()
    habit._group_weakspots = Mock()
    habit._apply_insight_default_expand(4)
    habit._group_practice.set_expanded.assert_called_once_with(True)

    power = DashboardTab.__new__(DashboardTab)
    power._insight_default_applied = False
    power._group_practice = Mock()
    power._group_standing = Mock()
    power._group_weakspots = Mock()
    power._apply_insight_default_expand(12)
    power._group_practice.set_expanded.assert_called_once_with(False)
