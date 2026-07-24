import tkinter as tk
from tkinter import ttk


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
