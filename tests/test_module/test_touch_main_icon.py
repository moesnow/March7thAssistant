"""主界面识别和点开菜单共用局部图标匹配，兼容云游戏的亮背景。"""
import importlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import cv2
import numpy as np
from PIL import Image
import psutil
import pytest

from module.automation.automation import Automation
from module.automation.input_base import limit_input_deadline
from module.screen.screen import Screen
from utils.pause import RunStopRequested


ROOT = Path(__file__).resolve().parents[2]


def _main_image(position=(15, 50)):
    template = cv2.imread(str(ROOT / "assets/touch_720/images/screen/main.png"))
    icon = template.copy()
    icon[:3, :] = icon[-3:, :] = 250
    icon[:, :3] = icon[:, -3:] = 250
    icon = cv2.GaussianBlur(icon, (5, 5), 1.07)
    frame = Image.new("RGB", (1280, 720), (250, 250, 250))
    frame.paste(Image.fromarray(icon[:, :, ::-1]), position)
    return frame, template


@pytest.fixture
def main_screen(monkeypatch):
    module = importlib.import_module("module.screen.screen")
    automation = importlib.import_module("module.automation.automation")
    config = SimpleNamespace(ui_profile="touch_720", control_backend="adb")
    monkeypatch.setattr(module, "cfg", config)
    monkeypatch.setattr(automation, "cfg", config)
    monkeypatch.setattr(psutil, "virtual_memory", lambda: SimpleNamespace(available=0))
    screen = object.__new__(Screen)
    screen.__init__(ROOT / "assets/touch_720/screens.json", Mock())
    screen.screen_map = {name: definition for name, definition in screen.screen_map.items() if name in ("main", "menu")}
    frame, _ = _main_image()
    state = SimpleNamespace(frame=frame, captures=0, clicks=[], now=10.0, stop=False)
    monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=lambda: state.now, sleep=Mock()))

    def checkpoint():
        if state.stop:
            raise RunStopRequested()

    monkeypatch.setattr(module.pause_ctl, "checkpoint", checkpoint)
    monkeypatch.setattr(module.pause_ctl, "check_stop", checkpoint)
    auto = object.__new__(Automation)
    auto.logger = Mock()
    auto.img_cache = {}
    auto._is_debug_enabled = lambda: False

    def capture(*args, **kwargs):
        state.captures += 1
        auto.screenshot = state.frame.copy()
        auto.screenshot_pos = (0, 0, 1280, 720)
        auto.screenshot_scale_factor = 1
        return auto.screenshot, auto.screenshot_pos, 1

    def click(x, y):
        checkpoint()
        assert 15 <= x < 48 and 50 <= y < 82
        state.clicks.append((x, y))
        state.frame = Image.new("RGB", (1280, 720), (35, 35, 35))
        with Image.open(ROOT / "assets/touch_720/images/screen/menu.png") as icon:
            state.frame.paste(icon, (1120, 70))
        return True

    auto.take_screenshot = capture
    auto.mouse_click = click
    monkeypatch.setattr(module, "auto", auto)
    return screen, auto, state, module


def test_masked_main_is_accepted_by_detection_check_and_menu_navigation(main_screen):
    screen, auto, state, _ = main_screen
    _, template = _main_image()
    pixels = np.asarray(state.frame.crop((10, 40, 65, 95)))[:, :, ::-1].copy()
    plain = cv2.matchTemplate(pixels, template, cv2.TM_CCOEFF_NORMED).max()
    mask = np.zeros(template.shape[:2], np.uint8)
    mask[3:-3, 3:-3] = 255
    scores = cv2.matchTemplate(pixels, template, cv2.TM_CCOEFF_NORMED, mask=mask)
    scores[~np.isfinite(scores)] = -1
    assert plain < 0.88
    assert 0.85 < scores.max() < 0.88

    assert screen.get_current_screen(autotry=False)
    assert screen.current_screen == "main"
    assert screen.check_screen("main")
    screen.change_to("menu", max_recursion=0)

    assert screen.current_screen == "menu"
    assert len(state.clicks) == 1
    assert auto.screenshot.size == (1280, 720)


@pytest.mark.parametrize("recognized", [False, True])
def test_supplied_frame_probe_never_takes_another_frame_or_recovers(main_screen, recognized):
    screen, auto, state, _ = main_screen
    if not recognized:
        state.frame = Image.new("RGB", (1280, 720), (250, 250, 250))
    auto.screenshot, auto.screenshot_pos, auto.screenshot_scale_factor = auto.take_screenshot()
    auto.take_screenshot = Mock(side_effect=AssertionError("已有帧不应重复截图"))
    screen.recover_current_screen = Mock(side_effect=AssertionError("已有帧探测不应恢复或输入"))

    assert screen.get_current_screen(take_screenshot=False) is recognized

    assert state.captures == 1
    assert state.clicks == []
    auto.take_screenshot.assert_not_called()
    screen.recover_current_screen.assert_not_called()


@pytest.mark.parametrize("background", [0, 250])
def test_constant_background_with_non_finite_mask_scores_is_not_main(main_screen, background):
    screen, auto, state, _ = main_screen
    state.frame = Image.new("RGB", (1280, 720), (background,) * 3)

    assert not screen.get_current_screen(autotry=False)
    assert not screen.check_screen("main")
    assert not screen.click_screen("main")
    assert state.clicks == []


def test_main_icon_outside_its_hud_region_is_not_used(main_screen):
    screen, _, state, _ = main_screen
    state.frame, _ = _main_image((400, 300))

    assert not screen.get_current_screen(autotry=False)
    assert not screen.check_screen("main")
    assert not screen.click_screen("main")
    assert state.clicks == []


@pytest.mark.parametrize("operation", ["get", "check", "click"])
@pytest.mark.parametrize("interruption", ["deadline", "stop"])
def test_interruption_during_real_matching_prevents_success_or_input(main_screen, monkeypatch, operation, interruption):
    screen, auto, state, module = main_screen
    auto.screenshot, auto.screenshot_pos, auto.screenshot_scale_factor = auto.take_screenshot()
    match = module.ImageUtils.scale_and_match_template

    def interrupted_match(*args, **kwargs):
        result = match(*args, **kwargs)
        if interruption == "deadline":
            state.now = 11.0
        else:
            state.stop = True
        return result

    monkeypatch.setattr(module.ImageUtils, "scale_and_match_template", interrupted_match)

    def probe():
        if operation == "get":
            return screen.get_current_screen(take_screenshot=False)
        if operation == "check":
            return screen.check_screen("main")
        return screen.click_screen("main")

    with limit_input_deadline(11.0):
        if interruption == "stop":
            with pytest.raises(RunStopRequested):
                probe()
        else:
            assert not probe()
    assert state.clicks == []


def test_supplied_cropped_frame_is_rejected_without_sampling(main_screen):
    screen, auto, state, _ = main_screen
    auto.screenshot = state.frame.crop((10, 40, 65, 95))
    auto.take_screenshot = Mock(side_effect=AssertionError("不能用第二张帧替代调用方画面"))

    assert not screen.get_current_screen(take_screenshot=False)

    auto.take_screenshot.assert_not_called()
    assert state.clicks == []
