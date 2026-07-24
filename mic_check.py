"""
Standalone microphone diagnostic. Run it, then TALK for the whole 8 seconds:

    .venv\\Scripts\\python.exe mic_check.py

It opens the system-default microphone and prints a live level bar every
0.2 s. If the bar moves when you speak, the mic works and the problem is a
setting; if it never moves, your voice is not reaching this microphone.
"""
import array
import time

import sounddevice as sd

DURATION = 8.0
BARS = " .:-=+*#%@"

level = 0.0


def callback(indata, frames, time_info, status):
    global level
    a = array.array("h")
    a.frombytes(bytes(indata))
    if a:
        level = (sum(s * s for s in a) / len(a)) ** 0.5


def bar(rms: float) -> str:
    # 0..~3000 RMS mapped onto the BARS ramp, repeated for a wide meter.
    steps = min(len(BARS) - 1, int(rms / 60))
    return BARS[steps] * 40


def main() -> None:
    dev = sd.query_devices(kind="input")
    print(f"Default input device: [{dev['index']}] {dev['name']}")
    print("TALK NOW for 8 seconds — watch the bar:\n")
    with sd.RawInputStream(samplerate=16000, channels=1, dtype="int16",
                           callback=callback):
        t0 = time.time()
        peak = 0.0
        while time.time() - t0 < DURATION:
            time.sleep(0.2)
            peak = max(peak, level)
            print(f"\r[{bar(level)}] {int(level):5d}", end="", flush=True)
    print(f"\n\nPeak level while you spoke: {int(peak)}")
    if peak < 200:
        print("RESULT: Your voice did NOT reach this microphone.")
        print("  -> In Windows: Settings > System > Sound > Input, pick the")
        print("     right device and speak — does the Windows bar move there?")
    else:
        print("RESULT: The microphone WORKS. The app problem is a setting,")
        print("  not the hardware. Re-run the app's Test Mic and speak.")


if __name__ == "__main__":
    main()
