"""Small logic guards for the zero-session Dashboard experience."""
from unittest.mock import Mock

from app.ui.dashboard_tab import DashboardTab


def test_zero_session_refresh_skips_empty_analytics_work():
    tab = DashboardTab.__new__(DashboardTab)
    tab._refresh_hero = Mock(return_value=0)
    expensive = [
        "_refresh_confidence_card",
        "_refresh_profile_and_genome",
        "_refresh_progress_report",
        "_refresh_guided_path",
        "_refresh_roadmap",
        "_refresh_vocabulary",
    ]
    for name in expensive:
        setattr(tab, name, Mock())
    tab._chart_available = True
    tab._draw_categories = Mock()
    tab._draw_trend = Mock()

    tab.refresh()

    tab._refresh_hero.assert_called_once_with()
    for name in expensive:
        getattr(tab, name).assert_not_called()
    tab._draw_categories.assert_not_called()
    tab._draw_trend.assert_not_called()


def test_returning_user_refreshes_full_dashboard():
    tab = DashboardTab.__new__(DashboardTab)
    tab._refresh_hero = Mock(return_value=3)
    methods = [
        "_refresh_confidence_card",
        "_refresh_profile_and_genome",
        "_refresh_progress_report",
        "_refresh_guided_path",
        "_refresh_roadmap",
        "_refresh_vocabulary",
    ]
    for name in methods:
        setattr(tab, name, Mock())
    # Keep this focused on the non-chart path; chart queries are covered by the
    # existing Dashboard/data tests.
    tab._ensure_chart = Mock(return_value=False)

    tab.refresh()

    for name in methods:
        getattr(tab, name).assert_called_once_with()
    tab._ensure_chart.assert_called_once_with()
