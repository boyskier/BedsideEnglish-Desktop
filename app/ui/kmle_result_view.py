"""The Korean CPX result card (Android `KmleCpxResultScreen`).

One widget draws a `kmle_session.KmleCpxResult`, whether it was just graded or
re-opened from 기록 — the scorecard is always rebuilt from the stored case and
grader reply, so both paths show the identical card.

Android stacks every block in one phone column. Here the card is laid out for a
desktop window: the verdict (score, diagnosis, safety, feedback, PPI, medical
content) on the left, and the evidence (the checklist with its disputed-verdict
chips, the examination review, the problem sheet, the transcript) on the right,
each scrolling on its own. A narrow host (the 기록 detail pane) asks for one
column instead.
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable, Optional

from app.analysis import kmle_cpx, kmle_cpx_scorecard
from app.analysis.kmle_session import KmleCpxResult
from app.ui import kmle_common as kc
from app.ui import theme
from app.ui.widgets import ScrollableFrame

OVERRIDE_STATUSES = (
    kmle_cpx.STATUS_DONE, kmle_cpx.STATUS_PARTIAL, kmle_cpx.STATUS_MISSED, kmle_cpx.STATUS_NA,
)

LOCKED_BODY = (
    "분석용 API 키가 없어 채점하지 못했습니다. 설정에서 키를 입력한 뒤 CPX 기록에서 '채점하기'를 누르세요. "
    "아래 체크리스트로 스스로 점검해 볼 수 있습니다."
)
OVERRIDE_HINT = "채점이 틀렸다고 생각하면 항목의 상태 표시를 눌러 고칠 수 있어요. 점수가 다시 계산됩니다."
PPI_NOTE = (
    "PPI는 실제 시험에서 표준화 환자가 직접 느낀 대로 평가합니다. 여기서는 대화 기록만으로 추정하므로 "
    "말투·표정·태도는 반영되지 않고, 정확도가 체크리스트보다 낮을 수 있어요."
)
EXAM_REVIEW_NOTE = (
    "학습용 소견입니다. 실제 시험에서는 표준화 환자의 반응이나 모형으로 확인합니다. "
    "소견은 의무기록처럼 영어로 적혀 있습니다."
)


def ppi_text(score: kmle_cpx_scorecard.PpiScore) -> str:
    """"우수" for a named level, "3 / 5" for a snapshot without level names, "—" when unrated."""
    if score.score is None:
        return "—"
    if score.level.strip() and not score.level.endswith("점"):
        return score.level
    return f"{score.score} / {score.scale}"


class KmleResultView(tk.Frame):
    def __init__(
        self,
        parent: tk.Misc,
        result: Optional[KmleCpxResult] = None,
        *,
        on_close: Optional[Callable[[], None]] = None,
        on_override: Optional[Callable[[str, str], None]] = None,
        on_grade: Optional[Callable[[], None]] = None,
        columns: int = 2,
        title: str = "CPX 채점 결과",
    ) -> None:
        p = theme.PALETTE
        super().__init__(parent, bg=p["bg"])
        self._on_close = on_close
        self._on_override = on_override
        self._on_grade = on_grade
        self._columns = 2 if columns >= 2 else 1
        self._title = title
        self._result: Optional[KmleCpxResult] = None
        # Fold state survives a rebuild, so correcting one verdict does not
        # close the section the learner is working through.
        self._expanded: dict[str, bool] = {}
        # Status chips by checklist key, for the dispute menu (and the tests).
        self.status_chips: dict[str, tk.Label] = {}
        self.grade_button: Optional[ttk.Button] = None

        header = tk.Frame(self, bg=p["bg"])
        header.pack(fill=tk.X, padx=16, pady=(12, 6))
        if on_close is not None:
            ttk.Button(header, text="← 닫기", command=on_close).pack(side=tk.LEFT, padx=(0, 10))
        self._title_label = tk.Label(header, text=title, font=theme.font(14, "bold"),
                                     bg=p["bg"], fg=p["text"])
        self._title_label.pack(side=tk.LEFT)
        self._header_actions = tk.Frame(header, bg=p["bg"])
        self._header_actions.pack(side=tk.RIGHT)

        body = tk.Frame(self, bg=p["bg"])
        body.pack(fill=tk.BOTH, expand=True, padx=(16, 4), pady=(0, 8))
        self._left = ScrollableFrame(body, bg=p["bg"])
        if self._columns == 2:
            body.columnconfigure(0, weight=5, uniform="result")
            body.columnconfigure(1, weight=6, uniform="result")
            body.rowconfigure(0, weight=1)
            self._left.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
            self._right = ScrollableFrame(body, bg=p["bg"])
            self._right.grid(row=0, column=1, sticky="nsew")
        else:
            self._left.pack(fill=tk.BOTH, expand=True)
            self._right = self._left
        if result is not None:
            self.set_result(result)

    # ── public ───────────────────────────────────────────────────────────────

    @property
    def result(self) -> Optional[KmleCpxResult]:
        return self._result

    def set_result(self, result: Optional[KmleCpxResult]) -> None:
        """Draw `result` (or an empty state for None), keeping fold state and scroll position."""
        same_session = (
            result is not None and self._result is not None
            and result.session_id == self._result.session_id
        )
        positions = [frame.canvas.yview()[0] for frame in (self._left, self._right)] if same_session else None
        if not same_session:
            self._expanded.clear()
        self._result = result
        self.status_chips.clear()
        self.grade_button = None
        for frame in {self._left, self._right}:
            kc.clear(frame.scrollable_frame)
        kc.clear(self._header_actions)
        if result is None:
            return
        self._build(result)
        if positions is not None:
            self.update_idletasks()
            for frame, top in zip((self._left, self._right), positions):
                frame.canvas.yview_moveto(top)

    # ── build ────────────────────────────────────────────────────────────────

    def _build(self, result: KmleCpxResult) -> None:
        card = result.scorecard
        left = self._left.scrollable_frame
        right = self._right.scrollable_frame
        ungraded = card.locked

        if ungraded and result.allow_grading and self._on_grade is not None and kmle_session_learner_turns(result.transcript):
            self.grade_button = ttk.Button(self._header_actions, text="채점하기",
                                           style=theme.PRIMARY_BUTTON, command=self._on_grade)
            self.grade_button.pack(side=tk.RIGHT)

        self._overview(left, result)
        if ungraded:
            body = kc.card(left, "채점되지 않았어요")
            kc.text_label(body, LOCKED_BODY if result.allow_grading else '채점 없이 종료했습니다. 아래 증례 정답과 체크리스트로 스스로 점검해 보세요. 이 결과는 연습 기록으로 저장되지 않습니다.')
        if card.answer_key is not None and not card.answer_key.is_empty:
            self._answer_key(left,card.answer_key)
        if card.safety_flags:
            self._safety(left, card.safety_flags)
        if not ungraded and card.content:
            body = kc.card(left, "진단")
            self._labeled_line(body, "내가 말한 추정진단", card.student_diagnosis or "말하지 않음")
            self._labeled_line(body, "실제 진단", card.actual_diagnosis or "—")
        if card.missed_key_items:
            body = kc.card(left, "놓친 핵심 항목")
            for item in card.missed_key_items:
                kc.text_label(body, f"• {item.text} ({kmle_cpx_scorecard.status_label(item.status)})")
                if item.say.strip():
                    kc.text_label(body, f"  예: {item.say}", size=9, fg=theme.PALETTE["primary"])
        if card.summary.strip() or card.strengths or card.improvements:
            self._feedback(left, card)
        if not ungraded:
            if card.content:
                self._content(left, card)
            self._ppi(left, card)
        if card.model_lines:
            body = kc.card(left, "이렇게 말해 보세요")
            for line in card.model_lines:
                if line.situation.strip():
                    kc.text_label(body, line.situation, size=9, fg=theme.PALETTE["text_muted"])
                kc.text_label(body, f"“{line.better}”", weight="bold", pady=(0, 4))

        can_override = not ungraded and self._on_override is not None
        if can_override:
            kc.text_label(right, OVERRIDE_HINT, size=9, fg=theme.PALETTE["text_muted"], pady=(0, 6))
        for section in card.sections:
            if section.items:
                self._section(right, section, can_override)
        if result.exam_review:
            self._exam_review(right, result.exam_review)
        if card.situation_card is not None:
            fold = self._fold(right, "sheet", "문제지", default=False)
            if fold is not None:
                kc.problem_sheet(fold, card.situation_card, complaint_hint=True)
        fold = self._fold(right, "transcript", "대화 기록", default=False)
        if fold is not None:
            for role, text in result.transcript:
                if not text.strip():
                    continue
                doctor = role in ("doctor", "user")
                kc.text_label(fold, ("나: " if doctor else "환자: ") + text, size=9,
                              weight="bold" if doctor else None, pady=(0, 2))
        last = right if self._columns == 2 else left
        if card.disclaimer.strip():
            kc.text_label(last, card.disclaimer, size=8, fg=theme.PALETTE["text_muted"], pady=(4, 12))

    def _overview(self, parent: tk.Misc, result: KmleCpxResult) -> None:
        p = theme.PALETTE
        card = result.scorecard
        body = kc.card(parent, result.case_name)
        scope = f"연습 범위: {card.scope_label}" if card.scope_label.strip() else ""
        line = " · ".join(part for part in (card.door_note, scope) if part.strip())
        if line:
            kc.text_label(body, line, fg=p["text_muted"])
        score_row = tk.Frame(body, bg=p["surface"])
        score_row.pack(fill=tk.X, pady=(6, 8))
        self.overall_label = tk.Label(
            score_row, text=str(card.overall) if card.overall is not None else "—",
            font=theme.font(30, "bold"), fg=kc.score_colors(card.overall)[0], bg=p["surface"])
        self.overall_label.pack(side=tk.LEFT)
        tk.Label(score_row, text=" / 100", font=theme.font(12, "bold"), fg=p["text"],
                 bg=p["surface"]).pack(side=tk.LEFT, anchor="s", pady=(0, 8))
        for section in card.sections:
            row = tk.Frame(body, bg=p["surface"])
            row.pack(fill=tk.X, pady=(2, 0))
            tk.Label(row, text=f"{section.label} ({int(section.weight)}%)", font=theme.font(9),
                     fg=p["text"], bg=p["surface"], anchor="w").pack(side=tk.LEFT)
            tk.Label(row, text=str(section.percent) if section.percent is not None else "—",
                     font=theme.font(9, "bold"), fg=p["text"], bg=p["surface"]).pack(side=tk.RIGHT)
            track = tk.Frame(body, bg=p["border"], height=6)
            track.pack(fill=tk.X, pady=(1, 3))
            track.pack_propagate(False)
            fraction = (section.percent or 0) / 100
            if fraction > 0:
                tk.Frame(track, bg=kc.score_colors(section.percent)[0]).place(
                    relx=0, rely=0, relwidth=fraction, relheight=1)

    def _answer_key(self, parent, answer):
        body = kc.card(parent,'이 증례의 정답')
        kc.text_label(body,'증례에 작성된 학습용 정답입니다. 채점 여부와 관계없이 표시하며 실제 진료 지침을 대신하지 않습니다.',size=9,fg=theme.PALETTE['text_muted'])
        for label,value in [('실제 진단',answer.diagnosis),('한 줄 요약',answer.one_liner)]:
            if value:
                self._labeled_line(body,label,value)
        for label,values in [('감별진단',answer.differentials),('위험 신호',answer.red_flags)]:
            if values:
                kc.text_label(body,label,weight='bold')
                for value in values:
                    kc.text_label(body,'• '+value)
        history = self._fold(parent,'answer_history','환자 대본 (모범 답변)',default=False)
        if history is not None:
            for fact in answer.history:
                kc.text_label(history,fact.topic,weight='bold')
                kc.text_label(history,fact.answer)
        if answer.assessment or answer.plan:
            plan = self._fold(parent,'answer_plan','모범 평가·계획',default=False)
            if plan is not None:
                for label,value in [('평가',answer.assessment),('계획',answer.plan)]:
                    if value:
                        self._labeled_line(plan,label,value)

    def _safety(self, parent: tk.Misc, flags) -> None:
        p = theme.PALETTE
        body = kc.card(parent, bg=p["danger_container"], border=p["danger"])
        kc.text_label(body, "⚠ 환자 안전 경고", size=11, weight="bold", fg="#7f1d1d", pady=(0, 6))
        for flag in flags:
            severity = {"critical": "심각", "minor": "경미"}.get(flag.severity, "주의")
            kc.text_label(body, f"[{severity}] {flag.issue}", weight="bold", fg="#7f1d1d")
            if flag.quote.strip():
                kc.text_label(body, f"“{flag.quote}”", size=9, fg="#7f1d1d", pady=(0, 4))

    def _labeled_line(self, parent: tk.Misc, label: str, value: str) -> None:
        kc.text_label(parent, label, size=8, fg=theme.PALETTE["text_muted"])
        kc.text_label(parent, value, size=11, weight="bold", pady=(0, 6))

    def _feedback(self, parent: tk.Misc, card: kmle_cpx_scorecard.Scorecard) -> None:
        body = kc.card(parent, "총평")
        if card.summary.strip():
            kc.text_label(body, card.summary, pady=(0, 6))
        if card.strengths:
            kc.text_label(body, "잘한 점", weight="bold", fg=kc.DONE[0])
            for line in card.strengths:
                kc.text_label(body, f"• {line}")
        if card.improvements:
            kc.text_label(body, "다음에 고칠 점", weight="bold", fg=kc.MISSED[0], pady=(6, 0))
            for line in card.improvements:
                kc.text_label(body, f"• {line}")

    def _section_percent(self, card: kmle_cpx_scorecard.Scorecard, key: str) -> str:
        percent = next((s.percent for s in card.sections if s.key == key), None)
        return f" · {percent}점" if percent is not None else ""

    def _content(self, parent: tk.Misc, card: kmle_cpx_scorecard.Scorecard) -> None:
        p = theme.PALETTE
        title = "진단·계획 (의학 내용)" + self._section_percent(card, kmle_cpx.SECTION_CONTENT)
        body = kc.card(parent, title)
        for item in card.content:
            row = tk.Frame(body, bg=p["surface"])
            row.pack(fill=tk.X, pady=(2, 0))
            kc.pill(row, kmle_cpx_scorecard.rating_label(item.rating),
                    kc.rating_colors(item.rating)).pack(side=tk.RIGHT)
            kc.text_label(row, item.label, weight="bold", side=tk.LEFT, expand=True)
            if item.comment.strip():
                kc.text_label(body, item.comment, size=9, fg=p["text_muted"], pady=(0, 4))

    def _ppi(self, parent: tk.Misc, card: kmle_cpx_scorecard.Scorecard) -> None:
        p = theme.PALETTE
        title = "환자-의사 관계 (PPI)" + self._section_percent(card, kmle_cpx.SECTION_PPI)
        body = kc.card(parent, title)
        kc.text_label(body, PPI_NOTE, size=9, fg=p["text_muted"], pady=(0, 6))
        for score in card.ppi:
            row = tk.Frame(body, bg=p["surface"])
            row.pack(fill=tk.X, pady=(2, 0))
            if score.score is None:
                colors = kc.NEUTRAL
            else:
                colors = kc.score_colors(((score.score - 1) * 100) // max(score.scale - 1, 1))
            kc.pill(row, ppi_text(score), colors).pack(side=tk.RIGHT)
            kc.text_label(row, score.label, weight="bold", side=tk.LEFT, expand=True)
            if score.comment.strip():
                kc.text_label(body, score.comment, size=9, fg=p["text_muted"], pady=(0, 4))

    # ── folding cards ────────────────────────────────────────────────────────

    def _fold(self, parent: tk.Misc, key: str, title: str, *, default: bool,
              subtitle: str = "", percent: Optional[int] = None,
              show_score: bool = False) -> Optional[tk.Frame]:
        """A card whose body folds; returns the body frame when open, None when closed."""
        p = theme.PALETTE
        expanded = self._expanded.setdefault(key, default)
        body = kc.card(parent)
        header = tk.Frame(body, bg=p["surface"], cursor="hand2")
        header.pack(fill=tk.X)
        chevron = tk.Label(header, text="▾" if expanded else "▸", font=theme.font(11),
                           fg=p["text_muted"], bg=p["surface"], cursor="hand2")
        chevron.pack(side=tk.RIGHT, padx=(8, 0))
        if show_score:
            kc.pill(header, kc.score_text(percent), kc.score_colors(percent)).pack(side=tk.RIGHT)
        titles = tk.Frame(header, bg=p["surface"], cursor="hand2")
        titles.pack(side=tk.LEFT, fill=tk.X, expand=True)
        widgets = [header, chevron, titles]
        widgets.append(tk.Label(titles, text=title, font=theme.font(11, "bold"), fg=p["text"],
                                bg=p["surface"], anchor="w", cursor="hand2"))
        widgets[-1].pack(fill=tk.X)
        if subtitle:
            widgets.append(tk.Label(titles, text=subtitle, font=theme.font(9), fg=p["text_muted"],
                                    bg=p["surface"], anchor="w", cursor="hand2"))
            widgets[-1].pack(fill=tk.X)
        for widget in widgets:
            widget.bind("<Button-1>", lambda _e, k=key: self.toggle_section(k))
        if not expanded:
            return None
        inner = tk.Frame(body, bg=p["surface"])
        inner.pack(fill=tk.X, pady=(8, 0))
        return inner

    def toggle_section(self, key: str) -> None:
        self._expanded[key] = not self._expanded.get(key, False)
        self.set_result(self._result)

    def _section(self, parent: tk.Misc, section: kmle_cpx_scorecard.SectionScore,
                 can_override: bool) -> None:
        done = sum(1 for it in section.items if it.status == kmle_cpx.STATUS_DONE)
        counted = sum(1 for it in section.items if kmle_cpx_scorecard.credit(it.status) is not None)
        subtitle = f"수행 {done} / {counted} 항목" if counted > 0 else "채점된 항목 없음"
        # Android opens only 병력청취; a desktop column has room for the whole checklist.
        fold = self._fold(parent, f"section:{section.key}", section.label, default=True,
                          subtitle=subtitle, percent=section.percent, show_score=True)
        if fold is None:
            return
        for item in section.items:
            self._checklist_row(fold, item, can_override)

    def _checklist_row(self, parent: tk.Misc, item: kmle_cpx_scorecard.ScoredItem,
                       can_override: bool) -> None:
        p = theme.PALETTE
        row = tk.Frame(parent, bg=p["surface"])
        row.pack(fill=tk.X, pady=(0, 6))
        chip = kc.pill(
            row, kmle_cpx_scorecard.status_label(item.status) + ("*" if item.overridden else ""),
            kc.status_colors(item.status), width=7,
        )
        chip.pack(side=tk.LEFT, anchor="n", padx=(0, 8))
        self.status_chips[item.key] = chip
        if can_override:
            chip.configure(cursor="hand2")
            chip.bind("<Button-1>", lambda event, key=item.key: self._open_override_menu(event, key))
        text = tk.Frame(row, bg=p["surface"])
        text.pack(side=tk.LEFT, fill=tk.X, expand=True)
        kc.text_label(text, item.text + (" ★" if item.critical else ""),
                      weight="bold" if item.critical else None)
        if item.evidence.strip():
            kc.text_label(text, item.evidence, size=9, fg=p["text_muted"])
        if item.overridden:
            kc.text_label(text, "* 내가 고친 판정", size=8, fg=p["text_muted"])
        if item.say.strip() and item.status not in (kmle_cpx.STATUS_DONE, kmle_cpx.STATUS_NA):
            kc.text_label(text, f"예: {item.say}", size=9, fg=p["primary"])

    def _open_override_menu(self, event: tk.Event, key: str) -> None:
        menu = tk.Menu(self, tearoff=0)
        for status in OVERRIDE_STATUSES:
            menu.add_command(label=kmle_cpx_scorecard.status_label(status),
                             command=lambda s=status: self.override(key, s))
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def override(self, key: str, status: str) -> None:
        """The learner corrects one verdict (what a dispute-chip menu choice does)."""
        if self._on_override is not None:
            self._on_override(key, status)

    def _exam_review(self, parent: tk.Misc, rows) -> None:
        p = theme.PALETTE
        done = sum(1 for row in rows if row.performed)
        body = kc.card(parent, f"이 환자의 실제 진찰 소견 (진찰함 {done} / {len(rows)})")
        kc.text_label(body, EXAM_REVIEW_NOTE, size=9, fg=p["text_muted"], pady=(0, 6))
        for row in rows:
            line = tk.Frame(body, bg=p["surface"])
            line.pack(fill=tk.X, pady=(0, 6))
            kc.pill(line, "진찰함" if row.performed else "안 함",
                    kc.DONE if row.performed else kc.NEUTRAL, width=6).pack(
                        side=tk.LEFT, anchor="n", padx=(0, 8))
            text = tk.Frame(line, bg=p["surface"])
            text.pack(side=tk.LEFT, fill=tk.X, expand=True)
            kc.text_label(text, row.name + (" · 압통/통증 있음" if row.painful else ""),
                          weight="bold", fg=kc.MISSED[0] if row.painful else None)
            kc.text_label(text, row.finding, size=9, fg=p["text_muted"])
            from app.ui.pe_atlas_window import atlas_links
            atlas_links(text,[row.maneuver],'ko')


def kmle_session_learner_turns(turns):
    from app.analysis.kmle_session import learner_turn_count
    return learner_turn_count(turns) > 0
