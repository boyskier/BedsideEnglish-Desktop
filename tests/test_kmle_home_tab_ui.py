"""스테이션 home: the picker, the numbers, and the ways in (Android `KmleCpxHomeScreen`)."""
from __future__ import annotations

from app.analysis import kmle_cpx, kmle_session
from app.ui import kmle_common as kc
from tests.kmle_ui_support import STATION, cpx, home, pump, run_station  # noqa: F401


def _rows(tree, prefix):
    found = []
    for group in tree.get_children(""):
        found.extend(iid for iid in tree.get_children(group) if iid.startswith(prefix))
    return found


def test_picker_lists_every_station_by_category(cpx, home):
    assert home.page == "home" and kc.packed(home._pages["home"])
    stations = _rows(home.tree, "p:")
    assert len(stations) == len(kmle_cpx.load_presentations()) == 72
    assert f"p:{STATION}" in stations
    groups = {home.tree.item(g, "text") for g in home.tree.get_children("")}
    assert groups == {p.category for p in home.presentations}
    # The pool sizes arrive from a worker and replace the hand-picked counts.
    assert pump(cpx.root, lambda: bool(home.pool_sizes))
    shown = home.tree.set(f"p:{STATION}", "extra")
    assert shown == f"{home.pool_sizes[STATION]}개"
    assert home.pool_sizes[STATION] > len(next(p for p in home.presentations if p.id == STATION).case_ids)


def test_search_narrows_the_station_list(cpx, home):
    home._query_var.set("소변")
    stations = _rows(home.tree, "p:")
    assert f"p:{STATION}" in stations and len(stations) < 72
    home._query_var.set("zzzz")
    assert _rows(home.tree, "p:") == []
    assert "표시할 증상이 없습니다" in home._count_label["text"]


def test_all_cases_browser_lists_the_library_without_diagnoses(cpx, home):
    home.set_browse_all(True)
    assert pump(cpx.root, lambda: home.case_rows is not None)
    cases = _rows(home.tree, "c:")
    assert len(cases) == len(home.case_rows) > 1000
    assert f"{len(cases)}개 케이스 · 진단은 채점 후에 공개됩니다" == home._count_label["text"]
    first = home.case_rows[0]
    assert home.tree.item(f"c:{first.case_id}", "text") == (
        f"{kmle_cpx.patient_label(first.age, first.gender)} · {first.door_complaint}"
    )
    home._query_var.set("순환기")
    filtered = _rows(home.tree, "c:")
    assert 0 < len(filtered) < len(cases)

    # Picking a case composes it at the station the index files it under.
    home._query_var.set("")
    home.tree.selection_set(f"c:{first.case_id}")
    home.open_selected()
    assert pump(cpx.root, lambda: home.sheet_dialog is not None)
    assert home.sheet_dialog.launch.case_id == first.case_id
    assert home.sheet_dialog._on_another is None  # "다른 환자" is for a station pick only
    home.sheet_dialog.close()


def test_numbers_follow_the_graded_stations(cpx, home):
    assert home.stat_values["연습한 스테이션"] == "0회"
    assert home.stat_values["최근 10회 평균"] == "—"
    assert home.stat_values["국시 임상표현"] == "0 / 48"
    assert "48개 남음" in home.untried_button["text"]

    run_station(cpx, home)
    home.show("home")
    score = home.result_view.result.scorecard.overall
    assert home.stat_values["연습한 스테이션"] == "1회"
    assert home.stat_values["최근 10회 평균"] == f"{score}점"
    assert home.stat_values["국시 임상표현"] == "1 / 48"
    assert "47개 남음" in home.untried_button["text"]
    assert home.tree.set(f"p:{STATION}", "score") == f"{score}점"


def test_untried_button_opens_a_station_the_learner_has_not_met(cpx, home):
    run_station(cpx, home)
    home.show("home")
    home.open_untried()
    assert pump(cpx.root, lambda: home.sheet_dialog is not None)
    session = kmle_cpx.session_case(home.sheet_dialog.launch.case_json)
    assert session.presentation.kmle_item.strip()
    assert session.presentation.id != STATION
    home.sheet_dialog.close()


def test_free_start_card_shows_only_without_a_gemini_key(cpx, home, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    home.refresh()
    assert home.free_start_shown is True
    monkeypatch.setenv("GEMINI_API_KEY", "AIza" + "x" * 35)
    home.refresh()
    assert home.free_start_shown is False


def test_pages_swap_in_place(cpx, home):
    for name in ("study", "osce", "home"):
        home.show(name)
        assert home.page == name
        assert [key for key, frame in home._pages.items() if kc.packed(frame)] == [name]
    # The problem sheet hands a launch to peer mode marked as a peer session.
    launch = kmle_session.prepare_session(STATION)
    home.open_peer(launch)
    assert home.page == "peer"
    from app.analysis import kmle_peer

    assert kmle_peer.is_peer(home.peer_view.launch.case_json)
    assert not kmle_peer.is_peer(launch.case_json)
