"""기록 — the Korean CPX score history (Android `KmleCpxHistoryScreen`).

Lists only CPX rows (`queries.list_kmle_sessions`); the English Session History
never sees them, and this tab never shows an English session.

Android opens a full-screen result card when a row is tapped. Here the list and
the card sit side by side: pick a row on the left, read its card on the right —
the card is rebuilt from the stored case and grader reply (`open_result`), so it
is the same card the learner saw when the station ended, disputed verdicts
included.
"""
from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk
from typing import Callable, Optional

from app.analysis import kmle_session
from app.db import kmle_queries, queries
from app.ui import kmle_common as kc
from app.ui import kmle_grading, theme
from app.ui.kmle_result_view import KmleResultView

EMPTY_NOTE = "아직 기록이 없습니다. 스테이션에서 증상을 골라 첫 스테이션을 시작해 보세요."


class KmleHistoryTab:
    def __init__(self, notebook: ttk.Notebook, dev_mode: bool = False, *,
                 on_records_changed: Optional[Callable[[], None]] = None) -> None:
        p = theme.PALETTE
        self.frame = tk.Frame(notebook, bg=p["bg"])
        self.dev_mode = dev_mode
        self._on_records_changed = on_records_changed
        self.rows: list[dict] = []
        self.scores: dict[int, Optional[int]] = {}
        self.grading_ids: set[int] = set()
        self.last_deleted: Optional[int] = None

        header = tk.Frame(self.frame, bg=p["bg"])
        header.pack(fill=tk.X, padx=16, pady=(14, 8))
        tk.Label(header, text="CPX 채점 기록", font=theme.font(15, "bold"), bg=p["bg"],
                 fg=p["text"]).pack(side=tk.LEFT)

        self._undo_bar = tk.Frame(self.frame, bg=p["info_bg"])
        self._undo_label = tk.Label(self._undo_bar, text="", font=theme.font(9), bg=p["info_bg"],
                                    fg=p["text"], anchor="w")
        self._undo_label.pack(side=tk.LEFT, padx=12, pady=6)
        ttk.Button(self._undo_bar, text="되돌리기", command=self.undo_delete).pack(
            side=tk.RIGHT, padx=12, pady=4)

        body = tk.Frame(self.frame, bg=p["bg"])
        body.pack(fill=tk.BOTH, expand=True, padx=(16, 0), pady=(0, 10))
        self._body = body
        body.columnconfigure(0, weight=5, uniform="history")
        body.columnconfigure(1, weight=6, uniform="history")
        body.rowconfigure(0, weight=1)

        left = tk.Frame(body, bg=p["bg"])
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        actions = tk.Frame(left, bg=p["bg"])
        actions.pack(side=tk.BOTTOM, fill=tk.X, pady=(8, 0))
        self._grade_button = ttk.Button(actions, text="채점하기", style=theme.PRIMARY_BUTTON,
                                        command=self.grade_selected, state=tk.DISABLED)
        self._grade_button.pack(side=tk.LEFT)
        self._delete_button = ttk.Button(actions, text="기록 삭제", command=self.confirm_delete,
                                         state=tk.DISABLED)
        self._delete_button.pack(side=tk.RIGHT)
        self._empty_label = kc.WrapLabel(left, text=EMPTY_NOTE, font=theme.font(10), bg=p["bg"],
                                         fg=p["text_muted"])
        tree_frame = tk.Frame(left, bg=p["bg"])
        tree_frame.pack(fill=tk.BOTH, expand=True)
        self.tree = ttk.Treeview(tree_frame, columns=("date", "minutes", "score"),
                                 selectmode="browse")
        scroll = ttk.Scrollbar(tree_frame, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.tree.pack(fill=tk.BOTH, expand=True)
        self.tree.heading("#0", text="스테이션")
        self.tree.heading("date", text="날짜")
        self.tree.heading("minutes", text="시간")
        self.tree.heading("score", text="점수")
        px = lambda value: kc.px(self.frame, value)  # noqa: E731
        self.tree.column("#0", width=px(220), minwidth=px(140), stretch=True)
        self.tree.column("date", width=px(128), minwidth=px(120), stretch=False)
        self.tree.column("minutes", width=px(52), minwidth=px(48), stretch=False, anchor="center")
        self.tree.column("score", width=px(76), minwidth=px(70), stretch=False, anchor="center")
        self.tree.bind("<<TreeviewSelect>>", self._on_select)

        self.result_view = KmleResultView(
            body, on_override=self._override, on_grade=self.grade_selected, columns=1,
            title="결과표",
        )
        self.result_view.grid(row=0, column=1, sticky="nsew")
        self._placeholder = tk.Label(
            self.result_view, text="왼쪽에서 기록을 고르면 결과표가 나타납니다.",
            font=theme.font(10), bg=p["bg"], fg=p["text_muted"])
        self.frame.after(150, self.refresh)

    # ── list ─────────────────────────────────────────────────────────────────

    def refresh(self) -> None:
        """Re-read the CPX rows; keeps the selected row when it still exists."""
        selected = self.selected_id()
        self.rows = [row for row in kmle_queries.list_sessions() if kmle_session.is_record(row)]
        self.scores = {row["id"]: kmle_session.stored_overall(row) for row in self.rows}
        self.tree.delete(*self.tree.get_children())
        for row in self.rows:
            session_id = row["id"]
            score = self.scores[session_id]
            text = "채점 중…" if session_id in self.grading_ids else kc.score_text(score)
            self.tree.insert(
                "", tk.END, iid=str(session_id), text=row.get("case_name") or "",
                values=(kc.short_date(row.get("created_at") or ""),
                        f"{int(row.get('duration_seconds') or 0) // 60}분", text))
        if self.rows:
            self._empty_label.pack_forget()
        elif not kc.packed(self._empty_label):
            self._empty_label.pack(fill=tk.X, pady=(0, 8), before=self.tree.master)
        if selected is not None and self.tree.exists(str(selected)):
            self.tree.selection_set(str(selected))
        else:
            self._show_result(None)
        self._sync_buttons()

    def activate(self) -> None:
        self.refresh()

    def selected_id(self) -> Optional[int]:
        selection = self.tree.selection()
        return int(selection[0]) if selection else None

    def select(self, session_id: int) -> None:
        if self.tree.exists(str(session_id)):
            self.tree.selection_set(str(session_id))
            self.tree.see(str(session_id))
            self._on_select()

    def _row(self, session_id: Optional[int]) -> Optional[dict]:
        return next((row for row in self.rows if row["id"] == session_id), None)

    def _on_select(self, _event=None) -> None:
        self._show_result(self.selected_id())
        self._sync_buttons()

    def _show_result(self, session_id: Optional[int]) -> None:
        row = self._row(session_id)
        result = kmle_session.open_result(row) if row is not None else None
        self.result_view.set_result(result)
        if result is None:
            self._placeholder.place(relx=0.5, rely=0.4, anchor="center")
        else:
            self._placeholder.place_forget()

    def can_grade(self, session_id: Optional[int]) -> bool:
        """An ungraded row with something said, not already being graded (Android's 채점하기 rule)."""
        row = self._row(session_id)
        return (
            row is not None
            and self.scores.get(row["id"]) is None
            and row["id"] not in self.grading_ids
            and int(row.get("learner_turn_count") or 0) > 0
        )

    def _sync_buttons(self) -> None:
        session_id = self.selected_id()
        self._grade_button.config(state=tk.NORMAL if self.can_grade(session_id) else tk.DISABLED)
        self._delete_button.config(state=tk.NORMAL if session_id is not None else tk.DISABLED)

    # ── actions ──────────────────────────────────────────────────────────────

    def grade_selected(self) -> None:
        """Grade a row that has no grade yet: failed, stored without a key, or a mock station."""
        session_id = self.selected_id()
        row = self._row(session_id)
        if row is None or not self.can_grade(session_id):
            return
        self.grading_ids.add(session_id)
        self.refresh()
        dev_mode = self.dev_mode

        def done(_outcome, error) -> None:
            self.grading_ids.discard(session_id)
            self.refresh()
            self._changed()
            if error is not None:
                messagebox.showwarning("CPX", str(error) or "채점하지 못했어요. 다시 시도해 주세요.",
                                       parent=self.frame.winfo_toplevel())

        kc.run_in_background(self.frame, lambda: kmle_grading.regrade(row, dev_mode=dev_mode), done)

    def _override(self, key: str, status: str) -> None:
        current = self.result_view.result
        if current is None:
            return
        updated = kmle_grading.apply_override(current.session_id, key, status)
        if updated is None:
            return
        self.result_view.set_result(updated)
        # The score in the list follows the corrected card.
        self.scores[current.session_id] = updated.scorecard.overall
        for row in self.rows:
            if row["id"] == current.session_id:
                row["raw_eval_json"] = (kmle_queries.get(current.session_id) or {}).get("raw_eval_json")
        if self.tree.exists(str(current.session_id)):
            self.tree.set(str(current.session_id), "score", kc.score_text(updated.scorecard.overall))
        self._changed()

    def confirm_delete(self) -> None:
        row = self._row(self.selected_id())
        if row is None:
            return
        choice = kc.choice_dialog(
            self.frame, "기록 삭제", f"'{row.get('case_name') or ''}' 기록을 휴지통으로 옮길까요?",
            [("삭제", "delete", "primary"), ("취소", "cancel", "neutral")],
        )
        if choice == "delete":
            self.delete(row["id"])

    def delete(self, session_id: int) -> None:
        """Move a record to the trash (kept for a week, like any other session)."""
        queries.soft_delete_session(session_id)
        self.last_deleted = session_id
        self._undo_label.config(text="기록을 휴지통으로 옮겼어요. 일주일 뒤에 완전히 지워집니다.")
        if not kc.packed(self._undo_bar):
            self._undo_bar.pack(fill=tk.X, padx=16, pady=(0, 8), before=self._body)
        self.refresh()
        self._changed()

    def undo_delete(self) -> None:
        if self.last_deleted is None:
            return
        queries.restore_session(self.last_deleted)
        restored, self.last_deleted = self.last_deleted, None
        self._undo_bar.pack_forget()
        self.refresh()
        self.select(restored)
        self._changed()

    def _changed(self) -> None:
        if self._on_records_changed is not None:
            self._on_records_changed()
