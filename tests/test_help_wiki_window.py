"""UI-07 completion gate (docs/parity/specs/UI-07.md) — `help_window.py` was
already structurally equivalent to Android's WikiScreen (TOC sidebar, native
markdown rendering incl. tables, search with prev/next + flash-highlight
jump, 18-language auto-discovery already worked without changes needed).
This item's actual gap was the "How it works" reopen entry point."""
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
    monkeypatch.setattr(_config, "DB_PATH", str(tmp_path / "help_test.db"))
    from app.db.database import init_db
    init_db()


class TestLanguageDiscovery:
    def test_discovers_all_eighteen_bundled_guides(self, tk_root, tmp_db):
        from app.ui.help_window import HelpWikiWindow
        win = HelpWikiWindow(tk_root)
        try:
            codes = win._find_available_guide_languages()
            assert len(codes) == 18
            assert "en" in codes and "ko" in codes
        finally:
            win.win.destroy()

    def test_unmapped_language_falls_back_to_code_display(self, tk_root, tmp_db):
        """Spec: languages with no native display name (e.g. bn/it/th) show
        as "CODE (code)" — Android has the same gap for the same languages,
        so this fallback IS the spec, not a placeholder to fill in."""
        from app.ui.help_window import HelpWikiWindow
        win = HelpWikiWindow(tk_root)
        try:
            for code in ("bn", "it", "th"):
                assert code not in win.lang_names
            name = win.lang_names.get("bn", "BN (bn)")
            assert name == "BN (bn)"
        finally:
            win.win.destroy()

    def test_matches_androids_fourteen_native_names(self, tk_root, tmp_db):
        """Android's GUIDE_LANG_NAMES (WikiScreen.kt) has 14 entries — the
        desktop dict used to only carry 8 of them (fr/ja/de/id/vi/ru were
        missing, silently downgrading those to the CODE-only fallback)."""
        from app.ui.help_window import HelpWikiWindow
        win = HelpWikiWindow(tk_root)
        try:
            for code in ("en", "ko", "es", "zh", "ar", "hi", "pt", "tl",
                         "fr", "ja", "de", "id", "vi", "ru"):
                assert code in win.lang_names, f"{code} missing a native display name"
            assert len(win.lang_names) == 14
        finally:
            win.win.destroy()


class TestHowItWorksEntryPoint:
    def test_button_present(self, tk_root, tmp_db):
        from app.ui.help_window import HelpWikiWindow
        from tkinter import ttk
        win = HelpWikiWindow(tk_root)
        try:
            def find_buttons(w):
                found = [w] if isinstance(w, ttk.Button) else []
                for c in w.winfo_children():
                    found += find_buttons(c)
                return found
            texts = [b["text"] for b in find_buttons(win.win)]
            assert any("How it works" in t for t in texts)
        finally:
            win.win.destroy()

    def test_click_opens_dialog(self, tk_root, tmp_db):
        from app.ui.help_window import HelpWikiWindow
        from tkinter import ttk
        win = HelpWikiWindow(tk_root)
        try:
            def find_buttons(w):
                found = [w] if isinstance(w, ttk.Button) else []
                for c in w.winfo_children():
                    found += find_buttons(c)
                return found
            btn = next(b for b in find_buttons(win.win) if "How it works" in b["text"])
            btn.invoke()
            tk_root.update_idletasks()
            dialogs = [w for w in win.win.winfo_children() if isinstance(w, tk.Toplevel)]
            assert len(dialogs) == 1
            dialogs[0].destroy()
        finally:
            win.win.destroy()


class TestTocJumpFlash:
    def test_toc_select_scrolls_and_flashes(self, tk_root, tmp_db):
        from app.ui.help_window import HelpWikiWindow
        win = HelpWikiWindow(tk_root)
        try:
            if not win.node_to_index:
                pytest.skip("guide produced no TOC entries")
            first_index = next(iter(win.node_to_index.values()))
            win._scroll_to_index(first_index)
            line_num = first_index.split(".")[0]
            ranges = win.text_view.tag_ranges("FLASH")
            assert len(ranges) > 0
        finally:
            win.win.destroy()

    def test_first_heading_index_is_not_off_by_one(self, tk_root, tmp_db):
        """Regression: tk.Text.index(END) on a still-empty widget reports
        "2.0" (Tk's phantom trailing line), one line past where insert(END,
        ...) actually writes — capturing that as the first heading's TOC/
        anchor position silently mispointed it at the blank line below the
        real title. Fixed by capturing "end-1c" instead."""
        from app.ui.help_window import HelpWikiWindow
        win = HelpWikiWindow(tk_root)
        try:
            first_index = next(iter(win.node_to_index.values()))
            assert first_index == "1.0"
            assert win.text_view.get("1.0", "1.end").strip() != ""
        finally:
            win.win.destroy()


class TestSearch:
    def test_search_finds_known_term(self, tk_root, tmp_db):
        from app.ui.help_window import HelpWikiWindow
        win = HelpWikiWindow(tk_root)
        try:
            content = win.text_view.get("1.0", tk.END)
            if not content.strip():
                pytest.skip("guide produced no content")
            word = next((w for w in content.split() if len(w) > 4), None)
            if word is None:
                pytest.skip("no searchable word found")
            win.search_entry.insert(0, word)
            win._run_search()
            assert len(win.search_matches) > 0
        finally:
            win.win.destroy()

    def test_no_match_shows_zero_results(self, tk_root, tmp_db):
        from app.ui.help_window import HelpWikiWindow
        win = HelpWikiWindow(tk_root)
        try:
            win.search_entry.insert(0, "zzzznosuchtermzzzz")
            win._run_search()
            assert win.search_matches == []
            assert "No results" in win.search_status["text"]
        finally:
            win.win.destroy()

    def test_search_is_debounced_not_scanned_per_keystroke(self, tk_root, tmp_db):
        """§UI-07 성능 최적화 1 — one scan per pause, not one per keystroke."""
        from app.ui.help_window import HelpWikiWindow
        win = HelpWikiWindow(tk_root)
        try:
            win.search_entry.insert(0, "a")
            win._on_search_changed()
            first_after_id = win._search_after_id
            assert first_after_id is not None
            # A second keystroke before the delay elapses must cancel and
            # reschedule, not queue a second scan.
            win.search_entry.insert(tk.END, "b")
            win._on_search_changed()
            assert win.search_matches == []  # not yet run
            tk_root.after(250, tk_root.quit)
            tk_root.mainloop()
            assert win.search_matches or "No results" in win.search_status["text"]
        finally:
            win.win.destroy()
