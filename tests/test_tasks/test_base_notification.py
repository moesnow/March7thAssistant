"""附带截图失败时仍发出通知，停止和致命会话异常继续上抛。"""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from module.accounts.errors import AccountError
from module.automation.automation import _screenshot_retry_timeout, screenshot_retry_timeout
from module.automation.background_input import GameWindowLost
from module.game.adb_transport import AdbError
from tasks.base import base
from utils.pause import RunStopRequested


def test_fatal_error_dependency_is_loaded_only_after_capture_failure(monkeypatch):
    import builtins
    import importlib.util

    original_import = builtins.__import__
    imports = []

    def track_import(name, *args, **kwargs):
        if name == "tasks.base.task_steps":
            imports.append(name)
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", track_import)
    spec = importlib.util.spec_from_file_location("isolated_base", base.__file__)
    isolated = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(isolated)
    assert imports == []

    isolated.auto = SimpleNamespace(take_screenshot=Mock(return_value=("image", (0, 0, 20, 20), 1)))
    isolated.notif = SimpleNamespace(notify=Mock())
    isolated.log = Mock()
    isolated.Base.send_notification_with_screenshot("读取完成")
    isolated.Base.send_notification_with_screenshot("读取完成", screenshot="provided")
    assert imports == []

    isolated.auto.take_screenshot.side_effect = RuntimeError("截图暂不可用")
    isolated.Base.send_notification_with_screenshot("读取完成")
    assert imports == ["tasks.base.task_steps"]
    assert isolated.notif.notify.call_args.kwargs["image"] is None


@pytest.mark.parametrize("failure", [
    AdbError("frame_timeout", "暂时无帧"), AdbError("frame_clock_unavailable", "帧时钟暂不可用"),
    AdbError("invalid_response", "当前帧无效", frame_only=True),
    RuntimeError("截图暂不可用"), OSError("读取截图失败"),
])
@pytest.mark.parametrize("timeout", [0, 2, 60])
def test_transient_capture_failure_falls_back_to_text_with_bounded_timeout(monkeypatch, failure, timeout):
    observed = []

    def capture():
        observed.append(_screenshot_retry_timeout.get())
        raise failure

    notify = Mock()
    logger = Mock()
    monkeypatch.setattr(base, "auto", SimpleNamespace(take_screenshot=capture))
    monkeypatch.setattr(base, "log", logger)
    monkeypatch.setattr(base.notif, "notify", notify)
    with screenshot_retry_timeout(timeout):
        base.Base.send_notification_with_screenshot("已保留读取结果")
        assert _screenshot_retry_timeout.get() == timeout
    assert observed == [min(timeout, 5)]
    notify.assert_called_once_with(content="已保留读取结果", image=None, level=base.NotificationLevel.ERROR)
    logger.warning.assert_called_once()


@pytest.mark.parametrize("failure", [
    RunStopRequested(), AdbError("disconnected", "设备已断开"), AdbError("game_exited", "游戏已退出"),
    AdbError("manual_action_required", "需要手动操作"), GameWindowLost("游戏窗口已丢失"),
    AccountError("account_mismatch", "账号异常"),
])
def test_stop_and_fatal_session_errors_are_propagated(monkeypatch, failure):
    monkeypatch.setattr(base, "auto", SimpleNamespace(take_screenshot=Mock(side_effect=failure)))
    notify = Mock()
    monkeypatch.setattr(base.notif, "notify", notify)
    with screenshot_retry_timeout(2), pytest.raises(type(failure)) as error:
        base.Base.send_notification_with_screenshot("读取失败")
    assert error.value is failure
    assert _screenshot_retry_timeout.get() == 60
    notify.assert_not_called()


def test_provided_screenshot_does_not_capture_again(monkeypatch):
    capture, notify = Mock(), Mock()
    monkeypatch.setattr(base, "auto", SimpleNamespace(take_screenshot=capture))
    monkeypatch.setattr(base.notif, "notify", notify)
    image = object()
    base.Base.send_notification_with_screenshot("读取失败", screenshot=image)
    capture.assert_not_called()
    notify.assert_called_once_with(content="读取失败", image=image, level=base.NotificationLevel.ERROR)
