"""Render de-identified progress cards as shareable PNG images (Phase 3).

Why: the plain-text share cards are easy to copy, but nobody posts plain text.
What actually travels in KakaoTalk / WhatsApp / Reddit / Instagram is an
*image* — so this module turns the same PHI-safe numbers into a branded
1080×1080 card people will genuinely share, which is the app's only
word-of-mouth loop (DESIGN_GROWTH.md Phase 3).

Implementation notes
--------------------
* matplotlib is already a dependency (dashboard trend graphs); we draw on an
  Agg canvas directly (``Figure`` + ``FigureCanvasAgg``) so nothing here ever
  touches pyplot or the Tk-embedded figure state.
* Colors come from ``app.brand.PALETTE`` — the same single source of truth
  ``app.ui.theme`` re-exports (guardrail in DESIGN_GROWTH.md §7) — imported
  tkinter-free so this works headless.
* Same privacy contract as ``share_report``: only counters and scores, no
  names, transcripts, or patient details.
"""
from __future__ import annotations

import json
from datetime import datetime, date

from app.brand import PALETTE as _P

# Card geometry: 1080×1080 px (the square that every messenger/social feed
# renders full-size without cropping).
_SIZE_IN = 10.8
_DPI = 100


def _new_canvas():
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg

    fig = Figure(figsize=(_SIZE_IN, _SIZE_IN), dpi=_DPI)
    FigureCanvasAgg(fig)  # attaches itself as fig.canvas
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_axis_off()
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    return fig, ax


def _rounded(ax, x, y, w, h, color, radius=0.02, zorder=1):
    from matplotlib.patches import FancyBboxPatch

    ax.add_patch(FancyBboxPatch(
        (x, y), w, h,
        boxstyle=f"round,pad=0,rounding_size={radius}",
        linewidth=0, facecolor=color, zorder=zorder,
    ))


def _background(fig, ax, title: str, subtitle: str) -> None:
    """Brand-blue backdrop, white content card, header block."""
    from matplotlib.patches import Rectangle

    ax.add_patch(Rectangle((0, 0), 1, 1, facecolor=_P["primary_dark"], zorder=0))
    _rounded(ax, 0.05, 0.05, 0.90, 0.90, _P["surface"], radius=0.025, zorder=1)

    ax.text(0.10, 0.885, "MedVoiceTrainer",
            fontsize=17, fontweight="bold", color=_P["primary"],
            ha="left", va="center", zorder=3)
    ax.text(0.10, 0.83, title,
            fontsize=30, fontweight="bold", color=_P["text"],
            ha="left", va="center", zorder=3)
    ax.text(0.10, 0.785, subtitle,
            fontsize=13, color=_P["text_muted"],
            ha="left", va="center", zorder=3)


def _stat_tile(ax, x, y, w, h, value: str, label: str, accent: bool = False) -> None:
    """dataviz stat-tile contract: value in ink (semibold), label muted,
    color never carries the number itself."""
    from matplotlib.patches import Rectangle

    _rounded(ax, x, y, w, h, _P["bg"], radius=0.015, zorder=2)
    bar_color = _P["accent"] if accent else _P["primary_bright"]
    ax.add_patch(Rectangle((x + 0.015, y + h - 0.012), 0.05, 0.006,
                           facecolor=bar_color, zorder=3))
    ax.text(x + w / 2, y + h * 0.56, value,
            fontsize=34, fontweight="bold", color=_P["text"],
            ha="center", va="center", zorder=3)
    ax.text(x + w / 2, y + h * 0.22, label,
            fontsize=12, color=_P["text_muted"],
            ha="center", va="center", zorder=3)


def _footer(ax, note: str = "", context: str = "general") -> None:
    if note:
        ax.text(0.10, 0.155, note, fontsize=12, color=_P["success"],
                fontweight="bold", ha="left", va="center", zorder=3)
    privacy = {
        "clinical": "No patient-identifying details or transcript included.",
        "everyday": "No personal conversation details or transcript included.",
    }.get(context, "No transcript or identifying details included.")
    product = {
        "clinical": "Free · private · AI clinical English practice",
        "everyday": "Free · private · AI real-life English practice",
    }.get(context, "Free · private · AI speaking practice")
    ax.text(0.10, 0.115, privacy,
            fontsize=10, color=_P["text_subtle"], ha="left", va="center", zorder=3)
    ax.text(0.10, 0.085, product,
            fontsize=11, color=_P["text_muted"], ha="left", va="center", zorder=3)


def _fmt(value, suffix="") -> str:
    if value is None:
        return "—"
    try:
        f = float(value)
    except (TypeError, ValueError):
        return str(value)
    if f == int(f):
        return f"{int(f)}{suffix}"
    return f"{f:.1f}{suffix}"


def render_weekly_card(trend_this_week: dict, error_stats: dict, streak: int,
                       path: str) -> str:
    """Render the weekly confidence card as a PNG; returns ``path``.

    Takes the same inputs as ``share_report.build_weekly_confidence_card`` so
    the two stay interchangeable at the call site.
    """
    tw = trend_this_week or {}
    es = error_stats or {}
    fig, ax = _new_canvas()

    _background(fig, ax, "My week of clinical English",
                f"Week ending {date.today().isoformat()}")

    tiles = [
        (_fmt(tw.get("session_count")), "practice sessions", False),
        (_fmt(round(tw.get("total_speaking_minutes") or 0)), "minutes speaking", False),
        (_fmt(tw.get("avg_wpm")), "avg words / min", False),
        (_fmt(streak if streak and streak > 0 else None), "day streak", True),
    ]
    gx, gy, gw, gh, gap = 0.10, 0.545, 0.385, 0.145, 0.03
    for i, (value, label, accent) in enumerate(tiles):
        col, row = i % 2, i // 2
        _stat_tile(ax, gx + col * (gw + gap), gy - row * (gh + gap),
                   gw, gh, value, label, accent=accent)

    filler = tw.get("avg_filler_rate")
    extra = []
    if filler is not None:
        extra.append(f"Hesitation (filler) rate: {_fmt(filler, '%')}")
    if es.get("mastered"):
        extra.append(f"Errors graduated: {_fmt(es.get('mastered'))}")
    if es.get("active"):
        extra.append(f"Errors still training: {_fmt(es.get('active'))}")
    ax.text(0.10, 0.295, "   ·   ".join(extra) if extra else "",
            fontsize=12, color=_P["text_muted"], ha="left", va="center", zorder=3)

    mastered = es.get("mastered") or 0
    note = f"{mastered} mistake{'s' if mastered != 1 else ''} mastered this week!" \
        if mastered else ""
    _footer(ax, note)

    fig.savefig(path, dpi=_DPI, facecolor=_P["primary_dark"])
    return path


def render_milestone_card(label: str, stats: dict, path: str) -> str:
    """Render a milestone-unlocked card as a PNG; returns ``path``.

    ``label`` is the (already localized) milestone text; ``stats`` are the
    lifetime totals shown as supporting tiles.
    """
    import textwrap

    stats = stats or {}
    fig, ax = _new_canvas()
    _background(fig, ax, "Milestone unlocked", date.today().isoformat())

    # Accent chip + hero milestone text (the one big thing on this card).
    _rounded(ax, 0.10, 0.665, 0.26, 0.045, _P["accent"], radius=0.012, zorder=2)
    ax.text(0.23, 0.6875, "MILESTONE", fontsize=13, fontweight="bold",
            color=_P["on_accent"], ha="center", va="center", zorder=3)
    wrapped = textwrap.fill(str(label or ""), width=26)
    n_lines = wrapped.count("\n") + 1
    ax.text(0.10, 0.60 - 0.02 * (n_lines - 1), wrapped,
            fontsize=34, fontweight="bold", color=_P["primary"],
            ha="left", va="top", zorder=3, linespacing=1.25)

    tiles = [
        (_fmt(stats.get("sessions")), "total sessions", False),
        (_fmt(stats.get("minutes")), "minutes spoken", False),
        (_fmt(stats.get("streak")), "day streak", True),
        (_fmt(stats.get("mastered")), "mistakes mastered", False),
    ]
    gx, gy, gw, gh, gap = 0.10, 0.245, 0.185, 0.13, 0.02
    for i, (value, tlabel, accent) in enumerate(tiles):
        _stat_tile(ax, gx + i * (gw + gap), gy, gw, gh, value, tlabel, accent=accent)

    _footer(ax)
    fig.savefig(path, dpi=_DPI, facecolor=_P["primary_dark"])
    return path


def _analysis(session: dict) -> dict:
    raw = session.get("raw_claude_response")
    if isinstance(raw, dict):
        return raw
    try:
        return json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}


def render_session_card(session: dict, path: str) -> str:
    """Render one session's de-identified result card as a PNG; returns ``path``."""
    from app.analysis.score_domains import is_everyday_session
    from app.export.share_report import _avg_score

    session = session or {}
    analysis = _analysis(session)
    scores = analysis.get("overall_scores") or {}
    avg = _avg_score(scores)
    fluency = analysis.get("fluency_metrics") or {}
    intel = analysis.get("intelligibility") or {}
    corrections = analysis.get("corrections") or []

    try:
        created = datetime.fromisoformat(session.get("created_at", "")).strftime("%Y-%m-%d")
    except Exception:
        created = str(session.get("created_at") or "")[:10] or date.today().isoformat()

    mode = str(session.get("mode") or "practice").replace("_", " ").title()

    fig, ax = _new_canvas()
    _background(fig, ax, f"{mode} session", created)

    # Hero figure — exactly one per card (dataviz contract).
    if avg is not None:
        ax.text(0.10, 0.63, f"{avg:.1f}",
                fontsize=88, fontweight="bold", color=_P["primary"],
                ha="left", va="center", zorder=3)
        ax.text(0.335, 0.605, "/ 10", fontsize=26, color=_P["text_subtle"],
                ha="left", va="center", zorder=3)
        ax.text(0.10, 0.545, "average practice score (AI-estimated feedback)",
                fontsize=12, color=_P["text_muted"], ha="left", va="center", zorder=3)
    else:
        ax.text(0.10, 0.61, "Practice complete",
                fontsize=40, fontweight="bold", color=_P["primary"],
                ha="left", va="center", zorder=3)

    tiles = [
        (_fmt(fluency.get("wpm")), "words / min", False),
        (_fmt(fluency.get("filler_density"), "%"), "filler rate", False),
        (str(intel.get("grade") or "—"), "intelligibility", False),
        (_fmt(len(corrections)), "corrections saved", True),
    ]
    gx, gy, gw, gh, gap = 0.10, 0.345, 0.185, 0.13, 0.02
    for i, (value, label, accent) in enumerate(tiles):
        _stat_tile(ax, gx + i * (gw + gap), gy, gw, gh, value, label, accent=accent)

    _footer(ax, context="everyday" if is_everyday_session(session) else "clinical")
    fig.savefig(path, dpi=_DPI, facecolor=_P["primary_dark"])
    return path
