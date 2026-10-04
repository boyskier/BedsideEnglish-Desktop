"""UI-16 — Dashboard: DashStage-driven backend accessors and real-widget
wiring. Pure orchestration logic (refresh() gating, insight-group default
expand) is covered by ``tests/test_first_run_dashboard.py``; this file covers
the new backend functions and the actual card/collapsible-group behavior."""
import json
import tkinter as tk
from tkinter import ttk

import pytest


def _init_db(tmp_path, monkeypatch):
    import config
    from app.db.database import init_db
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "test.db"))
    init_db()


def _insert_clinical_session(patient_name="Mr Test", corrections=None):
    from app.db.queries import get_connection
    conn = get_connection()
    conn.execute(
        """INSERT INTO sessions (mode, case_name, raw_case_json, raw_transcript,
           raw_claude_response, corrections, analysis_domain, created_at, voice_backend)
           VALUES ('encounter', 'cardio_001', ?, ?, ?, ?, 'clinical', datetime('now'), 'gemini')""",
        (
            json.dumps({"patient_name": patient_name}),
            json.dumps([{"role": "student", "text": "hello"}]),
            json.dumps({"overall_scores": {"grammar": 7}}),
            json.dumps(corrections or []),
        ),
    )
    conn.commit()
    conn.close()


# ── Backend accessors ────────────────────────────────────────────────────────

def test_genome_trend_reports_none_direction_with_no_prior_window_data():
    from app.analysis.mistake_genome import genome_trend
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    items = [{"category": "articles", "state": "new", "seen_count": 1,
              "lapses": 0, "last_seen": now}]
    trend = genome_trend(items, days=7)
    assert trend["category"] == "articles"
    assert trend["direction"] is None


def test_genome_trend_detects_increasing_recurrence():
    from app.analysis.mistake_genome import genome_trend
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    recent = (now - timedelta(days=1)).isoformat()
    prior = (now - timedelta(days=10)).isoformat()
    items = (
        # Recent window: articles dominates heavily.
        [{"category": "articles", "state": "new", "seen_count": 5,
          "lapses": 0, "last_seen": recent}] * 3
        # Prior window: articles barely present, plurals dominates.
        + [{"category": "plurals", "state": "new", "seen_count": 5,
            "lapses": 0, "last_seen": prior}] * 3
        + [{"category": "articles", "state": "new", "seen_count": 1,
            "lapses": 0, "last_seen": prior}]
    )
    trend = genome_trend(items, days=7)
    assert trend["category"] == "articles"
    assert trend["direction"] == "up"
    assert trend["delta_pct"] > 0


def test_l1_interference_clusters_wraps_aggregate_categories(tmp_path, monkeypatch):
    _init_db(tmp_path, monkeypatch)
    _insert_clinical_session(corrections=[
        {"category": "articles"}, {"category": "articles"}, {"category": "plurals"},
    ])
    from app.db.queries import get_l1_interference_clusters
    clusters = get_l1_interference_clusters()
    assert clusters[0]["category"] == "articles"
    assert clusters[0]["count"] == 2
    assert clusters[0]["label"] == "Articles (a/the)"


def test_latest_presentable_session_returns_newest_match(tmp_path, monkeypatch):
    _init_db(tmp_path, monkeypatch)
    _insert_clinical_session(patient_name="Mr First")
    _insert_clinical_session(patient_name="Mr Second")
    from app.db.queries import get_latest_presentable_session
    session = get_latest_presentable_session()
    case = json.loads(session["raw_case_json"])
    assert case["patient_name"] == "Mr Second"


def test_latest_presentable_session_none_when_nothing_qualifies(tmp_path, monkeypatch):
    _init_db(tmp_path, monkeypatch)
    from app.db.queries import get_latest_presentable_session
    assert get_latest_presentable_session() is None


# ── Team Communication routing (Ward Communication quick starts) ───────────

def test_team_communication_select_case_by_id_finds_case():
    from app.ui.team_communication_tab import TeamCommunicationTab
    tab = TeamCommunicationTab.__new__(TeamCommunicationTab)
    tab._cases = [{"id": "handover_stable_signout", "patient_name": "A"},
                  {"id": "consult_cardio_stable", "patient_name": "B"}]
    tab._case_cb = type("Cb", (), {"current": lambda self, *a: None})()
    tab._case_var = type("Var", (), {"set": lambda self, v: None})()
    tab._on_case_change = lambda: None
    assert tab.select_case_by_id("consult_cardio_stable") is True
    assert tab.select_case_by_id("no_such_case") is False


def test_ward_communication_shortcuts_use_real_case_ids():
    """The 3 dashboard quick starts must point at case files that actually
    exist, or the Ward Communication card routes to nothing."""
    import os
    import config
    for case_id in ("handover_stable_signout", "consult_cardio_stable",
                    "readback_routine_postop_orders"):
        path = os.path.join(config.CASES_DIR, "team_communication", f"{case_id}.json")
        assert os.path.isfile(path), f"missing case file for {case_id}"


# ── Real-widget smoke tests ─────────────────────────────────────────────────

def test_dashboard_builds_and_refreshes_for_a_returning_user(tmp_path, monkeypatch):
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk display unavailable: {exc}")
    root.withdraw()
    try:
        _init_db(tmp_path, monkeypatch)
        from app.i18n import reset_for_tests
        reset_for_tests("en")
        for i in range(5):
            _insert_clinical_session(patient_name=f"Patient {i}")

        nb = ttk.Notebook(root)
        nb.pack(fill=tk.BOTH, expand=True)
        from app.ui.dashboard_tab import DashboardTab
        events = []
        tab = DashboardTab(
            nb, on_start_today_session=lambda rec: events.append(rec),
            on_present=lambda session: events.append(("present", session["id"])),
        )
        nb.add(tab.frame, text="Dashboard")
        tab.refresh()
        root.update()

        assert tab._group_practice.expanded is True  # 5 >= habit threshold
        assert tab._ward_comm_card.winfo_manager()
        assert tab._detail_nb.winfo_manager()
        assert tab._presentation_nudge_visible is True

        tab._start_ward_communication("consult_cardio_stable")
        assert events[-1] == {"route": {"tab": "team_communication",
                                         "case_id": "consult_cardio_stable"}}

        tab._present_latest_session()
        assert events[-1][0] == "present"
    finally:
        root.destroy()


def test_dashboard_power_stage_starts_insights_collapsed(tmp_path, monkeypatch):
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk display unavailable: {exc}")
    root.withdraw()
    try:
        _init_db(tmp_path, monkeypatch)
        from app.i18n import reset_for_tests
        reset_for_tests("en")
        for i in range(12):
            _insert_clinical_session(patient_name=f"Patient {i}")

        nb = ttk.Notebook(root)
        nb.pack(fill=tk.BOTH, expand=True)
        from app.ui.dashboard_tab import DashboardTab
        tab = DashboardTab(nb)
        nb.add(tab.frame, text="Dashboard")
        tab.refresh()
        root.update()

        assert tab._group_practice.expanded is False
        assert tab._group_standing.expanded is False
        assert tab._group_weakspots.expanded is False
    finally:
        root.destroy()


def test_dashboard_demo_stage_hides_actions_even_with_sessions(tmp_path, monkeypatch):
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk display unavailable: {exc}")
    root.withdraw()
    try:
        _init_db(tmp_path, monkeypatch)
        from app.i18n import reset_for_tests
        from app.db.queries import set_setting
        reset_for_tests("en")
        _insert_clinical_session()
        set_setting("voice_backend", "demo")

        nb = ttk.Notebook(root)
        nb.pack(fill=tk.BOTH, expand=True)
        from app.ui.dashboard_tab import DashboardTab
        tab = DashboardTab(nb)
        nb.add(tab.frame, text="Dashboard")
        tab.refresh()
        root.update()

        assert not tab._detail_nb.winfo_manager()
        assert not tab._ward_comm_card.winfo_manager()
    finally:
        root.destroy()


def test_import_card_dismissal_persists_across_instances(tmp_path, monkeypatch):
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk display unavailable: {exc}")
    root.withdraw()
    try:
        _init_db(tmp_path, monkeypatch)
        from app.i18n import reset_for_tests
        reset_for_tests("en")
        _insert_clinical_session()

        nb = ttk.Notebook(root)
        nb.pack(fill=tk.BOTH, expand=True)
        from app.ui.dashboard_tab import DashboardTab
        tab = DashboardTab(nb)
        nb.add(tab.frame, text="Dashboard")
        tab.refresh()
        root.update()
        assert tab._import_card_visible is True

        tab._dismiss_import_card()
        root.update()
        assert not tab._import_card.winfo_manager()

        tab2 = DashboardTab(nb)
        nb.add(tab2.frame, text="Dashboard2")
        tab2.refresh()
        root.update()
        assert tab2._import_card_visible is False
    finally:
        root.destroy()


def test_presentation_nudge_dismissal_is_per_session_not_permanent(tmp_path, monkeypatch):
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk display unavailable: {exc}")
    root.withdraw()
    try:
        _init_db(tmp_path, monkeypatch)
        from app.i18n import reset_for_tests
        reset_for_tests("en")
        _insert_clinical_session(patient_name="Mr First")

        nb = ttk.Notebook(root)
        nb.pack(fill=tk.BOTH, expand=True)
        from app.ui.dashboard_tab import DashboardTab
        tab = DashboardTab(nb)
        nb.add(tab.frame, text="Dashboard")
        tab.refresh()
        root.update()
        first_id = tab._presentable_session["id"]

        tab._dismiss_presentation_nudge()
        tab.refresh()
        root.update()
        assert tab._presentation_nudge_visible is False

        _insert_clinical_session(patient_name="Mr Second")
        tab.refresh()
        root.update()
        assert tab._presentation_nudge_visible is True
        assert tab._presentable_session["id"] != first_id
    finally:
        root.destroy()
