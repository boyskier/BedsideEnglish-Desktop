"""공부하기 (Android `KmleStudyScreen`): every station's rubric as a study sheet.

No API and no microphone. The sheet is the app's own rubric — the same one the
grader uses — so studying it is studying exactly what will be scored. On top:
the learner's own most-missed lines across graded stations
(`kmle_session.weak_items`).

Desktop layout: the station list (official items first, then the supplementary
stations) on the left; the chosen station's sheet on the right. Before a station
is chosen the right side shows the most-missed lines.
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable, Iterable, Optional, Sequence

from app.analysis import kmle_cpx, kmle_session
from app.ui import kmle_common as kc
from app.ui import theme
from app.ui.widgets import ScrollableFrame

OSCE_BLURB = (
    "심폐소생술, 제세동, 기관삽관, 드레싱, 국소마취, 봉합, 정맥주사·수혈, 정맥·동맥 채혈 — "
    "단계별 셀프 체크와 12분 타이머"
)
STAR_NOTE = "★ 놓치면 안 되는 항목"


class KmleStudyView(tk.Frame):
    def __init__(
        self,
        parent: tk.Misc,
        *,
        on_close: Callable[[], None],
        on_practice: Callable[[kmle_cpx.Presentation], None],
        on_open_osce: Callable[[], None],
    ) -> None:
        p = theme.PALETTE
        super().__init__(parent, bg=p["bg"])
        self._on_practice = on_practice
        self.presentations: list[kmle_cpx.Presentation] = []
        self.common: Optional[kmle_cpx.Common] = None
        self.weak: list[kmle_session.WeakItem] = []
        self.open_id: Optional[str] = None
        self._loaded = False

        header = tk.Frame(self, bg=p["bg"])
        header.pack(fill=tk.X, padx=16, pady=(12, 6))
        ttk.Button(header, text="← 뒤로", command=on_close).pack(side=tk.LEFT, padx=(0, 10))
        tk.Label(header, text="공부하기", font=theme.font(14, "bold"), bg=p["bg"],
                 fg=p["text"]).pack(side=tk.LEFT)

        body = tk.Frame(self, bg=p["bg"])
        body.pack(fill=tk.BOTH, expand=True, padx=(16, 4), pady=(0, 8))
        body.columnconfigure(0, weight=3, uniform="study")
        body.columnconfigure(1, weight=5, uniform="study")
        body.rowconfigure(0, weight=1)

        left = tk.Frame(body, bg=p["bg"])
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        osce = tk.Frame(left, bg=p["brand_tint"], cursor="hand2")
        osce.pack(fill=tk.X, pady=(0, 8))
        widgets = [osce]
        widgets.append(tk.Label(osce, text="기본진료술기 (OSCE) 체크리스트 ›", font=theme.font(10, "bold"),
                                bg=p["brand_tint"], fg=p["text"], anchor="w", cursor="hand2"))
        widgets[-1].pack(fill=tk.X, padx=12, pady=(10, 2))
        widgets.append(kc.WrapLabel(osce, text=OSCE_BLURB, font=theme.font(9), bg=p["brand_tint"],
                                    fg=p["text"], cursor="hand2"))
        widgets[-1].pack(fill=tk.X, padx=12, pady=(0, 10))
        for widget in widgets:
            widget.bind("<Button-1>", lambda _e: on_open_osce())

        from app.ui.pe_atlas_window import PeAtlasWindow
        ttk.Button(left,text='신체진찰 아틀라스 (P/E)',
                   command=lambda:PeAtlasWindow(self,lang='ko')).pack(fill=tk.X,pady=(0,8))

        tree_frame = tk.Frame(left, bg=p["bg"])
        tree_frame.pack(fill=tk.BOTH, expand=True)
        self.tree = ttk.Treeview(tree_frame, show="tree", selectmode="browse")
        scroll = ttk.Scrollbar(tree_frame, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.tree.pack(fill=tk.BOTH, expand=True)
        self.tree.bind("<<TreeviewSelect>>", self._on_select)

        self._detail = ScrollableFrame(body, bg=p["bg"])
        self._detail.grid(row=0, column=1, sticky="nsew")

    # ── data ─────────────────────────────────────────────────────────────────

    def refresh(self, sessions: Iterable[dict]) -> None:
        """Reload the most-missed lines from `sessions` and redraw (stations load once)."""
        if not self._loaded:
            self.presentations = kmle_cpx.load_presentations()
            self.common = kmle_cpx.load_common()
            self._fill_tree()
            self._loaded = True
        self.weak = kmle_session.weak_items(sessions)
        self._render_detail()

    def _fill_tree(self) -> None:
        self.tree.delete(*self.tree.get_children())
        official: dict[str, list[kmle_cpx.Presentation]] = {}
        for presentation in self.presentations:
            if presentation.kmle_item.strip():
                official.setdefault(presentation.kmle_item, []).append(presentation)
        root = self.tree.insert("", tk.END, iid="g:official", open=True,
                                text=f"국시 임상표현 ({len(official)}개 항목)")
        for item in sorted(official):
            for presentation in official[item]:
                self.tree.insert(root, tk.END, iid=f"p:{presentation.id}",
                                 text=f"{presentation.title}  ·  {item}")
        extra = [p for p in self.presentations if not p.kmle_item.strip()]
        if extra:
            root = self.tree.insert("", tk.END, iid="g:extra", open=True,
                                    text="보충 스테이션 (국시 목록 밖)")
            for presentation in extra:
                self.tree.insert(root, tk.END, iid=f"p:{presentation.id}",
                                 text=f"{presentation.title}  ·  {presentation.category}")

    def _on_select(self, _event=None) -> None:
        selection = self.tree.selection()
        if selection and selection[0].startswith("p:"):
            self.open_station(selection[0][2:])

    def open_station(self, presentation_id: Optional[str]) -> None:
        self.open_id = presentation_id
        self._render_detail()

    # ── the right side ───────────────────────────────────────────────────────

    def _render_detail(self) -> None:
        host = self._detail.scrollable_frame
        kc.clear(host)
        self._detail.canvas.yview_moveto(0)
        station = next((p for p in self.presentations if p.id == self.open_id), None)
        if station is None:
            self._render_overview(host)
        else:
            self._render_station(host, station)

    def _render_overview(self, host: tk.Misc) -> None:
        p = theme.PALETTE
        if self.weak:
            body = kc.card(host, "내가 자주 놓치는 항목")
            kc.text_label(body, "채점된 스테이션에서 누락·부분 수행이 많았던 항목입니다.", size=9,
                          fg=p["text_muted"], pady=(0, 6))
            for item in self.weak[:10]:
                kc.text_label(body, f"{item.text}  · {item.missed}/{item.seen}회 놓침", weight="bold")
                if item.say.strip():
                    kc.text_label(body, f"예: {item.say}", size=9, fg=p["primary"], pady=(0, 4))
        body = kc.card(host, "스테이션별 공부")
        kc.text_label(
            body,
            "왼쪽에서 스테이션을 고르면 감별 범주, 병력청취·신체진찰·환자교육 항목과 모범 멘트, "
            "채점 기준을 볼 수 있어요. 채점에 쓰는 것과 같은 채점표입니다.",
            fg=p["text_muted"])

    def _render_station(self, host: tk.Misc, station: kmle_cpx.Presentation) -> None:
        p = theme.PALETTE
        head = tk.Frame(host, bg=p["bg"])
        head.pack(fill=tk.X, pady=(0, 10))
        ttk.Button(head, text="이 증상으로 연습하기", style=theme.PRIMARY_BUTTON,
                   command=lambda: self._on_practice(station)).pack(side=tk.RIGHT, anchor="n")
        titles = tk.Frame(head, bg=p["bg"])
        titles.pack(side=tk.LEFT, fill=tk.X, expand=True)
        kc.text_label(titles, station.title, size=15, weight="bold")
        subtitle = " · ".join(part for part in (station.kmle_item, station.english_title) if part.strip())
        if subtitle:
            kc.text_label(titles, subtitle, size=9, fg=p["text_muted"])

        labels = {group.key: group.label for group in station.groups}
        if station.groups:
            body = kc.card(host, "문제 해결 흐름 (감별 범주)")
            for group in station.groups:
                kc.text_label(body, group.label, weight="bold")
                kc.text_label(body, " · ".join(group.examples), size=9, fg=p["text_muted"], pady=(0, 4))
        relevant = [w for w in self.weak if w.presentation_id in (station.id, "")][:5]
        if relevant:
            body = kc.card(host, "이 스테이션에서 내가 놓친 것")
            for item in relevant:
                kc.text_label(body, f"• {item.text} ({item.missed}/{item.seen})")
        self._items(host, "병력청취 (증상별 항목)", station.history, labels)
        if kmle_cpx.TASK_EXAM in station.tasks and station.physical_exam:
            self._items(host, "신체진찰", station.physical_exam, labels)
        if kmle_cpx.TASK_EDUCATION in station.tasks and station.education:
            self._items(host, "환자교육 (증상별 항목)", station.education, labels)
        if station.grader_notes:
            body = kc.card(host, "검사·치료 핵심 (채점 기준)")
            for note in station.grader_notes:
                kc.text_label(body, f"• {note}")
        common = self.common
        if common is not None:
            body = kc.card(host, "모든 스테이션 공통 흐름")
            lines = (common.opening + common.history_before + common.history_after
                     + common.exam_before + common.exam_after + common.education)
            for item in lines:
                kc.text_label(body, f"• {item.text}")
                if item.say.strip():
                    kc.text_label(body, f"  예: {item.say}", size=9, fg=p["primary"], pady=(0, 2))

    def _items(self, host: tk.Misc, title: str, items: Sequence[kmle_cpx.Item],
               labels: dict[str, str]) -> None:
        p = theme.PALETTE
        body = kc.card(host, title)
        for item in items:
            kc.text_label(body, item.text + (" ★" if item.key else ""),
                          weight="bold" if item.key else None,
                          fg=kc.MISSED[0] if item.key else None, pady=(2, 0))
            tags = [labels[tag] for tag in item.tags if tag in labels]
            if tags or item.conditional:
                meta = (", ".join(tags) + (" · 해당 시" if item.conditional else "")).strip(" ·")
                kc.text_label(body, meta, size=8, fg=p["text_muted"])
            if item.say.strip():
                kc.text_label(body, f"\"{item.say}\"", size=9, fg=p["primary"])
        kc.text_label(body, STAR_NOTE, size=8, fg=p["text_muted"], pady=(6, 0))
