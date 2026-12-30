"""The nursing half of a nursing session's Overview (feedback window + History).

Port of Android ``ui/screens/NursingScorecardCard.kt``. Everything shown here
was computed by :mod:`app.analysis.nursing_scorecard`; this module only draws
the dict that ``nursing_scorecard.card_for_session`` returns, so a session
reopened from History renders the identical card.

Section order and copy follow the Kotlin composable exactly: verdict banner
(OET grade ≈ scaled score, or the readiness level) → Safety → criteria bars
(OET split into its linguistic / clinical-communication groups) → the brief's
tasks → deterministic nurse-communication checks → plain-language swaps →
"Say it better" → the OET disclaimer. The one desktop addition is the
talk-share line under the checks: the card data carries it and the wide
desktop card has room for it, where Android shows it only in its Delivery
group.

The card fills the width it is given (the feedback window is resizable), and
re-wraps its text when that width changes.
"""
from __future__ import annotations

import math
import tkinter as tk
from typing import Any, Mapping, Optional

from app.ui import theme
from app.ui.nursing_i18n import tr

# Android's verdict containers (container, content). "not_yet" uses the
# Material error container, which is the palette's danger container here.
_VERDICT_COLORS = {
    "ready": ("#e3f4e8", "#1b5e20"),
    "close": ("#fff4dc", "#7a4f00"),
    "not_yet": ("#fee2e2", "#7f1d1d"),
}
_AMBER = "#b26a00"

_VERDICT_TITLES = {
    "ready": "Ready",
    "close": "Nearly there",
    "not_yet": "Not yet",
    "too_short": "Too short to judge",
}

OET_DISCLAIMER = (
    "OET estimates are practice guidance from this app's own conversion, not an official OET "
    "result. Most regulators and CGFNS VisaScreen ask for Grade B (350) in Speaking — check your "
    "target body's current requirement."
)
CHECKS_CAPTION = "Detected from your words alone — evidence the behaviour happened, not a grade."


def has_card(card: Optional[Mapping[str, Any]]) -> bool:
    """Whether ``card`` is a real nursing card (Android: ``card.has("framework")``)."""
    return isinstance(card, Mapping) and "framework" in card


def _round_half_up(value: float) -> int:
    """Kotlin ``roundToInt()`` (Python's ``round`` is banker's rounding)."""
    return int(math.floor(value + 0.5))


def _objects(value: Any) -> list[Mapping[str, Any]]:
    return [item for item in value if isinstance(item, Mapping)] if isinstance(value, list) else []


def _text(source: Mapping[str, Any], key: str) -> str:
    value = source.get(key)
    return "" if value is None else str(value)


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _status_mark(status: str) -> tuple[str, str]:
    """(glyph, colour) for a task/check status. BMP glyphs only — Tk 8.6 draws
    emoji as mismatched colour glyphs (see main_window's nav icon note)."""
    p = theme.PALETTE
    return {
        "done": ("✔", p["success"]),
        "partial": ("◐", _AMBER),
        "missed": ("✖", p["danger_strong"]),
    }.get(status, ("○", p["text_subtle"]))


class NursingScorecardCard(tk.Frame):
    """The rendered card. Build through :func:`render_nursing_scorecard`."""

    def __init__(self, parent: tk.Widget, card: Mapping[str, Any], bg: Optional[str] = None) -> None:
        p = theme.PALETTE
        self._p = p
        self._bg = bg or p["surface"]
        super().__init__(parent, bg=self._bg)
        self.card = dict(card)
        self._wrapping: list[tuple[tk.Label, int]] = []  # (label, horizontal space it does not own)
        self._last_width = 0
        #: Section titles in render order — the contract the tests (and the
        #: Android parity review) check.
        self.section_titles: list[str] = []
        self._build()
        self.bind("<Configure>", self._on_configure)

    # ── helpers ──────────────────────────────────────────────────────────────

    def _label(self, parent: tk.Widget, text: str, *, font=None, fg=None, bg=None,
               reserve: int = 0, **pack) -> tk.Label:
        label = tk.Label(parent, text=text, font=font or theme.font(10),
                         fg=fg or self._p["text"], bg=bg or self._bg,
                         justify=tk.LEFT, anchor="w", wraplength=640)
        pack.setdefault("fill", tk.X)
        pack.setdefault("anchor", "w")
        label.pack(**pack)
        self._wrapping.append((label, reserve))
        return label

    def _section(self, title: str) -> None:
        self.section_titles.append(title)
        tk.Label(self, text=title, font=theme.font(10, "bold"), fg=self._p["primary"],
                 bg=self._bg, anchor="w").pack(fill=tk.X, pady=(12, 4))

    def _subtitle(self, title: str) -> None:
        tk.Label(self, text=title, font=theme.font(9, "bold"), fg=self._p["text_muted"],
                 bg=self._bg, anchor="w").pack(fill=tk.X, pady=(4, 2))

    def _on_configure(self, event) -> None:
        if event.widget is not self or abs(event.width - self._last_width) < 8:
            return
        self._last_width = event.width
        for label, reserve in self._wrapping:
            try:
                label.config(wraplength=max(240, event.width - reserve - 24))
            except tk.TclError:
                pass

    # ── build ────────────────────────────────────────────────────────────────

    def _build(self) -> None:
        card = self.card
        framework = _text(card, "framework")
        oet = card.get("oet") if isinstance(card.get("oet"), Mapping) else None
        verdict = card.get("verdict") if isinstance(card.get("verdict"), Mapping) else None
        criteria = _objects(card.get("criteria"))
        tasks = _objects(card.get("task_items"))
        flags = _objects(card.get("safety_flags"))
        checks = _objects(card.get("checks"))
        upgrades = _objects(card.get("line_upgrades"))
        jargon = _objects(card.get("jargon"))

        self._verdict_banner(verdict, oet)

        if flags:
            self._section(tr("Safety"))
            for flag in flags:
                self._safety_row(flag)

        if any(_number(c.get("score")) is not None for c in criteria):
            self._section(tr("OET criteria") if (oet is not None or framework == "oet")
                          else tr("Nursing rubric"))
            if framework == "oet":
                self._subtitle(tr("Linguistic (0–6)"))
                for criterion in criteria:
                    if _text(criterion, "group") == "linguistic":
                        self._criterion_row(criterion)
                self._subtitle(tr("Clinical communication (0–3)"))
                for criterion in criteria:
                    if _text(criterion, "group") == "clinical":
                        self._criterion_row(criterion)
            else:
                for criterion in criteria:
                    self._criterion_row(criterion)

        if tasks:
            completion = _number(card.get("task_completion"))
            title = tr("Your brief's tasks")
            if completion is not None:
                title += f" · {_round_half_up(completion * 100)}%"
            self._section(title)
            for task in tasks:
                self._task_row(task)

        if checks:
            passed = sum(1 for check in checks if check.get("passed") is True)
            self._section(tr("Nurse communication checks") + f" · {passed}/{len(checks)}")
            self._label(self, tr(CHECKS_CAPTION), font=theme.font(9),
                        fg=self._p["text_muted"], pady=(0, 4))
            for check in checks:
                self._check_row(check)
            share = _number(card.get("talk_share"))
            if share is not None:
                self._label(self, tr("Your share of the talk") + f" · {_round_half_up(share * 100)}%",
                            font=theme.font(9), fg=self._p["text_muted"], pady=(4, 0))

        if jargon:
            self._section(tr("Plain-language swaps"))
            for hit in jargon:
                count = _number(hit.get("count"))
                suffix = f"  ×{int(count)}" if count is not None and count > 1 else ""
                self._label(self, f"“{_text(hit, 'term')}” → “{_text(hit, 'plain')}”{suffix}")

        if upgrades:
            self._section(tr("Say it better"))
            for upgrade in upgrades:
                self._upgrade_card(upgrade)

        if framework == "oet":
            self._label(self, tr(OET_DISCLAIMER), font=theme.font(9),
                        fg=self._p["text_muted"], pady=(12, 0))

    def _verdict_banner(self, verdict: Optional[Mapping[str, Any]],
                        oet: Optional[Mapping[str, Any]]) -> None:
        p = self._p
        level = _text(verdict, "level") if verdict else ""
        container, content = _VERDICT_COLORS.get(level, (p["surface_alt"], p["text_muted"]))
        banner = tk.Frame(self, bg=container)
        banner.pack(fill=tk.X)
        inner = tk.Frame(banner, bg=container)
        inner.pack(fill=tk.X, padx=16, pady=12)
        self.verdict_frame = banner

        if oet is not None:
            row = tk.Frame(inner, bg=container)
            row.pack(fill=tk.X)
            tk.Label(row, text=tr("OET grade") + " " + _text(oet, "grade"),
                     font=theme.font_headline_medium(), fg=content, bg=container).pack(side=tk.LEFT)
            tk.Label(row, text=f"≈ {int(_number(oet.get('scaled')) or 0)} / 500",
                     font=theme.font_title_medium(), fg=content, bg=container).pack(
                side=tk.LEFT, padx=(10, 0), anchor="s")
            tk.Label(inner, text=tr("Criteria total")
                     + f" {int(_number(oet.get('raw')) or 0)}/{int(_number(oet.get('raw_max')) or 0)}",
                     font=theme.font(9, "bold"), fg=content, bg=container, anchor="w").pack(
                fill=tk.X, pady=(2, 0))
        else:
            tk.Label(inner, text=tr(_VERDICT_TITLES.get(level, "Nursing feedback")),
                     font=theme.font_headline_medium(), fg=content, bg=container,
                     anchor="w").pack(fill=tk.X)

        headline = _text(verdict, "headline") if verdict else ""
        if headline.strip():
            self._label(inner, tr(headline), fg=content, bg=container, reserve=32, pady=(4, 0))

        weakest = oet.get("weakest") if oet is not None else None
        if isinstance(weakest, list) and level != "ready":
            names = [tr(str(name)) for name in weakest if str(name or "").strip()]
            if names:
                self._label(inner, tr("Focus next:") + " " + ", ".join(names),
                            font=theme.font(9), fg=content, bg=container, reserve=32, pady=(2, 0))

    def _safety_row(self, flag: Mapping[str, Any]) -> None:
        p = self._p
        critical = _text(flag, "severity") == "critical"
        row = tk.Frame(self, bg=self._bg)
        row.pack(fill=tk.X, pady=2)
        tk.Label(row, text="⚠" if not critical else "✖", font=theme.font(11, "bold"),
                 fg=p["danger_strong"] if critical else _AMBER, bg=self._bg, width=2).pack(
            side=tk.LEFT, anchor="n")
        col = tk.Frame(row, bg=self._bg)
        col.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self._label(col, _text(flag, "issue"), font=theme.font(10, "bold"), reserve=40)
        quote = _text(flag, "quote")
        if quote.strip():
            self._label(col, f"“{quote}”", font=(theme.default_font_family(), 9, "italic"),
                        fg=p["text_muted"], reserve=40)

    def _criterion_row(self, criterion: Mapping[str, Any]) -> None:
        p = self._p
        maximum = max(1, int(_number(criterion.get("max")) or 100))
        score = _number(criterion.get("score"))
        block = tk.Frame(self, bg=self._bg)
        block.pack(fill=tk.X, pady=3)
        head = tk.Frame(block, bg=self._bg)
        head.pack(fill=tk.X)
        tk.Label(head, text=f"{_round_half_up(score)}/{maximum}" if score is not None else "—",
                 font=theme.font(10, "bold"), fg=p["text"], bg=self._bg).pack(side=tk.RIGHT)
        tk.Label(head, text=tr(_text(criterion, "label")), font=theme.font(10),
                 fg=p["text"], bg=self._bg, anchor="w").pack(side=tk.LEFT, fill=tk.X, expand=True)
        track = tk.Frame(block, bg=p["border"], height=6)
        track.pack(fill=tk.X, pady=(2, 0))
        fraction = 0.0 if score is None else min(max(score / maximum, 0.0), 1.0)
        if fraction > 0:
            tk.Frame(track, bg=p["primary_bright"]).place(relwidth=fraction, relheight=1)
        track.bar_fraction = fraction  # type: ignore[attr-defined]

        evidence = _text(criterion, "evidence")
        if evidence.strip():
            holder = tk.Frame(block, bg=self._bg)
            holder.pack(fill=tk.X)
            why = tk.Label(holder, text=tr("Why?"), font=theme.font(9, "bold"),
                           fg=p["primary_bright"], bg=self._bg, cursor="hand2", anchor="w")
            why.pack(anchor="w")

            def _reveal(_event=None, holder=holder, why=why, evidence=evidence) -> None:
                why.destroy()
                self._label(holder, evidence, font=theme.font(9), fg=p["text_muted"])

            why.bind("<Button-1>", _reveal)
            why.reveal = _reveal  # type: ignore[attr-defined]

    def _status_row(self, status: str) -> tk.Frame:
        glyph, colour = _status_mark(status)
        row = tk.Frame(self, bg=self._bg)
        row.pack(fill=tk.X, pady=2)
        mark = tk.Label(row, text=glyph, font=theme.font(11, "bold"), fg=colour,
                        bg=self._bg, width=2)
        mark.pack(side=tk.LEFT, anchor="n")
        mark.status = status  # type: ignore[attr-defined]
        col = tk.Frame(row, bg=self._bg)
        col.pack(side=tk.LEFT, fill=tk.X, expand=True)
        return col

    def _task_row(self, task: Mapping[str, Any]) -> None:
        status = _text(task, "status")
        col = self._status_row(status)
        self._label(col, _text(task, "item"), reserve=40)
        evidence = _text(task, "evidence")
        if evidence.strip() and status != "done":
            self._label(col, evidence, font=theme.font(9), fg=self._p["text_muted"], reserve=40)

    def _check_row(self, check: Mapping[str, Any]) -> None:
        passed = check.get("passed") is True
        col = self._status_row("done" if passed else "missed")
        self._label(col, tr(_text(check, "label")), font=theme.font(10, "bold"), reserve=40)
        detail = _text(check, "detail")
        if detail.strip():
            self._label(col, tr(detail), font=theme.font(9), reserve=40)
        tip = _text(check, "tip")
        if not passed and tip.strip():
            self._label(col, tr("Try:") + " " + tip, font=theme.font(9),
                        fg=self._p["primary"], reserve=40)

    def _upgrade_card(self, upgrade: Mapping[str, Any]) -> None:
        p = self._p
        box = tk.Frame(self, bg=p["surface_alt"])
        box.pack(fill=tk.X, pady=3)
        inner = tk.Frame(box, bg=p["surface_alt"])
        inner.pack(fill=tk.X, padx=12, pady=10)
        original = _text(upgrade, "original")
        if original.strip():
            self._label(inner, f"“{original}”", font=theme.font(9), fg=p["text_muted"],
                        bg=p["surface_alt"], reserve=24)
        self._label(inner, f"→ {_text(upgrade, 'better')}", font=theme.font(10, "bold"),
                    bg=p["surface_alt"], reserve=24)
        why = _text(upgrade, "why")
        if why.strip():
            self._label(inner, why, font=theme.font(9), bg=p["surface_alt"], reserve=24)


def render_nursing_scorecard(
    parent: tk.Widget,
    card: Optional[Mapping[str, Any]],
    bg: Optional[str] = None,
) -> Optional[NursingScorecardCard]:
    """Build (unpacked) the nursing card for ``card``, or None when there is none.

    ``card`` is ``nursing_scorecard.card_for_session(session, analysis)`` —
    ``{}`` for every non-nursing, everyday or locked session, in which case
    nothing is drawn.
    """
    if not has_card(card):
        return None
    return NursingScorecardCard(parent, card, bg=bg)
