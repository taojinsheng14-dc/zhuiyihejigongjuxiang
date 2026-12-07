from __future__ import annotations

import argparse
from collections import Counter
import ctypes as c
from ctypes import wintypes as w
import json
import re
import time
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageGrab
from rapidocr import RapidOCR
from hardware_mouse import mouse as hardware_mouse


GAME_SIZES = ((1024, 768), (1536, 1152))
DIALOG = 'ESP-自动挂机系统'
START = '开始自动挂机'
STOP = '停止自动挂机'
DESTINATIONS = ('石墓八层', '幻境八层', '魔龙山域')
ENTRY_POINTS = ((78, 154), (198, 154), (313, 154))
CALLBACK = c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
U = c.WinDLL('user32', use_last_error=True)
U.WindowFromPoint.argtypes = [w.POINT]
U.WindowFromPoint.restype = w.HWND
U.GetForegroundWindow.restype = w.HWND
U.GetAncestor.argtypes = [w.HWND, w.UINT]
U.GetAncestor.restype = w.HWND
U.SetThreadDpiAwarenessContext.argtypes = [c.c_void_p]
U.SetThreadDpiAwarenessContext.restype = c.c_void_p


def title(window):
    value = c.create_unicode_buffer(512)
    U.GetWindowTextW(window, value, len(value))
    return value.value


def process_id(window):
    pid = w.DWORD()
    U.GetWindowThreadProcessId(window, c.byref(pid))
    return pid.value


def client_size(window):
    rect = w.RECT()
    if not U.GetClientRect(window, c.byref(rect)):
        return None
    return rect.right - rect.left, rect.bottom - rect.top


def pangu_game_windows(expected_character=None):
    result = []
    for window in windows():
        caption = title(window).strip()
        if (not U.IsWindowVisible(window) or U.IsIconic(window)
                or '盘古' not in caption or client_size(window) not in GAME_SIZES):
            continue
        character = caption.rsplit(' - ', 1)[-1].strip() if ' - ' in caption else ''
        if expected_character and character != expected_character:
            continue
        result.append((window, character))
    return result


def windows(parent=None):
    result = []
    @CALLBACK
    def visit(window, _):
        result.append(window)
        return True
    if parent is None:
        U.EnumWindows(visit, 0)
    else:
        U.EnumChildWindows(parent, visit, 0)
    return result


class MouseInput(c.Structure):
    _fields_ = [('x', w.LONG), ('y', w.LONG), ('data', w.DWORD),
                ('flags', w.DWORD), ('time', w.DWORD), ('extra', c.c_size_t)]


class InputEvent(c.Structure):
    _fields_ = [('kind', w.DWORD), ('mouse', MouseInput)]


def send_mouse_button(flags):
    event = InputEvent(0, MouseInput(0, 0, 0, flags, 0, 0))
    return U.SendInput(1, c.byref(event), c.sizeof(event)) == 1


class PositionReadError(RuntimeError):
    pass


class Runner:
    def __init__(self, data, character, cancel, toolbox=0):
        self.data = data
        self.status = data / 'pangu-visual-status.json'
        self.cancel = cancel
        self.toolbox = toolbox
        matches = pangu_game_windows(character)
        if len(matches) != 1:
            raise RuntimeError('未找到唯一的受支持尺寸盘古游戏窗口')
        self.game, detected_character = matches[0]
        self.character = detected_character or character
        if not self.character:
            raise RuntimeError('盘古游戏窗口未包含可核对的角色名')
        self.identity = (process_id(self.game), title(self.game))
        self.ocr = RapidOCR()
        assets = data / 'pangu-visual-templates'
        self.stone = self.load(assets / 'stone.png')
        self.npc = self.load(assets / 'npc.png')
        self.menu = self.load(assets / 'menu.png')
        self.hunt = self.load(assets / 'hunt.png')

    @staticmethod
    def load(path):
        with Image.open(path) as image:
            return image.convert('RGB')

    def report(self, stage, **details):
        temp = self.status.with_suffix('.tmp')
        temp.write_text(json.dumps(dict(stage=stage, **details), ensure_ascii=False), encoding='utf-8')
        temp.replace(self.status)

    def check(self):
        if self.cancel.exists():
            raise RuntimeError('用户停止')
        if (process_id(self.game), title(self.game)) != self.identity:
            raise RuntimeError('角色窗口已变化')
        if U.GetAsyncKeyState(0x1B) & 0x8000:
            raise RuntimeError('按 Esc 停止')
        for h in windows():
            if h != self.game and U.IsWindowVisible(h) and process_id(h) == self.identity[0]:
                caption = title(h)
                if caption and caption not in (DIALOG, 'Legend of Mir2'):
                    raise RuntimeError(f'发现额外游戏窗口「{caption}」')

    def delay(self, seconds):
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            self.check()
            time.sleep(min(.05, max(0, until - time.monotonic())))

    def focus_game(self):
        if U.GetForegroundWindow() == self.game:
            return
        if U.IsIconic(self.game):
            U.ShowWindow(self.game, 9)
        kernel = c.WinDLL('kernel32', use_last_error=True)
        kernel.GetCurrentThreadId.restype = w.DWORD
        U.GetWindowThreadProcessId.argtypes = [w.HWND, c.POINTER(w.DWORD)]
        U.GetWindowThreadProcessId.restype = w.DWORD
        U.AttachThreadInput.argtypes = [w.DWORD, w.DWORD, w.BOOL]
        foreground = U.GetForegroundWindow()
        own_thread = kernel.GetCurrentThreadId()
        foreground_thread = U.GetWindowThreadProcessId(foreground, None) if foreground else 0
        game_thread = U.GetWindowThreadProcessId(self.game, None)
        attached = []
        try:
            for thread in (foreground_thread, game_thread):
                if thread and thread != own_thread and U.AttachThreadInput(own_thread, thread, True):
                    attached.append(thread)
            U.BringWindowToTop(self.game)
            U.SetForegroundWindow(self.game)
        finally:
            for thread in reversed(attached):
                U.AttachThreadInput(own_thread, thread, False)
        self.delay(.2)
        if U.GetForegroundWindow() != self.game:
            raise RuntimeError('无法将已绑定游戏切到前台')

    def grab_foreground_client(self):
        if U.GetForegroundWindow() != self.game:
            return None
        origin, rect = w.POINT(), w.RECT()
        U.SetThreadDpiAwarenessContext.argtypes = [c.c_void_p]
        U.SetThreadDpiAwarenessContext.restype = c.c_void_p
        previous = U.SetThreadDpiAwarenessContext(c.c_void_p(-4))
        try:
            if (not U.ClientToScreen(self.game, c.byref(origin))
                    or not U.GetClientRect(self.game, c.byref(rect))):
                return None
            width, height = rect.right, rect.bottom
            if width < 1024 or height < 768 or abs(width / height - 4 / 3) > .01:
                return None
            corners = ((0, 0), (width-1, 0), (0, height-1),
                       (width-1, height-1), (width//2, height//2))
            if any(U.GetAncestor(U.WindowFromPoint(w.POINT(origin.x+x, origin.y+y)), 2) != self.game
                   for x, y in corners):
                return None
            frame = ImageGrab.grab(bbox=(origin.x, origin.y, origin.x+width, origin.y+height),
                                   all_screens=True).convert('RGB')
        finally:
            U.SetThreadDpiAwarenessContext(previous)
        if frame.size != (1024, 768):
            frame = frame.resize((1024, 768), Image.Resampling.LANCZOS)
        if U.GetForegroundWindow() == self.game and np.asarray(frame).std() > 15:
            return frame
        return None

    def capture_frame(self):
        foreground_frame = self.grab_foreground_client()
        if foreground_frame is not None:
            return foreground_frame, ''
        try:
            frame = ImageGrab.grab(window=self.game).convert('RGB')
        except OSError as error:
            return self.desktop_capture_or_error(f'接口报错：{error}')
        if frame.size not in GAME_SIZES:
            return None, f'画面尺寸 {frame.width}×{frame.height}'
        if frame.size != GAME_SIZES[0]:
            frame = frame.resize(GAME_SIZES[0], Image.Resampling.LANCZOS)
        if np.asarray(frame).std() <= 15:
            return self.desktop_capture_or_error('黑图或近纯色画面')
        return frame, ''

    def desktop_capture_or_error(self, reason):
        try:
            frame = self.grab_foreground_client()
        except OSError:
            frame = None
        if frame is not None:
            return frame, ''
        return None, reason

    def frame(self, *, until_dialog=False):
        failures = Counter()

        def capture():
            self.check()
            frame, reason = self.capture_frame()
            if frame is None:
                failures[reason] += 1
            return frame

        for _ in range(3):
            if until_dialog and self.dialog():
                return None
            frame = capture()
            if frame is not None:
                return frame
            self.delay(.4)

        # A failed foreground capture can recover after the game loses focus.
        was_foreground = U.GetForegroundWindow() == self.game
        toolbox = self.toolbox
        if (was_foreground and toolbox and U.IsWindowVisible(toolbox)
                and title(toolbox) == '盘古信息工具箱'):
            self.check()
            U.SetForegroundWindow(toolbox)
        try:
            for _ in range(12):
                self.delay(.75)
                if until_dialog and self.dialog():
                    return None
                frame = capture()
                if frame is not None:
                    return frame
        finally:
            if (was_foreground and toolbox and U.GetForegroundWindow() == toolbox
                    and not (until_dialog and self.dialog())):
                U.SetForegroundWindow(self.game)
        details = '；'.join(f'{reason}（{count}次）' for reason, count in failures.items())
        raise RuntimeError(f'重采样 {sum(failures.values())} 次均失败：{details}')

    def read(self, image, *, detect=False):
        if not detect:
            image = image.resize((image.width * 5, image.height * 5))
        result = self.ocr(np.asarray(image), use_det=detect, use_cls=False)
        return ' '.join(text for text, score in zip(result.txts or (), result.scores or ()) if score >= .83)

    def position(self, frame):
        value = self.read(frame.crop((20, 749, 175, 767)))
        match = re.fullmatch(r'([\u4e00-\u9fff]+)\s*(\d{1,4})\s*[:： ]\s*(\d{1,4})[.。]?', value.strip())
        if match is None:
            raise PositionReadError(f'无法核实地图和坐标「{value}」')
        return match[1], int(match[2]), int(match[3])

    def position_frame(self, frame=None):
        if frame is None:
            frame = self.frame()
        for attempt in range(4):
            try:
                return frame, self.position(frame)
            except PositionReadError:
                if attempt == 3:
                    frame.crop((0, 735, 220, 768)).save(self.data / 'pangu-position-failure.png')
                    raise
            self.delay(.4)
            frame = self.frame()

    @staticmethod
    def matches(frame, box, template):
        difference = np.abs(np.asarray(frame.crop(box), dtype=np.int16) - np.asarray(template, dtype=np.int16))
        return difference.mean() < 15

    def locate_npc(self, frame):
        region = np.asarray(frame.crop((0, 300, 1024, 555)), dtype=np.uint8)
        template = np.asarray(self.npc)
        mask = ((template[:, :, 1].astype(int) - template[:, :, 0] > 45)
                & (template[:, :, 1].astype(int) - template[:, :, 2] > 45))
        scores = cv2.matchTemplate(region, template, cv2.TM_SQDIFF_NORMED,
                                   mask=mask.astype(np.uint8) * 255)
        scores[~np.isfinite(scores)] = 1
        best, _, point, _ = cv2.minMaxLoc(scores)
        x, y = point
        scores[max(0, y-15):y+16, max(0, x-template.shape[1]):x+template.shape[1]+1] = 1
        next_best = float(scores.min())
        if best <= .12 and next_best - best >= .035:
            label_top = y + 300
            # At the adjacent standing position the player's sprite overlaps the NPC above its label.
            click_y = label_top + 18 if label_top < 340 else label_top - 8
            return x + template.shape[1] // 2, click_y
        return None

    def west_of_entrance(self, frame):
        row = frame.crop((0, 405, 1024, 550)).resize((1536, 218))
        labels = self.read(row, detect=True)
        return ('英雄之路' in labels and '远古战场' in labels
                and '新手圣地' not in labels)

    def point(self, window, xy):
        self.check()
        if window == self.game:
            self.focus_game()
            size = client_size(window)
            if size not in GAME_SIZES:
                raise RuntimeError('游戏窗口尺寸已变化')
            xy = (round(xy[0] * size[0] / 1024), round(xy[1] * size[1] / 768))
        p = w.POINT(*xy)
        if not U.ClientToScreen(window, c.byref(p)):
            raise RuntimeError('窗口坐标换算失败')
        for _ in range(10):
            if self.input_foreground(window) and U.GetAncestor(U.WindowFromPoint(p), 2) == window:
                U.SetCursorPos(p.x, p.y)
                if self.pointer_at(window, p):
                    return p
            self.delay(.035)
        raise RuntimeError('指针或前台窗口无法核实')

    def input_foreground(self, window):
        foreground = U.GetForegroundWindow()
        if window == self.game:
            return foreground == window
        return foreground in (self.game, window) and self.dialog() == window

    def pointer_at(self, window, p, tolerance=2):
        q = w.POINT()
        return (self.input_foreground(window) and U.GetCursorPos(c.byref(q))
                and max(abs(q.x-p.x), abs(q.y-p.y)) <= tolerance
                and U.GetAncestor(U.WindowFromPoint(q), 2) == window)

    def click(self, window, xy, times=1):
        hardware_mouse.connect()
        p = self.point(window, xy)
        for index in range(times):
            self.check()
            if index == 0 and not self.pointer_at(window, p):
                p = self.point(window, xy)
                self.check()
            if not self.pointer_at(window, p):
                raise RuntimeError(f'点击落点变化，已发送 {index}/{times} 次')
            try:
                hardware_mouse.press('left')
                self.delay(.04)
            finally:
                hardware_mouse.release('left')
            if index + 1 < times:
                self.delay(.09)

    def run_toward(self, target):
        p = self.point(self.game, target)
        self.check()
        if not self.pointer_at(self.game, p):
            raise RuntimeError('跑动落点变化')
        if not send_mouse_button(8):
            raise RuntimeError('Windows 未接收跑位右键')
        try:
            for offset in (2, -2) * 3:
                point = w.POINT(p.x + offset, p.y)
                if (not self.pointer_at(self.game, p, 5)
                        or U.GetAncestor(U.WindowFromPoint(point), 2) != self.game
                        or not U.SetCursorPos(point.x, point.y)):
                    raise RuntimeError('跑动时失去指针控制')
                self.delay(.15)
        finally:
            if not send_mouse_button(16):
                U.mouse_event(16, 0, 0, 0, 0)

    def dialog(self):
        found = [h for h in windows() if U.IsWindowVisible(h)
                 and title(h) == DIALOG and process_id(h) == self.identity[0]]
        if len(found) > 1:
            raise RuntimeError('自动挂机窗口不唯一')
        return found[0] if found else None

    def control(self, dialog, caption):
        found = [h for h in windows(dialog) if title(h) == caption and U.IsWindowVisible(h)]
        if len(found) != 1:
            return None
        rect = w.RECT()
        if not U.GetWindowRect(found[0], c.byref(rect)):
            return None
        p = w.POINT((rect.left + rect.right)//2, (rect.top + rect.bottom)//2)
        if U.ScreenToClient(dialog, c.byref(p)):
            return p.x, p.y
        return None

    def wait_for_map_position(self, destination):
        deadline = time.monotonic() + 12
        while True:
            position = self.position_frame()[1]
            if position[0] == destination:
                return position
            if time.monotonic() >= deadline:
                raise RuntimeError('目标图坐标栏未刷新，无法进行换图计时')
            self.delay(1)

    def return_and_enter(self, destination, *, already_in_town=False):
        if not already_in_town:
            self.report('识别盟重传送石')
            frame = self.frame()
            if not self.matches(frame, (382, 581, 407, 605), self.stone):
                raise RuntimeError('快捷栏第一格未匹配盟重传送石')
            self.click(self.game, (395, 593), times=2)
            self.report('回城传送已发出，等待落点')
            self.delay(3)
        self.report('定位新手圣地')
        for _ in range(6):
            frame = self.frame()
            if self.matches(frame, (12, 31, 391, 163), self.menu):
                break
            frame, (map_name, x, y) = self.position_frame(frame)
            if map_name not in ('盟重省', '盟重土城'):
                raise RuntimeError('回城后未核实盟重')
            npc = self.locate_npc(frame)
            if npc:
                self.click(self.game, npc)
                self.report('等待新手圣地免费菜单')
                for _ in range(4):
                    self.delay(.6)
                    frame = self.frame()
                    if self.matches(frame, (12, 31, 391, 163), self.menu):
                        break
                else:
                    frame.crop((0, 0, 420, 180)).save(self.data / 'pangu-entrance-failure.png')
                    raise RuntimeError(f'点击 NPC {npc} 后连续4帧未核实免费菜单，已保存本机菜单区域')
                break
            if (x, y) == (326, 332) or (x < 328 and self.west_of_entrance(frame)):
                # The entrance row is visible here, with Newbie Sanctuary beyond the right edge.
                target, direction = (785, 291), 'right'
            elif (328 <= x <= 338 and 322 <= y <= 334) or (324 <= x < 328 and 329 <= y <= 334):
                # At this landing, aiming to the right of the central crowd previously advanced Y.
                target = (712, 459) if (x, y) == (332, 324) else (487, 516)
                direction = 'down'
            else:
                raise RuntimeError(f'土城落点 ({x},{y}) 未见入口，且不在已核对跑位区')
            self.report('接近新手圣地', position=f'({x},{y})', direction='向右' if direction == 'right' else '向下')
            self.run_toward(target)
            for _ in range(4):
                self.delay(.45)
                post_run_frame, (new_map, new_x, new_y) = self.position_frame()
                if (new_map, new_x, new_y) != (map_name, x, y):
                    break
            else:
                target_x, target_y = target
                post_run_frame.crop((target_x - 80, target_y - 60, target_x + 80, target_y + 60)).save(
                    self.data / 'pangu-run-failure.png')
                raise RuntimeError(f'短跑后角色仍在 ({x},{y})，已保存现场画面')
            advanced = (0 < new_x - x <= 8 and abs(new_y - y) <= 2 if direction == 'right'
                        else 0 < new_y - y <= 8 and abs(new_x - x) <= 2)
            if new_map != map_name or not advanced:
                raise RuntimeError(f'短跑方向未核实：({x},{y}) → ({new_x},{new_y})')
        else:
            raise RuntimeError('有限跑位后未找到传送 NPC')
        index = DESTINATIONS.index(destination)
        prior_chat = self.read(frame.crop((209, 630, 825, 745)), detect=True)
        self.report('进入地图', map=destination)
        self.click(self.game, ENTRY_POINTS[index])
        self.delay(2)
        frame = self.frame()
        try:
            name = self.position(frame)[0]
        except RuntimeError:
            name = ''
        if name != destination:
            # The HUD sometimes retains the previous text. Accept the local entry announcement only.
            announcement = self.read(frame.crop((209, 630, 825, 745)), detect=True)
            entry = re.escape(self.character) + r'.{0,8}进入.{0,6}' + re.escape(destination)
            if len(re.findall(entry, announcement)) <= len(re.findall(entry, prior_chat)):
                raise RuntimeError('未核实已经进入目标地图')
        if (not self.matches(frame, (5, 255, 51, 304), self.hunt)
                and self.read(frame.crop((4, 290, 58, 309))) != '自动挂机'):
            raise RuntimeError('未核实左侧自动挂机按钮')
        self.report('打开自动挂机面板', map=destination)
        self.click(self.game, (30, 280))
        self.delay(.6)
        dialog = self.dialog()
        if not dialog:
            frame = self.frame(until_dialog=True)
            dialog = self.dialog()
            if not dialog and frame is not None:
                if self.read(frame.crop((15, 320, 90, 345))) != '自动挂机':
                    raise RuntimeError('未核实自动挂机子菜单')
                dialog = self.dialog()
                if not dialog:
                    self.click(self.game, (49, 332))
        self.report('等待开始自动挂机按钮', map=destination)
        for _ in range(26):
            self.check()
            dialog = self.dialog()
            if dialog:
                if self.control(dialog, STOP):
                    break
                start = self.control(dialog, START)
                if start is not None:
                    self.report('等待挂机面板稳定（3秒）', map=destination)
                    self.delay(3)
                    if self.dialog() != dialog:
                        raise RuntimeError('等待期间挂机面板发生变化')
                    start = self.control(dialog, START)
                    if start is None:
                        if self.control(dialog, STOP):
                            break
                        raise RuntimeError('等待后未核实开始自动挂机按钮')
                    self.click(dialog, start)
                    self.report('等待挂机开关确认', map=destination)
                    for _ in range(20):
                        self.delay(.25)
                        if self.control(dialog, STOP):
                            break
                    else:
                        raise RuntimeError('开始按钮已点击，但挂机开关未确认')
                    break
            self.delay(.25)
        else:
            raise RuntimeError('未找到可用的开始自动挂机按钮')
        self.report('已开启挂机', map=destination)

    def loop(self, traverse, idle, resume_town=False):
        if not resume_town:
            current = self.position_frame()[1]
            if current[0] in ('盟重省', '盟重土城'):
                resume_town = True
                self.report('已在土城，跳过回城石', position=f'({current[1]},{current[2]})')
        index = 0
        while True:
            destination = DESTINATIONS[index]
            self.return_and_enter(destination, already_in_town=resume_town)
            resume_town = False
            if not traverse:
                return
            last = self.wait_for_map_position(destination)[1:]
            moving_since = last_move = None
            while True:
                current = self.position_frame()[1]
                if current[0] != destination:
                    raise RuntimeError('挂机期间地图未核实')
                now = time.monotonic()
                if last is not None and current[1:] != last:
                    if moving_since is None or now - last_move >= idle:
                        moving_since = now
                    last_move = now
                    if now - moving_since >= traverse:
                        break
                elif last_move is not None and now - last_move >= idle:
                    moving_since = last_move = None
                last = current[1:]
                self.delay(1)
            dialog = self.dialog()
            stop = self.control(dialog, STOP) if dialog else None
            if stop is None:
                raise RuntimeError('无法核实挂机停止按钮')
            self.click(dialog, stop)
            self.delay(.6)
            if self.control(dialog, START) is None:
                raise RuntimeError('无法确认挂机已停止')
            U.PostMessageW(dialog, 0x10, 0, 0)
            self.delay(.4)
            if self.dialog():
                raise RuntimeError('挂机窗口未关闭')
            index = (index + 1) % len(DESTINATIONS)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--data', type=Path, required=True)
    parser.add_argument('--cancel', required=True, type=Path)
    parser.add_argument('--resume-town', action='store_true')
    parser.add_argument('--toolbox', type=int, default=0)
    parser.add_argument('--character')
    parser.add_argument('--traverse', type=float, default=0)
    parser.add_argument('--idle', type=float, default=5)
    args = parser.parse_args()
    kernel = c.WinDLL('kernel32', use_last_error=True)
    kernel.CreateMutexW.restype = w.HANDLE
    mutex = kernel.CreateMutexW(None, False, 'Local\\PanguVisualHunt')
    if not mutex or c.get_last_error() == 183:
        return
    U.SetProcessDPIAware()
    args.data.mkdir(parents=True, exist_ok=True)
    status = args.data / 'pangu-visual-status.json'
    try:
        if args.traverse < 0 or args.idle <= 0:
            raise ValueError('换图计时必须有效')
        if not c.windll.shell32.IsUserAnAdmin():
            raise RuntimeError('需要与游戏相同的管理员权限')
        runner = Runner(args.data, args.character, args.cancel, args.toolbox)
        if runner.dialog():
            raise RuntimeError('请先关闭现有挂机面板，确认角色空闲')
        runner.loop(args.traverse, args.idle, args.resume_town)
    except (RuntimeError, OSError, ValueError) as error:
        status.write_text(json.dumps({'stage': '已停止', 'reason': str(error)}, ensure_ascii=False), encoding='utf-8')
    finally:
        try:
            hardware_mouse.close()
        finally:
            kernel.CloseHandle(w.HANDLE(mutex))


if __name__ == '__main__':
    main()

