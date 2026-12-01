from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from module.automation.cdp_input import CdpInput
from tests.test_tasks.test_unknowable import runtime
from utils.pause import RunStopRequested


@pytest.mark.parametrize("offset,delta", [(-1000, -240), (-100, -42), (100, 42), (1000, 240)])
def test_cloud_rotation_uses_relative_input_without_switching_desktop(runtime, monkeypatch, offset, delta):
    module, _, _, _, auto = runtime
    monkeypatch.setattr(module, "get_control_backend", lambda _: "cloud")
    controller = Mock()
    monkeypatch.setattr(module, "get_game_controller", controller)
    auto.input_handler.mouse_move_relative = Mock(return_value=True)
    module.UnknowableDomain()._rotate(offset)
    auto.input_handler.mouse_move_relative.assert_called_once_with(delta)
    controller.assert_not_called()


def test_local_rotation_keeps_the_existing_windows_input(runtime, monkeypatch):
    import ctypes
    module, _, _, _, auto = runtime
    controller, moved = Mock(), Mock()
    monkeypatch.setattr(module, "get_game_controller", lambda: controller)
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=SimpleNamespace(mouse_event=moved)), raising=False)
    module.UnknowableDomain()._rotate(-100)
    controller.switch_to_game.assert_called_once_with(force=True)
    moved.assert_called_once_with(0x0001, -42, 0, 0, 0)


@pytest.mark.parametrize("fault", ["capture", "failed_receipt", "late_receipt", "step_deadline", "stop"])
def test_cloud_turn_keeps_the_navigation_budget_and_recovers_locally(runtime, monkeypatch, fault):
    module, clock, _, control, auto = runtime
    from module.automation import cdp_input
    monkeypatch.setattr(cdp_input, "time", SimpleNamespace(monotonic=clock.monotonic, time=lambda: 1000.0))
    monkeypatch.setattr(module, "get_control_backend", lambda _: "cloud")
    cloud = SimpleNamespace(driver=True, is_headless=lambda: False)
    calls = []
    task = module.UnknowableDomain(preserve_run=True)
    task.deadline = clock.now+5

    def dispatch(name, args):
        calls.append(name)
        if fault == "failed_receipt" and len(calls) == 1:
            return {"result": {"value": False}}
        if fault == "late_receipt":
            clock.now = task.deadline
        elif fault == "step_deadline":
            clock.now = task.operation_deadline
        elif fault == "stop":
            control.checkpoint.side_effect = RunStopRequested()
        return {"result": {"value": True}}

    cloud.execute_cdp_cmd = dispatch
    auto.input_handler = CdpInput(cloud, Mock())
    before = clock.now
    with task._operation(2):
        if fault == "failed_receipt":
            with pytest.raises(module.UnknowableError, match="输入未能下发"):
                task._rotate(100)
            task._rotate(50)
            assert len(calls) == 2 and clock.now < before+2
        elif fault == "capture":
            auto.take_screenshot.side_effect = [RuntimeError("短暂漏帧"), None]
            monkeypatch.setattr(module.ui.Frame, "read", lambda image: SimpleNamespace(page="field"))
            assert task._observe().page == "field"
            task._rotate(100)
            assert len(calls) == 1
        else:
            expected = RunStopRequested if fault == "stop" else module.UnknowableTimeout if fault == "late_receipt" else module.UnknowableError
            with pytest.raises(expected):
                task._rotate(100)
            with pytest.raises(expected):
                task._rotate(100)
            assert len(calls) == 1


@pytest.mark.parametrize("system,backend,profile,supported", [
    ("win32", "local", "pc_1080", True),
    ("linux", "local", "pc_1080", False),
    ("win32", "cloud", "pc_1080", True),
    ("linux", "cloud", "pc_1080", True),
    ("darwin", "cloud", "pc_1080", True),
    ("win32", "cloud", "touch_720", False),
    ("win32", "adb", "pc_1080", False),
])
def test_unknowable_cloud_pc_task_support(monkeypatch, system, backend, profile, supported):
    import sys
    from module.config import platform
    from utils.tasks import task_is_supported

    monkeypatch.setattr(sys, "platform", system)
    monkeypatch.setattr(platform, "get_control_backend", lambda _: backend)
    monkeypatch.setattr(platform, "get_ui_profile", lambda _: SimpleNamespace(name=profile))
    assert task_is_supported("unknowable", object()) is supported
    assert task_is_supported("unknowabletemp", object()) is supported


@pytest.mark.parametrize("fault", [None, "capture_once", "failed_receipt_once", "timeout_once", "unavailable", "stop", "deadline"])
def test_cloud_task_entry_navigates_with_real_camera_dispatch_and_bounded_fault_recovery(runtime, monkeypatch, fault):
    from module.automation import cdp_input
    from tests.test_tasks.test_unknowable_alignment_progress import alignment_progress_world
    from tests.test_tasks.test_unknowable import EventHandoffStop

    module, clock, _, _, auto = runtime
    monkeypatch.setattr(cdp_input, "time", SimpleNamespace(monotonic=clock.monotonic, time=lambda: 1000.0))
    task, state = alignment_progress_world(runtime, monkeypatch, delay=.05,
                                          fault=fault if fault in ("capture_once", "stop", "deadline") else None)
    on_turn = task._rotate.side_effect
    task._rotate = module.UnknowableDomain._rotate.__get__(task)
    # 暂离的界面切换由专门的重进用例覆盖，这里模拟已成功恢复原区域的回执。
    task._reenter_area = Mock(side_effect=lambda frame, **kwargs: task._observe())
    monkeypatch.setattr(module, "get_control_backend", lambda _: "cloud")
    calls = []

    def dispatch(name, arguments):
        calls.append(name)
        if len(calls) == 1:
            if fault == "failed_receipt_once":
                return {"result": {"value": False}}
            if fault == "timeout_once":
                raise TimeoutError("短暂未收到转向回执")
        on_turn(0)
        return {"result": {"value": True}}

    cloud = SimpleNamespace(driver=None if fault == "unavailable" else True, execute_cdp_cmd=dispatch)
    auto.input_handler = CdpInput(cloud, Mock())
    auto.input_handler.press_key_up = Mock()
    expected = (RunStopRequested if fault == "stop" else module.UnknowableTimeout if fault == "deadline"
                else module.UnknowableReviewRequired if fault == "unavailable" else EventHandoffStop)
    with pytest.raises(expected):
        task.start(resume=True)
    success = fault in (None, "capture_once", "failed_receipt_once", "timeout_once")
    assert state["advanced"] is success and state["f"] == int(success)
    assert not task.held and not state["bypasses"]
    assert len(calls) <= 10
