"""从 ADB 任务入口注入云 App 画面、识别和回执故障，不连接真实设备。"""
from collections import deque
import json
from types import SimpleNamespace
from unittest.mock import Mock

import cv2
import numpy as np
from PIL import Image
import pytest

from module.game import adb as adb_module, adb_cloud, adb_cloud_progress, adb_ready
from module.game.adb import AdbGameController
from module.game.adb_transport import AdbDevice, AdbEnvironment, AdbError
from utils.pause import RunStopRequested, pause_ctl
from tests.touch_screen import install_touch_screen


def row(text, x=400, y=300, width=200, height=25):
    return [[[x, y], [x + width, y], [x + width, y + height], [x, y + height]], (text, 0.99)]


def lobby(free="598分钟", paid="0分钟", season=None):
    rows = [row("免费时长", 415, 605), row(free, 415, 633), row("星云币时长", 415, 435),
            row(paid, 415, 463), row("开始游戏", 1020, 635, 100)]
    if season:
        rows.append(row(season, 100, 480))
    return rows


class Clock:
    now = 100.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds
        assert self.now < 300, "模拟运行超过 200 秒，疑似没有生效的截止时间"


class CloudSession:
    def __init__(self, clock):
        self.clock = clock
        self.client = SimpleNamespace(hello={"version": "0.1.1", "features": ["frame_after_ns", "multiple_main_activities"]})
        self.scene = "lobby"
        self.rows = {"lobby": lobby(), "loading": [], "main": [], "click_enter": []}
        self.images = {}
        for index, scene in enumerate(self.rows):
            self.images[scene] = Image.new("RGB", (1280, 720), (index + 20, 30, 40))
        for name, point in (("main", (15, 50)), ("click_enter", (550, 640))):
            template = adb_ready._load_template(name)
            self.images[name].paste(Image.fromarray(template[:, :, ::-1]), point)
        self.next_scene = {"lobby": "click_enter", "click_enter": "main"}
        self.delayed_until = 0
        self.delayed_scene = None
        self.tap_delay = 0.0
        self.delivered = True
        self.requests = []
        self.taps = []
        self.ocr_errors = deque()
        self.frame_errors = deque()
        self.status_errors = deque()
        self.seq = 1
        self.before_tap = None
        self.on_ocr = None
        self.on_events = None
        self.on_key = None
        # 退出确认框盖在串流页上，任务栈顶仍是串流的 Activity。
        self.streaming_scenes = {"stream_loading", "click_enter", "main", "exit_dialog"}

    def add_scene(self, name, rows):
        self.rows[name] = rows
        self.images[name] = Image.new("RGB", (1280, 720), (20 + len(self.images), 30, 40))

    def request(self, cmd, **params):
        self.requests.append((cmd, params))
        if cmd == "create_display":
            return {"display_id": 42}, b""
        if cmd in ("watchdog", "launch", "stop_app"):
            return {}, b""
        if cmd == "events":
            if self.on_events:
                self.on_events()
            event = {"event": "task_display_changed", "event_seq": 1, "to": 42}
            return {"events": [event] if params["after"] == 0 else [], "event_seq": 1}, b""
        if cmd == "status":
            if self.status_errors:
                raise self.status_errors.popleft()
            streaming = self.scene in self.streaming_scenes
            activity = ("com.mihoyo.gamecloud.playcenter.main.MainActivity" if streaming
                        else "com.mihoyo.cloudgame.main.MiHoYoCloudMainActivity")
            return {"watchdog": {"task": {"display_id": 42, "visible": True,
                                         "top_activity": f"com.miHoYo.cloudgames.hkrpg/{activity}"}}}, b""
        if cmd == "tap":
            if self.before_tap:
                self.before_tap()
            self.taps.append((self.scene, self.clock.now, params["x"], params["y"]))
            if self.delivered:
                target = self.next_scene.get(self.scene)
                if target:
                    if self.tap_delay:
                        self.delayed_until = self.clock.now + self.tap_delay
                        self.delayed_scene = target
                        self.scene = "loading"
                    else:
                        self.scene = target
            return {"delivered": self.delivered, "seq": self.seq, "input_ns": int(self.clock.now * 1e9)}, b""
        if cmd == "key":
            if self.on_key:
                self.on_key()
            return {"delivered": True, "seq": self.seq, "input_ns": int(self.clock.now * 1e9)}, b""
        if cmd == "frame":
            stale = False
            if self.frame_errors:
                error = self.frame_errors.popleft()
                if error.frame_only:
                    stale = True
                else:
                    raise error
            if self.delayed_scene and self.clock.now >= self.delayed_until:
                self.scene, self.delayed_scene = self.delayed_scene, None
            self.seq += 1
            image = self.images[self.scene]
            return {"seq": self.seq, "display_id": 42, "crop": params["crop"], "encoding": "rgb", "stale": stale,
                    "timestamp_comparable": True, "image_ns": int(self.clock.now * 1e9) + 1}, image.tobytes()
        raise AssertionError((cmd, params))

    def recognize(self, image):
        if self.on_ocr:
            self.on_ocr()
        if self.ocr_errors:
            raise self.ocr_errors.popleft()
        return self.rows[self.scene]

    def close(self):
        pass


@pytest.fixture
def cloud_run(monkeypatch):
    import tasks.game as game

    clock = Clock()
    config = SimpleNamespace(control_backend="adb", ui_profile="touch_720", adb_tap_ms=50,
                             adb_game_client="cloud", start_game_timeout=20 / 60,
                             cloud_game_use_paid_time=False, cloud_game_max_queue_time=0.5)
    session = CloudSession(clock)
    # 这组故障只注入云 App 大厅/排队状态；真实 Screen 图像判定另有集成用例覆盖。
    startup_screen = SimpleNamespace(current_screen="main", check_screen=lambda *args, **kwargs: False,
                                     get_current_screen=lambda **kwargs: session.scene == "main")
    monkeypatch.setattr(adb_ready, "screen", startup_screen)
    controller = AdbGameController(config)
    controller.attach_virtual_session(AdbEnvironment(None, AdbDevice("test", "device", "test"), 35, "15",
                                                    "physical", (1080, 2340), True), session)
    monkeypatch.setattr(adb_module, "time", clock)
    monkeypatch.setattr(adb_ready, "time", clock)
    monkeypatch.setattr(adb_cloud, "time", clock)
    monkeypatch.setattr(adb_cloud_progress, "time", clock)
    monkeypatch.setattr(adb_cloud.ocr, "recognize_multi_lines", session.recognize)
    monkeypatch.setattr(game, "cfg", config)
    monkeypatch.setattr(game, "get_game_controller", lambda *_: controller)
    monkeypatch.setattr(game, "auto", Mock(find_element=Mock(return_value=False)))
    monkeypatch.setattr(game, "screen", Mock(get_current_screen=Mock(return_value=False)))
    monkeypatch.setattr(pause_ctl, "_enabled", True)
    monkeypatch.setattr(pause_ctl, "_stop_requested", False)
    yield SimpleNamespace(game=game, controller=controller, config=config, session=session, clock=clock,
                          run=game.start_game)
    controller.close()


@pytest.mark.parametrize("fault", ["none", "ocr", "frame", "transition"])
def test_cloud_start_reaches_native_main_after_local_failures(cloud_run, fault):
    run = cloud_run
    if fault == "ocr":
        run.session.ocr_errors.append(RuntimeError("短暂 OCR 不可用"))
    elif fault == "frame":
        run.session.frame_errors.append(AdbError("invalid_response", "短暂坏帧", frame_only=True))
    elif fault == "transition":
        run.session.tap_delay = 3
    run.run()
    assert [tap[0] for tap in run.session.taps] == ["lobby", "click_enter"]
    assert run.session.scene == "main"


def test_missing_input_ack_does_not_repeat_before_a_new_frame_confirms_the_page(cloud_run):
    run = cloud_run
    run.session.delivered = False

    def sent_but_late():
        run.session.delayed_until = run.clock.now + 3
        run.session.delayed_scene = "main"

    run.session.before_tap = sent_but_late
    run.run()
    assert [tap[0] for tap in run.session.taps] == ["lobby"]


@pytest.mark.parametrize("paid,expected", [(False, "普通队列"), (True, "星云币时长快速通道队列")])
def test_queue_selection_and_wait_share_a_fixed_deadline(cloud_run, paid, expected):
    run = cloud_run
    run.config.cloud_game_use_paid_time = paid
    run.session.rows["lobby"] = lobby(paid="120分钟")
    run.session.add_scene("queue_select", lobby() + [row("请选择排队队列"), row("星云币时长快速通道队列", 250, 400),
                                                      row("普通队列", 750, 400)])
    run.session.add_scene("queue", lobby() + [row("排队中"), row("预计等待时间"), row("1分钟", 500, 430)])
    run.session.next_scene = {"lobby": "queue_select", "queue_select": "queue"}
    with pytest.raises(AdbError) as error:
        run.run()
    assert error.value.code == "cloud_queue_timeout"
    assert [tap[0] for tap in run.session.taps] == ["lobby", "queue_select"]
    assert run.session.taps[1][2] == (350 if paid else 850)
    assert 30 <= run.clock.now - run.session.taps[-1][1] < 34


@pytest.mark.parametrize(("fault", "expected", "retry_taps"), [
    ("none", "success", 3), ("ocr", "success", 3), ("frame", "success", 3),
    ("late_ack", "success", 1), ("blocked", "cloud_app_input_unconfirmed", 3),
    ("deadline", "cloud_queue_timeout", 1), ("stop", "stopped", 1),
])
def test_queue_progress_restores_retry_budget_after_returning_to_lobby(
    cloud_run, monkeypatch, record_property, fault, expected, retry_taps,
):
    run = cloud_run
    run.config.start_game_timeout = 45 / 60
    selection = [row("请选择排队队列"), row("星云币时长快速通道队列", 250, 400),
                 row("普通队列", 750, 400), row("预计等待13分钟", 750, 450)]
    for name in ("select", "select_again"):
        run.session.add_scene(name, selection)
    for name in ("queue", "queue_again"):
        run.session.add_scene(name, [row("排队中"), row("预计等待时间"), row("退出排队", 550, 550)])
    run.session.next_scene = {"lobby": "select", "click_enter": "main"}
    queued_at = returned_at = None
    interrupted = False

    def observe():
        nonlocal queued_at, returned_at, interrupted
        if run.session.scene == "queue":
            if queued_at is None:
                queued_at = run.clock.now
            elif run.clock.now >= queued_at + 7:
                run.session.scene = "lobby"
                run.session.next_scene["lobby"] = "select_again"
                if fault == "ocr":
                    run.session.ocr_errors.extend(RuntimeError("短暂 OCR 漏读") for _ in range(2))
                elif fault == "frame":
                    run.session.frame_errors.append(AdbError("invalid_response", "短暂坏帧", frame_only=True))
        elif run.session.scene == "queue_again":
            run.session.delivered = True
            if returned_at is None:
                returned_at = run.clock.now
            elif run.clock.now >= returned_at + 2:
                run.session.scene = "click_enter"
        if not interrupted and any(tap[0] == "select_again" for tap in run.session.taps):
            if fault == "deadline":
                run.clock.now += 40
            elif fault == "stop":
                monkeypatch.setattr(pause_ctl, "_stop_requested", True)
            interrupted = True

    def before_tap():
        name = run.session.scene
        attempt = sum(tap[0] == name for tap in run.session.taps) + 1
        if name == "select" and attempt == 2:
            run.session.next_scene[name] = "queue"
        elif name == "select_again":
            if fault == "late_ack":
                run.session.delivered = False
                run.session.delayed_scene = "queue_again"
                run.session.delayed_until = run.clock.now + 3
            elif attempt == 3 and fault != "blocked":
                run.session.next_scene[name] = "queue_again"

    run.session.on_events = observe
    run.session.before_tap = before_tap
    try:
        run.run()
        result = "success"
    except RunStopRequested:
        result = "stopped"
    except AdbError as error:
        result = error.code
    record_property("observation", json.dumps({
        "result": result, "taps": run.session.taps, "elapsed": run.clock.now - 100,
    }))
    assert result == expected
    first = [tap for tap in run.session.taps if tap[0] == "select"]
    second = [tap for tap in run.session.taps if tap[0] == "select_again"]
    assert len(first) == 2 and len(second) == retry_taps
    assert all(tap[2:] == (850, 412.5) for tap in first + second)
    assert all(b[1] - a[1] >= 5 for taps in (first, second) for a, b in zip(taps, taps[1:]))


def test_repeated_queue_reentry_keeps_the_original_deadline(cloud_run, record_property):
    run = cloud_run
    run.session.add_scene("select", [row("请选择排队队列"), row("普通队列", 750, 400)])
    run.session.add_scene("queue", [row("排队中"), row("预计等待时间")])
    run.session.next_scene = {"lobby": "select", "select": "queue"}
    queue_entries = []

    def return_to_lobby():
        if run.session.scene == "queue":
            if not queue_entries or queue_entries[-1][1]:
                queue_entries.append([run.clock.now, False])
            elif run.clock.now >= queue_entries[-1][0] + 3:
                queue_entries[-1][1] = True
                run.session.scene = "lobby"

    run.session.on_events = return_to_lobby
    with pytest.raises(AdbError) as error:
        run.run()
    record_property("observation", json.dumps({
        "result": error.value.code, "taps": run.session.taps, "elapsed": run.clock.now - 100,
    }))
    assert error.value.code == "cloud_queue_timeout"
    assert len(queue_entries) >= 4
    assert 30 <= run.clock.now - queue_entries[0][0] < 34


def test_queue_exit_keeps_time_for_game_loading(cloud_run):
    run = cloud_run
    run.config.start_game_timeout = 10 / 60
    run.config.cloud_game_max_queue_time = 0.2
    run.session.status_errors.append(AdbError("timeout", "状态取样短暂超时"))
    run.session.add_scene("queue", [row("排队中"), row("预计等待时间")])
    run.session.add_scene("stream_loading", [])
    run.session.next_scene["lobby"] = "queue"
    def leave_queue():
        if run.session.scene == "queue" and run.clock.now > 112:
            run.session.delayed_scene = "click_enter"
            run.session.delayed_until = run.clock.now + 6
            run.session.scene = "stream_loading"

    run.session.on_ocr = leave_queue
    run.run()
    assert [tap[0] for tap in run.session.taps] == ["lobby", "click_enter"]
    assert run.clock.now > 118


@pytest.mark.parametrize("minutes", [float("inf"), float("nan"), 1e308, -1, "invalid", False, True])
def test_invalid_queue_time_never_becomes_an_unbounded_wait(cloud_run, minutes):
    run = cloud_run
    run.config.cloud_game_max_queue_time = minutes
    run.session.add_scene("queue", [row("排队中"), row("预计等待时间")])
    run.session.scene = "queue"
    with pytest.raises(AdbError) as error:
        run.run()
    assert error.value.code == "cloud_queue_time_config"
    assert not run.session.taps


@pytest.mark.parametrize("fault,code", [("ocr", "cloud_app_start_timeout"), ("frame", "cloud_app_start_timeout"),
                                      ("ack", "cloud_app_input_unconfirmed"), ("disconnect", "disconnected")])
def test_persistent_unavailability_finishes_with_an_explicit_reason(cloud_run, fault, code):
    run = cloud_run
    if fault == "ocr":
        run.session.ocr_errors.extend(RuntimeError("OCR unavailable") for _ in range(100))
    elif fault == "frame":
        run.session.frame_errors.extend(AdbError("invalid_response", "坏帧", frame_only=True) for _ in range(100))
    elif fault == "ack":
        run.session.delivered = False
    else:
        run.session.frame_errors.append(AdbError("disconnected", "测试设备断线"))
    with pytest.raises(AdbError) as error:
        run.run()
    assert error.value.code == code
    assert len(run.session.taps) <= 3
    assert run.clock.now <= 121


@pytest.mark.parametrize("interruption", ["stop", "deadline"])
def test_stop_or_deadline_during_recognition_prevents_the_following_tap(cloud_run, interruption, monkeypatch):
    run = cloud_run

    def interrupt():
        if interruption == "stop":
            monkeypatch.setattr(pause_ctl, "_stop_requested", True)
        else:
            run.clock.now += 25

    run.session.on_ocr = interrupt
    with pytest.raises(RunStopRequested if interruption == "stop" else AdbError):
        run.run()
    assert not run.session.taps


@pytest.mark.parametrize("interruption", ["stop", "deadline"])
def test_stop_or_deadline_during_input_layer_poll_prevents_dispatch(cloud_run, interruption, monkeypatch):
    run = cloud_run

    def arm():
        run.clock.now += 1
        run.session.on_events = interrupt

    def interrupt():
        if interruption == "stop":
            monkeypatch.setattr(pause_ctl, "_stop_requested", True)
        else:
            run.clock.now += 25

    run.session.on_ocr = arm
    with pytest.raises(RunStopRequested if interruption == "stop" else AdbError):
        run.run()
    assert not run.session.taps


@pytest.mark.parametrize("free,paid,allow,season,success", [
    ("0分钟", "120分钟", False, None, False), ("0分钟", "120分钟", True, None, True),
    ("0分钟", "0分钟", False, "42天", True), ("0分钟", "0分钟", True, None, False),
])
def test_cloud_time_configuration_allows_free_paid_or_active_pass(cloud_run, free, paid, allow, season, success):
    run = cloud_run
    run.config.cloud_game_use_paid_time = allow
    run.session.rows["lobby"] = lobby(free, paid, season)
    if success:
        run.run()
        assert run.session.scene == "main"
    else:
        with pytest.raises(AdbError) as error:
            run.run()
        assert error.value.code == "cloud_time_exhausted"
        assert not run.session.taps


@pytest.mark.parametrize("allow", [False, True])
def test_paid_time_popup_obeys_configuration(cloud_run, allow):
    run = cloud_run
    run.config.cloud_game_use_paid_time = allow
    run.session.add_scene("paid", [row("是否使用星云币时长进入游戏"), row("确认使用", 300, 500), row("暂不使用", 800, 500)])
    run.session.scene = "paid"
    run.session.next_scene["paid"] = "main"
    run.run()
    assert len(run.session.taps) == 1
    assert run.session.taps[0][2] == (400 if allow else 900)


@pytest.mark.parametrize("scene,rows", [
    ("pass", [row("计费提示"), row("本次游戏将使用畅玩卡无限畅玩"), row("进入游戏(9s)", 700, 500)]),
    ("disconnect", [row("连接中断"), row("因为您长时间未操作游戏，已中断连接"), row("退出游戏", 600, 500)]),
])
def test_known_cloud_popups_continue_through_the_existing_startup(cloud_run, scene, rows):
    run = cloud_run
    run.session.add_scene(scene, lobby() + rows)
    run.session.scene = scene
    run.session.next_scene[scene] = "lobby"
    run.run()
    assert [tap[0] for tap in run.session.taps] == [scene, "lobby", "click_enter"]


def test_cloud_login_preserves_manual_action_code_and_identifies_login(cloud_run):
    cloud_run.session.add_scene("login", [row("安全验证")])
    cloud_run.session.scene = "login"
    with pytest.raises(AdbError) as error:
        cloud_run.run()
    assert error.value.code == "manual_action_required"
    assert error.value.manual_action == "login"


def test_loading_overlay_does_not_replay_the_lobby_button(cloud_run):
    run = cloud_run
    run.session.rows["loading"] = lobby() + [row("游戏加载中，请耐心等待~")]
    run.session.tap_delay = 8
    run.run()
    assert [tap[0] for tap in run.session.taps] == ["lobby", "click_enter"]


@pytest.mark.parametrize("reporter", ["disabled", "enabled", "format_failure"])
def test_progress_reporting_keeps_queue_inputs_and_deadline_unchanged(cloud_run, monkeypatch, reporter):
    run = cloud_run
    progress_log = Mock()
    monkeypatch.setattr(adb_cloud_progress, "log", progress_log)
    if reporter == "disabled":
        monkeypatch.setattr(adb_cloud, "CloudQueueProgress", lambda **_: SimpleNamespace(observe=lambda _: None,
                                                                                      heartbeat=lambda: None))
    elif reporter == "format_failure":
        monkeypatch.setattr(adb_cloud_progress, "_progress_text", Mock(side_effect=ValueError("未知进度格式")))
    run.session.add_scene("queue", [])
    run.session.next_scene["lobby"] = "queue"
    entered = None

    def update_progress():
        nonlocal entered
        if run.session.scene != "queue":
            return
        if entered is None:
            entered = run.clock.now
        elapsed = run.clock.now - entered
        progress = ("云端正在协调资源，请耐心等候" if elapsed >= 20 else
                    "预计等待20~30分钟" if elapsed >= 12 else
                    "预估排队时间30分钟以上，建议开拓者错峰进行游戏～")
        run.session.rows["queue"] = [row("排队中..", 394, 144), row(progress, 408, 321, 430),
                                    row("购买限时特惠礼包，赠5日畅玩卡", 413, 454), row("退出排队", 577, 554)]

    run.session.on_ocr = update_progress
    with pytest.raises(AdbError) as error:
        run.run()
    assert error.value.code == "cloud_queue_timeout"
    assert [tap[0] for tap in run.session.taps] == ["lobby"]
    assert entered + 30 <= run.clock.now < entered + 30.36
    progress_log.error.assert_not_called()
    progress_log.warning.assert_not_called()
    messages = [call.args[0] for call in progress_log.info.call_args_list]
    if reporter == "enabled":
        assert any("30分钟以上" in message for message in messages)
        assert any("20～30分钟" in message for message in messages)
        assert any("云端正在协调资源" in message for message in messages)
        assert all("购买" not in message and "退出排队" not in message for message in messages)
    else:
        assert not messages


@pytest.mark.parametrize("variant", ["in_game", "before_start"])
@pytest.mark.parametrize("allow", [False, True])
def test_mobile_network_prompt_obeys_configuration(cloud_run, allow, variant):
    run = cloud_run
    run.config.cloud_game_use_mobile_data = allow
    proceed, leave = ("使用流量进行游戏", "退出游戏") if variant == "in_game" else ("使用流量开始游戏", "返回主界面")
    run.session.add_scene("network", lobby() + [row("网络提示"), row("当前使用的是移动网络，将消耗较多流量", 400, 380),
                                                 row(leave, 450, 500, 120), row(proceed, 700, 500, 160)])
    run.session.scene = "network"
    run.session.next_scene["network"] = "lobby"
    if allow:
        run.run()
        assert [tap[0] for tap in run.session.taps] == ["network", "lobby", "click_enter"]
        assert run.session.taps[0][2] == 780
    else:
        with pytest.raises(AdbError) as error:
            run.run()
        assert error.value.code == "cloud_mobile_data_disabled"
        assert [(tap[0], tap[2]) for tap in run.session.taps] == [("network", 510)]


def test_cloud_stages_and_queue_progress_are_reported(cloud_run):
    run = cloud_run
    reported = []
    run.controller.report_cloud_state = lambda state, progress=None: reported.append((state, progress))
    run.config.start_game_timeout = 10 / 60
    run.config.cloud_game_max_queue_time = 0.2
    run.session.add_scene("queue", [row("排队中", 400, 150), row("预计等待时间", 400, 300), row("1~5分钟", 400, 330)])
    run.session.add_scene("stream_loading", [])
    run.session.next_scene["lobby"] = "queue"

    def leave_queue():
        if run.session.scene == "queue" and run.clock.now > 110:
            run.session.delayed_scene = "click_enter"
            run.session.delayed_until = run.clock.now + 6
            run.session.scene = "stream_loading"

    run.session.on_ocr = leave_queue
    run.run()
    assert reported[0] == ("lobby", None)
    assert ("queue", "预计等待时间，1～5分钟") in reported
    assert reported[-1] == ("game", None)


def exit_dialog():
    return [row("提示", 612, 276, 56), row("是否确认退出游戏", 554, 334, 171),
            row("继续游戏", 498, 404, 89), row("退出游戏", 692, 404, 89)]


@pytest.mark.parametrize("dialog", [True, False])
def test_stop_game_leaves_the_cloud_stream_before_closing_the_app(cloud_run, dialog):
    run = cloud_run
    run.run()
    run.session.add_scene("exit_dialog", exit_dialog())
    run.session.next_scene["exit_dialog"] = "lobby"
    if dialog:
        run.session.on_key = lambda: setattr(run.session, "scene", "exit_dialog")
    taps = len(run.session.taps)

    assert run.controller.stop_game() is True

    commands = [command for command, _ in run.session.requests]
    assert commands.count("key") == 1
    assert commands[-1] == "stop_app"
    exits = run.session.taps[taps:]
    if dialog:
        # 只点右边的「退出游戏」，回到大厅后才强行停止。
        assert [tap[0] for tap in exits] == ["exit_dialog"] and exits[0][2] > 690
        assert run.session.scene == "lobby"
    else:
        assert not exits


def test_finish_run_closes_the_cloud_app_without_leaving_when_stopped(cloud_run):
    run = cloud_run
    run.run()

    assert run.controller.finish_run(graceful=False) is True

    commands = [command for command, _ in run.session.requests]
    assert "key" not in commands
    assert commands[-1] == "stop_app"


def test_finish_run_keeps_the_official_client_running():
    session = Mock(client=SimpleNamespace(hello={"features": []}))
    controller = AdbGameController(SimpleNamespace(control_backend="adb", ui_profile="touch_720", adb_tap_ms=50,
                                                   adb_game_client="cn"))
    controller.attach_virtual_session(AdbEnvironment(None, AdbDevice("test", "device", "test"), 35, "15",
                                                    "physical", (1080, 2340), True), session)

    assert controller.finish_run() is True

    session.request.assert_not_called()
    session.close.assert_called_once_with()


def test_main_icon_matches_when_a_bright_scene_replaces_the_template_background(monkeypatch):
    screen, auto = install_touch_screen(monkeypatch)
    template = adb_ready._load_template("main")
    image = Image.new("RGB", (1280, 720), (250, 250, 250))
    # 图标本身不变，四周的暗色背景换成亮色，并按串流画面略微模糊。
    icon = template.copy()
    icon[:3, :] = icon[-3:, :] = 250
    icon[:, :3] = icon[:, -3:] = 250
    icon = cv2.GaussianBlur(icon, (3, 3), 0)
    image.paste(Image.fromarray(icon[:, :, ::-1]), (15, 50))
    crop = cv2.cvtColor(np.asarray(image.crop(screen.screen_map["main"]["image_crop"])), cv2.COLOR_RGB2BGR)
    plain = cv2.matchTemplate(crop, template, cv2.TM_CCOEFF_NORMED).max()

    assert plain < 0.90
    auto.screenshot = image
    assert screen.check_screen("main", take_screenshot=False)
    auto.screenshot = Image.new("RGB", (1280, 720), (250, 250, 250))
    assert not screen.check_screen("main", take_screenshot=False)


def abnormal_520dpi_lobby():
    """复现 0EHJ-B8NA / 520 DPI 跨密度迁屏后的异常云大厅：按钮偏左上且遮挡免费时长。"""
    return [
        row("购买即赠畅玩卡", 200, 60),
        row("开通畅玩卡", 160, 260),
        row("星云币时长", 520, 260),
        row("0分钟", 520, 300),
        row("开始游戏", 775, 545, 100, 32),
    ]


def test_abnormal_cloud_lobby_rebuilds_once_without_blind_start_click(cloud_run):
    run = cloud_run
    run.session.client.hello["features"].extend(["stop_app", "cloud_cold_start"])
    run.session.add_scene("abnormal_lobby", abnormal_520dpi_lobby())
    run.session.scene = "abnormal_lobby"
    original_request = run.session.request

    def intercept_request(cmd, **params):
        result = original_request(cmd, **params)
        if cmd == "stop_app":
            run.session.scene = "lobby"
        return result

    run.session.request = intercept_request
    run.run()

    launch_calls = [params for cmd, params in run.session.requests if cmd == "launch"]
    assert launch_calls[0]["cold_start_unless_activity"] == (
        "com.miHoYo.cloudgames.hkrpg/com.mihoyo.gamecloud.playcenter.main.MainActivity"
    )
    assert any(cmd == "stop_app" for cmd, _ in run.session.requests)
    # 异常大厅未产生盲点，冷重建回到正常大厅后才点开始游戏。
    assert [tap[0] for tap in run.session.taps] == ["lobby", "click_enter"]
    assert run.session.scene == "main"


def test_persistent_abnormal_cloud_lobby_fails_with_cloud_time_unreadable(cloud_run):
    run = cloud_run
    run.session.client.hello["features"].append("stop_app")
    run.session.add_scene("abnormal_lobby", abnormal_520dpi_lobby())
    run.session.scene = "abnormal_lobby"

    with pytest.raises(AdbError) as error:
        run.run()

    assert error.value.code == "cloud_time_unreadable"
    assert run.session.taps == []
    assert [cmd for cmd, _ in run.session.requests].count("stop_app") == 1


@pytest.mark.parametrize("title", ["是否确认退出游戏", "是否确认退出游戏？", "确认退出游戏?"])
def test_exit_confirm_dialog_is_dismissed_by_continue_button(title):
    rows = [adb_cloud._Text(title, 554, 334, 725, 359),
            adb_cloud._Text("继续游戏", 453, 391, 542, 416),
            adb_cloud._Text("退出游戏", 647, 391, 736, 416)]
    stay = adb_cloud.exit_confirm_continue_point(rows)
    assert stay is not None and stay.text == "继续游戏"
    assert abs(stay.point[0] - 497.5) < 1 and abs(stay.point[1] - 403.5) < 1


def test_exit_confirm_dialog_requires_the_leave_button_beside_it():
    # 只有标题和「继续游戏」、没有右边的「退出游戏」，不当成退出确认弹窗。
    rows = [adb_cloud._Text("确认退出游戏", 554, 334, 725, 359),
            adb_cloud._Text("继续游戏", 453, 391, 542, 416)]
    assert adb_cloud.exit_confirm_continue_point(rows) is None
    # 「取消」和标题离得太远，也不算同一个面板。
    rows = [adb_cloud._Text("确认退出游戏", 554, 100, 725, 125),
            adb_cloud._Text("取消", 453, 600, 542, 625),
            adb_cloud._Text("退出游戏", 647, 600, 736, 625)]
    assert adb_cloud.exit_confirm_continue_point(rows) is None


def test_exit_confirm_dialog_is_dismissed_during_cloud_startup(cloud_run):
    run = cloud_run
    run.session.add_scene("exit_dialog", exit_dialog())
    run.session.next_scene["exit_dialog"] = "lobby"
    run.session.scene = "exit_dialog"

    run.run()

    # 点的是左边的「继续游戏」，然后照常从大厅走到游戏主界面，不会被弹窗卡住。
    first = run.session.taps[0]
    assert first[0] == "exit_dialog" and first[2] < 600
    assert run.session.scene == "main"


def test_exit_confirm_dismiss_does_not_swallow_unrecoverable_input_errors(monkeypatch):
    """触摸被系统拒绝时要把 AdbError 传出去，不能当成「没看到弹窗」吞掉。"""
    rows = [adb_cloud._Text("是否确认退出游戏", 554, 334, 725, 359),
            adb_cloud._Text("继续游戏", 453, 391, 542, 416),
            adb_cloud._Text("退出游戏", 647, 391, 736, 416)]
    config = SimpleNamespace(control_backend="adb", ui_profile="touch_720", adb_game_client="cloud")
    frame = Image.new("RGB", (1280, 720), (20, 20, 20))
    auto = SimpleNamespace(
        screenshot=frame,
        mouse_click=Mock(side_effect=AdbError("inject_denied", "系统拒绝触摸注入")),
    )
    monkeypatch.setattr(adb_cloud, "_read_text", lambda image: rows)

    with pytest.raises(AdbError) as error:
        adb_cloud.dismiss_exit_confirm_on_screen(config, auto)
    assert error.value.code == "inject_denied"

    # 取帧类的临时错误照旧降级成 False，不打断主流程。
    auto.mouse_click = Mock(side_effect=AdbError("frame_timeout", "取帧超时", frame_only=True))
    assert adb_cloud.dismiss_exit_confirm_on_screen(config, auto) is False

def test_exit_confirm_ignores_ordinary_confirmation_dialog():
    # 同样位置是「取消 / 确定」的普通确认框，不能被当成退出框点掉。
    rows = [adb_cloud._Text("提示", 612, 276, 668, 301),
            adb_cloud._Text("是否确认退出游戏", 554, 334, 725, 359),
            adb_cloud._Text("取消", 453, 391, 542, 416),
            adb_cloud._Text("确定", 647, 391, 736, 416)]
    assert adb_cloud.exit_confirm_continue_point(rows) is None
    # 「继续游戏 / 确认」也不行，右边必须明写「退出」。
    rows[-1] = adb_cloud._Text("确认", 647, 391, 736, 416)
    assert adb_cloud.exit_confirm_continue_point(rows) is None


def test_exit_confirm_requires_title_above_and_between_the_buttons():
    # 标题和按钮挤在同一行，不算同一个面板的上下关系。
    rows = [adb_cloud._Text("确认退出游戏", 500, 391, 650, 416),
            adb_cloud._Text("继续游戏", 453, 391, 542, 416),
            adb_cloud._Text("退出游戏", 647, 391, 736, 416)]
    assert adb_cloud.exit_confirm_continue_point(rows) is None
    # 两个按钮都在标题左边，标题没有夹在中间。
    rows = [adb_cloud._Text("确认退出游戏", 900, 334, 1050, 359),
            adb_cloud._Text("继续游戏", 453, 391, 542, 416),
            adb_cloud._Text("退出游戏", 647, 391, 736, 416)]
    assert adb_cloud.exit_confirm_continue_point(rows) is None


def test_exit_confirm_during_startup_respects_click_cooldown_and_gives_up(cloud_run):
    """启动阶段的弹窗点按走统一入口：受冷却和次数限制，不会连点也不无限重试。"""
    run = cloud_run
    run.session.add_scene("exit_dialog", exit_dialog())
    run.session.scene = "exit_dialog"

    with pytest.raises(AdbError) as error:
        run.run()

    assert error.value.code == "cloud_app_input_unconfirmed"
    taps = run.session.taps
    assert len(taps) == 3 and all(tap[0] == "exit_dialog" for tap in taps)
    assert all(later[1] - earlier[1] >= 5 for earlier, later in zip(taps, taps[1:]))


def test_exit_confirm_during_startup_propagates_inject_denied(cloud_run):
    """触摸被系统拒绝时要把 AdbError 报出去，不能降级成「没看到弹窗」等到启动超时。"""
    run = cloud_run
    run.session.add_scene("exit_dialog", exit_dialog())
    run.session.scene = "exit_dialog"
    original_request = run.session.request

    def deny_tap(cmd, **params):
        if cmd == "tap":
            raise AdbError("inject_denied", "系统拒绝触摸注入")
        return original_request(cmd, **params)

    run.session.request = deny_tap
    with pytest.raises(AdbError) as error:
        run.run()
    assert error.value.code == "inject_denied"


def test_unlimited_queue_time_waits_without_timeout_and_keeps_infinite_deadline_safe(cloud_run):
    """cloud_game_max_queue_time=0 表示无限制排队：超长排队不超时，进串流后恢复有限加载预算，且 ADB 调用不因 inf 溢出。"""
    import math

    run = cloud_run
    run.config.start_game_timeout = 10 / 60
    run.config.cloud_game_max_queue_time = 0
    # 覆盖默认 Clock 的 300s 守卫，模拟真实无限制排队超过 3 小时。
    run.clock.sleep = lambda seconds: setattr(run.clock, "now", run.clock.now + seconds)
    run.session.add_scene("queue", [row("排队中"), row("预计等待时间")])
    run.session.add_scene("stream_loading", [])
    run.session.next_scene["lobby"] = "queue"

    queue_ticks = [0]

    def advance_long_queue():
        if run.session.scene == "queue":
            queue_ticks[0] += 1
            # 第 1 次识别排队界面时先让 CloudAppStartup 进入排队态并设置 queue_deadline=inf，随后再推进超长等待时间。
            if 2 <= queue_ticks[0] <= 4:
                run.clock.now += 3600.0  # 累计推进 3 小时（> 120 分钟）
            elif queue_ticks[0] > 4:
                run.session.delayed_scene = "click_enter"
                run.session.delayed_until = run.clock.now + 4
                run.session.scene = "stream_loading"

    run.session.on_ocr = advance_long_queue
    run.run()
    assert run.clock.now > 10_800.0
    assert [tap[0] for tap in run.session.taps] == ["lobby", "click_enter"]

    # 直接验证 deadline=math.inf 时 _capture_virtual 不会因 int(inf * 1000) 抛出 OverflowError。
    frame = run.controller._capture_virtual((0, 0, 1280, 720), fresh=False, deadline=math.inf)
    assert frame is not False



def test_cloud_switch_does_not_take_over_before_streaming_starts(cloud_run):
    """云游戏先在大厅/排队页由 CloudAppStartup 处理，真正进入串流游戏画面才允许切号状态机接管。"""
    run = cloud_run
    calls = []

    def on_title_frame(image, frame, inputs, deadline):
        calls.append(run.session.scene)
        return "done"

    run.controller.start_game_process()
    ready = adb_ready.wait_for_game(run.controller, 30, on_title_frame=on_title_frame)
    assert ready == "main"
    assert calls and calls[0] == "click_enter"
    assert "lobby" not in calls


def virtual_row(text, x, y, width=100, height=28):
    scale = 1280 / 1920
    return row(text, x * scale, y * scale, width * scale, height * scale)


def test_cloud_account_switches_in_lobby_before_start_game(cloud_run, monkeypatch):
    """云游戏先在大厅切账号再点开始游戏：右上角图标→确认→点击任意地方登录→官服登录记录。"""
    from module.accounts import cloud_switch
    from module.accounts.login_records import Line

    run = cloud_run
    run.session.rows["lobby"] = lobby() + [row("通行证ID: 262941357", 1080, 10, 160, 24)]
    run.session.add_scene("confirm", [
        row("确认切换账号?", 580, 290, 140, 26),
        row("取消", 500, 390, 60, 26),
        row("确认", 740, 390, 60, 26),
    ])
    run.session.add_scene("gate", [row("点击任意地方登录", 560, 650, 160, 30)])
    run.session.add_scene("login", [
        virtual_row("miHoYo", 870, 368, 179, 60),
        virtual_row("155******08", 785, 482, 115, 27),
        virtual_row("进入游戏", 909, 611, 104, 31),
        virtual_row("登录其他账号", 887, 690, 146, 27),
    ])
    run.session.add_scene("switched", lobby())
    # 测试环境 OCR 行已是虚拟屏坐标，直接按比例换算到登录记录状态机，避免再触发放大重认。
    monkeypatch.setattr(cloud_switch, "lines_from_cloud", lambda image, rows, **kwargs: [
        Line(r.text, r.left * 1.5, r.top * 1.5,
             (r.right - r.left) * 1.5, (r.bottom - r.top) * 1.5)
        for r in rows
    ])
    run.session.next_scene = {
        "lobby": "confirm", "confirm": "gate", "gate": "login",
        "login": "switched", "switched": "click_enter", "click_enter": "main",
    }
    run.controller.start_game_process()
    ready = adb_ready.wait_for_game(
        run.controller, 30, cloud_account={"login_hint": "155******08", "uid": "111111"},
    )

    assert ready == "main"
    assert [tap[0] for tap in run.session.taps] == [
        "lobby", "confirm", "gate", "login", "switched", "click_enter",
    ]
    assert run.session.taps[0][2:4] == (1198, 47)


def test_cloud_account_switch_skips_when_lobby_uid_matches(cloud_run):
    run = cloud_run
    run.session.rows["lobby"] = lobby() + [row("通行证ID: 262941357", 1080, 10, 160, 24)]
    run.controller.start_game_process()
    ready = adb_ready.wait_for_game(
        run.controller, 30, cloud_account={"login_hint": "155******08", "uid": "262941357"},
    )

    assert ready == "main"
    assert [tap[0] for tap in run.session.taps] == ["lobby", "click_enter"]
    assert run.session.taps[0][2:4] != (1198, 47)

def test_cloud_account_switch_waits_until_lobby_page_shows(cloud_run, monkeypatch):
    """启动过渡页虽含「进入游戏」「登录其他账号」，但还不是大厅，不能提前点右上角切换账号。"""
    from module.accounts import cloud_switch
    from module.accounts.login_records import Line

    run = cloud_run
    run.session.rows["lobby"] = lobby() + [row("通行证ID: 262941357", 1080, 10, 160, 24)]
    run.session.add_scene("launch", [
        row("进入游戏", 550, 640, 160, 30),
        row("登录其他账号", 550, 690, 160, 30),
    ])
    run.session.add_scene("confirm", [
        row("确认切换账号?", 580, 290, 140, 26),
        row("取消", 500, 390, 60, 26),
        row("确认", 740, 390, 60, 26),
    ])
    run.session.add_scene("gate", [row("点击任意地方登录", 560, 650, 160, 30)])
    run.session.add_scene("login", [
        virtual_row("miHoYo", 870, 368, 179, 60),
        virtual_row("155******08", 785, 482, 115, 27),
        virtual_row("进入游戏", 909, 611, 104, 31),
        virtual_row("登录其他账号", 887, 690, 146, 27),
    ])
    run.session.add_scene("switched", lobby())
    run.session.scene = "launch"
    monkeypatch.setattr(cloud_switch, "lines_from_cloud", lambda image, rows, **kwargs: [
        Line(r.text, r.left * 1.5, r.top * 1.5,
             (r.right - r.left) * 1.5, (r.bottom - r.top) * 1.5)
        for r in rows
    ])
    run.session.next_scene = {
        "launch": "lobby", "lobby": "confirm", "confirm": "gate", "gate": "login",
        "login": "switched", "switched": "click_enter", "click_enter": "main",
    }
    run.controller.start_game_process()
    ready = adb_ready.wait_for_game(
        run.controller, 30, cloud_account={"login_hint": "155******08", "uid": "111111"},
    )

    assert ready == "main"
    assert [tap[0] for tap in run.session.taps] == [
        "launch", "lobby", "confirm", "gate", "login", "switched", "click_enter",
    ]
    # 过渡页只点入口按钮，不点大厅右上角的切换账号图标；大厅显示后才开始切号。
    assert run.session.taps[0][2:4] != (1198, 47)
    assert run.session.taps[1][2:4] == (1198, 47)

def test_cloud_switch_handles_sdk_confirm_window_without_sdk_recovery(cloud_run, monkeypatch):
    """切号点右上角后弹出的「确认切换账号?」是 SDK 窗口：应由切号状态机点按，SDK 恢复不能接管。"""
    from module.accounts import cloud_switch
    from module.accounts.login_records import Line
    from module.game import adb_sdk

    run = cloud_run
    run.session.rows["lobby"] = lobby() + [row("通行证ID: 262941357", 1080, 10, 160, 24)]
    run.session.add_scene("confirm", [
        row("确认切换账号?", 580, 290, 140, 26),
        row("取消", 500, 390, 60, 26),
        row("确认", 740, 390, 60, 26),
    ])
    run.session.add_scene("gate", [row("点击任意地方登录", 560, 650, 160, 30)])
    run.session.add_scene("login", [
        virtual_row("miHoYo", 870, 368, 179, 60),
        virtual_row("155******08", 785, 482, 115, 27),
        virtual_row("进入游戏", 909, 611, 104, 31),
        virtual_row("登录其他账号", 887, 690, 146, 27),
    ])
    run.session.add_scene("switched", lobby())
    monkeypatch.setattr(cloud_switch, "lines_from_cloud", lambda image, rows, **kwargs: [
        Line(r.text, r.left * 1.5, r.top * 1.5,
             (r.right - r.left) * 1.5, (r.bottom - r.top) * 1.5)
        for r in rows
    ])
    run.session.next_scene = {
        "lobby": "confirm", "confirm": "gate", "gate": "login",
        "login": "switched", "switched": "click_enter", "click_enter": "main",
    }

    def fail_recover(*args, **kwargs):
        raise AssertionError("云游戏切号期间不应进入 SDK 窗口恢复")

    monkeypatch.setattr(adb_sdk.SdkExitRecovery, "recover", fail_recover)
    checkpoints = []

    def before_tap():
        if run.session.scene == "lobby" and not run.session.taps:
            # 点右上角切换账号后弹出 ConfirmActivity（SDK 窗口）。
            run.controller._sdk_window = True
            run.controller._sdk_window_event = {
                "event_seq": 99,
                "activity": "com.miHoYo.hkrpg/com.mihoyo.combo.ConfirmActivity",
            }
        elif run.session.scene == "confirm":
            checkpoints.append(run.controller.account_switching)
            run.controller._sdk_window = False
            run.controller._sdk_window_event = None

    run.session.before_tap = before_tap
    run.controller.start_game_process()
    ready = adb_ready.wait_for_game(
        run.controller, 30, cloud_account={"login_hint": "155******08", "uid": "111111"},
    )

    assert ready == "main"
    assert checkpoints == [True]  # 确认弹窗期间放开 SDK 窗口检查，由切号状态机点「确认」
    assert [tap[0] for tap in run.session.taps] == [
        "lobby", "confirm", "gate", "login", "switched", "click_enter",
    ]
    assert not run.controller.account_switching


def test_cloud_startup_ignores_legacy_debug_account_field():
    """正式版不再有 switch_debug；旧账号 JSON 或调用方残留 debug 字段也不能让切号初始化报错。"""
    startup = adb_cloud.CloudAppStartup(
        SimpleNamespace(), 30, 100.0,
        account={"login_hint": "155******08", "uid": "111111", "debug": {"dir": "/tmp"}},
    )
    assert startup.switcher is not None
    assert startup.switcher.hint == "155******08"
    assert startup.switcher.uid == "111111"
