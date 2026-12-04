"""从兑换入口注入关闭故障，导航、模板匹配和 ADB 输入沿用实际实现。"""
import importlib
from pathlib import Path
from threading import RLock
from types import SimpleNamespace
from unittest.mock import Mock

from PIL import Image
import pytest

from module.automation.adb_input import AdbInput
from module.automation.automation import Automation
from module.automation.input_base import limit_input_deadline
from module.game.adb import AdbGameController
from module.game.adb_transport import AdbError
from module.screen.screen import Screen
from tasks.daily import redemption
from tests.test_tasks.test_adb_redemption import install
from utils.pause import RunStopRequested, pause_guard


ROOT = Path(__file__).resolve().parents[2]
PANEL = (300 / 1280, 235 / 720, 680 / 1280, 295 / 720)


@pytest.fixture
def closing(monkeypatch):
    def build(fault):
        config, ui, game, mail = install(monkeypatch, "adb", ["兑换成功", "兑换成功"])
        config.ui_profile = "touch_720"
        state = SimpleNamespace(now=0.0, taps=[], due=None, stopped=False, captures=0, ocrs=0)
        clock = SimpleNamespace(monotonic=lambda: state.now)
        clock.sleep = lambda seconds: setattr(state, "now", state.now + seconds)
        original_change = ui.change_to

        def change_to(target):
            state.due = None
            original_change(target)

        ui.change_to = change_to
        monkeypatch.setattr(redemption, "time", clock)
        logger = Mock()
        monkeypatch.setattr(redemption, "log", logger)
        monkeypatch.setattr("tasks.base.task_steps.log", logger)
        screen_module = importlib.import_module("module.screen.screen")
        automation_module = importlib.import_module("module.automation.automation")
        backend_module = importlib.import_module("module.game.adb")
        for module in (screen_module, automation_module):
            monkeypatch.setattr(module, "cfg", config)
        monkeypatch.setattr(screen_module, "time", clock)
        monkeypatch.setattr(backend_module, "time", clock)

        def checkpoint():
            if state.stopped:
                raise RunStopRequested()

        monkeypatch.setattr(backend_module.pause_ctl, "checkpoint", checkpoint)
        monkeypatch.setattr(backend_module.pause_ctl, "check_stop", checkpoint)
        engine = object.__new__(Automation)
        engine.logger = logger
        engine.img_cache = {}
        engine._is_debug_enabled = lambda: False
        with Image.open(ROOT / "tests/fixtures/touch_redemption/success.png") as image:
            dialog = image.convert("RGB")

        def capture(crop=(0, 0, 1, 1), *_args, **_kwargs):
            checkpoint()
            state.now += 0.1
            state.captures += 1
            if ui.page == "result" and fault == "frame" and state.captures == 1:
                raise AdbError("frame_timeout", "短暂取帧失败")
            if state.due is not None and state.now >= state.due:
                ui.page = "menu"
            frame = Image.new("RGB", (1280, 720), (35, 35, 35))
            if ui.page == "result":
                frame.paste(dialog, (240, 210))
                if fault == "button" and state.captures <= 2:
                    frame.paste((35, 35, 35), (480, 440, 800, 505))
            elif ui.page == "menu":
                with Image.open(ROOT / "assets/touch_720/images/screen/menu.png") as image:
                    frame.paste(image, (1120, 70))
            x, y, w, h = (round(value * size) for value, size in zip(crop, (1280, 720, 1280, 720)))
            engine.screenshot = frame.crop((x, y, x + w, y + h))
            engine.screenshot_pos = (x, y, w, h)
            engine.screenshot_scale_factor = 1
            return engine.screenshot, engine.screenshot_pos, 1

        def perform_ocr():
            state.ocrs += 1
            engine.ocr_result = []
            if fault == "deadline-ocr":
                state.now += 20
            if fault == "stop-ocr":
                state.stopped = True
            if ui.page == "result" and not (fault == "ocr" and state.ocrs == 1) and fault != "unreadable":
                x, y = engine.screenshot_pos[:2]
                engine.ocr_result = [(
                    [[585 - x, 242 - y], [695 - x, 242 - y], [695 - x, 268 - y], [585 - x, 268 - y]],
                    ("兑换提示", 1.0),
                )]

        engine.take_screenshot = capture
        engine.perform_ocr = perform_ocr
        controller = object.__new__(AdbGameController)
        controller._lock = RLock()
        controller._pointer_down = False
        controller._failure = None
        controller._interactive = True
        controller._display_id = 87
        controller._tap_ms = 50
        controller._frame_seq = controller._min_seq = 0
        controller._poll_events = lambda: None

        def available():
            if fault == "deadline-dispatch":
                state.now += 20
            if fault == "stop-dispatch":
                state.stopped = True
            return True

        controller._display_available = available

        def dispatch(command, **params):
            assert command == "tap" and ui.page == "result"
            assert params["display_id"] == 87
            assert (params["x"], params["y"]) == (640, 470)
            state.taps.append((ui.index, state.now))
            first = len(state.taps) == 1
            if fault == "stop":
                state.stopped = True
            if fault == "changed-dialog":
                ui.page = "input"
            elif fault not in ("persistent", "stop") and not (first and fault in ("ignored", "rejected")):
                state.due = state.now + (1.5 if fault in ("late", "ack-error") else 0.1)
            if fault == "ack-error":
                raise RuntimeError("点按回执暂时丢失")
            return {"delivered": fault not in ("rejected", "late"), "input_ns": 1}, b""

        controller._call = dispatch
        engine.mouse_click = pause_guard(AdbInput(controller).mouse_click)
        real_find = engine.find_image_element

        def image_match(*args, **kwargs):
            result = real_find(*args, **kwargs)
            if fault == "deadline-match":
                state.now += 20
            return result

        engine.find_image_element = image_match
        manager = object.__new__(Screen)
        manager.__init__(ROOT / "assets/touch_720/screens.json", logger)
        manager.screen_map = {name: definition for name, definition in manager.screen_map.items()
                              if name in ("menu", "redemption")}
        monkeypatch.setattr(screen_module, "auto", engine)
        original_find, original_click = ui.find_element, ui.click_element
        original_check, original_click_pos = ui.check_screen, ui.click_element_with_pos

        def find(target, kind, *args, **kwargs):
            if kwargs.get("crop") == PANEL or (ui.page == "result" and isinstance(target, str)
                                               and target.endswith("confirm.png")):
                return engine.find_element(target, kind, *args, **kwargs)
            return original_find(target, kind, *args, **kwargs)

        def click(target, kind, *args, **kwargs):
            if ui.page == "result" and isinstance(target, str) and target.endswith("confirm.png"):
                return engine.click_element(target, kind, *args, **kwargs)
            return original_click(target, kind, *args, **kwargs)

        ui.find_element, ui.click_element = find, click
        ui.click_element_with_pos = lambda box: (original_click_pos(box) if ui.page == "input"
                                                 else engine.click_element_with_pos(box))
        ui.check_screen = lambda target: (original_check(target) if target == "redemption"
                                          else manager.check_screen(target))
        ui.wait_for_screen_change = manager.wait_for_screen_change
        return config, ui, state, game, mail, logger

    return build


@pytest.mark.parametrize("fault, first_taps", [
    ("none", 1), ("ignored", 2), ("rejected", 2), ("late", 1),
    ("frame", 1), ("ocr", 1), ("button", 1), ("ack-error", 1),
])
def test_success_close_recovers_without_resubmitting_and_continues(closing, fault, first_taps):
    config, ui, state, game, mail, _ = closing(fault)
    assert redemption.Redemption.start() is True
    assert config.already_used_codes == ["CODE1", "CODE2"]
    assert ui.pastes == ui.submits == [0, 1]
    assert game.copy.call_count == 2 and mail.call_count == 1
    assert [index for index, _ in state.taps].count(0) == first_taps
    assert [index for index, _ in state.taps].count(1) == 1
    if first_taps > 1:
        assert state.taps[1][1] - state.taps[0][1] >= 2


@pytest.mark.parametrize("fault, attempts", [
    ("persistent", 3), ("unreadable", 0), ("changed-dialog", 1),
    ("deadline-ocr", 0), ("deadline-match", 0), ("deadline-dispatch", 0),
])
def test_success_close_is_bounded_and_preserves_confirmed_result(closing, fault, attempts):
    config, ui, state, game, mail, logger = closing(fault)
    assert redemption.Redemption.start() is False
    assert config.already_used_codes == ["CODE1"]
    assert ui.pastes == ui.submits == [0]
    assert game.copy.call_count == 1 and not mail.called
    assert len(state.taps) == attempts and state.now < 30
    assert any("已保存" in args[0] for args, _ in logger.error.call_args_list)


@pytest.mark.parametrize("fault, attempts", [("stop", 1), ("stop-ocr", 0), ("stop-dispatch", 0)])
def test_success_close_stop_sends_no_more_input(closing, fault, attempts):
    config, ui, state, game, mail, _ = closing(fault)
    with pytest.raises(RunStopRequested):
        redemption.Redemption.start()
    assert config.already_used_codes == ["CODE1"]
    assert ui.pastes == ui.submits == [0] and len(state.taps) == attempts
    assert game.copy.call_count == 1 and not mail.called


def test_success_close_uses_the_enclosing_operation_deadline(closing):
    config, ui, state, _, _, _ = closing("persistent")
    with limit_input_deadline(4.0):
        assert redemption.Redemption.start() is False
    assert config.already_used_codes == ["CODE1"] and ui.submits == [0]
    assert len(state.taps) == 2 and state.now == pytest.approx(4.0)
    assert all(at < 4.0 for _, at in state.taps)


def test_automatic_redemption_reports_last_dialog_failure(closing, monkeypatch):
    config, ui, state, _, _, _ = closing("persistent")
    monkeypatch.setattr(redemption, "valid_codes_for_server", lambda _: ["CODE1"])
    assert redemption.Redemption.get() is False
    assert config.already_used_codes == ["CODE1"] and ui.submits == [0]
    assert len(state.taps) == 3
