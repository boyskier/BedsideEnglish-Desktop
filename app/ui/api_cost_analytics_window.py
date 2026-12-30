"""UI-06 — API cost analytics: what a learner's own API keys have actually
billed, per session and per provider, kept visibly separate from each
provider's own official usage dashboard.

Port of Android `ui/screens/ApiCostAnalyticsScreen.kt`. `LOG-22`
(`cost_tracker.py`, `api_cost_recorder.py`) already computes and persists
every number this screen reads — this module is render-only.
"""
from __future__ import annotations

import tkinter as tk
import webbrowser
from tkinter import ttk
from typing import Optional

from app.analysis import cost_tracker
from app.db import queries

_AI_STUDIO_URL = "https://aistudio.google.com/usage"

_PROVIDER_BADGE = {
    "claude": ("Claude", "#7c3aed"),
    "gemini": ("Gemini", "#2563eb"),
    "openai": ("OpenAI", "#059669"),
    "demo": ("Demo", "#9ca3af"),
    "skipped": ("No Analysis", "#9ca3af"),
}


def _provider_of(session: dict) -> str:
    """Best-effort provider for a stored session — `analysis_model` isn't
    normalized to a provider key, so fall back to substring matching before
    the demo/skipped default."""
    model = str(session.get("analysis_model") or "").lower()
    if not model:
        pass
    else:
        pricing = cost_tracker.lookup_model_pricing(model)
        if pricing is not None:
            return pricing.provider
        if "claude" in model:
            return "claude"
        if "gemini" in model:
            return "gemini"
        if "gpt" in model or "o1" in model or "o3" in model:
            return "openai"

    has_analysis = bool(session.get("summary_feedback") or session.get("raw_claude_response"))
    if has_analysis:
        return "claude"  # historical default backend before analysis_model was stored

    # No analysis ran. If voice was a real paid backend, this session still
    # cost real money — labeling it "Demo" would say the whole session was
    # free, which is false (docs/parity/specs/UI-06.md §ProviderBadge).
    backend = str(session.get("voice_backend") or "").lower()
    if backend in ("gemini", "openai") and float(session.get("total_cost_usd") or 0) > 0:
        return "skipped"
    return "demo"


def _is_reportable(session: dict) -> bool:
    """Android's `reports` filter — a session with genuinely nothing to cost."""
    if session.get("summary_feedback") or session.get("raw_claude_response"):
        return True
    backend = str(session.get("voice_backend") or "").lower()
    return backend in ("gemini", "openai") and int(session.get("duration_seconds") or 0) > 0


class ApiCostAnalyticsWindow:
    def __init__(self, parent: tk.Misc):
        from app.i18n import t
        from app.ui import dialogs, theme
        self.top = tk.Toplevel(parent)
        self.top.title(t("cost.window_title", "API Cost Analytics"))
        dialogs.place_window(self.top, parent, 780, 640, min_size=(620, 480))
        self.top.configure(bg=theme.PALETTE["bg"])
        # Korean CPX stations spend the same API budget, so the cost report is the
        # one English-side screen that asks for them too.
        self._sessions = [
            s for s in queries.list_sessions(limit=5000, include_kmle=True) if _is_reportable(s)
        ]
        self._events = queries.get_api_usage_events(limit=200)
        self._expanded: set[int] = set()
        self._build()

    def _build(self) -> None:
        from app.i18n import t
        from app.ui import theme
        p = theme.PALETTE

        header = tk.Frame(self.top, bg=p["surface"])
        header.pack(fill=tk.X)
        row = tk.Frame(header, bg=p["surface"])
        row.pack(fill=tk.X, padx=12, pady=(10, 4))
        tk.Label(row, text="💰", font=("Segoe UI", 18), bg=p["surface"]).pack(side=tk.LEFT, padx=(0, 8))
        title_col = tk.Frame(row, bg=p["surface"])
        title_col.pack(side=tk.LEFT, fill=tk.X, expand=True)
        tk.Label(title_col, text=t("cost.title", "API Cost Analytics"),
                 font=("Segoe UI", 13, "bold"), bg=p["surface"], fg=p["text"]).pack(anchor="w")
        tk.Label(title_col, text=t("cost.subtitle", "What your own API keys have billed, locally estimated."),
                 font=("Segoe UI", 9), bg=p["surface"], fg=p["text_muted"]).pack(anchor="w")
        ttk.Button(row, text="✕", width=3, command=self.top.destroy).pack(side=tk.RIGHT)

        canvas = tk.Canvas(self.top, bg=p["bg"], highlightthickness=0)
        vsb = ttk.Scrollbar(self.top, orient=tk.VERTICAL, command=canvas.yview)
        canvas.configure(yscrollcommand=vsb.set)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)
        canvas.pack(fill=tk.BOTH, expand=True)
        body = tk.Frame(canvas, bg=p["bg"])
        canvas.create_window((0, 0), window=body, anchor="nw")
        body.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))

        self._build_kpi_cards(body)
        self._build_token_card(body)
        self._build_other_events_card(body)
        self._build_session_list(body)
        tk.Frame(body, bg=p["bg"], height=24).pack()

    # ── KPI + token cards ────────────────────────────────────────────────────

    def _build_kpi_cards(self, parent: tk.Widget) -> None:
        from app.i18n import t
        from app.ui import theme
        p = theme.PALETTE

        total_cost = sum(float(s.get("total_cost_usd") or 0) for s in self._sessions)
        total_cost += sum(e.get("cost_usd") or 0 for e in self._events)
        analysis_cost = sum(float(s.get("claude_cost_usd") or 0) for s in self._sessions)
        voice_cost = sum(float(s.get("voice_cost_usd") or 0) for s in self._sessions)
        other_cost = sum(e.get("cost_usd") or 0 for e in self._events)
        any_estimated = any(s.get("cost_estimated") for s in self._sessions) or bool(
            [e for e in self._events if e.get("estimated")])
        n_sessions = len(self._sessions)
        avg = (total_cost / n_sessions) if n_sessions else 0.0

        row = tk.Frame(parent, bg=p["bg"])
        row.pack(fill=tk.X, padx=12, pady=(10, 4))

        cost_card = tk.Frame(row, bg=p["surface"], highlightbackground=p["border"], highlightthickness=1)
        cost_card.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 6))
        title = t("cost.total_cost", "Total cost")
        if any_estimated:
            title += "  · " + t("cost.estimated_suffix", "Estimated")
        tk.Label(cost_card, text=title, font=("Segoe UI", 9, "bold"), bg=p["surface"],
                 fg=p["text_muted"]).pack(anchor="w", padx=10, pady=(10, 0))
        tk.Label(cost_card, text=f"${total_cost:.4f}", font=("Segoe UI", 18, "bold"),
                 bg=p["surface"], fg=p["text"]).pack(anchor="w", padx=10)
        subtitle = t("cost.cost_breakdown", "Analysis: ${a} / Voice: ${b}", a=f"{analysis_cost:.4f}",
                     b=f"{voice_cost:.4f}")
        if other_cost:
            subtitle += " / " + t("cost.other_suffix", "Other: ${c}", c=f"{other_cost:.4f}")
        tk.Label(cost_card, text=subtitle, font=("Segoe UI", 8), bg=p["surface"],
                 fg=p["text_muted"], wraplength=260, justify=tk.LEFT).pack(
            anchor="w", padx=10, pady=(0, 10))

        sessions_card = tk.Frame(row, bg=p["surface"], highlightbackground=p["border"], highlightthickness=1)
        sessions_card.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(6, 0))
        tk.Label(sessions_card, text=t("cost.sessions_analyzed", "Sessions analyzed"),
                 font=("Segoe UI", 9, "bold"), bg=p["surface"], fg=p["text_muted"]).pack(
            anchor="w", padx=10, pady=(10, 0))
        tk.Label(sessions_card, text=str(n_sessions), font=("Segoe UI", 18, "bold"),
                 bg=p["surface"], fg=p["text"]).pack(anchor="w", padx=10)
        tk.Label(sessions_card, text=t("cost.avg_per_session", "${avg} average per session",
                                        avg=f"{avg:.4f}"),
                 font=("Segoe UI", 8), bg=p["surface"], fg=p["text_muted"]).pack(
            anchor="w", padx=10, pady=(0, 10))

    def _build_token_card(self, parent: tk.Widget) -> None:
        from app.i18n import t
        from app.ui import theme
        p = theme.PALETTE
        input_tokens = sum(int(s.get("claude_input_tokens") or 0) for s in self._sessions)
        output_tokens = sum(int(s.get("claude_output_tokens") or 0) for s in self._sessions)
        total = input_tokens + output_tokens

        card = tk.Frame(parent, bg=p["surface"], highlightbackground=p["border"], highlightthickness=1)
        card.pack(fill=tk.X, padx=12, pady=6)
        head = tk.Frame(card, bg=p["surface"])
        head.pack(fill=tk.X, padx=10, pady=(10, 2))
        tk.Label(head, text=t("cost.token_usage", "Token usage"), font=("Segoe UI", 10, "bold"),
                 bg=p["surface"], fg=p["text"]).pack(side=tk.LEFT)
        tk.Label(head, text=f"{total:,}", font=("Segoe UI", 10, "bold"), bg=p["surface"],
                 fg=p["text_muted"]).pack(side=tk.RIGHT)
        cols = tk.Frame(card, bg=p["surface"])
        cols.pack(fill=tk.X, padx=10, pady=(0, 10))
        for label, value in [(t("cost.input_tokens", "Input"), input_tokens),
                              (t("cost.output_tokens", "Output"), output_tokens)]:
            col = tk.Frame(cols, bg=p["surface"])
            col.pack(side=tk.LEFT, fill=tk.X, expand=True)
            tk.Label(col, text=f"{value:,}", font=("Segoe UI", 14, "bold"), bg=p["surface"],
                     fg=p["primary_bright"]).pack(anchor="w")
            tk.Label(col, text=label, font=("Segoe UI", 8), bg=p["surface"],
                     fg=p["text_muted"]).pack(anchor="w")

    def _build_other_events_card(self, parent: tk.Widget) -> None:
        from app.i18n import t
        from app.ui import theme
        p = theme.PALETTE
        if not self._events:
            return
        card = tk.Frame(parent, bg=p["surface"], highlightbackground=p["border"], highlightthickness=1)
        card.pack(fill=tk.X, padx=12, pady=6)
        tk.Label(card, text=t("cost.other_calls", "Other API calls"), font=("Segoe UI", 10, "bold"),
                 bg=p["surface"], fg=p["text"]).pack(anchor="w", padx=10, pady=(10, 4))
        for event in self._events[:3]:
            label = f"{event.get('provider', '')} · {event.get('operation', '')}"
            if event.get("estimated"):
                label += "  · " + t("cost.estimated_suffix", "Estimated")
            row = tk.Frame(card, bg=p["surface"])
            row.pack(fill=tk.X, padx=10, pady=2)
            tk.Label(row, text=label, font=("Segoe UI", 9), bg=p["surface"], fg=p["text"]).pack(
                side=tk.LEFT)
            tk.Label(row, text=f"${float(event.get('cost_usd') or 0):.4f}", font=("Segoe UI", 9, "bold"),
                     bg=p["surface"], fg=p["text_muted"]).pack(side=tk.RIGHT)
        tk.Frame(card, bg=p["surface"], height=6).pack()

    # ── session list ─────────────────────────────────────────────────────────

    def _build_session_list(self, parent: tk.Widget) -> None:
        from app.i18n import t
        from app.ui import theme
        p = theme.PALETTE

        head = tk.Frame(parent, bg=p["bg"])
        head.pack(fill=tk.X, padx=12, pady=(10, 4))
        tk.Label(head, text=t("cost.session_breakdown", "Session cost breakdown"),
                 font=("Segoe UI", 10, "bold"), bg=p["bg"], fg=p["text"]).pack(side=tk.LEFT)
        links = tk.Frame(head, bg=p["bg"])
        links.pack(side=tk.RIGHT)
        ai_studio = tk.Label(links, text=t("cost.view_ai_studio", "View in AI Studio"),
                              font=("Segoe UI", 8, "underline"), bg=p["bg"], fg=p["info_ink"],
                              cursor="hand2")
        ai_studio.pack(side=tk.LEFT, padx=(0, 10))
        ai_studio.bind("<Button-1>", lambda _e: webbrowser.open(_AI_STUDIO_URL))
        pricing = tk.Label(links, text=t("cost.view_pricing", "View pricing"),
                            font=("Segoe UI", 8, "underline"), bg=p["bg"], fg=p["info_ink"],
                            cursor="hand2")
        pricing.pack(side=tk.LEFT)
        pricing.bind("<Button-1>", lambda _e: self._open_pricing_dialog())

        if not self._sessions:
            empty = tk.Frame(parent, bg=p["surface"], highlightbackground=p["border"],
                              highlightthickness=1)
            empty.pack(fill=tk.X, padx=12, pady=6)
            tk.Label(empty, text="🕐", font=("Segoe UI", 20), bg=p["surface"]).pack(pady=(16, 4))
            tk.Label(empty, text=t("cost.no_sessions", "No costed sessions yet."),
                     font=("Segoe UI", 9), bg=p["surface"], fg=p["text_muted"]).pack(pady=(0, 16))
            return

        for session in self._sessions:
            self._render_session_card(parent, session)

    def _render_session_card(self, parent: tk.Widget, session: dict) -> None:
        from app.i18n import t
        from app.ui import theme
        p = theme.PALETTE
        session_id = session.get("id")
        provider = _provider_of(session)
        label, color = _PROVIDER_BADGE.get(provider, ("?", "#9ca3af"))

        card = tk.Frame(parent, bg=p["surface"], highlightbackground=p["border"], highlightthickness=1)
        card.pack(fill=tk.X, padx=12, pady=4)
        head = tk.Frame(card, bg=p["surface"], cursor="hand2")
        head.pack(fill=tk.X, padx=10, pady=8)
        badge = tk.Label(head, text=label, font=("Segoe UI", 8, "bold"), bg=color, fg="#ffffff",
                          padx=6, pady=1)
        badge.pack(side=tk.LEFT)
        case_name = session.get("case_name") or t("cost.encounter_n", "Encounter #{id}", id=session_id)
        name_lbl = tk.Label(head, text=case_name, font=("Segoe UI", 9), bg=p["surface"], fg=p["text"])
        name_lbl.pack(side=tk.LEFT, padx=(8, 0))
        cost = float(session.get("total_cost_usd") or 0)
        cost_text = f"${cost:.4f}"
        if session.get("cost_estimated"):
            cost_text += " " + t("cost.estimated_suffix", "Estimated")
        cost_lbl = tk.Label(head, text=cost_text, font=("Segoe UI", 9, "bold"), bg=p["surface"],
                             fg=p["text"])
        cost_lbl.pack(side=tk.RIGHT)
        arrow = tk.Label(head, text=("▲" if session_id in self._expanded else "▼"),
                          font=("Segoe UI", 8), bg=p["surface"], fg=p["text_muted"])
        arrow.pack(side=tk.RIGHT, padx=(0, 8))
        for widget in (head, badge, name_lbl, arrow):
            widget.bind("<Button-1>", lambda _e, sid=session_id: self._toggle_session(sid))

        detail_bg = "#f9fafb"
        analysis_row = tk.Frame(card, bg=detail_bg)
        analysis_row.pack(fill=tk.X, padx=10)
        analysis_used = bool(session.get("analysis_model"))
        analysis_text = (
            f"🧠 {session.get('analysis_model')} · "
            f"{session.get('claude_input_tokens') or 0}/{session.get('claude_output_tokens') or 0} tok"
            if analysis_used else "🧠 " + t("cost.no_analysis_used", "API not used")
        )
        tk.Label(analysis_row, text=analysis_text, font=("Segoe UI", 8),
                 bg=detail_bg, fg=p["text"] if analysis_used else p["text_subtle"]).pack(
            anchor="w", pady=1)

        voice_exact = bool(session.get("voice_usage_exact"))
        voice_backend = session.get("voice_backend") or "—"
        if voice_exact:
            voice_text = f"🎙 {voice_backend} · exact usage"
        else:
            voice_text = f"🎙 {voice_backend} · {session.get('duration_seconds') or 0}s " + t(
                "cost.estimated_suffix", "Estimated")
        tk.Label(analysis_row, text=voice_text, font=("Segoe UI", 8), bg=detail_bg,
                 fg=p["text"]).pack(anchor="w", pady=(0, 6))

        if session_id in self._expanded:
            self._render_session_expanded_detail(card, session, detail_bg)

    def _render_session_expanded_detail(self, parent: tk.Widget, session: dict, bg: str) -> None:
        from app.i18n import t
        from app.ui import theme
        p = theme.PALETTE
        detail = tk.Frame(parent, bg=bg)
        detail.pack(fill=tk.X, padx=10, pady=(0, 8))
        duration = int(session.get("duration_seconds") or 0)
        tk.Label(detail, text=t("cost.session_length", "Session length: {m}:{s:02d}",
                                 m=duration // 60, s=duration % 60),
                 font=("Segoe UI", 8), bg=bg, fg=p["text_muted"]).pack(anchor="w")
        cached = int(session.get("claude_cached_tokens") or 0)
        if cached:
            tk.Label(detail, text=t("cost.cached_tokens", "Cached input tokens: {n}", n=cached),
                     font=("Segoe UI", 8), bg=bg, fg=p["text_muted"]).pack(anchor="w")

    def _toggle_session(self, session_id: Optional[int]) -> None:
        if session_id is None:
            return
        if session_id in self._expanded:
            self._expanded.discard(session_id)
        else:
            self._expanded.add(session_id)
        for child in self.top.winfo_children():
            child.destroy()
        self._build()

    # ── pricing reference dialog ─────────────────────────────────────────────

    def _open_pricing_dialog(self) -> None:
        from app.i18n import t
        dlg = tk.Toplevel(self.top)
        dlg.title(t("cost.pricing_title", "Pricing reference"))
        dlg.geometry("560x480")
        nb = ttk.Notebook(dlg)
        nb.pack(fill=tk.BOTH, expand=True, padx=8, pady=8)
        for provider in ("claude", "gemini", "openai"):
            tab = tk.Frame(nb, bg="#ffffff")
            nb.add(tab, text=_PROVIDER_BADGE[provider][0])
            self._build_pricing_tab(tab, provider)

    def _build_pricing_tab(self, parent: tk.Widget, provider: str) -> None:
        from app.i18n import t
        canvas = tk.Canvas(parent, bg="#ffffff", highlightthickness=0)
        vsb = ttk.Scrollbar(parent, orient=tk.VERTICAL, command=canvas.yview)
        canvas.configure(yscrollcommand=vsb.set)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)
        canvas.pack(fill=tk.BOTH, expand=True)
        inner = tk.Frame(canvas, bg="#ffffff")
        canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))

        voice_models = [vp for vp in cost_tracker.VOICE_MODEL_PRICING if vp.provider == provider]
        for vp in voice_models:
            card = tk.Frame(inner, bg="#eef2ff", highlightbackground="#c7d2fe", highlightthickness=1)
            card.pack(fill=tk.X, padx=8, pady=4)
            tk.Label(card, text=vp.aliases[0] if vp.aliases else provider, font=("Consolas", 9, "bold"),
                     bg="#eef2ff").pack(anchor="w", padx=8, pady=(6, 0))
            tk.Label(card, text=t("cost.realtime_voice_label", "Realtime voice · standard paid-tier list price"),
                     font=("Segoe UI", 8), bg="#eef2ff", fg="#4b5563").pack(anchor="w", padx=8)
            grid = tk.Frame(card, bg="#eef2ff")
            grid.pack(fill=tk.X, padx=8, pady=(2, 6))
            for label, value in [
                ("Text in", vp.text_input_price_per_1m), ("Audio in", vp.audio_input_price_per_1m),
                ("Text out", vp.text_output_price_per_1m), ("Audio out", vp.audio_output_price_per_1m),
            ]:
                tk.Label(grid, text=f"{label}: ${value:.3f}/1M", font=("Segoe UI", 8), bg="#eef2ff").pack(
                    side=tk.LEFT, padx=(0, 10))

        text_models = [mp for mp in cost_tracker.ALL_MODEL_PRICING if mp.provider == provider]
        for mp in text_models:
            card = tk.Frame(inner, bg="#f8fafc", highlightbackground="#e5e7eb", highlightthickness=1)
            card.pack(fill=tk.X, padx=8, pady=4)
            alias = mp.aliases[0] if mp.aliases else ""
            tk.Label(card, text=f"{mp.display_name}  ({alias})", font=("Segoe UI", 9, "bold"),
                     bg="#f8fafc").pack(anchor="w", padx=8, pady=(6, 2))
            cache = f"${mp.cache_price_per_1m:.3f}/1M" if mp.cache_price_per_1m else t("cost.na", "N/A")
            tk.Label(card, text=(f"In: ${mp.input_price_per_1m:.2f}/1M   "
                                  f"Out: ${mp.output_price_per_1m:.2f}/1M   Cache: {cache}"),
                     font=("Segoe UI", 8), bg="#f8fafc").pack(anchor="w", padx=8, pady=(0, 6))
