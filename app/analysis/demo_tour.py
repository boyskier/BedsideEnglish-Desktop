"""State and helpers for the keyless-demo guided tour (3 scripted patients).

Companion to ``app.voice.mock_client.DEMO_CASES`` — this module owns *progress
through* the tour (which cases have been played) rather than the scripted
dialogue itself. See ONBOARDING_POST_DEMO_FLOW.md §3.2/§3.3.
"""
from __future__ import annotations

import json
from typing import Optional

from app.db import queries

_SETTING_COMPLETED = "demo_cases_completed"
_SETTING_DECISION_LAST_SHOWN = "demo_decision_last_shown"
_SETTING_DECISION_LAST_CHOICE = "demo_decision_last_choice"

# Each scripted demo patient (``app.voice.mock_client.DEMO_CASES`` id) is
# paired with a real clinical case so the encounter tab's ``current_case``
# (system prompt, eval template, checklist, and the patient-identity strip
# rendered by ``encounter_tab._update_case_info``) matches the scripted
# dialogue instead of silently staying on whatever case — possibly the
# warm-up itself — was last selected. Every entry's patient fields (name,
# age, gender, presentation) must match the script exactly — this defines
# the patient, it does not merely approximate one (R2-2): a screen that
# introduces "Mrs. Chen" while the dialogue greets "Mr. Roberts" breaks the
# illusion the whole demo depends on. ``chest_pain`` reuses the pre-existing
# ``cardio_001`` (already an exact match); ``dyspnea``/``abdominal_pain``
# use dedicated case files authored to match their scripts.
DEMO_CASE_PATIENT_FILE: dict[str, tuple[str, str]] = {
    "chest_pain": ("cardio", "cardio_001"),
    "dyspnea": ("pulm", "pulm_demo_chen"),
    "abdominal_pain": ("gi", "gi_demo_patel"),
}


def demo_case_id_for_real_case_id(real_case_id: str) -> Optional[str]:
    """Which demo case (if any) a real case id belongs to.

    Reverse lookup of :data:`DEMO_CASE_PATIENT_FILE`, ported from Android
    ``DemoTour.demoCaseIdForRealCaseId`` (ledger LOG-29f). The mock client needs
    it to answer "which scripted patient speaks for this case?" from the same
    input Kotlin gets — the real case id the session is actually running.
    """
    for demo_id, (_folder, case_id) in DEMO_CASE_PATIENT_FILE.items():
        if case_id == real_case_id:
            return demo_id
    return None


def _demo_case_ids() -> list[str]:
    from app.voice.mock_client import DEMO_CASES
    return [c["id"] for c in DEMO_CASES]


def get_completed_demo_cases() -> list[str]:
    raw = queries.get_setting(_SETTING_COMPLETED, "")
    if not raw:
        return []
    try:
        data = json.loads(raw)
        return [str(cid) for cid in data] if isinstance(data, list) else []
    except (ValueError, TypeError):
        return []


def mark_demo_case_completed(case_id: Optional[str]) -> None:
    if not case_id:
        return
    completed = get_completed_demo_cases()
    if case_id in completed:
        return
    completed.append(case_id)
    queries.set_setting(_SETTING_COMPLETED, json.dumps(completed))

    try:
        from app import telemetry
        telemetry.track("demo_tour_step", step=len(completed), case_id=case_id)
        if is_tour_complete(completed):
            telemetry.track("demo_tour_complete")
    except Exception:
        pass


def tour_progress(completed: Optional[list[str]] = None) -> tuple[int, int]:
    """Return (completed_count, total) — clamped so a stale extra id can't
    make progress look >100%."""
    all_ids = _demo_case_ids()
    completed = completed if completed is not None else get_completed_demo_cases()
    done = len([cid for cid in completed if cid in all_ids])
    return done, len(all_ids)


def is_tour_complete(completed: Optional[list[str]] = None) -> bool:
    done, total = tour_progress(completed)
    return total > 0 and done >= total


def get_first_unseen_demo_case_id(completed: Optional[list[str]] = None) -> str:
    """First scripted patient not yet played, or the last one if all are
    (re-plays default to the final case rather than looping to the first)."""
    all_ids = _demo_case_ids()
    completed = completed if completed is not None else get_completed_demo_cases()
    for cid in all_ids:
        if cid not in completed:
            return cid
    return all_ids[-1] if all_ids else "chest_pain"


def select_real_case_for_demo(tab, demo_case_id: str) -> None:
    """Point ``tab.current_case`` (an EncounterTab) at the real clinical case
    paired with ``demo_case_id``, best-effort. Keeps the system prompt built
    for a scripted demo patient from accidentally re-triggering warm-up
    detection (which happens when ``current_case`` is still the warm-up)."""
    pair = DEMO_CASE_PATIENT_FILE.get(demo_case_id)
    if not pair or not hasattr(tab, "select_case"):
        return
    try:
        tab.select_case(*pair)
    except Exception:
        pass


def mark_decision_shown(choice: Optional[str] = None) -> None:
    import datetime
    queries.set_setting(_SETTING_DECISION_LAST_SHOWN, datetime.date.today().isoformat())
    if choice:
        queries.set_setting(_SETTING_DECISION_LAST_CHOICE, choice)


def should_auto_show_decision() -> bool:
    """Frequency guard for the automatic post-3rd-case decision screen: never
    twice in a row if the user picked "decide later" earlier today."""
    import datetime
    last_shown = queries.get_setting(_SETTING_DECISION_LAST_SHOWN, "")
    last_choice = queries.get_setting(_SETTING_DECISION_LAST_CHOICE, "")
    if last_shown == datetime.date.today().isoformat() and last_choice == "C":
        return False
    return True


def tour_recap_stats() -> dict:
    """Aggregate words/minutes across the demo tour's scored sessions, for
    the "Demo complete" recap. Best-effort; zeros are fine if unavailable."""
    real_case_ids = [cid for _, cid in DEMO_CASE_PATIENT_FILE.values()]
    try:
        return queries.get_demo_tour_stats(real_case_ids)
    except Exception:
        return {"sessions": 0, "words": 0, "minutes": 0}
