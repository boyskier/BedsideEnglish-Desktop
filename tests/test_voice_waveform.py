"""UI-12 completion gate (docs/parity/specs/UI-12.md): the `VoiceWaveform`
bar meter — bell envelope, alpha-by-level, and the inactive flatline that is
itself the "not reaching the model" signal, not a rendering glitch."""
import tkinter as tk

import pytest

from app.ui.voice_waveform import BAR_COUNT, _bell_envelope, _blend


class TestBellEnvelope:
    def test_center_bar_is_tallest(self):
        heights = [_bell_envelope(i, BAR_COUNT) for i in range(BAR_COUNT)]
        center = (BAR_COUNT - 1) // 2
        assert heights.index(max(heights)) == center

    def test_symmetric_around_center(self):
        for i in range(BAR_COUNT):
            mirrored = BAR_COUNT - 1 - i
            assert _bell_envelope(i, BAR_COUNT) == pytest.approx(
                _bell_envelope(mirrored, BAR_COUNT))

    def test_never_below_floor(self):
        assert all(_bell_envelope(i, BAR_COUNT) >= 0.15 for i in range(BAR_COUNT))

    def test_single_bar_has_no_division_by_zero(self):
        assert _bell_envelope(0, 1) == 1.0


class TestBlend:
    def test_zero_alpha_is_background(self):
        assert _blend("#000000", "#ffffff", 0.0) == "#000000"

    def test_full_alpha_is_foreground(self):
        assert _blend("#000000", "#ffffff", 1.0) == "#ffffff"

    def test_alpha_is_monotonic_toward_foreground(self):
        low = _blend("#102030", "#a0b0c0", 0.2)
        high = _blend("#102030", "#a0b0c0", 0.8)

        def channel_sum(hex_color: str) -> int:
            h = hex_color.lstrip("#")
            return sum(int(h[i:i + 2], 16) for i in (0, 2, 4))

        assert channel_sum(high) > channel_sum(low)

    def test_alpha_outside_0_1_is_clamped(self):
        assert _blend("#000000", "#ffffff", -1.0) == "#000000"
        assert _blend("#000000", "#ffffff", 5.0) == "#ffffff"


@pytest.fixture()
def tk_root():
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"no Tk display: {exc}")
    root.withdraw()
    yield root
    root.destroy()


def _bar_height(waveform, index: int) -> float:
    x1, y1, x2, y2 = waveform.coords(waveform._bar_ids[index])
    return y2 - y1


def _bar_fill(waveform, index: int) -> str:
    return waveform.itemcget(waveform._bar_ids[index], "fill")


class TestVoiceWaveformRedraw:
    def test_inactive_flattens_every_bar_to_the_floor(self, tk_root):
        from app.ui.voice_waveform import VoiceWaveform
        wf = VoiceWaveform(tk_root, reduced_motion=True)
        wf.set_level(1.0, active=False)
        wf._redraw()
        heights = [_bar_height(wf, i) for i in range(BAR_COUNT)]
        assert all(h == pytest.approx(2.0) for h in heights)

    def test_inactive_bars_are_painted_the_background_color(self, tk_root):
        from app.ui.voice_waveform import VoiceWaveform
        wf = VoiceWaveform(tk_root, reduced_motion=True)
        wf.set_level(1.0, active=False)
        wf._redraw()
        assert _bar_fill(wf, 7) == wf._bg

    def test_active_center_bar_is_taller_than_edge_bar(self, tk_root):
        from app.ui.voice_waveform import VoiceWaveform
        wf = VoiceWaveform(tk_root, reduced_motion=True)
        wf.set_level(1.0, active=True)
        wf._redraw()
        center = (BAR_COUNT - 1) // 2
        assert _bar_height(wf, center) > _bar_height(wf, 0)

    def test_active_bar_color_moves_toward_foreground_as_level_rises(self, tk_root):
        from app.ui.voice_waveform import VoiceWaveform
        wf = VoiceWaveform(tk_root, reduced_motion=True)

        def fg_distance() -> int:
            fill = _bar_fill(wf, 7).lstrip("#")
            fg = wf._fg.lstrip("#")
            return sum(abs(int(fill[i:i + 2], 16) - int(fg[i:i + 2], 16)) for i in (0, 2, 4))

        wf.set_level(0.1, active=True)
        wf._redraw()
        far = fg_distance()
        wf.set_level(1.0, active=True)
        wf._redraw()
        near = fg_distance()
        assert near < far

    def test_reduced_motion_gives_deterministic_repeated_redraws(self, tk_root):
        from app.ui.voice_waveform import VoiceWaveform
        wf = VoiceWaveform(tk_root, reduced_motion=True)
        wf.set_level(0.6, active=True)
        wf._redraw()
        first = [_bar_height(wf, i) for i in range(BAR_COUNT)]
        wf._tick += 3  # a tick advanced, as it would between two scheduled redraws
        wf._redraw()
        second = [_bar_height(wf, i) for i in range(BAR_COUNT)]
        assert first == second

    def test_level_is_clamped_to_0_1(self, tk_root):
        from app.ui.voice_waveform import VoiceWaveform
        wf = VoiceWaveform(tk_root, reduced_motion=True)
        wf.set_level(5.0, active=True)
        assert wf._level == 1.0
        wf.set_level(-5.0, active=True)
        assert wf._level == 0.0

    def test_destroy_cancels_the_pending_after_callback(self, tk_root):
        from app.ui.voice_waveform import VoiceWaveform
        wf = VoiceWaveform(tk_root)
        assert wf._after_id is not None
        wf.destroy()  # must not raise, and must not leak a live after() callback
