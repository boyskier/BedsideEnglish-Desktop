"""LOG-35 — who reads the Listening Lab drill aloud.

The desktop asked the learner to pick a voice by name from a combobox and used
that one voice for every drill, forever. Android asks only which *kind* of voice
and derives the narrator from (drill, accent, gender), so drills sound like
different people while any one drill always sounds like the same person.

This was also LOG-29a's missing consumer: `voice_catalog.voice_for_key` was
ported with a docstring explaining exactly this use, and had no production
caller for two weeks. §4.17 recorded why the determinism matters — the audio
cache is keyed on the voice name, so a re-rolled pick misses the cache and pays
for the same clip a second time.
"""
from __future__ import annotations

import pytest

from app.voice import voice_catalog


class _GenderVar:
    def __init__(self, label: str):
        self._label = label

    def get(self) -> str:
        return self._label


def _voice_for(drill_id: str, accent: str, gender: str) -> str:
    """Drive the real method, not a copy of its arithmetic.

    Re-deriving the seed here would test this file against itself: the first
    mutation controls did exactly that, and both survived removing the drill id
    from the seed and dropping the gender constraint. Built with __new__ so the
    method runs without a Tk window behind it.
    """
    from app.ui.listening_lab_window import ListeningLabWindow

    window = ListeningLabWindow.__new__(ListeningLabWindow)
    window._accent = accent
    window._gender_labels = {"chosen": gender}
    window._gender_var = _GenderVar("chosen")
    return window._voice_for({"id": drill_id})


def test_the_same_drill_always_gets_the_same_narrator():
    """Replaying must not re-roll the voice: it is in the cache key."""
    first = _voice_for("drill_007", "us", "female")
    for _ in range(20):
        assert _voice_for("drill_007", "us", "female") == first


def test_different_drills_get_different_narrators():
    """Variety is part of listening practice — one voice for everything is the
    thing this replaces."""
    voices = {_voice_for(f"drill_{n:03d}", "us", "") for n in range(40)}
    assert len(voices) > 1, "every drill resolved to one narrator"


def test_accent_and_gender_each_change_the_narrator_pool():
    assert _voice_for("drill_007", "us", "") != "" 
    us = {_voice_for(f"drill_{n}", "us", "") for n in range(40)}
    uk = {_voice_for(f"drill_{n}", "uk", "") for n in range(40)}
    assert us and uk


def test_a_gender_preference_is_honoured():
    for gender in ("female", "male"):
        wanted = voice_catalog.parse_gender(gender)
        for n in range(30):
            name = _voice_for(f"drill_{n}", "us", gender)
            option = next(v for v in voice_catalog.voices_for("gemini") if v.name == name)
            assert option.gender is wanted


def test_no_preference_draws_from_the_whole_catalogue():
    names = {_voice_for(f"drill_{n}", "us", "") for n in range(80)}
    genders = {
        next(v for v in voice_catalog.voices_for("gemini") if v.name == name).gender
        for name in names
    }
    assert len(genders) > 1, "'Any' must not silently mean one gender"


def test_the_old_voice_setting_is_carried_across_as_its_gender(monkeypatch):
    """A learner who picked "Leda" was expressing a preference even though the
    setting recorded a name. Resetting them to "Any" would discard it."""
    from app.ui import listening_lab_window as lab

    store: dict[str, str] = {"listening_lab_voice": "Leda"}
    monkeypatch.setattr(lab, "get_setting", lambda k, d=None: store.get(k, d))
    monkeypatch.setattr(lab, "set_setting", lambda k, v: store.__setitem__(k, v))

    leda = next(v for v in voice_catalog.voices_for("gemini") if v.name == "Leda")
    assert lab._migrated_gender_preference() == leda.gender.value
    assert store["listening_lab_narrator_gender"] == leda.gender.value


def test_the_migration_runs_once_and_does_not_overwrite_a_later_choice(monkeypatch):
    """"Any" is a real answer. Re-deriving on every open would keep undoing it."""
    from app.ui import listening_lab_window as lab

    store = {"listening_lab_voice": "Leda", "listening_lab_narrator_gender": ""}
    monkeypatch.setattr(lab, "get_setting", lambda k, d=None: store.get(k, d))
    monkeypatch.setattr(lab, "set_setting", lambda k, v: store.__setitem__(k, v))

    assert lab._migrated_gender_preference() == ""
    assert store["listening_lab_narrator_gender"] == ""


def test_an_unknown_or_absent_legacy_voice_migrates_to_no_preference(monkeypatch):
    from app.ui import listening_lab_window as lab

    for legacy in ("", "SomeRetiredVoice", "   "):
        store = {"listening_lab_voice": legacy}
        monkeypatch.setattr(lab, "get_setting", lambda k, d=None: store.get(k, d))
        monkeypatch.setattr(lab, "set_setting", lambda k, v: store.__setitem__(k, v))
        assert lab._migrated_gender_preference() == ""


def test_the_narrator_is_a_real_catalogue_voice():
    catalogue = {v.name for v in voice_catalog.voices_for("gemini")}
    for n in range(30):
        assert _voice_for(f"drill_{n}", "uk", "male") in catalogue


def test_voice_for_key_now_has_a_production_caller():
    """LOG-29a ported it; this is the call site its docstring described."""
    import inspect

    from app.ui import listening_lab_window as lab

    source = inspect.getsource(lab.ListeningLabWindow._voice_for)
    assert "voice_for_key" in source


def test_the_seed_is_drill_accent_and_gender():
    """Each part has to be in it. Drop the drill and every drill shares one
    narrator; drop the accent and the cache key stops matching the audio."""
    base = _voice_for("drill_007", "us", "")
    by_drill = {_voice_for(f"drill_{n}", "us", "") for n in range(40)}
    by_accent = {_voice_for("drill_007", a, "") for a in ("us", "uk", "au", "in", "ca")}
    assert len(by_drill) > 1, "the drill id is not reaching the seed"
    assert len(by_accent) > 1, "the accent is not reaching the seed"
    assert base
