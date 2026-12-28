"""macOS 系统内置浏览器（WebKit / WKWebView）云游戏控制器与输入层测试。"""

from __future__ import annotations

import base64
import io
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

from PIL import Image
import pytest

from module.automation.webkit_input import WebKitCloudInput
from module.config.config import default_config_overrides
from module.game.cloud import (
    CloudGameController,
    CloudGameDisconnectedError,
    CloudGameZeroDurationError,
)
from module.game import cloud_webkit
from module.game.cloud_webkit import (
    WEBKIT_HOST_EXECUTABLE_NAME,
    WebKitCloudSession,
    WebKitHostClient,
    compute_webkit_profile_ids,
    is_webkit_supported_platform,
    resolve_webkit_bridge_path,
)
from utils.pause import RunStopRequested


def _make_png_bytes(width: int = 32, height: int = 18, color=(80, 140, 220)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color).save(buf, format="PNG")
    return buf.getvalue()


def _make_jpeg_bytes(width: int = 1920, height: int = 1080, color=(40, 90, 160)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color).save(buf, format="JPEG", quality=90)
    return buf.getvalue()


def _make_controller(browser_type: str = "webkit", **cfg_overrides) -> CloudGameController:
    cfg_dict = {
        "script_path": None,
        "browser_type": browser_type,
        "browser_headless_enable": True,
        "browser_headless_restart_on_not_logged_in": True,
        "browser_persistent_enable": True,
        "browser_dump_cookies_enable": False,
        "cloud_game_fullscreen_enable": False,
        "cloud_game_use_paid_time": False,
        "cloud_game_max_queue_time": 1,
        "cloud_game_login_timeout": 1,
        "auto_battle_detect_enable": False,
    }
    cfg_dict.update(cfg_overrides)
    cfg = SimpleNamespace(**cfg_dict)
    cfg.get_value = lambda k, default=None: getattr(cfg, k, default)
    logger = MagicMock()
    return CloudGameController(cfg=cfg, logger=logger)


# ---------- 1. 平台判定、默认配置与 Profile 标识 ----------

def test_platform_support_and_default_config_overrides():
    assert is_webkit_supported_platform("darwin", "arm64") is True
    assert is_webkit_supported_platform("darwin", "x86_64") is False
    assert is_webkit_supported_platform("win32", "AMD64") is False
    assert is_webkit_supported_platform("linux", "aarch64") is False

    assert default_config_overrides("darwin", "arm64") == {
        "browser_type": "webkit",
        "cloud_game_fullscreen_enable": False,
    }
    assert default_config_overrides("darwin", "x86_64") == {}
    assert default_config_overrides("win32", "AMD64") == {}
    assert default_config_overrides("linux", "x86_64") == {}


def test_profile_ids_are_deterministic_and_isolated(tmp_path):
    dir_a = tmp_path / "userdata_a" / "WebKit"
    dir_b = tmp_path / "userdata_b" / "WebKit"
    ids_a1 = compute_webkit_profile_ids(dir_a)
    ids_a2 = compute_webkit_profile_ids(str(dir_a) + os.sep + ".")
    ids_b = compute_webkit_profile_ids(dir_b)

    assert ids_a1 == ids_a2
    assert ids_a1 != ids_b
    assert len(ids_a1[0]) == 16
    assert len(ids_a1[1]) == 36


def test_webkit_bridge_asset_exists_and_contains_core_api():
    bridge = resolve_webkit_bridge_path()
    assert bridge.is_file()
    source = bridge.read_text(encoding="utf-8")
    for token in (
        "window.__m7aWebKitBridge",
        "dismissWebOverlays",
        "captureFrame",
        "relativeMove",
        "keyAction",
        "mouseAction",
        "releaseAll",
        "keepPlaying",
        "stopGame",
        "setBackgroundMute",
        "setClipboardText",
        "changeAutoBattle",
        "changeAutoBattleAsync",
        "fetchGameUids",
        ".clg-coin-prior-choose-dialog",
        ".coin-prior-choose-item, .coin-prior-choose-item-include-info",
        "是否使用星云币时长进入游戏",
        "leave_queue",
        "退出排队后再次进入将重新排队",
        "obj.gameLang = 'zh-CN'",
        "settings/gameLang",
    ):
        assert token in source


# ---------- 2. CloudGameController 路由与非 macOS 报错 ----------

def test_controller_routes_input_handler_and_capabilities():
    ctrl_webkit = _make_controller(browser_type="webkit")
    assert isinstance(ctrl_webkit.get_input_handler(), WebKitCloudInput)
    assert ctrl_webkit.is_session_active() is False

    ctrl_chrome = _make_controller(browser_type="chrome")
    assert not isinstance(ctrl_chrome.get_input_handler(), WebKitCloudInput)


def test_non_macos_webkit_start_fails_gracefully(monkeypatch):
    ctrl = _make_controller(browser_type="webkit")
    monkeypatch.setattr(cloud_webkit, "is_webkit_supported_platform", lambda *a, **k: False)
    assert ctrl.start_game_process(headless=True) is False
    assert any("仅支持" in str(call) for call in ctrl.logger.error.call_args_list)


# ---------- 3. WebKitCloudInput 契约测试 ----------

class _FakeSession:
    def __init__(self, responses=None):
        self.connected = True
        self.calls: list[tuple[str, str]] = []
        self.responses = list(responses or [])

    def is_connected(self) -> bool:
        return self.connected

    def eval_js(self, script: str, *, timeout: float = 8.0):
        self.calls.append(("sync", script))
        return self.responses.pop(0) if self.responses else {"ok": True}

    def eval_async_js(self, script: str, *, timeout: float = 10.0):
        self.calls.append(("async", script))
        return self.responses.pop(0) if self.responses else {"ok": True}


def test_webkit_input_mouse_keyboard_relative_and_secretly_write():
    session = _FakeSession()
    ctrl = _make_controller(browser_type="webkit")
    ctrl._webkit_session = session
    inp = WebKitCloudInput(cloud_game=ctrl, logger=ctrl.logger)

    assert inp.mouse_move(100, 200) is True
    assert (inp.last_x, inp.last_y) == (100.0, 200.0)
    inp.mouse_click(320, 480)
    assert inp.mouse_down(10, 20) is True
    assert inp.mouse_up() is True
    assert inp.press_mouse(0.05) is True
    assert inp.mouse_drag(100, 100, 300, 100, duration=0.05) is True
    inp.mouse_scroll(2, direction=-1, pause=False)

    assert inp.press_key("esc", wait_time=0.05) is True
    assert inp.press_key_down("w") is True
    assert inp.press_key_up("w") is True
    assert inp.secretly_press_key("f1", wait_time=0.04) is True

    # secretly_write 大写与符号会自动夹带 shift down / up
    session.calls.clear()
    assert inp.secretly_write("Ab!", interval=0.001) is True
    joined = "\n".join(script for _, script in session.calls)
    assert '"key": "shift"' in joined
    assert '"key": "a"' in joined
    assert '"key": "b"' in joined
    assert '"key": "1"' in joined

    # 不支持的非 ASCII 字符立即中止返回 False
    assert inp.secretly_write("中文", interval=0.001) is False


def test_webkit_input_relative_move_falls_back_to_sdk_and_rejects_nan():
    session = _FakeSession(responses=[{"ok": False, "error": "no_player"}, {"ok": True, "mode": "sdk"}])
    ctrl = _make_controller(browser_type="webkit")
    ctrl._webkit_session = session
    inp = WebKitCloudInput(cloud_game=ctrl, logger=ctrl.logger)

    assert inp.mouse_move_relative(240, 0) is True
    assert len(session.calls) == 2
    assert '"mode": "shim"' in session.calls[0][1]
    assert '"mode": "sdk"' in session.calls[1][1]

    with pytest.raises(ValueError):
        inp.mouse_move_relative(float("nan"), 0)


def test_webkit_input_releases_all_on_run_stop_requested():
    ctrl = _make_controller(browser_type="webkit")
    released = []

    class _StoppingSession(_FakeSession):
        def eval_async_js(self, script: str, *, timeout: float = 10.0):
            raise RunStopRequested()

        def eval_js(self, script: str, *, timeout: float = 8.0):
            released.append(script)
            return {"ok": True}

    ctrl._webkit_session = _StoppingSession()
    inp = WebKitCloudInput(cloud_game=ctrl, logger=ctrl.logger)

    with pytest.raises(RunStopRequested):
        inp.press_key("w", wait_time=0.05)
    assert any("releaseAll" in call for call in released)


# ---------- 4. WebKitCloudSession 状态机、登录切窗、0 时长、抓帧与退房 ----------

def test_webkit_session_stealth_login_switches_visible_then_back_to_stealth(monkeypatch):
    ctrl = _make_controller(
        browser_type="webkit",
        browser_headless_enable=True,
        browser_headless_restart_on_not_logged_in=True,
    )
    ctrl._preserve_browser_on_exit = False
    session = WebKitCloudSession(ctrl)
    session._current_headless = True
    window_modes: list[str] = []

    # 模拟登录态从 False -> True（内层轮询确认 + 外层复核），随后余额 60 分钟，点击进入直接进 game_running
    login_states = iter([False, True, True])
    entry_sequence = iter([
        {"state": "login", "loggedInMarker": False, "loginIframeMarker": True},
        {"state": "signed_in_lobby", "paidMinutes": 0, "freeMinutes": 60},
        {"state": "game_running", "videoReady": True},
        {"state": "game_running", "videoReady": True},
    ])

    fake_client = MagicMock()
    fake_client.request_json.side_effect = lambda path, payload=None, timeout=10.0: (
        window_modes.append(payload["mode"]) or {"ok": True, "headless": payload["mode"] == "stealth"}
        if path == "/window_mode"
        else {"ok": True, "renderGone": False}
    )
    session.client = fake_client

    monkeypatch.setattr(session, "_sleep_cancellable", lambda _: None)
    monkeypatch.setattr(session, "_check_login", lambda timeout=5.0: next(login_states))
    monkeypatch.setattr(session, "_read_entry_info", lambda timeout=4.0: next(entry_sequence))
    monkeypatch.setattr(session, "dismiss_web_overlays", lambda: False)
    monkeypatch.setattr(session, "wake_video_playback", lambda: {"ok": True})
    monkeypatch.setattr(session, "_lobby_action", lambda action, opts=None: {"ok": True})

    assert session.enter_cloud_game() is True
    assert window_modes == ["visible", "stealth"]


def test_webkit_session_zero_duration_raises(monkeypatch):
    ctrl = _make_controller(browser_type="webkit")
    session = WebKitCloudSession(ctrl)
    session.client = MagicMock()
    session.client.request_json.return_value = {"ok": True, "renderGone": False}

    monkeypatch.setattr(session, "_sleep_cancellable", lambda _: None)
    monkeypatch.setattr(session, "_check_login", lambda timeout=5.0: True)
    monkeypatch.setattr(
        session,
        "_read_entry_info",
        lambda timeout=4.0: {"state": "signed_in_lobby", "paidMinutes": 0, "freeMinutes": 0},
    )

    with pytest.raises(CloudGameZeroDurationError):
        session.enter_cloud_game()


def test_webkit_session_render_fail_recovery_is_bounded(monkeypatch):
    ctrl = _make_controller(browser_type="webkit")
    session = WebKitCloudSession(ctrl)
    reloads = []

    fake_client = MagicMock()

    def _req(path, payload=None, timeout=10.0):
        if path == "/reload":
            reloads.append(path)
        return {"ok": True, "renderGone": False}

    fake_client.request_json.side_effect = _req
    session.client = fake_client

    monkeypatch.setattr(session, "_sleep_cancellable", lambda _: None)
    monkeypatch.setattr(session, "_wait_game_page_loaded", lambda *a, **k: None)
    monkeypatch.setattr(session, "dismiss_web_overlays", lambda: False)
    monkeypatch.setattr(session, "_lobby_action", lambda action, opts=None: {"ok": True})
    monkeypatch.setattr(
        session,
        "_read_entry_info",
        lambda timeout=4.0: {"state": "game_loading", "renderFailedDialog": True},
    )

    assert session._finish_cloud_entry(waiting_state="game_loading") is False
    assert len(reloads) == session.MAX_RENDER_FAIL_RECOVERIES


def test_webkit_session_capture_frame_format_selection_and_crash_detection():
    ctrl = _make_controller(browser_type="webkit")
    session = WebKitCloudSession(ctrl)
    calls: list[dict] = []

    fake_client = MagicMock()

    def _bin(path, payload=None, timeout=10.0):
        calls.append(payload or {})
        fmt = (payload or {}).get("format", "jpeg")
        if fmt == "png":
            return _make_png_bytes(192, 108), {"x-m7a-source-width": "1920", "x-m7a-source-height": "1080"}, None
        return _make_jpeg_bytes(1920, 1080), {"x-m7a-source-width": "1920", "x-m7a-source-height": "1080"}, None

    fake_client.request_binary.side_effect = _bin
    fake_client.request_json.return_value = {"ok": True, "renderGone": False}
    session.client = fake_client

    # 全屏抓帧走 jpeg
    img, pos, scale = session.capture_frame((0, 0, 1, 1))
    assert calls[-1]["format"] == "jpeg"
    assert img.size == (1920, 1080)
    assert pos == (0, 0, 1920, 1080)
    assert scale == 1

    # 极小区域裁剪 (<2.5% 面积) 自动走无损 png
    img2, pos2, _ = session.capture_frame((0.1, 0.2, 0.1, 0.1))
    assert calls[-1]["format"] == "png"
    assert img2.size == (192, 108)
    assert pos2 == (192, 216, 192, 108)

    # 渲染进程终止抛 CloudGameDisconnectedError
    fake_client.request_binary.side_effect = lambda *a, **k: (None, {}, {"ok": False, "error": "capture_timeout"})
    fake_client.request_json.return_value = {"ok": True, "renderGone": True}
    with pytest.raises(CloudGameDisconnectedError):
        session.capture_frame((0, 0, 1, 1))


def test_webkit_session_stop_game_releases_stops_and_quits(monkeypatch):
    ctrl = _make_controller(browser_type="webkit")
    session = WebKitCloudSession(ctrl)
    eval_scripts: list[str] = []
    http_paths: list[str] = []

    fake_client = MagicMock()

    def _req(path, payload=None, timeout=10.0):
        http_paths.append(path)
        if path == "/eval":
            eval_scripts.append(payload["script"])
            return {"ok": True, "result": {"ok": True}}
        if path == "/probe":
            return {"ok": True, "result": {"probe": {"pinia": {"clientConnect": False}}, "entry": {"videoReady": False}}}
        return {"ok": True}

    fake_client.request_json.side_effect = _req
    session.client = fake_client
    monkeypatch.setattr(session, "close_all_m7a_hosts", lambda **_: [])

    assert session.stop_game() is True
    assert any("releaseAll" in s for s in eval_scripts)
    assert any("stopGame" in s for s in eval_scripts)
    assert "/flush_cookies" in http_paths
    assert "/quit" in http_paths
    assert session.is_connected() is False


def test_webkit_session_stop_game_leaves_queue_before_quit(monkeypatch):
    ctrl = _make_controller(browser_type="webkit")
    session = WebKitCloudSession(ctrl)
    session._queue_deadline = 999.0
    session._entry_request = "sent"
    session._paid_time = 30

    now = [0.0]
    sleeps = []
    monkeypatch.setattr(cloud_webkit.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(cloud_webkit.time, "sleep", lambda s: (sleeps.append(s), now.__setitem__(0, now[0] + s)))

    leave_steps = iter([
        {"ok": True, "action": "clicked_quit", "queuing": True},
        {"ok": True, "action": "confirm_leave_queue", "queuing": False},
    ])
    actions = []
    fake_client = MagicMock()

    def _req(path, payload=None, timeout=10.0):
        if path == "/eval":
            script = payload["script"]
            if "leave_queue" in script:
                res = next(leave_steps)
                actions.append(("leave_queue", res["action"]))
                return {"ok": True, "result": res}
            if "stopGame" in script:
                actions.append(("stopGame", None))
            return {"ok": True, "result": {"ok": True}}
        if path == "/probe":
            return {"ok": True, "result": {"probe": {"pinia": {"clientConnect": False}}, "entry": {"videoReady": False}}}
        if path == "/quit":
            actions.append(("quit", None))
        return {"ok": True}

    fake_client.request_json.side_effect = _req
    session.client = fake_client
    monkeypatch.setattr(session, "close_all_m7a_hosts", lambda **_: [])

    assert session.stop_game() is True
    assert actions[:3] == [
        ("leave_queue", "clicked_quit"),
        ("leave_queue", "confirm_leave_queue"),
        ("stopGame", None),
    ]
    assert ("quit", None) in actions
    assert any(s >= 0.5 for s in sleeps)
    assert session._queue_deadline is None
    assert session._entry_request is None
    assert session._paid_time == 0


def test_webkit_is_game_running_clears_stale_client_after_window_close(monkeypatch):
    """复现并回归验证：手动关闭 WebKit 窗口后，is_game_running() 必须回收已退出进程并返回 False。"""
    ctrl = _make_controller(browser_type="webkit")
    session = ctrl._get_webkit_session()

    fake_proc = MagicMock()
    fake_proc.pid = 43210
    fake_proc.poll.return_value = None
    fake_client = MagicMock()
    fake_client.pid = 43210
    fake_client.request_json.return_value = {"ok": True, "pid": 43210}

    session._proc = fake_proc
    session.client = fake_client
    monkeypatch.setattr(session, "get_m7a_hosts", lambda headless=None: [])

    # 窗口仍在运行 -> True
    assert ctrl.is_game_running() is True
    assert session.is_connected() is True

    # 用户手动关闭窗口，子进程退出 -> 自动回收并清理 client，返回 False
    fake_proc.poll.return_value = 0
    assert ctrl.is_game_running() is False
    assert session.is_connected() is False
    assert session.client is None
    assert session._proc is None

    # 外部附着场景下端口连接拒绝也应清理失效 client 并返回 False
    dead_client = MagicMock()
    dead_client.pid = 999999
    dead_client.request_json.side_effect = ConnectionRefusedError("closed")
    session.client = dead_client
    assert ctrl.is_game_running() is False
    assert session.client is None


def test_webkit_reload_and_wait_ignores_stale_pre_reload_dom(monkeypatch):
    """复现并回归验证：/reload 触发后必须等待 navCommitSeq 推进且 pageInstanceId 更新，绝不读旧页面。"""
    ctrl = _make_controller(browser_type="webkit")
    session = WebKitCloudSession(ctrl)

    commit_seq = 1
    status_polls = 0
    entry_polls = 0

    fake_client = MagicMock()

    def _req(path, payload=None, timeout=10.0):
        nonlocal commit_seq, status_polls, entry_polls
        if path == "/reload":
            return {"ok": True, "prevCommitSeq": commit_seq, "prevFinishSeq": 1}
        if path == "/status":
            status_polls += 1
            # 前两次轮询模拟 reload 尚未 commit，仍处于旧页面
            if status_polls >= 3:
                commit_seq = 2
            return {"ok": True, "navCommitSeq": commit_seq, "isLoading": commit_seq < 2}
        if path == "/probe":
            entry_polls += 1
            if entry_polls == 1:
                # _reload_and_wait 刷新前读取旧页 ID
                return {
                    "ok": True,
                    "result": {
                        "probe": {},
                        "entry": {"pageInstanceId": "p_old", "backgroundLoaded": True, "state": "signed_in_lobby"},
                    },
                }
            if entry_polls == 2:
                # 即使 commit_seq 已递增，若仍残留旧 pageInstanceId 也必须继续等待
                return {
                    "ok": True,
                    "result": {
                        "probe": {},
                        "entry": {"pageInstanceId": "p_old", "backgroundLoaded": True, "state": "signed_in_lobby"},
                    },
                }
            return {
                "ok": True,
                "result": {
                    "probe": {},
                    "entry": {"pageInstanceId": "p_new", "backgroundLoaded": True, "state": "signed_in_lobby"},
                },
            }
        return {"ok": True}

    fake_client.request_json.side_effect = _req
    session.client = fake_client
    monkeypatch.setattr(session, "_sleep_cancellable", lambda _: None)

    session._reload_and_wait(timeout=10.0)
    assert status_polls >= 3
    assert entry_polls == 3


def test_webkit_change_auto_battle_only_reloads_when_changed():
    ctrl = _make_controller(browser_type="webkit")
    session = WebKitCloudSession(ctrl)
    fake_client = MagicMock()
    fake_client.request_json.side_effect = [
        {"ok": True, "result": {"ok": True, "hasUid": True, "changed": False}},
        {"ok": True, "result": {"ok": True, "hasUid": True, "changed": True}},
    ]
    session.client = fake_client

    assert session.change_auto_battle(True) is False
    assert session.change_auto_battle(True) is True


def test_webkit_copy_uses_virtual_clipboard_and_redemption_uses_paste_button(monkeypatch):
    from tasks.daily import redemption
    import tasks.reward as reward_mod

    ctrl = _make_controller(browser_type="webkit")
    session = ctrl._get_webkit_session()
    eval_calls: list[str] = []
    fake_client = MagicMock()

    def _req(path, payload=None, timeout=10.0):
        if path == "/eval":
            eval_calls.append(payload["script"])
            return {"ok": True, "result": {"ok": True, "length": 11, "sdkSent": True}}
        return {"ok": True}

    fake_client.request_json.side_effect = _req
    session.client = fake_client

    clicked_args: list[tuple] = []
    mock_auto = MagicMock()
    mock_auto.click_element.side_effect = lambda *args, **kwargs: clicked_args.append((args, kwargs)) or True
    mock_auto.matched_text = "兑换成功"

    fake_cfg = SimpleNamespace(
        redemption_code=["TESTCODE123"],
        already_used_codes=[],
        control_backend="cloud",
        cloud_game_enable=True,
        ui_profile="pc_1080",
        set_value=MagicMock(),
    )

    mock_start_specific = MagicMock()
    monkeypatch.setattr(redemption, "cfg", fake_cfg)
    monkeypatch.setattr(redemption, "auto", mock_auto)
    monkeypatch.setattr(redemption, "screen", MagicMock())
    monkeypatch.setattr(redemption, "get_game_controller", lambda: ctrl)
    monkeypatch.setattr(redemption, "_resolve_redemption_server", lambda: "cn")
    monkeypatch.setattr(redemption, "_wait_for_paste", lambda touch: True)
    monkeypatch.setattr(redemption, "_find_result", lambda touch: True)
    monkeypatch.setattr(redemption, "time", SimpleNamespace(sleep=lambda _: None, monotonic=time.monotonic))
    monkeypatch.setattr(reward_mod, "start_specific", mock_start_specific)

    assert redemption.Redemption.start(codes=["TESTCODE123"]) is True
    assert any('setClipboardText("TESTCODE123")' in s for s in eval_calls)
    assert clicked_args[0][0][0].endswith("paste.png")
    assert "offset" not in clicked_args[0][1]
    mock_auto.secretly_write.assert_not_called()
    mock_start_specific.assert_called_once_with("mail")


def test_webkit_queue_unlimited_waits_past_120_minutes_without_timeout(monkeypatch):
    """WebKit 模式下 cloud_game_max_queue_time=0 表示无限制排队，不得被 max(60, 0) 截断为 1 分钟。"""
    import math

    now = [0.0]

    def fake_sleep(seconds):
        assert math.isfinite(seconds) and seconds >= 0
        now[0] += seconds

    monkeypatch.setattr(cloud_webkit.time, "monotonic", lambda: now[0])

    ctrl = _make_controller(browser_type="webkit", cloud_game_max_queue_time=0)
    session = ctrl._get_webkit_session()
    session._assert_webcontent_alive = lambda: None
    session.dismiss_web_overlays = lambda: None
    session.wake_video_playback = lambda: None
    session._sleep_cancellable = fake_sleep

    polls = [0]
    observed_deadlines = []

    def fake_read_entry_info(timeout=4.0):
        polls[0] += 1
        observed_deadlines.append(session._queue_deadline)
        if polls[0] <= 3:
            now[0] += 3600.0  # 累计推进 3 小时
            return {"state": "in_queue", "queueText": "预计等待时间: 30分钟以上"}
        return {"state": "game_running", "videoReady": True}

    session._read_entry_info = fake_read_entry_info

    assert session._finish_cloud_entry() is True
    assert now[0] > 7200.0
    assert observed_deadlines and all(math.isinf(d) for d in observed_deadlines)
    assert session._queue_deadline is None


# ---------- 5. macOS 本机真实 m7a-webview-host 端到端离线集成验证 ----------

def _has_aqua_gui_session() -> bool:
    if sys.platform != "darwin":
        return False
    proc = subprocess.run(
        ["/bin/launchctl", "managername"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return proc.returncode == 0 and proc.stdout.strip() == "Aqua"


@pytest.mark.skipif(
    sys.platform != "darwin" or platform.machine().lower() != "arm64",
    reason="仅在 Apple Silicon macOS 上验证真实 Swift WebKit 宿主",
)
def test_real_macos_webkit_host_auth_capture_and_overlay_dismiss(tmp_path):
    host_exe = cloud_webkit.resolve_webkit_host_executable()
    bridge_path = resolve_webkit_bridge_path()

    # 1. --version / --self-check（无 GUI 也能跑）
    ver = subprocess.run(
        [str(host_exe), "--version"],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    ).stdout.strip()
    assert ver.startswith(WEBKIT_HOST_EXECUTABLE_NAME)
    sc = json.loads(
        subprocess.run(
            [str(host_exe), "--self-check"],
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
        ).stdout
    )
    assert sc["ok"] is True and sc["arch"] == "arm64" and sc["webkitAvailable"] is True

    if not _has_aqua_gui_session():
        pytest.skip("当前无 macOS Aqua 图形会话，跳过 WKWebView 实时渲染测试")

    # 2. 启动真实 stealth 模式宿主并加载本地 canvas + combo-dialog 测试页
    test_html = tmp_path / "test_cloud.html"
    test_html.write_text(
        """<!doctype html>
        <html><head><meta charset="utf-8"></head><body style="margin:0;background:#112233">
        <div class="game-player">
          <canvas class="game-player__video" width="640" height="360"></canvas>
          <div class="game-player__event-layer" style="position:fixed;inset:0"></div>
        </div>
        <div class="combo-dialog user-agreement-dialog" style="position:fixed;top:20px;left:20px;width:300px;height:120px;background:#fff">
          <div>崩坏：星穹铁道用户协议与隐私政策</div>
          <button id="reject" onclick="window.__clicked='拒绝'">拒绝</button>
          <button id="accept" onclick="window.__clicked='接受'; this.closest('.combo-dialog').style.display='none'">接受</button>
        </div>
        <script>
          const cv = document.querySelector('canvas');
          const ctx = cv.getContext('2d');
          ctx.fillStyle = '#2288ee';
          ctx.fillRect(0, 0, 640, 360);
          ctx.fillStyle = '#ffdd33';
          ctx.fillRect(40, 40, 200, 120);
        </script>
        </body></html>
        """,
        encoding="utf-8",
    )

    session_file = tmp_path / "session.json"
    proc = subprocess.Popen(
        [
            str(host_exe),
            "--m7a-cloud-host",
            "--profile-key=pytest_isolated",
            "--bridge",
            str(bridge_path),
            "--url",
            test_html.resolve().as_uri(),
            "--mode",
            "stealth",
            "--ephemeral",
            "--port",
            "0",
            "--session-file",
            str(session_file),
            "--owner-pid",
            str(os.getpid()),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    try:
        ready_line = WebKitCloudSession._read_ready_line(proc, timeout=15.0)
        assert ready_line, "m7a-webview-host 未输出 ready JSON"
        ready = json.loads(ready_line)
        port = int(ready["port"])
        token = str(ready["token"])
        assert session_file.is_file()
        assert (session_file.stat().st_mode & 0o777) == 0o600

        # 3. 错误令牌必须被 403 拒绝
        bad_client = WebKitHostClient(port=port, token="0" * 64)
        with pytest.raises(PermissionError):
            bad_client.request_json("/status", timeout=3.0)

        # 4. 正确令牌握手 + 等待页面加载
        client = WebKitHostClient(port=port, token=token, pid=proc.pid)
        st = client.request_json("/status", timeout=3.0)
        assert st["ok"] is True
        assert st["headless"] is True
        assert st["windowMode"] == "stealth"

        deadline = time.monotonic() + 10.0
        loaded = False
        while time.monotonic() < deadline:
            probe = client.request_json("/probe", timeout=3.0)
            entry = (probe.get("result") or {}).get("entry") or {}
            if entry.get("videoReady") is True:
                loaded = True
                break
            time.sleep(0.2)
        assert loaded, "本地测试页 canvas 未就绪"

        # 5. 二进制抓帧验证（JPEG & PNG）
        raw_jpg, hdrs, err = client.request_binary("/capture", {"crop": [0, 0, 1, 1], "format": "jpeg", "quality": 0.92})
        assert err is None and raw_jpg is not None
        assert hdrs.get("x-m7a-width") == "640" and hdrs.get("x-m7a-height") == "360"
        with Image.open(io.BytesIO(raw_jpg)) as im:
            assert im.size == (640, 360)
            r, g, b = im.convert("RGB").getpixel((100, 100))
            assert r > 200 and g > 180 and b < 100

        # 6. dismissWebOverlays 必须点击「接受」而不是第一个按钮「拒绝」
        ov = client.request_json(
            "/eval",
            {"script": "JSON.stringify(window.__m7aWebKitBridge.dismissWebOverlays())", "async": False},
        )
        assert ov["ok"] is True
        assert ov["result"]["dismissed"] is True
        assert ov["result"]["clicked"] == "接受"
        clicked = client.request_json("/eval", {"script": "window.__clicked", "async": False})
        assert clicked["result"] == "接受"

        # 7. 虚拟剪贴板注入：stealth 模式下 navigator.clipboard.readText() 直接返回兑换码，无需系统剪贴板或用户手势
        clip_set = client.request_json(
            "/eval",
            {"script": 'JSON.stringify(window.__m7aWebKitBridge.setClipboardText("SR8888"))', "async": False},
        )
        assert clip_set["ok"] is True and clip_set["result"]["ok"] is True
        clip_read = client.request_json(
            "/eval",
            {"script": "return await navigator.clipboard.readText();", "async": True},
        )
        assert clip_read["ok"] is True and clip_read["result"] == "SR8888"

        # 8. /reload 必须推进 navCommitSeq 并更换 pageInstanceId（防止读到刷新前旧 DOM）
        before_probe = client.request_json("/probe", timeout=3.0)
        old_page_id = (before_probe.get("result") or {}).get("entry", {}).get("pageInstanceId")
        assert isinstance(old_page_id, str) and old_page_id
        reload_res = client.request_json("/reload", timeout=5.0)
        assert reload_res["ok"] is True
        prev_commit = int(reload_res["prevCommitSeq"])
        reload_deadline = time.monotonic() + 10.0
        new_page_id = None
        while time.monotonic() < reload_deadline:
            st2 = client.request_json("/status", timeout=3.0)
            if int(st2.get("navCommitSeq", 0)) > prev_commit:
                p2 = client.request_json("/probe", timeout=3.0)
                e2 = (p2.get("result") or {}).get("entry") or {}
                if e2.get("pageInstanceId") and e2.get("pageInstanceId") != old_page_id and e2.get("videoReady"):
                    new_page_id = e2["pageInstanceId"]
                    break
            time.sleep(0.15)
        assert new_page_id is not None and new_page_id != old_page_id

        # 9. 优雅退出并自动清理 session.json
        client.request_json("/quit", {"stopGame": False}, timeout=3.0)
        assert proc.wait(timeout=8.0) == 0
        assert not session_file.exists()
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3.0)
            except subprocess.TimeoutExpired:
                proc.kill()


def test_webkit_bridge_change_auto_battle_async_fetches_uid_in_node():
    """在真实 Node.js 引擎里验证 webkit_bridge.js 的首次 UID 拉取、切号合并与超时降级。"""
    import shutil

    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js 不可用")

    bridge_path = resolve_webkit_bridge_path()
    runner = r"""
const fs = require('fs');
const vm = require('vm');
const src = fs.readFileSync(process.argv[1], 'utf8');

const storageMap = new Map();
const localStorage = {
  getItem: (k) => (storageMap.has(k) ? storageMap.get(k) : null),
  setItem: (k, v) => { storageMap.set(k, String(v)); },
};
let currentFetch = null;
function Document() {}
Document.prototype = {};
function Element() {}
Element.prototype = {};
function HTMLElement() {}
HTMLElement.prototype = {};
const sandbox = {
  window: { localStorage, addEventListener: () => {} },
  document: { querySelector: () => null, querySelectorAll: () => [], addEventListener: () => {}, documentElement: {} },
  navigator: {},
  Document, Element, HTMLElement,
  HTMLCanvasElement: function () {},
  HTMLVideoElement: function () {},
  MouseEvent: function () {},
  PointerEvent: function () {},
  KeyboardEvent: function () {},
  Event: function () {},
  fetch: (url, opts) => currentFetch(url, opts),
  AbortController,
  Promise, Object, Array, Number, String, Boolean, Math, JSON, Error, RegExp, Date, isFinite,
  setTimeout, clearTimeout,
};
sandbox.window.window = sandbox.window;
sandbox.window.document = sandbox.document;
vm.runInNewContext(src, sandbox);

(async () => {
  const bridge = sandbox.window.__m7aWebKitBridge;
  let seenCredentials = null;
  currentFetch = async (_url, opts) => {
    seenCredentials = opts && opts.credentials;
    return {
      ok: true,
      async json() {
        return {
          retcode: 0,
          data: {
            list: [
              { game_biz: 'hkrpg_cn', game_uid: '100000001' },
              { game_biz: 'hk4e_cn', game_uid: '100000099' },
              { game_biz: 'hkrpg_cn', game_uid: '0' },
            ],
          },
        };
      },
    };
  };
  const firstRes = JSON.parse(await bridge.changeAutoBattleAsync(true, 1000));
  const firstSave = JSON.parse(JSON.parse(storageMap.get('cg_hkrpg_cn_cloudData')).value.RPGCloudSave);

  // 切号合并已有 App_LastUserID
  firstSave.IntDicts.App_LastUserID = 100000001;
  storageMap.set('cg_hkrpg_cn_cloudData', JSON.stringify({ value: { RPGCloudSave: JSON.stringify(firstSave) } }));
  currentFetch = async () => ({
    ok: true,
    async json() { return { retcode: 0, data: { list: [{ game_biz: 'hkrpg_cn', game_uid: '100000002' }] } }; },
  });
  const secondRes = JSON.parse(await bridge.changeAutoBattleAsync(true, 1000));
  const secondSave = JSON.parse(JSON.parse(storageMap.get('cg_hkrpg_cn_cloudData')).value.RPGCloudSave);

  // 超时降级
  storageMap.clear();
  let aborted = false;
  currentFetch = (_url, opts) => new Promise((_res, rej) => {
    opts.signal.addEventListener('abort', () => { aborted = true; rej(new Error('aborted')); });
  });
  const timeoutRes = JSON.parse(await bridge.changeAutoBattleAsync(true, 40));

  process.stdout.write(JSON.stringify({ seenCredentials, firstRes, firstSave, secondRes, secondSave, timeoutRes, aborted }));
})();
"""
    proc = subprocess.run(
        [node, "-e", runner, str(bridge_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        timeout=15,
    )
    out = json.loads(proc.stdout)
    assert out["seenCredentials"] == "include"
    assert out["firstRes"]["ok"] is True
    assert out["firstRes"]["hasUid"] is True
    assert out["firstRes"]["fetchedCount"] == 1
    assert out["firstSave"]["IntDicts"]["OtherSettings_AutoBattleOpen"] == 1
    assert out["firstSave"]["IntDicts"]["OtherSettings_IsSaveBattleSpeed"] == 1
    assert out["firstSave"]["IntDicts"]["User_100000001_SpeedUpOpen"] == 1
    assert "User_100000099_SpeedUpOpen" not in out["firstSave"]["IntDicts"]
    assert out["secondSave"]["IntDicts"]["User_100000001_SpeedUpOpen"] == 1
    assert out["secondSave"]["IntDicts"]["User_100000002_SpeedUpOpen"] == 1
    assert out["timeoutRes"]["ok"] is True
    assert out["timeoutRes"]["hasUid"] is False
    assert out["aborted"] is True


def test_webkit_session_fetch_uid_fallback_and_enter_sync(monkeypatch):
    """WebKit 登录后进入游戏前应以 fetch_uid=True 走异步拉取，异步异常时回退同步写入。"""
    ctrl = _make_controller(browser_type="webkit", auto_battle_detect_enable=True)
    session = WebKitCloudSession(ctrl)
    eval_calls: list[tuple[bool, str]] = []
    fake_client = MagicMock()

    def _req(path, payload=None, timeout=10.0):
        if path == "/eval":
            is_async = bool(payload.get("async"))
            eval_calls.append((is_async, payload["script"]))
            if is_async:
                return {"ok": True, "result": {"ok": True, "hasUid": True, "fetchedCount": 1, "changed": True}}
            return {"ok": True, "result": {"ok": True, "hasUid": False, "changed": True}}
        return {"ok": True, "renderGone": False}

    fake_client.request_json.side_effect = _req
    session.client = fake_client

    assert session.change_auto_battle(True, fetch_uid=True) is True
    assert len(eval_calls) == 1
    assert eval_calls[0][0] is True
    assert "changeAutoBattleAsync" in eval_calls[0][1]

    # 异步失败时自动回退同步写入
    eval_calls.clear()

    def _req_fallback(path, payload=None, timeout=10.0):
        if path == "/eval":
            is_async = bool(payload.get("async"))
            eval_calls.append((is_async, payload["script"]))
            if is_async:
                return {"ok": False, "error": "async unsupported"}
            return {"ok": True, "result": {"ok": True, "hasUid": False, "changed": True}}
        return {"ok": True, "renderGone": False}

    fake_client.request_json.side_effect = _req_fallback
    assert session.change_auto_battle(True, fetch_uid=True) is True
    assert [c[0] for c in eval_calls] == [True, False]

    # enter_cloud_game 登录后点击进入前应自动同步
    order: list[str] = []
    monkeypatch.setattr(session, "_assert_webcontent_alive", lambda: {"ok": True})
    monkeypatch.setattr(session, "_read_entry_info", lambda timeout=4.0: {"state": "signed_in_lobby", "paidMinutes": 0, "freeMinutes": 60})
    monkeypatch.setattr(session, "_check_login", lambda timeout=5.0: True)
    monkeypatch.setattr(session, "dismiss_web_overlays", lambda: False)
    monkeypatch.setattr(session, "change_auto_battle", lambda status, *, fetch_uid=False: order.append(f"sync:{status}:{fetch_uid}") or True)
    monkeypatch.setattr(session, "_lobby_action", lambda action, opts=None: order.append(action) or {"ok": True})
    monkeypatch.setattr(session, "_finish_cloud_entry", lambda **_kw: True)

    assert session.enter_cloud_game() is True
    assert order == ["sync:True:True", "click_start"]


def test_webkit_bridge_keep_playing_in_node():
    """在真实 Node.js 引擎里验证 webkit_bridge.js 的 keepPlaying（Pinia、断连保护与 SDK 回退）。"""
    import shutil

    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js 不可用")

    bridge_path = resolve_webkit_bridge_path()
    runner = r"""
const fs = require('fs');
const vm = require('vm');
const src = fs.readFileSync(process.argv[1], 'utf8');

function runCase(opts) {
  const piniaCalls = [];
  const sdkCalls = [];
  const sdkObj = opts.withSdk ? {
    keyboardKeyDown() {},
    mouseMove() {},
    keepPlaying() { sdkCalls.push('keepPlaying'); },
  } : null;
  const stores = new Map();
  if (opts.clientStore) {
    stores.set('client', opts.clientStore(piniaCalls));
  }
  const appEl = opts.noApp ? null : {
    __vue_app__: { config: { globalProperties: { $pinia: { _s: stores } } } },
  };
  const chunks = [];
  if (sdkObj) {
    chunks.push = function (chunk) {
      const cb = chunk[2];
      const fakeReq = (mid) => (mid === 'm1' ? { $: sdkObj } : {});
      fakeReq.m = {
        m1: function () { /* keyboardKeyDown mouseMove */ },
      };
      cb(fakeReq);
      return 1;
    };
  }
  function Document() {}
  Document.prototype = {};
  function Element() {}
  Element.prototype = {};
  function HTMLElement() {}
  HTMLElement.prototype = {};
  const sandbox = {
    window: {
      localStorage: { getItem: () => null, setItem: () => {} },
      addEventListener: () => {},
      webpackChunkcloudgame_web_app: sdkObj ? chunks : undefined,
    },
    document: {
      querySelector: (sel) => (sel === '#app' ? appEl : null),
      querySelectorAll: () => [],
      addEventListener: () => {},
      documentElement: {},
    },
    navigator: {},
    Document, Element, HTMLElement,
    HTMLCanvasElement: function () {},
    HTMLVideoElement: function () {},
    MouseEvent: function () {},
    PointerEvent: function () {},
    KeyboardEvent: function () {},
    Event: function () {},
    Map, Set, Promise, Object, Array, Number, String, Boolean, Math, JSON, Error, RegExp, Date, Symbol, isFinite,
    setTimeout, clearTimeout,
  };
  sandbox.window.window = sandbox.window;
  sandbox.window.document = sandbox.document;
  vm.runInNewContext(src, sandbox);
  const res = sandbox.window.__m7aWebKitBridge.keepPlaying();
  return { res, piniaCalls, sdkCalls };
}

const c1 = runCase({
  withSdk: true,
  clientStore: (calls) => ({ isConnect: true, onAnyAction(a, b, c) { calls.push([a, b, c]); } }),
});
const c2 = runCase({
  withSdk: true,
  clientStore: (calls) => ({ isConnect: false, onAnyAction(a, b, c) { calls.push([a, b, c]); } }),
});
const c3 = runCase({
  withSdk: true,
  clientStore: () => ({ isConnect: true }),
});
const c4 = runCase({ withSdk: false, noApp: true });

process.stdout.write(JSON.stringify({ c1, c2, c3, c4 }));
"""
    proc = subprocess.run(
        [node, "-e", runner, str(bridge_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        timeout=15,
    )
    out = json.loads(proc.stdout)
    assert out["c1"]["res"] == {"ok": True, "sent": True, "via": "pinia.onAnyAction"}
    assert out["c1"]["piniaCalls"] == [[True, False, True]]
    assert out["c1"]["sdkCalls"] == []

    assert out["c2"]["res"] == {"ok": True, "sent": False, "via": "not_connected"}
    assert out["c2"]["piniaCalls"] == []
    assert out["c2"]["sdkCalls"] == []

    assert out["c3"]["res"] == {"ok": True, "sent": True, "via": "sdk.keepPlaying"}
    assert out["c3"]["sdkCalls"] == ["keepPlaying"]

    assert out["c4"]["res"] == {"ok": True, "sent": False, "via": "unavailable"}


def test_webkit_session_keep_playing_throttles_and_runs_in_take_screenshot(monkeypatch):
    """WebKitCloudSession 在抓帧期（含免费时长）应每 60 秒节流保活，异常降级且支持重置。"""
    now = [200.0]
    monkeypatch.setattr(cloud_webkit.time, "monotonic", lambda: now[0])

    ctrl = _make_controller(browser_type="webkit", cloud_game_use_paid_time=False)
    session = WebKitCloudSession(ctrl)
    keep_scripts: list[str] = []

    fake_client = MagicMock()
    fake_client.pid = None

    def _req_json(path, payload=None, timeout=10.0):
        if path == "/eval" and "keepPlaying" in (payload or {}).get("script", ""):
            keep_scripts.append(payload["script"])
            return {"ok": True, "result": {"ok": True, "sent": True, "via": "pinia.onAnyAction"}}
        return {"ok": True, "renderGone": False}

    fake_client.request_json.side_effect = _req_json
    fake_client.request_binary.return_value = (
        _make_jpeg_bytes(1920, 1080),
        {"x-m7a-source-width": "1920", "x-m7a-source-height": "1080"},
        None,
    )
    session.client = fake_client

    # 1. 首次抓帧即触发保活；节流窗口内不再触发；满 60s 再次触发
    assert session.take_screenshot() is not None
    assert len(keep_scripts) == 1

    now[0] += 59.0
    assert session.take_screenshot() is not None
    assert len(keep_scripts) == 1

    now[0] += 1.0
    assert session.take_screenshot() is not None
    assert len(keep_scripts) == 2

    # 2. force=True 与 reset_queue_wait() 生效
    assert session.keep_playing(force=True) is True
    assert len(keep_scripts) == 3
    session.reset_queue_wait()
    assert session.keep_playing() is True
    assert len(keep_scripts) == 4

    # 3. 非致命异常静默降级，RunStopRequested 上抛
    fake_client.request_json.side_effect = RuntimeError("eval failed")
    assert session.keep_playing(force=True) is False

    fake_client.request_json.side_effect = RunStopRequested()
    with pytest.raises(RunStopRequested):
        session.keep_playing(force=True)


def test_controller_session_identity_tracks_webkit_and_selenium_lifecycle():
    ctrl = _make_controller(browser_type="webkit")
    assert ctrl.driver is None
    assert ctrl.is_session_active() is False
    assert ctrl.session_identity() is None

    session = WebKitCloudSession(ctrl)
    ctrl._webkit_session = session
    assert ctrl.is_session_active() is False
    assert ctrl.session_identity() is None

    session.client = WebKitHostClient(port=18080, token="tok-a", pid=None)
    first_id = ctrl.session_identity()
    assert ctrl.is_session_active() is True
    assert first_id is not None

    session.client = WebKitHostClient(port=18081, token="tok-b", pid=None)
    second_id = ctrl.session_identity()
    assert second_id is not None and second_id != first_id

    session.client = None
    assert ctrl.is_session_active() is False
    assert ctrl.session_identity() is None

    ctrl_chrome = _make_controller(browser_type="chrome")
    driver = object()
    ctrl_chrome.driver = driver
    assert ctrl_chrome.is_session_active() is True
    assert ctrl_chrome.session_identity() == ("cloud", id(driver))
    ctrl_chrome.driver = None
    assert ctrl_chrome.is_session_active() is False
    assert ctrl_chrome.session_identity() is None



