# coding:utf-8
"""module/automation 卡点插桩测试：暂停期间停止发出输入、读取入口停在卡点。"""
import sys
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from module.automation.automation import Automation
from utils import pause as pause_mod
from utils.pause import PauseController, RunStopRequested


class _Boom(Exception):
    """哨兵异常：证明调用停在卡点（尚未执行方法体）。"""


class _BlockingController:
    """可手动控制暂停/恢复的卡点桩。"""

    def __init__(self):
        self.resume = threading.Event()
        self.resume.set()
        self.checkpoint_calls = 0

    def checkpoint(self):
        self.checkpoint_calls += 1
        self.resume.wait()


@pytest.fixture
def blocking_controller(monkeypatch):
    ctl = _BlockingController()
    monkeypatch.setattr(pause_mod, "pause_ctl", ctl)
    return ctl


@pytest.fixture
def automation(monkeypatch, blocking_controller):
    events = []

    def record(name):
        def _call(*args, **kwargs):
            events.append((name,) + args)
        return _call

    handler = SimpleNamespace(**{
        name: record(name)
        for name in (
            "mouse_click", "mouse_down", "mouse_up", "mouse_move", "mouse_park", "mouse_drag",
            "mouse_scroll", "press_key", "press_key_down", "press_key_up",
            "secretly_press_key", "press_mouse", "secretly_write",
        )
    })
    monkeypatch.setattr(
        "module.automation.automation.get_game_controller",
        lambda: SimpleNamespace(get_input_handler=lambda: handler),
    )
    auto = object.__new__(Automation)
    auto._init_input()
    return auto, events


def test_input_blocked_while_paused_and_resumes(automation, blocking_controller):
    auto, events = automation
    blocking_controller.resume.clear()

    done = []

    def worker():
        auto.press_key("x")
        done.append(1)

    t = threading.Thread(target=worker)
    t.start()
    time.sleep(0.3)
    assert done == []
    assert events == []  # 输入尚未发出

    blocking_controller.resume.set()
    t.join(timeout=5)
    assert done == [1]
    assert events == [("press_key", "x")]


@pytest.mark.parametrize(("backend", "profile"), [("invalid", "pc_1080"), ("local", "invalid")])
def test_invalid_connection_allows_initialization_but_not_input(automation, monkeypatch, backend, profile):
    from module.config.platform import InvalidGameConnection

    _, events = automation
    config = SimpleNamespace(control_backend=backend, ui_profile=profile)
    monkeypatch.setattr("module.automation.automation.cfg", config)
    auto = object.__new__(Automation)
    auto.__init__("test")
    assert auto.input_handler is None
    with pytest.raises(InvalidGameConnection):
        auto.mouse_click(1, 2)
    assert not events

    config.control_backend, config.ui_profile = "local", "pc_1080"
    auto.mouse_click(1, 2)
    assert events == [("mouse_click", 1, 2)]


def test_all_input_aliases_go_through_checkpoint(automation, blocking_controller):
    auto, events = automation
    blocking_controller.resume.clear()

    def worker():
        auto.mouse_click(1, 2)
        auto.mouse_drag(0, 0, 5, 5, 0.1)

    t = threading.Thread(target=worker)
    t.start()
    time.sleep(0.3)
    assert events == []
    blocking_controller.resume.set()
    t.join(timeout=5)
    assert events == [("mouse_click", 1, 2), ("mouse_drag", 0, 0, 5, 5, 0.1)]
    assert blocking_controller.checkpoint_calls >= 2


@pytest.mark.skipif(sys.platform != "win32", reason="本地输入后端仅在 Windows 使用")
def test_local_secret_typing_releases_the_current_key_and_stops_before_the_next(monkeypatch):
    import win32api
    from module.automation import local_input

    monkeypatch.setattr(win32api, "GetKeyState", lambda _: 0)
    controller = PauseController()
    controller._enabled = True
    controller._resume_event.set()
    monkeypatch.setattr(local_input, "pause_ctl", controller)
    events = []

    def down(key):
        events.append(("down", key))
        controller.request_stop()

    def up(key):
        events.append(("up", key))

    platform = local_input.pyautogui.platformModule
    monkeypatch.setattr(platform, "_keyDown", down)
    monkeypatch.setattr(platform, "_keyUp", up)
    backend = local_input.LocalInput(Mock())

    with pytest.raises(RunStopRequested):
        backend.secretly_write("abcdef", interval=0)

    assert events == [("down", "a"), ("up", "a")]


@pytest.mark.skipif(sys.platform != "win32", reason="本地输入后端仅在 Windows 使用")
def test_local_key_press_reports_dispatch_failure(monkeypatch):
    from module.automation import local_input

    down, up = Mock(), Mock()
    monkeypatch.setattr(local_input.pyautogui, "keyDown", down)
    monkeypatch.setattr(local_input.pyautogui, "keyUp", up)
    backend = local_input.LocalInput(Mock())

    assert backend.press_key("esc", wait_time=0) is True
    up.assert_called_once_with("esc")
    down.side_effect = RuntimeError("输入不可用")
    assert backend.press_key("esc", wait_time=0) is False
    up.assert_called_once_with("esc")


def test_cdp_key_press_reports_dispatch_failure(monkeypatch):
    from module.automation.cdp_input import CdpInput

    backend = CdpInput(Mock(), Mock())
    dispatched = Mock(return_value=True)
    monkeypatch.setattr(backend, "_dispatch_key_event", dispatched)

    assert backend.press_key("esc", wait_time=0) is True
    assert [call.args for call in dispatched.call_args_list] == [("esc", "keyDown"), ("esc", "keyUp")]
    dispatched.reset_mock()
    dispatched.side_effect = RuntimeError("浏览器连接中断")
    assert backend.press_key("esc", wait_time=0) is False
    dispatched.assert_called_once_with("esc", "keyDown")


@pytest.mark.skipif(sys.platform != "win32", reason="本地输入后端仅在 Windows 使用")
@pytest.mark.parametrize("expired", [True, False])
def test_currency_wars_local_recovery_input_marks_actual_dispatch(monkeypatch, expired):
    from module.automation import local_input
    from module.automation.background_input import input_wait_limit
    from tasks.weekly import currency_wars

    now = [2.0 if expired else 0.0]
    pressed = Mock(side_effect=TimeoutError("输入回执超时"))
    clicked = Mock(side_effect=TimeoutError("输入回执超时"))

    def move(*_):
        if expired:
            now[0] = 2.0

    moved = Mock(side_effect=move)
    released = Mock()
    monkeypatch.setattr(local_input.pyautogui, "keyDown", pressed)
    monkeypatch.setattr(local_input.pyautogui, "mouseDown", clicked)
    monkeypatch.setattr(local_input.pyautogui, "moveTo", moved)
    monkeypatch.setattr(local_input.pyautogui, "mouseUp", released)
    monkeypatch.setattr(local_input, "time", SimpleNamespace(monotonic=lambda: now[0]))
    backend = local_input.LocalInput(Mock())
    monkeypatch.setattr(currency_wars, "auto", SimpleNamespace(input_handler=backend))
    war = currency_wars.CurrencyWars()
    mark_sent, mark_operation = Mock(), Mock()

    with input_wait_limit(1, deadline=1.0):
        assert war._dispatch_input(backend.press_key, "esc", mark_sent=mark_sent,
                                   before_input=mark_operation) is False
        assert war._dispatch_input(backend.mouse_down, 770, 743, mark_sent=mark_sent,
                                   before_input=mark_operation) is False
    assert pressed.call_count == clicked.call_count == (0 if expired else 1)
    assert mark_sent.call_count == mark_operation.call_count == (0 if expired else 2)

    now[0] = 0.0
    mark_sent.reset_mock()
    mark_operation.reset_mock()
    with input_wait_limit(1, deadline=1.0):
        if expired:
            assert war._dispatch_input(backend.mouse_drag, 10, 20, 30, 40, mark_sent=mark_sent,
                                       before_input=mark_operation) is False
        else:
            with pytest.raises(TimeoutError, match="输入回执超时"):
                war._dispatch_input(backend.mouse_drag, 10, 20, 30, 40, mark_sent=mark_sent,
                                    before_input=mark_operation)
    moved.assert_called_once_with(10, 20)
    assert clicked.call_count == (0 if expired else 2)
    assert released.call_count == mark_sent.call_count == mark_operation.call_count == (0 if expired else 1)


@pytest.mark.parametrize("expired", [True, False])
def test_currency_wars_cdp_recovery_input_marks_actual_dispatch_after_focus(monkeypatch, expired):
    from module.automation import cdp_input
    from module.automation.background_input import input_wait_limit
    from tasks.weekly import currency_wars

    now = [0.0]
    events = []

    def dispatch(_, payload):
        events.append(payload["type"])
        if payload["type"] == "mouseMoved" and expired:
            now[0] = 2.0
        if payload["type"] in {"keyDown", "mousePressed"}:
            raise TimeoutError("输入回执超时")

    monkeypatch.setattr(cdp_input, "time", SimpleNamespace(monotonic=lambda: now[0], sleep=lambda _: None))
    backend = cdp_input.CdpInput(SimpleNamespace(execute_cdp_cmd=dispatch), Mock())
    monkeypatch.setattr(currency_wars, "auto", SimpleNamespace(input_handler=backend))
    war = currency_wars.CurrencyWars()
    mark_sent, mark_operation = Mock(), Mock()
    with input_wait_limit(1, deadline=1.0):
        assert war._dispatch_input(backend.press_key, "esc", wait_time=0, mark_sent=mark_sent,
                                   before_input=mark_operation) is False
        assert war._dispatch_input(backend.mouse_down, 770, 743, mark_sent=mark_sent,
                                   before_input=mark_operation) is False
    assert events == (["mouseMoved"] if expired else ["mouseMoved", "keyDown", "mousePressed", "mouseReleased"])
    assert mark_sent.call_count == mark_operation.call_count == (0 if expired else 2)

    now[0] = 0.0
    events.clear()
    mark_sent.reset_mock()
    mark_operation.reset_mock()
    with input_wait_limit(1, deadline=1.0):
        if expired:
            assert war._dispatch_input(backend.mouse_drag, 10, 20, 30, 40, mark_sent=mark_sent,
                                       before_input=mark_operation) is False
        else:
            with pytest.raises(TimeoutError, match="输入回执超时"):
                war._dispatch_input(backend.mouse_drag, 10, 20, 30, 40, mark_sent=mark_sent,
                                    before_input=mark_operation)
    assert events == (["mouseMoved"] if expired else ["mouseMoved", "mousePressed", "mouseReleased"])
    assert mark_sent.call_count == mark_operation.call_count == (0 if expired else 1)


@pytest.mark.parametrize("failure", ["expired", "no_driver", "lost_receipt", "lost_release_receipt"])
def test_currency_wars_cdp_click_releases_only_after_mouse_press_attempt(monkeypatch, failure):
    from module.automation import cdp_input
    from module.automation.background_input import input_wait_limit
    from module.game.cloud import CloudGameController
    from tasks.weekly import currency_wars

    events = []

    def dispatch(_, payload):
        events.append(payload["type"])
        if (payload["type"], failure) in (
            ("mousePressed", "lost_receipt"), ("mouseReleased", "lost_release_receipt"),
        ):
            raise TimeoutError("鼠标输入回执超时")

    driver = None if failure == "no_driver" else SimpleNamespace(execute_cdp_cmd=dispatch)
    cloud_game = SimpleNamespace(driver=driver)
    cloud_game.execute_cdp_cmd = Mock(side_effect=lambda *args: CloudGameController.execute_cdp_cmd(cloud_game, *args))
    backend = cdp_input.CdpInput(cloud_game, Mock())
    now = 2.0 if failure == "expired" else 0.0
    monkeypatch.setattr(cdp_input, "time", SimpleNamespace(monotonic=lambda: now))
    monkeypatch.setattr(currency_wars, "auto", SimpleNamespace(input_handler=backend))
    war = currency_wars.CurrencyWars()
    mark_sent, mark_operation = Mock(), Mock()
    attempted = failure in ("lost_receipt", "lost_release_receipt")
    with input_wait_limit(1, deadline=1.0):
        assert war._dispatch_input(backend.mouse_click, 770, 743, mark_sent=mark_sent,
                                   before_input=mark_operation) is (None if attempted else False)
    assert events == (["mousePressed", "mouseReleased"] if attempted else [])
    assert cloud_game.execute_cdp_cmd.call_count == (2 if attempted else 0)
    assert mark_sent.call_count == mark_operation.call_count == int(attempted)


@pytest.mark.parametrize("entry", ["power", "workflow"])
def test_unobserved_cdp_release_timeout_keeps_ordinary_click_contract(monkeypatch, entry):
    import module.workflow as workflow
    from module.automation.cdp_input import CdpInput
    from tasks.power import instance

    events = []

    def dispatch(_, payload):
        event = payload["type"]
        events.append(event)
        if event == "mouseReleased":
            raise TimeoutError("浏览器已释放鼠标，回执超时")

    auto = object.__new__(Automation)
    auto.input_handler = CdpInput(SimpleNamespace(execute_cdp_cmd=dispatch), Mock())
    auto.mouse_click = auto.input_handler.mouse_click
    auto.find_element = Mock(return_value=(770, 743))
    auto.calculate_click_position = Mock(return_value=(770, 743))

    if entry == "power":
        monkeypatch.setattr(instance, "auto", auto)
        instance.Instance.start_instance_again()
    else:
        monkeypatch.setattr(workflow, "auto", auto)
        runner = workflow.WorkflowRunner()
        assert runner._click_text({
            "text": "确认", "click_action": "press_and_release", "max_retries": 1, "include": False,
        })

    assert events == ["mousePressed", "mouseReleased"]


GUARDED_METHODS = [
    "take_screenshot",
    "find_element",
    "find_image_element",
    "find_text_element",
    "find_hsv_element",
    "find_yolo_element",
    "find_image_with_multiple_targets",
    "find_yolo_with_multiple_targets",
    "find_min_distance_text_element",
    "get_single_line_text",
    "is_rgb_ratio_above_threshold",
]


@pytest.mark.parametrize("method_name", GUARDED_METHODS)
def test_read_entrypoints_hit_checkpoint_before_body(monkeypatch, method_name):
    """读取类入口先经过卡点：卡点阻塞时方法体（截图/OCR）不会执行。"""

    class _RaisingController:
        def checkpoint(self):
            raise _Boom()

    monkeypatch.setattr(pause_mod, "pause_ctl", _RaisingController())
    method = getattr(Automation, method_name)
    with pytest.raises(_Boom):
        method(SimpleNamespace())  # 传入假 self；卡点在方法体执行前触发


def test_pure_calculation_methods_are_not_guarded(monkeypatch):
    """纯计算方法不插桩，暂停功能对它们零影响。"""

    class _RaisingController:
        def checkpoint(self):
            raise _Boom()

    monkeypatch.setattr(pause_mod, "pause_ctl", _RaisingController())
    auto = object.__new__(Automation)
    # 纯计算：((left, top), (right, bottom)) -> 中心点
    assert auto.calculate_click_position(((10, 20), (30, 40))) == (20, 30)


def test_click_element_drops_stale_coordinates_after_long_single_ocr(monkeypatch):
    """单次 OCR 卡顿超过阈值时，放弃使用陈旧截图的坐标盲点。"""
    from module.automation import automation as auto_mod

    now = [100.0]
    monkeypatch.setattr(auto_mod.time, "monotonic", lambda: now[0])
    auto = object.__new__(Automation)
    auto.logger = Mock()
    auto._last_screenshot_at = None
    auto.click_element_with_pos = Mock(return_value=True)

    def slow_find(*args, **kwargs):
        auto._last_screenshot_at = now[0]
        now[0] += auto_mod._STALE_CLICK_SCREENSHOT_AGE + 5.0  # 模拟单次 OCR 卡顿 20s
        return ((10, 20), (30, 40))

    auto.find_element = slow_find
    assert auto.click_element("拟造花萼（金）", "text", take_screenshot=True) is False
    auto.click_element_with_pos.assert_not_called()
    auto.logger.warning.assert_called_once()


@pytest.mark.parametrize("ocr_elapsed", [15.0, 20.0])
def test_click_element_rejects_stale_ocr_when_capture_timestamps_share_a_tick(monkeypatch, ocr_elapsed):
    from module.automation import automation as auto_mod

    now = [100.0]
    monkeypatch.setattr(auto_mod, "time", SimpleNamespace(monotonic=lambda: now[0]))
    monkeypatch.setattr(auto_mod, "get_control_backend", lambda _: "local")
    monkeypatch.setattr(auto_mod.Screenshot, "take_screenshot", Mock(return_value=(object(), (0, 0), 1)))
    auto = object.__new__(Automation)
    auto.window_title = "game"
    auto.logger = Mock()
    auto._is_debug_enabled = lambda: False
    auto._last_screenshot_at = now[0]
    auto._screenshot_seq = 1
    auto.click_element_with_pos = Mock(return_value=True)

    def find(*_args, **_kwargs):
        auto.take_screenshot()
        now[0] += ocr_elapsed
        return ((10, 20), (30, 40))

    auto.find_element = Mock(side_effect=find)
    assert auto.click_element("确认", "text") is False
    assert auto._last_screenshot_at == 100.0
    assert auto._screenshot_seq == 2
    assert auto.last_click_status == "stale_screenshot"
    auto.find_element.assert_called_once()
    auto.click_element_with_pos.assert_not_called()


def test_click_element_stops_when_stale_refresh_no_longer_finds_the_target(monkeypatch):
    from module.automation import automation as auto_mod

    now = [100.0]
    clock = SimpleNamespace(monotonic=lambda: now[0], sleep=lambda seconds: now.__setitem__(0, now[0] + seconds))
    monkeypatch.setattr(auto_mod, "time", clock)
    auto = object.__new__(Automation)
    auto.logger = Mock()
    auto._last_screenshot_at = None
    auto.click_element_with_pos = Mock(return_value=True)

    def find(*_args, **_kwargs):
        auto._last_screenshot_at = now[0]
        first = auto.find_element.call_count == 1
        now[0] += 16 if first else 0.1
        return ((10, 20), (30, 40)) if first else None

    auto.find_element = Mock(side_effect=find)
    assert auto.click_element("确认", "text", max_retries=9) is False
    assert auto.last_click_status == "not_found"
    assert auto.find_element.call_count == 2
    auto.click_element_with_pos.assert_not_called()


def test_click_element_allows_multi_retry_when_final_screenshot_is_fresh(monkeypatch):
    """多次重试总耗时虽超阈值，但最终命中的那次截图是新鲜的，不能误判为过期。"""
    from module.automation import automation as auto_mod

    now = [100.0]
    monkeypatch.setattr(auto_mod.time, "monotonic", lambda: now[0])
    auto = object.__new__(Automation)
    auto.logger = Mock()
    auto._last_screenshot_at = None
    auto.click_element_with_pos = Mock(return_value=True)

    def multi_retry_find(*args, **kwargs):
        for _ in range(8):
            auto._last_screenshot_at = now[0]
            now[0] += 2.5  # 模拟 8 次重试共 20s，最后一次截图后只花 0.3s 识别
        auto._last_screenshot_at = now[0]
        now[0] += 0.3
        return ((10, 20), (30, 40))

    auto.find_element = multi_retry_find
    assert auto.click_element("确认", "text", max_retries=9, take_screenshot=True) is True
    auto.click_element_with_pos.assert_called_once()
    auto.logger.warning.assert_not_called()


@pytest.mark.parametrize("max_retries, stale, found, expected_calls, status", [
    (1, 1, True, 1, "stale_screenshot"),
    (2, 1, True, 2, "clicked"),
    (9, 2, True, 3, "clicked"),
    (9, 3, True, 3, "stale_screenshot"),
    (9, 0, True, 1, "clicked"),
    (9, 0, False, 1, "not_found"),
])
def test_click_element_refreshes_only_stale_hits_with_a_bounded_budget(
        monkeypatch, max_retries, stale, found, expected_calls, status):
    from module.automation import automation as auto_mod

    now = [100.0]
    clock = SimpleNamespace(monotonic=lambda: now[0], sleep=lambda seconds: now.__setitem__(0, now[0] + seconds))
    monkeypatch.setattr(auto_mod, "time", clock)
    auto = object.__new__(Automation)
    auto.logger = Mock()
    auto._last_screenshot_at = None
    calls = []

    def find(*args, **kwargs):
        calls.append((args, kwargs))
        auto._last_screenshot_at = now[0]
        now[0] += 16 if len(calls) <= stale else 0.1
        return ((10, 20), (30, 40)) if found else None

    auto.find_element = find
    auto.click_element_with_pos = Mock(return_value=True)
    assert auto.click_element("确认", "text", max_retries=max_retries, retry_delay=0.2) is (status == "clicked")
    assert auto.last_click_status == status
    assert len(calls) == expected_calls
    assert calls[0][0][3] == max_retries
    assert all(args[3] == 1 for args, _ in calls[1:])
    assert auto.click_element_with_pos.call_count == int(status == "clicked")


@pytest.mark.parametrize("fault", ["deadline-first", "deadline-refresh", "stop-first", "stop-refresh", "dispatch-failed"])
def test_click_element_checks_stop_and_deadline_after_each_identification(monkeypatch, fault):
    from module.automation import automation as auto_mod
    from module.automation.input_base import limit_input_deadline

    now = [100.0]
    stopped = [False]
    calls = []

    def checkpoint():
        if stopped[0]:
            raise RunStopRequested()

    def sleep(seconds):
        now[0] += seconds

    monkeypatch.setattr(auto_mod, "time", SimpleNamespace(monotonic=lambda: now[0], sleep=sleep))
    monkeypatch.setattr(auto_mod.pause_ctl, "checkpoint", checkpoint)
    auto = object.__new__(Automation)
    auto.logger = Mock()
    auto._last_screenshot_at = None

    def find(*args, **_kwargs):
        calls.append(args)
        auto._last_screenshot_at = now[0]
        refresh = len(calls) > 1
        if fault != "dispatch-failed":
            now[0] += 16
        if fault == ("stop-refresh" if refresh else "stop-first"):
            stopped[0] = True
        if fault == "deadline-refresh" and refresh:
            now[0] += 50
        return ((10, 20), (30, 40))

    auto.find_element = find
    auto.click_element_with_pos = Mock(return_value=False)
    with limit_input_deadline(110 if fault == "deadline-first" else 150):
        if fault.startswith("stop"):
            with pytest.raises(RunStopRequested):
                auto.click_element("确认", "text", max_retries=8)
        else:
            assert auto.click_element("确认", "text", max_retries=8) is False
            assert auto.last_click_status == ("dispatch_failed" if fault == "dispatch-failed" else "deadline_reached")
    assert auto.click_element_with_pos.call_count == int(fault == "dispatch-failed")
    assert len(calls) == (2 if fault.endswith("refresh") else 1)
