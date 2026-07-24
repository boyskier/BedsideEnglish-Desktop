"""Shared scaffolding for the app's Toplevel popups (Feedback, Debrief, …).

Before this module every popup rolled its own window chrome: a slightly
different DPI-scale snippet, an ad-hoc header (some had a blue banner, some had
nothing), and action buttons pasted together from raw ``tk.Button`` hex
literals that had drifted apart. :func:`show_demo_intro_dialog` had already
converged on a clean look — a brand-blue banner over a white body with flat,
palette-colored buttons — so this promotes that look into reusable helpers and
gives the other popups the same vocabulary.

Nothing here is behavioral: helpers just return the frames/widgets a caller
packs into, so a window keeps full control of its body while sharing the header,
button styling, and DPI math with every other popup.
"""
from __future__ import annotations

import tkinter as tk

from app.ui import theme


def dpi_scale(win: tk.Misc) -> float:
    """The window's DPI scale (1.0 at 96 dpi), guarded like every other popup."""
    try:
        dpi = max(72, round(win.winfo_fpixels("1i")))
        return dpi / 96.0
    except Exception:
        return 1.0


def place_window(win: tk.Toplevel, parent: tk.Misc | None,
                 width: int | None = None, height: int | None = None, *,
                 scale: float | None = None,
                 min_size: tuple[int, int] | None = None) -> None:
    """Size a popup and center it over its parent window (or the screen).

    Every Toplevel used to appear wherever the window manager dropped it —
    usually the top-left corner, half covering the main window. This is the
    one place that sizing/positioning logic lives now: DPI-scale the requested
    ``width``/``height`` (or keep the widget-requested size when omitted),
    center over the parent's toplevel, clamp fully on-screen, and mark the
    popup transient so it stays above its parent.
    """
    s = scale if scale is not None else dpi_scale(win)
    parent_top = None
    if parent is not None:
        try:
            parent_top = parent.winfo_toplevel()
            # A first-run parent may be intentionally withdrawn until setup is
            # complete. Owning a Toplevel to a hidden window can hide the child
            # on Windows too, so only establish transient ownership once the
            # parent is actually visible.
            if parent_top.winfo_ismapped():
                win.transient(parent_top)
        except Exception:
            parent_top = None

    try:
        win.update_idletasks()
        w = int(width * s) if width else max(win.winfo_width(), win.winfo_reqwidth())
        h = int(height * s) if height else max(win.winfo_height(), win.winfo_reqheight())
        sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
        # Fixed DPI-scaled dialog sizes can exceed a small laptop work area
        # (640x600 becomes 960x900 at 150%). Keep a breathing margin and let
        # each dialog's scrollable body absorb the reduction while its action
        # bar remains visible.
        margin = max(12, int(24 * s))
        max_w = max(320, sw - 2 * margin)
        max_h = max(360, sh - 2 * margin)
        w = min(w, max_w)
        h = min(h, max_h)
        if parent_top is not None and parent_top.winfo_ismapped():
            x = parent_top.winfo_rootx() + (parent_top.winfo_width() - w) // 2
            y = parent_top.winfo_rooty() + (parent_top.winfo_height() - h) // 2
        else:
            x = (sw - w) // 2
            y = (sh - h) // 2
        x = max(margin, min(x, sw - w - margin))
        y = max(margin, min(y, sh - h - margin))
        win.geometry(f"{w}x{h}+{x}+{y}")
        if min_size:
            win.minsize(
                min(int(min_size[0] * s), max_w),
                min(int(min_size[1] * s), max_h),
            )
    except Exception:
        if width and height:
            try:
                win.geometry(f"{int(width * s)}x{int(height * s)}")
            except Exception:
                pass


def banner(parent: tk.Widget, scale: float, title: str,
           subtitle: str | None = None,
           chips: list[str] | None = None) -> tk.Frame:
    """A brand-blue header banner: white title, optional subtitle + feature chips.

    Returns the banner frame (already packed at the top) so callers can pack
    extra trailing widgets — e.g. a language picker — into it if needed.
    """
    p = theme.PALETTE
    bar = tk.Frame(parent, bg=p["primary"],
                   padx=int(20 * scale), pady=int(14 * scale))
    bar.pack(fill=tk.X)

    tk.Label(bar, text=title, font=theme.font(13, "bold"),
             bg=p["primary"], fg=p["on_primary"]).pack(anchor="w")

    if subtitle:
        tk.Label(bar, text=subtitle, font=theme.font(9),
                 bg=p["primary"], fg="#bfdbfe", justify=tk.LEFT,
                 wraplength=int(520 * scale)).pack(anchor="w", pady=(int(4 * scale), 0))

    if chips:
        chip_row = tk.Frame(bar, bg=p["primary"])
        chip_row.pack(anchor="w", pady=(int(8 * scale), 0))
        for text in chips:
            chip = tk.Frame(chip_row, bg=p["primary_dark"],
                            padx=int(8 * scale), pady=int(3 * scale))
            chip.pack(side=tk.LEFT, padx=(0, int(6 * scale)))
            tk.Label(chip, text=text, font=theme.font(9, "bold"),
                     bg=p["primary_dark"], fg="#bfdbfe").pack()
    return bar


def action_bar(parent: tk.Widget) -> tk.Frame:
    """A consistent bottom action bar: light surface + a hairline top rule.

    Packed at the bottom of the window. Buttons go inside via :func:`button`.
    """
    p = theme.PALETTE
    # Pack the bar first so it sits at the very bottom edge, then the hairline
    # rule just above it (side=BOTTOM stacks upward in call order).
    bar = tk.Frame(parent, bg="#f3f4f6")
    bar.pack(fill=tk.X, side=tk.BOTTOM)
    rule = tk.Frame(parent, bg=p["border"], height=1)
    rule.pack(fill=tk.X, side=tk.BOTTOM)
    return bar


def retint_default_bg(win: tk.Misc, color: str | None = None) -> None:
    """Repaint every descendant still wearing the platform-default gray.

    Dialogs assembled from raw ``tk`` widgets without explicit backgrounds land
    on the dated #d9d9d9 default. Rather than threading bg= through every call
    site, walk the tree once and move anything still on the default onto the
    app's surface color. Widgets that chose their own color keep it; ttk
    widgets ignore this.
    """
    surface = color or theme.PALETTE["surface"]
    probe = tk.Frame(win)
    default_bg = str(probe.cget("background"))
    probe.destroy()

    def _walk(widget: tk.Misc) -> None:
        try:
            if str(widget.cget("background")) == default_bg:
                widget.configure(background=surface)
        except tk.TclError:
            pass
        for child in widget.winfo_children():
            _walk(child)

    _walk(win)


# Named button variants → (background, hover, foreground). "ghost" is a flat,
# borderless text button for low-emphasis actions like Cancel.
_VARIANTS = {
    "primary": ("primary_bright", "primary_hover", "on_primary"),
    "accent": ("accent", "accent_hover", "on_accent"),
    "success": ("success", "success_hover", "on_primary"),
    "neutral": (None, None, None),
    "ghost": (None, None, None),
}


def button(parent: tk.Widget, text: str, command, *,
           variant: str = "neutral", scale: float = 1.0,
           bold: bool = True, size: int = 10) -> tk.Button:
    """A flat, palette-colored ``tk.Button`` matching the app's popup style.

    ``variant`` is one of primary/accent/success/neutral/ghost. Returns the
    button unpacked so the caller controls side/padding.
    """
    p = theme.PALETTE
    weight = "bold" if bold else None
    common = dict(text=text, command=command, font=theme.font(size, weight),
                  relief=tk.FLAT, cursor="hand2",
                  padx=int(14 * scale), pady=int(7 * scale),
                  borderwidth=0, highlightthickness=2, takefocus=True)
    if variant == "ghost":
        return tk.Button(parent, bg="#f3f4f6", fg=p["text_muted"],
                         activebackground=p["border"],
                         activeforeground=p["text"],
                         highlightbackground="#f3f4f6",
                         highlightcolor=p["primary_bright"], **common)
    if variant == "neutral":
        return tk.Button(parent, bg=p["border"], fg=p["text"],
                         activebackground="#d1d5db",
                         activeforeground=p["text"],
                         highlightbackground=p["border"],
                         highlightcolor=p["primary_bright"], **common)
    bg_key, hover_key, fg_key = _VARIANTS[variant]
    return tk.Button(parent, bg=p[bg_key], fg=p[fg_key],
                     activebackground=p[hover_key],
                     activeforeground=p[fg_key],
                     highlightbackground=p[bg_key],
                     highlightcolor=(p["on_accent"] if variant == "accent"
                                     else p["on_primary"]), **common)
