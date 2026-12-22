"""用连续游戏画面验证导航前识别重试，不把一次漏读当成导航失败。"""
import importlib
from pathlib import Path
import time
from types import SimpleNamespace
from unittest.mock import Mock

from PIL import Image
import psutil
import pytest

from module.automation.automation import Automation
from module.automation.input_base import limit_input_deadline
from module.screen.screen import Screen
from utils.pause import RunStopRequested


ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def recognition(monkeypatch):
    screen_module = importlib.import_module("module.screen.screen")
    automation_module = importlib.import_module("module.automation.automation")
    # 串行执行真实模板匹配，使每轮画面及停止时点确定，不依赖线程调度。
    monkeypatch.setattr(psutil, "virtual_memory", lambda: SimpleNamespace(available=0))

    def build(visible_after=None, *, desktop=False):
        config = SimpleNamespace(
            control_backend="local" if desktop else "adb",
            ui_profile="pc_1080" if desktop else "touch_720",
        )
        monkeypatch.setattr(screen_module, "cfg", config)
        monkeypatch.setattr(automation_module, "cfg", config)
        profile_path = "assets/config/screens.json" if desktop else "assets/touch_720/screens.json"
        screen = object.__new__(Screen)
        screen.__init__(ROOT / profile_path, Mock())
        screen.screen_map = {key: value for key, value in screen.screen_map.items() if key in ("main", "menu")}

        auto = object.__new__(Automation)
        auto.logger = Mock()
        auto.img_cache = {}
        auto._is_debug_enabled = lambda: False
        game = SimpleNamespace(
            state="main", samples=0, clicks=[], keys=[], waits=[], visible_after=visible_after,
            stop_requested=False, on_wait=None, on_capture=None, now=time.monotonic(),
            navigation_started_samples=[],
        )
        perform_operations = screen.perform_operations

        def record_operations(operations):
            game.navigation_started_samples.append(game.samples)
            return perform_operations(operations)

        screen.perform_operations = record_operations

        def checkpoint():
            if game.stop_requested:
                raise RunStopRequested()

        monkeypatch.setattr(screen_module.pause_ctl, "checkpoint", checkpoint)
        monkeypatch.setattr(screen_module.pause_ctl, "check_stop", checkpoint)

        def sleep(seconds):
            game.waits.append(seconds)
            game.now += seconds
            if game.on_wait is not None:
                game.on_wait()

        monkeypatch.setattr(screen_module, "time", SimpleNamespace(sleep=sleep, monotonic=lambda: game.now))

        def capture(crop=(0, 0, 1, 1), *args, **kwargs):
            if game.state == "main" and crop == (0, 0, 1, 1):
                game.samples += 1
            if game.on_capture is not None:
                game.on_capture()
            width, height = (1920, 1080) if desktop else (1280, 720)
            frame = Image.new("RGB", (width, height), (35, 35, 35))
            visible = game.state != "main" or (
                game.visible_after is not None and game.samples >= game.visible_after
            )
            if visible:
                with Image.open(ROOT / screen.screen_map[game.state]["image_path"]) as icon:
                    frame.paste(icon, (20, 48) if game.state == "main" else (1120, 70))
            x, y, w, h = (round(value * size) for value, size in zip(crop, (width, height, width, height)))
            auto.screenshot = frame.crop((x, y, x + w, y + h))
            auto.screenshot_pos = (x, y, w, h)
            auto.screenshot_scale_factor = 1
            return auto.screenshot, auto.screenshot_pos, 1

        def tap(x, y):
            checkpoint()
            assert game.state == "main" and 20 <= x <= 53 and 48 <= y <= 80
            game.clicks.append((x, y))
            game.state = "menu"
            return True

        def press_key(key, *args, **kwargs):
            checkpoint()
            game.keys.append(key)

        auto.take_screenshot = capture
        auto.mouse_click = tap
        auto.press_key = press_key
        monkeypatch.setattr(screen_module, "auto", auto)
        return screen, game, auto

    return build


@pytest.mark.parametrize("visible_after", [2, 10])
def test_navigation_waits_for_a_recognizable_frame_before_clicking(recognition, visible_after):
    screen, game, _ = recognition(visible_after)
    screen.recover_current_screen = Mock(side_effect=AssertionError("触屏识别重试不能发送恢复操作"))

    screen.change_to("menu", max_recursion=0)

    assert game.navigation_started_samples == [visible_after]
    # 点开菜单前还会取新帧核对图标；这不属于导航前的页面识别重试。
    assert game.samples == visible_after + 1
    assert game.state == screen.current_screen == "menu"
    assert len(game.clicks) == 1
    assert game.keys == []
    screen.recover_current_screen.assert_not_called()


@pytest.mark.parametrize("entry", ["change_to", "ensure_current_screen_is_clean"])
def test_persistently_unknown_screen_stops_after_ten_frames_without_input(recognition, entry):
    screen, game, _ = recognition()
    screen.recover_current_screen = Mock(side_effect=AssertionError("触屏识别重试不能发送恢复操作"))

    with pytest.raises(RuntimeError, match="无法识别当前游戏界面"):
        if entry == "change_to":
            screen.change_to("menu", max_recursion=2)
        else:
            screen.ensure_current_screen_is_clean()

    assert game.samples == 10
    assert game.clicks == game.keys == []
    screen.recover_current_screen.assert_not_called()


def test_cached_screen_validation_shares_the_ten_frame_budget(recognition):
    screen, game, _ = recognition()
    screen.current_screen = "menu"

    with pytest.raises(RuntimeError, match="无法识别当前游戏界面"):
        screen.change_to("menu")

    assert game.samples == 10
    assert game.clicks == game.keys == []


def test_recognizable_cached_screen_does_not_consume_an_extra_frame(recognition):
    screen, game, _ = recognition(1)
    screen.current_screen = "main"

    screen.change_to("menu", max_recursion=0)

    assert game.navigation_started_samples == [1]
    assert game.samples == 2
    assert game.state == screen.current_screen == "menu"
    assert len(game.clicks) == 1
    assert game.keys == []


@pytest.mark.parametrize("options", [{"autotry": False}, {"max_retries": 1}])
def test_explicit_single_probe_returns_without_waiting_or_input(recognition, options):
    screen, game, _ = recognition(2)

    assert screen.get_current_screen(**options) is False

    assert game.samples == 1
    assert game.waits == game.clicks == game.keys == []


def test_stop_during_retry_wait_propagates_before_next_capture_or_input(recognition):
    screen, game, _ = recognition(2)
    game.on_wait = lambda: setattr(game, "stop_requested", True)

    with pytest.raises(RunStopRequested):
        screen.change_to("menu")

    assert game.samples == 1
    assert game.waits
    assert game.clicks == game.keys == []


def test_stop_while_capturing_is_not_retried_or_reported_as_unknown(recognition):
    screen, game, _ = recognition(2)

    def stop():
        raise RunStopRequested()

    game.on_capture = stop
    with pytest.raises(RunStopRequested):
        screen.ensure_current_screen_is_clean()

    assert game.samples == 1
    assert game.waits == game.clicks == game.keys == []
    screen.logger.error.assert_not_called()


def test_deadline_expiring_during_retry_wait_prevents_another_capture_or_input(recognition):
    screen, game, _ = recognition(2)
    deadline = game.now + 0.2
    game.on_wait = lambda: setattr(game, "now", deadline)

    with limit_input_deadline(deadline):
        with pytest.raises(RuntimeError, match="无法识别当前游戏界面"):
            screen.change_to("menu")

    assert game.samples == 1
    assert game.waits and game.now >= deadline
    assert game.clicks == game.keys == []


def test_frame_arriving_after_deadline_cannot_start_navigation(recognition):
    screen, game, _ = recognition(1)
    deadline = game.now + 0.2
    game.on_capture = lambda: setattr(game, "now", deadline)

    with limit_input_deadline(deadline):
        with pytest.raises(RuntimeError, match="无法识别当前游戏界面"):
            screen.change_to("menu")

    assert game.samples == 1
    assert game.clicks == game.keys == []


def test_desktop_recognition_keeps_recovery_between_attempts(recognition):
    screen, game, auto = recognition(2, desktop=True)
    # 保留桌面重试调用恢复的语义；恢复细节由既有导航用例覆盖。
    screen.recover_current_screen = Mock(side_effect=lambda: auto.press_key("esc"))

    assert screen.get_current_screen() is True

    assert game.samples == 2
    assert game.keys == ["esc"]
    assert game.clicks == []
    screen.recover_current_screen.assert_called_once()
