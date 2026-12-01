import sys
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from PIL import Image

from module import config
from module.automation import screenshot
from tools import kitchen, kitchen_entry, kitchen_flow, kitchen_intro


@pytest.fixture
def game_capture(monkeypatch):
    image = Image.new("RGB", (1280, 720))
    settings = SimpleNamespace(
        control_backend="local", ui_profile="pc_1080", game_title_name="星穹铁道",
        use_background_screenshot=False, mode="background",
    )
    settings.get_value = lambda key, default=None: settings.mode if key == "local_control_mode" else default
    monkeypatch.setattr(config, "cfg", settings)
    monkeypatch.setattr(screenshot, "cfg", settings)
    monkeypatch.setattr(kitchen.sys, "platform", "win32")
    monkeypatch.setattr("utils.dpi.configure_dpi_awareness", lambda: None)
    background = Mock(return_value=image)
    screen = Mock(return_value=image)
    monkeypatch.setattr(screenshot.Screenshot, "get_window", Mock(return_value=SimpleNamespace(_hWnd=7)))
    monkeypatch.setattr(screenshot.Screenshot, "get_window_region", lambda _: (80, 60, 1280, 720))
    monkeypatch.setattr(screenshot.Screenshot, "get_window_real_resolution", lambda _: (1280, 720))
    monkeypatch.setattr(screenshot.Screenshot, "capture_window_background", background)
    monkeypatch.setattr(screenshot.Screenshot, "capture_screen_with_mss", screen)
    # 另一个窗口占据前台并遮住游戏；厨房截图不应再查询焦点或遮挡位置。
    windows = SimpleNamespace(
        IsIconic=lambda _: False,
        GetForegroundWindow=Mock(side_effect=AssertionError("不应要求游戏在前台")),
        WindowFromPoint=Mock(side_effect=AssertionError("后台截图不应检查遮挡")),
    )
    monkeypatch.setitem(sys.modules, "win32gui", windows)
    return settings, image, background, screen


@pytest.mark.parametrize("mode,background_screenshot,uses_background", [
    ("background", False, True),
    ("foreground", True, True),
    ("foreground", False, False),
])
def test_capture_respects_the_configured_mode(game_capture, mode, background_screenshot, uses_background):
    settings, image, background, screen = game_capture
    settings.mode = mode
    settings.use_background_screenshot = background_screenshot

    hwnd, frame = kitchen.capture_game()

    assert hwnd == 7
    assert frame == (image, (80, 60, 1280, 720), 1)
    assert background.called is uses_background
    assert screen.called is not uses_background


def test_failed_background_capture_does_not_read_the_covering_window(game_capture):
    _, _, background, screen = game_capture
    background.return_value = None

    with pytest.raises(kitchen.GameUnavailable, match="无法截取"):
        kitchen.capture_game()

    screen.assert_not_called()


def test_missing_window_keeps_a_clear_recoverable_status(game_capture, monkeypatch):
    monkeypatch.setattr(screenshot.Screenshot, "get_window", lambda _: False)

    with pytest.raises(kitchen.GameUnavailable, match="没有找到"):
        kitchen.capture_game()


def test_kitchen_navigation_clicks_and_drags_use_the_configured_input_backend(monkeypatch):
    handler = Mock(mouse_drag=Mock(return_value=True))
    auto = SimpleNamespace(input_handler=handler, _window_points=lambda *points: points)
    pause = SimpleNamespace(is_paused=lambda: False, checkpoint=lambda: None, check_stop=lambda: None)
    monkeypatch.setitem(sys.modules, "module.automation", SimpleNamespace(auto=auto))
    monkeypatch.setitem(sys.modules, "utils.pause", SimpleNamespace(pause_ctl=pause))
    monkeypatch.setitem(sys.modules, "pyautogui", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "win32gui", SimpleNamespace())
    frame = (7, (object(), (80, 60, 1280, 720), 1))

    kitchen_entry._open_journal(frame)
    kitchen_intro._press(7, "e")
    with patch.object(kitchen_flow.time, "sleep"):
        kitchen_flow._click(frame, (.5, .6))
        kitchen_flow._drag(frame, (.2, .3), (.5, .6))

    assert [call.args[0] for call in handler.press_key.call_args_list] == ["f1", "e"]
    handler.mouse_down.assert_called_once_with(.5, .6)
    handler.mouse_up.assert_called_once_with()
    handler.mouse_drag.assert_called_once_with(.2, .3, .5, .6, .35)


@pytest.mark.parametrize("wait_for_pause", [False, True])
def test_stop_prevents_input_with_or_without_a_pause_checkpoint(monkeypatch, wait_for_pause):
    class Stopped(BaseException):
        pass

    handler = Mock()
    pause = SimpleNamespace(
        is_paused=lambda: False, checkpoint=lambda: None, check_stop=Mock(side_effect=Stopped),
    )
    monkeypatch.setitem(sys.modules, "module.automation", SimpleNamespace(auto=SimpleNamespace(input_handler=handler)))
    monkeypatch.setitem(sys.modules, "utils.pause", SimpleNamespace(pause_ctl=pause))

    with pytest.raises(Stopped):
        kitchen._send_input("press_key", "e", pause=wait_for_pause)

    assert not handler.mock_calls
