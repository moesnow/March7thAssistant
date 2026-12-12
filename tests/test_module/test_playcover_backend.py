"""PlayCover 控制器：连接校验、取帧、触摸确认、启动等待与接入 playcover 后端。"""
import time
from types import SimpleNamespace

import pytest

from module.automation.input_base import limit_input_deadline
from module.config.platform import get_control_backend, get_ui_profile
from module.connection_values import build_target_supported, configured_profile, is_touch_device
from module.game import playcover
from module.game import playcover_transport as transport
from module.game.playcover_transport import PlayCoverError, PlayCoverSettings
from tests.test_module.maatools_fakes import BUNDLE, maatools, rgbx  # noqa: F401  maatools 是 fixture


@pytest.fixture
def controller_for(monkeypatch):
    monkeypatch.setattr(playcover, "ensure_supported_platform", lambda: None)
    monkeypatch.setattr(playcover, "get_ui_profile", lambda _cfg: SimpleNamespace(name="touch_720"))
    monkeypatch.setattr(playcover, "find_game_pid", lambda bundle: 4321 if bundle == BUNDLE else None)
    monkeypatch.setattr(playcover, "installed_game_bundles", lambda: (BUNDLE,))
    monkeypatch.setattr(playcover, "game_window_onscreen", lambda _pid: True)

    def build(server=None, *, settings=None, **config):
        if settings is None and server is not None:
            settings = PlayCoverSettings(True, server.port)
        monkeypatch.setattr(playcover, "read_game_settings", lambda _bundle: settings)
        cfg = SimpleNamespace(**{"start_game_timeout": 1, **config})
        logs = []
        logger = SimpleNamespace(**{level: (lambda message, level=level: logs.append((level, message)))
                                    for level in ("debug", "info", "warning", "error")})
        controller = playcover.PlayCoverGameController(cfg, logger=logger)
        controller.logs = logs
        return controller

    return build


def test_playcover_is_a_touch_device_backend():
    config = SimpleNamespace(control_backend="playcover", ui_profile=None, cloud_game_enable=False)

    assert get_control_backend(config) == "playcover"
    assert configured_profile(config) == "touch_720"
    assert get_ui_profile(SimpleNamespace(control_backend="playcover", ui_profile="pc_1080")).name == "touch_720"
    assert build_target_supported(config)
    assert [is_touch_device(name) for name in ("adb", "playcover", "local", "cloud")] == [True, True, False, False]


def test_playcover_runs_touch_routines_without_android_only_tasks(monkeypatch):
    from module.game import require_desktop_task
    from utils.tasks import task_is_supported

    config = SimpleNamespace(control_backend="playcover", ui_profile="touch_720", cloud_game_enable=False)
    supported = {task: task_is_supported(task, config) for task in ("main", "daily", "power", "redemption", "adb_check", "fight")}

    assert supported == {"main": True, "daily": True, "power": True, "redemption": False, "adb_check": False, "fight": False}
    with pytest.raises(PlayCoverError) as failed:
        require_desktop_task(config, "锄大地")
    assert failed.value.code == "desktop_task_unsupported"


def test_controller_captures_full_frames_and_crops(maatools, controller_for):
    server = maatools(size=(1920, 1080), frames=[rgbx((200, 10, 20), (1920, 1080))])
    controller = controller_for(server)

    assert controller.start_game_process()
    image, position, scale = controller.capture_frame()
    cropped, crop_position, _ = controller.capture_frame(crop=(0.5, 0.5, 0.25, 0.25))

    assert image.size == (1280, 720) and image.getpixel((5, 5)) == (200, 10, 20)
    assert (position, scale) == ((0, 0, 1280, 720), 1)
    assert cropped.size == (320, 180) and crop_position == (640, 360, 320, 180)
    assert any("缩放到 1280×720" in message for _, message in controller.logs)


@pytest.mark.parametrize(("options", "code"), [
    ({"bundle": "com.example.other"}, "bundle_mismatch"),
    ({"size": (1280, 800)}, "resolution"),
])
def test_controller_rejects_wrong_game_or_aspect_ratio(maatools, controller_for, options, code):
    controller = controller_for(maatools(**options))

    with pytest.raises(PlayCoverError) as failed:
        controller.start_game_process()

    assert failed.value.code == code and controller._client is None


def test_controller_requires_maatools_enabled(controller_for):
    controller = controller_for(settings=PlayCoverSettings(False, 1717))

    with pytest.raises(PlayCoverError) as failed:
        controller.start_game_process()

    assert failed.value.code == "maatools_disabled"


class _FakeClock:
    def __init__(self):
        self.now = 0.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class _ScriptedClient:
    """前 refusals 次连接时端口未开，随后 timeouts 次在 stage（connect 握手或 bundle_id 查询）超时。"""

    def __init__(self, refusals, timeouts=0, stage="connect"):
        self.refusals, self.timeouts, self.stage = refusals, timeouts, stage
        self.attempts = 0

    def __call__(self, port, timeout):
        return self

    def _maybe_time_out(self, stage):
        if stage == self.stage and self.refusals < self.attempts <= self.refusals + self.timeouts:
            raise PlayCoverError("timeout", "slow")

    def connect(self, *, deadline=None):
        self.attempts += 1
        if self.attempts <= self.refusals:
            raise PlayCoverError("not_listening", "closed")
        self._maybe_time_out("connect")
        self.connected = True

    def bundle_id(self, *, deadline=None):
        self._maybe_time_out("bundle_id")
        return BUNDLE

    def size(self, *, deadline=None):
        return 1280, 720

    def version(self, *, deadline=None):
        return 4

    def close(self):
        self.connected = False


GLOBAL = "com.HoYoverse.hkrpgoversea"


@pytest.mark.parametrize(("running", "installed", "expected"), [
    ({GLOBAL}, (BUNDLE, GLOBAL), GLOBAL),        # 正在运行的优先
    (set(), (GLOBAL,), GLOBAL),                  # 没在运行时用唯一安装的那个
    (set(), (BUNDLE, GLOBAL), "game_ambiguous"),
    ({BUNDLE, GLOBAL}, (BUNDLE, GLOBAL), "game_ambiguous"),
    (set(), (), "game_not_installed"),
])
def test_game_client_is_detected_without_configuration(controller_for, monkeypatch, running, installed, expected):
    controller = controller_for()
    monkeypatch.setattr(playcover, "find_game_pid", lambda bundle: 100 if bundle in running else None)
    monkeypatch.setattr(playcover, "installed_game_bundles", lambda: installed)

    if expected.startswith("game_"):
        with pytest.raises(PlayCoverError) as failed:
            controller._resolve_bundle()
        assert failed.value.code == expected
    else:
        assert controller._resolve_bundle() == expected


def _scripted_startup(monkeypatch, controller_for, *, refusals, pids, **client_options):
    clock = _FakeClock()
    client = _ScriptedClient(refusals, **client_options)
    launches = []
    pid_iter = iter(pids)
    monkeypatch.setattr(playcover, "time", clock)
    monkeypatch.setattr(playcover, "MaaToolsClient", client)
    monkeypatch.setattr(playcover, "launch_game", launches.append)
    controller = controller_for(settings=PlayCoverSettings(True, 1717), start_game_timeout=10)
    # 只有国服在 PlayCover 中；启动前识别客户端会先查一次进程。
    monkeypatch.setattr(playcover, "find_game_pid", lambda bundle: next(pid_iter, pids[-1]) if bundle == BUNDLE else None)
    return controller, client, launches, clock


def test_controller_launches_game_in_background_and_waits_for_maatools(monkeypatch, controller_for):
    controller, client, launches, clock = _scripted_startup(
        monkeypatch, controller_for, refusals=5, pids=[None, None, None, 99, 99, 99, 99, 99])

    assert controller.start_game_process()

    assert launches == [BUNDLE] and client.attempts == 6 and controller._pid == 99
    assert clock.now == pytest.approx(5.0)


def test_controller_reports_game_exit_during_startup(monkeypatch, controller_for):
    controller, _, launches, clock = _scripted_startup(
        monkeypatch, controller_for, refusals=10 ** 6, pids=[None, None, 99, 99, None])

    with pytest.raises(PlayCoverError) as failed:
        controller.start_game_process()

    assert failed.value.code == "game_exited" and launches == [BUNDLE]
    assert clock.now < 20


def test_controller_reports_missing_maatools_when_game_runs(monkeypatch, controller_for):
    controller, _, launches, clock = _scripted_startup(monkeypatch, controller_for, refusals=10 ** 6, pids=[77])

    with pytest.raises(PlayCoverError) as failed:
        controller.start_game_process()

    assert failed.value.code == "maatools_unavailable" and launches == []
    assert clock.now == pytest.approx(playcover._PORT_AFTER_PROCESS_SECONDS)


@pytest.mark.parametrize("stage", ["connect", "bundle_id"])
def test_startup_keeps_waiting_while_maatools_is_slow_to_answer(monkeypatch, controller_for, stage):
    # 游戏刚开端口、初始化较慢时握手或查询超时，不能误报端口被占用或连接断开，在启动时限内继续等待。
    controller, client, launches, _ = _scripted_startup(
        monkeypatch, controller_for, refusals=2, pids=[None, None, 99], timeouts=3, stage=stage)

    assert controller.start_game_process()

    assert launches == [BUNDLE] and client.attempts == 6 and controller._pid == 99
    assert sum(level == "debug" and "等待 MaaTools 就绪" in message for level, message in controller.logs) == 3


def test_startup_stops_waiting_when_running_game_never_answers(monkeypatch, controller_for):
    controller, _, launches, clock = _scripted_startup(
        monkeypatch, controller_for, refusals=0, pids=[77], timeouts=10 ** 6)

    with pytest.raises(PlayCoverError) as failed:
        controller.start_game_process()

    assert failed.value.code == "maatools_unavailable" and launches == []
    assert clock.now == pytest.approx(playcover._PORT_AFTER_PROCESS_SECONDS)


@pytest.mark.parametrize(("frames", "onscreen", "hidden"), [
    ("same", False, True),
    ("same", True, False),
    ("same", None, False),
    ("changing", False, False),
])
def test_minimized_window_is_reported_instead_of_reusing_frozen_frames(
        maatools, controller_for, monkeypatch, frames, onscreen, hidden):
    images = [rgbx((9, 9, 9))] * 4 if frames == "same" else [rgbx((value, 0, 0)) for value in range(4)]
    controller = controller_for(maatools(frames=images))
    monkeypatch.setattr(playcover, "_STILL_FRAME_SECONDS", 0.0)
    monkeypatch.setattr(playcover, "game_window_onscreen", lambda _pid: onscreen)
    controller.start_game_process()

    def capture_three_times():
        for _ in range(3):
            assert controller.capture_frame()

    if hidden:
        with pytest.raises(PlayCoverError) as failed:
            capture_three_times()
        assert failed.value.code == "window_hidden"
    else:
        capture_three_times()


def test_touches_are_scaled_to_playcover_resolution(maatools, controller_for):
    server = maatools(size=(1920, 1080), frames=[rgbx((0, 0, 0), (1920, 1080))])
    controller = controller_for(server)
    controller.start_game_process()
    inputs = controller.get_input_handler()

    assert inputs.mouse_click(640, 360)
    assert inputs.mouse_drag(100, 200, 300, 200, duration=0.05)
    assert inputs.mouse_down(10, 20) and inputs.mouse_move(20, 20) and inputs.mouse_up()
    assert not inputs.mouse_move(30, 30)
    controller.capture_frame()  # 触摸无应答，再走一次请求确认服务端已读完

    touches = server.touches
    assert touches[:2] == [(0, 960, 540, 0), (3, 960, 540, 0)]
    swipe = touches[2:-3]
    assert swipe[0] == (0, 150, 300, 0) and swipe[-1] == (3, 450, 300, 0)
    assert [phase for phase, *_ in swipe[1:-1]] == [1] * (len(swipe) - 2) and swipe[-2][1:3] == (450, 300)
    assert touches[-3:] == [(0, 15, 30, 0), (1, 30, 30, 0), (3, 30, 30, 0)]


def test_expired_input_deadline_sends_nothing(maatools, controller_for):
    server = maatools()
    controller = controller_for(server)
    controller.start_game_process()

    with limit_input_deadline(time.monotonic() - 1):
        assert controller.get_input_handler().mouse_click(10, 10) is False
    controller.capture_frame()

    assert server.touches == []


def test_text_input_is_reported_as_unsupported(controller_for):
    with pytest.raises(PlayCoverError) as failed:
        controller_for().get_input_handler().secretly_write("ABC")
    assert failed.value.code == "text_unsupported"


def test_dropped_connection_reconnects_once_then_reports_disconnect(maatools, controller_for):
    server = maatools()
    controller = controller_for(server)
    controller.start_game_process()
    controller.capture_frame()

    server.drop_clients()
    time.sleep(0.05)
    assert controller.capture_frame()
    assert any("已重新连接" in message for _, message in controller.logs)

    server.close()
    time.sleep(0.05)
    with pytest.raises(PlayCoverError) as failed:
        controller.capture_frame()
    assert failed.value.code == "disconnected"
    assert controller.capture_error_frame() is False


def test_failed_touch_write_is_not_reported_or_resent(maatools, controller_for, monkeypatch):
    controller = controller_for(maatools())
    controller.start_game_process()
    sent = []

    def broken_touch(*args, **kwargs):
        sent.append(args)
        controller._client.close()
        raise transport._disconnected("BrokenPipeError")

    monkeypatch.setattr(controller._client, "touch", broken_touch)

    assert controller.get_input_handler().mouse_click(10, 10) is False
    assert len(sent) == 1 and not controller._pointer_down


def test_touch_without_server_ack_is_not_reported(maatools, controller_for):
    server = maatools(drop_on={b"TUCH"})
    controller = controller_for(server)
    controller.start_game_process()

    # 服务端读到触摸后没有应答就断开：无法确认游戏收到，不能报告成功。
    assert controller.get_input_handler().mouse_down(10, 10) is False
    assert not controller._pointer_down and len(server.touches) == 1


def test_input_after_game_exit_is_never_reported_as_sent(maatools, controller_for):
    server = maatools()
    controller = controller_for(server)
    controller.start_game_process()
    server.close()

    try:
        result = controller.get_input_handler().mouse_down(10, 10)
    except PlayCoverError as error:
        assert error.code == "disconnected"
    else:
        assert result is False
    assert server.touches == []


def test_slow_reconnect_before_input_reports_not_sent(maatools, controller_for):
    server = maatools()
    controller = controller_for(server)
    controller.start_game_process()
    server.reply_delay = 0.5
    server.drop_clients()
    time.sleep(0.05)
    started = time.monotonic()

    # 重连没在操作时限内完成：按未送达处理，交给上层重新截图确认，而不是报告游戏已退出。
    assert controller.send_input("tap", x=10, y=10, timeout=0.2) is False
    assert server.touches == [] and time.monotonic() - started < 0.4


def test_touch_ack_timeout_is_reported_as_not_sent(maatools, controller_for, monkeypatch):
    server = maatools()
    controller = controller_for(server)
    controller.start_game_process()
    monkeypatch.setattr(playcover, "_RELEASE_TIMEOUT", 0.1)
    server.hang_on = {b"SIZE"}

    assert controller.send_input("tap", x=10, y=10, timeout=0.1) is False
    assert not controller._pointer_down and [phase for phase, *_ in server.touches] == [0, 3]


def test_swipe_stops_at_operation_deadline_and_lifts_touch(maatools, controller_for):
    server = maatools()
    controller = controller_for(server)
    controller.start_game_process()

    with limit_input_deadline(time.monotonic() + 0.06):
        assert controller.get_input_handler().mouse_drag(100, 100, 500, 100, duration=0.2) is False
    controller.capture_frame()

    phases = [phase for phase, *_ in server.touches]
    assert phases[0] == 0 and phases[-1] == 3 and set(phases[1:-1]) <= {1}
    assert len(phases) - 2 < 12  # 0.2 秒的滑动应有 12 次移动，时限到后不再发送
    assert server.touches[-1][1:3] == server.touches[-2][1:3] and not controller._pointer_down


def test_controller_capture_does_not_stretch_past_its_deadline(maatools, controller_for, monkeypatch):
    controller = controller_for(maatools(scrn_delays=(0.0, 0.3)))
    controller.start_game_process()
    monkeypatch.setattr(playcover, "_MIN_CAPTURE_SECONDS", 0.1)
    started = time.monotonic()

    assert controller.capture_frame(capture_deadline=started + 0.1) is False
    assert time.monotonic() - started < 0.25
    assert controller.capture_frame(health_deadline=time.monotonic() - 1) is False


@pytest.mark.parametrize("drop", ["before_capture", "during_capture"])
def test_slow_reconnect_during_capture_is_retried_not_reported_as_exit(maatools, controller_for, monkeypatch, drop):
    server = maatools()
    controller = controller_for(server)
    controller.start_game_process()
    monkeypatch.setattr(playcover, "_MIN_CAPTURE_SECONDS", 0.1)
    # 游戏过图卡顿：端口仍开着，但握手暂时没有应答。
    server.reply_delay = 0.5
    if drop == "before_capture":
        server.drop_clients()
        time.sleep(0.05)
    else:
        server.drop_on = {b"SCRN"}
    started = time.monotonic()

    assert controller.capture_frame(capture_deadline=started + 0.2) is False
    assert time.monotonic() - started < 0.4

    server.reply_delay, server.drop_on = 0.0, set()
    assert controller.capture_frame()


def _one_shot_screenshot(controller, monkeypatch, crop=(0, 0, 1, 1)):
    import module.automation.automation as automation_module
    import module.game as game_module
    from module.config import cfg
    from module.config.platform import pin_game_connection

    monkeypatch.setitem(game_module._CONTROLLER_FACTORIES, "playcover", lambda: controller)
    automation = object.__new__(automation_module.Automation)
    automation.window_title, automation.logger = "test-game", SimpleNamespace(error=print, debug=print)
    monkeypatch.setattr(automation, "_is_debug_enabled", lambda: False)
    profile = get_ui_profile(SimpleNamespace(control_backend="playcover", ui_profile="touch_720"))

    # screenshot_retry_timeout(0) 只表示不重试，仍要取一次画面。
    with pin_game_connection(cfg, connection=("playcover", profile)):
        with automation_module.screenshot_retry_timeout(0):
            return automation.take_screenshot(crop=crop)


def test_one_shot_screenshot_during_slow_reconnect_reports_frame_timeout(maatools, controller_for, monkeypatch):
    server = maatools()
    controller = controller_for(server)
    controller.start_game_process()
    monkeypatch.setattr(playcover, "_MIN_CAPTURE_SECONDS", 0.1)
    server.reply_delay = 0.5
    server.drop_clients()
    time.sleep(0.05)

    # 例如启动流程的 recover() 只取一次画面：外层按可重试的截图超时处理，而不是「游戏已退出」。
    with pytest.raises(PlayCoverError) as failed:
        _one_shot_screenshot(controller, monkeypatch)
    assert failed.value.code == "frame_timeout"


def test_one_shot_automation_screenshot_takes_a_frame(maatools, controller_for, monkeypatch):
    controller = controller_for(maatools(frames=[rgbx((40, 50, 60))]))
    controller.start_game_process()

    image, position, _ = _one_shot_screenshot(controller, monkeypatch, crop=(0, 0, 0.5, 0.5))

    assert image.size == (640, 360) and image.getpixel((1, 1)) == (40, 50, 60)
    assert position == (0, 0, 640, 360)


def test_capture_before_start_asks_to_start_game(controller_for):
    with pytest.raises(PlayCoverError) as failed:
        controller_for().capture_frame()
    assert failed.value.code == "not_connected"


def test_finish_run_keeps_game_and_stop_game_terminates_it(maatools, controller_for, monkeypatch):
    server = maatools()
    controller = controller_for(server)
    controller.start_game_process()

    assert controller.finish_run() and controller._client is None and not server.terminated

    controller.start_game_process()
    monkeypatch.setattr(playcover, "find_game_pid", lambda _bundle: None)
    assert controller.stop_game()
    deadline = time.monotonic() + 2
    while not server.terminated and time.monotonic() < deadline:
        time.sleep(0.01)
    assert server.terminated and controller._client is None


def test_startup_errors_use_playcover_guidance(controller_for):
    from module.game.adb_transport import AdbError

    controller = controller_for()
    replaced = controller.describe_startup_error(AdbError("touch_unresponsive", "OPPO"))
    kept = AdbError("game_updating", "更新中")

    assert isinstance(replaced, PlayCoverError) and replaced.code == "touch_unresponsive"
    assert "PlayCover" in str(replaced) and "OPPO" not in str(replaced)
    assert controller.describe_startup_error(kept) is kept
