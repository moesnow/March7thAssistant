"""截图重试时限仅作用于当前上下文，普通任务仍按原策略重试。"""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest


@pytest.fixture
def capture(monkeypatch):
    import module.automation.automation as module

    automation = object.__new__(module.Automation)
    automation.window_title = "test-game"
    automation.logger = Mock()
    monkeypatch.setattr(automation, "_is_debug_enabled", lambda: False)
    clock = SimpleNamespace(now=0.0)
    sleep = Mock(side_effect=lambda seconds: setattr(clock, "now", clock.now + seconds))
    monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=lambda: clock.now, sleep=sleep))
    screenshot = Mock()
    monkeypatch.setattr(module.Screenshot, "take_screenshot", screenshot)
    return SimpleNamespace(
        module=module, automation=automation, clock=clock,
        sleep=sleep, screenshot=screenshot, result=("image", (0, 0, 1920, 1080), 1),
    )


@pytest.mark.parametrize("failure", [False, OSError("截图暂时不可用")])
def test_zero_timeout_tries_once_and_restores_default(capture, failure):
    capture.screenshot.side_effect = [failure, False, capture.result]
    with capture.module.screenshot_retry_timeout(0):
        with pytest.raises(RuntimeError, match="截图"):
            capture.automation.take_screenshot()
    capture.sleep.assert_not_called()
    assert capture.screenshot.call_count == 1

    # 离开上下文后，普通任务能等待并重试成功。
    assert capture.automation.take_screenshot() == capture.result
    capture.sleep.assert_called_once_with(1)
    assert capture.screenshot.call_count == 3


def test_default_timeout_still_waits_sixty_seconds(capture):
    capture.screenshot.return_value = False
    with pytest.raises(RuntimeError, match="截图超时"):
        capture.automation.take_screenshot()
    assert capture.clock.now == 60


def test_timeout_contexts_are_nested_and_thread_local(capture):
    from concurrent.futures import ThreadPoolExecutor

    capture.screenshot.return_value = False
    with capture.module.screenshot_retry_timeout(2):
        with capture.module.screenshot_retry_timeout(0):
            with pytest.raises(RuntimeError):
                capture.automation.take_screenshot()
        with pytest.raises(RuntimeError):
            capture.automation.take_screenshot()
        assert capture.clock.now == 2
        # GUI 的单次截图设置不能影响其他线程的正常重试时限。
        with ThreadPoolExecutor(max_workers=1) as pool:
            assert pool.submit(capture.module._screenshot_retry_timeout.get).result() == 60


def test_adb_focus_recovery_grants_single_post_recovery_grace_window(capture, monkeypatch):
    from module.automation.input_base import limit_input_deadline
    from module.game.adb_transport import AdbError

    controller = SimpleNamespace(focus_recovery_epoch=0)
    monkeypatch.setattr(capture.module, "get_control_backend", lambda _cfg: "adb")
    monkeypatch.setattr(capture.module, "get_game_controller", lambda _backend: controller)
    monkeypatch.setattr(capture.module.pause_ctl, "checkpoint", lambda: None)

    calls = []

    def take(*_args, **kwargs):
        calls.append((capture.clock.now, kwargs.get("capture_deadline")))
        if len(calls) == 1:
            # 模拟焦点恢复耗时超过原本 5 秒时限
            capture.clock.now += 6.0
            controller.focus_recovery_epoch += 1
            return False
        if len(calls) == 2:
            capture.clock.now += 1.0
            return capture.result
        return False

    capture.screenshot.side_effect = take
    with capture.module.screenshot_retry_timeout(5):
        assert capture.automation.take_screenshot() == capture.result
    assert len(calls) == 2
    assert calls[1][1] == pytest.approx(6.0 + capture.module._FOCUS_RECOVERY_GRACE_SECONDS)

    # 恢复后若依然无新帧，只顺延一次且受 input_deadline 约束，最终仍抛出 frame_timeout。
    capture.clock.now = 0.0
    controller.focus_recovery_epoch = 0
    attempts = 0

    deadlines = []

    def always_stalled(*_args, **kwargs):
        nonlocal attempts
        attempts += 1
        cap = kwargs.get("capture_deadline")
        deadlines.append(cap)
        if cap is not None and capture.clock.now < cap:
            capture.clock.now += min(2.0, cap - capture.clock.now)
        elif cap is None:
            capture.clock.now += 2.0
        if attempts == 2:
            controller.focus_recovery_epoch += 1
        return False

    capture.screenshot.side_effect = always_stalled
    with limit_input_deadline(7.5), capture.module.screenshot_retry_timeout(3):
        with pytest.raises(AdbError) as error:
            capture.automation.take_screenshot()
    assert error.value.code == "frame_timeout"
    assert max(deadlines) == pytest.approx(7.5)
    assert capture.clock.now == pytest.approx(7.5)

    # timeout=0 单次探测不顺延。
    capture.clock.now = 0.0
    controller.focus_recovery_epoch = 0
    zero_calls = 0

    def zero_probe(*_args, **_kwargs):
        nonlocal zero_calls
        zero_calls += 1
        controller.focus_recovery_epoch += 1
        return False

    capture.screenshot.side_effect = zero_probe
    with capture.module.screenshot_retry_timeout(0):
        with pytest.raises(AdbError) as error:
            capture.automation.take_screenshot()
    assert error.value.code == "frame_timeout"
    assert zero_calls == 1


@pytest.mark.parametrize("focus_attempt", [1, 2])
@pytest.mark.parametrize("op_deadline", [None, 353.5])
def test_focus_recovery_keeps_grace_after_stale_discard(capture, monkeypatch, focus_attempt, op_deadline):
    from module.automation.input_base import limit_input_deadline
    from module.game.adb_transport import AdbError

    controller = SimpleNamespace(focus_recovery_epoch=0, stale_frame_discard_epoch=0)
    monkeypatch.setattr(capture.module, "get_control_backend", lambda _cfg: "adb")
    monkeypatch.setattr(capture.module, "get_game_controller", lambda _backend: controller)
    calls = []

    def take(*_args, **kwargs):
        calls.append(kwargs["capture_deadline"])
        if len(calls) == 1:
            capture.clock.now += 350
            controller.stale_frame_discard_epoch += 1
        if len(calls) == focus_attempt:
            controller.focus_recovery_epoch += 1
        return capture.result if capture.clock.now >= 355 else False

    capture.screenshot.side_effect = take
    with limit_input_deadline(op_deadline), capture.module.screenshot_retry_timeout(5):
        if op_deadline is None:
            assert capture.automation.take_screenshot() == capture.result
            assert capture.clock.now == 355
        else:
            with pytest.raises(AdbError) as error:
                capture.automation.take_screenshot()
            assert error.value.code == "frame_timeout"
            assert capture.clock.now == pytest.approx(op_deadline)
    grace_deadline = 350 + capture.module._FOCUS_RECOVERY_GRACE_SECONDS if op_deadline is None else op_deadline
    assert calls[:focus_attempt] == ([5] if focus_attempt == 1 else [5, 352])
    assert calls[focus_attempt:] and set(calls[focus_attempt:]) == {grace_deadline}


@pytest.mark.parametrize("timeout", [0, .5, 5])
def test_stale_frame_retry_is_a_single_short_attempt(capture, monkeypatch, timeout):
    from module.game.adb_transport import AdbError

    controller = SimpleNamespace(focus_recovery_epoch=0, stale_frame_discard_epoch=0)
    monkeypatch.setattr(capture.module, "get_control_backend", lambda _cfg: "adb")
    monkeypatch.setattr(capture.module, "get_game_controller", lambda _backend: controller)
    calls = []

    def take(*_args, **kwargs):
        calls.append(kwargs["capture_deadline"])
        if len(calls) == 1:
            capture.clock.now += 350
            controller.stale_frame_discard_epoch += 1
        return False

    capture.screenshot.side_effect = take
    with capture.module.screenshot_retry_timeout(timeout), pytest.raises(AdbError) as error:
        capture.automation.take_screenshot()
    assert error.value.code == "frame_timeout"
    assert calls == ([timeout] if timeout == 0 else [timeout, 350 + min(timeout, 2)])
    capture.sleep.assert_not_called()


def test_early_stale_discard_does_not_retry_at_later_timeout(capture, monkeypatch):
    from module.game.adb_transport import AdbError

    controller = SimpleNamespace(stale_frame_discard_epoch=0)
    monkeypatch.setattr(capture.module, "get_control_backend", lambda _cfg: "adb")
    monkeypatch.setattr(capture.module, "get_game_controller", lambda _backend: controller)
    calls = []

    def take(*_args, **kwargs):
        deadline = kwargs["capture_deadline"]
        calls.append(deadline)
        if len(calls) == 1:
            capture.clock.now += 5
            controller.stale_frame_discard_epoch += 1
        else:
            capture.clock.now += min(4, max(0, deadline - capture.clock.now))
        return False

    capture.screenshot.side_effect = take
    with pytest.raises(AdbError) as error:
        capture.automation.take_screenshot()
    assert error.value.code == "frame_timeout"
    assert capture.clock.now == 60
    assert calls == [60] * 12


@pytest.mark.parametrize("epoch", [None, False, "0", Mock()])
def test_stale_retry_requires_an_integer_epoch(capture, monkeypatch, epoch):
    from module.game.adb_transport import AdbError

    controller = SimpleNamespace(stale_frame_discard_epoch=epoch)
    monkeypatch.setattr(capture.module, "get_control_backend", lambda _cfg: "adb")
    monkeypatch.setattr(capture.module, "get_game_controller", lambda _backend: controller)

    def take(*_args, **_kwargs):
        capture.clock.now += 350
        controller.stale_frame_discard_epoch = 1
        return False

    capture.screenshot.side_effect = take
    with capture.module.screenshot_retry_timeout(5), pytest.raises(AdbError):
        capture.automation.take_screenshot()
    capture.screenshot.assert_called_once()
    capture.sleep.assert_not_called()
