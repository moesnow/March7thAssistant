from types import SimpleNamespace
from unittest.mock import Mock

import pytest

win32gui = pytest.importorskip("win32gui")

import win32con

from tasks.game import starrailcontroller as module


@pytest.fixture
def controller():
    controller = object.__new__(module.StarRailController)
    controller.logger = Mock()
    return controller


@pytest.mark.parametrize("optimization_enabled", [True, False])
def test_running_game_uses_resolution_option(monkeypatch, optimization_enabled):
    import tasks.game as game

    controller = Mock()
    controller.switch_to_game.return_value = True
    monkeypatch.setattr(game, "StarRailController", Mock(return_value=controller))
    monkeypatch.setattr(game, "cfg", SimpleNamespace(
        cloud_game_enable=False,
        auto_set_resolution_enable=True,
        game_optimization_enable=optimization_enabled,
        auto_set_game_path_enable=False,
    ))
    monkeypatch.setattr(game, "auto", SimpleNamespace(input_handler=SimpleNamespace(is_background=False)))
    monkeypatch.setattr(game, "wait_until", Mock(return_value=True))
    monkeypatch.setattr(game.time, "sleep", Mock())

    game.start_game()

    controller.check_resolution.assert_called_once_with(1920, 1080, auto_resize=optimization_enabled)
    controller.start_game_process.assert_not_called()
    controller.change_resolution.assert_not_called()
    controller.change_auto_hdr.assert_not_called()


@pytest.mark.parametrize("work_area, expected_position", [
    ((-2560, 0, 0, 1368), (-1936, 249)),
    ((-1920, 0, 0, 1040), None),
])
def test_resize_respects_current_monitor(monkeypatch, controller, work_area, expected_position):
    controller.get_window_handle = Mock(return_value=123)
    monitor_from_window = Mock(return_value=456)
    monkeypatch.setattr(module, "win32api", SimpleNamespace(
        MonitorFromWindow=monitor_from_window,
        GetMonitorInfo=Mock(return_value={"Work": work_area}),
    ))
    set_window_pos = Mock()
    monkeypatch.setattr(module, "win32gui", SimpleNamespace(
        GetWindowLong=Mock(return_value=win32con.WS_OVERLAPPEDWINDOW),
        GetWindowRect=Mock(return_value=(-1460, 350, -11, 1181)),
        GetClientRect=Mock(return_value=(0, 0, 1433, 792)),
        SetWindowPos=set_window_pos,
    ))

    assert controller.resize_game_window(1920, 1080) is (expected_position is not None)

    monitor_from_window.assert_called_once_with(123, win32con.MONITOR_DEFAULTTONEAREST)
    if expected_position is None:
        set_window_pos.assert_not_called()
    else:
        flags = win32con.SWP_NOACTIVATE | win32con.SWP_NOZORDER | win32con.SWP_ASYNCWINDOWPOS
        set_window_pos.assert_called_once_with(123, 0, *expected_position, 1936, 1119, flags)


@pytest.mark.parametrize("style", [
    win32con.WS_POPUP,
    win32con.WS_OVERLAPPEDWINDOW | win32con.WS_MINIMIZE,
    win32con.WS_OVERLAPPEDWINDOW | win32con.WS_MAXIMIZE,
])
def test_resize_leaves_non_normal_windows_alone(monkeypatch, controller, style):
    controller.get_window_handle = Mock(return_value=123)
    gui = Mock()
    gui.GetWindowLong.return_value = style
    monkeypatch.setattr(module, "win32gui", gui)

    assert controller.resize_game_window(1920, 1080) is False
    gui.SetWindowPos.assert_not_called()


@pytest.mark.parametrize("accepts_resize", [True, False])
def test_resolution_rechecks_actual_size_after_request(monkeypatch, controller, accepts_resize):
    controller.get_resolution = Mock(side_effect=[(1433, 792), (1920, 1080)] if accepts_resize else None,
                                     return_value=(1433, 792))
    controller.resize_game_window = Mock(return_value=True)
    monkeypatch.setattr(module.time, "sleep", Mock())

    if accepts_resize:
        controller.check_resolution(1920, 1080, auto_resize=True)
        assert controller.get_resolution.call_count == 2
    else:
        with pytest.raises(ValueError, match="游戏分辨率不正确"):
            controller.check_resolution(1920, 1080, auto_resize=True)

    controller.resize_game_window.assert_called_once()
    assert controller.resize_game_window.call_args.args == (1920, 1080)


@pytest.fixture
def clock(monkeypatch):
    clock = SimpleNamespace(now=0, waits=[])

    def sleep(seconds):
        assert seconds >= 0
        clock.waits.append(seconds)
        clock.now += seconds

    clock.sleep = sleep
    clock.monotonic = lambda: clock.now
    monkeypatch.setattr(module, "time", clock)
    return clock


@pytest.fixture
def window(monkeypatch, controller, clock):
    window = SimpleNamespace(delay=0, ready_at=None, move_at=None, reads=[], requests=[])
    controller.get_window_handle = Mock(return_value=123)

    def get_client_rect(hwnd):
        window.reads.append(clock.now)
        size = (1920, 1080) if window.ready_at is not None and clock.now >= window.ready_at else (1433, 792)
        return (0, 0, *size)

    def set_window_pos(*args):
        window.requests.append(clock.now)
        window.ready_at = clock.now + window.delay

    def monitor_from_window(*args):
        return 1 if window.move_at is not None and clock.now < window.move_at else 2

    monkeypatch.setattr(win32gui, "GetClientRect", Mock(side_effect=get_client_rect))
    monkeypatch.setattr(win32gui, "GetWindowRect", Mock(return_value=(-1460, 350, -11, 1181)))
    monkeypatch.setattr(win32gui, "GetWindowLong", Mock(return_value=win32con.WS_OVERLAPPEDWINDOW))
    monkeypatch.setattr(win32gui, "SetWindowPos", Mock(side_effect=set_window_pos))
    monkeypatch.setattr(module, "win32api", SimpleNamespace(
        MonitorFromWindow=Mock(side_effect=monitor_from_window),
        GetMonitorInfo=Mock(side_effect=lambda monitor: {
            "Work": (0, 0, 1920, 1040) if monitor == 1 else (-2560, 0, 0, 1440),
        }),
    ))
    return window


@pytest.fixture
def running_game(monkeypatch, controller, clock):
    import tasks.game as game

    controller.launch_method = "direct"
    controller.switch_to_game = Mock(return_value=True)
    controller.start_game_process = Mock()
    controller.stop_game = Mock()
    monkeypatch.setattr(game, "StarRailController", Mock(return_value=controller))
    monkeypatch.setattr(game, "cfg", SimpleNamespace(
        cloud_game_enable=False, game_optimization_enable=True,
        auto_set_resolution_enable=True, auto_set_game_path_enable=False,
        update_via_launcher=False,
    ))
    monkeypatch.setattr(game, "auto", SimpleNamespace(input_handler=SimpleNamespace(is_background=False)))
    monkeypatch.setattr(game, "screen", SimpleNamespace(get_current_screen=Mock(return_value="main")))
    monkeypatch.setattr(game, "log", Mock())
    monkeypatch.setattr(game, "time", clock)
    monkeypatch.setattr(game, "wait_until", Mock(return_value=True))
    return game


@pytest.mark.parametrize("delay", [1, 35, 40])
def test_delayed_resize_does_not_restart_running_game(controller, window, running_game, delay):
    window.delay = delay

    running_game.start_game()

    assert window.requests == [0]
    assert window.reads[-1] == (1 if delay == 1 else 40)
    controller.stop_game.assert_not_called()
    controller.start_game_process.assert_not_called()


@pytest.mark.parametrize("delay, checked_at", [(0, 11), (25, 40)])
def test_moving_to_larger_monitor_retries_unsent_resize(controller, window, running_game, delay, checked_at):
    window.move_at = 5
    window.delay = delay

    running_game.start_game()

    assert window.requests == [10]
    assert window.reads[-1] == checked_at
    controller.stop_game.assert_not_called()
    controller.start_game_process.assert_not_called()


@pytest.mark.parametrize("auto_resize", [True, False])
def test_resolution_timeout_keeps_original_wait_budget(controller, window, clock, auto_resize):
    window.delay = 41

    with pytest.raises(ValueError, match="游戏分辨率不正确"):
        controller.check_resolution(1920, 1080, auto_resize=auto_resize)

    assert clock.now == 40
    assert window.requests == ([0] if auto_resize else [])
    # 调窗前还需读取一次客户区，用于计算边框；1 秒快检不占用原有检查。
    assert window.reads == ([0, 0, 1, 10, 20, 30, 40] if auto_resize else [0, 10, 20, 30, 40])


@pytest.mark.parametrize("move_at", [40, 41])
def test_unsuitable_monitor_stops_retrying_at_deadline(controller, window, clock, move_at):
    window.move_at = move_at

    with pytest.raises(ValueError, match="游戏分辨率不正确"):
        controller.check_resolution(1920, 1080, auto_resize=True)

    assert clock.now == 40
    assert window.requests == []


def test_deadline_during_window_read_prevents_resize(monkeypatch, controller, window, clock):
    get_client_rect = win32gui.GetClientRect

    def slow_read(hwnd):
        clock.now += 40
        return get_client_rect(hwnd)

    monkeypatch.setattr(win32gui, "GetClientRect", Mock(side_effect=slow_read))

    with pytest.raises(ValueError, match="游戏分辨率不正确"):
        controller.check_resolution(1920, 1080, auto_resize=True)

    assert clock.now == 40
    assert window.reads == [40]
    assert window.requests == []


def test_deadline_during_monitor_lookup_prevents_resize(monkeypatch, controller, window, clock):
    get_monitor_info = module.win32api.GetMonitorInfo

    def slow_lookup(monitor):
        clock.now += 40
        return get_monitor_info(monitor)

    monkeypatch.setattr(module.win32api, "GetMonitorInfo", Mock(side_effect=slow_lookup))

    with pytest.raises(ValueError, match="游戏分辨率不正确"):
        controller.check_resolution(1920, 1080, auto_resize=True)

    assert clock.now == 40
    assert window.requests == []


def test_stop_during_monitor_lookup_prevents_resize(monkeypatch, controller, window, running_game):
    from utils.pause import RunStopRequested

    get_monitor_info = module.win32api.GetMonitorInfo

    def stop_during_lookup(monitor):
        info = get_monitor_info(monitor)
        monkeypatch.setattr(module.pause_ctl, "check_stop", Mock(side_effect=RunStopRequested()))
        return info

    monkeypatch.setattr(module.win32api, "GetMonitorInfo", Mock(side_effect=stop_during_lookup))

    with pytest.raises(RunStopRequested):
        running_game.start_game()

    assert window.requests == []
    controller.stop_game.assert_not_called()
    controller.start_game_process.assert_not_called()


def test_resolution_stop_during_fast_check_does_not_restart(monkeypatch, controller, window, clock, running_game):
    from utils.pause import RunStopRequested

    def stop(seconds):
        raise RunStopRequested()

    monkeypatch.setattr(clock, "sleep", stop)

    with pytest.raises(RunStopRequested):
        running_game.start_game()

    assert window.requests == [0]
    controller.stop_game.assert_not_called()
    controller.start_game_process.assert_not_called()


def test_resize_sets_native_windows_client_size(controller):
    hwnd = win32gui.CreateWindow("STATIC", "March7th resolution test", win32con.WS_OVERLAPPEDWINDOW,
                                0, 0, 200, 160, 0, 0, 0, None)
    controller.get_window_handle = Mock(return_value=hwnd)
    try:
        assert controller.resize_game_window(320, 180)
        assert win32gui.GetClientRect(hwnd) == (0, 0, 320, 180)
    finally:
        win32gui.DestroyWindow(hwnd)
