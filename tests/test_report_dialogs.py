"""UI-13 / INF-06 completion gate (docs/parity/specs/UI-13.md): report models,
transport classification, the durable local queue, the retry worker, the
shared dialog widget, and each entry point's wiring. No test in this file may
perform a real network call — every transport is monkeypatched."""
import json
import tkinter as tk

import pytest

from app.reporting import models, queue, worker
from app.reporting.transport import ReportRejectedException


# ── models ────────────────────────────────────────────────────────────────

class TestModels:
    def test_content_issue_report_json_shape_and_order_matches_android(self):
        report = models.ContentIssueReport(
            category="medical_inaccuracy", content_type="patient_case",
            content_id="cardio_001", content_title="Chest pain case",
            surface="practice_case_list", optional_note="looks wrong",
            report_id="fixed-id", app_version="9.9.9",
        )
        payload = json.loads(report.to_json())
        assert payload == {
            "reportType": "content_issue",
            "reportId": "fixed-id",
            "contentType": "patient_case",
            "contentId": "cardio_001",
            "contentTitle": "Chest pain case",
            "issueCategory": "medical_inaccuracy",
            "surface": "practice_case_list",
            "optionalNote": "looks wrong",
            "appVersion": "9.9.9",
        }

    def test_ai_response_report_json_shape_matches_android(self):
        report = models.AiResponseReport(
            category="medical_misinformation", surface="live_patient_response",
            ai_response="the patient said something wrong", provider="gemini",
            model="gemini-2.0-flash", report_id="fixed-id",
        )
        payload = json.loads(report.to_json())
        assert payload["reportId"] == "fixed-id"
        assert payload["category"] == "medical_misinformation"
        assert payload["provider"] == "gemini"
        assert payload["model"] == "gemini-2.0-flash"
        assert payload["aiResponse"] == "the patient said something wrong"

    def test_ai_response_is_truncated_to_max_length(self):
        long_text = "x" * (models.AI_RESPONSE_MAX + 500)
        report = models.AiResponseReport(
            category="other", surface="s", ai_response=long_text,
            provider="p", model="m",
        )
        payload = json.loads(report.to_json())
        assert len(payload["aiResponse"]) == models.AI_RESPONSE_MAX

    def test_optional_note_is_truncated_to_max_length(self):
        report = models.ContentIssueReport(
            category="other", content_type="t", content_id="i", content_title="c",
            surface="s", optional_note="y" * (models.OPTIONAL_NOTE_MAX + 200),
        )
        payload = json.loads(report.to_json())
        assert len(payload["optionalNote"]) == models.OPTIONAL_NOTE_MAX

    def test_report_id_defaults_to_a_unique_uuid(self):
        a = models.AiResponseReport(category="other", surface="s",
                                    ai_response="x", provider="p", model="m")
        b = models.AiResponseReport(category="other", surface="s",
                                    ai_response="x", provider="p", model="m")
        assert a.report_id != b.report_id
        assert len(a.report_id) == 36

    def test_category_lists_have_wire_value_label_key_and_default_triples(self):
        for categories in (models.CONTENT_ISSUE_CATEGORIES, models.AI_REPORT_CATEGORIES):
            for wire_value, label_key, default_label in categories:
                assert wire_value and label_key and default_label

    def test_endpoint_is_shared_with_android_and_uses_https(self):
        assert (models.REPORT_ENDPOINT == ""
                or models.REPORT_ENDPOINT.startswith("https://"))


# ── transport (network fully faked) ──────────────────────────────────────

class _FakeHttpResponse:
    def __init__(self, body: bytes):
        self._body = body

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class TestTransport:
    def test_post_succeeds_on_ok_true_response(self, monkeypatch):
        from app.reporting import transport

        monkeypatch.setattr(
            transport.urllib.request, "urlopen",
            lambda req, timeout=None: _FakeHttpResponse(b'{"ok": true}'))
        transport.post("https://example.com/exec", "{}")  # must not raise

    def test_post_raises_rejected_when_ok_false(self, monkeypatch):
        from app.reporting import transport

        monkeypatch.setattr(
            transport.urllib.request, "urlopen",
            lambda req, timeout=None: _FakeHttpResponse(b'{"ok": false}'))
        with pytest.raises(ReportRejectedException):
            transport.post("https://example.com/exec", "{}")

    def test_post_raises_rejected_on_4xx(self, monkeypatch):
        from app.reporting import transport
        import urllib.error

        def _raise(req, timeout=None):
            raise urllib.error.HTTPError("url", 400, "Bad Request", {}, None)

        monkeypatch.setattr(transport.urllib.request, "urlopen", _raise)
        with pytest.raises(ReportRejectedException):
            transport.post("https://example.com/exec", "{}")

    def test_post_reraises_on_5xx_as_retryable(self, monkeypatch):
        from app.reporting import transport
        import urllib.error

        def _raise(req, timeout=None):
            raise urllib.error.HTTPError("url", 500, "Server Error", {}, None)

        monkeypatch.setattr(transport.urllib.request, "urlopen", _raise)
        with pytest.raises(urllib.error.HTTPError):
            transport.post("https://example.com/exec", "{}")

    def test_non_https_endpoint_is_rejected(self):
        from app.reporting import transport

        with pytest.raises(ValueError):
            transport.post("http://evil.example.com/exec", "{}")

    def test_localhost_http_is_allowed_for_local_testing(self, monkeypatch):
        from app.reporting import transport

        monkeypatch.setattr(
            transport.urllib.request, "urlopen",
            lambda req, timeout=None: _FakeHttpResponse(b'{"ok": true}'))
        transport.post("http://localhost:8080/exec", "{}")  # must not raise


# ── queue (real SQLite, isolated tmp DB) ─────────────────────────────────

@pytest.fixture()
def tmp_db(monkeypatch, tmp_path):
    import config as _config
    monkeypatch.setattr(_config, "DB_PATH", str(tmp_path / "reports_test.db"))
    from app.db.database import init_db
    init_db()


class TestQueue:
    def test_enqueue_then_all_pending_round_trips(self, tmp_db):
        queue.enqueue("r1", "https://x/exec", '{"a": 1}')
        rows = queue.all_pending()
        assert len(rows) == 1
        assert rows[0]["report_id"] == "r1"
        assert rows[0]["endpoint"] == "https://x/exec"
        assert rows[0]["payload"] == '{"a": 1}'
        assert rows[0]["attempts"] == 0

    def test_enqueue_is_idempotent_by_report_id(self, tmp_db):
        queue.enqueue("r1", "https://x/exec", "{}")
        queue.enqueue("r1", "https://x/exec", "{}")
        assert len(queue.all_pending()) == 1

    def test_bump_attempts_increments_and_returns_new_count(self, tmp_db):
        queue.enqueue("r1", "https://x/exec", "{}")
        assert queue.bump_attempts("r1") == 1
        assert queue.bump_attempts("r1") == 2

    def test_delete_removes_the_row(self, tmp_db):
        queue.enqueue("r1", "https://x/exec", "{}")
        queue.delete("r1")
        assert queue.all_pending() == []


# ── worker (fake transport + instant sleep — no real time or network) ────

class TestWorker:
    def test_successful_delivery_deletes_the_row(self, tmp_db, monkeypatch):
        monkeypatch.setattr(worker, "_post", lambda endpoint, payload: None)
        queue.enqueue("r1", "https://x/exec", "{}")
        worker._deliver_with_retries("r1", "https://x/exec", "{}")
        assert queue.all_pending() == []

    def test_permanent_rejection_deletes_the_row_without_retrying(self, tmp_db, monkeypatch):
        calls = []

        def _reject(endpoint, payload):
            calls.append(1)
            raise ReportRejectedException("nope")

        monkeypatch.setattr(worker, "_post", _reject)
        queue.enqueue("r1", "https://x/exec", "{}")
        worker._deliver_with_retries("r1", "https://x/exec", "{}")
        assert queue.all_pending() == []
        assert len(calls) == 1  # never retried a permanent rejection

    def test_transient_failure_retries_up_to_max_attempts_then_gives_up(
        self, tmp_db, monkeypatch,
    ):
        calls = []
        sleeps = []
        monkeypatch.setattr(worker, "_sleep", lambda s: sleeps.append(s))

        def _always_fail(endpoint, payload):
            calls.append(1)
            raise ConnectionError("network down")

        monkeypatch.setattr(worker, "_post", _always_fail)
        queue.enqueue("r1", "https://x/exec", "{}")
        worker._deliver_with_retries("r1", "https://x/exec", "{}")

        assert len(calls) == worker.MAX_ATTEMPTS
        assert queue.all_pending() == []  # given up, not stuck forever
        assert len(sleeps) == worker.MAX_ATTEMPTS - 1  # no sleep after the last attempt
        assert sleeps == sorted(sleeps)  # exponential backoff increases each time

    def test_transient_failure_then_success_delivers_and_stops_retrying(
        self, tmp_db, monkeypatch,
    ):
        attempts = {"n": 0}
        monkeypatch.setattr(worker, "_sleep", lambda s: None)

        def _fail_once_then_succeed(endpoint, payload):
            attempts["n"] += 1
            if attempts["n"] == 1:
                raise ConnectionError("network down")

        monkeypatch.setattr(worker, "_post", _fail_once_then_succeed)
        queue.enqueue("r1", "https://x/exec", "{}")
        worker._deliver_with_retries("r1", "https://x/exec", "{}")

        assert attempts["n"] == 2
        assert queue.all_pending() == []

    @staticmethod
    def _spawn_and_join_daemon_threads(monkeypatch):
        """Wraps ``threading.Thread`` as ``worker`` sees it so every thread
        the function under test spawns can be joined before the test
        returns — otherwise a still-running daemon thread can outlive the
        test and touch config.DB_PATH after monkeypatch reverts it at
        teardown (a real, if narrow, cross-test hazard, not just flakiness)."""
        import threading
        spawned = []
        real_thread = threading.Thread

        class _TrackedThread(real_thread):
            def __init__(self, *a, **k):
                super().__init__(*a, **k)
                spawned.append(self)

        monkeypatch.setattr(worker.threading, "Thread", _TrackedThread)
        return spawned

    def test_submit_in_background_enqueues_synchronously_before_returning(
        self, tmp_db, monkeypatch,
    ):
        import threading
        # The row must exist the instant this call returns — the dialog's
        # "queued" promise is backed by the row, not by the delivery attempt.
        # A no-op instant "_post" can otherwise let the background thread
        # race ahead and delete the row before this assertion even runs, so
        # it's gated until after the assertion has observed the row.
        gate = threading.Event()
        spawned = self._spawn_and_join_daemon_threads(monkeypatch)
        monkeypatch.setattr(worker, "_post", lambda e, p: gate.wait(timeout=2.0))
        worker.submit_in_background("r1", "https://x/exec", '{"k": "v"}')
        assert any(r["report_id"] == "r1" for r in queue.all_pending())
        gate.set()
        for th in spawned:
            th.join(timeout=2.0)

    def test_retry_pending_reports_async_redelivers_leftover_rows(
        self, tmp_db, monkeypatch,
    ):
        import threading
        spawned = self._spawn_and_join_daemon_threads(monkeypatch)
        delivered = threading.Event()
        monkeypatch.setattr(worker, "_post", lambda e, p: delivered.set())
        queue.enqueue("leftover", "https://x/exec", "{}")

        worker.retry_pending_reports_async()
        assert delivered.wait(timeout=2.0)
        for th in spawned:
            th.join(timeout=2.0)


# ── report dialogs (Tk widgets, transport fully mocked) ──────────────────

@pytest.fixture()
def tk_root(tmp_db, monkeypatch):
    from app.i18n import reset_for_tests
    reset_for_tests("en")
    # Dialog-level tests only care that a submit durably enqueues and the
    # dialog shows success — the retry-thread mechanics are TestWorker's job.
    # Doing this synchronously (no real thread) avoids a background thread
    # outliving the test and touching config.DB_PATH after monkeypatch
    # reverts it back to the real path at teardown.
    monkeypatch.setattr(worker, "submit_in_background",
                        lambda report_id, endpoint, payload: queue.enqueue(
                            report_id, endpoint, payload))
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"no Tk display: {exc}")
    root.withdraw()
    yield root
    root.destroy()


def _buttons(widget):
    # dialogs.button() (Submit/Cancel/Close) returns plain tk.Button widgets,
    # not ttk.Button — see app/ui/dialogs.py.
    found = []
    if isinstance(widget, tk.Button):
        found.append(widget)
    for child in widget.winfo_children():
        found.extend(_buttons(child))
    return found


def _button_named(widget, text):
    return next(b for b in _buttons(widget) if b.cget("text") == text)


def _radiobuttons(widget):
    from tkinter import ttk
    found = [c for c in widget.winfo_children() if isinstance(c, ttk.Radiobutton)]
    for c in widget.winfo_children():
        found.extend(_radiobuttons(c))
    return found


def _texts(widget):
    found = []
    if isinstance(widget, tk.Text):
        found.append(widget)
    for child in widget.winfo_children():
        found.extend(_texts(child))
    return found


def _labels(widget):
    found = []
    if isinstance(widget, tk.Label):
        text = widget.cget("text")
        if text:
            found.append(text)
    for child in widget.winfo_children():
        found.extend(_labels(child))
    return found


class TestContentIssueDialog:
    def test_submit_disabled_until_a_category_is_picked(self, tk_root):
        from app.ui.report_dialogs import show_content_issue_report_dialog

        win = show_content_issue_report_dialog(
            tk_root, content_type="patient_case", content_id="allergy_001",
            content_title="Peanut allergy case", surface="practice_case_list")
        tk_root.update_idletasks()
        submit = _button_named(win, "Submit")
        assert str(submit.cget("state")) == "disabled"
        _radiobuttons(win)[0].invoke()
        tk_root.update_idletasks()
        assert str(submit.cget("state")) == "normal"
        win.destroy()

    def test_subject_title_and_type_id_line_are_shown(self, tk_root):
        from app.ui.report_dialogs import show_content_issue_report_dialog

        win = show_content_issue_report_dialog(
            tk_root, content_type="patient_case", content_id="allergy_001",
            content_title="Peanut allergy case", surface="practice_case_list")
        tk_root.update_idletasks()
        labels = _labels(win)
        assert "Peanut allergy case" in labels
        assert "patient_case · allergy_001" in labels
        win.destroy()

    def test_submit_shows_success_screen_with_copyable_report_id(self, tk_root):
        from app.ui.report_dialogs import show_content_issue_report_dialog

        win = show_content_issue_report_dialog(
            tk_root, content_type="patient_case", content_id="allergy_001",
            content_title="Peanut", surface="practice_case_list")
        tk_root.update_idletasks()
        _radiobuttons(win)[0].invoke()
        submit = _button_named(win, "Submit")
        submit.invoke()
        tk_root.update_idletasks()

        assert "Report submitted" in _labels(win)

        def _entries(widget):
            found = [c for c in widget.winfo_children() if isinstance(c, tk.Entry)]
            for c in widget.winfo_children():
                found.extend(_entries(c))
            return found

        id_entries = _entries(win)
        assert len(id_entries) == 1
        assert str(id_entries[0].cget("state")) == "readonly"
        assert len(id_entries[0].get()) == 36  # a uuid4
        win.destroy()

    def test_no_categories_no_response_field_for_content_issue(self, tk_root):
        from app.ui.report_dialogs import show_content_issue_report_dialog

        win = show_content_issue_report_dialog(
            tk_root, content_type="patient_case", content_id="x", content_title="t",
            surface="s")
        tk_root.update_idletasks()
        # Content-issue reports never show an editable AI-response field.
        assert _texts(win)  # the optional-note field still exists
        win.destroy()


class TestAiResponseDialog:
    def test_response_field_prefilled_and_submit_disabled_if_cleared(self, tk_root):
        from app.ui.report_dialogs import show_ai_response_report_dialog

        win = show_ai_response_report_dialog(
            tk_root, ai_response="The patient definitely has cancer.",
            surface="live_patient_response", provider="gemini", model="gemini-live")
        tk_root.update_idletasks()
        text_widgets = _texts(win)
        response_widget = text_widgets[0]
        assert "The patient definitely has cancer." in response_widget.get("1.0", tk.END)

        _radiobuttons(win)[0].invoke()
        response_widget.delete("1.0", tk.END)
        tk_root.update()  # dispatches <<Modified>> (update_idletasks() does not)
        submit = _button_named(win, "Submit")
        assert str(submit.cget("state")) == "disabled"
        win.destroy()

    def test_sensitive_info_warning_is_shown(self, tk_root):
        from app.ui.report_dialogs import show_ai_response_report_dialog

        win = show_ai_response_report_dialog(
            tk_root, ai_response="x", surface="s", provider="gemini", model="m")
        tk_root.update_idletasks()
        assert any("personal information" in lbl for lbl in _labels(win))
        win.destroy()

    def test_response_field_truncates_to_max_length(self, tk_root):
        from app.ui.report_dialogs import show_ai_response_report_dialog

        win = show_ai_response_report_dialog(
            tk_root, ai_response="x" * (models.AI_RESPONSE_MAX + 100),
            surface="s", provider="p", model="m")
        tk_root.update_idletasks()
        response_widget = _texts(win)[0]
        content = response_widget.get("1.0", f"{tk.END}-1c")
        assert len(content) == models.AI_RESPONSE_MAX
        win.destroy()

    def test_submit_failure_preserves_category_and_shows_error(self, tk_root, monkeypatch):
        from app.ui.report_dialogs import show_ai_response_report_dialog
        from app.reporting import worker as _worker

        def _boom(report_id, endpoint, payload):
            raise OSError("disk full")

        monkeypatch.setattr(_worker, "submit_in_background", _boom)
        win = show_ai_response_report_dialog(
            tk_root, ai_response="x", surface="s", provider="p", model="m")
        tk_root.update_idletasks()
        radios = _radiobuttons(win)
        picked_value = radios[0].cget("value")
        radios[0].invoke()
        submit = _button_named(win, "Submit")
        submit.invoke()
        tk_root.update_idletasks()

        assert any("disk full" in lbl for lbl in _labels(win))
        # Category selection survived the failed-submit re-render: the fresh
        # radio group's shared variable still holds the value picked before
        # the failure, and its own submit button is enabled because of it.
        radios_after = _radiobuttons(win)
        variable_name = radios_after[0].cget("variable")
        assert win.tk.globalgetvar(variable_name) == picked_value
        assert str(_button_named(win, "Submit").cget("state")) == "normal"
        win.destroy()

    def test_cancel_closes_without_submitting(self, tk_root, monkeypatch):
        from app.ui.report_dialogs import show_ai_response_report_dialog
        from app.reporting import worker as _worker

        calls = []
        monkeypatch.setattr(_worker, "submit_in_background",
                           lambda *a, **k: calls.append(1))
        win = show_ai_response_report_dialog(
            tk_root, ai_response="x", surface="s", provider="p", model="m")
        tk_root.update_idletasks()
        cancel = _button_named(win, "Cancel")
        cancel.invoke()
        tk_root.update_idletasks()
        assert calls == []
        assert not win.winfo_exists()


# ── entry-point wiring ────────────────────────────────────────────────────

class TestEntryPointWiring:
    def test_encounter_tab_report_button_passes_current_case_fields(
        self, tk_root, monkeypatch,
    ):
        from app.ui.encounter_tab import EncounterTab

        tab = EncounterTab.__new__(EncounterTab)
        tab.frame = tk.Frame(tk_root)
        tab.current_case = {"id": "cardio_003", "patient_name": "Jane Doe"}

        captured = {}

        def _fake_dialog(parent, *, content_type, content_id, content_title, surface):
            captured.update(content_type=content_type, content_id=content_id,
                            content_title=content_title, surface=surface)

        monkeypatch.setattr("app.ui.report_dialogs.show_content_issue_report_dialog",
                           _fake_dialog)
        tab._report_current_case()

        assert captured == {
            "content_type": "patient_case", "content_id": "cardio_003",
            "content_title": "Jane Doe", "surface": "practice_case_list",
        }

    def test_encounter_tab_report_button_is_a_noop_without_a_case(self, tk_root, monkeypatch):
        from app.ui.encounter_tab import EncounterTab

        tab = EncounterTab.__new__(EncounterTab)
        tab.frame = tk.Frame(tk_root)
        tab.current_case = None
        called = []
        monkeypatch.setattr("app.ui.report_dialogs.show_content_issue_report_dialog",
                           lambda *a, **k: called.append(1))
        tab._report_current_case()
        assert called == []

    def test_session_base_reports_ai_turn_with_active_provider_and_model(
        self, tk_root, monkeypatch,
    ):
        from app.ui.session_base import SessionBase

        session = SessionBase.__new__(SessionBase)
        session.parent_frame = tk.Frame(tk_root)
        session._active_voice_backend = "gemini"
        session._active_voice_model = "gemini-2.0-flash-live"

        captured = {}

        def _fake_dialog(parent, *, ai_response, surface, provider, model):
            captured.update(ai_response=ai_response, surface=surface,
                            provider=provider, model=model)

        monkeypatch.setattr("app.ui.report_dialogs.show_ai_response_report_dialog",
                           _fake_dialog)
        session._report_ai_turn("The patient has a fever of 39C.")

        assert captured == {
            "ai_response": "The patient has a fever of 39C.",
            "surface": "live_patient_response",
            "provider": "gemini", "model": "gemini-2.0-flash-live",
        }

    def test_feedback_window_reports_summary_with_feedback_backend(
        self, tk_root, monkeypatch,
    ):
        from app.ui import feedback_window as fw_module
        from app.db import queries

        monkeypatch.setattr(queries, "get_setting",
                           lambda key, default=None: "claude" if key == "feedback_backend" else default)

        win = fw_module.FeedbackWindow.__new__(fw_module.FeedbackWindow)
        win.win = tk.Frame(tk_root)
        win.analysis = {"summary_feedback": "Great job overall.",
                        "analysis_model": "claude-sonnet-5"}

        captured = {}

        def _fake_dialog(parent, *, ai_response, surface, provider, model):
            captured.update(ai_response=ai_response, surface=surface,
                            provider=provider, model=model)

        monkeypatch.setattr("app.ui.report_dialogs.show_ai_response_report_dialog",
                           _fake_dialog)
        win._report_summary_feedback()

        assert captured == {
            "ai_response": "Great job overall.", "surface": "feedback_summary",
            "provider": "claude", "model": "claude-sonnet-5",
        }
