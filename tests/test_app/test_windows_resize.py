"""拖动窗口边缘和角时固定对侧，结束和取消时清理原生预览。"""
import ctypes
import sys
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

if sys.platform != 'win32':
    pytest.skip("Win32 resize messages", allow_module_level=True)

from ctypes.wintypes import MSG

import numpy as np
import win32con as wc
from PySide6.QtCore import QAbstractAnimation, QRect
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QWidget

from app.components import windows_resize as resize
from app.components import windows_resize_backdrop as backdrop
from app.components import windows_resize_frame as frame
from app.components.window_sidebar import COMPACT_WIDTH, EXPANDED_WIDTH
from tests.test_app.test_language_switch import window


def send(window, message, key=0, *, x=0, y=0):
    msg = MSG(hWnd=42, message=message, wParam=key)
    msg.pt.x, msg.pt.y = x, y
    return resize.handle_resize_message(window, ctypes.addressof(msg))


@pytest.fixture
def session(qtbot, monkeypatch):
    window = QWidget()
    qtbot.addWidget(window)
    window.setMinimumWidth(550)
    window.setMaximumWidth(700)
    window.setMinimumHeight(420)
    window.setMaximumHeight(560)
    window.setGeometry(QRect(120, 70, 600, 480))
    monkeypatch.setattr(window, 'devicePixelRatioF', lambda: 1.5)
    state = SimpleNamespace(x=-100, y=-80, capture=0, pressed_button=wc.VK_LBUTTON)
    mouse = Mock(spec=resize.win32api)
    mouse.GetCursorPos.side_effect = lambda: (state.x, state.y)
    mouse.GetAsyncKeyState.side_effect = lambda key: -1 if key == state.pressed_button else 0
    mouse.GetSystemMetrics.return_value = 0
    monkeypatch.setattr(resize, 'win32api', mouse)
    monkeypatch.setattr(resize.gui, 'SetCapture', lambda hwnd: setattr(state, 'capture', hwnd))
    monkeypatch.setattr(resize.gui, 'GetCapture', lambda: state.capture)

    def release():
        state.capture = 0
        send(window, wc.WM_CAPTURECHANGED)

    monkeypatch.setattr(resize.gui, 'ReleaseCapture', release)
    preview = Mock()
    monkeypatch.setattr(frame, 'ResizeFrame', Mock(return_value=preview))
    return window, state, preview


@pytest.mark.parametrize('edge', [wc.HTLEFT, wc.HTTOP])
def test_swapped_primary_button_keeps_dragging_until_physical_right_release(session, edge):
    window, state, preview = session
    resize.win32api.GetSystemMetrics.return_value = 1
    state.pressed_button = wc.VK_RBUTTON
    assert send(window, wc.WM_NCLBUTTONDOWN, edge)
    state.x -= 30
    state.y -= 30
    assert send(window, wc.WM_MOUSEMOVE)
    assert state.capture == 42
    preview.draw.assert_called_once()

    # 即使物理左键仍按着，轮询也应在主键松开后结束拖动。
    state.pressed_button = wc.VK_LBUTTON
    window._edge_drag.timer.timeout.emit()
    assert state.capture == 0 and window._edge_drag is None
    preview.close.assert_called_once()
    resize.win32api.GetSystemMetrics.assert_called_once_with(wc.SM_SWAPBUTTON)


def test_left_drag_tracks_latest_pointer_and_clamps_width(session):
    window, state, preview = session
    origin = window.geometry()
    for edge in (wc.HTRIGHT, wc.HTBOTTOM, wc.HTBOTTOMRIGHT):
        assert not send(window, wc.WM_NCLBUTTONDOWN, edge)
    assert send(window, wc.WM_NCLBUTTONDOWN, wc.HTLEFT)
    state.x -= 300
    assert send(window, wc.WM_MOUSEMOVE)
    assert window.width() == 700
    assert window.geometry().right() == origin.right()
    assert send(window, wc.WM_MOUSEMOVE)
    preview.draw.assert_called_once()
    # 最后一次鼠标移动尚未绘制就松手，仍应采用松手时的位置。
    assert send(window, wc.WM_LBUTTONUP, x=30)
    assert window.width() == 550
    assert window.geometry().right() == origin.right()
    assert state.capture == 0
    assert window._edge_drag is None
    preview.close.assert_called_once()


@pytest.fixture
def native_resize_event(window, monkeypatch, request):
    mouse = Mock(spec=resize.win32api)
    mouse.GetSystemMetrics.return_value = 0
    mouse.GetAsyncKeyState.side_effect = lambda key: -1 if key == wc.VK_LBUTTON else 0
    monkeypatch.setattr(resize, 'win32api', mouse)
    hwnd = int(window.winId())
    monkeypatch.setattr(resize.gui, 'SetCapture', lambda _: None)
    monkeypatch.setattr(resize.gui, 'GetCapture', lambda: hwnd)
    monkeypatch.setattr(resize.gui, 'ReleaseCapture', lambda: None)
    if not request.config.getoption('--show-ui'):
        monkeypatch.setattr(frame, 'ResizeFrame', Mock())
    scale = window.devicePixelRatioF()

    def event(message, key=0, x=0, y=0):
        point = round(x * scale), round(y * scale)
        mouse.GetCursorPos.return_value = point
        msg = MSG(hWnd=hwnd, message=message, wParam=key)
        msg.pt.x, msg.pt.y = point
        assert window.nativeEvent(b'windows_generic_MSG', ctypes.addressof(msg)) == (True, 0)

    yield event
    if getattr(window, '_edge_drag', None) is not None:
        event(wc.WM_KEYDOWN, wc.VK_ESCAPE)


def test_main_window_settles_sidebar_only_for_left_edge_and_restores_it_on_escape(
        window, native_resize_event, monkeypatch):
    monkeypatch.setattr('app.overview.style.animations_enabled', lambda: False)
    event = native_resize_event
    sidebar = window.sidebar
    rail = window.navigationInterface
    page = window.stackedWidget
    origin = window.geometry()
    page_width = page.width()

    # 先拉宽主页再拖回原处，窗口边界相同，侧栏却已变窄。Esc 应一并还原两者。
    event(wc.WM_NCLBUTTONDOWN, wc.HTLEFT)
    event(wc.WM_MOUSEMOVE, x=-160)
    event(wc.WM_MOUSEMOVE)
    assert rail.width() == EXPANDED_WIDTH - 160
    event(wc.WM_KEYDOWN, wc.VK_ESCAPE)
    assert (window.geometry(), rail.width(), page.width()) == (origin, EXPANDED_WIDTH, page_width)

    # 从半途松手，侧栏自动吸附到收起档位，主页和窗口右边缘保持原位。
    event(wc.WM_NCLBUTTONDOWN, wc.HTLEFT)
    event(wc.WM_MOUSEMOVE, x=140)
    assert rail.width() == EXPANDED_WIDTH - 140 and page.width() == page_width
    event(wc.WM_LBUTTONUP, x=140)
    assert rail.width() == sidebar.targetWidth == COMPACT_WIDTH
    assert page.width() == page_width and window.geometry().right() == origin.right()
    assert window.minimumWidth() == sidebar.minimumPageWidth + COMPACT_WIDTH

    # 左上角属于双轴缩放，不能意外重新展开图标栏。
    event(wc.WM_NCLBUTTONDOWN, wc.HTTOPLEFT)
    event(wc.WM_LBUTTONUP, x=-48, y=-30)
    assert rail.width() == COMPACT_WIDTH and page.width() == page_width + 48


@pytest.mark.parametrize('edge, adjustment', [
    (wc.HTTOP, (0, -20, 0, 0)),
    (wc.HTTOPLEFT, (-16, -20, 0, 0)),
    (wc.HTBOTTOMLEFT, (-16, 0, 0, 20)),
    (wc.HTTOPRIGHT, (0, -20, 16, 0)),
])
def test_resize_mid_slide_uses_settled_window_geometry(window, native_resize_event, monkeypatch, edge, adjustment):
    monkeypatch.setattr('app.overview.style.animations_enabled', lambda: True)
    sidebar = window.sidebar
    left, top, right, bottom = adjustment
    for target in (COMPACT_WIDTH, EXPANDED_WIDTH):
        settled = window.geometry().adjusted(sidebar.navigation.width() - target, 0, 0, 0)
        page_width = window.stackedWidget.width()
        sidebar.button.click()
        sidebar.animation.setCurrentTime(sidebar.animation.duration() // 2)
        assert COMPACT_WIDTH < sidebar.navigation.width() < EXPANDED_WIDTH

        native_resize_event(wc.WM_NCLBUTTONDOWN, edge)
        native_resize_event(wc.WM_MOUSEMOVE, x=left + right, y=top + bottom)
        assert window.geometry() == settled.adjusted(*adjustment)
        assert window.stackedWidget.width() == page_width + right - left
        assert sidebar.navigation.width() == target
        assert sidebar.animation.state() == QAbstractAnimation.State.Stopped
        native_resize_event(wc.WM_KEYDOWN, wc.VK_ESCAPE)
        assert window.geometry() == settled


def test_system_left_drag_settles_sidebar_when_preview_cannot_start(session):
    window, _, _ = session
    window.sidebar = Mock()
    frame.ResizeFrame.side_effect = MemoryError()
    assert not send(window, wc.WM_NCLBUTTONDOWN, wc.HTLEFT)
    window.sidebar.beginLeftResize.assert_called_once_with()
    window.sidebar.endLeftResize.assert_not_called()
    assert not send(window, wc.WM_EXITSIZEMOVE)
    window.sidebar.endLeftResize.assert_called_once_with()


def test_top_drag_anchors_bottom_and_uses_release_height(session):
    window, state, preview = session
    origin = window.geometry()
    assert send(window, wc.WM_NCLBUTTONDOWN, wc.HTTOP)
    state.x += 75  # 斜向移动鼠标也只改变高度。
    state.y -= 45
    send(window, wc.WM_MOUSEMOVE)
    assert window.geometry() == origin.adjusted(0, -30, 0, 0)
    state.y -= 300
    send(window, wc.WM_MOUSEMOVE)
    assert window.height() == window.maximumHeight()
    assert window.geometry().bottomLeft() == origin.bottomLeft()
    send(window, wc.WM_MOUSEMOVE)
    assert preview.draw.call_count == 2
    assert send(window, wc.WM_LBUTTONUP, x=state.x, y=90)
    assert window.geometry() == origin.adjusted(0, origin.height() - window.minimumHeight(), 0, 0)
    assert window._edge_drag is None and state.capture == 0
    preview.close.assert_called_once()


@pytest.mark.parametrize('edge, moved, released', [
    (wc.HTTOPLEFT, (-100, -30, 0, 0), (50, 60, 0, 0)),
    (wc.HTBOTTOMLEFT, (-100, 0, 0, 30), (50, 0, 0, -60)),
    (wc.HTTOPRIGHT, (0, -30, 100, 0), (0, 60, -50, 0)),
])
def test_corner_drag_clamps_each_axis_and_keeps_opposite_corner(session, edge, moved, released):
    window, state, preview = session
    origin = window.geometry()
    assert send(window, wc.WM_NCLBUTTONDOWN, edge)
    right = edge == wc.HTTOPRIGHT
    bottom = edge == wc.HTBOTTOMLEFT
    start_x, start_y = state.x, state.y
    state.x += 300 if right else -300
    state.y += 45 if bottom else -45
    assert send(window, wc.WM_MOUSEMOVE)
    assert window.geometry() == origin.adjusted(*moved)
    preview.draw.assert_called_once()
    release_x = start_x - 300 if right else start_x + 300
    release_y = start_y - 180 if bottom else start_y + 180
    assert send(window, wc.WM_LBUTTONUP, x=release_x, y=release_y)
    assert window.geometry() == origin.adjusted(*released)
    assert window._edge_drag is None and state.capture == 0
    preview.close.assert_called_once()


@pytest.mark.parametrize('edge', [wc.HTLEFT, wc.HTTOP, wc.HTTOPLEFT, wc.HTBOTTOMLEFT, wc.HTTOPRIGHT])
@pytest.mark.parametrize('message', [wc.WM_KEYDOWN, wc.WM_CAPTURECHANGED, wc.WM_CANCELMODE])
def test_cancel_restores_geometry_and_preserves_new_mouse_owner(session, message, edge):
    window, state, preview = session
    origin = window.geometry()
    send(window, wc.WM_NCLBUTTONDOWN, edge)
    state.x -= 45
    state.y -= 45
    send(window, wc.WM_MOUSEMOVE)
    assert window.geometry() != origin
    if message == wc.WM_CAPTURECHANGED:
        state.capture = 99
    send(window, message, wc.VK_ESCAPE)
    assert window.geometry() == origin
    assert state.capture == (99 if message == wc.WM_CAPTURECHANGED else 0)
    preview.close.assert_called_once()


@pytest.mark.parametrize('edge', [wc.HTLEFT, wc.HTTOP])
def test_preview_failure_falls_back_to_resizing(session, edge):
    window, state, preview = session
    preview.draw.side_effect = MemoryError()
    send(window, wc.WM_NCLBUTTONDOWN, edge)
    state.x -= 30
    state.y -= 30
    send(window, wc.WM_MOUSEMOVE)
    state.x -= 30
    state.y -= 30
    send(window, wc.WM_MOUSEMOVE)
    assert window.size().toTuple() == ((640, 480) if edge == wc.HTLEFT else (600, 520))
    send(window, wc.WM_LBUTTONUP, x=state.x, y=state.y)
    preview.close.assert_called_once()
    assert state.capture == 0


@pytest.mark.parametrize(('message', 'key'), [(resize.WM_DPICHANGED, 0), (wc.WM_SIZE, wc.SIZE_MINIMIZED)])
def test_top_drag_releases_preview_before_system_state_changes(session, message, key):
    window, state, preview = session
    assert send(window, wc.WM_NCLBUTTONDOWN, wc.HTTOP)
    state.y -= 30
    send(window, wc.WM_MOUSEMOVE)
    assert not send(window, message, key)
    assert state.capture == 0 and window._edge_drag is None
    preview.flush_window.assert_not_called()
    preview.close.assert_called_once()


def test_backdrop_ignores_opaque_controls_and_other_windows(monkeypatch):
    # 半透明白色控件叠在 RGB(60,100,140) 上，另两块分别是蓝色按钮和遮挡窗口。
    foreground = QImage(80, 80, QImage.Format.Format_ARGB32_Premultiplied)
    foreground.fill(QColor(255, 255, 255, 51))
    desktop = np.empty((80, 80, 4), np.uint8)
    desktop[:] = (163, 131, 99, 255)
    desktop[:40, :40] = desktop[40:, 40:] = (255, 0, 0, 255)
    with QPainter(foreground) as painter:
        painter.fillRect(0, 0, 40, 40, QColor('blue'))

    class Capture:
        monitors = [dict(left=-100, top=0, width=80, height=80)]

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def grab(self, rect):
            assert rect == (-100, 0, -20, 80)
            return desktop

    monkeypatch.setattr(backdrop.mss, 'MSS', Capture)
    monkeypatch.setattr(backdrop.gui, 'ClientToScreen', lambda *_: (-100, 0))
    monkeypatch.setattr(backdrop.gui, 'WindowFromPoint', lambda pt: 99 if pt[0] >= -60 and pt[1] >= 40 else 42)
    monkeypatch.setattr(backdrop.gui, 'GetAncestor', lambda hwnd, _: hwnd)
    window = Mock(_darkBackgroundColor=QColor('black'), _lightBackgroundColor=QColor('white'))
    texture = backdrop.capture_backdrop(window, 42, foreground)
    for x, y in ((20, 20), (60, 20), (20, 60), (60, 60)):
        assert texture.pixelColor(x, y).getRgb() == (60, 100, 140, 255)


@pytest.mark.parametrize('left, top', [(True, True), (True, False), (False, True)])
@pytest.mark.parametrize('width, height', [(6, 5), (2, 2), (2, 5), (6, 2)])
def test_backdrop_stays_in_place_and_extends_nearest_pixels(left, top, width, height):
    texture = QImage(4, 3, QImage.Format.Format_RGB32)
    for y in range(texture.height()):
        for x in range(texture.width()):
            texture.setPixelColor(x, y, QColor(40 * x, 60 * y, 120))
    offset_x = width - texture.width() if left else 0
    offset_y = height - texture.height() if top else 0
    output = QImage(width, height, texture.format())
    output.fill(QColor('magenta'))
    with QPainter(output) as painter:
        backdrop.paint_backdrop(painter, texture, width, height, offset_x, offset_y)
    for y in range(height):
        for x in range(width):
            source_x = max(0, min(texture.width() - 1, x - offset_x))
            source_y = max(0, min(texture.height() - 1, y - offset_y))
            assert output.pixelColor(x, y) == texture.pixelColor(source_x, source_y)


@pytest.mark.parametrize('hit, from_left, from_top', [
    (wc.HTTOPLEFT, True, True), (wc.HTBOTTOMLEFT, True, False), (wc.HTTOPRIGHT, False, True),
])
def test_preview_preserves_native_decoration_and_fixed_corner(qtbot, monkeypatch, hit, from_left, from_top):
    window = QWidget()
    qtbot.addWidget(window)
    image = QImage(130, 100, QImage.Format.Format_RGB32)
    image.fill(QColor('red'))
    monkeypatch.setattr(frame, '_painted_frame', lambda _: nullcontext(image))
    monkeypatch.setattr(frame, 'capture_backdrop', lambda *_: image)
    monkeypatch.setattr(window, 'devicePixelRatioF', lambda: 1.5)
    monkeypatch.setattr(frame.gui, 'ClientToScreen', lambda _, pt: (200 + pt[0], 40 + pt[1]))
    monkeypatch.setattr(frame.gui, 'GetClientRect', lambda _: (0, 0, 108, 82))
    publish = Mock()
    monkeypatch.setattr(frame.gui, 'UpdateLayeredWindow', publish)
    monkeypatch.setattr(frame.gui, 'ShowWindow', lambda *_: None)
    preview = frame.ResizeFrame(window, resize.RESIZE_EDGES[hit])
    try:
        left = 308 - 130 if from_left else 200
        top = 122 - 100 if from_top else 40
        publish.assert_called_once_with(preview.layer, 0, (left + 2, top + 2), (126, 96),
                                        preview.surface.dc, (2, 2), 0, (0, 0, 255, wc.AC_SRC_ALPHA), wc.ULW_ALPHA)
        pixels = preview.surface.image
        for x in (3, 126):
            for y in (3, 96):
                assert pixels.pixelColor(x, y).alpha() == 0
            assert pixels.pixelColor(x, 30) == QColor('red')
    finally:
        preview.close()
