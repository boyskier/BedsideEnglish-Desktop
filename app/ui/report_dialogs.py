"""UI-13 · Content Issue / AI Response report dialogs (docs/parity/specs/UI-13.md).

Android keeps these as two separate Composables that are otherwise the same
shape (categories + optional note + submit/success state); porting them as one
shared scaffold with two thin entry points avoids duplicating that redraw
logic — the same judgment call the spec's own implementation notes call for.
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable

from app.i18n import t
from app.reporting import models, worker
from app.ui import dialogs, theme
from app.ui.widgets import ScrollableFrame


def _show_report_dialog(
    parent: tk.Misc,
    *,
    window_title: str,
    heading: str,
    intro: str,
    categories: list[tuple[str, str, str]],
    optional_note_max: int,
    subject_title: str | None = None,
    subject_subtitle: str | None = None,
    response_initial: str | None = None,
    response_max: int | None = None,
    sensitive_warning: str | None = None,
    build_report: Callable[[str, str, str], object],
) -> tk.Toplevel:
    """``build_report(category_wire, optional_note, response_text)`` returns an
    object with ``.report_id`` and ``.to_json()`` (a models.*Report)."""
    win = tk.Toplevel(parent)
    win.title(window_title)
    p = theme.PALETTE
    win.configure(bg=p["surface"])
    scale = dialogs.dpi_scale(win)
    win.grab_set()  # a short focused form, not a live-session overlay (unlike UI-10/UI-11)

    dialogs.banner(win, scale, heading, subtitle=intro)

    body_wrap = ScrollableFrame(win, bg=p["surface"])
    body_wrap.pack(fill=tk.BOTH, expand=True)
    body = body_wrap.scrollable_frame

    # dialogs.action_bar() packs its bar + hairline rule straight onto its
    # parent, so re-rendering into `win` on every state change (submit
    # error, success) would leave the *previous* bar behind instead of
    # replacing it. Giving it one persistent parent to clear each render
    # keeps this in the same destroy-then-rebuild pattern as `body`.
    footer_shell = tk.Frame(win, bg=p["surface"])
    footer_shell.pack(fill=tk.X, side=tk.BOTTOM)

    # Survives across re-renders (e.g. a failed-to-queue retry) so the
    # learner's input is never silently discarded (§빈/로딩/에러).
    form = {"category": "", "note": "", "response": response_initial or "",
            "submitted": False, "report_id": None, "error": None}
    submit_ref: dict[str, tk.Widget | None] = {"btn": None}

    def _can_submit() -> bool:
        if not form["category"]:
            return False
        if response_max is not None and not form["response"].strip():
            return False
        return True

    def _sync_submit_state() -> None:
        btn = submit_ref.get("btn")
        if btn is not None:
            btn.config(state=(tk.NORMAL if _can_submit() else tk.DISABLED))

    def _on_submit() -> None:
        report = build_report(form["category"], form["note"].strip(),
                              form["response"].strip())
        try:
            worker.submit_in_background(report.report_id, models.REPORT_ENDPOINT,
                                        report.to_json())
        except Exception as exc:
            form["error"] = str(exc)
            _render()
            return
        form["submitted"] = True
        form["report_id"] = report.report_id
        _render()

    def _render() -> None:
        for child in body.winfo_children():
            child.destroy()
        for child in footer_shell.winfo_children():
            child.destroy()
        submit_ref["btn"] = None  # the button above was just destroyed too

        if form["submitted"]:
            _render_success()
            return

        row = 0
        if subject_title:
            tk.Label(body, text=subject_title, font=theme.font(10, "bold"),
                     bg=p["surface"], fg=p["text"], wraplength=420,
                     justify=tk.LEFT, anchor="w").pack(fill=tk.X, padx=16,
                                                       pady=(16, 0))
            if subject_subtitle:
                tk.Label(body, text=subject_subtitle, font=theme.font(8),
                         bg=p["surface"], fg=p["text_muted"], anchor="w").pack(
                    fill=tk.X, padx=16, pady=(2, 0))
            ttk.Separator(body, orient=tk.HORIZONTAL).pack(fill=tk.X, padx=16,
                                                           pady=12)

        if response_max is not None:
            _render_response_field(body)
            if sensitive_warning:
                tk.Label(body, text=sensitive_warning, font=theme.font(9, "bold"),
                         bg=p["surface"], fg=p["danger"], wraplength=420,
                         justify=tk.LEFT, anchor="w").pack(fill=tk.X, padx=16,
                                                           pady=(0, 8))

        _render_categories(body)
        _render_note_field(body)

        tk.Label(body, text=t("report_dialog.privacy_note",
                              "Don't include personal information you wouldn't "
                              "want stored in a report log."),
                 font=theme.font(8), bg=p["surface"], fg=p["text_muted"],
                 wraplength=420, justify=tk.LEFT, anchor="w").pack(
            fill=tk.X, padx=16, pady=(12, 8))

        if form["error"]:
            tk.Label(body, text=form["error"], font=theme.font(9),
                     bg=p["surface"], fg=p["danger"], wraplength=420,
                     justify=tk.LEFT, anchor="w").pack(fill=tk.X, padx=16,
                                                       pady=(0, 8))

        bar = dialogs.action_bar(footer_shell)
        submit_btn = dialogs.button(bar, t("report_dialog.submit_btn", "Submit"),
                                    _on_submit, variant="primary", scale=scale)
        submit_btn.pack(side=tk.RIGHT, padx=8, pady=8)
        dialogs.button(bar, t("report_dialog.cancel_btn", "Cancel"), win.destroy,
                       variant="ghost", scale=scale).pack(side=tk.RIGHT, pady=8)
        submit_ref["btn"] = submit_btn
        _sync_submit_state()

    def _render_response_field(parent_frame: tk.Widget) -> None:
        frame = tk.Frame(parent_frame, bg=p["surface"])
        frame.pack(fill=tk.X, padx=16, pady=(16, 4))
        text_widget = tk.Text(frame, height=5, font=theme.font(10), wrap=tk.WORD)
        text_widget.insert("1.0", form["response"])
        text_widget.pack(fill=tk.X)
        counter = tk.Label(frame, text="", font=theme.font(8), bg=p["surface"],
                           fg=p["text_muted"], anchor="e")
        counter.pack(fill=tk.X)

        def _on_change(_event=None) -> None:
            # <<Modified>> (not <KeyRelease>) so paste/IME/programmatic edits
            # are caught too, not just literal keystrokes — Tk requires
            # clearing the flag or it never fires again after the first edit.
            text_widget.edit_modified(False)
            text = text_widget.get("1.0", f"{tk.END}-1c")
            if len(text) > response_max:
                text = text[:response_max]
                text_widget.delete("1.0", tk.END)
                text_widget.insert("1.0", text)
                text_widget.edit_modified(False)
            form["response"] = text
            if _event is not None:
                # Only an actual edit clears a submit error — the unconditional
                # call below just repaints the counter/truncation on (re)render,
                # including the very re-render an error triggers, and must not
                # wipe out the error it was asked to display.
                form["error"] = None
            counter.config(text=f"{len(text)}/{response_max}")
            _sync_submit_state()

        text_widget.bind("<<Modified>>", _on_change)
        _on_change()

    def _render_categories(parent_frame: tk.Widget) -> None:
        tk.Label(parent_frame, text=t("report_dialog.category_label", "Category"),
                 font=theme.font(10, "bold"), bg=p["surface"], fg=p["text"],
                 anchor="w").pack(fill=tk.X, padx=16, pady=(8, 4))
        category_var = tk.StringVar(value=form["category"])

        def _on_pick() -> None:
            form["category"] = category_var.get()
            form["error"] = None
            _sync_submit_state()

        for wire_value, label_key, default_label in categories:
            ttk.Radiobutton(parent_frame, text=t(label_key, default_label),
                           value=wire_value, variable=category_var,
                           command=_on_pick).pack(anchor="w", padx=16, pady=2)

    def _render_note_field(parent_frame: tk.Widget) -> None:
        tk.Label(parent_frame, text=t("report_dialog.note_label",
                                      "Additional details (optional)"),
                 font=theme.font(10, "bold"), bg=p["surface"], fg=p["text"],
                 anchor="w").pack(fill=tk.X, padx=16, pady=(12, 4))
        frame = tk.Frame(parent_frame, bg=p["surface"])
        frame.pack(fill=tk.X, padx=16)
        note_text = tk.Text(frame, height=3, font=theme.font(10), wrap=tk.WORD)
        note_text.insert("1.0", form["note"])
        note_text.pack(fill=tk.X)
        counter = tk.Label(frame, text=f"{len(form['note'])}/{optional_note_max}",
                           font=theme.font(8), bg=p["surface"], fg=p["text_muted"],
                           anchor="e")
        counter.pack(fill=tk.X)

        def _on_change(_event=None) -> None:
            note_text.edit_modified(False)
            text = note_text.get("1.0", f"{tk.END}-1c")
            if len(text) > optional_note_max:
                text = text[:optional_note_max]
                note_text.delete("1.0", tk.END)
                note_text.insert("1.0", text)
                note_text.edit_modified(False)
            form["note"] = text
            form["error"] = None
            counter.config(text=f"{len(text)}/{optional_note_max}")

        note_text.bind("<<Modified>>", _on_change)

    def _render_success() -> None:
        tk.Label(body, text=t("report_dialog.success_title", "Report submitted"),
                 font=theme.font_title_medium(), bg=p["surface"], fg=p["text"],
                 anchor="w").pack(fill=tk.X, padx=16, pady=(16, 4))
        tk.Label(body, text=t("report_dialog.success_body",
                              "Your report has been queued for delivery."),
                 font=theme.font(10), bg=p["surface"], fg=p["text"], wraplength=420,
                 justify=tk.LEFT, anchor="w").pack(fill=tk.X, padx=16, pady=(0, 12))

        id_row = tk.Frame(body, bg=p["surface"])
        id_row.pack(fill=tk.X, padx=16, pady=(0, 4))
        tk.Label(id_row, text=t("report_dialog.report_id_label", "Report ID:"),
                 font=theme.font(9, "bold"), bg=p["surface"], fg=p["text_muted"]
                 ).pack(side=tk.LEFT)
        id_entry = tk.Entry(id_row, font=("Consolas", 9), relief=tk.FLAT,
                            bg=p["surface_alt"], fg=p["text"])
        id_entry.insert(0, form["report_id"])
        id_entry.config(state="readonly", readonlybackground=p["surface_alt"])
        id_entry.pack(side=tk.LEFT, padx=(8, 0), fill=tk.X, expand=True)

        tk.Label(body, text=t("report_dialog.report_id_hint",
                              "Keep this ID if you need to follow up about this "
                              "report."),
                 font=theme.font(8), bg=p["surface"], fg=p["text_muted"],
                 wraplength=420, justify=tk.LEFT, anchor="w").pack(
            fill=tk.X, padx=16, pady=(4, 16))

        bar = dialogs.action_bar(footer_shell)
        dialogs.button(bar, t("report_dialog.close_btn", "Close"), win.destroy,
                       variant="primary", scale=scale).pack(side=tk.RIGHT, padx=8,
                                                            pady=8)

    _render()
    dialogs.retint_default_bg(win, p["surface"])
    dialogs.place_window(win, parent, width=480, height=620, scale=scale,
                         min_size=(380, 360))
    return win


def show_content_issue_report_dialog(
    parent: tk.Misc, *, content_type: str, content_id: str, content_title: str,
    surface: str,
) -> tk.Toplevel:
    def _build(category: str, note: str, _response: str) -> models.ContentIssueReport:
        return models.ContentIssueReport(
            category=category, content_type=content_type, content_id=content_id,
            content_title=content_title, surface=surface, optional_note=note,
        )

    return _show_report_dialog(
        parent,
        window_title=t("content_report.window_title", "Report a content issue"),
        heading=t("content_report.title", "Report a content issue"),
        intro=t("content_report.intro",
               "Tell us what's wrong with this case's content."),
        categories=models.CONTENT_ISSUE_CATEGORIES,
        optional_note_max=models.OPTIONAL_NOTE_MAX,
        subject_title=content_title,
        subject_subtitle=f"{content_type} · {content_id}",
        build_report=_build,
    )


def show_ai_response_report_dialog(
    parent: tk.Misc, *, ai_response: str, surface: str, provider: str, model: str,
) -> tk.Toplevel:
    def _build(category: str, note: str, response_text: str) -> models.AiResponseReport:
        return models.AiResponseReport(
            category=category, surface=surface, ai_response=response_text,
            provider=provider, model=model, optional_note=note,
        )

    return _show_report_dialog(
        parent,
        window_title=t("ai_report.window_title", "Report this AI response"),
        heading=t("ai_report.title", "Report this AI response"),
        intro=t("ai_report.intro", "Tell us what's wrong with what the AI said."),
        categories=models.AI_REPORT_CATEGORIES,
        optional_note_max=models.OPTIONAL_NOTE_MAX,
        response_initial=ai_response,
        response_max=models.AI_RESPONSE_MAX,
        sensitive_warning=t("ai_report.sensitive_warning",
                            "Don't include personal information in your report."),
        build_report=_build,
    )
