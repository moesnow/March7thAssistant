"""探索时光标被锁定，前台拖动改为转动镜头。全部使用替身，不向真实桌面发送输入。"""
import ctypes
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from module.automation.input_base import limit_input_deadline
from utils.pause import PauseController, RunStopRequested

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="本地输入后端仅在 Windows 使用")


@pytest.fixture
def camera(monkeypatch):
    from module.automation import local_input as module

    clock = SimpleNamespace(now=0.0)
    clock.monotonic = lambda: clock.now
    clock.sleep = lambda seconds: setattr(clock, "now", clock.now + seconds)
    control = PauseController()
    control._enabled = True
    pointer = Mock()
    moves = []
    user32 = SimpleNamespace(mouse_event=lambda flags, dx, dy, *_: moves.append((flags, dx, dy)))
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user32))
    monkeypatch.setattr(module, "time", clock)
    monkeypatch.setattr(module, "pause_ctl", control)
    monkeypatch.setattr(module, "pyautogui", pointer)
    monkeypatch.setattr(module, "_cursor_pinned", lambda: True)
    return SimpleNamespace(module=module, input=module.LocalInput(Mock()), clock=clock, control=control,
                           pointer=pointer, moves=moves, user32=user32)


def test_pinned_cursor_turns_the_camera_without_pressing(camera):
    assert camera.input.mouse_drag(100, 100, 93, 111, duration=0.1, end_pause=0.2, repeats=2) is True

    assert {flags for flags, _, _ in camera.moves} == {0x0001}
    assert (sum(dx for _, dx, _ in camera.moves), sum(dy for _, _, dy in camera.moves)) == (-14, 22)
    assert camera.clock.now == pytest.approx(0.2)
    assert camera.pointer.mock_calls == []


def test_unpinned_cursor_keeps_the_left_button_drag(camera, monkeypatch):
    monkeypatch.setattr(camera.module, "_cursor_pinned", lambda: False)

    assert camera.input.mouse_drag(100, 100, 200, 200, duration=0.1) is True

    camera.pointer.mouseDown.assert_called_once_with()
    camera.pointer.mouseUp.assert_called_once_with()
    assert camera.moves == []


def test_stop_ends_the_turn_before_the_next_movement(camera):
    send = camera.user32.mouse_event

    def stop_after_first(*args):
        send(*args)
        camera.control.request_stop()

    camera.user32.mouse_event = stop_after_first
    with pytest.raises(RunStopRequested):
        camera.input.mouse_drag(100, 100, 200, 200, duration=0.1)
    assert len(camera.moves) == 1


def test_expired_deadline_sends_no_movement(camera):
    camera.clock.now = 2.0
    with limit_input_deadline(1.0):
        assert camera.input.mouse_drag(100, 100, 200, 200, duration=0.1) is False
    assert camera.moves == []


@pytest.mark.parametrize(("clip", "cursor", "pinned"), [
    ((960, 540, 960, 540), (959, 539), True),     # 探索：锁在窗口中心的一个点
    ((-960, 540, -959, 541), (-960, 540), True),  # 左侧副屏
    ((0, 0, 1920, 1080), (960, 540), False),      # 菜单：只限制在窗口范围内
    ((0, 0, 0, 0), (960, 540), False),            # 光标不在限制点上，不当作锁定
    (None, (960, 540), False),                    # 读取失败时按普通拖动处理
])
def test_only_a_point_clip_at_the_cursor_counts_as_pinned(monkeypatch, clip, cursor, pinned):
    from module.automation import local_input

    def get_clip(pointer):
        if clip is None:
            return 0
        rect = pointer._obj
        rect.left, rect.top, rect.right, rect.bottom = clip
        return 1

    def get_cursor(pointer):
        pointer._obj.x, pointer._obj.y = cursor
        return 1

    user32 = SimpleNamespace(GetClipCursor=get_clip, GetCursorPos=get_cursor)
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user32))
    assert local_input._cursor_pinned() is pinned
