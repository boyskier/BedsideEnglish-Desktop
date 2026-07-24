import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk, messagebox

import config
from app.db.queries import get_setting, set_setting
from app.i18n import t


class MainWindow:
    def __init__(self, dev_mode: bool = False):
        self.dev_mode = dev_mode
        self.root = tk.Tk()
        # Lets popups built without a MainWindow reference (feedback window,
        # decision screen, unlock sheet) navigate back in — see app_bridge.py.
        self.root.medvoice_app = self
        self.root.title(config.APP_TITLE + (" — DEV MODE" if dev_mode else ""))
        # Keep the bare root off-screen until either the existing-user UI is
        # complete or first-run onboarding has collected the display language.
        # This prevents a blank/English main window flashing behind the wizard.
        self.root.withdraw()
        
        try:
            dpi = max(72, round(self.root.winfo_fpixels("1i")))
            dpi_scale = dpi / 96.0
        except Exception:
            dpi_scale = 1.0

        w, h = map(int, config.WINDOW_SIZE.split("x"))
        scaled_geometry = f"{int(w * dpi_scale)}x{int(h * dpi_scale)}"
        self.root.geometry(scaled_geometry)
        self.root.minsize(int(980 * dpi_scale), int(600 * dpi_scale))

        self._restore_geometry()
        self._apply_theme()
        # Uncaught Tk-callback errors: log + anonymous count + one friendly,
        # copyable dialog instead of a console-only traceback the user never sees.
        try:
            from app.ui import error_dialog
            error_dialog.install(self.root)
        except Exception:
            pass
        self._ui_built = False
        if self._needs_onboarding():
            self._show_onboarding()
        else:
            self._build_app_ui()
            self.root.deiconify()

    def _build_app_ui(self) -> None:
        """Build the main surface once, then start post-build background work."""
        if self._ui_built:
            return
        self._build_notebook()
        self._ui_built = True
        # Silent background update check (no-op until a repo is configured).
        # Scheduling lives here so it can never run against an unbuilt UI.
        self.root.after(3000, self._auto_update_check)

    def _restore_geometry(self) -> None:
        geom = get_setting("window_geometry")
        if geom:
            try:
                self.root.geometry(geom)
            except Exception:
                pass

    def _apply_theme(self) -> None:
        """Apply the centralized brand theme honoring the user's a11y settings."""
        from app.ui import theme
        try:
            user_scale = float(get_setting("font_scale", "1.0"))
        except (TypeError, ValueError):
            user_scale = 1.0
        high_contrast = get_setting("high_contrast", "false") == "true"
        theme.apply(self.root, scale=user_scale, high_contrast=high_contrast)
        try:
            self.root.configure(bg=theme.PALETTE["bg"])
        except Exception:
            pass

    def _show_help_menu(self, anchor: tk.Widget) -> None:
        """Popup the Help actions anchored to the sidebar footer item. The old
        top menu bar (View / Preferences / Help) is gone — navigation lives in
        the sidebar, settings moved into Preferences, and this collects the
        remaining help/about actions in one place."""
        menu = tk.Menu(self.root, tearoff=0)
        menu.add_command(label=t("menu.how_it_works", "How it works / Quick tour"),
                         command=self._show_how_it_works)
        menu.add_command(label=t("menu.user_guide", "User Guide & Wiki"),
                         command=self._show_user_guide)
        menu.add_separator()
        menu.add_command(label=t("menu.check_updates", "Check for Updates…"),
                         command=self._check_for_updates)
        menu.add_command(label=t("menu.about", "About"), command=self._show_about)
        try:
            x = anchor.winfo_rootx()
            y = anchor.winfo_rooty() + anchor.winfo_height()
            menu.tk_popup(x, y)
        finally:
            menu.grab_release()

    def _build_notebook(self) -> None:
        from app.ui import theme
        p = theme.PALETTE

        body = tk.Frame(self.root, bg=p["bg"])
        body.pack(fill=tk.BOTH, expand=True)

        # Left navigation rail. The old 9-tab strip truncated every label on
        # normal window widths; a grouped sidebar keeps full names readable and
        # scales as modes unlock.  Its width is fitted to the rendered labels
        # once the navigation is built (including the bold selected state).
        self._sidebar = tk.Frame(body, bg=p["nav_bg"], width=232)
        self._sidebar.pack(side=tk.LEFT, fill=tk.Y)
        self._sidebar.pack_propagate(False)

        brand = tk.Frame(self._sidebar, bg=p["nav_bg"])
        brand.pack(fill=tk.X, padx=14, pady=(16, 12))
        logo = tk.Label(brand, text="⚕", font=theme.font(14, "bold"),
                        bg=p["primary_bright"], fg="#ffffff", padx=7, pady=2)
        logo.pack(side=tk.LEFT)
        self._brand_logo = logo
        brand_text = tk.Frame(brand, bg=p["nav_bg"])
        brand_text.pack(side=tk.LEFT, padx=(9, 0))
        self._brand_title = tk.Label(
            brand_text, text=config.APP_TITLE, font=theme.font(12, "bold"),
            bg=p["nav_bg"], fg="#ffffff", anchor="w",
        )
        self._brand_title.pack(anchor="w")
        self._brand_tagline = tk.Label(
            brand_text, text=t("nav.tagline", "Medical English practice"),
            font=theme.font(8), bg=p["nav_bg"], fg=p["nav_muted"], anchor="w",
        )
        self._brand_tagline.pack(anchor="w")
        tk.Frame(self._sidebar, bg=p["nav_hover"], height=1).pack(fill=tk.X)

        self._nav_area = tk.Frame(self._sidebar, bg=p["nav_bg"])
        self._nav_area.pack(fill=tk.BOTH, expand=True)

        self._nav_footer = tk.Frame(self._sidebar, bg=p["nav_bg"])
        self._nav_footer.pack(fill=tk.X, side=tk.BOTTOM)

        content = tk.Frame(body, bg=p["bg"])
        content.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        self.notebook = ttk.Notebook(content, style="Hidden.TNotebook")
        self.notebook.pack(fill=tk.BOTH, expand=True)
        self._nav_items: dict[str, tuple[tk.Frame, tk.Label]] = {}
        self.notebook.bind("<<NotebookTabChanged>>", self._sync_nav_selection,
                           add="+")

        from app.ui.encounter_tab import EncounterTab
        from app.ui.interview_tab import InterviewTab
        from app.ui.custom_tab import CustomTab
        from app.ui.lounge_tab import LoungeTab
        from app.ui.survival_tab import SurvivalTab
        from app.ui.teachback_tab import TeachbackTab
        from app.ui.history_tab import HistoryTab
        from app.ui.dashboard_tab import DashboardTab
        from app.ui.exam_tab import ExamTab

        self.encounter_tab = EncounterTab(self.notebook, dev_mode=self.dev_mode)
        self.exam_tab = ExamTab(self.notebook, dev_mode=self.dev_mode)
        self.teachback_tab = TeachbackTab(self.notebook, dev_mode=self.dev_mode)
        self.interview_tab = InterviewTab(self.notebook, dev_mode=self.dev_mode)
        self.lounge_tab = LoungeTab(self.notebook, dev_mode=self.dev_mode)
        self.survival_tab = SurvivalTab(self.notebook, dev_mode=self.dev_mode)
        self.custom_tab = CustomTab(self.notebook, dev_mode=self.dev_mode)
        self.history_tab = HistoryTab(self.notebook, on_present=self._start_presentation)

        # Inject history refresh callback into all session tabs so the History
        # tab updates automatically whenever a Feedback window is closed. We also
        # reveal the advanced practice modes the first time a session completes.
        for tab in (self.encounter_tab, self.exam_tab, self.teachback_tab,
                    self.interview_tab, self.lounge_tab, self.survival_tab,
                    self.custom_tab):
            tab._on_feedback_close = self._after_session_analyzed
        self.dashboard_tab = DashboardTab(
            self.notebook,
            on_start_review=self._launch_review_from_dashboard,
            on_open_error_tracker=self._open_error_tracker,
            on_start_today_session=self._start_today_session,
            on_pick_other=self._go_to_encounter,
            on_start_skill=self._start_roadmap_skill,
            on_unlock_modes=self._manual_unlock_modes,
        )

        # Progressive disclosure: a brand-new user sees only the core tabs
        # (Dashboard · Patient Encounter · Survival English · Session History).
        # The remaining
        # practice modes unlock automatically after the first completed session,
        # so the first screen is calm rather than a wall of eight tabs. No
        # feature is removed — hidden tabs are still fully built and revealed in
        # their canonical order. ``core=True`` marks the always-visible tabs.
        self._tab_specs = [
            (self.dashboard_tab.frame, t("tab.dashboard", "Dashboard"), True),
            (self.exam_tab.frame, t("tab.exam", "Exam & Diagnostic"), False),
            # This surface also hosts the first non-clinical conversation, but
            # the tab is labeled for its primary use case.
            (self.encounter_tab.frame,
             t("tab.encounter", "Patient Encounter"), True),
            (self.teachback_tab.frame, t("tab.teachback", "Lecture Teach-back"), False),
            (self.interview_tab.frame, t("tab.interview", "Residency Interview"), False),
            (self.lounge_tab.frame, t("tab.lounge", "Free English Lounge"), False),
            # Everyday speaking/listening is a primary use case, not an
            # advanced medical mode. Keep it discoverable from first launch.
            (self.survival_tab.frame, t("tab.survival", "Survival English"), True),
            (self.custom_tab.frame, t("tab.custom", "Custom Scenario"), False),
            (self.history_tab.frame, t("tab.history", "Session History"), True),
        ]
        # Sidebar grouping: Home on top, then practice modes (encounter first —
        # it's the primary surface), then review/history. Visibility per item
        # still follows the core/unlocked flags in _tab_specs. Icons are BMP
        # glyphs that render monochrome on both DejaVu (Linux) and Segoe UI
        # Symbol (Windows) — verified by rendering, not assumed.
        self._nav_sections = [
            (None, [self.dashboard_tab.frame]),
            (t("nav.practice", "PRACTICE"), [
                self.encounter_tab.frame,
                self.exam_tab.frame,
                self.teachback_tab.frame,
                self.interview_tab.frame,
                self.lounge_tab.frame,
                self.survival_tab.frame,
                self.custom_tab.frame,
            ]),
            (t("nav.progress", "PROGRESS"), [self.history_tab.frame]),
        ]
        self._nav_icons = {
            str(self.dashboard_tab.frame): "⌂",
            str(self.encounter_tab.frame): "⚕",
            str(self.exam_tab.frame): "⏱",
            str(self.teachback_tab.frame): "🎓",
            str(self.interview_tab.frame): "💼",
            str(self.lounge_tab.frame): "☕",
            str(self.survival_tab.frame): "✈",
            str(self.custom_tab.frame): "✎",
            str(self.history_tab.frame): "📈",
        }
        from app.db.queries import get_total_sessions_analyzed
        self._advanced_unlocked = (
            get_setting("modes_unlocked", "false") == "true"
            or get_total_sessions_analyzed() > 0
        )
        self._render_tabs()

    def _render_tabs(self) -> None:
        """Show core tabs always and advanced tabs once unlocked, each in its
        canonical position. Idempotent — safe to call on unlock.

        tkinter's notebook.insert() can only reorder *existing* children; it
        raises "Slave index N out of bounds" when used to add a brand-new tab
        into an empty (or partially filled) notebook.  We therefore use add()
        to attach new tabs and then insert() to slide them into the correct
        slot among the already-visible tabs.
        """
        visible_index = 0
        existing = set(self.notebook.tabs())
        for frame, label, core in self._tab_specs:
            show = core or self._advanced_unlocked
            present = str(frame) in existing
            if show:
                if not present:
                    # Add the tab first (appended at the end), then move it
                    # into the desired position if needed.
                    self.notebook.add(frame, text=label)
                    current_tabs = self.notebook.tabs()
                    current_pos = list(current_tabs).index(str(frame))
                    if current_pos != visible_index:
                        self.notebook.insert(visible_index, frame)
                visible_index += 1
            elif present:
                self.notebook.forget(frame)
        self._rebuild_sidebar_nav()

    # ── Sidebar navigation ─────────────────────────────────────────────────────

    def _rebuild_sidebar_nav(self) -> None:
        """(Re)build the sidebar items to mirror the currently visible tabs.
        Idempotent — called whenever the visible tab set changes."""
        from app.ui import theme
        p = theme.PALETTE
        for child in self._nav_area.winfo_children():
            child.destroy()
        for child in self._nav_footer.winfo_children():
            child.destroy()
        self._nav_items.clear()

        labels = {str(frame): label for frame, label, _core in self._tab_specs}
        visible = set(self.notebook.tabs())

        for section, frames in self._nav_sections:
            section_frames = [f for f in frames if str(f) in visible]
            if not section_frames:
                continue
            if section:
                tk.Label(self._nav_area, text=section, font=theme.font(8, "bold"),
                         bg=p["nav_bg"], fg=p["nav_muted"], anchor="w").pack(
                    fill=tk.X, padx=16, pady=(14, 3))
            for frame in section_frames:
                self._add_nav_item(str(frame), labels.get(str(frame), "?"))

        if not self._advanced_unlocked:
            more = tk.Label(self._nav_footer,
                            text=t("nav.show_all", "＋  Show all modes"),
                            font=theme.font(9, "bold"), bg=p["nav_bg"],
                            fg=p["nav_muted"], cursor="hand2", anchor="w",
                            padx=16, pady=6)
            more.pack(fill=tk.X)
            more.bind("<Button-1>", lambda e: self._manual_unlock_modes())
            self._nav_hover_muted(more)

        # Utility actions replace the removed top menu bar: My Mistakes (the
        # error tracker), Preferences (now also home to accessibility), and a
        # Help popup (tour / guide / updates / about).
        tk.Frame(self._nav_footer, bg=p["nav_hover"], height=1).pack(
            fill=tk.X, pady=(6, 0))
        self._add_footer_action("★", t("nav.my_mistakes", "My Mistakes"),
                                self._open_error_tracker)
        self._add_footer_action("⚙", t("nav.preferences", "Preferences"),
                                self._show_preferences)
        help_item = self._add_footer_action(
            "?", t("nav.help", "Help"), None)
        help_item.bind("<Button-1>",
                       lambda e, w=help_item: self._show_help_menu(w))
        for child in help_item.winfo_children():
            child.bind("<Button-1>",
                       lambda e, w=help_item: self._show_help_menu(w))

        if self.dev_mode:
            tk.Label(self._nav_footer, text="DEV MODE", font=theme.font(8, "bold"),
                     bg=p["nav_bg"], fg=p["accent"], anchor="w").pack(
                fill=tk.X, padx=16, pady=(6, 10))
        else:
            tk.Frame(self._nav_footer, bg=p["nav_bg"], height=8).pack(fill=tk.X)

        self._sync_nav_selection()
        self._fit_sidebar_to_navigation()

    def _fit_sidebar_to_navigation(self) -> None:
        """Size the sidebar from its rendered navigation text.

        A selected item uses a bold font, which can be wider than the same
        idle label.  Measure both variants so the rail adapts to translated
        text, font substitutions, and DPI instead of relying on a magic width.
        The brand block is included as well. Very long labels wrap rather than
        consuming the entire app window.
        """
        from app.ui import theme

        # A comfortable baseline for the logo + app name.  The measured value
        # below can still grow this for translated or larger text.
        minimum_width = 280
        maximum_width = 360
        indicator_width = 3
        horizontal_padding = 26  # 13 px on each side of a navigation label.
        normal_font = tkfont.Font(root=self.root, font=theme.font(10))
        selected_font = tkfont.Font(root=self.root, font=theme.font(10, "bold"))

        required_width = minimum_width
        for _frame_id, (_item, text, indicator) in self._nav_items.items():
            label_width = max(
                normal_font.measure(text.cget("text")),
                selected_font.measure(text.cget("text")),
            )
            required_width = max(
                required_width,
                int(indicator.cget("width")) + horizontal_padding + label_width,
            )

        # ``brand`` is packed with 14 px on either side. Measure its children
        # directly: a packed frame's requested width can already be constrained
        # by the old sidebar width before the first layout pass.
        logo_font = tkfont.Font(root=self.root, font=self._brand_logo.cget("font"))
        title_font = tkfont.Font(root=self.root, font=self._brand_title.cget("font"))
        tagline_font = tkfont.Font(root=self.root, font=self._brand_tagline.cget("font"))
        logo_width = logo_font.measure(self._brand_logo.cget("text")) + 14
        brand_text_width = max(
            title_font.measure(self._brand_title.cget("text")),
            tagline_font.measure(self._brand_tagline.cget("text")),
        )
        # Font.measure can undershoot a label's requested width by a few pixels
        # on Windows at fractional DPI scaling. Keep a small metrics cushion so
        # the final letter in the product name never clips on 125%/150% screens.
        brand_metrics_cushion = 16
        required_width = max(
            required_width,
            28 + logo_width + 9 + brand_text_width + brand_metrics_cushion,
        )

        sidebar_width = min(required_width, maximum_width)
        self._sidebar.config(width=sidebar_width)

        # At the upper limit, preserve the complete label over multiple lines
        # instead of silently clipping it.
        wrap_width = max(1, sidebar_width - indicator_width - horizontal_padding)
        for _frame_id, (_item, text, _indicator) in self._nav_items.items():
            text.config(wraplength=wrap_width, justify=tk.LEFT)

    def _nav_hover_muted(self, label: tk.Label) -> None:
        from app.ui import theme
        p = theme.PALETTE
        label.bind("<Enter>", lambda e: label.config(bg=p["nav_hover"]))
        label.bind("<Leave>", lambda e: label.config(bg=p["nav_bg"]))

    def _add_footer_action(self, icon: str, label: str, command) -> tk.Frame:
        """A muted, icon-led action row pinned to the sidebar bottom. Returns
        the row frame so callers can bind a popup anchored to it."""
        from app.ui import theme
        p = theme.PALETTE
        item = tk.Frame(self._nav_footer, bg=p["nav_bg"], cursor="hand2")
        item.pack(fill=tk.X)
        text = tk.Label(item, text=f"{icon}  {label}", font=theme.font(9),
                        bg=p["nav_bg"], fg=p["nav_muted"], anchor="w",
                        padx=16, pady=6, cursor="hand2")
        text.pack(fill=tk.X)

        def _hover(on: bool):
            bg = p["nav_hover"] if on else p["nav_bg"]
            item.config(bg=bg)
            text.config(bg=bg, fg=p["nav_text"] if on else p["nav_muted"])

        for w in (item, text):
            w.bind("<Enter>", lambda e: _hover(True))
            w.bind("<Leave>", lambda e: _hover(False))
            if command is not None:
                w.bind("<Button-1>", lambda e: command())
        return item

    def _add_nav_item(self, frame_id: str, label: str) -> None:
        from app.ui import theme
        p = theme.PALETTE
        icon = self._nav_icons.get(frame_id, "")
        item = tk.Frame(self._nav_area, bg=p["nav_bg"], cursor="hand2")
        item.pack(fill=tk.X, pady=1)
        indicator = tk.Frame(item, bg=p["nav_bg"], width=3)
        indicator.pack(side=tk.LEFT, fill=tk.Y)
        text = tk.Label(item, text=f"{icon}  {label}" if icon else label,
                        font=theme.font(10), bg=p["nav_bg"],
                        fg=p["nav_text"], anchor="w", padx=13, pady=7,
                        cursor="hand2")
        text.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self._nav_items[frame_id] = (item, text, indicator)

        def _go(_e=None, fid=frame_id):
            try:
                self.notebook.select(fid)
            except Exception:
                pass

        def _hover(on: bool, fid=frame_id):
            if self.notebook.select() == fid:
                return
            bg = p["nav_hover"] if on else p["nav_bg"]
            it, tx, ind = self._nav_items.get(fid, (None, None, None))
            if it is not None:
                it.config(bg=bg)
                tx.config(bg=bg)
                ind.config(bg=bg)

        for w in (item, text):
            w.bind("<Button-1>", _go)
            w.bind("<Enter>", lambda e, h=_hover: h(True))
            w.bind("<Leave>", lambda e, h=_hover: h(False))

    def _sync_nav_selection(self, _event=None) -> None:
        from app.ui import theme
        p = theme.PALETTE
        try:
            current = self.notebook.select()
        except Exception:
            return
        if current == str(self.history_tab.frame):
            try:
                self.history_tab.activate()
            except Exception:
                pass
        for fid, (item, text, indicator) in self._nav_items.items():
            if fid == current:
                item.config(bg=p["nav_active"])
                text.config(bg=p["nav_active"], fg="#ffffff",
                            font=theme.font(10, "bold"))
                indicator.config(bg=p["accent"])
            else:
                item.config(bg=p["nav_bg"])
                text.config(bg=p["nav_bg"], fg=p["nav_text"],
                            font=theme.font(10))
                indicator.config(bg=p["nav_bg"])

    def _after_session_analyzed(self) -> None:
        """Called when a Feedback window closes: refresh History and, the first
        time, reveal the advanced practice modes and the full dashboard."""
        if not self._advanced_unlocked:
            self._advanced_unlocked = True
            set_setting("modes_unlocked", "true")
            self._render_tabs()
            try:
                self.dashboard_tab.refresh()
            except Exception:
                pass
        self.history_tab.refresh()
        # Milestone check rides on the same moment (the session just became
        # part of the lifetime totals). Best-effort by design.
        celebrated = False
        try:
            from app.ui import milestone_dialog
            celebrated = milestone_dialog.maybe_celebrate(self.root)
        except Exception:
            pass
        # D1 hook: once per day, after the day's first analyzed session, name
        # the streak just secured and tomorrow's mission. Skipped whenever a
        # milestone celebration already owns this moment.
        try:
            from app.ui import tomorrow_toast
            self.root.after(
                800,
                lambda: tomorrow_toast.maybe_show(
                    self.root, milestone_shown=celebrated, dev_mode=self.dev_mode
                ),
            )
        except Exception:
            pass

    def _manual_unlock_modes(self) -> None:
        """Reveal all practice modes immediately — one-click opt-in for power users."""
        if not self._advanced_unlocked:
            self._advanced_unlocked = True
            set_setting("modes_unlocked", "true")
            self._render_tabs()
            try:
                self.dashboard_tab.refresh()
            except Exception:
                pass

    def _open_error_tracker(self) -> None:
        from app.ui.error_tracker_window import ErrorTrackerWindow
        ErrorTrackerWindow(self.root)

    def _go_to_encounter(self) -> None:
        """Switch to Patient Encounter tab (no pre-selection)."""
        self._select_tab(self.encounter_tab)

    def _select_tab(self, tab) -> None:
        """Select a notebook tab by its object — language-independent.

        Selecting by frame (rather than matching the visible label) keeps
        navigation working when tab labels are translated by the UI language.
        If a not-yet-unlocked advanced tab is targeted (e.g. a roadmap card
        routes to Interview), reveal the advanced tabs first so the jump works.
        """
        try:
            if not self._advanced_unlocked and str(tab.frame) not in self.notebook.tabs():
                self._advanced_unlocked = True
                set_setting("modes_unlocked", "true")
                self._render_tabs()
            self.notebook.select(tab.frame)
        except Exception:
            pass

    def _start_today_session(self, rec: dict) -> None:
        """Launch the recommended session from the dashboard card."""
        route = rec.get("route") or {}
        if route.get("tab") == "exam":
            if hasattr(self.exam_tab, "select_scenario"):
                self.exam_tab.select_scenario(route.get("kind"), route.get("scenario_id"))
            self._select_tab(self.exam_tab)
            return
        if route.get("tab") == "encounter":
            if route.get("action") == "review":
                self.encounter_tab._start_review()
                self._go_to_encounter()
            else:
                self.encounter_tab.select_case(route.get("system", "foundations"), route.get("case_id"))
                self._go_to_encounter()
                # Auto-start only for a brand-new user's very first case, so the
                # one click carries all the way in. Returning users keep the
                # familiar flow: the case is selected and they press ● Start
                # themselves when ready (e.g. after tweaking Advanced options).
                from app.db.queries import get_total_sessions_analyzed
                if get_total_sessions_analyzed() == 0:
                    self.root.after(200, self.encounter_tab.start_session_if_ready)
            return
        if route.get("tab") == "interview":
            category = route.get("category")
            if category and hasattr(self.interview_tab, "set_category"):
                self.interview_tab.set_category(category)
            self._select_tab(self.interview_tab)
            return
        priority = rec.get("priority", "freestyle")
        if priority == "srs_review":
            self.encounter_tab._start_review()
        else:
            focus_system = rec.get("focus_system")
            if focus_system:
                self.encounter_tab.set_system(focus_system)
        self._go_to_encounter()

    def _launch_review_from_dashboard(self) -> None:
        """Called by dashboard CTA — trigger My Mistakes in encounter tab."""
        self.encounter_tab._start_review()
        self._go_to_encounter()

    def _start_roadmap_skill(self, card: dict) -> None:
        """Route a roadmap card to the relevant practice surface."""
        route = (card or {}).get("route") or {}
        tab = route.get("tab", "encounter")
        if tab == "encounter":
            if route.get("action") == "review":
                self.encounter_tab._start_review()
            else:
                system = route.get("system") or "foundations"
                case_id = route.get("case_id")
                if hasattr(self.encounter_tab, "select_case"):
                    self.encounter_tab.select_case(system, case_id)
                else:
                    self.encounter_tab.set_system(system)
            self._go_to_encounter()
        elif tab == "interview":
            category = route.get("category")
            if category and hasattr(self.interview_tab, "set_category"):
                self.interview_tab.set_category(category)
            self._select_tab(self.interview_tab)
        elif tab == "teachback":
            self._select_tab(self.teachback_tab)
        elif tab == "lounge":
            self._select_tab(self.lounge_tab)
        elif tab == "survival":
            self._select_tab(self.survival_tab)
        elif tab == "exam":
            if hasattr(self.exam_tab, "select_scenario"):
                self.exam_tab.select_scenario(route.get("kind"), route.get("scenario_id"))
            self._select_tab(self.exam_tab)
        else:
            self._go_to_encounter()

    def _needs_onboarding(self) -> bool:
        """Return whether setup is needed, preserving the legacy-user bypass."""
        from app.db.queries import get_total_sessions_analyzed
        if get_setting("onboarding_complete") == "true":
            return False
        if get_total_sessions_analyzed() > 0:
            # Already has sessions — mark complete silently
            set_setting("onboarding_complete", "true")
            return False
        return True

    def _show_onboarding(self) -> None:
        """Open first-run setup while the still-empty main root stays hidden."""
        from app.ui.onboarding_window import OnboardingWindow
        OnboardingWindow(
            self.root,
            on_complete=self._on_onboarding_complete,
            on_cancel=self._on_onboarding_cancel,
        )

    def _on_onboarding_cancel(self) -> None:
        """Exit without completing setup or creating the main application UI."""
        self.root.destroy()

    def _on_onboarding_complete(self) -> None:
        """Build the localized UI, then reveal the correct first destination.

        Live-key users land on Dashboard. Demo users are prepared on the gentle
        warm-up encounter before the root is shown, so no Dashboard frame flashes
        between the wizard and their first session.
        """
        try:
            from app.db.queries import get_total_sessions_analyzed
            first_demo = (
                get_setting("voice_backend") == "demo"
                and get_total_sessions_analyzed() == 0
            )
        except Exception:
            first_demo = False

        self._build_app_ui()
        if first_demo:
            self.encounter_tab.select_case("foundations", "warmup_chat")
            self._select_tab(self.encounter_tab)
            self.root.deiconify()
            self.root.after_idle(self._auto_start_first_demo)
            return

        self._select_tab(self.dashboard_tab)
        try:
            self.dashboard_tab.refresh()
        except Exception:
            pass
        self.root.deiconify()

    def _auto_start_first_demo(self) -> None:
        """Best-effort: start the warm-up already selected during onboarding."""
        try:
            if not getattr(self.encounter_tab, "_running", False):
                self.encounter_tab.start_session_if_ready()
        except Exception as exc:
            # Keep the manual Start fallback visible and leave an actionable
            # inline message instead of stranding the learner on a silent idle
            # screen. The error payload contains only type + source location.
            try:
                from app import telemetry
                telemetry.track_error("first_demo_auto_start", exc)
            except Exception:
                pass
            try:
                from app.db.database import log_event
                log_event(
                    "ERROR",
                    f"first_demo_auto_start_failed:{type(exc).__name__}",
                    session_id=getattr(self.encounter_tab, "_session_id", None),
                )
            except Exception:
                pass
            try:
                self.encounter_tab.recover_failed_start()
                self.encounter_tab._append_system_message(t(
                    "session.auto_start_failed",
                    "The warm-up did not start automatically. Click Start to try again.",
                ))
            except Exception:
                pass

    def _start_presentation(self, session: dict) -> None:
        """Load a 'present this case to the attending' session into the
        encounter tab and bring that tab to the front."""
        from app.analysis.presentation_builder import (
            build_presentation_case, build_presentation_eval,
        )
        case = build_presentation_case(session)
        if case is None:
            messagebox.showinfo(t("history.present_title", "Present Case"), t("history.present_cant", "This session can't be presented."))
            return
        self.encounter_tab.load_presentation(case, build_presentation_eval())
        self.notebook.select(self.encounter_tab.frame)

    # ── Sidebar / footer actions ────────────────────────────────────────────

    def _show_preferences(self) -> None:
        from app.ui.preferences_window import PreferencesWindow
        PreferencesWindow(
            self.root,
            on_language_changed=self.encounter_tab.reload_cases,
            on_appearance_changed=self._apply_theme,
        )

    def _export_anki(self) -> None:
        selected = getattr(self.history_tab, "get_selected_sessions", lambda: [])()
        if not selected:
            messagebox.showinfo(t("export.anki_title", "Export Anki"), t("export.anki_select_hist", "Select one or more sessions in Session History first."))
            return
        from tkinter import filedialog
        from app.export.anki_exporter import export_sessions_to_apkg
        path = filedialog.asksaveasfilename(
            defaultextension=".apkg",
            filetypes=[("Anki Package", "*.apkg")],
            title="Save Anki Deck",
        )
        if path:
            saved = export_sessions_to_apkg(selected, path)
            if saved:
                messagebox.showinfo(t("export.anki_title", "Export Anki"), t("common.saved_to", "Saved: {path}", path=saved))
            else:
                messagebox.showinfo(t("export.anki_title", "Export Anki"), t("export.anki_none", "No Anki cards found in the selected session(s) — nothing exported."))

    def _export_docx(self) -> None:
        selected = getattr(self.history_tab, "get_selected_sessions", lambda: [])()
        if not selected:
            messagebox.showinfo(t("export.docx_title", "Export Docx"), t("export.docx_select_hist", "Select a session in Session History first."))
            return
        session = selected[0]
        from tkinter import filedialog
        from app.export.docx_exporter import generate_report, suggest_filename
        path = filedialog.asksaveasfilename(
            defaultextension=".docx",
            filetypes=[("Word Document", "*.docx")],
            initialfile=suggest_filename(session),
            title="Save Report",
        )
        if path:
            generate_report(session, path)
            messagebox.showinfo(t("export.docx_title", "Export Docx"), t("common.saved_to", "Saved: {path}", path=path))

    # ── Update checks (Phase 2 — no-op until config.GITHUB_REPO is set) ─────────

    def _auto_update_check(self) -> None:
        """Silent startup check: only speaks up if a newer release exists."""
        try:
            from app import updates
            updates.check_async(self._on_update_found_threadsafe)
        except Exception:
            pass

    def _on_update_found_threadsafe(self, info: dict) -> None:
        """Called from the updater's worker thread — bounce onto the main loop."""
        try:
            self.root.after(0, lambda: self._show_update_available(info))
        except Exception:
            pass

    def _show_update_available(self, info: dict) -> None:
        import webbrowser
        version = info.get("version", "")
        url = info.get("url", "")
        if messagebox.askyesno(
            t("updates.available_title", "Update available"),
            t("updates.available_body",
              "A newer version ({version}) of MedVoiceTrainer is available.\n\n"
              "Open the download page now?", version=version),
        ) and url:
            webbrowser.open(url)

    def _check_for_updates(self) -> None:
        """Manual Help → Check for Updates: always gives the user a clear answer."""
        from app import updates
        if not updates.is_configured():
            messagebox.showinfo(
                t("updates.title", "Check for Updates"),
                t("updates.not_enabled",
                  "Automatic update checking will be available in the public "
                  "release of MedVoiceTrainer."),
            )
            return

        def _report(info):
            self.root.after(0, lambda: self._show_update_available(info))

        # Run the same async check; if nothing newer comes back, reassure the user.
        import threading

        def _run():
            latest = updates._fetch_latest()
            if latest and updates.is_newer(latest["version"], config.APP_VERSION):
                _report(latest)
            else:
                self.root.after(0, lambda: messagebox.showinfo(
                    t("updates.title", "Check for Updates"),
                    t("updates.up_to_date",
                      "You're on the latest version ({version}).",
                      version=config.APP_VERSION),
                ))

        threading.Thread(target=_run, name="manual-update-check", daemon=True).start()

    def _show_how_it_works(self) -> None:
        """Re-openable quick tour — the one-time onboarding is gone after first
        run, so this keeps the workflow + practice modes always reachable."""
        from app.ui import coach
        coach.how_it_works(self.root)

    def _show_user_guide(self) -> None:
        """Launch the comprehensive in-app Help Wiki / User Guide viewer."""
        from app.ui.help_window import HelpWikiWindow
        HelpWikiWindow(self.root)

    def _show_about(self) -> None:
        messagebox.showinfo(
            t("about.title", "About MedVoiceTrainer"),
            t(
                "about.body",
                "MedVoiceTrainer\n\nMedical English speaking practice for IMGs.\n\n"
                "Modes: Patient Encounter · Residency Interview · Custom Scenario\n"
                "Voice AI: Gemini Live · OpenAI Realtime\n"
                "Analysis: Claude API\n\nVersion {version}",
                version=config.APP_VERSION,
            ),
        )

    def _on_quit(self) -> None:
        geom = self.root.geometry()
        set_setting("window_geometry", geom)
        try:
            from app import telemetry
            telemetry.flush()
        except Exception:
            pass
        self.root.destroy()

    def run(self) -> None:
        self.root.protocol("WM_DELETE_WINDOW", self._on_quit)
        self.root.mainloop()
