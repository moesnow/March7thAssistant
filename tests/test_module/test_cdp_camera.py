"""云游戏相对转向的输入预算、失败回执和停止处理。"""

import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from module.automation import cdp_input
from module.automation.input_base import limit_input_deadline, observe_input_dispatch
from utils.pause import RunStopRequested


@pytest.fixture
def camera(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(cdp_input, "time", SimpleNamespace(monotonic=lambda: now[0], time=lambda: 1000.0))
    control = SimpleNamespace(check_stop=Mock())
    monkeypatch.setattr(cdp_input, "pause_ctl", control)
    client = SimpleNamespace(timeout=120)
    cloud = SimpleNamespace(
        driver=SimpleNamespace(command_executor=SimpleNamespace(_client_config=client)),
        is_headless=Mock(return_value=False),
        execute_cdp_cmd=Mock(return_value={"result": {"value": True}}),
    )
    handler = cdp_input.CdpInput(cloud, Mock())
    return handler, cloud, client, control, now


@pytest.mark.parametrize("headless", [False, True])
def test_relative_camera_preserves_ui_pointer_and_sends_one_bounded_request(camera, headless):
    handler, cloud, client, _, _ = camera
    cloud.is_headless.return_value = headless
    handler.last_x, handler.last_y = 73, 210
    attempted = Mock()
    with observe_input_dispatch(attempted, deadline=102.0):
        assert handler.mouse_move_relative(-80, 0)
    cloud.execute_cdp_cmd.assert_called_once()
    name, args = cloud.execute_cdp_cmd.call_args.args
    assert name == "Runtime.evaluate" and args["awaitPromise"] and args["returnByValue"]
    assert args["expression"].endswith(f"(...{json.dumps([-80.0, 0.0, 1002000.0])})")
    assert (handler.last_x, handler.last_y) == (73, 210)
    attempted.assert_called_once_with(100.0)
    assert client.timeout == 120


@pytest.mark.parametrize("receipt", [{}, {"result": {}}, {"result": {"value": False}},
                                     {"exceptionDetails": {"text": "页面转场"}}])
def test_missing_or_failed_receipt_is_not_reported_as_a_rotation(camera, receipt):
    handler, cloud, client, _, _ = camera
    cloud.execute_cdp_cmd.return_value = receipt
    assert handler.mouse_move_relative(60) is False
    assert cloud.execute_cdp_cmd.call_count == 1 and client.timeout == 120


@pytest.mark.parametrize("fault", ["deadline", "no_driver", "stop"])
def test_camera_never_sends_input_after_deadline_or_stop(camera, fault):
    handler, cloud, _, control, now = camera
    if fault == "deadline":
        now[0] = 102
    elif fault == "no_driver":
        cloud.driver = None
    else:
        control.check_stop.side_effect = RunStopRequested()
    with limit_input_deadline(102):
        if fault == "stop":
            with pytest.raises(RunStopRequested):
                handler.mouse_move_relative(60)
        else:
            assert handler.mouse_move_relative(60) is False
    cloud.execute_cdp_cmd.assert_not_called()


@pytest.mark.parametrize("fault", ["timeout", "stop", "late_receipt"])
def test_camera_limits_transport_and_preserves_user_stop(camera, fault):
    handler, cloud, client, control, now = camera

    def dispatch(name, args):
        assert name == "Runtime.evaluate" and client.timeout == .5
        if fault == "timeout":
            raise TimeoutError("转向回执迟到")
        if fault == "stop":
            control.check_stop.side_effect = RunStopRequested()
        now[0] += .6
        return {"result": {"value": True}}

    cloud.execute_cdp_cmd.side_effect = dispatch
    with limit_input_deadline(100.5):
        if fault == "stop":
            with pytest.raises(RunStopRequested):
                handler.mouse_move_relative(60)
        else:
            assert handler.mouse_move_relative(60) is (fault == "late_receipt")
        if fault == "late_receipt":
            assert handler.mouse_move_relative(60) is False
    assert cloud.execute_cdp_cmd.call_count == 1 and client.timeout == 120


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_camera_rejects_non_finite_movement_before_dispatch(camera, value):
    handler, cloud, _, _, _ = camera
    with pytest.raises(ValueError, match="有限"):
        handler.mouse_move_relative(value)
    cloud.execute_cdp_cmd.assert_not_called()


def test_keyboard_focus_does_not_rotate_the_camera_after_relative_input(camera):
    handler, cloud, _, _, _ = camera
    assert handler.mouse_move_relative(60)
    cloud.execute_cdp_cmd.reset_mock()
    handler.last_x, handler.last_y = 1700, 50
    handler.focus()
    cloud.execute_cdp_cmd.assert_called_once()
    name, args = cloud.execute_cdp_cmd.call_args.args
    assert name == "Runtime.evaluate"
    assert "movementX:0, movementY:0" in args["expression"]


def test_keyboard_focus_recovers_normally_after_page_reload(camera):
    handler, cloud, _, _, _ = camera
    cloud._relative_mouse_active = True
    cloud.execute_cdp_cmd.return_value = {"result": {"value": False}}
    handler.focus()
    assert [call.args[0] for call in cloud.execute_cdp_cmd.call_args_list] == ["Runtime.evaluate", "Input.dispatchMouseEvent"]
    assert cloud._relative_mouse_active is False
