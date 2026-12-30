"""스테이션 — the Korean CPX home tab (Android `KmleCpxHomeScreen` and its overlays).

On Android the station picker, the problem sheet, the live station, the result
card, the mock-exam circuit, 공부하기, 기본진료술기 and peer mode are full-screen
layers stacked over one tab. Here they are pages of one notebook tab: exactly
one is shown at a time (`show`), and the sidebar keeps 스테이션 selected for all
of them.

The picker itself is laid out for a desktop window rather than a phone column:
the learner's numbers and the ways in (mock exam, study, untried items) sit in a
fixed left column, and the station / case library is a table that takes
the rest of the width — the library has over a thousand cases, which a column of
cards cannot show.
"""
from __future__ import annotations

import tkinter as tk
import webbrowser
from tkinter import messagebox, ttk
from typing import Callable, Optional

from app.analysis import kmle_cpx, kmle_session
from app.db import kmle_queries
from app.ui import kmle_common as kc
from app.ui import kmle_grading, theme
from app.ui.kmle_mock_screen import KmleMockView
from app.ui.kmle_osce_screen import KmleOsceView
from app.ui.kmle_peer_screen import KmlePeerView
from app.ui.kmle_result_view import KmleResultView
from app.ui.kmle_station import KmleProblemSheetDialog, KmleStationSession
from app.ui.kmle_study_screen import KmleStudyView
from app.ui.widgets import ScrollableFrame, SegmentedControl

AI_STUDIO_URL = "https://aistudio.google.com/apikey"
HERO_BODY = (
    "증상이나 케이스를 고르면 국시 형식의 문제지를 보여 드려요. 표준화 환자와 한국어로 병력청취, 신체진찰, "
    "설명까지 진행하면 체크리스트, 환자-의사 관계(PPI), 의학 내용으로 채점합니다. 병력청취만 연습할 수도 있어요."
)
FREE_START_BODY = (
    "이 앱은 무료이고 광고가 없어요. AI 환자와 채점은 본인의 Gemini API 키로 돌아가는데, "
    "Google AI Studio의 무료 키로 비용 없이 연습할 수 있어요."
)
FREE_START_STEPS = (
    "1. aistudio.google.com 에 Google 계정으로 로그인\n2. 'Get API key' → 'Create API key'\n"
    "3. 키를 복사해 설정 → API 키에 붙여넣기"
)
FREE_START_PRIVACY = (
    "무료 등급에서는 Google이 대화를 서비스 개선에 쓸 수 있어요. 실제 환자 정보나 개인 정보는 말하지 마세요. "
    "키 없이도 '공부하기'는 쓸 수 있어요."
)
MOCK_BODY = (
    "국시처럼 서로 다른 임상표현 스테이션을 연달아 봅니다. 12분 자동 종료, 힌트 없음, 결과는 마지막에 한꺼번에."
)
GRADE_FAILED = (
    "채점하지 못했어요. 대화는 저장됐으니 '기록'에서 '채점하기'를 눌러 다시 채점할 수 있어요."
)

PAGES = ("home", "station", "result", "mock", "study", "osce", "peer")


class KmleHomeTab:
    def __init__(
        self,
        notebook: ttk.Notebook,
        dev_mode: bool = False,
        *,
        on_open_history: Optional[Callable[[], None]] = None,
        on_open_settings: Optional[Callable[[], None]] = None,
        on_records_changed: Optional[Callable[[], None]] = None,
        on_change_experience: Optional[Callable[[], None]] = None,
        peer_recorder=None,
    ) -> None:
        p = theme.PALETTE
        self.frame = tk.Frame(notebook, bg=p["bg"])
        self.dev_mode = dev_mode
        self._on_open_history = on_open_history
        self._on_open_settings = on_open_settings
        self._on_records_changed = on_records_changed
        self._on_change_experience = on_change_experience

        self.mock: Optional[kmle_session.KmleMockExam] = None
        self.mock_preparing = False
        self.preparing: Optional[str] = None
        self.sheet_dialog: Optional[KmleProblemSheetDialog] = None
        self.page = ""
        self.browse_all = False
        self.presentations: list[kmle_cpx.Presentation] = []
        self.pool_sizes: dict[str, int] = {}
        self.case_rows: Optional[list[kmle_session.KmleCaseRow]] = None
        self.sessions: list[dict] = []
        self.coverage: Optional[kmle_session.OfficialCoverage] = None
        self._latest_scores: dict[str, int] = {}
        self._result_return = "home"
        self._osce_return = "home"
        self._stale = True
        self._pool_sizes_requested = False

        self._pages: dict[str, tk.Frame] = {name: tk.Frame(self.frame, bg=p["bg"]) for name in PAGES}
        self._build_home(self._pages["home"])
        self.station = KmleStationSession(
            self._pages["station"], dev_mode=dev_mode,
            on_finished=self._on_station_finished, on_closed=self._on_station_closed,
            in_mock_circuit=lambda case_json: kmle_session.in_mock_circuit(case_json, self.mock),
            on_open_settings=on_open_settings,
        )
        self.result_view = KmleResultView(
            self._pages["result"], on_close=self._close_result, on_override=self._override,
            on_grade=self._regrade_result,
        )
        self.result_view.pack(fill=tk.BOTH, expand=True)
        self.mock_view = KmleMockView(
            self._pages["mock"], on_enter=self.start_station, on_abandon=self.abandon_mock,
            on_open_result=lambda session_id: self.open_result(session_id, return_to="mock"),
        )
        self.mock_view.pack(fill=tk.BOTH, expand=True)
        self.study_view = KmleStudyView(
            self._pages["study"], on_close=lambda: self.show("home"),
            on_practice=self.open_presentation, on_open_osce=lambda: self.open_osce("study"),
        )
        self.study_view.pack(fill=tk.BOTH, expand=True)
        self.osce_view = KmleOsceView(self._pages["osce"], on_close=lambda: self.show(self._osce_return))
        self.osce_view.pack(fill=tk.BOTH, expand=True)
        self.peer_view = KmlePeerView(
            self._pages["peer"], dev_mode=dev_mode, on_close=lambda: self.show("home"),
            on_graded=self._on_peer_graded, recorder=peer_recorder,
        )
        self.peer_view.pack(fill=tk.BOTH, expand=True)

        self._load_library()
        self.show("home")
        notebook.bind("<<NotebookTabChanged>>", self._on_tab_changed, add="+")

    # ── pages ────────────────────────────────────────────────────────────────

    def show(self, name: str) -> None:
        if name == "home" and kmle_session.is_mock_running(self.mock):
            # A circuit in progress owns the tab until it is finished or abandoned.
            name = "mock"
        for key, frame in self._pages.items():
            if key == name:
                if not kc.packed(frame):
                    frame.pack(fill=tk.BOTH, expand=True)
            else:
                frame.pack_forget()
        self.page = name
        if name == "home":
            self.refresh()
        elif name == "mock":
            self.mock_view.render(self.mock, kmle_queries.list_sessions())
        elif name == "study":
            self.study_view.refresh(self._records())
        elif name == "osce":
            self.osce_view.refresh()

    def _on_tab_changed(self, event) -> None:
        try:
            if event.widget.select() == str(self.frame):
                self.ensure_library()
                if self.page == "home":
                    self.refresh()
        except Exception:
            pass

    def mark_stale(self) -> None:
        """Another screen changed the CPX records; redraw the numbers when home is next shown."""
        self._stale = True
        if self.page == "home":
            self.refresh()

    # ── home: build ──────────────────────────────────────────────────────────

    def _build_home(self, page: tk.Frame) -> None:
        p = theme.PALETTE
        left_wrap = tk.Frame(page, bg=p["bg"], width=kc.px(page, 300))
        left_wrap.pack(side=tk.LEFT, fill=tk.Y, padx=(16, 0), pady=14)
        left_wrap.pack_propagate(False)
        self._left = ScrollableFrame(left_wrap, bg=p["bg"])
        self._left.pack(fill=tk.BOTH, expand=True)

        right = tk.Frame(page, bg=p["bg"])
        right.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=16, pady=14)
        top = tk.Frame(right, bg=p["bg"])
        top.pack(fill=tk.X, pady=(0, 8))
        self._view_switch = SegmentedControl(top, ["증상별", "전체 케이스"],
                                             command=self._on_view_switch, bg=p["bg"])
        self._view_switch.pack(side=tk.LEFT)
        self._query_var = tk.StringVar()
        self._query_var.trace_add("write", lambda *_: self._fill_tree())
        entry = ttk.Entry(top, textvariable=self._query_var, width=28)
        entry.pack(side=tk.RIGHT)
        tk.Label(top, text="증상, 진료과, 나이로 찾기", font=theme.font(9), bg=p["bg"],
                 fg=p["text_muted"]).pack(side=tk.RIGHT, padx=(0, 8))

        bottom = tk.Frame(right, bg=p["bg"])
        bottom.pack(side=tk.BOTTOM, fill=tk.X, pady=(8, 0))
        self._open_button = ttk.Button(bottom, text="문제지 보기", style=theme.PRIMARY_BUTTON,
                                       command=self.open_selected, state=tk.DISABLED)
        self._open_button.pack(side=tk.RIGHT)
        self._count_label = tk.Label(bottom, text="", font=theme.font(9), bg=p["bg"],
                                     fg=p["text_muted"], anchor="w")
        self._count_label.pack(side=tk.LEFT)

        tree_frame = tk.Frame(right, bg=p["bg"])
        tree_frame.pack(fill=tk.BOTH, expand=True)
        self.tree = ttk.Treeview(tree_frame, columns=("detail", "extra", "score"),
                                 selectmode="browse")
        scroll = ttk.Scrollbar(tree_frame, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.tree.pack(fill=tk.BOTH, expand=True)
        px = lambda value: kc.px(page, value)  # noqa: E731
        self.tree.column("#0", width=px(230), minwidth=px(160), stretch=True)
        self.tree.column("detail", width=px(230), minwidth=px(110), stretch=True)
        self.tree.column("extra", width=px(64), minwidth=px(56), stretch=False, anchor="center")
        self.tree.column("score", width=px(84), minwidth=px(76), stretch=False, anchor="center")
        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select)
        self.tree.bind("<Double-1>", lambda _e: self.open_selected())
        self.tree.bind("<Return>", lambda _e: self.open_selected())

    def _render_left(self) -> None:
        p = theme.PALETTE
        host = self._left.scrollable_frame
        kc.clear(host)

        hero = kc.card(host, bg=p["brand_tint"], border=p["brand_tint"], pad=16)
        kc.text_label(hero, "⚕ CPX 연습 (한국어)", size=15, weight="bold")
        kc.text_label(hero, HERO_BODY, size=9, pady=(6, 10))
        stats = tk.Frame(hero, bg=p["brand_tint"])
        stats.pack(fill=tk.X, pady=(0, 10))
        coverage = self.coverage
        mean = kmle_session.recent_mean(self.sessions)
        blocks = [("연습한 스테이션", f"{len(self.sessions)}회"),
                  ("최근 10회 평균", f"{mean}점" if mean is not None else "—")]
        if coverage is not None and coverage.total:
            blocks.append(("국시 임상표현", f"{len(coverage.practiced)} / {coverage.total}"))
        self.stat_values: dict[str, str] = dict(blocks)
        for column, (label, value) in enumerate(blocks):
            stats.columnconfigure(column, weight=1)
            cell = tk.Frame(stats, bg=p["brand_tint"])
            cell.grid(row=0, column=column, sticky="w", padx=(0, 10))
            tk.Label(cell, text=label, font=theme.font(8), bg=p["brand_tint"], fg=p["text_muted"],
                     anchor="w").pack(anchor="w")
            tk.Label(cell, text=value, font=theme.font(12, "bold"), bg=p["brand_tint"], fg=p["text"],
                     anchor="w").pack(anchor="w")
        # Two rows: three Korean labels do not fit one line of this column.
        buttons = tk.Frame(hero, bg=p["brand_tint"])
        buttons.pack(fill=tk.X)
        buttons.columnconfigure(0, weight=1, uniform="hero")
        buttons.columnconfigure(1, weight=1, uniform="hero")
        ttk.Button(buttons, text="공부하기", command=lambda: self.show("study")).grid(
            row=0, column=0, sticky="ew", padx=(0, 3), pady=(0, 6))
        ttk.Button(buttons, text="기본진료술기", command=lambda: self.open_osce("home")).grid(
            row=0, column=1, sticky="ew", padx=(3, 0), pady=(0, 6))
        ttk.Button(buttons, text="채점 기록 보기", command=self._open_history).grid(
            row=1, column=0, columnspan=2, sticky="ew")
        untried = coverage.untried if coverage is not None else {}
        self.untried_button = None
        if untried:
            self.untried_button = ttk.Button(
                hero, text=f"안 해 본 임상표현 하기 ({len(untried)}개 남음)",
                style=theme.PRIMARY_BUTTON, command=self.open_untried)
            self.untried_button.pack(fill=tk.X, pady=(8, 0))

        from app import api_keys

        self.free_start_shown = not api_keys.active_key("gemini")
        if self.free_start_shown:
            ink = "#3e2723"
            body = kc.card(host, bg="#fff8e1", border="#ffb300", pad=16)
            kc.text_label(body, "무료로 시작하기", size=11, weight="bold", fg=ink)
            kc.text_label(body, FREE_START_BODY, size=9, fg=ink, pady=(4, 4))
            kc.text_label(body, FREE_START_STEPS, size=9, fg=ink, pady=(0, 4))
            kc.text_label(body, FREE_START_PRIVACY, size=8, fg="#5d4037", pady=(0, 8))
            row = tk.Frame(body, bg="#fff8e1")
            row.pack(fill=tk.X)
            ttk.Button(row, text="무료 키 만들기", style=theme.ACCENT_BUTTON,
                       command=lambda: webbrowser.open(AI_STUDIO_URL)).pack(side=tk.LEFT)
            ttk.Button(row, text="설정 열기", command=self._open_settings).pack(
                side=tk.LEFT, padx=(6, 0))

        body = kc.card(host, "실전 모의고사", pad=16)
        kc.text_label(body, MOCK_BODY, size=9, fg=p["text_muted"], pady=(0, 8))
        row = tk.Frame(body, bg=p["surface"])
        row.pack(fill=tk.X)
        state = tk.DISABLED if self.mock_preparing else tk.NORMAL
        ttk.Button(row, text="9개 스테이션", style=theme.PRIMARY_BUTTON, state=state,
                   command=lambda: self.start_mock_exam(9)).pack(side=tk.LEFT)
        ttk.Button(row, text="빠르게 3개", state=state,
                   command=lambda: self.start_mock_exam(3)).pack(side=tk.LEFT, padx=(6, 0))
        if self.mock_preparing:
            tk.Label(row, text="준비 중…", font=theme.font(9), bg=p["surface"],
                     fg=p["text_muted"]).pack(side=tk.LEFT, padx=(8, 0))

        if self._on_change_experience is not None:
            ttk.Button(host, text="영어 연습으로 돌아가기",
                       command=self._on_change_experience).pack(fill=tk.X, pady=(0, 10))

    # ── home: data ───────────────────────────────────────────────────────────

    def _load_library(self) -> None:
        self.presentations = kmle_cpx.load_presentations()
        self._fill_tree()

    def ensure_library(self) -> None:
        """Count each station's cases, once, the first time the track is actually used.

        The counts need the whole case library read (over a thousand files). The
        tab is built for every learner, so this waits until it is shown; the
        stations are usable meanwhile with their hand-picked counts.
        """
        if self._pool_sizes_requested:
            return
        self._pool_sizes_requested = True
        kc.run_in_background(self.frame, kmle_session.pool_sizes, self._on_pool_sizes)

    def _on_pool_sizes(self, sizes, error) -> None:
        if error is None and sizes:
            self.pool_sizes = dict(sizes)
            if not self.browse_all:
                self._fill_tree()

    def _records(self) -> list[dict]:
        return [row for row in kmle_queries.list_sessions() if kmle_session.is_record(row)]

    def refresh(self) -> None:
        """Re-read the CPX records and redraw the home page's numbers."""
        self._stale = False
        self.sessions = self._records()
        self.coverage = kmle_session.official_coverage(self.presentations, self.sessions)
        self._latest_scores = kmle_session.latest_score_by_presentation(self.sessions)
        self._render_left()
        self._fill_tree()

    def _on_view_switch(self, index: int) -> None:
        self.set_browse_all(index == 1)

    def set_browse_all(self, browse_all: bool) -> None:
        self.browse_all = browse_all
        self._view_switch.select(1 if browse_all else 0, invoke=False)
        if browse_all and self.case_rows is None:
            self._count_label.config(text="케이스를 불러오는 중…")
            self.tree.delete(*self.tree.get_children())
            kc.run_in_background(self.frame, kmle_session.load_case_rows, self._on_case_rows)
            return
        self._fill_tree()

    def _on_case_rows(self, rows, error) -> None:
        self.case_rows = list(rows or []) if error is None else []
        if self.browse_all:
            self._fill_tree()

    def _fill_tree(self) -> None:
        tree = getattr(self, "tree", None)
        if tree is None:
            return
        tree.delete(*tree.get_children())
        query = self._query_var.get().strip()
        if self.browse_all:
            self._fill_cases(query)
        else:
            self._fill_presentations(query)
        self._on_tree_select()

    def _fill_presentations(self, query: str) -> None:
        tree = self.tree
        tree.heading("#0", text="스테이션 (환자의 말)")
        tree.heading("detail", text="감별 범주")
        tree.heading("extra", text="증례")
        tree.heading("score", text="최근 점수")
        shown = 0
        groups: dict[str, str] = {}
        for presentation in self.presentations:
            labels = " · ".join(group.label for group in presentation.groups)
            if query and not any(query in text for text in (
                presentation.title, presentation.category, presentation.kmle_item, labels,
            )):
                continue
            if presentation.category not in groups:
                groups[presentation.category] = tree.insert(
                    "", tk.END, iid=f"g:{presentation.category}", text=presentation.category, open=True)
            count = self.pool_sizes.get(presentation.id, len(presentation.case_ids))
            score = self._latest_scores.get(presentation.id)
            tree.insert(groups[presentation.category], tk.END, iid=f"p:{presentation.id}",
                        text=presentation.title,
                        values=(labels, f"{count}개", f"{score}점" if score is not None else ""))
            shown += 1
        self._count_label.config(
            text=f"스테이션 {shown}개" if shown else "표시할 증상이 없습니다.")

    def _fill_cases(self, query: str) -> None:
        tree = self.tree
        tree.heading("#0", text="환자 · 온 이유")
        tree.heading("detail", text="스테이션")
        tree.heading("extra", text="난이도")
        tree.heading("score", text="연습")
        played = {row.get("case_id") for row in self.sessions if row.get("case_id")}
        rows = self.case_rows or []
        if query:
            rows = [
                row for row in rows
                if query in row.door_complaint or query in row.presentation_title
                or query in kmle_session.system_label(row.system)
                or query in kmle_cpx.patient_label(row.age, row.gender)
            ]
        by_system: dict[str, list[kmle_session.KmleCaseRow]] = {}
        for row in rows:
            by_system.setdefault(row.system, []).append(row)
        for system, group in by_system.items():
            parent = tree.insert("", tk.END, iid=f"g:{system}", open=bool(query),
                                 text=f"{kmle_session.system_label(system)} ({len(group)})")
            for row in group:
                tree.insert(
                    parent, tk.END, iid=f"c:{row.case_id}",
                    text=f"{kmle_cpx.patient_label(row.age, row.gender)} · {row.door_complaint}",
                    values=(row.presentation_title, kmle_session.difficulty_label(row.difficulty),
                            "연습함" if row.case_id in played else ""))
        self._count_label.config(text=f"{len(rows)}개 케이스 · 진단은 채점 후에 공개됩니다")

    def _on_tree_select(self, _event=None) -> None:
        selection = self.tree.selection()
        usable = bool(selection) and selection[0][:2] in ("p:", "c:")
        self._open_button.config(state=tk.NORMAL if usable and self.preparing is None else tk.DISABLED)

    # ── picking a station ────────────────────────────────────────────────────

    def open_selected(self) -> None:
        selection = self.tree.selection()
        if not selection:
            return
        iid = selection[0]
        if iid.startswith("p:"):
            presentation = next((p for p in self.presentations if p.id == iid[2:]), None)
            if presentation is not None:
                self.open_presentation(presentation)
        elif iid.startswith("c:"):
            row = next((r for r in (self.case_rows or []) if r.case_id == iid[2:]), None)
            if row is not None:
                self.open_case(row)

    def open_presentation(self, presentation: kmle_cpx.Presentation) -> None:
        """Draw a patient for a station and show the problem sheet (`preparePresentation`)."""
        self._prepare(
            presentation.id, presentation.title,
            lambda: kmle_session.prepare_session(presentation.id),
            retry=lambda: self.open_presentation(presentation),
        )

    def open_case(self, row: kmle_session.KmleCaseRow) -> None:
        self._prepare(row.case_id, row.presentation_title,
                      lambda: kmle_session.prepare_case(row.case_id), retry=None)

    def open_untried(self) -> None:
        if self.coverage is None:
            return
        station = kmle_session.pick_untried_station(self.coverage)
        if station is not None:
            self.open_presentation(station)

    def _prepare(self, key: str, title: str, load: Callable[[], Optional[kmle_session.KmleCpxLaunch]],
                 retry: Optional[Callable[[], None]]) -> None:
        if self.preparing is not None:
            return
        self.ensure_library()
        self.preparing = key
        self._on_tree_select()

        def done(launch, error) -> None:
            self.preparing = None
            self._on_tree_select()
            if error is not None or launch is None:
                messagebox.showerror("불러오기 실패", f"'{title}' 증례를 불러오지 못했습니다.",
                                     parent=self.frame.winfo_toplevel())
                return
            self.show_problem_sheet(title, launch, retry)

        kc.run_in_background(self.frame, load, done)

    def show_problem_sheet(self, title: str, launch: kmle_session.KmleCpxLaunch,
                           retry: Optional[Callable[[], None]] = None) -> KmleProblemSheetDialog:
        if self.sheet_dialog is not None:
            self.sheet_dialog.close()
        self.sheet_dialog = KmleProblemSheetDialog(
            self.frame, title, launch, on_start=self.start_station, on_peer=self.open_peer,
            on_another_patient=retry,
        )
        return self.sheet_dialog

    # ── the station ──────────────────────────────────────────────────────────

    def start_station(self, launch: kmle_session.KmleCpxLaunch) -> bool:
        """Enter the room (입실). False when the station did not start."""
        previous = "mock" if kmle_session.in_mock_circuit(launch.case_json, self.mock) else "home"
        self.show("station")
        started = self.station.start_station(launch)
        if not started and self.page == "station" and not self.station.grading:
            self.show(previous)
        return started

    def _on_station_closed(self, message: str) -> None:
        self.show("home")
        self._changed()
        if message:
            messagebox.showinfo("CPX", message, parent=self.frame.winfo_toplevel())

    def _on_station_finished(self, stored: kmle_grading.StationStored,
                             launch: kmle_session.KmleCpxLaunch) -> None:
        # A mock-exam station moves on to the next room; its card waits for the summary.
        self.mock, belonged = kmle_session.record_mock_station(self.mock, launch.case_json, stored.session_id)
        self._changed()
        if belonged:
            self.show("mock")
            return
        if stored.result is not None:
            self._result_return = 'home'
            self.result_view.set_result(stored.result)
            self.show('result')
            return
        if stored.outcome is None:
            self.show("home")
            messagebox.showwarning("CPX", f"{GRADE_FAILED}\n\n{stored.error}".strip(),
                                   parent=self.frame.winfo_toplevel())
            return
        self.open_result(stored.session_id, return_to="home")

    # ── result card ──────────────────────────────────────────────────────────

    def open_result(self, session_id: int, return_to: str = "home") -> bool:
        result = kmle_grading.stored_result(session_id)
        if result is None:
            return False
        self._result_return = return_to
        self.result_view.set_result(result)
        self.show("result")
        return True

    def _close_result(self) -> None:
        self.show(self._result_return)

    def _override(self, key: str, status: str) -> None:
        current = self.result_view.result
        if current is None:
            return
        updated = kmle_grading.apply_override(current.session_id, key, status)
        if updated is not None:
            self.result_view.set_result(updated)
            self._changed()

    def _regrade_result(self) -> None:
        current = self.result_view.result
        if current is None:
            return
        row = kmle_queries.get(current.session_id)
        if row is None:
            return
        button = self.result_view.grade_button
        if button is not None:
            button.config(state=tk.DISABLED, text="채점하는 중…")
        dev_mode = self.dev_mode

        def done(_outcome, error) -> None:
            if error is not None:
                messagebox.showwarning("CPX", str(error) or "채점하지 못했어요.",
                                       parent=self.frame.winfo_toplevel())
            fresh = kmle_grading.stored_result(current.session_id)
            if fresh is not None and self.result_view.result is not None \
                    and self.result_view.result.session_id == current.session_id:
                self.result_view.set_result(fresh)
            self._changed()

        kc.run_in_background(self.frame, lambda: kmle_grading.regrade(row, dev_mode=dev_mode), done)

    # ── mock exam ────────────────────────────────────────────────────────────

    def start_mock_exam(self, station_count: int) -> None:
        if self.mock_preparing:
            return
        self.mock_preparing = True
        self._render_left()

        def done(mock, error) -> None:
            self.mock_preparing = False
            if error is not None or mock is None:
                self._render_left()
                messagebox.showerror("불러오기 실패", "모의고사 스테이션을 불러오지 못했습니다.",
                                     parent=self.frame.winfo_toplevel())
                return
            self.mock = mock
            self.show("mock")

        kc.run_in_background(self.frame, lambda: kmle_session.start_mock_exam(station_count), done)

    def abandon_mock(self) -> None:
        self.mock = None
        self.show("home")

    # ── study, OSCE, peer ────────────────────────────────────────────────────

    def open_osce(self, return_to: str = "home") -> None:
        self._osce_return = return_to
        self.show("osce")

    def open_peer(self, launch: kmle_session.KmleCpxLaunch) -> None:
        self.peer_view.open(kmle_session.open_peer(launch))
        self.show("peer")

    def _on_peer_graded(self, session_id: int) -> None:
        self._changed()
        if not self.open_result(session_id, return_to="home"):
            self.show("home")

    # ── out to the shell ─────────────────────────────────────────────────────

    def _changed(self) -> None:
        self._stale = True
        if self._on_records_changed is not None:
            self._on_records_changed()

    def _open_history(self) -> None:
        if self._on_open_history is not None:
            self._on_open_history()

    def _open_settings(self) -> None:
        if self._on_open_settings is not None:
            self._on_open_settings()
