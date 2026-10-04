import tkinter as tk
from tkinter import ttk


class PlaceholderText(tk.Text):
    """A ``tk.Text`` that shows greyed-out placeholder text when empty,
    matching the browser-native ``<textarea placeholder>`` behavior."""

    def __init__(self, master=None, placeholder="", placeholder_color="gray", **kwargs):
        super().__init__(master, **kwargs)
        self.placeholder = placeholder
        self.placeholder_color = placeholder_color
        self.default_fg_color = self.cget("fg")
        self._is_placeholder = False

        self.bind("<FocusIn>", self._on_focus_in)
        self.bind("<FocusOut>", self._on_focus_out)
        self._show_placeholder()

    def set_placeholder(self, text):
        self.placeholder = text
        if self._is_placeholder or not self.get("1.0", "end-1c").strip():
            self._show_placeholder()

    def _show_placeholder(self, event=None):
        if not self.placeholder:
            return
        self.delete("1.0", tk.END)
        self.insert("1.0", self.placeholder)
        self.config(fg=self.placeholder_color)
        self._is_placeholder = True

    def _on_focus_in(self, event):
        if self._is_placeholder:
            self.delete("1.0", tk.END)
            self.config(fg=self.default_fg_color)
            self._is_placeholder = False

    def _on_focus_out(self, event):
        if not self.get("1.0", "end-1c").strip():
            self._show_placeholder()

    def get_text(self):
        if self._is_placeholder:
            return ""
        return self.get("1.0", "end-1c")

    def set_text(self, text):
        self.delete("1.0", tk.END)
        self.config(fg=self.default_fg_color)
        self._is_placeholder = False
        self.insert("1.0", text)
        if not text.strip():
            self._show_placeholder()


class SegmentedControl(tk.Frame):
    """A flat segmented switcher — a modern replacement for small notebook
    tab strips. Pair it with a ``Hidden.TNotebook`` whose pages it drives.

    ``options`` is a list of labels; ``command`` receives the selected index.
    """

    def __init__(self, parent, options, command=None, initial=0, bg=None):
        from app.ui import theme
        p = theme.PALETTE
        outer_bg = bg or p["bg"]
        super().__init__(parent, bg=outer_bg)
        self._p = p
        self._command = command
        self._segments: list[tk.Label] = []
        self._selected = -1

        # 1px border-colored frame around the strip gives the outline +
        # hairline separators between segments without any canvas drawing.
        strip = tk.Frame(self, bg=p["border"], padx=1, pady=1)
        strip.pack(anchor="w")
        inner = tk.Frame(strip, bg=p["border"])
        inner.pack()
        for idx, label in enumerate(options):
            seg = tk.Label(inner, text=label, font=theme.font(9, "bold"),
                           padx=14, pady=5, cursor="hand2")
            seg.grid(row=0, column=idx, padx=(0 if idx == 0 else 1, 0))
            seg.bind("<Button-1>", lambda e, i=idx: self.select(i))
            seg.bind("<Enter>", lambda e, i=idx: self._hover(i, True))
            seg.bind("<Leave>", lambda e, i=idx: self._hover(i, False))
            self._segments.append(seg)
        self.select(initial, invoke=False)

    def _hover(self, index: int, on: bool) -> None:
        if index == self._selected:
            return
        self._segments[index].config(bg="#e6e9ee" if on else "#eef0f3")

    def select(self, index: int, invoke: bool = True) -> None:
        p = self._p
        self._selected = index
        for i, seg in enumerate(self._segments):
            if i == index:
                seg.config(bg=p["surface"], fg=p["primary"])
            else:
                seg.config(bg="#eef0f3", fg=p["text_muted"])
        if invoke and self._command:
            self._command(index)


class CollapsibleSection(tk.Frame):
    """A disclosure section: a clickable header row that folds a ``body`` frame.

    Children pack/grid into ``section.body``. The header shows a rotation
    triangle (▸ collapsed / ▾ expanded) plus the title, and toggles the body on
    click. Used to tidy busy setup panels (e.g. the Patient Encounter options
    row) down to a single line until the learner opts in.

    ``on_toggle`` (optional) is called with the new expanded bool after each
    toggle — handy when the visibility of nested rows must be re-synced.
    """

    def __init__(self, parent, title, *, expanded=False, bg=None,
                 on_toggle=None, **kwargs):
        from app.ui import theme
        p = theme.PALETTE
        self._bg = bg or p["bg"]
        super().__init__(parent, bg=self._bg, **kwargs)
        self._p = p
        self._title = title
        self._expanded = expanded
        self._on_toggle = on_toggle

        self._header = tk.Frame(
            self,
            bg=self._bg,
            cursor="hand2",
            takefocus=True,
            highlightthickness=2,
            highlightbackground=self._bg,
            highlightcolor=p["primary_bright"],
        )
        self._header.pack(fill=tk.X)
        self._chevron = tk.Label(
            self._header, text="", bg=self._bg, fg=p["text_muted"],
            font=theme.font(9), width=2,
        )
        self._chevron.pack(side=tk.LEFT)
        self._label = tk.Label(
            self._header, text=title, bg=self._bg, fg=p["primary"],
            font=theme.font(9, "bold"), cursor="hand2",
        )
        self._label.pack(side=tk.LEFT)
        for w in (self._header, self._chevron, self._label):
            w.bind("<Button-1>", self._on_header_click)
        self._header.bind("<Return>", self._on_header_key)
        self._header.bind("<space>", self._on_header_key)

        self.body = tk.Frame(self, bg=self._bg)
        self._render_state()

    def _render_state(self) -> None:
        self._chevron.config(text="▾" if self._expanded else "▸")
        if self._expanded:
            self.body.pack(fill=tk.X, pady=(2, 0))
        else:
            self.body.pack_forget()

    def toggle(self) -> None:
        self.set_expanded(not self._expanded)

    def _on_header_click(self, _event=None) -> str:
        self._header.focus_set()
        self.toggle()
        return "break"

    def _on_header_key(self, _event=None) -> str:
        self.toggle()
        return "break"

    def set_expanded(self, expanded: bool) -> None:
        self._expanded = bool(expanded)
        self._render_state()
        if self._on_toggle:
            self._on_toggle(self._expanded)

    @property
    def expanded(self) -> bool:
        return self._expanded


class AccordionGroup:
    """Coordinates a set of :class:`CollapsibleSection`\\ s so expanding one
    collapses the others (UI-20 §핵심 판단: "한 번에 하나만 펼쳐짐").

    Build each section with ``expanded=False`` (the group decides the initial
    open one, if any, via its own :meth:`CollapsibleSection.set_expanded`
    call after registering), then register it::

        group = AccordionGroup()
        section = group.add(CollapsibleSection(parent, "Title"))
    """

    def __init__(self) -> None:
        self._sections: list[CollapsibleSection] = []

    def add(self, section: CollapsibleSection) -> CollapsibleSection:
        section._on_toggle = self._handler_for(section)
        self._sections.append(section)
        return section

    def _handler_for(self, section: CollapsibleSection):
        def handler(expanded: bool) -> None:
            if not expanded:
                return
            for other in self._sections:
                if other is not section and other.expanded:
                    other.set_expanded(False)
        return handler


class ScrollableFrame(tk.Frame):
    """A reusable, self-contained scrollable frame component for Tkinter.
    
    Contains a canvas and scrollbar, and exposes 'scrollable_frame' where children
    can be packed/gridded. It automatically updates the scrollregion and handles
    horizontal resizing to fit the canvas width.
    """
    def __init__(self, parent, bg="#ffffff", **kwargs):
        super().__init__(parent, bg=bg, **kwargs)
        
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0)
        self.scrollbar = ttk.Scrollbar(self, orient=tk.VERTICAL, command=self.canvas.yview)
        self.scrollable_frame = tk.Frame(self.canvas, bg=bg)
        
        # When inner frame size changes, update scroll region
        self.scrollable_frame.bind("<Configure>", self._on_inner_configure)

        # Create canvas window for the inner frame
        self.canvas_window = self.canvas.create_window((0, 0), window=self.scrollable_frame, anchor="nw")

        # Keep inner frame width matching canvas width
        self.canvas.bind("<Configure>", self._on_canvas_configure)

        self.canvas.configure(yscrollcommand=self.scrollbar.set)

        self._scrollbar_visible = True
        self.scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        # Mousewheel binding setup
        self.canvas.bind("<Enter>", self._bind_mousewheel)
        self.canvas.bind("<Leave>", self._unbind_mousewheel)
        self.canvas.bind("<Destroy>", self._unbind_mousewheel)

    def _on_inner_configure(self, _event=None):
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        self._sync_scrollbar_visibility()

    def _on_canvas_configure(self, event):
        self.canvas.itemconfig(self.canvas_window, width=event.width)
        self._sync_scrollbar_visibility()

    def _sync_scrollbar_visibility(self):
        """Show the scrollbar only when the content actually overflows.

        A permanently visible scrollbar next to half-empty content reads as
        clutter (the onboarding hero was the worst offender), so it appears
        only when there is somewhere to scroll to.
        """
        try:
            needed = self.scrollable_frame.winfo_reqheight() > self.canvas.winfo_height()
        except Exception:
            needed = True
        if needed and not self._scrollbar_visible:
            self.scrollbar.pack(side=tk.RIGHT, fill=tk.Y, before=self.canvas)
            self._scrollbar_visible = True
        elif not needed and self._scrollbar_visible:
            self.scrollbar.pack_forget()
            self._scrollbar_visible = False

    def _bind_mousewheel(self, event=None):
        self.canvas.bind_all("<MouseWheel>", self._on_mousewheel)
        # X11 delivers wheel motion as Button-4/5 presses, not <MouseWheel>.
        self.canvas.bind_all("<Button-4>", self._on_mousewheel)
        self.canvas.bind_all("<Button-5>", self._on_mousewheel)

    def _unbind_mousewheel(self, event=None):
        self.canvas.unbind_all("<MouseWheel>")
        self.canvas.unbind_all("<Button-4>")
        self.canvas.unbind_all("<Button-5>")

    def _on_mousewheel(self, event):
        if not self._scrollbar_visible:
            return
        try:
            if getattr(event, "num", 0) == 4:
                self.canvas.yview_scroll(-1, "units")
            elif getattr(event, "num", 0) == 5:
                self.canvas.yview_scroll(1, "units")
            else:
                self.canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
        except Exception:
            pass


# ── Microphone level bar (ledger LOG-36) ─────────────────────────────────────
# The in-session meter and the Preferences "Test Mic" meter each carried their
# own copy of this ladder. Identical copies, which is the dangerous kind: one
# could be tuned and the other left behind, and both answer the same question
# for the same learner — "is the app hearing me right now?"

MIC_BARS = "▁▂▃▄▅▆▇█"

#: Raw-RMS steps for :data:`MIC_BARS`. The third step is
#: ``session_safety.QUIET_MIC_RMS_THRESHOLD``, so "three blocks or fewer" and
#: "the mic seems dead" are the same judgement rendered two ways.
MIC_BAR_THRESHOLDS = (50, 100, 200, 400, 800, 1600, 3200)


def mic_level_bar(rms: float) -> str:
    """One block character for an RMS reading."""
    return MIC_BARS[sum(1 for step in MIC_BAR_THRESHOLDS if rms >= step)]
