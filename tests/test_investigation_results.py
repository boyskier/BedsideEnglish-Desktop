import json

from app.analysis import investigation_results as ir
from app.ui.session_base import SessionBase


CASE = {
    "available_results": [
        {"id": "na", "test": "Serum sodium", "value": "128", "unit": "mEq/L", "flag": "low"},
        {"test": "", "value": "invent me"},
    ],
    "investigation_events": [{
        "id": "troponin_initial",
        "title": "Initial troponin",
        "order_terms": ["troponin", "cardiac biomarkers"],
        "availability_message": "Contains a diagnosis that must stay hidden.",
        "results": [{"test": "High-sensitivity troponin T", "value": "0.45", "unit": "ng/mL", "flag": "high"}],
    }],
}


def test_parses_only_authored_complete_rows_from_dict_and_json():
    available = ir.parse_available_results(CASE)
    events = ir.parse_events(json.dumps(CASE))
    assert len(available) == 1
    assert ir.value_with_unit(available[0]) == "128 mEq/L"
    assert events[0].order_terms == ("troponin", "cardiac biomarkers")


def test_detects_explicit_order_but_not_history_or_bare_mentions():
    event = ir.parse_events(CASE)[0]
    orders = [
        "Let's order an ECG and troponin.",
        "We should obtain cardiac biomarkers now.",
        "Could we please get a troponin?",
        "Order the initial troponin.",
        "Troponin STAT, please.",
    ]
    non_orders = [
        "Have you had a troponin checked before?",
        "Did you get a troponin last time?",
        "Do you know what troponin is?",
        "I want to explain why troponin can help us here.",
        "Your previous troponin was normal.",
        "Troponin can help us here.",
        "Should I explain the troponin result?",
    ]
    assert all(ir.detect_orders(text, [event]) == [event] for text in orders)
    assert all(ir.detect_orders(text, [event]) == [] for text in non_orders)
    assert ir.detect_orders(orders[0], [event], {event.id}) == []


def _session():
    session = SessionBase.__new__(SessionBase)
    session._running = True
    session._available_results = ir.parse_available_results(CASE)
    session._authored_investigation_events = ir.parse_events(CASE)
    session._pending_investigation_events = []
    session._revealed_investigation_events = []
    session._investigation_window = None
    session.events = []
    session._record_learning_event = lambda event_type, **details: session.events.append(
        {"event_type": event_type, **details}
    ) or True
    return session


def test_voice_and_ui_orders_share_state_transition_and_source_recording():
    voice = _session()
    voice._detect_investigation_orders("I will order a troponin now.")
    voice._detect_investigation_orders("I will order a troponin now.")
    assert [event.id for event in voice._pending_investigation_events] == ["troponin_initial"]
    assert voice.events == [{
        "event_type": "investigation_result_available",
        "event_id": "troponin_initial",
        "title": "Initial troponin",
        "source": "voice",
    }]

    ui = _session()
    ui._order_investigation("troponin_initial")
    assert ui.events[0]["source"] == "ui"
    ui._reveal_investigation_result("troponin_initial")
    assert ui._pending_investigation_events == []
    assert [event.id for event in ui._revealed_investigation_events] == ["troponin_initial"]
    assert ui.events[-1]["event_type"] == "investigation_result_viewed"

