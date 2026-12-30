"""First run for the Korean CPX track, in Korean (Android `KmleOnboardingScreen`).

The English onboarding is about practising medical English, which is not what
someone who picked this track came for. This says what the CPX practice does,
and connects a free Gemini key (verified before it is saved) or starts without
one — study sheets and the offline demo patient work either way.

Android shows it in place of the English onboarding. The desktop wizard asks for
the practice experience on its last step, after keys and language, and the track
can also be switched on later from Preferences — so here it is shown once, the
first time the CPX experience is entered, whichever way the learner got there.
"""
from __future__ import annotations

import tkinter as tk
import webbrowser
from tkinter import ttk
from typing import Callable, Optional

from app import api_keys
from app.api import models_fetcher
from app.db import queries
from app.ui import dialogs, theme
from app.ui import kmle_common as kc

SEEN_KEY = "kmle_onboarding_seen"
AI_STUDIO_URL = "https://aistudio.google.com/apikey"

INTRO = (
    "국시 실기 진료문항을 그대로 연습합니다. 문제지를 읽고 한국어 표준화 환자와 12분 동안 진료하면, "
    "체크리스트·환자-의사 관계(PPI)·의학 내용으로 바로 채점해 드려요."
)
FEATURES = (
    "국시 48개 임상표현 전부 + 보충 스테이션, 1,100개가 넘는 증례",
    "2026년 국시 형식 문제지 · 종료 2분 전 알림 · 실전 모의고사",
    "친구와 역할극을 녹음하면 AI가 채점 (친구용 환자 대본 제공)",
    "놓친 항목, 모범 멘트, 실제 진찰 소견까지 보여 주는 결과표",
    "무료 · 광고 없음 · 기록은 이 기기에만 저장",
)
KEY_GUIDE = (
    "AI 환자와 채점은 본인의 Gemini API 키로 작동합니다. Google AI Studio에서 무료 키를 만들면 비용 없이 쓸 수 있어요.\n"
    "1. 아래 버튼으로 AI Studio를 열고 Google 계정으로 로그인\n2. 'Create API key'로 키 만들기\n"
    "3. 키를 복사해 아래에 붙여넣기"
)
PRIVACY = (
    "무료 등급에서는 Google이 대화 내용을 서비스 개선에 쓸 수 있어요. 실제 환자 정보나 개인 정보는 말하지 마세요."
)
FORMAT_ERROR = "Gemini 키 형식이 아니에요. 'AIza'로 시작하는 키를 붙여넣어 주세요."
VERIFY_FAILED = "키를 확인하지 못했어요. 다시 확인해 주세요."
HAS_KEY_NOTE = "Gemini 키가 이미 연결되어 있어요. 바로 시작할 수 있습니다."


def should_show() -> bool:
    return queries.get_setting(SEEN_KEY, "false") != "true"


def mark_seen() -> None:
    queries.set_setting(SEEN_KEY, "true")


class KmleOnboardingDialog:
    def __init__(self, parent: tk.Misc, on_done: Optional[Callable[[], None]] = None,
                 verify: Callable[[str, str], object] = models_fetcher.verify_and_fetch_models) -> None:
        p = theme.PALETTE
        self._on_done = on_done
        self._verify = verify
        self._closed = False
        self.verifying = False
        self.error = ""

        self.win = tk.Toplevel(parent)
        self.win.title("CPX 연습 시작하기")
        self.win.configure(bg=p["bg"])
        scale = dialogs.dpi_scale(self.win)
        self.win.protocol("WM_DELETE_WINDOW", self.start_without_key)

        body = tk.Frame(self.win, bg=p["bg"])
        body.pack(fill=tk.BOTH, expand=True, padx=24, pady=20)
        body.columnconfigure(0, weight=1, uniform="onboard")
        body.columnconfigure(1, weight=1, uniform="onboard")
        body.rowconfigure(0, weight=1)

        # What the track is, on the left.
        left = tk.Frame(body, bg=p["bg"])
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 22))
        kc.text_label(left, "⚕", size=26, fg=p["primary"])
        kc.text_label(left, "CPX, 혼자서도 친구와도", size=17, weight="bold", pady=(0, 8))
        kc.text_label(left, INTRO, size=10, pady=(0, 12))
        features = kc.card(left)
        for line in FEATURES:
            kc.text_label(features, f"• {line}", size=9, pady=(0, 3))

        # Getting started, on the right.
        right = tk.Frame(body, bg=p["bg"])
        right.grid(row=0, column=1, sticky="nsew")
        kc.text_label(right, "시작하기", size=12, weight="bold", pady=(0, 6))
        self.has_key = bool(api_keys.active_key("gemini"))
        if self.has_key:
            kc.text_label(right, HAS_KEY_NOTE, size=10, fg=kc.DONE[0], pady=(0, 12))
            ttk.Button(right, text="시작", style=theme.PRIMARY_BUTTON,
                       command=self.finish).pack(fill=tk.X, ipady=4)
        else:
            kc.text_label(right, KEY_GUIDE, size=9, pady=(0, 8))
            ttk.Button(right, text="무료 키 만들기 (AI Studio)",
                       command=lambda: webbrowser.open(AI_STUDIO_URL)).pack(anchor="w", pady=(0, 10))
            tk.Label(right, text="Gemini API 키", font=theme.font(9, "bold"), bg=p["bg"],
                     fg=p["text"], anchor="w").pack(fill=tk.X)
            self.key_var = tk.StringVar()
            self.key_var.trace_add("write", lambda *_: self._on_draft_changed())
            entry = ttk.Entry(right, textvariable=self.key_var, show="•")
            entry.pack(fill=tk.X, pady=(2, 4))
            entry.bind("<Return>", lambda _e: self.verify_and_start())
            self._status = kc.WrapLabel(right, text="", font=theme.font(9), bg=p["bg"],
                                        fg=kc.MISSED[0])
            self._status.pack(fill=tk.X, pady=(0, 6))
            self._verify_button = ttk.Button(right, text="키 확인하고 시작", style=theme.PRIMARY_BUTTON,
                                             command=self.verify_and_start, state=tk.DISABLED)
            self._verify_button.pack(fill=tk.X, ipady=4)
            kc.text_label(right, PRIVACY, size=8, fg=p["text_muted"], pady=(8, 0))
            tk.Frame(right, bg=p["border"], height=1).pack(fill=tk.X, pady=12)
            ttk.Button(right, text="키 없이 먼저 둘러보기 (공부하기·체험 환자)",
                       command=self.start_without_key).pack(fill=tk.X)

        dialogs.place_window(self.win, parent, 860, 540, scale=scale, min_size=(700, 460))

    # ── key entry ────────────────────────────────────────────────────────────

    def _on_draft_changed(self) -> None:
        self.error = ""
        self._render_status()

    def _render_status(self) -> None:
        if self.has_key or not kc.alive(self.win):
            return
        p = theme.PALETTE
        draft = self.key_var.get().strip()
        if self.verifying:
            self._status.config(text="키를 확인하는 중…", fg=p["text_muted"])
        else:
            self._status.config(text=self.error, fg=kc.MISSED[0])
        self._verify_button.config(
            state=tk.NORMAL if draft and not self.verifying else tk.DISABLED)

    def verify_and_start(self) -> None:
        """Check the pasted key with the provider, save it, and finish (`verify()`)."""
        if self.has_key or self.verifying:
            return
        clean = api_keys.normalize_pasted_gemini_key(self.key_var.get())
        self.key_var.set(clean)
        if not api_keys.looks_like_gemini_key(clean):
            self.error = FORMAT_ERROR
            self._render_status()
            return
        self.verifying = True
        self.error = ""
        self._render_status()
        kc.run_in_background(self.win, lambda: self._verify("gemini", clean),
                             lambda result, error: self._on_verified(clean, result, error))

    def _on_verified(self, key: str, result, error) -> None:
        self.verifying = False
        status = getattr(result, "status", None)
        if error is None and status == models_fetcher.VERIFIED and key == self.key_var.get().strip():
            api_keys.apply_and_persist({api_keys.ENV_NAMES["gemini"]: key}, source="kmle_onboarding")
            # The track runs on this one key: live voice and grading both.
            queries.set_setting("voice_backend", "gemini")
            queries.set_setting("feedback_backend", "gemini")
            self.finish()
            return
        message = str(getattr(result, "message", "") or "").strip()
        self.error = message or VERIFY_FAILED
        self._render_status()

    # ── leaving ──────────────────────────────────────────────────────────────

    def start_without_key(self) -> None:
        """키 없이 둘러보기 (`completeOnboardingWithDemo`): the offline demo patient, typed."""
        if not api_keys.active_key("gemini") and not api_keys.active_key("openai"):
            queries.set_setting("voice_backend", "demo")
            queries.set_setting("feedback_backend", "demo")
        self.finish()

    def finish(self) -> None:
        if self._closed:
            return
        self._closed = True
        mark_seen()
        try:
            self.win.destroy()
        except tk.TclError:
            pass
        if self._on_done is not None:
            self._on_done()
