"""用真实触屏识别器连接离线设备画面，隔离全局自动化对象。"""
import importlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import psutil

from module.automation.automation import Automation
from module.game import adb_ready
from module.screen.screen import Screen


def install_touch_screen(monkeypatch, *, clock=None):
    screen_pkg = importlib.import_module("module.screen")
    screen_module = importlib.import_module("module.screen.screen")
    automation_pkg = importlib.import_module("module.automation")
    automation_module = importlib.import_module("module.automation.automation")
    config = SimpleNamespace(ui_profile="touch_720", control_backend="adb")
    monkeypatch.setattr(screen_module, "cfg", config)
    monkeypatch.setattr(automation_module, "cfg", config)
    if clock is None:
        clock = SimpleNamespace(monotonic=lambda: adb_ready.time.monotonic(), sleep=lambda seconds: adb_ready.time.sleep(seconds))
    monkeypatch.setattr(screen_module, "time", clock)
    monkeypatch.setattr(psutil, "virtual_memory", lambda: SimpleNamespace(available=0))
    auto = object.__new__(Automation)
    auto.window_title = ""
    auto.logger = Mock()
    auto.img_cache = {}
    auto.screenshot = None
    auto._last_screenshot_at = None
    auto._screenshot_seq = 0
    auto.screenshot_pos = (0, 0, 1280, 720)
    auto.screenshot_scale_factor = 1
    auto.input_handler = None
    auto.connection = ("adb", "touch_720")
    auto._debug_overlay = None
    auto._debug_initialized = False
    auto._is_debug_enabled = lambda: False
    screen = object.__new__(Screen)
    screen.__init__(Path(__file__).resolve().parents[1] / "assets/touch_720/screens.json", Mock())
    # 这些设备状态用例只准备了主界面、手机菜单和列车补给三种游戏内画面。
    screen.screen_map = {name: definition for name, definition in screen.screen_map.items()
                         if name in ("main", "menu", "monthly_card")}
    monkeypatch.setattr(automation_pkg, "auto", auto)
    monkeypatch.setattr(screen_pkg, "screen", screen)
    monkeypatch.setattr(screen_module, "auto", auto)
    monkeypatch.setattr(adb_ready, "auto", auto)
    monkeypatch.setattr(adb_ready, "screen", screen)
    return screen, auto
