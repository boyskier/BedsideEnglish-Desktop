"""A Korean CPX station: the problem sheet dialog and the live session.

Android source: `KmleCpxScreens.kt` (`DoorNoteDialog`, `KmleStationSheet`) and
the CPX branches of `MainActivity.kt`'s session screen (the "문제·소견" button,
the finding banner, the "종료 2분 전" / "시험 종료" announcements, the strict
timer) and of `MainViewModel` (`detectExamManeuvers`, the CPX branch of
`finishSession`).

The session is a `SessionBase` like every other desktop practice mode, so it
gets the voice thread, the queue polling, the per-turn transcript persistence
and the audio I/O for free. What it replaces is everything English: the system
prompt, the transcript labels, the clock, and — most of all — the end of the
session. `_finish_session` is overridden outright, so none of the English
pipeline (self-assessment, corrections, pronunciation, SRS, shadowing, the
feedback window) can run for a CPX row.

Laid out for a desktop window: Android keeps the problem sheet in a modal the
learner re-opens; here it stays on the desk, in a panel beside the conversation,
with the findings of the examinations performed so far under it.
"""
from __future__ import annotations

import json
import time
import tkinter as tk
from dataclasses import replace
from tkinter import ttk
from typing import Callable, Optional

from app.analysis import kmle_cpx, kmle_session
from app.db import kmle_queries, queries
from app.ui import dialogs, kmle_chime, kmle_grading, theme
from app.ui import kmle_common as kc
from app.ui.session_base import SessionBase
from app.ui.widgets import ScrollableFrame

SHEET_NOTE = (
    "2026년 국시처럼 문제지에는 주호소가 없습니다. 환자에게 직접 물어보세요. 환자는 물어본 것에만 짧게 대답합니다. "
    "신체진찰은 무엇을 어떻게 하는지 말로 하세요. 종료 2분 전에 알려 드립니다."
)
NO_FINDINGS_YET = (
    "아직 진찰한 부위가 없어요. \"배를 눌러 보겠습니다\"처럼 무엇을 어떻게 진찰하는지 말하면 소견이 여기에 나타납니다."
)
PREF_SWITCHES = (
    ("show_complaint", "주호소 미리 보기 (학교 실습 형식)"),
    ("show_findings", "진찰하면 소견 보여 주기 (학습용)"),
    ("strict_timer", "실전 타이머: 시간이 끝나면 자동 종료"),
    ("show_checklist_hint", "진료 중 체크리스트 힌트 보기 (초보용)"),
)

# How long an announcement / finding banner stays up (Android: 8 s).
BANNER_MS = 8000


# ── The problem sheet, before entering ─────────────────────────────────────────

class KmleProblemSheetDialog:
    """The pre-station sheet (`DoorNoteDialog`): the problem sheet beside the practice settings."""

    def __init__(
        self,
        parent: tk.Misc,
        title: str,
        launch: kmle_session.KmleCpxLaunch,
        *,
        on_start: Callable[[kmle_session.KmleCpxLaunch], None],
        on_peer: Optional[Callable[[kmle_session.KmleCpxLaunch], None]] = None,
        on_another_patient: Optional[Callable[[], None]] = None,
    ) -> None:
        p = theme.PALETTE
        self.launch = launch
        self.prefs = kmle_session.read_prefs()
        self._on_start = on_start
        self._on_peer = on_peer
        self._on_another = on_another_patient

        self.win = tk.Toplevel(parent)
        self.win.title(title)
        self.win.configure(bg=p["bg"])
        scale = dialogs.dpi_scale(self.win)

        tk.Label(self.win, text=title, font=theme.font(14, "bold"), bg=p["bg"], fg=p["text"],
                 anchor="w").pack(fill=tk.X, padx=18, pady=(14, 8))

        actions = tk.Frame(self.win, bg=p["bg"])
        actions.pack(side=tk.BOTTOM, fill=tk.X, padx=18, pady=(6, 14))
        ttk.Button(actions, text="입실 · AI 환자와 시작", style=theme.PRIMARY_BUTTON,
                   command=self.start).pack(side=tk.RIGHT)
        if on_peer is not None:
            ttk.Button(actions, text="친구와 역할극 (AI 채점)", command=self.peer).pack(
                side=tk.RIGHT, padx=(0, 8))
        ttk.Button(actions, text="취소", command=self.close).pack(side=tk.LEFT)
        if on_another_patient is not None:
            ttk.Button(actions, text="다른 환자", command=self.another_patient).pack(
                side=tk.LEFT, padx=(8, 0))

        body = tk.Frame(self.win, bg=p["bg"])
        body.pack(fill=tk.BOTH, expand=True, padx=18)
        body.columnconfigure(0, weight=3, uniform="sheet")
        body.columnconfigure(1, weight=2, uniform="sheet")
        body.rowconfigure(0, weight=1)
        self._sheet_host = ScrollableFrame(body, bg=p["bg"])
        self._sheet_host.grid(row=0, column=0, sticky="nsew", padx=(0, 14))
        options = tk.Frame(body, bg=p["bg"])
        options.grid(row=0, column=1, sticky="nsew")

        kc.section_header(options, "연습 범위", pady=(0, 4))
        self._scope_var = tk.StringVar(value=launch.scope)
        for scope in kmle_cpx.SCOPES:
            ttk.Radiobutton(options, text=kmle_cpx.scope_label(scope), value=scope,
                            variable=self._scope_var, command=self._on_scope).pack(anchor="w", pady=1)
        kc.section_header(options, "연습 설정", pady=(12, 4))
        self._pref_vars: dict[str, tk.BooleanVar] = {}
        for name, label in PREF_SWITCHES:
            var = tk.BooleanVar(value=bool(getattr(self.prefs, name)))
            self._pref_vars[name] = var
            ttk.Checkbutton(options, text=label, variable=var,
                            command=self._on_prefs).pack(anchor="w", pady=1)
        kc.text_label(options, SHEET_NOTE, size=9, fg=p["text_muted"], pady=(12, 0))

        self._render_sheet()
        self.win.protocol("WM_DELETE_WINDOW", self.close)
        self.win.bind("<Escape>", lambda _e: self.close())
        dialogs.place_window(self.win, parent, 900, 560, scale=scale, min_size=(720, 460))

    def _render_sheet(self) -> None:
        host = self._sheet_host.scrollable_frame
        kc.clear(host)
        sheet = self.launch.situation_card
        if sheet is not None:
            kc.problem_sheet(host, sheet, complaint_hint=self.prefs.show_complaint)
        else:
            body = kc.card(host)
            kc.text_label(body, self.launch.door_note, size=11, weight="bold")

    def _on_scope(self) -> None:
        self.set_scope(self._scope_var.get())

    def set_scope(self, scope: str) -> None:
        """Re-scope the launch and remember the scope for next time (`rescopeKmleLaunch`)."""
        self.launch = kmle_session.rescope_launch(self.launch, scope)
        self.prefs = kmle_session.write_prefs(replace(self.prefs, scope=scope))
        self._scope_var.set(self.launch.scope)
        self._render_sheet()

    def _on_prefs(self) -> None:
        self.set_prefs(**{name: bool(var.get()) for name, var in self._pref_vars.items()})

    def set_prefs(self, **changes: bool) -> None:
        self.prefs = kmle_session.write_prefs(replace(self.prefs, **changes))
        for name, var in self._pref_vars.items():
            var.set(bool(getattr(self.prefs, name)))
        self._render_sheet()

    def close(self) -> None:
        try:
            self.win.destroy()
        except tk.TclError:
            pass

    def start(self) -> None:
        launch = self.launch
        self.close()
        self._on_start(launch)

    def peer(self) -> None:
        launch = self.launch
        self.close()
        if self._on_peer is not None:
            self._on_peer(launch)

    def another_patient(self) -> None:
        self.close()
        if self._on_another is not None:
            self._on_another()


# ── The station itself ─────────────────────────────────────────────────────────

class KmleStationSession(SessionBase):
    """One live station hosted in `parent_frame`."""

    _MIC_TEXT = {
        "🎤 Listening…": "🎤 듣는 중… 말씀하세요",
        "🎤 Idle": "🎤 대기",
        "🔊 AI Speaking…": "🔊 환자가 말하는 중…",
        "⏳ AI preparing response…": "⏳ 환자가 대답을 준비하는 중…",
    }

    def __init__(
        self,
        parent_frame: tk.Frame,
        dev_mode: bool = False,
        *,
        on_finished: Optional[Callable[[kmle_grading.StationStored, kmle_session.KmleCpxLaunch], None]] = None,
        on_closed: Optional[Callable[[str], None]] = None,
        in_mock_circuit: Optional[Callable[[str], bool]] = None,
        on_open_settings: Optional[Callable[[], None]] = None,
    ) -> None:
        self.frame = parent_frame
        super().__init__(parent_frame, dev_mode=dev_mode)
        self.mode = kmle_cpx.SESSION_MODE
        self._on_finished = on_finished
        self._on_closed = on_closed
        self._in_mock_circuit = in_mock_circuit or (lambda _case_json: False)
        self._on_open_settings = on_open_settings

        self.launch: Optional[kmle_session.KmleCpxLaunch] = None
        self.session_case: Optional[kmle_cpx.SessionCase] = None
        self.prefs = kmle_session.KmlePrefs()
        self.is_mock_station = False
        self.revealed: list[str] = []
        self.announcement = ""
        self.grading = False
        self._station_seconds = 0
        self._warned = False
        self._time_up = False
        self._quiet = False
        self._banner_after_id = None
        self._finding_after_id = None
        self._build_ui()

    # ── build ────────────────────────────────────────────────────────────────

    def _build_ui(self) -> None:
        p = theme.PALETTE
        header = tk.Frame(self.frame, bg=p["primary"])
        header.pack(fill=tk.X)
        left = tk.Frame(header, bg=p["primary"])
        left.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=16, pady=10)
        self._clock_label = tk.Label(left, text="CPX", font=theme.font(10, "bold"),
                                     bg=p["primary"], fg="#bfdbfe", anchor="w")
        self._clock_label.pack(fill=tk.X)
        self._title_label = tk.Label(left, text="", font=theme.font(13, "bold"),
                                     bg=p["primary"], fg=p["on_primary"], anchor="w")
        self._title_label.pack(fill=tk.X)
        self._sheet_button = tk.Button(
            header, text="문제", font=theme.font(10, "bold"), bg=p["primary_dark"],
            fg=p["on_primary"], activebackground=p["primary_bright"],
            activeforeground=p["on_primary"], relief=tk.FLAT, cursor="hand2", padx=14, pady=6,
            borderwidth=0, command=self.toggle_side_panel)
        self._sheet_button.pack(side=tk.RIGHT, padx=16)

        # Announcement ("종료 2분 전") and the latest examination finding, above the conversation.
        self._announce_frame = tk.Frame(self.frame, bg=kc.ANNOUNCE_BG)
        self._announce_label = tk.Label(self._announce_frame, text="", font=theme.font(10, "bold"),
                                        bg=kc.ANNOUNCE_BG, fg=kc.ANNOUNCE_INK, anchor="w")
        self._announce_label.pack(fill=tk.X, padx=16, pady=7)
        self._finding_frame = tk.Frame(self.frame, bg=p["info_bg"], cursor="hand2")
        self._finding_title = tk.Label(self._finding_frame, text="", font=theme.font(10, "bold"),
                                       bg=p["info_bg"], fg=p["info_ink"], anchor="w", cursor="hand2")
        self._finding_title.pack(fill=tk.X, padx=16, pady=(7, 0))
        self._finding_body = kc.WrapLabel(self._finding_frame, text="", font=theme.font(9),
                                          bg=p["info_bg"], fg=p["text"], cursor="hand2")
        self._finding_body.pack(fill=tk.X, padx=16, pady=(0, 7))
        for widget in (self._finding_frame, self._finding_title, self._finding_body):
            widget.bind("<Button-1>", lambda _e: self.show_side_panel())

        self._body = tk.Frame(self.frame, bg=p["bg"])
        self._body.pack(fill=tk.BOTH, expand=True)
        self._side = tk.Frame(self._body, bg=p["bg"], width=kc.px(self.frame, 290))
        self._side.pack(side=tk.RIGHT, fill=tk.Y, padx=(0, 6), pady=6)
        self._side.pack_propagate(False)
        self._side_scroll = ScrollableFrame(self._side, bg=p["bg"])
        self._side_scroll.pack(fill=tk.BOTH, expand=True)
        container = tk.Frame(self._body, bg=p["bg"])
        container.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self._conversation = container
        self._build_session_ui(container)

        # The shared session chrome, made a CPX station's.
        self._start_btn.pack_forget()  # a station is entered from its problem sheet
        self._stop_btn.config(text="■ 진료 종료 및 채점", command=self.ask_end)
        self._turn_end_btn.config(text="말 끝내기  [Space]")
        try:
            # The English pre-session checklist and phrase helper have no place here.
            self._session_paned.forget(self._aids_paned)
        except tk.TclError:
            pass
        self._show_transcript_placeholder()

    def _show_transcript_placeholder(self) -> None:
        tw = getattr(self, "_transcript_text", None)
        if tw is None:
            return
        tw.config(state=tk.NORMAL)
        tw.delete("1.0", tk.END)
        tw.insert(tk.END, "\n\n\n\n")
        tw.insert(tk.END, "환자와의 대화가 여기에 나타납니다\n", "placeholder_title")
        tw.insert(tk.END, "문제지를 읽고 환자에게 인사하며 진료를 시작하세요.", "placeholder_body")
        tw.config(state=tk.DISABLED)

    def _set_typed_demo_controls(self, active: bool) -> None:
        super()._set_typed_demo_controls(active)
        self._start_btn.pack_forget()

    def _set_mic_status(self, state: str, text: str) -> None:
        super()._set_mic_status(state, self._MIC_TEXT.get(text, text))

    # ── side panel: the sheet on the desk, and the findings so far ───────────

    def side_panel_visible(self) -> bool:
        return kc.packed(self._side)

    def show_side_panel(self) -> None:
        if not self.side_panel_visible():
            # Packed ahead of the conversation, so the panel keeps its width
            # and the transcript takes what is left.
            self._side.pack(side=tk.RIGHT, fill=tk.Y, padx=(0, 6), pady=6,
                            before=self._conversation)

    def toggle_side_panel(self) -> None:
        if self.side_panel_visible():
            self._side.pack_forget()
        else:
            self.show_side_panel()

    def _refresh_sheet_button(self) -> None:
        if not self.revealed or not self.prefs.show_findings:
            self._sheet_button.config(text="문제")
        else:
            self._sheet_button.config(text=f"문제·소견 {len(self.revealed)}")

    def _render_side_panel(self) -> None:
        p = theme.PALETTE
        host = self._side_scroll.scrollable_frame
        kc.clear(host)
        session = self.session_case
        if session is None:
            return
        tk.Label(host, text="문제지", font=theme.font(12, "bold"), bg=p["bg"], fg=p["text"],
                 anchor="w").pack(fill=tk.X, pady=(0, 6))
        kc.problem_sheet(host, session.situation_card, complaint_hint=self.prefs.show_complaint,
                         pady=(0, 10))
        if self.prefs.show_checklist_hint:
            kc.section_header(host, "체크리스트 힌트 (초보용)")
            body = kc.card(host, pad=10)
            for section in session.checklist:
                if section.key in (kmle_cpx.SECTION_PPI, kmle_cpx.SECTION_CONTENT):
                    continue
                kc.text_label(body, section.label, size=9, weight="bold", pady=(4, 2))
                for ci in section.items:
                    kc.text_label(body, f"• {ci.item.text}" + (" ★" if ci.item.key else ""), size=9,
                                  weight="bold" if ci.item.key else None)
                    if ci.item.say.strip():
                        kc.text_label(body, f"  \"{ci.item.say}\"", size=8, fg=p["primary"])
        script = session.script
        if self.prefs.show_findings and script is not None and script.exam:
            kc.section_header(host, "진찰 소견 (학습용)")
            findings = kmle_session.revealed_findings(session, self.revealed)
            body = kc.card(host, pad=10)
            if not findings:
                kc.text_label(body, NO_FINDINGS_YET, size=9, fg=p["text_muted"])
            for finding in findings:
                kc.text_label(
                    body,
                    session.maneuver_ko(finding.maneuver) + (" · 통증 있음" if finding.painful else ""),
                    weight="bold", fg=kc.MISSED[0] if finding.painful else None, pady=(2, 0))
                kc.text_label(body, finding.finding, size=9, fg=p["text_muted"], pady=(0, 4))

    # ── starting ─────────────────────────────────────────────────────────────

    def start_station(self, launch: kmle_session.KmleCpxLaunch) -> bool:
        """Enter the room: load `launch` and start the session. False when it did not start."""
        if self._running or self.grading:
            return False
        session = kmle_cpx.session_case(launch.case_json)
        if session is None:
            return False
        self.launch = launch
        self.session_case = session
        self.is_mock_station = bool(kmle_cpx.mock_exam_id(launch.case_json))
        stored = kmle_session.read_prefs()
        # A mock-exam station runs like the exam whatever the practice settings say.
        self.prefs = kmle_session.mock_station_prefs(stored) if self.is_mock_station else stored
        self.revealed = []
        self._warned = False
        self._time_up = False
        self._voice_usage = None
        self._station_seconds = kmle_session.station_seconds(launch.case_json)
        self.current_case = json.loads(launch.case_json)
        self.current_eval = None
        self._title_label.config(text=launch.title)
        self._hide_announcement()
        self._hide_finding()
        self._refresh_sheet_button()
        self._render_side_panel()
        self.show_side_panel()
        self._render_clock(0)
        self._on_start()
        return self._running

    def _on_start(self) -> None:
        if not self.current_case or self.launch is None:
            return
        self._user_muted = False
        self._mic_hardware_available = True
        self._reconnecting = False
        self._connection_failed = False
        backend = queries.get_setting("voice_backend", "gemini")
        if not self.dev_mode:
            from app import api_keys

            if api_keys.voice_key_missing(backend):
                choice = kc.choice_dialog(
                    self.parent_frame, "API 키가 필요해요",
                    "AI 환자의 음성 대화는 본인의 무료 Gemini API 키로 작동합니다. 키가 아직 없다면 "
                    "체험 환자로 먼저 해 볼 수 있어요. 체험 환자는 정해진 대사로 대답하고, 질문은 글로 입력합니다.",
                    [("체험 환자로 시작 (글로 입력)", "demo", "accent"),
                     ("설정에서 키 입력하기", "key", "primary"),
                     ("취소", "cancel", "ghost")],
                )
                if choice == "demo":
                    queries.set_setting("voice_backend", "demo")
                    queries.set_setting("feedback_backend", "demo")
                    backend = "demo"
                else:
                    if choice == "key" and self._on_open_settings is not None:
                        self._on_open_settings()
                    self._notify_closed("")
                    return
        self._typed_demo = (not self.dev_mode) and backend == "demo"
        self._session_id = None
        try:
            self._begin_session()
        except Exception as exc:  # noqa: BLE001 - rolled back to a retryable screen
            self._handle_start_failure(exc)
            self._notify_closed("")

    def _begin_session(self) -> None:
        from app.ui import coach

        # The base start prints English first-session coaching into the transcript
        # and marks it seen. Neither belongs to this track: keep the lines out,
        # and leave the flag for the learner's first English session.
        tip_seen = queries.get_setting(coach.KEY_SESSION_TIP, "false")
        self._quiet = True
        try:
            super()._begin_session()
        finally:
            self._quiet = False
        if queries.get_setting(coach.KEY_SESSION_TIP, "false") != tip_seen:
            queries.set_setting(coach.KEY_SESSION_TIP, tip_seen)
        # English pronunciation analysis never runs on a Korean station.
        self._pron_capture_enabled = False
        kmle_queries.stamp_station_row(
            self._session_id, case_name=self.launch.title, case_id=self.launch.case_id,
            raw_case_json=self.launch.case_json,
        )
        if self._typed_demo:
            self._append_system_message(
                "체험 환자: 정해진 대사로 대답합니다. 아래 입력창에 한국어로 질문을 쓰고 Enter를 누르세요. "
                "API 키를 연결하면 음성으로 진료하고 실제 대화로 채점받을 수 있어요."
            )
        elif self.dev_mode:
            self._append_system_message("개발 모드: 정해진 대사가 자동으로 재생됩니다 (API 호출 없음).")
        else:
            self._append_system_message("입실했습니다. 환자에게 인사하고 진료를 시작하세요.")

    def _build_system_prompt(self) -> str:
        return kmle_session.live_system_prompt(self.launch.case_json)

    def _extra_voice_config(self) -> dict:
        # Without it OpenAI Realtime often writes Korean speech down as
        # English-sounding text, which the examination detector and the grader then read.
        from app.voice import voice_catalog
        provider = getattr(self,'_active_voice_backend','gemini')
        gender = voice_catalog.gender_constraint_for('kmle_cpx',self.launch.case_json)
        config = {'transcription_language':kmle_session.TRANSCRIPTION_LANGUAGE,'speech_language':'ko-KR'}
        if provider in ('gemini','openai'):
            config['voice_name'] = voice_catalog.random_voice(provider,gender).name
        return config

    def _resolve_time_limit(self) -> Optional[int]:
        # The station clock below owns the time limit and its Korean announcements.
        return None

    def _should_show_demo_case_picker(self) -> bool:
        return False

    def _prepare_investigation_state(self) -> None:
        # A CPX sheet prints the results in hand itself; the English order/result flow is unused.
        self._available_results = []
        self._authored_investigation_events = []
        self._pending_investigation_events = []
        self._revealed_investigation_events = []

    # ── during the station ───────────────────────────────────────────────────

    def _append_system_message(self, text: str) -> None:
        if self._quiet:
            return
        super()._append_system_message(text)

    def _append_transcript_turn(self, role: str, text: str, turn_index: int, audio_path: str = "") -> None:
        tw = self._transcript_text
        tw.config(state=tk.NORMAL)
        learner = role in ("user", "doctor")
        tw.insert(tk.END, ("학생의사 (나)" if learner else "환자") + "\n", "turn_label")
        # The bubble colour stops at the end of the line; the gap below is plain.
        tw.insert(tk.END, f"{text}\n", "user" if learner else "patient")
        tw.insert(tk.END, "\n")
        tw.config(state=tk.DISABLED)
        if getattr(self, "_transcript_autoscroll", True):
            tw.see(tk.END)

    def _handle_event(self, event: dict) -> None:
        if event.get("type") == "transcript" and event.get("role", "user") == "user":
            # No keepsake clip and no pronunciation spool for a Korean turn: a CPX
            # row stores the words only.
            self._turn_audio_buffer.clear()
        super()._handle_event(event)

    def _on_user_turn(self, text: str) -> None:
        if self.session_case is None:
            return
        before = len(self.revealed)
        self.revealed = kmle_session.detect_exam_maneuvers(self.session_case, text, self.revealed)
        if len(self.revealed) > before:
            self._on_examination_performed()

    def _on_examination_performed(self) -> None:
        self._refresh_sheet_button()
        if not self.prefs.show_findings:
            return
        self._render_side_panel()
        finding = kmle_session.latest_exam_finding(self.session_case, self.revealed)
        if finding is None:
            return
        self._finding_title.config(
            text=f"진찰 소견 · {self.session_case.maneuver_ko(finding.maneuver)}"
                 + (" (통증 있음)" if finding.painful else ""))
        self._finding_body.config(text=finding.finding)
        if not kc.packed(self._finding_frame):
            self._finding_frame.pack(fill=tk.X, before=self._body)
        if self._finding_after_id is not None:
            self.parent_frame.after_cancel(self._finding_after_id)
        self._finding_after_id = self.parent_frame.after(BANNER_MS, self._hide_finding)

    def finding_banner_visible(self) -> bool:
        return kc.packed(self._finding_frame)

    def _hide_finding(self) -> None:
        self._finding_after_id = None
        self._finding_frame.pack_forget()

    # ── the station clock ────────────────────────────────────────────────────

    def _tick_timer(self) -> None:
        if not self._running or not self._start_time:
            return
        self.apply_clock(int(time.time() - self._start_time))
        if self._running:
            self._timer_after_id = self.parent_frame.after(500, self._tick_timer)

    def apply_clock(self, elapsed: int) -> None:
        """Draw the clock at `elapsed` seconds and make whatever announcements are due."""
        self._render_clock(elapsed)
        for event in kmle_session.station_clock_events(
            elapsed, self._station_seconds, warned=self._warned, time_up=self._time_up,
            strict_timer=self.prefs.strict_timer,
        ):
            if event.kind == "warning":
                self._warned = True
            else:
                self._time_up = True
            self.announce(event.announcement)
            kmle_chime.play(event.double_chime)
            if event.finish and self._running:
                self._on_stop()
                return

    def _render_clock(self, elapsed: int) -> None:
        total = self._station_seconds
        text = f"CPX · {elapsed // 60:02d}:{elapsed % 60:02d}"
        over = total > 0 and elapsed >= total
        last_two = total > 0 and not over and elapsed >= total - kmle_session.WARNING_SECONDS
        if total > 0:
            text += f" / {total // 60:02d}:00"
        if over:
            text += " · 시험 종료"
        elif last_two:
            text += " · 종료 2분 전"
        self._clock_label.config(text=text, fg="#ffd54f" if (over or last_two) else "#bfdbfe")
        self._timer_label.config(text=f"⏱ {elapsed // 60:02d}:{elapsed % 60:02d}",
                                 foreground="#d97706" if (over or last_two) else "#374151")

    def announce(self, message: str, *, sticky: bool = False) -> None:
        self.announcement = message
        self._announce_label.config(text=message)
        if not kc.packed(self._announce_frame):
            self._announce_frame.pack(fill=tk.X, before=self._body)
        if self._banner_after_id is not None:
            self.parent_frame.after_cancel(self._banner_after_id)
            self._banner_after_id = None
        if not sticky:
            self._banner_after_id = self.parent_frame.after(BANNER_MS, self._hide_announcement)

    def _hide_announcement(self) -> None:
        self._banner_after_id = None
        self.announcement = ""
        self._announce_frame.pack_forget()

    # ── ending and grading ───────────────────────────────────────────────────

    def ask_end(self) -> None:
        """The 진료 종료 button: confirm, and outside a mock exam offer to leave ungraded."""
        if not self._running:
            return
        choices = [("진료 종료 및 채점", "finish", "primary"), ("계속 진료하기", "keep", "neutral")]
        if not self.is_mock_station:
            choices.append(("채점하지 않고 나가기", "discard", "ghost"))
        choice = kc.choice_dialog(
            self.parent_frame, "진료를 마칠까요?",
            "대화 기록으로 체크리스트, 환자-의사 관계(PPI), 의학 내용을 채점합니다. 20초쯤 걸려요.",
            choices,
        )
        if choice == "finish":
            self._on_stop()
        elif choice == "discard":
            self._on_stop(discard=True)

    def _finish_session(self, duration: int, discard: bool = False) -> None:
        """A CPX station's whole ending. Replaces the English analysis pipeline outright."""
        self._drain_queue()
        self._set_typed_demo_controls(False)
        self._timer_label.pack_forget()
        self._pron_audio_buffer.clear()
        self._turn_audio_buffer.clear()
        self._hide_finding()
        launch = self.launch
        session_id = self._session_id
        if launch is None or session_id is None:
            self._notify_closed("")
            return
        turns = [(str(t.get("role", "")), str(t.get("text", ""))) for t in self._transcript]
        in_mock = self._in_mock_circuit(launch.case_json)
        learner_turns = kmle_session.learner_turn_count(kmle_grading.stored_turns(turns))
        if not in_mock and (discard or learner_turns == 0):
            kmle_queries.mark_discarded(session_id, duration)
            self._hide_announcement()
            result = kmle_session.ungraded_result(launch.case_json,kmle_grading.stored_turns(turns),session_id,launch.title)
            if result is not None and self._on_finished is not None:
                self._on_finished(kmle_grading.StationStored(session_id,None,result=result),launch)
                return
            self._notify_closed(
                "채점하지 않고 나왔어요." if discard else "말한 내용이 없어 채점하지 않았어요."
            )
            return

        self.grading = True
        self._analysis_running = True  # the main window's quit guard reads this
        self.announce("채점하는 중이에요… 잠시만 기다려 주세요.", sticky=True)
        voice_usage = self._voice_usage
        dev_mode = self.dev_mode
        kc.run_in_background(
            self.parent_frame,
            lambda: kmle_grading.finish_station(
                session_id, launch.case_json, turns, duration,
                in_mock=in_mock, dev_mode=dev_mode, voice_usage=voice_usage,
            ),
            lambda stored, error: self._on_graded(stored, error, launch, session_id),
        )

    def _on_graded(self, stored, error, launch, session_id) -> None:
        self.grading = False
        self._analysis_running = False
        self._hide_announcement()
        if error is not None:
            stored = kmle_grading.StationStored(session_id, None, str(error) or type(error).__name__)
        if self._on_finished is not None:
            self._on_finished(stored, launch)

    def _notify_closed(self, message: str) -> None:
        if self._on_closed is not None:
            self._on_closed(message)
