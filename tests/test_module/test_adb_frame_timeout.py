"""用真实截图、健康检查和任务入口验证期限边界，不连接设备或发送真实输入。"""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import module.game
import module.automation.automation as automation
import module.automation.screenshot as screenshot
from module.automation.input_base import limit_input_deadline
from module.game import adb
from module.game.adb_transport import AdbError
from tasks.base import list_drag
from tasks.power import team
from utils.pause import RunStopRequested


@pytest.fixture
def frames(monkeypatch):
    state = SimpleNamespace(now=100.0, seq=0, delay=0.05, missing=False, calls=0)
    clock = SimpleNamespace(monotonic=lambda: state.now)
    clock.sleep = Mock(side_effect=lambda seconds: setattr(state, "now", state.now + seconds))
    for target in (adb, automation, list_drag, team):
        monkeypatch.setattr(target, "time", clock)
    controller = adb.AdbGameController(SimpleNamespace(), logger=Mock())
    controller._display_id = controller._game_display_id = 42
    controller._watching = True
    controller._environment = SimpleNamespace(sdk=35)
    controller._poll_events = Mock()
    controller.frame_health_snapshot = Mock(return_value=None)

    def request(command, **params):
        assert command == "frame", "离线回归不允许实际派发输入"
        state.calls += 1
        assert state.calls <= 100, "离线回归必须有界结束"
        state.now += state.delay
        if state.missing:
            raise AdbError("timeout", "暂时无帧")
        state.seq += 1
        pixels = params["crop"]
        return {"seq": state.seq, "display_id": 42, "crop": pixels, "encoding": "rgb"}, b"\x50\x90\xc0" * (pixels[2] * pixels[3])

    controller._service = SimpleNamespace(
        client=SimpleNamespace(hello={"features": ["display_focus_recovery", "auto_wake"]}),
        request=Mock(side_effect=request),
    )
    auto = object.__new__(automation.Automation)
    auto.window_title = "离线回归"
    auto.logger = Mock()
    auto._is_debug_enabled = lambda: False
    monkeypatch.setattr(automation, "get_control_backend", lambda _: "adb")
    monkeypatch.setattr(screenshot, "get_control_backend", lambda _: "adb")
    monkeypatch.setattr(automation, "get_game_controller", lambda _: controller)
    monkeypatch.setattr(module.game, "get_game_controller", lambda _: controller)
    state.checkpoint = Mock()
    monkeypatch.setattr(automation.pause_ctl, "checkpoint", state.checkpoint)
    state.controller, state.auto, state.clock = controller, auto, clock
    return state


@pytest.mark.parametrize("expires_during_capture", [False, True])
def test_expired_input_budget_keeps_healthy_frames_but_blocks_recovery_and_input(frames, expires_during_capture):
    controller = frames.controller
    controller.recover_display_focus = Mock()
    deadline = frames.now + (0.025 if expires_during_capture else -1)
    with limit_input_deadline(deadline):
        for expected_seq in range(1, 4):
            assert frames.auto.take_screenshot()
            assert controller.frame_sequence == expected_seq
        assert controller.send_input("tap", x=10, y=10) is False
    assert frames.calls == 3
    assert frames.now == pytest.approx(100.15)
    assert controller.stale_frame_discard_epoch == 0
    controller.frame_health_snapshot.assert_not_called()
    controller.recover_display_focus.assert_not_called()
    frames.clock.sleep.assert_not_called()


@pytest.mark.parametrize("failure", ["health_deadline", "new_boundary", "display_unavailable", "asleep", "no_frame"])
@pytest.mark.parametrize("pause_seconds", [0, 15, 350])
def test_health_check_rejects_genuinely_unusable_frames(frames, failure, pause_seconds):
    controller = frames.controller

    def check(*_args, **_kwargs):
        if failure == "new_boundary":
            controller._min_seq = controller.frame_sequence + 1
        elif failure == "display_unavailable":
            controller._moving = True
        elif failure == "asleep":
            controller._interactive = False
        frames.now += pause_seconds

    frames.missing = failure == "no_frame"
    controller._frame_health = SimpleNamespace(check=check)
    options = {"health_deadline": frames.now + .025} if failure == "health_deadline" else {}
    assert controller.capture_frame(**options) is False
    assert controller.stale_frame_discard_epoch == 0


@pytest.mark.parametrize("pause_seconds", [15, 350])
@pytest.mark.parametrize("new_boundary", [False, True])
def test_slow_focus_recovery_does_not_count_as_a_stale_frame(frames, pause_seconds, new_boundary):
    controller = frames.controller

    def check(*_args, **_kwargs):
        controller._focus_recovery_epoch += 1
        if new_boundary:
            controller._min_seq = controller.frame_sequence + 1
        frames.now += pause_seconds

    controller._frame_health = SimpleNamespace(check=check)
    assert bool(controller.capture_frame()) is (not new_boundary)
    assert controller.focus_recovery_epoch == 1
    assert controller.stale_frame_discard_epoch == 0


@pytest.mark.parametrize("pause_seconds", [14.999, 15, 350])
def test_health_check_discards_only_frames_made_stale_by_long_pause(frames, pause_seconds):
    frames.controller._frame_health = SimpleNamespace(
        check=lambda *_args, **_kwargs: setattr(frames, "now", frames.now + pause_seconds))
    result = frames.controller.capture_frame()
    assert bool(result) is (pause_seconds < 15)
    assert frames.controller.stale_frame_discard_epoch == int(pause_seconds >= 15)


@pytest.mark.parametrize("pause_stage", ["frame_rpc", "health_check"])
@pytest.mark.parametrize("next_frame", ["healthy", "stalled", "frozen", "stopped"])
def test_frozen_process_gets_exactly_one_immediate_fresh_capture(frames, pause_stage, next_frame):
    controller = frames.controller
    if pause_stage == "frame_rpc":
        frames.delay = 350
    else:
        controller._frame_health = SimpleNamespace(
            check=lambda *_args, **_kwargs: setattr(frames, "now", frames.now + 350))
    checked = 0

    def checkpoint():
        nonlocal checked
        checked += 1
        if frames.calls:
            if next_frame == "stopped":
                raise RunStopRequested()
            frames.delay = 350 if next_frame == "frozen" and pause_stage == "frame_rpc" else .05
            frames.missing = next_frame == "stalled"
            if next_frame != "frozen":
                controller._frame_health = SimpleNamespace(check=lambda *_args, **_kwargs: None)

    frames.checkpoint.side_effect = checkpoint
    with automation.screenshot_retry_timeout(5):
        if next_frame == "healthy":
            assert frames.auto.take_screenshot()
        elif next_frame == "stopped":
            with pytest.raises(RunStopRequested):
                frames.auto.take_screenshot()
        else:
            with pytest.raises(AdbError) as error:
                frames.auto.take_screenshot()
            assert error.value.code == "frame_timeout"
    assert frames.calls == (1 if next_frame == "stopped" else 2)
    assert checked >= 2
    assert controller.stale_frame_discard_epoch == (2 if next_frame == "frozen" else 1)
    frames.clock.sleep.assert_not_called()


def test_zero_timeout_does_not_retry_after_frozen_frame_discard(frames):
    frames.delay = 350
    with automation.screenshot_retry_timeout(0), pytest.raises(AdbError) as error:
        frames.auto.take_screenshot()
    assert error.value.code == "frame_timeout"
    assert frames.calls == frames.controller.stale_frame_discard_epoch == 1


def test_slow_ocr_and_drag_return_team_timeout_through_real_capture_chain(frames):
    auto = frames.auto
    ocr = []

    def recognize():
        frames.now += 3.3
        offset = len(ocr) * 5
        ocr.append(frames.now)
        auto.ocr_result = [([(offset, 0), (offset + 4, 0), (offset + 4, 3), (offset, 3)], ("01", 1.0))]

    auto.perform_ocr = recognize
    auto.calculate_text_position = lambda box, relative: (box[0], box[2])
    auto.drag_mouse = Mock(side_effect=lambda *_args: frames.clock.sleep(.8) or True)
    assert team.select_preset(auto, 10) == "切队等待超时"
    assert 126 <= frames.now < 130
    assert frames.calls == 8
    assert len(ocr) == 7
    auto.drag_mouse.assert_called_once()
    assert frames.controller.stale_frame_discard_epoch == 0


def test_focus_recovery_logs_summary_before_large_evidence(frames):
    controller = frames.controller
    report = {
        "before": {"windows": "很长的系统证据" * 1000, "game_layers": {"Activity": "前图层"}},
        "after": {"windows": "更多系统证据" * 1000, "game_layers": {"SurfaceView": "后图层"}},
        "status": "requested", "attempted": True, "focus_acquired": False,
        "frame_seq_after": 17, "injection": {"down": True, "cancel": True}, "guard_error": None,
    }
    controller._service.request.side_effect = None
    controller._service.request.return_value = {"recovery": report}, b""
    snapshot = {"display_id": 42, "device_ms": 100000, "received_at": frames.now,
                "watchdog": {"task": {"task_id": 7}}, "frame": {"seq": 1}}
    assert controller.recover_display_focus(snapshot, "frame_timeout", frames.now + 15) == "requested"
    lines = [call.args[0] for call in controller.logger.debug.call_args_list]
    summary = lines[0]
    assert summary.startswith("ADB 虚拟屏焦点恢复结果：")
    assert len(summary) < 2000
    for key in ("status", "attempted", "focus_acquired", "frame_seq_after", "injection", "guard_error"):
        assert key in summary[:2000]
    assert any("before windows=" in line for line in lines)
    assert any("after windows=" in line for line in lines)
    assert any("before SurfaceFlinger Activity" in line for line in lines)
    assert any("after SurfaceFlinger SurfaceView" in line for line in lines)
    assert controller.focus_recovery_epoch == 1
    assert controller._min_seq == 2
