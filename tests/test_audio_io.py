"""Tests for app/voice/audio_io.py — buffer logic and stream lifecycle.

These avoid real audio hardware: AudioPlayer's buffering is pure Python, and
the capture/availability paths are checked without opening PortAudio streams.
"""
import unittest


class TestSounddeviceAvailable(unittest.TestCase):
    def test_returns_bool(self):
        from app.voice.audio_io import sounddevice_available
        self.assertIsInstance(sounddevice_available(), bool)


class TestAudioPlayerBuffer(unittest.TestCase):
    def _player(self):
        from app.voice.audio_io import AudioPlayer
        return AudioPlayer(24000)

    def test_play_appends_bytes(self):
        p = self._player()
        p.play(b"\x01\x02\x03\x04")
        self.assertEqual(p.buffered_bytes, 4)

    def test_play_accumulates(self):
        p = self._player()
        p.play(b"\x00\x00")
        p.play(b"\x00\x00\x00\x00")
        self.assertEqual(p.buffered_bytes, 6)

    def test_play_ignores_empty(self):
        p = self._player()
        p.play(b"")
        p.play(None)  # type: ignore[arg-type]
        self.assertEqual(p.buffered_bytes, 0)

    def test_clear_empties_buffer(self):
        p = self._player()
        p.play(b"\x01" * 10)
        p.clear()
        self.assertEqual(p.buffered_bytes, 0)

    def test_stop_without_start_is_safe(self):
        p = self._player()
        p.play(b"\x01" * 4)
        p.stop()  # no stream was started; must not raise
        self.assertEqual(p.buffered_bytes, 0)


class TestAudioCaptureConfig(unittest.TestCase):
    def test_default_blocksize_is_100ms(self):
        from app.voice.audio_io import AudioCapture
        cap = AudioCapture(lambda b: None, 16000)
        self.assertEqual(cap._blocksize, 1600)

    def test_explicit_blocksize_respected(self):
        from app.voice.audio_io import AudioCapture
        cap = AudioCapture(lambda b: None, 24000, blocksize=512)
        self.assertEqual(cap._blocksize, 512)

    def test_stop_without_start_is_safe(self):
        from app.voice.audio_io import AudioCapture
        cap = AudioCapture(lambda b: None, 16000)
        cap.stop()  # nothing started; must not raise


class TestDownmixToMono(unittest.TestCase):
    def test_mono_passthrough(self):
        from app.voice.audio_io import _downmix_to_mono
        data = b"\x01\x02\x03\x04"
        self.assertEqual(_downmix_to_mono(data, 1), data)

    def test_stereo_averaged_to_mono(self):
        import array
        from app.voice.audio_io import _downmix_to_mono
        # Two stereo frames: (100,200) and (-50,50) -> means 150, 0
        src = array.array("h", [100, 200, -50, 50]).tobytes()
        out = array.array("h")
        out.frombytes(_downmix_to_mono(src, 2))
        self.assertEqual(list(out), [150, 0])

    def test_empty_is_safe(self):
        from app.voice.audio_io import _downmix_to_mono
        self.assertEqual(_downmix_to_mono(b"", 2), b"")


class TestAudioCaptureDeviceFallback(unittest.TestCase):
    def test_failed_device_falls_back_to_default(self):
        from app.voice.audio_io import AudioCapture
        from unittest.mock import patch, MagicMock

        cap = AudioCapture(lambda b: None, 16000, device=7)

        calls = []

        def fake_stream(*args, **kwargs):
            calls.append(kwargs.get("device"))
            if kwargs.get("device") == 7:
                raise RuntimeError("device gone")
            return MagicMock()

        with patch("sounddevice.RawInputStream", side_effect=fake_stream):
            cap._open_stream()

        # First attempt on the chosen device (7) fails, then retries on default.
        self.assertEqual(calls, [7, None])
        self.assertIsNone(cap._device)

    def test_default_device_failure_propagates(self):
        from app.voice.audio_io import AudioCapture
        from unittest.mock import patch

        cap = AudioCapture(lambda b: None, 16000, device=None)
        with patch("sounddevice.RawInputStream", side_effect=RuntimeError("no audio")):
            with self.assertRaises(RuntimeError):
                cap._open_stream()


class TestVoiceClientSampleRates(unittest.TestCase):
    def test_gemini_rates(self):
        from app.voice.gemini_client import GeminiLiveClient
        self.assertEqual(GeminiLiveClient.INPUT_SAMPLE_RATE, 16000)
        self.assertEqual(GeminiLiveClient.OUTPUT_SAMPLE_RATE, 24000)

    def test_openai_rates(self):
        from app.voice.openai_client import OpenAIRealtimeClient
        self.assertEqual(OpenAIRealtimeClient.INPUT_SAMPLE_RATE, 24000)
        self.assertEqual(OpenAIRealtimeClient.OUTPUT_SAMPLE_RATE, 24000)


class TestAudioCallbacksAndThreadSafety(unittest.TestCase):
    def test_audio_capture_callback_handles_status(self):
        from app.voice.audio_io import AudioCapture
        from unittest.mock import patch, MagicMock

        chunks = []
        cap = AudioCapture(lambda b: chunks.append(b), 16000)
        
        with patch("sounddevice.RawInputStream") as mock_stream:
            cap._open_stream()
            callback = mock_stream.call_args.kwargs["callback"]
            
            indata = b"\x01\x02" * 10
            # PortAudio callback: (indata, frames, time_info, status)
            callback(indata, 10, None, MagicMock(input_overflow=True))
            
            self.assertEqual(len(chunks), 1)
            self.assertEqual(chunks[0], indata)

    def test_audio_player_callback_underflow_padding(self):
        from app.voice.audio_io import AudioPlayer
        from unittest.mock import patch

        player = AudioPlayer(16000)
        player.play(b"\x01\x02\x03\x04") # 4 bytes = 2 frames
        
        with patch("sounddevice.RawOutputStream") as mock_stream:
            player._open_stream()
            callback = mock_stream.call_args.kwargs["callback"]
            
            # Request 4 frames (8 bytes). We only have 4 bytes.
            outdata = bytearray(8)
            callback(outdata, 4, None, None)
            
            self.assertEqual(bytes(outdata), b"\x01\x02\x03\x04\x00\x00\x00\x00")
            self.assertEqual(player.buffered_bytes, 0)

    def test_audio_player_play_thread_safety(self):
        from app.voice.audio_io import AudioPlayer
        import threading

        player = AudioPlayer(16000)
        
        def worker():
            for _ in range(100):
                player.play(b"\x01\x02")
                
        threads = [threading.Thread(target=worker) for _ in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
            
        self.assertEqual(player.buffered_bytes, 2000)


if __name__ == "__main__":
    unittest.main()
