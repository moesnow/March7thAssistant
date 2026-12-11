"""用合成画面和输入回执验证列表恢复及触屏导航，不连接真实设备。"""
import importlib
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from PIL import Image
import pytest

from module.automation.input_base import limit_input_deadline
from module.game.adb import AdbGameController
from module.game.adb_transport import AdbError
from module.screen.screen import Screen
from tasks.base import list_drag
from tasks.touch import power
from utils.pause import RunStopRequested


class Clock:
    def __init__(self):
        self.now = 0.0
        self.waits = []
        self.on_sleep = None

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds
        self.waits.append(seconds)
        if self.on_sleep is not None:
            self.on_sleep(seconds)


def _line(text, x=130, y=45):
    return ([(x, y), (x + 40, y), (x + 40, y + 18), (x, y + 18)], (text, 1.0))


@pytest.mark.parametrize("status,completed,moving,expired,rounds,ratio", [
    ("ok", True, False, False, 2, 0.0),
    ("drag_incomplete", False, False, False, 2, 0.0),
    ("not_settled", True, True, False, 16, 1.0),
    ("budget_expired", True, False, True, 0, None),
])
@pytest.mark.parametrize("factory", [SimpleNamespace, Mock])
def test_drag_records_reason_and_last_observation(monkeypatch, status, completed, moving, expired, rounds, ratio, factory):
    clock = Clock()
    logger = Mock()
    monkeypatch.setattr(list_drag, "time", clock)
    monkeypatch.setattr(list_drag, "log", logger)
    auto = factory(drag_mouse=Mock(return_value=completed))
    captures = 0

    def capture(*, crop):
        nonlocal captures
        captures += 1
        shade = 255 * (captures % 2) if moving else 0
        auto.screenshot = Image.new("RGB", (24, 16), (shade,) * 3)
        return auto.screenshot, crop, 1

    auto.take_screenshot = Mock(side_effect=capture)
    with limit_input_deadline(0 if expired else None):
        result = list_drag.drag_list(auto, (0.5, 0.7), (0.5, 0.3), crop=(0, 0, 1, 1))

    assert result is (status == "ok")
    assert auto.last_drag_status == status
    assert auto.last_drag_detail == {
        "rounds": rounds, "completed": None if expired else completed, "changed_ratio": ratio,
    }
    assert auto.drag_mouse.call_count == int(not expired)
    if result:
        logger.debug.assert_not_called()
    else:
        message = logger.debug.call_args.args[0]
        assert all(field in message for field in (status, f"rounds={rounds}", "completed=", f"changed_ratio={ratio}"))


def test_drag_diagnostics_allow_read_only_objects_and_replace_old_status(monkeypatch):
    monkeypatch.setattr(list_drag, "time", Clock())
    frame = Image.new("RGB", (24, 16))

    class ReadOnlyAuto:
        __slots__ = ()

        def drag_mouse(self, *_args):
            return False

        def take_screenshot(self, *, crop):
            return frame, crop, 1

    assert list_drag.drag_list(ReadOnlyAuto(), (0.5, 0.7), (0.5, 0.3), crop=(0, 0, 1, 1)) is False
    auto = SimpleNamespace(drag_mouse=Mock(return_value=False), take_screenshot=Mock(return_value=(frame, None, 1)))
    assert list_drag.drag_list(auto, (0.5, 0.7), (0.5, 0.3), crop=(0, 0, 1, 1)) is False
    assert auto.last_drag_status == "drag_incomplete"
    auto.drag_mouse.return_value = True
    assert list_drag.drag_list(auto, (0.5, 0.7), (0.5, 0.3), crop=(0, 0, 1, 1)) is True
    assert auto.last_drag_status == "ok"


def test_custom_stability_failure_reports_actual_pixel_change(monkeypatch):
    monkeypatch.setattr(list_drag, "time", Clock())
    frame = Image.new("RGB", (24, 16))
    auto = SimpleNamespace(drag_mouse=lambda *_: True, take_screenshot=lambda **_: (frame, None, 1))
    assert list_drag.drag_list(auto, (0.5, 0.7), (0.5, 0.3), crop=(0, 0, 1, 1),
                               is_stable=lambda *_: False) is False
    assert auto.last_drag_status == "not_settled"
    assert auto.last_drag_detail == {"rounds": 16, "completed": True, "changed_ratio": 0.0}


def test_budget_expiring_during_stability_keeps_the_last_observation(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(list_drag, "time", clock)
    frames = iter(Image.new("RGB", (24, 16), color) for color in ("black", "white"))
    auto = SimpleNamespace(drag_mouse=lambda *_: True, take_screenshot=lambda **_: (next(frames), None, 1))

    def inspect(*_):
        clock.now = 10
        return True

    with limit_input_deadline(10):
        assert list_drag.drag_list(auto, (0.5, 0.7), (0.5, 0.3), crop=(0, 0, 1, 1), is_stable=inspect) is False
    assert auto.last_drag_status == "budget_expired"
    assert auto.last_drag_detail == {"rounds": 1, "completed": True, "changed_ratio": 1.0}


@pytest.fixture
def list_search(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(power, "time", clock)
    monkeypatch.setattr(list_drag, "time", clock)
    monkeypatch.setattr("utils.wait.time", clock)

    def build(*, count=6, visible=None, results=(), moving=False, kind=power.CAVERN, reverse=False):
        titles = [f"合成副本{letter}" for letter in "甲乙丙丁戊己"[:count]]
        if reverse:
            titles.reverse()
        catalog = dict.fromkeys(titles, "副本") if kind != power.CRIMSON_CALYX else dict(zip(titles, titles))
        monkeypatch.setattr(power, "get_raw_instance_names", lambda: {kind: catalog})
        state = SimpleNamespace(titles=titles, visible=visible or titles[1], page=0, drags=[], on_drag=None,
                                moving=moving, captures=0, stopped=False, frame_title=None)
        auto = SimpleNamespace()

        def checkpoint():
            if state.stopped:
                raise RunStopRequested()

        monkeypatch.setattr(power.pause_ctl, "check_stop", checkpoint)
        monkeypatch.setattr(power.pause_ctl, "checkpoint", checkpoint)

        def capture(*, crop):
            assert crop == power.INDEX_ROWS
            state.captures += 1
            state.frame_title = state.visible
            shade = (state.captures if state.moving else state.page) % 2 * 255
            auto.screenshot = Image.new("RGB", (36, 24), (shade,) * 3)
            return auto.screenshot, crop, 1

        def read():
            auto.ocr_result = [_line(state.frame_title), _line("进入", 640, 59)]

        def drag(start, end, duration, end_pause):
            state.drags.append((start, end, duration, end_pause))
            if state.on_drag is not None:
                state.on_drag(len(state.drags))
            return results[len(state.drags) - 1] if len(state.drags) <= len(results) else True

        def check_screen(_target):
            # 实际界面识别会覆盖 crop；下一次比较列表前必须恢复右栏截图。
            auto.screenshot = Image.new("RGB", (1280, 720))
            return True

        auto.take_screenshot = Mock(side_effect=capture)
        auto.perform_ocr = Mock(side_effect=read)
        auto.drag_mouse = Mock(side_effect=drag)
        nav = SimpleNamespace(check_screen=Mock(side_effect=check_screen))
        monkeypatch.setattr(power, "auto", auto)
        monkeypatch.setattr(power, "screen", nav)

        def search(deadline=180, *, target=None):
            with limit_input_deadline(deadline):
                return power._find_instance_entry_in_list(kind, target or titles[-1])

        return state, auto, nav, clock, search

    return build


def test_failed_drag_can_already_have_exposed_target(list_search):
    state, auto, nav, _, search = list_search(results=[False])
    state.on_drag = lambda _: setattr(state, "visible", state.titles[-1])
    assert search() == (_line("进入", 640, 59)[0], "进入")
    assert len(state.drags) == 1 and auto.last_drag_status == "drag_incomplete"
    nav.check_screen.assert_not_called()


@pytest.mark.parametrize("check_result", [True, Mock()])
def test_two_incomplete_drags_recover_on_the_same_direction(list_search, check_result):
    state, _, nav, clock, search = list_search(results=[False, False, True])
    nav.check_screen.side_effect = None
    nav.check_screen.return_value = check_result
    state.on_drag = lambda n: setattr(state, "visible", state.titles[-1]) if n == 3 else None
    assert search()
    assert len(state.drags) == 3
    assert all(end[1] < start[1] for start, end, *_ in state.drags)
    assert clock.waits.count(0.3) == 2


@pytest.mark.parametrize("moving,results,error,status", [
    (False, [False] * 4, "生存索引列表未稳定：拖动输入未完成", "drag_incomplete"),
    (True, [True] * 4, "生存索引列表未稳定", "not_settled"),
])
def test_drag_failure_recovery_has_a_shared_limit(list_search, moving, results, error, status):
    state, auto, _, clock, search = list_search(results=results, moving=moving)
    with pytest.raises(power.PowerError, match=error):
        search()
    assert len(state.drags) == 3
    assert clock.waits.count(0.3) == 2
    assert auto.last_drag_status == status


def test_failure_after_leaving_guide_stops_without_more_drags(list_search):
    state, _, nav, clock, search = list_search(results=[False])
    nav.check_screen.side_effect = None
    nav.check_screen.return_value = False
    with pytest.raises(power.PowerError, match="已离开生存索引界面"):
        search()
    assert len(state.drags) == 1
    assert 0.3 not in clock.waits


@pytest.mark.parametrize("phase", ["drag", "screen_check", "recovery_wait"])
@pytest.mark.parametrize("stopped", [False, True])
def test_drag_recovery_respects_deadline_and_stop(list_search, phase, stopped):
    state, auto, nav, clock, search = list_search(results=[False])

    def interrupt(*_):
        if stopped:
            state.stopped = True
        else:
            clock.now = 10
        return True

    if phase == "drag":
        state.on_drag = interrupt
    elif phase == "screen_check":
        nav.check_screen.side_effect = interrupt
    else:
        clock.on_sleep = lambda seconds: interrupt() if seconds == 0.3 else None

    with pytest.raises(RunStopRequested if stopped else power.PowerError, match=None if stopped else "查找副本超时"):
        search(10)
    assert len(state.drags) == 1
    if phase == "drag":
        auto.perform_ocr.assert_called_once()
        nav.check_screen.assert_not_called()


def test_target_arriving_during_recovery_wait_avoids_another_drag(list_search):
    state, _, _, clock, search = list_search(results=[False])
    clock.on_sleep = lambda seconds: setattr(state, "visible", state.titles[-1]) if seconds == 0.3 else None
    assert search()
    assert len(state.drags) == 1


def test_failure_recovery_limit_is_not_reset_when_direction_changes(list_search):
    state, _, _, _, search = list_search(count=3, results=[False, True, True, False, True, False])
    with pytest.raises(power.PowerError, match="拖动输入未完成"):
        search()
    assert [end[1] < start[1] for start, end, *_ in state.drags] == [True] * 3 + [False] * 3


def test_second_unchanged_drag_uses_an_offset_trajectory(list_search):
    state, _, _, _, search = list_search()

    def reveal(_):
        if state.drags[-1][0][0] == 1030 / 1920:
            state.visible = state.titles[-1]

    state.on_drag = reveal
    assert search()
    assert [start[0] for start, *_ in state.drags] == [1100 / 1920, 1030 / 1920]


@pytest.mark.parametrize("kind", [power.CAVERN, power.CRIMSON_CALYX])
@pytest.mark.parametrize("reverse", [False, True])
def test_full_catalog_checks_boundary_once_more_before_reversing(list_search, kind, reverse):
    state, _, _, _, search = list_search(kind=kind, reverse=reverse)
    state.on_drag = lambda n: setattr(state, "visible", state.titles[-1]) if n == 3 else None
    assert search()
    assert [end[1] < start[1] for start, end, *_ in state.drags] == [True] * 3
    assert state.drags[-1][2] > state.drags[0][2]


@pytest.mark.parametrize("bud_names", [
    ("合成花蕾甲", "合成花蕾乙", "合成花蕾甲", "合成花蕾丙", "合成花蕾丁", "合成花蕾戊"),
    ("合成花蕾甲",) * 6,
], ids=["repeated-first-bud", "fewer-buds-than-locations"])
def test_crimson_middle_location_with_first_bud_still_checks_boundary(list_search, monkeypatch, bud_names):
    state, auto, nav, _, search = list_search(kind=power.CRIMSON_CALYX)
    catalog = {"无": "无", **dict(zip(state.titles, bud_names))}
    monkeypatch.setattr(power, "get_raw_instance_names", lambda: {power.CRIMSON_CALYX: catalog})
    state.visible = state.titles[2]
    read = auto.perform_ocr.side_effect

    def read_location_and_bud():
        read()
        auto.ocr_result.insert(0, _line(catalog[state.frame_title], y=5))

    auto.perform_ocr.side_effect = read_location_and_bud
    state.on_drag = lambda n: setattr(state, "visible", state.titles[-1]) if n == 3 else None

    assert search() == (_line("进入", 640, 59)[0], "进入")
    assert [end[1] < start[1] for start, end, *_ in state.drags] == [True] * 3
    nav.check_screen.assert_called_once_with("guide3")


@pytest.mark.parametrize("count,boundary,expected", [(3, False, 4), (6, False, 6), (6, True, 6)])
def test_boundary_confirmation_and_small_catalogs_remain_bounded(list_search, count, boundary, expected):
    state, _, _, _, search = list_search(count=count)
    if boundary:
        state.visible = state.titles[0]
    assert search() is None
    assert [end[1] < start[1] for start, end, *_ in state.drags] == [True] * (expected // 2) + [False] * (expected // 2)


def test_extra_boundary_probe_requires_guide_and_never_drags_another_page(list_search):
    state, _, nav, _, search = list_search()
    nav.check_screen.side_effect = None
    nav.check_screen.return_value = False
    with pytest.raises(power.PowerError, match="已离开生存索引界面"):
        search()
    assert len(state.drags) == 2


def test_last_catalog_entry_still_checks_boundary(list_search):
    state, _, nav, _, search = list_search()
    state.visible = state.titles[-1]
    assert search(target=state.titles[2]) is None
    assert len(state.drags) == 6
    assert nav.check_screen.call_count == 2
    nav.check_screen.assert_called_with("guide3")


def test_moving_list_search_keeps_the_per_direction_drag_limit(list_search):
    state, _, _, _, search = list_search()
    state.on_drag = lambda _: setattr(state, "page", state.page + 1)
    assert search() is None
    assert len(state.drags) == 24


@pytest.mark.parametrize("case,reason", [
    ("up", "pointer_not_down"), ("move", "pointer_not_down"),
    ("sdk_window", "display_unavailable"), ("moving", "display_unavailable"),
    ("wrong_display", "display_unavailable"), ("portrait", "game_not_focused"),
    ("lost_focus", "game_not_focused"), ("deadline", "budget_expired"),
    ("game_not_on_display", "game_not_on_display"), ("sdk_window_active", "sdk_window_active"),
    ("not_delivered", "not_delivered"), ("missing_receipt", "not_delivered"),
    ("asleep", "woke_refresh_required"), ("asleep_race", "device_asleep_refresh_required"),
])
def test_adb_false_receipts_log_only_command_reason_and_runtime(monkeypatch, case, reason):
    controller = AdbGameController(SimpleNamespace(), logger=Mock())
    controller._display_id = controller._game_display_id = 7
    controller._landscape = True
    controller._poll_events = Mock()
    controller._call = Mock(return_value=({"delivered": True, "input_ns": 1}, b""))
    controller.service_features = Mock(return_value={"auto_wake"})
    controller._ensure_awake = Mock(side_effect=lambda *_args, **_kwargs: setattr(controller, "_interactive", True))
    controller._emulator_game_has_focus = Mock(return_value=False)
    command = "tap"
    params = {"x": 10, "y": 20}
    if case in ("up", "move"):
        command, params = "touch", {"action": case}
    elif case in ("sdk_window", "moving"):
        setattr(controller, "_" + case, True)
    elif case == "wrong_display":
        controller._watching = True
        controller._game_display_id = 8
    elif case in ("portrait", "lost_focus"):
        controller._display_id = 0
        controller._landscape = case != "portrait"
    elif case in ("game_not_on_display", "sdk_window_active", "asleep_race"):
        controller._call.side_effect = AdbError("device_asleep" if case == "asleep_race" else case, "合成输入拒绝")
    elif case in ("not_delivered", "missing_receipt"):
        controller._call.return_value = ({"delivered": False} if case == "not_delivered" else {}, b"")
    elif case == "asleep":
        controller._interactive = False
    clock = Clock()
    monkeypatch.setattr("module.game.adb.time", clock)
    with limit_input_deadline(0 if case == "deadline" else None):
        assert controller.send_input(command, **params) is False
    message = controller.logger.debug.call_args.args[0]
    assert all(field in message for field in (f"command={command}", f"reason={reason}", "display_id=", "game_display_id=",
                                              "sdk_window=", "moving=", "interactive=", "delivered="))
    assert "x=" not in message and "y=" not in message
    assert controller._call.call_count == int(case in {
        "game_not_on_display", "sdk_window_active", "asleep_race", "not_delivered", "missing_receipt",
    })


@pytest.fixture
def navigation(monkeypatch):
    module = importlib.import_module("module.screen.screen")
    clock = Clock()
    monkeypatch.setattr(module, "time", clock)
    monkeypatch.setattr(module, "raise_if_cloud_floating_ball", Mock())

    def build(*, touch=True, receipt=True, arrive_after=2, origin="main", target="guide2"):
        config = SimpleNamespace(ui_profile="touch_720" if touch else "pc_1080", control_backend="adb" if touch else "local")
        monkeypatch.setattr(module, "cfg", config)
        state = SimpleNamespace(page=origin, frame=None, clicks=[], probes=[], on_capture=None, on_origin=None, stopped=False)
        screen = object.__new__(Screen)
        screen.__init__(logger=Mock())
        operations = ["auto.click_element('合成按钮', 'image')"]
        screen.screen_map = {origin: {"name": "原界面", "actions": [{"target_screen": target, "actions_list": operations}]},
                             target: {"name": "目标界面", "actions": []}}
        screen.current_screen = origin
        auto = SimpleNamespace(last_click_status=None)

        def checkpoint():
            if state.stopped:
                raise RunStopRequested()

        monkeypatch.setattr(module.pause_ctl, "checkpoint", checkpoint)

        def click(*_args):
            checkpoint()
            state.clicks.append(clock.now)
            if arrive_after is not None and len(state.clicks) >= arrive_after:
                state.page = target
            auto.last_click_status = "clicked" if receipt else "dispatch_failed"
            return receipt

        def check(page, *, take_screenshot=True):
            checkpoint()
            if take_screenshot:
                if state.on_capture is not None:
                    state.on_capture()
                state.frame = state.page
                auto.screenshot = Image.new("RGB", (24, 16))
            else:
                if state.on_origin is not None:
                    state.on_origin()
            state.probes.append((page, take_screenshot, state.frame))
            matched = state.frame == page
            if matched:
                screen.current_screen = page
            return matched

        auto.click_element = Mock(side_effect=click)
        monkeypatch.setattr(module, "auto", auto)
        screen.check_screen = Mock(side_effect=check)

        def switch(*, max_recursion=0, autotry=False, on_timeout=None):
            screen._switch_screen(origin, target, max_recursion, autotry=autotry, on_timeout=on_timeout)

        return screen, state, auto, clock, switch

    return build


@pytest.mark.parametrize("receipt,expected_time", [(False, 0), (True, 2.5), (None, 2.5)])
@pytest.mark.parametrize("origin,target", [("main", "guide2"), ("guide2", "guide3"), ("guide3", "guide2")])
def test_touch_navigation_resends_on_a_fresh_confirmed_origin(navigation, receipt, expected_time, origin, target):
    screen, state, _, _, switch = navigation(receipt=receipt, origin=origin, target=target)
    switch()
    assert state.clicks == [0, expected_time]
    assert screen.current_screen == target
    assert (origin, False, origin) in state.probes


@pytest.mark.parametrize("receipt", [True, False])
def test_arrival_is_checked_before_considering_a_resend(navigation, receipt):
    screen, state, _, _, switch = navigation(receipt=receipt, arrive_after=1)
    switch()
    assert len(state.clicks) == 1
    assert screen.current_screen == "guide2"
    assert not any(not fresh for _, fresh, _ in state.probes)


@pytest.mark.parametrize("receipt", [True, False])
def test_unknown_or_different_page_never_receives_original_action_again(navigation, receipt):
    screen, state, _, _, switch = navigation(receipt=receipt, arrive_after=None)
    state.on_capture = lambda: setattr(state, "page", "另一界面")
    with pytest.raises(RuntimeError, match="无法切换到指定游戏界面"):
        switch()
    assert len(state.clicks) == 1
    assert all(frame != "main" for _, _, frame in state.probes)


@pytest.mark.parametrize("phase", ["first_frame", "origin_probe", "wait"])
@pytest.mark.parametrize("stopped", [False, True])
def test_navigation_cannot_resend_after_stop_or_shared_deadline(navigation, phase, stopped):
    screen, state, _, clock, switch = navigation(receipt=False, arrive_after=None)

    def interrupt(*_):
        if stopped:
            state.stopped = True
        else:
            clock.now = 1

    if phase == "first_frame":
        state.on_capture = interrupt
    elif phase == "origin_probe":
        state.on_origin = interrupt
    else:
        # 无明确失败回执，等到下一帧前让外层预算或停止信号生效。
        screen.perform_operations = Mock(return_value=True)
        clock.on_sleep = interrupt
    with limit_input_deadline(1):
        with pytest.raises(RunStopRequested if stopped else RuntimeError):
            switch()
    assert len(state.clicks) == int(phase != "wait")
    if phase == "wait":
        screen.perform_operations.assert_called_once()


def test_deadline_expiring_during_resend_prevents_timeout_recovery(navigation):
    screen, state, auto, clock, switch = navigation(receipt=False, arrive_after=None)
    click = auto.click_element.side_effect

    def slow_second_click(*args):
        result = click(*args)
        if len(state.clicks) == 2:
            clock.now = 1
        return result

    auto.click_element.side_effect = slow_second_click
    auto.recover = Mock()
    screen.screen_map["main"]["actions"][0]["actions_list_on_timeout"] = ["auto.recover()"]
    on_timeout = Mock()
    screen.change_to = Mock()
    with limit_input_deadline(1):
        with pytest.raises(RuntimeError, match="无法切换到指定游戏界面"):
            switch(max_recursion=1, on_timeout=on_timeout)
    assert state.clicks == [0, 0]
    auto.recover.assert_not_called()
    screen.change_to.assert_not_called()
    on_timeout.assert_not_called()


def test_resend_limit_preserves_timeout_operations(navigation):
    screen, state, auto, clock, switch = navigation(arrive_after=None)

    def recover():
        state.page = "guide2"
        return True

    auto.recover = Mock(side_effect=recover)
    screen.screen_map["main"]["actions"][0]["actions_list_on_timeout"] = ["auto.recover()"]
    switch()
    assert state.clicks == [0, 2.5]
    auto.recover.assert_called_once()
    assert screen.current_screen == "guide2" and clock.now >= 10


def test_resend_limit_preserves_recursion_options(navigation):
    screen, state, _, _, switch = navigation(arrive_after=None)
    screen.change_to = Mock()
    on_timeout = Mock()
    switch(max_recursion=1, autotry=False, on_timeout=on_timeout)
    assert state.clicks == [0, 2.5]
    screen.change_to.assert_called_once_with("guide2", max_recursion=0, autotry=False, on_timeout=on_timeout)
    on_timeout.assert_not_called()


def test_resend_limit_preserves_final_timeout_callback(navigation):
    screen, state, _, _, switch = navigation(arrive_after=None)
    on_timeout = Mock(return_value=True)
    switch(on_timeout=on_timeout)
    assert state.clicks == [0, 2.5]
    on_timeout.assert_called_once()
    assert screen.current_screen == "guide2"


def test_desktop_navigation_does_not_resend_on_origin(navigation):
    _, state, _, _, switch = navigation(touch=False, receipt=False, arrive_after=None)
    with pytest.raises(RuntimeError, match="无法切换到指定游戏界面"):
        switch()
    assert state.clicks == [0]
    assert all(fresh for _, fresh, _ in state.probes)


@pytest.mark.parametrize("operations,expected", [
    (["True", "True"], True), (["True", "False", "True"], False),
    (["time.sleep(0.1)", "True"], None), (["False", "time.sleep(0.1)"], False),
    (["1 / 0"], False),
])
def test_navigation_executor_reports_each_receipt_and_aggregate(navigation, operations, expected):
    screen, _, auto, _, _ = navigation()
    auto.last_click_status = "dispatch_failed"
    assert screen.perform_operations(operations) is expected
    messages = [entry.args[0] for entry in screen.logger.debug.call_args_list]
    assert len(messages) == len(operations)
    for index, message in enumerate(messages, 1):
        assert f"导航操作 {index}" in message
        assert "result=" in message and "last_click_status=dispatch_failed" in message


@pytest.mark.parametrize("click_ok,title_found,tab_ok,expected", [
    (False, True, True, False), (True, False, True, False),
    (True, True, False, False), (True, True, True, True),
])
def test_main_guide_action_short_circuits_and_waits_for_title_stability(navigation, click_ok, title_found, tab_ok, expected):
    screen, _, auto, clock, _ = navigation()
    root = Path(__file__).resolve().parents[2]
    definitions = json.loads((root / "assets/touch_720/screens.json").read_text(encoding="utf-8"))
    main = next(definition for definition in definitions if definition["id"] == "main")
    action = next(action for action in main["actions"] if action["target_screen"] == "guide2")
    events = []

    def click(target, find_type, *args, **kwargs):
        if find_type == "crop":
            assert target == (1521 / 1920, 59 / 1080, 0, 0)
            events.append("open")
            return click_ok
        assert target.endswith("/enter_guide2.png") and args == (0.88,)
        events.append("tab")
        return tab_ok

    def title(*args, **kwargs):
        assert args == ("星际和平指南", "text") and kwargs["max_retries"] == 6
        events.append("title")
        return title_found

    auto.click_element.side_effect = click
    auto.find_element = Mock(side_effect=title)
    clock.on_sleep = lambda seconds: events.append(("wait", seconds))
    assert screen.perform_operations(action["actions_list"]) is expected
    expected_events = ["open"]
    if click_ok:
        expected_events.append("title")
        if title_found:
            expected_events.extend([("wait", 0.3), "tab"])
    assert events == expected_events
