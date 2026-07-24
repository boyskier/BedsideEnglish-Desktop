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
