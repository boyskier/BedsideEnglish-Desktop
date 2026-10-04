import sys
from unittest.mock import MagicMock

# Mock sounddevice globally for all tests to prevent loading the real PortAudio binary
# and probing hardware devices. PortAudio probing can trigger asynchronous background
# crashes (access violations / illegal instructions) in buggy virtual audio drivers or
# inactive Bluetooth audio profiles on Windows.
mock_sd = MagicMock()
mock_sd.query_devices.return_value = []
mock_sd.query_hostapis.return_value = []
sys.modules['sounddevice'] = mock_sd

# Same policy as the running app (app/ui/tk_gc.py): a cyclic GC pass that starts
# on a worker thread and frees a Tk object aborts the whole interpreter
# ("Fatal Python error: Aborted"). Collect only on the main thread, between tests.
import gc

import pytest

gc.disable()


_tests_since_full_gc = 0


@pytest.fixture(autouse=True)
def _collect_garbage_on_main_thread():
    global _tests_since_full_gc
    yield
    _tests_since_full_gc += 1
    if _tests_since_full_gc >= 50:
        _tests_since_full_gc = 0
        gc.collect()
    else:
        gc.collect(1)
