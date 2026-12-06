import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from hardware_mouse import HardwareMouse


class HardwareMouseTests(unittest.TestCase):
    def test_disabled_without_local_config(self):
        self.assertFalse(HardwareMouse(Path("missing-config.json")).enabled())

    def test_pixel_coordinates_are_clamped_and_scaled(self):
        mouse = HardwareMouse()
        mouse.connect = Mock()
        mouse.serial = Mock(is_open=True)
        mouse._command = Mock(return_value="OK")
        mouse.move(1919, 1079, 1920, 1080)
        mouse._command.assert_called_once_with("MOVE 32767 32767")

    def test_protocol_failure_does_not_count_as_click(self):
        mouse = HardwareMouse()
        mouse.connect = Mock()
        mouse.serial = Mock(is_open=True)
        mouse._command = Mock(return_value="NO")
        with self.assertRaisesRegex(RuntimeError, "按下未确认"):
            mouse.press("left")


if __name__ == "__main__":
    unittest.main()
