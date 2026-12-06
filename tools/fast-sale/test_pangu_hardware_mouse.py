import unittest
from unittest.mock import Mock, patch

import pangu_visual_hunt as visual


class PanguHardwareMouseTests(unittest.TestCase):
    def test_move_pointer_uses_board_absolute_coordinates(self):
        runner = object.__new__(visual.Runner)
        runner.screen = (1920, 1080)
        with patch.object(visual, 'hardware_mouse') as board:
            runner.move_pointer(640, 480)
            board.move.assert_called_once_with(640, 480, 1920, 1080)

    def test_move_pointer_rejects_non_primary_screen(self):
        runner = object.__new__(visual.Runner)
        runner.screen = (1920, 1080)
        with patch.object(visual, 'hardware_mouse') as board:
            with self.assertRaisesRegex(RuntimeError, '主屏幕'):
                runner.move_pointer(-1, 480)
            board.move.assert_not_called()

    def test_click_releases_board_when_wait_fails(self):
        runner = object.__new__(visual.Runner)
        runner.point = Mock(return_value=visual.w.POINT(100, 120))
        runner.pointer_at = Mock(return_value=True)
        runner.check = Mock()
        runner.delay = Mock(side_effect=RuntimeError('stop'))
        with patch.object(visual, 'hardware_mouse') as board:
            with self.assertRaisesRegex(RuntimeError, 'stop'):
                runner.click(1, (100, 120))
            board.press.assert_called_once_with('left')
            board.release.assert_called_once_with('left')


if __name__ == '__main__':
    unittest.main()
