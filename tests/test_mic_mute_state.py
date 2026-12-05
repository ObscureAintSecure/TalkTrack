"""Tests for Windows mic mute state detection."""

import unittest
from unittest.mock import MagicMock, patch, PropertyMock


class TestNameMatch(unittest.TestCase):
    """Test name matching between sounddevice (truncated) and Windows endpoint names."""

    def test_exact_match(self):
        from app.utils.mic_mute_state import _names_match
        self.assertTrue(_names_match("Microphone (Realtek)", "Microphone (Realtek)"))

    def test_truncated_match(self):
        from app.utils.mic_mute_state import _names_match
        full = "Microphone (Realtek High Definition Audio)"
        truncated = "Microphone (Realtek High Defini"
        self.assertTrue(_names_match(full, truncated))

    def test_no_match(self):
        from app.utils.mic_mute_state import _names_match
        self.assertFalse(_names_match("Speakers (Realtek)", "Microphone (Realtek)"))

    def test_case_insensitive(self):
        from app.utils.mic_mute_state import _names_match
        self.assertTrue(_names_match("MICROPHONE (Realtek)", "microphone (realtek)"))

    def test_empty_names(self):
        from app.utils.mic_mute_state import _names_match
        self.assertFalse(_names_match("", ""))
        self.assertFalse(_names_match("Mic", ""))


class TestGetCaptureMuteStates(unittest.TestCase):
    """Test get_capture_mute_states error handling."""

    @patch("app.utils.mic_mute_state.AudioUtilities")
    def test_com_error_returns_empty(self, mock_au):
        from app.utils.mic_mute_state import get_capture_mute_states
        mock_au.GetDeviceEnumerator.side_effect = OSError("COM fail")
        result = get_capture_mute_states()
        self.assertEqual(result, [])


class TestIsMicMuted(unittest.TestCase):
    """Test is_mic_muted matching and return values."""

    @patch("app.utils.mic_mute_state.get_capture_mute_states")
    def test_match_found_muted(self, mock_states):
        from app.utils.mic_mute_state import is_mic_muted
        mock_states.return_value = [
            ("Speakers (Realtek)", False),
            ("Microphone (Realtek High Definition Audio)", True),
        ]
        self.assertTrue(is_mic_muted("Microphone (Realtek High Defini"))

    @patch("app.utils.mic_mute_state.get_capture_mute_states")
    def test_match_found_unmuted(self, mock_states):
        from app.utils.mic_mute_state import is_mic_muted
        mock_states.return_value = [("Microphone (USB)", False)]
        self.assertFalse(is_mic_muted("Microphone (USB)"))

    @patch("app.utils.mic_mute_state.get_capture_mute_states")
    def test_no_match_returns_none(self, mock_states):
        from app.utils.mic_mute_state import is_mic_muted
        mock_states.return_value = [("Other Mic", False)]
        self.assertIsNone(is_mic_muted("Microphone (Realtek)"))


class TestEffectiveMute(unittest.TestCase):
    """Test effective_mute logic: manual OR (follow AND windows)."""

    def test_manual_always_wins(self):
        from app.utils.mic_mute_state import effective_mute
        self.assertTrue(effective_mute(manual=True, follow=True, windows=False))
        self.assertTrue(effective_mute(manual=True, follow=True, windows=True))
        self.assertTrue(effective_mute(manual=True, follow=False, windows=False))

    def test_follow_off_ignores_windows(self):
        from app.utils.mic_mute_state import effective_mute
        self.assertFalse(effective_mute(manual=False, follow=False, windows=True))

    def test_follow_on_reads_windows(self):
        from app.utils.mic_mute_state import effective_mute
        self.assertTrue(effective_mute(manual=False, follow=True, windows=True))
        self.assertFalse(effective_mute(manual=False, follow=True, windows=False))

    def test_all_off(self):
        from app.utils.mic_mute_state import effective_mute
        self.assertFalse(effective_mute(manual=False, follow=False, windows=False))
