"""기본진료술기 (Android `KmleOsceScreen`): the exam's tenth room.

A model cannot judge hand technique, so each of the nine official skills is a
step checklist (준비 → 환자 → 술기 → 마무리, ★ key steps, model lines), common
errors and key numbers, with a 12-minute self-check timer that lists the
unticked key steps at the end.

Desktop layout: the skills by group on the left, the chosen skill's sheet and
its timer on the right — meant to sit beside the learner while they practise on
a mannequin.
"""
from __future__ import annotations

import time
import tkinter as tk
from tkinter import ttk
from typing import Callable, Optional

from app.analysis import kmle_osce
from app.ui import kmle_chime, theme
from app.ui import kmle_common as kc
from app.ui.widgets import ScrollableFrame

LIMIT_SECONDS = 12 * 60
WARNING_SECONDS = 120
INTRO = (
    "시험의 10번째 방은 모형이나 표준화 환자에게 술기를 하는 12분 스테이션입니다. 손기술은 앱이 채점할 수 없어서, "
    "실제로 연습할 때 옆에 두고 단계를 체크하는 셀프 체크리스트로 준비했어요."
)


class KmleOsceView(tk.Frame):
    def __init__(self, parent: tk.Misc, *, on_close: Callable[[], None]) -> None:
        p = theme.PALETTE
        super().__init__(parent, bg=p["bg"])
        self.skills: list[kmle_osce.Skill] = []
        self.skill: Optional[kmle_osce.Skill] = None
        self.ticked: set[str] = set()
        self.running = False
        self.finished = False
        self.elapsed = 0
        self._started_at = 0.0
        self._warned = False
        self._after_id = None
        self._loaded = False
        self._tick_vars: dict[str, tk.BooleanVar] = {}
        self._clock_label: Optional[tk.Label] = None
        self._count_label: Optional[tk.Label] = None

        header = tk.Frame(self, bg=p["bg"])
        header.pack(fill=tk.X, padx=16, pady=(12, 6))
        ttk.Button(header, text="← 뒤로", command=on_close).pack(side=tk.LEFT, padx=(0, 10))
        tk.Label(header, text="기본진료술기 (OSCE)", font=theme.font(14, "bold"), bg=p["bg"],
                 fg=p["text"]).pack(side=tk.LEFT)

        body = tk.Frame(self, bg=p["bg"])
        body.pack(fill=tk.BOTH, expand=True, padx=(16, 4), pady=(0, 8))
        body.columnconfigure(0, weight=3, uniform="osce")
        body.columnconfigure(1, weight=5, uniform="osce")
        body.rowconfigure(0, weight=1)
        left = tk.Frame(body, bg=p["bg"])
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        kc.text_label(left, INTRO, size=9, fg=p["text_muted"], pady=(0, 8))
        self.tree = ttk.Treeview(left, show="tree", selectmode="browse")
        self.tree.pack(fill=tk.BOTH, expand=True)
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        self._detail = ScrollableFrame(body, bg=p["bg"])
        self._detail.grid(row=0, column=1, sticky="nsew")

    def refresh(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        self.skills = kmle_osce.load_skills()
        self.tree.delete(*self.tree.get_children())
        groups: dict[str, str] = {}
        for skill in self.skills:
            if skill.group not in groups:
                groups[skill.group] = self.tree.insert("", tk.END, iid=f"g:{skill.group}",
                                                       text=skill.group, open=True)
            keys = sum(1 for step in skill.steps if step.key)
            self.tree.insert(groups[skill.group], tk.END, iid=f"s:{skill.id}",
                             text=f"{skill.title}  ·  {len(skill.steps)}단계 · 핵심 {keys}개")
        self._render()

    def _on_select(self, _event=None) -> None:
        selection = self.tree.selection()
        if selection and selection[0].startswith("s:"):
            self.open_skill(selection[0][2:])

    def open_skill(self, skill_id: str) -> None:
        skill = next((s for s in self.skills if s.id == skill_id), None)
        if skill is None or skill is self.skill:
            return
        self._stop_timer()
        self.skill = skill
        self.ticked = set()
        self.running = False
        self.finished = False
        self.elapsed = 0
        self._render()

    # ── the self-check timer ─────────────────────────────────────────────────

    def start(self) -> None:
        self.ticked = set()
        self.finished = False
        self.elapsed = 0
        self._warned = False
        self._started_at = time.time()
        self.running = True
        self._render()
        self._after_id = self.after(500, self._tick)

    def stop(self) -> None:
        self._stop_timer()
        self.running = False
        self.finished = True
        self._render()

    def _stop_timer(self) -> None:
        if self._after_id is not None:
            try:
                self.after_cancel(self._after_id)
            except tk.TclError:
                pass
            self._after_id = None

    def _tick(self) -> None:
        self._after_id = None
        if not self.running:
            return
        self.apply_clock(int(time.time() - self._started_at))
        if self.running:
            self._after_id = self.after(500, self._tick)

    def apply_clock(self, elapsed: int) -> None:
        self.elapsed = elapsed
        if not self._warned and elapsed >= LIMIT_SECONDS - WARNING_SECONDS:
            self._warned = True
            kmle_chime.play(False)
        if elapsed >= LIMIT_SECONDS:
            kmle_chime.play(True)
            self.stop()
            return
        self._update_status()

    def toggle_step(self, step_id: str, on: Optional[bool] = None) -> None:
        ticked = step_id not in self.ticked if on is None else on
        if ticked:
            self.ticked.add(step_id)
        else:
            self.ticked.discard(step_id)
        var = self._tick_vars.get(step_id)
        if var is not None and bool(var.get()) != ticked:
            var.set(ticked)
        self._update_status()

    def self_check(self) -> Optional[kmle_osce.SelfCheck]:
        return kmle_osce.self_check(self.skill, self.ticked) if self.skill is not None else None

    def _update_status(self) -> None:
        check = self.self_check()
        if check is None or self._clock_label is None or not kc.alive(self._clock_label):
            return
        if self.running or self.finished:
            clock = f"{self.elapsed // 60:02d}:{self.elapsed % 60:02d} / 12:00"
        else:
            clock = "셀프 체크 12:00"
        late = self.elapsed >= LIMIT_SECONDS - WARNING_SECONDS and (self.running or self.finished)
        self._clock_label.config(text=clock, fg="#c2410c" if late else theme.PALETTE["text"])
        self._count_label.config(text=f"체크 {check.done} / {check.total} ({check.percent}%)")

    # ── the sheet ────────────────────────────────────────────────────────────

    def _render(self) -> None:
        p = theme.PALETTE
        host = self._detail.scrollable_frame
        kc.clear(host)
        self._tick_vars = {}
        self._clock_label = None
        self._count_label = None
        skill = self.skill
        if skill is None:
            body = kc.card(host, "술기를 고르세요")
            kc.text_label(
                body, "왼쪽에서 술기를 고르면 단계별 체크리스트와 12분 타이머가 나타납니다."
                if self.skills else "술기 자료가 아직 없어요.", fg=p["text_muted"])
            return
        kc.text_label(host, skill.title, size=15, weight="bold")
        kc.text_label(host, skill.official_skill or skill.group, size=9, fg=p["text_muted"],
                      pady=(0, 8))
        if skill.scenario.strip():
            sheet = tk.Frame(host, bg=kc.SHEET_BG, highlightthickness=1,
                             highlightbackground=kc.SHEET_BORDER)
            sheet.pack(fill=tk.X, pady=(0, 10))
            kc.text_label(sheet, "문제 (제한시간 12분)", weight="bold", fg=kc.SHEET_INK,
                          padx=14, pady=(12, 4))
            kc.text_label(sheet, skill.scenario, fg=kc.SHEET_INK, padx=14, pady=(0, 12))

        bar = kc.card(host, pad=12)
        row = tk.Frame(bar, bg=p["surface"])
        row.pack(fill=tk.X)
        if not self.running:
            ttk.Button(row, text="다시" if self.finished else "시작", style=theme.PRIMARY_BUTTON,
                       command=self.start).pack(side=tk.RIGHT)
        else:
            ttk.Button(row, text="끝", command=self.stop).pack(side=tk.RIGHT)
        status = tk.Frame(row, bg=p["surface"])
        status.pack(side=tk.LEFT)
        self._clock_label = tk.Label(status, text="", font=theme.font(12, "bold"), bg=p["surface"],
                                     fg=p["text"], anchor="w")
        self._clock_label.pack(anchor="w")
        self._count_label = tk.Label(status, text="", font=theme.font(9), bg=p["surface"],
                                     fg=p["text_muted"], anchor="w")
        self._count_label.pack(anchor="w")
        self._update_status()

        check = self.self_check()
        if self.finished and check is not None and check.missed_key:
            body = kc.card(host, bg=p["danger_container"], border=p["danger"], pad=12)
            kc.text_label(body, "빠뜨린 핵심 단계", weight="bold", fg="#7f1d1d")
            for step in check.missed_key:
                kc.text_label(body, f"• {step.text}", size=9, fg="#7f1d1d")
        if skill.equipment:
            kc.text_label(host, "준비물: " + ", ".join(skill.equipment), size=9, pady=(0, 6))
        for phase in kmle_osce.PHASES:
            steps = [step for step in skill.steps if step.phase == phase]
            if not steps:
                continue
            kc.section_header(host, phase)
            body = kc.card(host, pad=10)
            for step in steps:
                line = tk.Frame(body, bg=p["surface"])
                line.pack(fill=tk.X, pady=(0, 4))
                var = tk.BooleanVar(value=step.id in self.ticked)
                self._tick_vars[step.id] = var
                tk.Checkbutton(
                    line, variable=var, bg=p["surface"], activebackground=p["surface"],
                    command=lambda sid=step.id, v=var: self.toggle_step(sid, bool(v.get())),
                ).pack(side=tk.LEFT, anchor="n")
                text = tk.Frame(line, bg=p["surface"])
                text.pack(side=tk.LEFT, fill=tk.X, expand=True)
                label = kc.text_label(text, step.text + (" ★" if step.key else ""),
                                      weight="bold" if step.key else None,
                                      fg=kc.MISSED[0] if step.key else None)
                label.bind("<Button-1>", lambda _e, sid=step.id: self.toggle_step(sid))
                if step.say.strip():
                    kc.text_label(text, f"\"{step.say}\"", size=9, fg=p["primary"])
        if skill.common_errors:
            body = kc.card(host, "자주 하는 실수")
            for line in skill.common_errors:
                kc.text_label(body, f"• {line}", size=9)
        if skill.notes:
            body = kc.card(host, "꼭 기억할 것")
            for line in skill.notes:
                kc.text_label(body, f"• {line}", size=9)
