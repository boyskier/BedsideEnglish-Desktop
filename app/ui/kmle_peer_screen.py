"""친구와 역할극 (Android `KmlePeerScreen`): one computer between two students.

The "doctor" reads the problem sheet, the partner reads the patient's role card
(built from the case's authored script), the computer records the station, and
the recording is transcribed and graded by the same checklist as an AI-patient
station. No live voice model runs.

The two views stay on separate tabs, as on Android, even though a desktop window
could show both: the student playing the doctor must not see the role card.
"""
from __future__ import annotations

import time
import tkinter as tk
from tkinter import ttk
from typing import Any, Callable, Optional

from app.analysis import kmle_cpx, kmle_peer, kmle_session
from app.db import queries
from app.ui import kmle_chime, kmle_grading, theme
from app.ui import kmle_common as kc
from app.ui.widgets import ScrollableFrame, SegmentedControl

DOCTOR_NOTE = (
    "마이크(노트북)를 두 사람 사이에 두고 녹음을 시작하세요. 진찰은 실제로 하면서 무엇을 하는지 말로도 해 주세요 — "
    "채점은 녹음된 말로만 합니다. 끝나면 받아 적은 대화로 체크리스트, PPI, 의학 내용을 채점합니다."
)
ROLE_WARNING = "학생의사 역할은 이 화면을 보지 마세요. 환자 역할을 맡은 친구만 읽습니다."
NO_SCRIPT_NOTE = (
    "이 증례에는 아직 상세 대본이 없어요. 위의 생각·걱정·기대와 상식적인 선에서 연기하고, "
    "모르는 건 \"잘 모르겠어요\"로 답하세요."
)
STAGE_TEXT = {"transcribing": "녹음을 받아 적는 중이에요…", "grading": "채점하는 중이에요…"}


class _SilentRecorder:
    """`--dev` stand-in: no microphone is opened, and a second of silence comes back.

    Dev mode promises to need no audio hardware; the scripted transcript
    (`kmle_grading.dev_transcript`) replaces whatever would have been heard.
    """

    limit_reached = False

    def start(self, device_label: str = "") -> None:
        pass

    def stop(self):
        from app.api.gemini_service import pcm16_to_wav_bytes

        return pcm16_to_wav_bytes(bytes(32_000), 16_000), "audio/wav"

    def stop_quietly(self) -> None:
        pass


class KmlePeerView(tk.Frame):
    def __init__(
        self,
        parent: tk.Misc,
        *,
        dev_mode: bool = False,
        on_close: Callable[[], None],
        on_graded: Callable[[int], None],
        recorder: Any = None,
    ) -> None:
        p = theme.PALETTE
        super().__init__(parent, bg=p["bg"])
        self._dev_mode = dev_mode
        self._on_close = on_close
        self._on_graded = on_graded
        if recorder is None:
            if dev_mode:
                recorder = _SilentRecorder()
            else:
                from app.voice.peer_recorder import PeerRecorder

                recorder = PeerRecorder()
        self.recorder = recorder
        self.launch: Optional[kmle_session.KmleCpxLaunch] = None
        self.session_case: Optional[kmle_cpx.SessionCase] = None
        self.recording = False
        self.recorded: Optional[tuple[bytes, str]] = None
        self.elapsed = 0
        self.stage: Optional[str] = None
        self.error = ""
        self._stage_from_worker: Optional[str] = None
        self._started_at = 0.0
        self._station_seconds = 12 * 60
        self._warned = False
        self._ended = False
        self._after_id = None
        self._tab = 0

        header = tk.Frame(self, bg=p["bg"])
        header.pack(fill=tk.X, padx=16, pady=(12, 6))
        self._back_button = ttk.Button(header, text="← 닫기", command=self.close)
        self._back_button.pack(side=tk.LEFT, padx=(0, 10))
        titles = tk.Frame(header, bg=p["bg"])
        titles.pack(side=tk.LEFT)
        tk.Label(titles, text="친구와 역할극 · AI 채점", font=theme.font(14, "bold"), bg=p["bg"],
                 fg=p["text"], anchor="w").pack(anchor="w")
        self._subtitle = tk.Label(titles, text="", font=theme.font(9), bg=p["bg"],
                                  fg=p["text_muted"], anchor="w")
        self._subtitle.pack(anchor="w")
        self._tabs = SegmentedControl(header, ["학생의사", "환자 역할 (친구용)"],
                                      command=self.select_tab, bg=p["bg"])
        self._tabs.pack(side=tk.RIGHT)

        # Record bar pinned to the bottom, whichever role's tab is showing.
        bar = tk.Frame(self, bg=p["surface"], highlightthickness=1, highlightbackground=p["border"])
        bar.pack(side=tk.BOTTOM, fill=tk.X, padx=16, pady=(6, 12))
        inner = tk.Frame(bar, bg=p["surface"])
        inner.pack(fill=tk.X, padx=14, pady=10)
        self._buttons = tk.Frame(inner, bg=p["surface"])
        self._buttons.pack(side=tk.RIGHT)
        status = tk.Frame(inner, bg=p["surface"])
        status.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self._status_label = tk.Label(status, text="", font=theme.font(11, "bold"), bg=p["surface"],
                                      fg=p["text"], anchor="w")
        self._status_label.pack(fill=tk.X)
        self._error_label = kc.WrapLabel(status, text="", font=theme.font(9), bg=p["surface"],
                                         fg=kc.MISSED[0])
        self._error_label.pack(fill=tk.X)

        self._body = ScrollableFrame(self, bg=p["bg"])
        self._body.pack(fill=tk.BOTH, expand=True, padx=(16, 4))

    # ── opening ──────────────────────────────────────────────────────────────

    def open(self, launch: kmle_session.KmleCpxLaunch) -> None:
        """Show peer mode for `launch` (already marked with `kmle_session.open_peer`)."""
        self._stop_clock()
        self.recorder.stop_quietly()
        self.launch = launch
        self.session_case = kmle_cpx.session_case(launch.case_json)
        self.recording = False
        self.recorded = None
        self.elapsed = 0
        self.stage = None
        self.error = ""
        minutes = self.session_case.common.station_minutes if self.session_case else 12
        self._station_seconds = max(1, minutes) * 60
        self._subtitle.config(text=launch.title)
        self._tabs.select(0, invoke=False)
        self._tab = 0
        self._render_body()
        self._render_bar()

    def select_tab(self, index: int) -> None:
        self._tab = index
        self._render_body()

    def close(self) -> None:
        # Same rule as Android's disabled back arrow: leaving must not silently
        # drop a station that is being recorded or graded.
        if self.recording or self.stage is not None:
            return
        self.recorder.stop_quietly()
        self._on_close()

    # ── the two role views ───────────────────────────────────────────────────

    def _render_body(self) -> None:
        p = theme.PALETTE
        host = self._body.scrollable_frame
        kc.clear(host)
        self._body.canvas.yview_moveto(0)
        session = self.session_case
        if session is None:
            kc.text_label(host, "이 스테이션을 불러오지 못했어요.")
            return
        if self._tab == 0:
            columns = tk.Frame(host, bg=p["bg"])
            columns.pack(fill=tk.X)
            columns.columnconfigure(0, weight=3, uniform="peer")
            columns.columnconfigure(1, weight=2, uniform="peer")
            left = tk.Frame(columns, bg=p["bg"])
            left.grid(row=0, column=0, sticky="new", padx=(0, 14))
            kc.problem_sheet(left, session.situation_card)
            right = tk.Frame(columns, bg=p["bg"])
            right.grid(row=0, column=1, sticky="new")
            body = kc.card(right, "진행 방법")
            kc.text_label(body, DOCTOR_NOTE, fg=p["text_muted"])
            return
        self._render_role_card(host, kmle_peer.role_card(session))

    def _render_role_card(self, host: tk.Misc, card: kmle_peer.RoleCard) -> None:
        p = theme.PALETTE
        warning = tk.Frame(host, bg=kc.HINT_BG)
        warning.pack(fill=tk.X, pady=(0, 10))
        kc.text_label(warning, ROLE_WARNING, size=9, weight="bold", fg=kc.SHEET_INK, padx=10, pady=8)
        columns = tk.Frame(host, bg=p["bg"])
        columns.pack(fill=tk.X)
        columns.columnconfigure(0, weight=1, uniform="role")
        columns.columnconfigure(1, weight=1, uniform="role")
        left = tk.Frame(columns, bg=p["bg"])
        left.grid(row=0, column=0, sticky="new", padx=(0, 12))
        right = tk.Frame(columns, bg=p["bg"])
        right.grid(row=0, column=1, sticky="new")

        body = kc.card(left)
        kc.text_label(body, card.who, size=12, weight="bold")
        kc.text_label(body, card.speaker_note, pady=(2, 0))
        if card.complaint.strip():
            kc.text_label(body, f"오늘 온 이유: {card.complaint}", weight="bold", pady=(4, 0))
        kc.section_header(body, "연기 규칙")
        for rule in card.rules:
            kc.text_label(body, f"• {rule}", size=9)
        ice = [(label, text) for label, text in
               (("생각", card.ideas), ("걱정", card.concerns), ("기대", card.expectations))
               if text.strip()]
        if ice:
            kc.section_header(body, "생각 · 걱정 · 기대 (물어보면 말하기, 병명은 말하지 않기)")
            for label, text in ice:
                kc.text_label(body, f"{label}: {text}", size=9)
        if card.exam_reactions:
            body = kc.card(left, "진찰 반응표")
            for name, pain in card.exam_reactions:
                kc.text_label(
                    body, f"• {name}: " + ("아파하기 (\"아, 거기 아파요\")" if pain else "아프지 않음"),
                    size=9, weight="bold" if pain else None, fg=kc.MISSED[0] if pain else None)

        if card.facts:
            body = kc.card(right)
            kc.section_header(body, "대본 (그 주제를 물으면 한국어로 짧게)", pady=(0, 6))
            for fact in card.facts:
                kc.text_label(body, fact.topic, size=9, weight="bold")
                kc.text_label(body, fact.answer, size=9, pady=(0, 4))
        else:
            kc.text_label(right, NO_SCRIPT_NOTE, size=9, fg=p["text_muted"])

    # ── recording ────────────────────────────────────────────────────────────

    def start_recording(self) -> None:
        if self.recording or self.stage is not None or self.session_case is None:
            return
        self.error = ""
        try:
            self.recorder.start(queries.get_setting("input_device", ""))
        except Exception as exc:  # noqa: BLE001 - shown to the learner
            self.error = f"녹음을 시작하지 못했어요: {exc}"
            self._render_bar()
            return
        self.recorded = None
        self._started_at = time.time()
        self.elapsed = 0
        self._warned = False
        self._ended = False
        self.recording = True
        self._render_bar()
        self._after_id = self.after(500, self._tick)

    def _tick(self) -> None:
        self._after_id = None
        if not self.recording:
            return
        self.apply_clock(int(time.time() - self._started_at))
        if self.recording:
            self._after_id = self.after(500, self._tick)

    def apply_clock(self, elapsed: int) -> None:
        self.elapsed = elapsed
        if not self._warned and elapsed >= self._station_seconds - kmle_session.WARNING_SECONDS:
            self._warned = True
            kmle_chime.play(False)
        if not self._ended and elapsed >= self._station_seconds:
            self._ended = True
            kmle_chime.play(True)
        if getattr(self.recorder, "limit_reached", False):
            # The recording cannot grow any further and still be sent; grade what there is.
            self.stop_and_grade()
            return
        self._render_status()

    def _stop_clock(self) -> None:
        if self._after_id is not None:
            try:
                self.after_cancel(self._after_id)
            except tk.TclError:
                pass
            self._after_id = None

    def stop_and_grade(self) -> None:
        if not self.recording:
            return
        self._stop_clock()
        audio = self.recorder.stop()
        self.recording = False
        self.recorded = audio
        if audio is None:
            self.error = "녹음된 소리가 없어요. 마이크를 확인하고 다시 녹음해 주세요."
            self._render_bar()
            return
        self.grade()

    def grade(self) -> None:
        """Transcribe and grade the recording in hand (also the 다시 채점 button)."""
        if self.stage is not None or self.recorded is None or self.launch is None:
            return
        audio, mime_type = self.recorded
        launch = self.launch
        duration = self.elapsed
        dev_mode = self._dev_mode
        self.error = ""
        self.stage = "transcribing"
        self._stage_from_worker = "transcribing"
        self._render_bar()
        self._watch_stage()
        kc.run_in_background(
            self,
            lambda: kmle_grading.grade_peer_recording(
                launch, audio, mime_type, duration, dev_mode=dev_mode,
                on_stage=self._set_worker_stage,
            ),
            self._on_graded_result,
        )

    def _set_worker_stage(self, stage: str) -> None:
        # Worker thread: plain attribute only; `_watch_stage` paints it on the Tk thread.
        self._stage_from_worker = stage

    def _watch_stage(self) -> None:
        if self.stage is None or not kc.alive(self):
            return
        if self._stage_from_worker and self._stage_from_worker != self.stage:
            self.stage = self._stage_from_worker
            self._render_status()
        self.after(150, self._watch_stage)

    def _on_graded_result(self, session_id: Optional[int], error: Optional[BaseException]) -> None:
        self.stage = None
        if error is not None or session_id is None:
            self.error = str(error) if error is not None and str(error) else "채점하지 못했어요. 다시 시도해 주세요."
            self._render_bar()
            return
        # Stored: the recording has done its job.
        self.recorded = None
        self._render_bar()
        self._on_graded(session_id)

    # ── the record bar ───────────────────────────────────────────────────────

    def _render_status(self) -> None:
        p = theme.PALETTE
        if self.stage is not None:
            self._status_label.config(text=STAGE_TEXT.get(self.stage, STAGE_TEXT["grading"]), fg=p["text"])
        elif self.recording:
            total = self._station_seconds
            warn = self.elapsed >= total - kmle_session.WARNING_SECONDS
            suffix = " · 시험 종료" if self.elapsed >= total else (" · 종료 2분 전" if warn else "")
            self._status_label.config(
                text=f"● 녹음 중 {self.elapsed // 60:02d}:{self.elapsed % 60:02d} / {total // 60:02d}:00{suffix}",
                fg="#c2410c" if warn else p["danger_strong"])
        else:
            self._status_label.config(text="녹음 준비" if self.recorded is None else "녹음 완료",
                                      fg=p["text_muted"])
        self._error_label.config(text=self.error)

    def _render_bar(self) -> None:
        kc.clear(self._buttons)
        self._render_status()
        busy = self.stage is not None
        self._back_button.config(state=tk.DISABLED if (busy or self.recording) else tk.NORMAL)
        if busy:
            bar = ttk.Progressbar(self._buttons, mode="indeterminate", length=140)
            bar.pack(side=tk.RIGHT)
            bar.start(12)
            return
        if self.recording:
            ttk.Button(self._buttons, text="■ 종료하고 채점", style=theme.PRIMARY_BUTTON,
                       command=self.stop_and_grade).pack(side=tk.RIGHT)
            return
        ttk.Button(self._buttons, text="● 녹음 시작" if self.recorded is None else "● 다시 녹음",
                   style=theme.SUCCESS_BUTTON, command=self.start_recording,
                   state=tk.NORMAL if self.session_case is not None else tk.DISABLED).pack(side=tk.RIGHT)
        if self.recorded is not None and self.error:
            ttk.Button(self._buttons, text="다시 채점", command=self.grade).pack(
                side=tk.RIGHT, padx=(0, 8))
