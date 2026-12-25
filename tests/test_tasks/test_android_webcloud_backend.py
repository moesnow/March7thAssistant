"""T3 安卓 WebView 云游戏 Python 后端全链路单元测试（使用假 WebCloudHost 与假 TaskRun bridge）。"""

from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
import json
import threading
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

from PIL import Image
import pytest

from module.automation import automation as automation_module
from module.automation.webcloud_input import AndroidWebCloudInput
from module.game import cloud as desktop_cloud
from module.game.android_cloud import AndroidWebCloudController
from module.game import cloud_errors
from module.game.cloud_errors import (
    CloudGameDisconnectedError,
    CloudGameLoginTimeoutError,
    CloudGamePageNotReadyError,
    CloudGamePaidTimeExhaustedError,
    CloudGameProbeUnready,
    CloudGameQueueTimeoutError,
    CloudGameZeroDurationError,
    WEBCLOUD_ERROR_CODES,
    WebCloudError,
)
from tasks.base import task_steps
from utils import pause as pause_mod
from utils.pause import (
    PauseController,
    RunStopRequested,
    STATE_PAUSED,
    STATE_PAUSING,
    STATE_RUNNING,
    STATE_STOPPING,
)


# ==================== 假宿主与假桥接工具 ====================


@dataclass
class FakeFrameResult:
    ok: bool = True
    bytes: bytes | None = None
    format: str = "rgba"
    width: int = 1920
    height: int = 1080
    sourceWidth: int = 1920
    sourceHeight: int = 1080
    frameSeq: int = 1
    elapsedMs: int = 12
    errorCode: str | None = None
    errorMessage: str | None = None


def make_rgba_frame(width=1920, height=1080, color=(40, 120, 200, 255), *, source_size=(1920, 1080), frame_seq=1):
    img = Image.new("RGBA", (width, height), color)
    return FakeFrameResult(
        ok=True,
        bytes=img.tobytes(),
        format="rgba",
        width=width,
        height=height,
        sourceWidth=source_size[0],
        sourceHeight=source_size[1],
        frameSeq=frame_seq,
    )


def make_jpeg_frame(width=1920, height=1080, color=(50, 160, 90), *, source_size=(1920, 1080), frame_seq=2):
    img = Image.new("RGB", (width, height), color)
    bio = BytesIO()
    img.save(bio, format="JPEG", quality=92)
    return FakeFrameResult(
        ok=True,
        bytes=bio.getvalue(),
        format="jpeg",
        width=width,
        height=height,
        sourceWidth=source_size[0],
        sourceHeight=source_size[1],
        frameSeq=frame_seq,
    )


def make_probe(
    *,
    entry_state="signed_in_lobby",
    logged_in=True,
    free_min=120,
    paid_min=0,
    play_card=False,
    wallet_source="pinia",
    queuing=False,
    wait_text=None,
    insufficient_time=False,
    paid_confirm=False,
    compatible_mode_prompt=False,
    disconnected=None,
    browser_unsupported=False,
    has_guide_close=False,
    frame_ready=False,
    connected=None,
    started=None,
    passport_rect=None,
):
    return {
        "ok": True,
        "bridgeVersion": "2026.12.1",
        "entryState": entry_state,
        "loggedIn": logged_in,
        "wallet": {
            "freeMin": free_min,
            "paidMin": paid_min,
            "playCardActive": play_card,
            "source": wallet_source,
        },
        "queue": {
            "queuing": queuing,
            "waitText": wait_text,
        },
        "dialogs": {
            "insufficientTime": insufficient_time,
            "paidTimeConfirm": paid_confirm,
            "compatibleModePrompt": compatible_mode_prompt,
            "disconnected": disconnected,
            "browserUnsupported": browser_unsupported,
            "hasGuideClose": has_guide_close,
        },
        "player": {
            "sourceTag": "CANVAS" if frame_ready else None,
            "width": 1920 if frame_ready else 0,
            "height": 1080 if frame_ready else 0,
            "readyState": None,
            "currentTime": None,
            "frameReady": frame_ready,
            "pcEventLayer": frame_ready,
            "connected": connected,
            "started": started,
            "ready": frame_ready,
            "gameMenu": False,
            "pointer": None,
        },
        "passportRect": passport_rect,
    }


class FakeBridge:
    def __init__(self, cancelled=False, paused=False):
        self.cancelled = cancelled
        self.paused = paused
        self.pause_controller = None
        self.resume_verifier = None
        self.pause_states = []
        self.login_states = []
        self.cloud_states = []

    def isCancelled(self):
        return self.cancelled

    def isPaused(self):
        return self.paused

    def registerPauseController(self, controller, resume_verifier=None):
        self.pause_controller = controller
        self.resume_verifier = resume_verifier

    def onPauseStateChanged(self, state_name):
        self.pause_states.append(state_name)

    def webLoginChanged(self, state_name):
        self.login_states.append(state_name)

    def cloudState(self, stage, progress):
        self.cloud_states.append((stage, progress))


class FakeWebCloudHost:
    """模拟 Kotlin WebCloudHost 全部 13 个方法及可编排的响应序列。"""

    def __init__(self):
        self.host_state = {
            "attached": True,
            "visible": True,
            "url": "https://sr.mihoyo.com/cloud/#/",
            "renderAlive": True,
            "bridgeReady": True,
            "bridgeVersion": "2026.12.1",
            "webviewProvider": "com.google.android.webview",
            "webviewVersion": "156.0.8078.47",
            "networkType": "wifi",
            "viewportMode": "game_1080",
            "paused": False,
        }
        self.ensure_responses = [{"ok": True, "url": "https://sr.mihoyo.com/cloud/#/", "bridgeVersion": "2026.12.1"}]
        self.probe_responses = [make_probe(entry_state="game_running", frame_ready=True, connected=True, started=True)]
        self.frame_responses = [make_rgba_frame()]
        self.eval_handler = None
        self.key_handler = None
        self.mouse_handler = None
        self.relative_handler = None
        self.exit_response = {"ok": True, "disconnected": True}
        self.clipboard_response = {"ok": True}
        self.viewport_response = {"ok": True}
        self.release_response = {"ok": True}

        self.calls = []
        self.eval_scripts = []
        self.key_calls = []
        self.mouse_calls = []
        self.relative_calls = []
        self.capture_calls = []
        self.clipboard_texts = []
        self.viewport_modes = []
        self.release_count = 0
        self.exit_calls = []

    def _pop_or_last(self, seq):
        if len(seq) > 1:
            return seq.pop(0)
        return seq[0]

    def getHostState(self):
        self.calls.append(("getHostState",))
        state = self.host_state() if callable(self.host_state) else self.host_state
        return json.dumps(state, ensure_ascii=False)

    def ensurePageReady(self, url, viewport_mode, timeout_ms):
        self.calls.append(("ensurePageReady", url, viewport_mode, timeout_ms))
        resp = self._pop_or_last(self.ensure_responses)
        return json.dumps(resp, ensure_ascii=False)

    def setViewportMode(self, mode):
        self.calls.append(("setViewportMode", mode))
        self.viewport_modes.append(mode)
        self.host_state["viewportMode"] = mode
        return json.dumps(self.viewport_response, ensure_ascii=False)

    def probePage(self, timeout_ms=4000):
        self.calls.append(("probePage", timeout_ms))
        resp = self._pop_or_last(self.probe_responses)
        if callable(resp):
            resp = resp()
        return json.dumps(resp, ensure_ascii=False)

    def evalScript(self, expression, timeout_ms=5000):
        self.calls.append(("evalScript", expression, timeout_ms))
        self.eval_scripts.append(expression)
        if self.eval_handler is not None:
            resp = self.eval_handler(expression)
            return json.dumps(resp, ensure_ascii=False)
        if "clickEnter" in expression:
            return json.dumps({"ok": True, "value": {"ok": True, "clicked": True}})
        if "selectQueue" in expression:
            return json.dumps({"ok": True, "value": {"ok": True, "clicked": True, "paidTimeConfirmVisible": False}})
        if "dismissOverlays" in expression:
            return json.dumps({"ok": True, "value": {"ok": True, "dismissed": 0, "actions": []}})
        return json.dumps({"ok": True, "value": True})

    def captureFrame(self, fmt, quality, left, top, width, height, prefer_source, timeout_ms):
        self.calls.append(("captureFrame", fmt, quality, left, top, width, height, prefer_source, timeout_ms))
        self.capture_calls.append((fmt, quality, left, top, width, height, prefer_source, timeout_ms))
        resp = self._pop_or_last(self.frame_responses)
        if callable(resp):
            return resp(fmt, quality, left, top, width, height, prefer_source, timeout_ms)
        return resp

    def sendKey(self, key, action, hold_ms, mode, timeout_ms):
        self.calls.append(("sendKey", key, action, hold_ms, mode, timeout_ms))
        self.key_calls.append((key, action, hold_ms, mode, timeout_ms))
        if self.key_handler is not None:
            return json.dumps(self.key_handler(key, action, hold_ms, mode, timeout_ms))
        return json.dumps({"ok": True, "dispatched": True, "mode": mode})

    def sendMouse(self, action, x, y, end_x, end_y, duration_ms, wheel_delta_y, mode, timeout_ms):
        call = (action, x, y, end_x, end_y, duration_ms, wheel_delta_y, mode, timeout_ms)
        self.calls.append(("sendMouse", *call))
        self.mouse_calls.append(call)
        if self.mouse_handler is not None:
            return json.dumps(self.mouse_handler(*call))
        return json.dumps({"ok": True, "dispatched": True, "mode": mode})

    def sendRelativeMove(self, dx, dy, timeout_ms):
        self.calls.append(("sendRelativeMove", dx, dy, timeout_ms))
        self.relative_calls.append((dx, dy, timeout_ms))
        if self.relative_handler is not None:
            return json.dumps(self.relative_handler(dx, dy, timeout_ms))
        return json.dumps({"ok": True, "path": "dom"})

    def releaseAllInputs(self):
        self.calls.append(("releaseAllInputs",))
        self.release_count += 1
        return json.dumps(self.release_response)

    def exitCloudGame(self, timeout_ms=8000):
        self.calls.append(("exitCloudGame", timeout_ms))
        self.exit_calls.append(timeout_ms)
        return json.dumps(self.exit_response)

    def setClipboard(self, text):
        self.calls.append(("setClipboard", text))
        self.clipboard_texts.append(text)
        return json.dumps(self.clipboard_response)

    def flushCookies(self):
        self.calls.append(("flushCookies",))


def make_cfg(**overrides):
    defaults = {
        "script_path": None,
        "cloud_game_use_mobile_data": False,
        "cloud_game_use_paid_time": False,
        "cloud_game_max_queue_time": 60,
        "game_optimization_enable": True,
        "auto_battle_detect_enable": True,
    }
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


@pytest.fixture
def fast_controller(monkeypatch):
    """创建隔离了全局 pause_ctl、缩短轮询延迟的 AndroidWebCloudController 工厂。"""
    local_pause = PauseController()
    monkeypatch.setattr(pause_mod, "pause_ctl", local_pause)
    monkeypatch.setattr("module.game.android_cloud.pause_ctl", local_pause)
    monkeypatch.setattr("module.automation.webcloud_input.pause_ctl", local_pause)

    created = []

    def build(*, cfg_overrides=None, host=None, bridge=None):
        cfg_obj = make_cfg(**(cfg_overrides or {}))
        logger = MagicMock()
        ctl = AndroidWebCloudController(cfg=cfg_obj, logger=logger)
        ctl._poll_interval_s = 0.0
        ctl._queue_poll_interval_s = 0.0
        ctl._wallet_poll_attempts = 3
        ctl._entry_ready_timeout_s = 0.05
        ctl._lobby_leave_timeout_s = 0.05
        ctl._first_frame_timeout_s = 0.05
        host_obj = host if host is not None else FakeWebCloudHost()
        bridge_obj = bridge if bridge is not None else FakeBridge()
        ctl.attach_web_host(host_obj, bridge_obj)
        created.append(ctl)
        return ctl, host_obj, bridge_obj, local_pause

    yield build

    for ctl in created:
        if ctl._pause_active:
            local_pause.stop_in_memory()
            ctl._pause_active = False


# ==================== 1. 共享错误模块与致命错误传播 ====================


def test_cloud_errors_shared_identity_and_webcloud_error_fields():
    assert desktop_cloud.CloudGameLoginTimeoutError is CloudGameLoginTimeoutError
    assert desktop_cloud.CloudGamePageNotReadyError is CloudGamePageNotReadyError
    assert desktop_cloud.CloudGameZeroDurationError is CloudGameZeroDurationError
    assert desktop_cloud.CloudGameQueueTimeoutError is CloudGameQueueTimeoutError
    assert desktop_cloud.CloudGameDisconnectedError is CloudGameDisconnectedError
    assert desktop_cloud.CloudGameProbeUnready is CloudGameProbeUnready
    assert desktop_cloud.CloudGamePaidTimeExhaustedError is CloudGamePaidTimeExhaustedError

    for code in (
        "webview_not_logged_in",
        "webview_unsupported",
        "webview_page_not_ready",
        "webview_no_frame",
        "webview_frame_failed",
        "webview_input_unresponsive",
        "webview_disconnected",
        "webview_compatible_mode_required",
        "webview_render_failed",
        "webview_render_gone",
        "webview_bridge_mismatch",
        "cloud_time_exhausted",
        "cloud_paid_time_disabled",
        "cloud_time_unreadable",
        "cloud_queue_timeout",
        "cloud_mobile_data_disabled",
    ):
        assert code in WEBCLOUD_ERROR_CODES
        err = WebCloudError(code)
        assert isinstance(err, RuntimeError)
        assert err.code == code
        assert str(err)

    custom = WebCloudError("webview_disconnected", "重复登录", detail="duplicate_login")
    assert custom.code == "webview_disconnected"
    assert str(custom) == "重复登录"
    assert custom.detail == "duplicate_login"
    assert WebCloudError in task_steps.FATAL_GAME_ERRORS


def test_webcloud_error_not_swallowed_by_task_steps_or_automation(monkeypatch):
    # 1. task_steps.run_steps 与 optional_reward 直接上抛 WebCloudError
    later = MagicMock()
    with pytest.raises(WebCloudError) as exc_info:
        task_steps.run_steps([
            ("清体力", lambda: (_ for _ in ()).throw(WebCloudError("webview_render_gone"))),
            ("每日实训", later),
        ])
    assert exc_info.value.code == "webview_render_gone"
    later.assert_not_called()

    with pytest.raises(WebCloudError) as opt_exc:
        with task_steps.optional_reward("邮件"):
            raise WebCloudError("webview_disconnected")
    assert opt_exc.value.code == "webview_disconnected"

    # 2. Automation.take_screenshot 不吞掉 WebCloudError 也不重试 60 秒
    auto_inst = object.__new__(automation_module.Automation)
    auto_inst.window_title = "云·星穹铁道"
    auto_inst.logger = MagicMock()
    auto_inst.input_handler = SimpleNamespace(is_background=False)
    auto_inst._is_debug_enabled = lambda: False

    calls = 0

    def failing_capture(*args, **kwargs):
        nonlocal calls
        calls += 1
        raise WebCloudError("webview_render_gone", "渲染进程退出")

    monkeypatch.setattr(automation_module.Screenshot, "take_screenshot", staticmethod(failing_capture))
    monkeypatch.setattr(automation_module, "get_control_backend", lambda _cfg: "cloud")
    with pytest.raises(WebCloudError) as cap_exc:
        auto_inst.take_screenshot()
    assert cap_exc.value.code == "webview_render_gone"
    assert calls == 1


# ==================== 2. 内存版 PauseController ====================


def test_pause_controller_in_memory_lifecycle_and_reuse(monkeypatch):
    ctl = PauseController()
    monkeypatch.setattr(pause_mod, "pause_ctl", ctl)

    events = []
    released = []

    class FakeInput:
        def release_all(self):
            released.append(len(events))

    fake_input = FakeInput()
    ctl.register_input(fake_input)

    def flaky_on_state(state):
        events.append(state)
        if state == STATE_PAUSED:
            raise RuntimeError("回调异常不得中断控制流")

    ctl.start_in_memory(on_state=flaky_on_state)
    assert ctl.enabled is True
    assert ctl._watcher is None
    assert ctl._control_path is None
    assert ctl._state_path is None
    assert events == [STATE_RUNNING]

    # 暂停 -> 先释放输入再回报 pausing / paused -> 阻塞 @pause_guard -> 恢复后累计 paused_seconds
    guarded_calls = []

    @pause_mod.pause_guard
    def guarded_step():
        guarded_calls.append("ran")

    ctl.request_pause()
    assert ctl.is_paused() is True
    assert len(released) == 1
    assert STATE_PAUSING in events

    t = threading.Thread(target=guarded_step)
    t.start()
    deadline = time.monotonic() + 3.0
    while STATE_PAUSED not in events and time.monotonic() < deadline:
        time.sleep(0.01)
    assert STATE_PAUSED in events
    assert guarded_calls == []

    time.sleep(0.08)
    ctl.request_resume()
    t.join(timeout=3.0)
    assert guarded_calls == ["ran"]
    assert ctl.paused_seconds >= 0.05
    assert events[-1] == STATE_RUNNING

    # 停止 -> 释放输入、回报 stopping、卡点抛出 RunStopRequested
    ctl.request_stop()
    assert events[-1] == STATE_STOPPING
    assert ctl.stop_requested is True
    with pytest.raises(RunStopRequested):
        ctl.checkpoint()

    # stop_in_memory 清理回调和状态；同进程下一轮干净复用
    ctl.stop_in_memory()
    assert ctl.enabled is False
    assert ctl.stop_requested is False
    assert ctl._on_state is None
    ctl.checkpoint()  # 已停用时不抛异常也不阻塞

    events_round2 = []
    ctl.start_in_memory(on_state=events_round2.append)
    assert ctl.enabled is True
    assert ctl.stop_requested is False
    assert ctl.paused_seconds == 0.0
    assert events_round2 == [STATE_RUNNING]
    ctl.stop_in_memory()


# ==================== 3. 开局流程、时长策略、排队与断线重连 ====================


def test_startup_blocks_cellular_when_mobile_data_disabled(fast_controller):
    host = FakeWebCloudHost()
    host.host_state["networkType"] = "cellular"
    ctl, _, _, _ = fast_controller(cfg_overrides={"cloud_game_use_mobile_data": False}, host=host)

    with pytest.raises(WebCloudError) as exc:
        ctl.start_game_process()
    assert exc.value.code == "cloud_mobile_data_disabled"
    assert not any(c[0] == "ensurePageReady" for c in host.calls)


def test_ensure_page_ready_retries_up_to_two_times_and_fails_on_timeout(fast_controller):
    # 重试 2 次后第 3 次成功
    host = FakeWebCloudHost()
    host.ensure_responses = [
        {"ok": False, "code": "webview_timeout", "message": "timeout 1"},
        {"ok": False, "code": "webview_page_not_ready", "message": "timeout 2"},
        {"ok": True, "url": "https://sr.mihoyo.com/cloud/#/", "bridgeVersion": "2026.12.1"},
    ]
    ctl, _, _, _ = fast_controller(host=host)
    assert ctl.start_game_process() is True
    assert sum(1 for c in host.calls if c[0] == "ensurePageReady") == 3

    # 连续 3 次超时报 webview_page_not_ready
    host2 = FakeWebCloudHost()
    host2.ensure_responses = [{"ok": False, "code": "webview_page_not_ready", "message": "still loading"}]
    ctl2, _, _, _ = fast_controller(host=host2)
    with pytest.raises(WebCloudError) as exc:
        ctl2.start_game_process()
    assert exc.value.code == "webview_page_not_ready"
    assert sum(1 for c in host2.calls if c[0] == "ensurePageReady") == 3

    # 渲染进程死亡立即失败，不重试
    host3 = FakeWebCloudHost()
    host3.ensure_responses = [{"ok": False, "code": "webview_render_gone", "message": "gone"}]
    ctl3, _, _, _ = fast_controller(host=host3)
    with pytest.raises(WebCloudError) as exc3:
        ctl3.start_game_process()
    assert exc3.value.code == "webview_render_gone"
    assert sum(1 for c in host3.calls if c[0] == "ensurePageReady") == 1


def test_startup_not_logged_in_and_browser_unsupported(fast_controller):
    # 1. 未登录：上报 LOGGED_OUT、抛 webview_not_logged_in、且 capture_error_frame 返回 None
    host = FakeWebCloudHost()
    host.probe_responses = [make_probe(entry_state="login", logged_in=False)]
    ctl, _, bridge, _ = fast_controller(host=host)

    with pytest.raises(WebCloudError) as exc:
        ctl.enter_cloud_game()
    assert exc.value.code == "webview_not_logged_in"
    assert bridge.login_states == ["LOGGED_OUT"]
    assert ctl.capture_error_frame() is None
    assert host.capture_calls == []

    # 2. 浏览器不支持
    host2 = FakeWebCloudHost()
    host2.probe_responses = [make_probe(entry_state="lobby", logged_in=False, browser_unsupported=True)]
    ctl2, _, _, _ = fast_controller(host=host2)
    with pytest.raises(WebCloudError) as exc2:
        ctl2.enter_cloud_game()
    assert exc2.value.code == "webview_unsupported"


@pytest.mark.parametrize("scenario,cfg_extra,probe_kwargs,expected_code", [
    ("free_zero_paid_off", {"cloud_game_use_paid_time": False}, {"free_min": 0, "paid_min": 300}, "cloud_time_exhausted"),
    ("time_unreadable_paid_off", {"cloud_game_use_paid_time": False}, {"free_min": None, "paid_min": None, "wallet_source": "none"}, "cloud_time_unreadable"),
    ("both_zero_paid_on", {"cloud_game_use_paid_time": True}, {"free_min": 0, "paid_min": 0}, "cloud_time_exhausted"),
    ("free_zero_paid_unreadable_paid_on", {"cloud_game_use_paid_time": True}, {"free_min": 0, "paid_min": None}, "cloud_time_unreadable"),
])
def test_startup_wallet_error_branches(fast_controller, scenario, cfg_extra, probe_kwargs, expected_code):
    host = FakeWebCloudHost()
    host.probe_responses = [make_probe(entry_state="signed_in_lobby", logged_in=True, **probe_kwargs)]
    ctl, _, bridge, _ = fast_controller(cfg_overrides=cfg_extra, host=host)

    with pytest.raises(WebCloudError) as exc:
        ctl.enter_cloud_game()
    assert exc.value.code == expected_code
    assert bridge.login_states == ["LOGGED_IN"]


def test_startup_wallet_paid_on_retries_until_paid_min_readable_and_allows_positive_free(fast_controller):
    # 1. 开启付费时长时首轮 freeMin=0 且 paidMin=None，不得误报 cloud_time_exhausted，下一轮读到 paidMin=60 放行
    host = FakeWebCloudHost()
    host.probe_responses = [
        make_probe(entry_state="signed_in_lobby", logged_in=True, free_min=0, paid_min=None),
        make_probe(entry_state="signed_in_lobby", logged_in=True, free_min=0, paid_min=60),
        make_probe(entry_state="game_running", logged_in=True, frame_ready=True, connected=True, started=True),
    ]
    ctl, _, _, _ = fast_controller(cfg_overrides={"cloud_game_use_paid_time": True}, host=host)
    assert ctl.enter_cloud_game() is True

    # 2. 开启付费时长时 freeMin=15 且 paidMin=None，已有可用免费时长直接放行
    host2 = FakeWebCloudHost()
    host2.probe_responses = [
        make_probe(entry_state="signed_in_lobby", logged_in=True, free_min=15, paid_min=None),
        make_probe(entry_state="game_running", logged_in=True, frame_ready=True, connected=True, started=True),
    ]
    ctl2, _, _, _ = fast_controller(cfg_overrides={"cloud_game_use_paid_time": True}, host=host2)
    assert ctl2.enter_cloud_game() is True


def test_startup_playcard_bypasses_zero_free_time_and_injects_storage(fast_controller):
    passport_rect = {"x": 0.87, "y": 0.75, "w": 0.08, "h": 0.02}
    host = FakeWebCloudHost()
    host.probe_responses = [
        make_probe(
            entry_state="signed_in_lobby",
            logged_in=True,
            free_min=0,
            paid_min=0,
            play_card=True,
            passport_rect=passport_rect,
        ),
        make_probe(entry_state="game_loading", logged_in=True, frame_ready=False, connected=True, started=True),
        make_probe(entry_state="game_running", logged_in=True, frame_ready=True, connected=True, started=True),
    ]
    # 首帧先黑屏一次，再出正常画面，确认会等待非黑帧
    host.frame_responses = [
        make_rgba_frame(color=(0, 0, 0, 255), frame_seq=1),
        make_rgba_frame(color=(120, 140, 160, 255), frame_seq=2),
    ]
    ctl, _, bridge, _ = fast_controller(cfg_overrides={"cloud_game_use_paid_time": False}, host=host)

    assert ctl.start_game_process() is True
    assert ctl.enter_cloud_game() is True
    assert bridge.login_states == ["LOGGED_IN"]
    assert ("lobby", None) in bridge.cloud_states
    assert ("game", None) in bridge.cloud_states
    assert any("clgm_web_app_settings_hkrpg_cn" in s for s in host.eval_scripts)
    assert any("OtherSettings_AutoBattleOpen" in s for s in host.eval_scripts)
    assert any("clickEnter({signedInLobbyOnly:true})" in s for s in host.eval_scripts)
    assert any("dismissOverlays()" in s for s in host.eval_scripts)
    assert ctl.frame_sequence == 2


def test_startup_select_queue_paid_rejected_and_confirmed(fast_controller):
    # 1. 未开付费时长但弹出付费确认 -> 立刻抛 cloud_paid_time_disabled
    host = FakeWebCloudHost()
    host.probe_responses = [
        make_probe(entry_state="signed_in_lobby", logged_in=True, free_min=15),
        make_probe(entry_state="select_queue", logged_in=True, free_min=15),
    ]
    host.eval_handler = lambda expr: (
        {"ok": True, "value": {"ok": False, "code": "cloud_paid_time_disabled", "message": "未开启付费时长"}}
        if "selectQueue" in expr
        else {"ok": True, "value": {"ok": True, "clicked": True}}
    )
    ctl, _, _, _ = fast_controller(cfg_overrides={"cloud_game_use_paid_time": False}, host=host)
    with pytest.raises(WebCloudError) as exc:
        ctl.enter_cloud_game()
    assert exc.value.code == "cloud_paid_time_disabled"

    # 2. 开启付费时长且出现二次确认 -> 再调一次 selectQueue(true) 确认进入
    host2 = FakeWebCloudHost()
    host2.probe_responses = [
        make_probe(entry_state="signed_in_lobby", logged_in=True, free_min=0, paid_min=60),
        make_probe(entry_state="select_queue", logged_in=True, free_min=0, paid_min=60),
        make_probe(entry_state="game_running", logged_in=True, frame_ready=True, connected=True, started=True),
    ]
    select_calls = []

    def eval_confirm(expr):
        if "selectQueue" in expr:
            select_calls.append(expr)
            if len(select_calls) == 1:
                return {"ok": True, "value": {"ok": True, "clicked": True, "paidTimeConfirmVisible": True}}
            return {"ok": True, "value": {"ok": True, "clicked": True, "action": "confirm_paid_time"}}
        return {"ok": True, "value": {"ok": True, "clicked": True}}

    host2.eval_handler = eval_confirm
    ctl2, _, _, _ = fast_controller(cfg_overrides={"cloud_game_use_paid_time": True}, host=host2)
    assert ctl2.enter_cloud_game() is True
    assert select_calls == ["window.m7cloud.selectQueue(true)", "window.m7cloud.selectQueue(true)"]


def test_queue_progress_pause_deduction_timeout_and_midqueue_cellular(fast_controller, monkeypatch):
    # 1. 排队进度上报 + 暂停时长扣减 + 真正超限时抛出 cloud_queue_timeout
    clock = [100.0]
    monkeypatch.setattr("module.game.android_cloud.time.monotonic", lambda: clock[0])
    monkeypatch.setattr("module.game.android_cloud.time.sleep", lambda _s: None)

    host = FakeWebCloudHost()
    step = [0]

    def next_probe():
        step[0] += 1
        if step[0] == 1:
            return make_probe(entry_state="signed_in_lobby", logged_in=True, free_min=30)
        if step[0] == 2:
            return make_probe(entry_state="in_queue", logged_in=True, queuing=True, wait_text="预计等待 5 分钟")
        if step[0] == 3:
            # 模拟暂停了 120 秒：墙钟推进 120s，同时 paused_seconds 也加 120s -> 净排队耗时仍为 0s，不得超时！
            clock[0] += 120.0
            local_pause._paused_total += 120.0
            return make_probe(entry_state="in_queue", logged_in=True, queuing=True, wait_text="预计等待 3 分钟")
        # 净排队时间推进 65 秒（超过配置的 1 分钟上限）
        clock[0] += 65.0
        return make_probe(entry_state="in_queue", logged_in=True, queuing=True, wait_text="预计等待 2 分钟")

    host.probe_responses = [next_probe]
    ctl, _, bridge, local_pause = fast_controller(cfg_overrides={"cloud_game_max_queue_time": 1}, host=host)

    with pytest.raises(WebCloudError) as exc:
        ctl.enter_cloud_game()
    assert exc.value.code == "cloud_queue_timeout"
    assert ("queue", "预计等待 5 分钟") in bridge.cloud_states
    assert ("queue", "预计等待 3 分钟") in bridge.cloud_states
    assert step[0] == 4

    # 2. 排队途中切换为移动数据 -> 立即抛 cloud_mobile_data_disabled
    host2 = FakeWebCloudHost()
    poll_count = [0]

    def switching_host_state():
        poll_count[0] += 1
        net = "cellular" if poll_count[0] >= 4 else "wifi"
        return {**host2.host_state_base, "networkType": net}

    host2.host_state_base = dict(host2.host_state)
    host2.host_state = switching_host_state
    host2.probe_responses = [
        make_probe(entry_state="signed_in_lobby", logged_in=True, free_min=30),
        make_probe(entry_state="in_queue", logged_in=True, queuing=True, wait_text="排队中"),
    ]
    ctl2, _, _, _ = fast_controller(cfg_overrides={"cloud_game_use_mobile_data": False}, host=host2)
    with pytest.raises(WebCloudError) as exc2:
        ctl2.enter_cloud_game()
    assert exc2.value.code == "cloud_mobile_data_disabled"


def test_disconnect_duplicate_login_and_network_reconnect_success_and_limit(fast_controller):
    # 1. 重复登录终态 -> 立刻报错，不重连
    host = FakeWebCloudHost()
    host.probe_responses = [
        make_probe(entry_state="signed_in_lobby", logged_in=True, free_min=30),
        make_probe(entry_state="game_running", logged_in=True, disconnected="duplicate_login"),
    ]
    ctl, _, _, _ = fast_controller(host=host)
    with pytest.raises(WebCloudError) as exc:
        ctl.enter_cloud_game()
    assert exc.value.code == "webview_disconnected"
    assert exc.value.detail == "duplicate_login"
    assert host.viewport_modes == []

    # 2. 网络断线 -> 重连 1 次成功
    host2 = FakeWebCloudHost()
    host2.probe_responses = [
        make_probe(entry_state="signed_in_lobby", logged_in=True, free_min=30),
        make_probe(entry_state="in_queue", logged_in=True, queuing=True, disconnected="network"),
        # startup_entry(disconnected=True) 看到仍在断线弹窗 -> setViewportMode 重载 -> 回到大厅 -> 进游戏成功
        make_probe(entry_state="game_running", logged_in=True, disconnected="network"),
        make_probe(entry_state="signed_in_lobby", logged_in=True, free_min=30),
        make_probe(entry_state="game_running", logged_in=True, frame_ready=True, connected=True, started=True),
    ]
    ctl2, _, _, _ = fast_controller(host=host2)
    assert ctl2.enter_cloud_game() is True
    assert host2.viewport_modes == ["game_1080"]

    # 3. 重连后再次断线 -> 超过 1 次上限直接报错，不无限循环
    host3 = FakeWebCloudHost()
    host3.probe_responses = [
        make_probe(entry_state="signed_in_lobby", logged_in=True, free_min=30),
        make_probe(entry_state="in_queue", logged_in=True, queuing=True, disconnected="network"),
        make_probe(entry_state="game_running", logged_in=True, disconnected="network"),
        make_probe(entry_state="game_running", logged_in=True, disconnected="network"),
    ]
    ctl3, _, _, _ = fast_controller(host=host3)
    with pytest.raises(WebCloudError) as exc3:
        ctl3.enter_cloud_game()
    assert exc3.value.code == "webview_disconnected"
    assert host3.viewport_modes == ["game_1080"]


def test_first_frame_black_timeout_raises_webview_no_frame(fast_controller):
    host = FakeWebCloudHost()
    host.probe_responses = [
        make_probe(entry_state="game_running", logged_in=True, frame_ready=True, connected=True, started=True),
    ]
    host.frame_responses = [make_rgba_frame(color=(0, 0, 0, 255), frame_seq=1)]
    ctl, _, _, _ = fast_controller(host=host)
    ctl._first_frame_timeout_s = 0.02

    with pytest.raises(WebCloudError) as exc:
        ctl.enter_cloud_game()
    assert exc.value.code == "webview_no_frame"


# ==================== 4. 取帧解码、裁剪坐标与错误截图 ====================


def test_capture_frame_rgba_jpeg_crop_and_errors(fast_controller):
    host = FakeWebCloudHost()
    ctl, _, bridge, local_pause = fast_controller(host=host)

    # 1. RGBA 全帧
    host.frame_responses = [make_rgba_frame(1920, 1080, (12, 34, 56, 255), frame_seq=10)]
    img, pos, scale = ctl.capture_frame()
    assert img.mode == "RGB"
    assert img.size == (1920, 1080)
    assert img.getpixel((100, 100)) == (12, 34, 56)
    assert pos == (0, 0, 1920, 1080)
    assert scale == 1.0
    assert ctl.frame_sequence == 10

    # 2. RGBA 裁剪（left=192, top=216, width=960, height=432）
    host.frame_responses = [make_rgba_frame(960, 432, (200, 100, 50, 255), source_size=(1920, 1080), frame_seq=11)]
    img2, pos2, scale2 = ctl.capture_frame(crop=(0.1, 0.2, 0.5, 0.4))
    assert img2.size == (960, 432)
    assert img2.getpixel((5, 5)) == (200, 100, 50)
    assert pos2 == (192, 216, 960, 432)
    assert scale2 == 1.0
    assert ctl.frame_sequence == 11

    # 3. JPEG 解码
    host.frame_responses = [make_jpeg_frame(480, 270, (80, 180, 220), source_size=(1920, 1080), frame_seq=12)]
    img3, pos3, scale3 = ctl.capture_frame(crop=(0.25, 0.25, 0.25, 0.25))
    assert img3.mode == "RGB"
    assert img3.size == (480, 270)
    assert pos3 == (480, 270, 480, 270)
    assert scale3 == 1.0
    assert ctl.frame_sequence == 12

    # 4. 确定性终态错误立即抛出不重试；webview_no_frame / webview_frame_failed 重试 1 次仍失败才抛
    for terminal_code in ("webview_render_gone", "webview_disconnected", "webview_bridge_mismatch"):
        host.capture_calls.clear()
        host.frame_responses = [FakeFrameResult(ok=False, errorCode=terminal_code, errorMessage="err")]
        with pytest.raises(WebCloudError) as exc:
            ctl.capture_frame()
        assert exc.value.code == terminal_code
        assert len(host.capture_calls) == 1

    for retryable_code in ("webview_no_frame", "webview_frame_failed"):
        host.capture_calls.clear()
        host.frame_responses = [FakeFrameResult(ok=False, errorCode=retryable_code, errorMessage="err")]
        with pytest.raises(WebCloudError) as exc:
            ctl.capture_frame()
        assert exc.value.code == retryable_code
        assert len(host.capture_calls) == 2

    # 5. webview_call_cancelled：未停止时返回 False；已停止时抛 RunStopRequested
    host.frame_responses = [FakeFrameResult(ok=False, errorCode="webview_call_cancelled", errorMessage="paused")]
    assert ctl.capture_frame() is False

    bridge.cancelled = True
    with pytest.raises(RunStopRequested):
        ctl.capture_frame()


def test_capture_frame_runtime_single_retry_and_disconnect_attribution(fast_controller):
    # 1. 运行期单次 webview_no_frame / webview_frame_failed -> 探测确认仍在串流后重试 1 次成功
    for transient_code in ("webview_no_frame", "webview_frame_failed"):
        host = FakeWebCloudHost()
        host.probe_responses = [make_probe(entry_state="game_running", logged_in=True, frame_ready=True, connected=True, started=True)]
        host.frame_responses = [
            FakeFrameResult(ok=False, errorCode=transient_code, errorMessage="glitch"),
            make_rgba_frame(1920, 1080, (30, 60, 90, 255), frame_seq=21),
        ]
        ctl, _, _, _ = fast_controller(host=host)
        img, pos, scale = ctl.capture_frame()
        assert img.size == (1920, 1080)
        assert pos == (0, 0, 1920, 1080)
        assert scale == 1.0
        assert len(host.capture_calls) == 2

    # 2. 取帧失败后探出实际已重复登录断线 -> 直接归因 webview_disconnected，不盲目重抓
    host_disc = FakeWebCloudHost()
    host_disc.probe_responses = [make_probe(entry_state="game_running", logged_in=True, disconnected="duplicate_login")]
    host_disc.frame_responses = [FakeFrameResult(ok=False, errorCode="webview_no_frame", errorMessage="no video")]
    ctl_disc, _, _, _ = fast_controller(host=host_disc)
    with pytest.raises(WebCloudError) as exc_disc:
        ctl_disc.capture_frame()
    assert exc_disc.value.code == "webview_disconnected"
    assert exc_disc.value.detail == "duplicate_login"
    assert len(host_disc.capture_calls) == 1

    # 3. 取帧失败后探出已掉登录 -> 上报 LOGGED_OUT 并归因 webview_not_logged_in
    host_login = FakeWebCloudHost()
    host_login.probe_responses = [make_probe(entry_state="login", logged_in=False)]
    host_login.frame_responses = [FakeFrameResult(ok=False, errorCode="webview_no_frame", errorMessage="no video")]
    ctl_login, _, bridge_login, _ = fast_controller(host=host_login)
    with pytest.raises(WebCloudError) as exc_login:
        ctl_login.capture_frame()
    assert exc_login.value.code == "webview_not_logged_in"
    assert bridge_login.login_states == ["LOGGED_OUT"]
    assert len(host_login.capture_calls) == 1

    # 4. 取帧失败后探出网络断线 -> 在上限内自动重连 1 次并成功抓回新帧
    host_net = FakeWebCloudHost()
    host_net.probe_responses = [
        make_probe(entry_state="game_running", logged_in=True, disconnected="network"),
        make_probe(entry_state="game_running", logged_in=True, disconnected="network"),
        make_probe(entry_state="signed_in_lobby", logged_in=True, free_min=20),
        make_probe(entry_state="game_running", logged_in=True, frame_ready=True, connected=True, started=True),
    ]
    host_net.frame_responses = [
        FakeFrameResult(ok=False, errorCode="webview_no_frame", errorMessage="stream dropped"),
        make_rgba_frame(1920, 1080, (77, 88, 99, 255), frame_seq=30),
        make_rgba_frame(1920, 1080, (77, 88, 99, 255), frame_seq=31),
    ]
    ctl_net, _, _, _ = fast_controller(host=host_net)
    ctl_net._started = True
    ctl_net._last_interruption_check_time = time.monotonic()
    img_net, _, _ = ctl_net.capture_frame()
    assert img_net.getpixel((10, 10)) == (77, 88, 99)
    assert host_net.viewport_modes == ["game_1080"]


def test_capture_error_frame_fallback_pixelcopy_and_skip_login(fast_controller):
    host = FakeWebCloudHost()
    host.probe_responses = [make_probe(entry_state="signed_in_lobby", logged_in=True, free_min=20)]
    ctl, _, _, _ = fast_controller(host=host)

    # 源帧无播放器（webview_no_frame）时回退 prefer_frame=False 并缩放到 1920x1080
    def frame_fn(fmt, quality, left, top, width, height, prefer_source, timeout_ms):
        if prefer_source:
            return FakeFrameResult(ok=False, errorCode="webview_no_frame", errorMessage="no video")
        return make_jpeg_frame(1733, 974, (20, 40, 60), source_size=(1733, 974), frame_seq=3)

    host.frame_responses = [frame_fn]
    res = ctl.capture_error_frame()
    assert res is not None
    img, pos, scale = res
    assert img.size == (1920, 1080)
    assert pos == (0, 0, 1920, 1080)
    assert scale == 1.0
    assert [call[6] for call in host.capture_calls] == [True, False]

    # 处于 login_portrait 视口时绝不截图
    host.host_state["viewportMode"] = "login_portrait"
    assert ctl.capture_error_frame() is None


# ==================== 5. 输入后端 AndroidWebCloudInput ====================


def test_webcloud_input_dispatch_aliases_release_and_errors(fast_controller):
    host = FakeWebCloudHost()
    ctl, _, bridge, local_pause = fast_controller(host=host)
    inp = ctl.get_input_handler()

    assert isinstance(inp, AndroidWebCloudInput)
    assert inp.reports_dispatch is True
    assert inp in local_pause._inputs

    # 鼠标与滚轮与拖动
    assert inp.mouse_move(100, 200) is True
    assert inp.mouse_park(120, 220) is True
    assert inp.mouse_click(300, 400) is True
    assert inp.mouse_down(310, 410) is True
    assert inp.mouse_up() is True
    assert inp.press_mouse(wait_time=0.01) is True
    assert inp.mouse_scroll(2, direction=-1) is True
    assert inp.mouse_scroll(1, direction=1) is True
    assert inp.drag(100, 100, 500, 500, duration=0.2) is True
    assert inp.mouse_drag(100, 100, 500, 500, duration=0.02, end_pause=0.01) is True

    actions = [c[0] for c in host.mouse_calls]
    assert "move" in actions
    assert "click" in actions
    assert "down" in actions
    assert "up" in actions
    assert "drag" in actions
    wheel_deltas = [c[6] for c in host.mouse_calls if c[0] == "wheel"]
    assert wheel_deltas == [10.0, 10.0, -10.0]
    assert all(c[7] == "dom" for c in host.mouse_calls)

    # 相对位移（含 > 2000 分片与非法 NaN 校验）
    assert inp.mouse_move_relative(400, -50) is True
    assert inp.mouse_move_relative(3000, 0) is True
    assert host.relative_calls == [(400.0, -50.0, 3000), (1500.0, 0.0, 3000), (1500.0, 0.0, 3000)]
    with pytest.raises(ValueError):
        inp.mouse_move_relative(float("nan"), 0)

    # 键盘（别名、短按、秘密按键、长按 > 2s 拆分 down+up、文本输入）
    assert inp.press_key("escape", wait_time=0.05) is True
    assert inp.press_key_for_a_while("f", during=0.05) is True
    assert inp.secretly_press_key("Return", wait_time=0.05) is True
    assert inp.press_key_down("w") is True
    assert inp.press_key_up("w") is True
    assert inp.secretly_write("Ab1", interval=0.0) is True
    assert all(c[3] == "native" for c in host.key_calls)
    assert host.key_calls[0][:3] == ("esc", "tap", 50)
    assert ("shiftleft", "down", 0, "native", 3000) in host.key_calls
    assert ("shiftleft", "up", 0, "native", 3000) in host.key_calls

    # 剪贴板：成功返回 True，未确认返回 False，渲染退出抛 WebCloudError
    assert ctl.copy("STARRAIL2026") is True
    assert host.clipboard_texts == ["STARRAIL2026"]
    host.clipboard_response = {"ok": False, "code": "clipboard_not_synced", "message": "not synced"}
    assert ctl.copy("STARRAIL2026") is False
    host.clipboard_response = {"ok": False, "code": "webview_render_gone", "message": "gone"}
    with pytest.raises(WebCloudError) as clip_exc:
        ctl.copy("STARRAIL2026")
    assert clip_exc.value.code == "webview_render_gone"
    host.clipboard_response = {"ok": True}

    # 释放全部输入
    inp.release_all()
    assert host.release_count == 1

    # 致命错误抛 WebCloudError
    for fatal_code in ("webview_render_gone", "webview_disconnected", "webview_bridge_mismatch", "webview_page_not_ready"):
        host.mouse_handler = lambda *_, code=fatal_code: {"ok": False, "code": code, "message": "fatal"}
        with pytest.raises(WebCloudError) as exc:
            inp.mouse_click(100, 100)
        assert exc.value.code == fatal_code

    # webview_call_cancelled：未停止返回 False，已停止抛 RunStopRequested
    host.mouse_handler = lambda *_: {"ok": False, "code": "webview_call_cancelled", "message": "cancelled"}
    assert inp.mouse_click(100, 100) is False
    bridge.cancelled = True
    with pytest.raises(RunStopRequested):
        inp.mouse_click(100, 100)


def test_dreamland_captures_and_operates_through_the_webview(fast_controller, monkeypatch):
    """二相乐园游梦记的取帧、点按、拖卡、滚轮和按键都走网页版控制器，不碰电脑版的 selenium。"""
    import sys

    import module.game
    from module.automation import auto
    from module.config import cfg
    from tools.dreamland import io as dreamland

    host = FakeWebCloudHost()
    ctl, _, _, _ = fast_controller(host=host)
    monkeypatch.setattr(sys, "platform", "android")
    monkeypatch.setitem(sys.modules, "selenium", None)
    monkeypatch.setitem(cfg.config, "control_backend", "cloud")
    monkeypatch.setitem(cfg.config, "ui_profile", "pc_1080")
    monkeypatch.setattr(module.game, "get_game_controller", lambda backend=None: ctl)
    monkeypatch.setattr(auto, "input_handler", ctl.get_input_handler())
    for name in ("screenshot", "screenshot_pos", "screenshot_scale_factor"):
        monkeypatch.setattr(auto, name, getattr(auto, name, None))

    frame = dreamland.wait_for_frame(5)
    assert frame.bgr.shape == (1080, 1920, 3)
    assert auto.screenshot is frame.image

    assert dreamland.click_xy(frame, 1404, 598) is True
    downs = [call[1:3] for call in host.mouse_calls if call[0] == "down"]
    assert downs == [(pytest.approx(1404, abs=1), pytest.approx(598, abs=1))]
    assert host.mouse_calls[-1][0] == "up"

    host.mouse_calls.clear()
    assert dreamland.drag_xy(frame, 200, 900, 640, 420) is True
    assert [call[0] for call in host.mouse_calls][:2] == ["move", "down"]
    assert host.mouse_calls[-1][0] == "up"
    assert host.mouse_calls[-1][1:3] == (pytest.approx(640, abs=1), pytest.approx(420, abs=1))

    host.mouse_calls.clear()
    assert dreamland.scroll_at(frame, 140, 560, -5) is True
    assert [call[6] for call in host.mouse_calls if call[0] == "wheel"] == [10.0] * 5
    assert dreamland.press_key("esc", hold=0.05) is True
    assert host.key_calls[-1][:3] == ("esc", "tap", 50)

    # 断线、渲染退出带着错误码抛出，不当成「暂时截不到画面」一直重试。
    host.frame_responses = [FakeFrameResult(ok=False, errorCode="webview_render_gone", errorMessage="gone")]
    with pytest.raises(WebCloudError) as gone:
        dreamland.wait_for_frame(5)
    assert gone.value.code == "webview_render_gone"


def test_webcloud_input_long_key_hold_uses_down_and_up(fast_controller, monkeypatch):
    clock = [0.0]
    monkeypatch.setattr("module.automation.webcloud_input.time.monotonic", lambda: clock[0])
    monkeypatch.setattr("module.automation.webcloud_input.time.sleep", lambda s: clock.__setitem__(0, clock[0] + s))

    host = FakeWebCloudHost()
    ctl, _, _, _ = fast_controller(host=host)
    inp = ctl.get_input_handler()

    assert inp.press_key("w", wait_time=3.0) is True
    assert host.key_calls[0] == ("w", "down", 0, "native", 3000)
    assert host.key_calls[-1] == ("w", "up", 0, "native", 3000)
    assert clock[0] >= 3.0


def test_is_in_game_and_check_cloud_game_interruptions(fast_controller):
    host = FakeWebCloudHost()
    ctl, _, _, _ = fast_controller(host=host)

    # is_in_game 正常与断线分支
    host.probe_responses = [make_probe(entry_state="game_running", logged_in=True, frame_ready=True, connected=True, started=True)]
    assert ctl.is_in_game() is True

    host.probe_responses = [make_probe(entry_state="signed_in_lobby", logged_in=True)]
    assert ctl.is_in_game() is False

    host.probe_responses = [make_probe(entry_state="game_running", logged_in=True, disconnected="network")]
    with pytest.raises(WebCloudError) as exc:
        ctl.is_in_game()
    assert exc.value.code == "webview_disconnected"

    # check_cloud_game_interruptions: 局内时长不足
    host.probe_responses = [make_probe(entry_state="game_running", logged_in=True, insufficient_time=True)]
    with pytest.raises(WebCloudError) as time_exc:
        ctl.check_cloud_game_interruptions(force=True)
    assert time_exc.value.code == "cloud_time_exhausted"

    # check_cloud_game_interruptions: 局内网络断线触发有限重连成功
    host.probe_responses = [
        make_probe(entry_state="game_running", logged_in=True, disconnected="network"),
        make_probe(entry_state="game_running", logged_in=True, disconnected="network"),
        make_probe(entry_state="signed_in_lobby", logged_in=True, free_min=20),
        make_probe(entry_state="game_running", logged_in=True, frame_ready=True, connected=True, started=True),
    ]
    ctl.check_cloud_game_interruptions(force=True)
    assert host.viewport_modes == ["game_1080"]


# ==================== 6. 暂停恢复校验 verify_or_reconnect_after_resume ====================


def test_verify_or_reconnect_after_resume_all_branches(fast_controller):
    # 1. 正常游戏中（即便 pause_ctl 仍处于 paused 态也不死锁！）且实抓帧非全黑 -> 返回 True
    host = FakeWebCloudHost()
    host.probe_responses = [make_probe(entry_state="game_running", logged_in=True, frame_ready=True, connected=True, started=True)]
    host.frame_responses = [make_rgba_frame(color=(90, 110, 130, 255), frame_seq=5)]
    ctl, _, bridge, local_pause = fast_controller(host=host)
    ctl._started = True
    local_pause.request_pause()
    assert local_pause.is_paused() is True
    assert bridge.resume_verifier == ctl.verify_or_reconnect_after_resume
    assert ctl.verify_or_reconnect_after_resume() is True
    assert len(host.capture_calls) == 1

    # 1b. 后台 Canvas 僵死/黑屏（frameReady=True 但抓到全黑帧）-> 触发重载重连 1 次后恢复非黑帧返回 True
    host.viewport_modes.clear()
    host.probe_responses = [
        make_probe(entry_state="game_running", logged_in=True, frame_ready=True, connected=True, started=True),
        make_probe(entry_state="game_running", logged_in=True, frame_ready=True, connected=True, started=True),
        make_probe(entry_state="signed_in_lobby", logged_in=True, free_min=30),
        make_probe(entry_state="game_running", logged_in=True, frame_ready=True, connected=True, started=True),
    ]
    host.frame_responses = [
        make_rgba_frame(color=(0, 0, 0, 255), frame_seq=6),
        make_rgba_frame(color=(100, 120, 140, 255), frame_seq=7),
    ]
    assert ctl.verify_or_reconnect_after_resume() is True
    assert host.viewport_modes == ["game_1080"]

    # 1c. 后台黑屏且重连后依旧黑屏 -> 返回 "webview_no_frame"
    host.viewport_modes.clear()
    host.probe_responses = [
        make_probe(entry_state="game_running", logged_in=True, frame_ready=True, connected=True, started=True),
        make_probe(entry_state="game_running", logged_in=True, frame_ready=True, connected=True, started=True),
        make_probe(entry_state="signed_in_lobby", logged_in=True, free_min=30),
        make_probe(entry_state="game_running", logged_in=True, frame_ready=True, connected=True, started=True),
    ]
    host.frame_responses = [make_rgba_frame(color=(0, 0, 0, 255), frame_seq=8)]
    ctl._first_frame_timeout_s = 0.02
    assert ctl.verify_or_reconnect_after_resume() == "webview_no_frame"
    host.frame_responses = [make_rgba_frame(color=(90, 110, 130, 255), frame_seq=9)]
    ctl._first_frame_timeout_s = 0.05

    # 2. 渲染进程退出 -> "webview_render_gone"
    host.host_state["renderAlive"] = False
    assert ctl.verify_or_reconnect_after_resume() == "webview_render_gone"
    host.host_state["renderAlive"] = True

    # 3. 切到移动数据 -> "cloud_mobile_data_disabled"
    host.host_state["networkType"] = "cellular"
    assert ctl.verify_or_reconnect_after_resume() == "cloud_mobile_data_disabled"
    host.host_state["networkType"] = "wifi"

    # 4. 未登录 -> 报 LOGGED_OUT 并返回 "webview_not_logged_in"
    host.probe_responses = [make_probe(entry_state="login", logged_in=False)]
    assert ctl.verify_or_reconnect_after_resume() == "webview_not_logged_in"
    assert "LOGGED_OUT" in bridge.login_states

    # 5. 时长不足弹窗 -> "cloud_time_exhausted"
    host.probe_responses = [make_probe(entry_state="game_running", logged_in=True, insufficient_time=True)]
    assert ctl.verify_or_reconnect_after_resume() == "cloud_time_exhausted"

    # 6. 重复登录终态 -> 直接返回 "webview_disconnected"（不重连）
    host.viewport_modes.clear()
    host.probe_responses = [make_probe(entry_state="game_running", logged_in=True, disconnected="duplicate_login")]
    assert ctl.verify_or_reconnect_after_resume() == "webview_disconnected"
    assert host.viewport_modes == []

    # 7. 网络断线 -> 在 pause_ctl 暂停态下重连 1 次成功，返回 True
    host.probe_responses = [
        make_probe(entry_state="game_running", logged_in=True, disconnected="network"),
        make_probe(entry_state="game_running", logged_in=True, disconnected="network"),
        make_probe(entry_state="signed_in_lobby", logged_in=True, free_min=30),
        make_probe(entry_state="game_running", logged_in=True, frame_ready=True, connected=True, started=True),
    ]
    assert ctl.verify_or_reconnect_after_resume() is True
    assert host.viewport_modes == ["game_1080"]

    # 8. 网络断线后重连时免费时长耗尽 -> 返回 "cloud_time_exhausted"
    host.probe_responses = [
        make_probe(entry_state="game_running", logged_in=True, disconnected="network"),
        make_probe(entry_state="signed_in_lobby", logged_in=True, free_min=0),
    ]
    assert ctl.verify_or_reconnect_after_resume() == "cloud_time_exhausted"


# ==================== 7. 收尾退出 stop_game 与 finish_run ====================


def test_finish_run_graceful_stop_and_unconfirmed(fast_controller):
    # 1. 正常收尾：释放输入 -> 停用内存暂停 -> exitCloudGame(8000) -> 返回 True
    host = FakeWebCloudHost()
    ctl, _, bridge, local_pause = fast_controller(host=host)
    ctl.get_input_handler()
    assert local_pause.enabled is True
    assert ctl.finish_run(graceful=True) is True
    assert host.release_count >= 1
    assert host.exit_calls == [8000]
    assert local_pause.enabled is False
    assert bridge.pause_controller is None
    assert ctl.web_host is None

    # 2. 按停止后收尾（graceful=False）：仍必须调用 exitCloudGame(8000) 确保断流
    host2 = FakeWebCloudHost()
    ctl2, _, bridge2, local_pause2 = fast_controller(host=host2)
    ctl2.get_input_handler()
    bridge2.cancelled = True
    local_pause2.request_stop()
    assert ctl2.finish_run(graceful=False) is True
    assert host2.release_count >= 1
    assert host2.exit_calls == [8000]
    assert local_pause2.enabled is False
    assert local_pause2.stop_requested is False

    # 3. 宿主未确认退出 -> 返回 False，但仍调用 resetSessionState 兜底重置浏览器状态
    host3 = FakeWebCloudHost()
    host3.exit_response = {"ok": False, "code": "cleanup_pending", "message": "timeout"}
    reset_calls = []
    host3.resetSessionState = lambda: (reset_calls.append("reset"), json.dumps({"ok": True}))[1]
    ctl3, _, _, _ = fast_controller(host=host3)
    assert ctl3.finish_run(graceful=True) is False
    assert host3.exit_calls == [8000]
    assert reset_calls == ["reset"]

    # 4. 排队中退出返回 leftQueue=True -> 确认退出并触发 resetSessionState
    host4 = FakeWebCloudHost()
    host4.exit_response = {"ok": True, "disconnected": True, "leftQueue": True}
    reset_calls_4 = []
    host4.resetSessionState = lambda: (reset_calls_4.append("reset"), json.dumps({"ok": True}))[1]
    ctl4, _, _, _ = fast_controller(host=host4)
    assert ctl4.finish_run(graceful=False) is True
    assert host4.exit_calls == [8000]
    assert reset_calls_4 == ["reset"]


# ==================== 8. Android 平台控制器工厂分派 ====================


def test_module_game_android_factory_dispatch(monkeypatch):
    import importlib
    import sys
    import module.game as game_mod

    # 通过隔离副本验证 sys.platform == "android" 时 get_game_controller 的放行与拒绝规则
    orig_platform = sys.platform
    monkeypatch.setattr(sys, "platform", "android")
    saved_cloud = getattr(game_mod, "cloud_game", None)
    try:
        fake_android_cloud = AndroidWebCloudController(cfg=make_cfg(), logger=MagicMock())
        monkeypatch.setattr(game_mod, "cloud_game", fake_android_cloud)
        assert game_mod.get_game_controller("cloud") is fake_android_cloud
        assert game_mod.get_game_controller("adb") is game_mod.adb_game
        for rejected in ("local", "playcover"):
            with pytest.raises(ValueError):
                game_mod.get_game_controller(rejected)
    finally:
        monkeypatch.setattr(sys, "platform", orig_platform)
        if saved_cloud is not None:
            monkeypatch.setattr(game_mod, "cloud_game", saved_cloud)
    assert importlib.util.find_spec("module.game.android_cloud") is not None


# ==================== 9. T5 首连最终确认与有限重试 ====================


def test_input_unresponsive_fatal_code_and_consecutive_dispatch_failures(fast_controller):
    # 1. 宿主直接返回 webview_input_unresponsive -> 立即抛出对应 WebCloudError
    host = FakeWebCloudHost()
    host.mouse_handler = lambda *args: {"ok": False, "code": "webview_input_unresponsive", "message": "event layer missing"}
    ctl, _, _, _ = fast_controller(host=host)
    inp = ctl.get_input_handler()
    with pytest.raises(WebCloudError) as exc_info:
        inp.mouse_click(100, 100)
    assert exc_info.value.code == "webview_input_unresponsive"

    # 2. 连续 3 次非暂停派发失败（例如超时）触发 webview_input_unresponsive；中途成功一次则计数清零
    host2 = FakeWebCloudHost()
    ctl2, _, _, _ = fast_controller(host=host2)
    inp2 = ctl2.get_input_handler()
    host2.mouse_handler = lambda *args: {"ok": False, "code": "webview_timeout", "message": "timeout"}
    assert inp2.mouse_click(100, 100) is False
    assert inp2.mouse_click(100, 100) is False
    # 中途成功一次，清零计数
    host2.mouse_handler = lambda *args: {"ok": True, "dispatched": True, "mode": "dom"}
    assert inp2.mouse_click(100, 100) is True
    # 再次连续失败 3 次后抛出 webview_input_unresponsive
    host2.mouse_handler = lambda *args: {"ok": False, "code": "webview_timeout", "message": "timeout"}
    assert inp2.mouse_click(100, 100) is False
    assert inp2.mouse_click(100, 100) is False
    with pytest.raises(WebCloudError) as exc_info2:
        inp2.mouse_click(100, 100)
    assert exc_info2.value.code == "webview_input_unresponsive"


def test_probe_timeout_retries_once_and_maps_to_page_not_ready(fast_controller):
    host = FakeWebCloudHost()
    # 连续两次 webview_timeout -> 重试 1 次后统一归类为 webview_page_not_ready
    host.probe_responses = [
        {"ok": False, "code": "webview_timeout", "message": "probe timed out"},
        {"ok": False, "code": "webview_timeout", "message": "probe timed out"},
    ]
    ctl, _, _, _ = fast_controller(host=host)
    with pytest.raises(WebCloudError) as exc_info:
        ctl._probe_page()
    assert exc_info.value.code == "webview_page_not_ready"
    assert exc_info.value.detail == "webview_timeout"
    assert len([c for c in host.calls if c[0] == "probePage"]) == 2

    # 首次超时、重试一次成功 -> 正常返回
    host2 = FakeWebCloudHost()
    host2.probe_responses = [
        {"ok": False, "code": "webview_timeout", "message": "transient timeout"},
        make_probe(entry_state="signed_in_lobby", logged_in=True, free_min=60),
    ]
    ctl2, _, _, _ = fast_controller(host=host2)
    probe = ctl2._probe_page()
    assert probe["ok"] is True
    assert probe["entryState"] == "signed_in_lobby"


def test_startup_entry_retries_no_frame_once_then_fails_cleanly(fast_controller):
    host = FakeWebCloudHost()
    host.probe_responses = [
        # 第 1 次进入串流但始终 frameReady=False -> 触发 webview_no_frame 并重载重试 1 次
        make_probe(entry_state="game_running", logged_in=True, frame_ready=False, connected=True, started=True),
    ]
    ctl, _, _, _ = fast_controller(host=host)
    ctl._first_frame_timeout_s = 0.02
    ctl._poll_interval_s = 0.005
    with pytest.raises(WebCloudError) as exc_info:
        ctl.enter_cloud_game()
    assert exc_info.value.code == "webview_no_frame"
    # 验证确实仅重试了 1 次（1 次 setViewportMode 重载）而非无限重试
    assert ctl._reconnect_attempts == 1
    assert len(host.viewport_modes) == 1


def test_capture_error_frame_refreshes_passport_rect_and_blocks_login_on_pixelcopy_fallback(fast_controller):
    # 场景 1：进游戏时 passport_rect 曾清空为 None；回退 PixelCopy 抓大厅报错帧时刷新 probe 并拿到动态 passportRect
    host = FakeWebCloudHost()
    lobby_rect = {"x": 0.8715, "y": 0.7553, "w": 0.0764, "h": 0.0167}
    host.probe_responses = [
        make_probe(entry_state="signed_in_lobby", logged_in=True, free_min=10, passport_rect=lobby_rect),
    ]
    host.frame_responses = [
        FakeFrameResult(ok=False, errorCode="webview_no_frame", errorMessage="no video"),
        make_jpeg_frame(1733, 974, (20, 40, 60), source_size=(1733, 974), frame_seq=40),
    ]
    ctl, _, _, _ = fast_controller(host=host)
    ctl._logged_in = True
    ctl._passport_rect = None

    captured = ctl.capture_error_frame()
    assert captured is not None
    img, pos, scale = captured
    assert img.size == (1920, 1080)
    assert pos == (0, 0, 1920, 1080)
    assert scale == 1.0
    assert ctl.get_passport_rect() == lobby_rect

    # 场景 2：回退 PixelCopy 前刷新 probe 发现登录失效弹登录框 -> 绝不截屏，直接返回 None
    host2 = FakeWebCloudHost()
    host2.probe_responses = [
        make_probe(entry_state="login", logged_in=False),
    ]
    host2.frame_responses = [
        FakeFrameResult(ok=False, errorCode="webview_no_frame", errorMessage="no video"),
        make_jpeg_frame(1733, 974, (20, 40, 60), source_size=(1733, 974), frame_seq=41),
    ]
    ctl2, _, _, _ = fast_controller(host=host2)
    ctl2._logged_in = True
    assert ctl2.capture_error_frame() is None
    # 确认没有调用 PixelCopy（仅调用了第 1 次 prefer_frame=True）
    assert len(host2.capture_calls) == 1


def test_black_frame_immediately_probes_duplicate_login_and_screen_propagates_webcloud_error(fast_controller, monkeypatch):
    """顶号黑屏首帧立即触发中断探测且不消耗冷却；screen 异常捕获不得吞掉 WebCloudError。"""
    import importlib
    from unittest.mock import Mock
    screen_mod = importlib.import_module("module.screen.screen")

    host = FakeWebCloudHost()
    host.frame_responses = [
        make_rgba_frame(1920, 1080, (0, 0, 0), frame_seq=50),
        make_rgba_frame(1920, 1080, (0, 0, 0), frame_seq=51),
    ]
    host.probe_responses = [
        make_probe(entry_state="game_running", logged_in=True, connected=False, disconnected="duplicate_login"),
        make_probe(entry_state="game_running", logged_in=True, connected=False, disconnected="duplicate_login"),
    ]
    ctl, _, _, _ = fast_controller(host=host)
    ctl._started = True
    ctl._interruption_check_interval_s = 60.0
    ctl._last_interruption_check_time = time.monotonic()

    # 即使 60s 定期检查刚完成，抓到全黑整屏也会立刻触发一次探测并报 webview_disconnected
    with pytest.raises(WebCloudError) as exc1:
        ctl.capture_frame()
    assert exc1.value.code == "webview_disconnected"
    assert exc1.value.detail == "duplicate_login"

    # 确认失败未推进 _last_interruption_check_time 冷却（将冷却重置为过期后连续两次调用均直接抛错）
    ctl._last_interruption_check_time = 0.0
    with pytest.raises(WebCloudError):
        ctl.check_cloud_game_interruptions()
    assert ctl._last_interruption_check_time == 0.0

    # 验证 screen._detect_overlay_monitor_text 与 perform_operations 不再吞掉 WebCloudError
    scr = object.__new__(screen_mod.Screen)
    scr.logger = Mock()
    monkeypatch.setattr(
        screen_mod.auto,
        "take_screenshot",
        Mock(side_effect=WebCloudError("webview_disconnected", "顶号断线", detail="duplicate_login")),
    )
    with pytest.raises(WebCloudError) as exc2:
        scr._detect_overlay_monitor_text()
    assert exc2.value.code == "webview_disconnected"
    with pytest.raises(WebCloudError) as exc3:
        scr.perform_operations(["auto.take_screenshot()"])
    assert exc3.value.code == "webview_disconnected"


def test_running_disconnect_offline_reload_failure_reports_disconnected(fast_controller):
    """运行期断网触发 1/1 重连重载官方页，若离线无法加载页面应归因 webview_disconnected。"""
    host = FakeWebCloudHost()
    host.probe_responses = [
        make_probe(entry_state="game_running", logged_in=True, connected=False, disconnected="network"),
        make_probe(entry_state="game_running", logged_in=True, connected=False, disconnected="network"),
    ]
    ctl, _, _, _ = fast_controller(host=host)
    ctl._page_ready = True
    ctl._last_interruption_check_time = 0.0
    host.ensurePageReady = lambda *args, **kwargs: json.dumps(
        {"ok": False, "code": "webview_page_not_ready", "message": "offline chrome-error"}
    )

    with pytest.raises(WebCloudError) as exc_info:
        ctl.check_cloud_game_interruptions(force=True)
    assert exc_info.value.code == "webview_disconnected"


def test_fresh_startup_reloads_when_previous_run_left_disconnect_dialog(fast_controller):
    """新一轮开局若复用 WebView 残留上一轮断线/网络错误弹窗，应重载官方页清理现场且不消耗本轮重连额度。"""
    host = FakeWebCloudHost()
    host.probe_responses = [
        make_probe(entry_state="signed_in_lobby", logged_in=True, free_min=30, disconnected="network"),
        make_probe(entry_state="signed_in_lobby", logged_in=True, free_min=30),
        make_probe(entry_state="game_running", logged_in=True, frame_ready=True, connected=True, started=True),
    ]
    ctl, _, _, _ = fast_controller(host=host)
    assert ctl.enter_cloud_game() is True
    assert host.viewport_modes == ["game_1080"]
    assert ctl._reconnect_attempts == 0


@pytest.mark.parametrize("stale_probe", [
    make_probe(entry_state="select_queue", logged_in=True, free_min=30, paid_min=20),
    make_probe(entry_state="signed_in_lobby", logged_in=True, free_min=30, paid_confirm=True),
    make_probe(entry_state="signed_in_lobby", logged_in=True, free_min=0, insufficient_time=True),
    make_probe(entry_state="game_running", logged_in=True, disconnected="duplicate_login"),
])
def test_fresh_startup_reloads_when_previous_run_left_modal(fast_controller, stale_probe):
    """新一轮开局若复用 WebView 仍残留队列选择、付费确认、时长不足或终态断线弹窗，应先重载回到干净大厅。"""
    host = FakeWebCloudHost()
    host.probe_responses = [
        stale_probe,
        make_probe(entry_state="signed_in_lobby", logged_in=True, free_min=30, paid_min=20),
        make_probe(entry_state="game_running", logged_in=True, frame_ready=True, connected=True, started=True),
    ]
    ctl, _, _, _ = fast_controller(host=host)
    assert ctl.enter_cloud_game() is True
    assert host.viewport_modes == ["game_1080"]
    assert ctl._reconnect_attempts == 0
    assert any("clickEnter({signedInLobbyOnly:true})" in s for s in host.eval_scripts)


def test_fresh_startup_persisting_insufficient_time_after_reload_still_raises(fast_controller):
    """重载清理后若官方页仍弹出时长不足弹窗，应正常报 cloud_time_exhausted。"""
    host = FakeWebCloudHost()
    host.probe_responses = [
        make_probe(entry_state="signed_in_lobby", logged_in=True, free_min=0, insufficient_time=True),
        make_probe(entry_state="signed_in_lobby", logged_in=True, free_min=0, insufficient_time=True),
    ]
    ctl, _, _, _ = fast_controller(host=host)
    with pytest.raises(WebCloudError) as exc:
        ctl.enter_cloud_game()
    assert exc.value.code == "cloud_time_exhausted"
    assert host.viewport_modes == ["game_1080"]


def test_frame_failure_offline_reconnect_lobby_timeout_reports_disconnected(fast_controller):
    """运行期取帧失败后断线重连，若离线卡在大厅超时也应归因 webview_disconnected。"""
    host = FakeWebCloudHost()
    host.frame_responses = [
        FakeFrameResult(ok=False, errorCode="webview_no_frame", errorMessage="no video"),
    ]
    host.probe_responses = [
        make_probe(entry_state="game_running", logged_in=True, connected=False, disconnected="network"),
        make_probe(entry_state="signed_in_lobby", logged_in=True, free_min=30),
        make_probe(entry_state="signed_in_lobby", logged_in=True, free_min=30),
        make_probe(entry_state="signed_in_lobby", logged_in=True, free_min=30),
    ]
    ctl, _, _, _ = fast_controller(host=host)
    ctl._started = True
    ctl._lobby_leave_timeout_s = 0.01
    with pytest.raises(WebCloudError) as exc_info:
        ctl.capture_frame()
    assert exc_info.value.code == "webview_disconnected"


def test_relative_move_transient_unlocked_does_not_trip_unresponsive(fast_controller):
    """不可知域切界面瞬间出现 cursor_not_locked / game_menu_open 时只返回 False，不触发连续失败中止。"""
    host = FakeWebCloudHost()
    ctl, _, _, _ = fast_controller(host=host)
    inp = ctl.get_input_handler()

    for code in ("cursor_not_locked", "game_menu_open"):
        host.sendRelativeMove = lambda dx, dy, timeout, c=code: json.dumps(
            {"ok": False, "code": c, "message": c}
        )
        for _ in range(5):
            assert inp.mouse_move_relative(200, 0) is False
        assert inp._consecutive_dispatch_failures == 0


def test_compatible_mode_prompt_requires_enabling_when_disabled(fast_controller):
    """用户关闭兼容模式且运行中弹出兼容模式提示时，应立即报 webview_compatible_mode_required 且不白费重连。"""
    host = FakeWebCloudHost()
    host.probe_responses = [
        make_probe(
            entry_state="game_running",
            logged_in=True,
            connected=True,
            compatible_mode_prompt=True,
            disconnected="compatible_mode_prompt",
        ),
    ]
    ctl, _, _, _ = fast_controller(cfg_overrides={"cloud_game_compatible_mode": False}, host=host)
    ctl._page_ready = True
    ctl._started = True
    ctl._last_interruption_check_time = 0.0

    with pytest.raises(WebCloudError) as exc_info:
        ctl.check_cloud_game_interruptions(force=True)
    assert exc_info.value.code == "webview_compatible_mode_required"
    assert ctl._reconnect_attempts == 0


def test_render_failed_when_compatible_mode_enabled_retries_once_then_reports_render_failed(fast_controller):
    """已开启兼容模式仍发生渲染失败时，先尝试重连一次，再次失败应归因 webview_render_failed 而非网络断线。"""
    host = FakeWebCloudHost()
    host.probe_responses = [
        # 第一次检测触发 render_failed -> 触发 1/1 重连
        make_probe(entry_state="game_running", logged_in=True, connected=True, disconnected="render_failed"),
        # 重连进入 startup_entry：先探到旧断线弹窗 -> 重载官方页 -> 大厅 -> 进游戏
        make_probe(entry_state="game_running", logged_in=True, connected=True, disconnected="render_failed"),
        make_probe(entry_state="signed_in_lobby", logged_in=True, free_min=30),
        make_probe(entry_state="game_running", logged_in=True, frame_ready=True, connected=True, started=True),
        # 重连后再次触发 render_failed -> 已无重连额度，直接报 webview_render_failed
        make_probe(entry_state="game_running", logged_in=True, connected=True, disconnected="render_failed"),
    ]
    ctl, _, _, _ = fast_controller(cfg_overrides={"cloud_game_compatible_mode": True}, host=host)
    ctl._page_ready = True
    ctl._started = True
    ctl._last_interruption_check_time = 0.0

    ctl.check_cloud_game_interruptions(force=True)
    assert ctl._reconnect_attempts == 1
    assert any("compatibleMode:true" in js for js in host.eval_scripts)

    with pytest.raises(WebCloudError) as exc_info:
        ctl.check_cloud_game_interruptions(force=True)
    assert exc_info.value.code == "webview_render_failed"


def test_stream_settings_reload_once_when_store_unavailable_and_storage_changed(fast_controller):
    """大厅尚未挂载 settings Pinia store 但 localStorage 发生变更时，重载一次官方页确保配置生效。"""
    host = FakeWebCloudHost()
    host.probe_responses = [
        make_probe(entry_state="signed_in_lobby", logged_in=True, free_min=30),
        make_probe(entry_state="signed_in_lobby", logged_in=True, free_min=30),
        make_probe(entry_state="game_running", logged_in=True, frame_ready=True, connected=True, started=True),
    ]
    apply_calls = 0

    def custom_eval(script):
        nonlocal apply_calls
        if "applyStreamSettings" in script:
            apply_calls += 1
            if apply_calls == 1:
                return {"ok": True, "value": {"ok": True, "appliedViaStore": False, "storageChanged": True, "compatibleMode": True}}
            return {"ok": True, "value": {"ok": True, "appliedViaStore": True, "storageChanged": False, "compatibleMode": True}}
        return {"ok": True, "value": True}

    host.eval_handler = custom_eval
    ctl, _, _, _ = fast_controller(cfg_overrides={"cloud_game_compatible_mode": True}, host=host)
    assert ctl.enter_cloud_game() is True
    assert apply_calls == 2
    assert host.viewport_modes == ["game_1080"]
    assert any("gameLang:'zh-CN'" in s for s in host.eval_scripts)


def test_stream_settings_reload_once_when_initial_local_storage_added_game_lang(fast_controller):
    """初始 localStorage 注入写入了 clgm_web_app_settings（如补写 gameLang）且 Pinia 尚未就绪时，仍应重载官方页使其生效。"""
    host = FakeWebCloudHost()
    host.probe_responses = [
        make_probe(entry_state="signed_in_lobby", logged_in=True, free_min=30),
        make_probe(entry_state="signed_in_lobby", logged_in=True, free_min=30),
        make_probe(entry_state="game_running", logged_in=True, frame_ready=True, connected=True, started=True),
    ]
    apply_calls = 0

    def custom_eval(script):
        nonlocal apply_calls
        if "applyStreamSettings" in script:
            apply_calls += 1
            if apply_calls == 1:
                return {"ok": True, "value": {"ok": True, "appliedViaStore": False, "storageChanged": False, "compatibleMode": True}}
            return {"ok": True, "value": {"ok": True, "appliedViaStore": True, "storageChanged": False, "compatibleMode": True, "gameLang": "zh-CN"}}
        if "settingsChanged" in script:
            return {"ok": True, "value": {"ok": True, "settingsChanged": True}}
        return {"ok": True, "value": True}

    host.eval_handler = custom_eval
    ctl, _, _, _ = fast_controller(cfg_overrides={"cloud_game_compatible_mode": True}, host=host)
    assert ctl.enter_cloud_game() is True
    assert apply_calls == 2
    assert host.viewport_modes == ["game_1080"]


def test_unlimited_queue_time_waits_without_timeout_until_game_ready(fast_controller, monkeypatch):
    """cloud_game_max_queue_time=0 时（无限制）长时间排队不主动超时，进入游戏后正常完成启动。"""
    clock = [100.0]
    monkeypatch.setattr("module.game.android_cloud.time.monotonic", lambda: clock[0])
    monkeypatch.setattr("module.game.android_cloud.time.sleep", lambda _s: None)

    host = FakeWebCloudHost()
    step = [0]

    def next_probe():
        step[0] += 1
        if step[0] == 1:
            return make_probe(entry_state="signed_in_lobby", logged_in=True, free_min=30)
        if step[0] <= 4:
            clock[0] += 3600.0  # 推进 3 小时（远超 120 分钟）
            return make_probe(entry_state="in_queue", logged_in=True, queuing=True, wait_text="预计等待 30 分钟以上")
        return make_probe(entry_state="game_running", logged_in=True, frame_ready=True, connected=True, started=True)

    host.probe_responses = [next_probe]
    ctl, _, bridge, _ = fast_controller(cfg_overrides={"cloud_game_max_queue_time": 0}, host=host)

    assert ctl._get_max_queue_minutes() == 0.0
    assert ctl.enter_cloud_game() is True
    assert clock[0] > 10_000.0
    assert ("queue", "预计等待 30 分钟以上") in bridge.cloud_states
    assert ("game", None) in bridge.cloud_states


def test_change_auto_battle_fetches_uid_via_poll_and_writes_speedup(fast_controller):
    """安卓网页云游戏首次无 App_LastUserID 时应轮询网页角色接口补全 UID，切号合并且日志不泄露 UID。"""
    import shutil
    import subprocess

    node = shutil.which("node")
    host = FakeWebCloudHost()
    poll_count = 0
    write_scripts: list[str] = []

    def custom_eval(script):
        nonlocal poll_count
        if "startGameUidFetch" in script:
            return {"ok": True, "value": {"ok": True, "reqId": "uid_1", "done": False, "uids": []}}
        if "readGameUidFetch" in script:
            poll_count += 1
            if poll_count == 1:
                return {"ok": True, "value": {"ok": True, "reqId": "uid_1", "done": False, "uids": []}}
            return {"ok": True, "value": {"ok": True, "reqId": "uid_1", "done": True, "uids": ["100000001", "0", "bad"]}}
        if "OtherSettings_AutoBattleOpen" in script:
            write_scripts.append(script)
            return {"ok": True, "value": {"ok": True, "hasUid": True, "uidCount": 1}}
        return {"ok": True, "value": True}

    host.eval_handler = custom_eval
    ctl, _, _, _ = fast_controller(host=host)
    ctl.change_auto_battle(True)

    assert poll_count == 2
    assert len(write_scripts) == 1
    assert '"100000001"' in write_scripts[0]
    for call_args in ctl.logger.debug.call_args_list + ctl.logger.info.call_args_list + ctl.logger.warning.call_args_list:
        assert "100000001" not in str(call_args)

    # 在真实 Node.js 中执行下发的写入脚本，验证首次空 localStorage 与已有 App_LastUserID 合并场景
    if node:
        runner = r"""
const script = process.argv[1];
const storage = new Map();
global.window = {
  localStorage: {
    getItem: (k) => (storage.has(k) ? storage.get(k) : null),
    setItem: (k, v) => { storage.set(k, String(v)); },
  },
};
const r1 = eval(script);
const firstSave = JSON.parse(JSON.parse(storage.get('cg_hkrpg_cn_cloudData')).value.RPGCloudSave);
firstSave.IntDicts.App_LastUserID = 100000009;
storage.set('cg_hkrpg_cn_cloudData', JSON.stringify({ value: { RPGCloudSave: JSON.stringify(firstSave) } }));
const r2 = eval(script);
const mergedSave = JSON.parse(JSON.parse(storage.get('cg_hkrpg_cn_cloudData')).value.RPGCloudSave);
process.stdout.write(JSON.stringify({ r1, firstSave, r2, mergedSave }));
"""
        proc = subprocess.run(
            [node, "-e", runner, write_scripts[0]],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
            timeout=15,
        )
        out = json.loads(proc.stdout)
        assert out["r1"]["hasUid"] is True
        assert out["firstSave"]["IntDicts"]["OtherSettings_AutoBattleOpen"] == 1
        assert out["firstSave"]["IntDicts"]["OtherSettings_IsSaveBattleSpeed"] == 1
        assert out["firstSave"]["IntDicts"]["User_100000001_SpeedUpOpen"] == 1
        assert out["mergedSave"]["IntDicts"]["App_LastUserID"] == 100000009
        assert out["mergedSave"]["IntDicts"]["User_100000009_SpeedUpOpen"] == 1
        assert out["mergedSave"]["IntDicts"]["User_100000001_SpeedUpOpen"] == 1


def test_change_auto_battle_fetch_uid_degrades_gracefully_and_propagates_terminal_errors(fast_controller):
    """UID 拉取超时或非致命错误应静默降级继续写入自动战斗，渲染崩溃等致命错误必须上抛。"""
    # 1. 持续未完成直至轮询上限 -> 仍完成 localStorage 写入，并输出下次配置提示
    host = FakeWebCloudHost()
    wrote = []

    def pending_forever(script):
        if "startGameUidFetch" in script:
            return {"ok": True, "value": {"ok": True, "reqId": "uid_1", "done": False, "uids": []}}
        if "readGameUidFetch" in script:
            return {"ok": True, "value": {"ok": True, "reqId": "uid_1", "done": False, "uids": []}}
        if "OtherSettings_AutoBattleOpen" in script:
            wrote.append(script)
            return {"ok": True, "value": {"ok": True, "hasUid": False, "uidCount": 0}}
        return {"ok": True, "value": True}

    host.eval_handler = pending_forever
    ctl, _, _, _ = fast_controller(host=host)
    ctl.change_auto_battle(True)
    assert len(wrote) == 1
    assert ctl.logger.info.called

    # 2. 致命错误 webview_render_gone 必须向上抛出，不能被吞掉
    host2 = FakeWebCloudHost()
    host2.eval_handler = lambda _script: {"ok": False, "code": "webview_render_gone", "message": "render died"}
    ctl2, _, _, _ = fast_controller(host=host2)
    with pytest.raises(WebCloudError) as exc_info:
        ctl2.change_auto_battle(True)
    assert exc_info.value.code == "webview_render_gone"


def test_keep_playing_throttles_in_capture_frame_and_skips_error_frame(fast_controller, monkeypatch):
    """安卓网页云游戏：活跃取帧时每 60s 节流保活，错误截图不保活，非致命异常降级、致命错误上抛。"""
    from module.game import android_cloud as android_cloud_module

    now = [300.0]
    monkeypatch.setattr(android_cloud_module.time, "monotonic", lambda: now[0])

    host = FakeWebCloudHost()
    keep_evals: list[str] = []

    def custom_eval(script):
        if "keepPlaying" in script:
            keep_evals.append(script)
            return {"ok": True, "value": {"ok": True, "sent": True, "via": "pinia.onAnyAction"}}
        return {"ok": True, "value": True}

    host.eval_handler = custom_eval
    host.frame_responses = [
        make_rgba_frame(1920, 1080, (20, 40, 60, 255), frame_seq=1),
        make_rgba_frame(1920, 1080, (20, 40, 60, 255), frame_seq=2),
        make_rgba_frame(1920, 1080, (20, 40, 60, 255), frame_seq=3),
        make_rgba_frame(1920, 1080, (20, 40, 60, 255), frame_seq=4),
    ]
    ctl, _, _, _ = fast_controller(host=host)
    ctl._started = True
    ctl._logged_in = True
    ctl._last_interruption_check_time = now[0]

    # 1. 首帧触发一次保活；节流窗口内不重复触发；满 60s 后再次触发
    ctl.capture_frame()
    assert len(keep_evals) == 1

    now[0] += 30.0
    ctl.capture_frame()
    assert len(keep_evals) == 1

    now[0] += 30.0
    ctl._last_interruption_check_time = now[0]
    ctl.capture_frame()
    assert len(keep_evals) == 2

    # 2. capture_error_frame（check_interruptions=False）即使已超过 60s 也不发送保活
    now[0] += 120.0
    err_cap = ctl.capture_error_frame()
    assert err_cap is not None
    assert len(keep_evals) == 2

    # 3. 非致命错误静默降级不阻断运行
    host.eval_handler = lambda _s: {"ok": False, "code": "bridge_error", "message": "temporary error"}
    assert ctl.keep_playing(force=True) is False

    # 4. 致命错误 webview_render_gone 必须上抛
    host.eval_handler = lambda _s: {"ok": False, "code": "webview_render_gone", "message": "render died"}
    with pytest.raises(WebCloudError) as exc_info:
        ctl.keep_playing(force=True)
    assert exc_info.value.code == "webview_render_gone"



