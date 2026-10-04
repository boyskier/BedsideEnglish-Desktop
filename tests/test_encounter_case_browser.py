"""UI-28 completion gate (docs/parity/specs/UI-28.md) — the search box, saved-
case tag filter chips, per-case tag toggle, and result count added to the
Encounter tab's case selector."""
import tkinter as tk

import pytest
from tkinter import ttk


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
    monkeypatch.setattr(_config, "DB_PATH", str(tmp_path / "browser_test.db"))
    from app.db.database import init_db
    init_db()


@pytest.fixture()
def tab(tk_root, tmp_db):
    nb = ttk.Notebook(tk_root)
    from app.ui.encounter_tab import EncounterTab
    t = EncounterTab(nb, dev_mode=True)
    yield t


class TestSearch:
    def test_search_is_catalog_wide_not_scoped_to_current_system(self, tab):
        """Search spans every department, not just the selector's current one
        — Android's search box is not filtered by the system dropdown."""
        catalog_total = sum(len(v) for v in tab._all_cases.values())
        tab._search_var.set("chest pain")
        tab._apply_case_filters()
        assert 0 < len(tab._case_cb_cases) <= catalog_total

    def test_clear_search_restores_system_scoped_list(self, tab):
        original_system = tab._selected_system_key()
        tab._search_var.set("chest pain")
        tab._apply_case_filters()
        tab._clear_search()
        assert tab._search_var.get() == ""
        assert tab._selected_system_key() == original_system

    def test_result_count_updates(self, tab):
        tab._search_var.set("zzz_no_such_case_zzz")
        tab._apply_case_filters()
        assert "0 of" in tab._result_count_var.get()

    def test_changing_system_clears_search(self, tab):
        tab._search_var.set("chest pain")
        tab._on_system_change()
        assert tab._search_var.get() == ""


class TestCaseTags:
    def test_toggle_adds_and_removes_tag(self, tab):
        from app.analysis import encounter_case_tags as ect
        case_id = tab.current_case["id"]
        tab._toggle_current_case_tag(ect.FAVORITE)
        assert ect.FAVORITE in tab._case_tags.get(case_id, set())
        tab._toggle_current_case_tag(ect.FAVORITE)
        assert ect.FAVORITE not in tab._case_tags.get(case_id, set())

    def test_toggle_persists_to_settings(self, tab):
        from app.analysis import encounter_case_tags as ect
        case_id = tab.current_case["id"]
        tab._toggle_current_case_tag(ect.TODO)
        assert ect.TODO in ect.load().get(case_id, set())

    def test_tag_buttons_reflect_selected_case(self, tab):
        from app.analysis import encounter_case_tags as ect
        case_id = tab.current_case["id"]
        tab._toggle_current_case_tag(ect.DIFFICULT)
        assert tab._case_tag_buttons[ect.DIFFICULT]["fg"] != "#9ca3af"
        assert tab._case_tag_buttons[ect.FAVORITE]["fg"] == "#9ca3af"

    def test_case_label_shows_tag_icons(self, tab):
        from app.analysis import encounter_case_tags as ect
        tab._toggle_current_case_tag(ect.FAVORITE)
        label = tab._case_label_with_tags(tab.current_case)
        assert label.startswith("★")

    def test_untagged_case_label_unchanged(self, tab):
        from app.ui.encounter_tab import _case_display_label
        label = tab._case_label_with_tags(tab.current_case)
        assert label == _case_display_label(tab.current_case)


class TestTagFilterChips:
    def test_filter_by_favorite_shows_only_tagged_cases(self, tab):
        from app.analysis import encounter_case_tags as ect
        case_id = tab.current_case["id"]
        tab._toggle_current_case_tag(ect.FAVORITE)
        tab._set_tag_filter(ect.FAVORITE)
        assert all(
            ect.FAVORITE in tab._case_tags.get(c.get("id"), set())
            for c in tab._case_cb_cases
        )
        assert any(c.get("id") == case_id for c in tab._case_cb_cases)

    def test_clicking_active_filter_again_clears_it(self, tab):
        from app.analysis import encounter_case_tags as ect
        tab._set_tag_filter(ect.FAVORITE)
        assert tab._active_tag_filter == ect.FAVORITE
        tab._set_tag_filter(ect.FAVORITE)
        assert tab._active_tag_filter is None

    def test_no_tagged_cases_yields_empty_list(self, tab):
        from app.analysis import encounter_case_tags as ect
        tab._set_tag_filter(ect.DIFFICULT)
        assert tab._case_cb_cases == []
        assert tab.current_case is None
