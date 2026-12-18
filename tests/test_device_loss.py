"""Tests for the "Audio Device Lost" warning (#108, #168).

System audio reconnects by itself (SwitchingLoopbackStream), so a stream that
is not open right now is only a loss once it has stayed down for a while.
"""
import unittest
from unittest.mock import MagicMock, patch

from app import main_window
from app.main_window import MainWindow
from app.recording.recorder import RecordingState


def _stub(active, disabled=False):
    stub = MagicMock()
    stub._device_loss_warned = False
    stub._system_down_since = None
    stub.recorder.state = RecordingState.RECORDING
    stream = stub.recorder._capture.system_stream
    stream.is_active = active
    stream.disabled = disabled
    stub._is_hidden_to_tray.return_value = True
    return stub


def _check(stub, now):
    with patch.object(main_window.time, "monotonic", return_value=now):
        MainWindow._check_device_loss(stub)


class TestDeviceLossWarning(unittest.TestCase):

    def test_stream_still_opening_at_record_start_is_not_a_loss(self):
        stub = _stub(active=False)
        _check(stub, 100.0)
        _check(stub, 100.1)
        self.assertFalse(stub._device_loss_warned)
        stub._flag_error_notification.assert_not_called()

    def test_warns_once_after_staying_down(self):
        stub = _stub(active=False)
        _check(stub, 100.0)
        _check(stub, 100.0 + main_window.DEVICE_LOSS_GRACE_SECONDS + 0.1)
        self.assertTrue(stub._device_loss_warned)
        _check(stub, 200.0)
        stub._flag_error_notification.assert_called_once_with()

    def test_reconnect_restarts_the_clock(self):
        stub = _stub(active=False)
        stream = stub.recorder._capture.system_stream
        _check(stub, 100.0)
        stream.is_active = True
        _check(stub, 103.0)
        stream.is_active = False
        _check(stub, 104.0)
        _check(stub, 106.0)  # 6 s after the first drop, 2 s after the second
        self.assertFalse(stub._device_loss_warned)

    def test_system_audio_disabled_on_purpose_never_warns(self):
        stub = _stub(active=False, disabled=True)
        _check(stub, 100.0)
        _check(stub, 500.0)
        self.assertFalse(stub._device_loss_warned)

    def test_not_recording_does_not_count_as_down(self):
        stub = _stub(active=False)
        stub.recorder.state = RecordingState.PAUSED
        _check(stub, 100.0)
        stub.recorder.state = RecordingState.RECORDING
        _check(stub, 500.0)
        self.assertFalse(stub._device_loss_warned)


class TestSwitchingStreamDisabledFlag(unittest.TestCase):

    def _stream(self, device_name):
        from app.recording.output_switching import SwitchingLoopbackStream
        return SwitchingLoopbackStream(
            device_name=device_name, sink=MagicMock(),
            factory=MagicMock(), resolver=lambda: "Speakers",
        )

    def test_disabled_source_sets_the_flag(self):
        stream = self._stream("__disabled__")
        stream._step()
        self.assertTrue(stream.disabled)

    def test_connected_source_clears_it(self):
        stream = self._stream("__disabled__")
        stream._step()
        stream.requested = None
        stream._step()
        self.assertFalse(stream.disabled)


if __name__ == "__main__":
    unittest.main()
