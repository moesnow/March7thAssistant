"""左边缘拖动只更新变化的宽度，取消、丢失捕获和正常松手都必须清理原生预览。"""
import ctypes
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

if sys.platform != 'win32':
    pytest.skip("Win32 resize messages", allow_module_level=True)

from ctypes.wintypes import MSG

import numpy as np
import win32con as wc
from PySide6.QtCore import QRect
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QWidget

from app.components import windows_resize as resize
from app.components import windows_resize_backdrop as backdrop
from app.components import windows_resize_frame as frame


def send(window, message, key=0, *, x=0):
    msg = MSG(hWnd=42, message=message, wParam=key)
    msg.pt.x = x
    return resize.handle_resize_message(window, ctypes.addressof(msg))


@pytest.fixture
def session(qtbot, monkeypatch):
    window = QWidget()
    qtbot.addWidget(window)
    window.setMinimumWidth(550)
    window.setMaximumWidth(700)
    window.setGeometry(QRect(120, 70, 600, 480))
    monkeypatch.setattr(window, 'devicePixelRatioF', lambda: 1.5)
    state = SimpleNamespace(x=-100, capture=0)
    monkeypatch.setattr(resize.win32api, 'GetCursorPos', lambda: (state.x, 0))
    monkeypatch.setattr(resize.win32api, 'GetAsyncKeyState', lambda key: -1 if key == wc.VK_LBUTTON else 0)
    monkeypatch.setattr(resize.gui, 'SetCapture', lambda hwnd: setattr(state, 'capture', hwnd))
    monkeypatch.setattr(resize.gui, 'GetCapture', lambda: state.capture)

    def release():
        state.capture = 0
        send(window, wc.WM_CAPTURECHANGED)

    monkeypatch.setattr(resize.gui, 'ReleaseCapture', release)
    preview = Mock()
    monkeypatch.setattr(frame, 'ResizeFrame', Mock(return_value=preview))
    return window, state, preview


def test_left_drag_tracks_latest_pointer_and_clamps_width(session):
    window, state, preview = session
    origin = window.geometry()
    for edge in (wc.HTRIGHT, wc.HTTOPLEFT, wc.HTBOTTOMLEFT):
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
    assert window._left_edge_drag is None
    preview.close.assert_called_once()


@pytest.mark.parametrize('message', [wc.WM_KEYDOWN, wc.WM_CAPTURECHANGED, wc.WM_CANCELMODE])
def test_cancel_restores_geometry_and_preserves_new_mouse_owner(session, message):
    window, state, preview = session
    origin = window.geometry()
    send(window, wc.WM_NCLBUTTONDOWN, wc.HTLEFT)
    state.x -= 45
    send(window, wc.WM_MOUSEMOVE)
    assert window.width() == origin.width() + 30
    if message == wc.WM_CAPTURECHANGED:
        state.capture = 99
    send(window, message, wc.VK_ESCAPE)
    assert window.geometry() == origin
    assert state.capture == (99 if message == wc.WM_CAPTURECHANGED else 0)
    preview.close.assert_called_once()


def test_preview_failure_falls_back_to_resizing(session):
    window, state, preview = session
    preview.draw.side_effect = MemoryError()
    send(window, wc.WM_NCLBUTTONDOWN, wc.HTLEFT)
    state.x -= 30
    send(window, wc.WM_MOUSEMOVE)
    state.x -= 30
    send(window, wc.WM_MOUSEMOVE)
    assert window.width() == 640
    send(window, wc.WM_LBUTTONUP, x=state.x)
    preview.close.assert_called_once()
    assert state.capture == 0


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
