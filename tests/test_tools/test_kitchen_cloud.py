"""云游戏路径使用真实截图分派、CDP 输入和厨房流程，浏览器与游戏画面由替身提供。"""
import ast
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from PIL import Image
from selenium.common.exceptions import WebDriverException

from module import config, game
from module.automation import automation, screenshot
from module.automation.cdp_input import CdpInput
from module.search import SearchIndex
from tools import kitchen, kitchen_entry, kitchen_flow, kitchen_intro
from utils.pause import RunStopRequested
from utils.tasks import task_is_supported


@pytest.fixture
def cloud_control(monkeypatch):
    settings = SimpleNamespace(control_backend="cloud", ui_profile="pc_1080", game_title_name="星穹铁道")
    settings.get_value = lambda key, default=None: default
    monkeypatch.setattr(config, "cfg", settings)
    monkeypatch.setattr(screenshot, "cfg", settings)
    image = Image.new("RGB", (1280, 720))
    controller = SimpleNamespace(
        driver=object(), capture_frame=Mock(return_value=(image, (0, 0, 1280, 720), 1)),
        execute_cdp_cmd=Mock(),
    )
    monkeypatch.setattr(game, "get_game_controller", lambda backend=None: controller)
    auto = object.__new__(automation.Automation)
    auto.input_handler = CdpInput(controller, Mock())
    monkeypatch.setitem(sys.modules, "module.automation", SimpleNamespace(auto=auto))
    monkeypatch.setattr(screenshot.Screenshot, "get_window", Mock(side_effect=AssertionError("云游戏不应查找本地窗口")))
    monkeypatch.setitem(sys.modules, "pyautogui", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "win32gui", SimpleNamespace())
    return SimpleNamespace(settings=settings, controller=controller, auto=auto, image=image)


@pytest.mark.parametrize("backend,profile,supported", [
    ("local", "pc_1080", True), ("cloud", "pc_1080", True),
    ("local", "touch_720", False), ("cloud", "touch_720", False), ("adb", "touch_720", False),
])
def test_task_support_and_special_page_search(backend, profile, supported):
    settings = SimpleNamespace(control_backend=backend, ui_profile=profile)
    settings.get_value = lambda key, default=None: getattr(settings, key, default)
    assert task_is_supported("kitchen", settings) is supported
    # 厨房已迁到专项任务页；不支持运行时仍可搜索到页面，查看运行要求。
    results = {result.link: result for result in SearchIndex(settings).query("欢闹厨房")}
    assert results["special:kitchen"].kind == "special"
    assert "tool:kitchen" not in results


@pytest.mark.parametrize("platform", ["win32", "linux", "darwin"])
def test_cloud_capture_needs_no_native_window_on_any_desktop(cloud_control, monkeypatch, platform):
    monkeypatch.setattr(kitchen.sys, "platform", platform)
    identity, frame = kitchen.capture_game()
    assert identity == ("cloud", id(cloud_control.controller.driver))
    assert frame == (cloud_control.image, (0, 0, 1280, 720), 1)
    cloud_control.controller.capture_frame.assert_called_once_with(crop=(0, 0, 1, 1), prefer_frame=True)
    kitchen._require_game_control()
    with kitchen_flow.fast_input():
        pass


def test_recreated_cloud_driver_changes_the_session_identity(cloud_control):
    before = kitchen.capture_game()
    cloud_control.controller.driver = object()
    after = kitchen.capture_game()
    assert before[0] != after[0]
    with pytest.raises(kitchen.GameUnavailable, match="窗口已切换"):
        kitchen_intro.run_intro_step(before, "take-plate")
    cloud_control.controller.execute_cdp_cmd.assert_not_called()


@pytest.mark.parametrize("failure", [False, OSError("无效画面"), WebDriverException("暂时断连")])
def test_transient_cloud_capture_failure_recovers_within_the_existing_budget(cloud_control, failure):
    frame = (cloud_control.image, (0, 0, 1280, 720), 1)
    cloud_control.controller.capture_frame.side_effect = [failure, frame]
    with patch.object(kitchen.time, "sleep"):
        recovered = kitchen._wait_for_game(3)
    assert recovered[1] == frame
    assert cloud_control.controller.capture_frame.call_count == 2


def test_cloud_capture_wait_is_bounded_and_stoppable(cloud_control, monkeypatch):
    cloud_control.controller.capture_frame.return_value = False
    with pytest.raises(kitchen.GameUnavailable, match="无法截取"):
        kitchen._wait_for_game(0)
    cloud_control.controller.capture_frame.assert_called_once()

    pause = SimpleNamespace(is_paused=lambda: False, checkpoint=Mock(side_effect=RunStopRequested))
    monkeypatch.setitem(sys.modules, "utils.pause", SimpleNamespace(pause_ctl=pause))
    with pytest.raises(RunStopRequested):
        kitchen._wait_for_game(3)
    assert cloud_control.controller.capture_frame.call_count == 1


def test_missing_cloud_driver_keeps_a_clear_failure_status(cloud_control):
    cloud_control.controller.driver = None
    with pytest.raises(kitchen.GameUnavailable, match="尚未连接"):
        kitchen._wait_for_game(0)
    cloud_control.controller.capture_frame.assert_not_called()


def test_paid_time_exhaustion_is_not_retried_as_a_missing_frame(cloud_control):
    from module.game.cloud import CloudGamePaidTimeExhaustedError

    cloud_control.controller.capture_frame.side_effect = CloudGamePaidTimeExhaustedError
    with pytest.raises(CloudGamePaidTimeExhaustedError):
        kitchen._wait_for_game(3)
    cloud_control.controller.capture_frame.assert_called_once()


@pytest.mark.parametrize("finish", ["complete", "pause", "stop"])
def test_cloud_mixer_releases_the_cdp_key_before_finishing_or_waiting(cloud_control, monkeypatch, finish):
    clock = [0.0]
    resumed = [False]

    def key_events():
        return [(call.args[1]["type"], call.args[1].get("key"))
                for call in cloud_control.controller.execute_cdp_cmd.call_args_list
                if call.args[0] == "Input.dispatchKeyEvent"]

    def paused():
        return finish == "pause" and clock[0] >= .15 and not resumed[0]

    def checkpoint():
        if paused():
            assert key_events()[-1] == ("keyUp", "1")
            resumed[0] = True

    def check_stop():
        if finish == "stop" and clock[0] >= .15:
            raise RunStopRequested

    pause = SimpleNamespace(is_paused=paused, checkpoint=checkpoint, check_stop=check_stop)
    monkeypatch.setitem(sys.modules, "utils.pause", SimpleNamespace(pause_ctl=pause))
    monkeypatch.setattr(kitchen_intro, "time", SimpleNamespace(
        monotonic=lambda: clock[0], sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds),
    ))
    monkeypatch.setattr(kitchen_intro, "_read_label", lambda *_: "制作完成")
    identity = kitchen.capture_game()[0]
    if finish == "complete":
        kitchen_intro._hold_mixer(identity)
    else:
        exception = kitchen_flow._PausedAction if finish == "pause" else RunStopRequested
        with pytest.raises(exception):
            kitchen_intro._hold_mixer(identity)
    assert key_events() == [("keyDown", "1"), ("keyUp", "1")]


def test_cloud_navigation_uses_browser_coordinates_and_cdp_keys(cloud_control):
    frame = kitchen.capture_game()
    with patch.object(kitchen_flow.time, "sleep"):
        kitchen_entry._open_journal(frame)
        kitchen_flow._click(frame, (.5, .6))
        kitchen_flow._drag(frame, (.2, .3), (.5, .6), duration=0)
    commands = [call.args for call in cloud_control.controller.execute_cdp_cmd.call_args_list]
    keys = [event for name, event in commands if name == "Input.dispatchKeyEvent"]
    assert [(event["type"], event["code"]) for event in keys] == [("keyDown", "F1"), ("keyUp", "F1")]
    presses = [event for name, event in commands if name == "Input.dispatchMouseEvent" and event["type"] == "mousePressed"]
    assert [(event["x"], event["y"]) for event in presses] == [(640, 432), (256, 216)]


@pytest.mark.parametrize("fault", [None, "missed", "rejected", "delayed"])
def test_cloud_production_completes_after_input_and_receipt_faults(cloud_control, monkeypatch, fault):
    import test_kitchen_production as production

    round_ = production.ParfaitRound(**({fault: "3"} if fault else {}))
    pixels = round_.screenshot
    capture = kitchen.capture_game
    cloud_control.controller.capture_frame.side_effect = lambda **_: (pixels()[1][0], (0, 0, 1280, 720), 1)
    round_.screenshot = capture
    pointer_start = None
    rejected = fault == "rejected"
    round_.rejected = None

    def dispatch(name, event):
        nonlocal pointer_start, rejected
        if name == "Input.dispatchKeyEvent" and event["type"] == "keyDown":
            key = {"Tab": "tab", " ": "space"}.get(event["key"], event["key"].lower())
            if rejected and key == "3":
                rejected = False
                raise WebDriverException("模拟浏览器未接受按键")
            round_.press(key, 0)
        if name == "Input.dispatchMouseEvent":
            if event["type"] == "mousePressed":
                pointer_start = (event["x"], event["y"])
            elif event["type"] == "mouseReleased" and pointer_start is not None:
                if abs(pointer_start[0] - 1280 * kitchen.PREP_PLATE[0]) < 2:
                    round_.drag(kitchen.PREP_PLATE, (event["x"] / 1280, event["y"] / 720))
                pointer_start = None

    cloud_control.controller.execute_cdp_cmd.side_effect = dispatch
    monkeypatch.setattr(production, "automation", lambda *args, **kwargs: cloud_control.auto)
    assert round_.play(third=False)
    assert round_.served
    assert round_.premature_drags == 0
    assert "space" in round_.keys


def test_debug_entry_connects_the_existing_cloud_session(cloud_control, monkeypatch):
    import tasks

    prepare = Mock()
    connect = Mock(return_value=True)
    monkeypatch.setattr(tasks, "game", SimpleNamespace(
        prepare_game_connection=prepare, connect_to_running_cloud_game=connect,
    ), raising=False)
    kitchen.prepare_game()
    prepare.assert_called_once_with("cloud", "pc_1080")
    connect.assert_called_once_with()


def test_cloud_source_entry_skips_administrator_checks(cloud_control, monkeypatch, tmp_path):
    from utils import admin

    monkeypatch.setattr(admin, "is_user_admin", Mock(side_effect=AssertionError("云游戏无需管理员权限")))
    monkeypatch.setattr(kitchen_flow, "prepare_game", Mock())
    monkeypatch.setattr(kitchen_entry, "enter_kitchen", Mock())
    run = Mock(return_value=True)
    monkeypatch.setattr(kitchen_flow, "run_flow", run)
    assert kitchen_flow.main(["--sample-dir", str(tmp_path)]) == 0
    run.assert_called_once()


def test_cloud_main_does_not_request_windows_elevation(cloud_control, monkeypatch):
    from utils import admin, cli_entry

    monkeypatch.setattr(admin, "is_user_admin", lambda: False)
    elevate = Mock(side_effect=AssertionError("云游戏厨房不应提权"))
    monkeypatch.setattr(cli_entry, "run_task_elevated", elevate)
    tree = ast.parse((Path(__file__).resolve().parents[2] / "main.py").read_text(encoding="utf-8-sig"))
    gate = next(node for node in tree.body if isinstance(node, ast.If)
                and isinstance(node.test, ast.Compare) and ast.unparse(node.test) == "sys.platform == 'win32'")
    scope = dict(
        os=os, sys=SimpleNamespace(platform="win32"), requires_admin=True, task_is_supported=task_is_supported,
        args=SimpleNamespace(task="kitchen", workflow_name=None, run_id=None),
    )
    exec(compile(ast.Module(body=[gate], type_ignores=[]), "main.py", "exec"), scope)
    assert scope["requires_admin"] is False
    elevate.assert_not_called()


def test_webkit_cloud_session_captures_without_selenium_driver_and_tracks_recreation(monkeypatch):
    import http.client
    import io
    from unittest.mock import MagicMock

    from module.game.cloud import CloudGameController
    from module.game.cloud_webkit import WebKitCloudSession

    settings = SimpleNamespace(
        script_path=None,
        control_backend="cloud",
        ui_profile="pc_1080",
        game_title_name="星穹铁道",
        browser_type="webkit",
        browser_headless_enable=True,
        browser_persistent_enable=True,
        cloud_game_use_paid_time=False,
    )
    settings.get_value = lambda key, default=None: getattr(settings, key, default)
    monkeypatch.setattr(config, "cfg", settings)
    monkeypatch.setattr(screenshot, "cfg", settings)
    monkeypatch.setattr(kitchen.sys, "platform", "darwin")

    ctrl = CloudGameController(cfg=settings, logger=MagicMock())
    session = WebKitCloudSession(ctrl)
    ctrl._webkit_session = session

    buf = io.BytesIO()
    Image.new("RGB", (1920, 1080), (40, 80, 120)).save(buf, format="JPEG", quality=90)
    jpeg_bytes = buf.getvalue()

    def _make_client(port, token):
        client = MagicMock()
        client.pid = None
        client.port = port
        client.token = token
        client.request_json.return_value = {"ok": True, "result": {"ok": True, "sent": False}, "renderGone": False}
        client.request_binary.return_value = (
            jpeg_bytes,
            {"x-m7a-source-width": "1920", "x-m7a-source-height": "1080"},
            None,
        )
        return client

    session.client = _make_client(19101, "tok-1")
    monkeypatch.setattr(game, "get_game_controller", lambda backend=None: ctrl)
    monkeypatch.setattr(screenshot.Screenshot, "get_window", Mock(side_effect=AssertionError("云游戏不应查找本地窗口")))

    assert ctrl.driver is None
    before_id, (img, region, scale) = kitchen.capture_game()
    assert img.size == (1920, 1080)
    assert region == (0, 0, 1920, 1080)
    assert scale == 1

    # 瞬时 HTTP 异常可在等待预算内恢复。
    session.client.request_binary.side_effect = [
        http.client.BadStatusLine("reset"),
        (jpeg_bytes, {"x-m7a-source-width": "1920", "x-m7a-source-height": "1080"}, None),
    ]
    with patch.object(kitchen.time, "sleep"):
        recovered_id, _ = kitchen._wait_for_game(3)
    assert recovered_id == before_id

    # 重建 WebKit 宿主后会话标识变化，避免把操作发向新会话。
    session.client = _make_client(19102, "tok-2")
    after_id, _ = kitchen.capture_game()
    assert after_id != before_id

    # 断开连接后报错明确且不发抓帧请求。
    prev_client = session.client
    prev_client.request_binary.reset_mock()
    session.client = None
    with pytest.raises(kitchen.GameUnavailable, match="尚未连接"):
        kitchen._wait_for_game(0)
    prev_client.request_binary.assert_not_called()

