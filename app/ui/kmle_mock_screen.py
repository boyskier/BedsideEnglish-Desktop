"""The mock-exam circuit screen (Android `KmleMockExamScreen`, 실전 모의고사).

Between stations it shows which room is next — the problem sheet itself is
posted inside the room, so it appears only once the learner enters — and after
the last station the summary with the estimated verdict. Station cards stay
hidden until the end, as on exam day.

Desktop layout: the circuit's state on the left, the list of rooms on the right
(a tick for each one done while the exam runs; scores only in the summary).
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable, Iterable, Optional

from app.analysis import kmle_cpx, kmle_session
from app.ui import kmle_common as kc
from app.ui import theme
from app.ui.widgets import ScrollableFrame

FIRST_ROOM_NOTE = (
    "실제 시험처럼 진행합니다. 스테이션마다 12분이 지나면 자동으로 끝나고, 진찰 소견이나 힌트는 보이지 않습니다. "
    "결과는 마지막 스테이션이 끝난 뒤 한꺼번에 보여 드려요."
)
NEXT_ROOM_NOTE = (
    "다음 시험실로 이동하세요. 실제 시험에서는 3분 동안 다음 방 앞에서 기다립니다. 준비되면 입실하세요."
)
UNGRADED_NOTE = (
    "채점되지 않은 스테이션은 0점으로 계산했어요. 기록에서 '채점하기'를 누르면 다시 채점할 수 있어요."
)


def verdict_note(verdict: kmle_cpx.MockVerdict) -> str:
    return (
        "참고용 추정입니다. 실제 시험은 스테이션마다 전문가 패널이 정한 기준점수의 합과 통과 스테이션 수로 판정하며, "
        f"기준점수는 공개되지 않습니다. 여기서는 총점 {kmle_cpx.MOCK_TOTAL_CUT_PERCENT}% 이상, "
        f"스테이션 {kmle_cpx.MOCK_STATION_CUT}점 이상을 {verdict.stations_needed}개 이상으로 계산했습니다."
    )


class KmleMockView(tk.Frame):
    def __init__(
        self,
        parent: tk.Misc,
        *,
        on_enter: Callable[[kmle_session.KmleCpxLaunch], None],
        on_abandon: Callable[[], None],
        on_open_result: Callable[[int], None],
    ) -> None:
        p = theme.PALETTE
        super().__init__(parent, bg=p["bg"])
        self._on_enter = on_enter
        self._on_abandon = on_abandon
        self._on_open_result = on_open_result
        self.mock: Optional[kmle_session.KmleMockExam] = None
        self.verdict: Optional[kmle_cpx.MockVerdict] = None
        self.scores: list[Optional[int]] = []
        self.enter_button: Optional[ttk.Button] = None

        self.columnconfigure(0, weight=4, uniform="mock")
        self.columnconfigure(1, weight=5, uniform="mock")
        self.rowconfigure(0, weight=1)
        self._left = tk.Frame(self, bg=p["bg"])
        self._left.grid(row=0, column=0, sticky="nsew", padx=(20, 10), pady=18)
        self._right = ScrollableFrame(self, bg=p["bg"])
        self._right.grid(row=0, column=1, sticky="nsew", padx=(10, 8), pady=18)

    def render(self, mock: Optional[kmle_session.KmleMockExam], sessions: Iterable[dict] = ()) -> None:
        self.mock = mock
        self.verdict = None
        self.scores = []
        self.enter_button = None
        kc.clear(self._left)
        kc.clear(self._right.scrollable_frame)
        if mock is None:
            return
        if mock.finished:
            self._render_summary(mock, list(sessions))
        else:
            self._render_running(mock)

    # ── between stations ─────────────────────────────────────────────────────

    def _render_running(self, mock: kmle_session.KmleMockExam) -> None:
        p = theme.PALETTE
        left = self._left
        kc.text_label(left, "모의고사 진행 중", size=16, weight="bold")
        kc.text_label(left, f"시험실 {mock.index + 1} / {len(mock.launches)}", size=12,
                      weight="bold", fg=p["primary"], pady=(4, 8))
        bar = ttk.Progressbar(left, mode="determinate", maximum=len(mock.launches), value=mock.index)
        bar.pack(fill=tk.X, pady=(0, 12))
        kc.text_label(left, FIRST_ROOM_NOTE if mock.index == 0 else NEXT_ROOM_NOTE, pady=(0, 18))
        self.enter_button = ttk.Button(left, text="입실 · 시험 시작", style=theme.PRIMARY_BUTTON,
                                       command=self.enter)
        self.enter_button.pack(fill=tk.X, ipady=6)
        ttk.Button(left, text="모의고사 중단", command=self.confirm_abandon).pack(pady=(12, 0))

        right = self._right.scrollable_frame
        kc.section_header(right, "시험실", pady=(0, 6))
        for i in range(len(mock.launches)):
            body = kc.card(right, pad=10, pady=(0, 6))
            row = tk.Frame(body, bg=p["surface"])
            row.pack(fill=tk.X)
            if i < mock.index:
                state, colors = "완료", kc.DONE
            elif i == mock.index:
                state, colors = "다음", kc.PARTIAL
            else:
                state, colors = "대기", kc.NEUTRAL
            kc.pill(row, state, colors, width=5).pack(side=tk.RIGHT)
            # The station's title names the presentation, which the 2026 sheet no
            # longer gives away — the learner must not read it before entering.
            tk.Label(row, text=f"{i + 1}번 시험실", font=theme.font(10, "bold"), bg=p["surface"],
                     fg=p["text"], anchor="w").pack(side=tk.LEFT)

    def enter(self) -> None:
        if self.mock is not None and self.mock.current is not None:
            self._on_enter(self.mock.current)

    def confirm_abandon(self) -> None:
        choice = kc.choice_dialog(
            self, "모의고사를 중단할까요?", "지금까지 본 스테이션은 기록에 남습니다.",
            [("중단", "quit", "primary"), ("계속", "keep", "neutral")],
        )
        if choice == "quit":
            self._on_abandon()

    # ── the summary ──────────────────────────────────────────────────────────

    def _render_summary(self, mock: kmle_session.KmleMockExam, sessions: list[dict]) -> None:
        p = theme.PALETTE
        scores = kmle_session.mock_scores(mock, sessions)
        verdict = kmle_cpx.mock_verdict(scores)
        self.scores = scores
        self.verdict = verdict
        passed_ink, passed_tint = kc.DONE if verdict.passed else kc.MISSED

        left = self._left
        body = kc.card(left, bg=passed_tint, border=passed_ink, pad=18)
        kc.text_label(body, "모의고사 결과", size=16, weight="bold", fg="#111827")
        kc.text_label(
            body,
            f"{verdict.total} / {verdict.max}점 · 통과 스테이션 {verdict.stations_passed} / {len(scores)}",
            size=12, weight="bold", fg="#111827", pady=(6, 2))
        kc.text_label(body, "추정 결과: 합격권" if verdict.passed else "추정 결과: 불합격권",
                      size=12, weight="bold", fg=passed_ink, pady=(0, 8))
        kc.text_label(body, verdict_note(verdict), size=9, fg="#374151")
        if any(score is None for score in scores):
            kc.text_label(body, UNGRADED_NOTE, size=9, fg=kc.MISSED[0], pady=(8, 0))
        ttk.Button(left, text="모의고사 마치기", style=theme.PRIMARY_BUTTON,
                   command=self._on_abandon).pack(fill=tk.X, ipady=4)

        right = self._right.scrollable_frame
        kc.section_header(right, "스테이션별 결과 (눌러서 결과표 보기)", pady=(0, 6))
        for i, session_id in enumerate(mock.session_ids):
            score = scores[i]
            title = mock.launches[i].title if i < len(mock.launches) else f"{i + 1}번"
            passed = (score or 0) >= kmle_cpx.MOCK_STATION_CUT
            body = kc.card(right, pad=10, pady=(0, 6))
            row = tk.Frame(body, bg=p["surface"], cursor="hand2")
            row.pack(fill=tk.X)
            colors = kc.NEUTRAL if score is None else (kc.DONE if passed else kc.MISSED)
            chip = kc.pill(row, kc.score_text(score), colors)
            chip.pack(side=tk.RIGHT)
            text = tk.Frame(row, bg=p["surface"], cursor="hand2")
            text.pack(side=tk.LEFT, fill=tk.X, expand=True)
            name = tk.Label(text, text=title, font=theme.font(10, "bold"), bg=p["surface"],
                            fg=p["text"], anchor="w", cursor="hand2")
            name.pack(fill=tk.X)
            state = tk.Label(text, text="통과(추정)" if passed else "미통과(추정)", font=theme.font(9),
                             bg=p["surface"], fg=p["text_muted"], anchor="w", cursor="hand2")
            state.pack(fill=tk.X)
            for widget in (row, chip, text, name, state):
                widget.bind("<Button-1>", lambda _e, sid=session_id: self._on_open_result(sid))
