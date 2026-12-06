"""Serial driver for the project-owned Arduino Leonardo HID mouse firmware."""
import json
import os
import threading
import time
from pathlib import Path


CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "hardware-mouse.local.json"


class HardwareMouse:
    def __init__(self, config_path=CONFIG_PATH):
        self.config_path = Path(config_path)
        self.serial = None
        self.lock = threading.RLock()
        self.port = None
        self._mutex = None

    def _config(self):
        try:
            value = json.loads(self.config_path.read_text(encoding="utf8"))
        except FileNotFoundError:
            return {"enabled": False}
        if not isinstance(value, dict):
            raise RuntimeError("板卡鼠标配置格式错误")
        return value

    def enabled(self):
        override = os.environ.get("MIR_HARDWARE_MOUSE")
        if override is not None:
            return override.strip().lower() in {"1", "true", "yes", "on"}
        return bool(self._config().get("enabled", False))

    def _acquire_mutex(self):
        if self._mutex:
            return
        import ctypes
        from ctypes import wintypes as w
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateMutexW.argtypes = [ctypes.c_void_p, w.BOOL, w.LPCWSTR]
        kernel.CreateMutexW.restype = w.HANDLE
        handle = kernel.CreateMutexW(None, False, "Local\\MirHardwareMouseLeonardo")
        if not handle or ctypes.get_last_error() == 183:
            if handle:
                kernel.CloseHandle(handle)
            raise RuntimeError("板卡鼠标正被另一个账号或程序占用")
        self._mutex = (kernel, handle)

    def connect(self):
        with self.lock:
            if self.serial and self.serial.is_open:
                return
            config = self._config()
            if not config.get("enabled", False):
                raise RuntimeError("板卡鼠标未启用")
            try:
                import serial
                from serial.tools import list_ports
            except ImportError as error:
                raise RuntimeError("缺少 pyserial，请重新运行首次安装") from error
            self._acquire_mutex()
            requested = str(config.get("port", "auto"))
            if requested.lower() == "auto":
                matches = [p.device for p in list_ports.comports()
                           if (p.vid, p.pid) == (0x2341, 0x8036)]
                if len(matches) != 1:
                    raise RuntimeError("未唯一识别 Arduino Leonardo 板卡串口")
                requested = matches[0]
            self.port = requested
            try:
                self.serial = serial.Serial(requested, 115200, timeout=.8, write_timeout=.8)
                time.sleep(float(config.get("connect_delay", 2.2)))
                self.serial.reset_input_buffer()
                if self._command("PING") != "PONG MIR_HW_MOUSE_V1":
                    raise RuntimeError("板卡固件协议不匹配")
                self._command("RELEASE")
            except Exception:
                self.close()
                raise

    def _command(self, command):
        if not self.serial or not self.serial.is_open:
            raise RuntimeError("板卡串口未连接")
        self.serial.write((command + "\n").encode("ascii"))
        self.serial.flush()
        response = self.serial.readline().decode("ascii", "replace").strip()
        if response.startswith("ERR "):
            raise RuntimeError("板卡拒绝命令：" + response[4:])
        if not response:
            raise RuntimeError("板卡未确认鼠标命令")
        return response

    def move(self, x, y, screen_width, screen_height):
        if screen_width <= 1 or screen_height <= 1:
            raise RuntimeError("无法读取主屏幕尺寸")
        hx = round(max(0, min(screen_width - 1, x)) * 32767 / (screen_width - 1))
        hy = round(max(0, min(screen_height - 1, y)) * 32767 / (screen_height - 1))
        with self.lock:
            self.connect()
            if self._command(f"MOVE {hx} {hy}") != "OK":
                raise RuntimeError("板卡移动未确认")

    def press(self, button):
        with self.lock:
            self.connect()
            if self._command("DOWN " + button.upper()[0]) != "OK":
                raise RuntimeError("板卡按下未确认")

    def release(self, button=None):
        with self.lock:
            self.connect()
            command = "RELEASE" if button is None else "UP " + button.upper()[0]
            if self._command(command) != "OK":
                raise RuntimeError("板卡松开未确认")

    def close(self):
        with self.lock:
            if self.serial:
                try:
                    if self.serial.is_open:
                        try:self._command("RELEASE")
                        except Exception:pass
                        self.serial.close()
                finally:self.serial = None
            if self._mutex:
                kernel, handle = self._mutex
                kernel.CloseHandle(handle)
                self._mutex = None


mouse = HardwareMouse()
