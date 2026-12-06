import unittest
from unittest.mock import Mock, patch

import pangu_visual_hunt as visual


class PanguHardwareMouseTests(unittest.TestCase):
    def test_unique_current_character_is_taken_from_live_window_title(self):
        titles = {10: '盘古复古[2027]', 20: '盘古星王05号02区 - 正式 - 大哥是我'}
        with (patch.object(visual, 'windows', return_value=[10, 20]),
              patch.object(visual, 'title', side_effect=lambda h: titles[h]),
              patch.object(visual, 'client_size', side_effect=lambda h: (0, 0) if h == 10 else (1024, 768)),
              patch.object(visual.U, 'IsWindowVisible', return_value=True),
              patch.object(visual.U, 'IsIconic', side_effect=lambda h: h == 10)):
            self.assertEqual(visual.pangu_game_windows(), [(20, '大哥是我')])

    def test_expected_character_still_rejects_wrong_role(self):
        with (patch.object(visual, 'windows', return_value=[20]),
              patch.object(visual, 'title', return_value='盘古一区 - 大鱼是我'),
              patch.object(visual, 'client_size', return_value=(1024, 768)),
              patch.object(visual.U, 'IsWindowVisible', return_value=True),
              patch.object(visual.U, 'IsIconic', return_value=False)):
            self.assertEqual(visual.pangu_game_windows('打宝小号'), [])

    def test_move_pointer_uses_board_absolute_coordinates(self):
        runner = object.__new__(visual.Runner)
        runner.physical_screen = (2880, 1620)
        with patch.object(visual, 'hardware_mouse') as board:
            runner.move_pointer(640, 480)
            board.move.assert_called_once_with(640, 480, 2880, 1620)

    def test_move_pointer_rejects_non_primary_screen(self):
        runner = object.__new__(visual.Runner)
        runner.physical_screen = (2880, 1620)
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
