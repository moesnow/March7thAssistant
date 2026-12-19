"""验证 macOS 原生左上角红绿灯窗口按钮定位与标题栏区域护栏。"""

import sys

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QSize, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QWidget

from tests.test_app.test_language_switch import window


def test_system_titlebar_rect_anchors_top_left_on_darwin(monkeypatch):
    from app import main_window

    class DummyWindow:
        def __init__(self, fullscreen=False):
            self._fullscreen = fullscreen

        def isFullScreen(self):
            return self._fullscreen

    monkeypatch.setattr(main_window.sys, "platform", "darwin")
    normal = main_window.MainWindow.systemTitleBarRect(DummyWindow(False), QSize(1200, 48))
    fullscreen = main_window.MainWindow.systemTitleBarRect(DummyWindow(True), QSize(1200, 48))

    assert normal == QRect(6, 2, 75, 48)
    assert fullscreen == QRect(6, 0, 75, 48)


def test_mac_fluent_titlebar_blocks_drag_and_double_click_in_traffic_lights(qtbot, monkeypatch):
    from app.main_window import _MacFluentTitleBar

    class HostWindow(QWidget):
        def isSystemButtonVisible(self):
            return True

        def systemTitleBarRect(self, size):
            return QRect(6, 2, 75, size.height())

    host = HostWindow()
    qtbot.addWidget(host)
    host.resize(800, 200)
    bar = _MacFluentTitleBar(host)
    bar.resize(800, 48)
    bar.minBtn.hide()
    bar.maxBtn.hide()
    bar.closeBtn.hide()

    inside = QPoint(35, 20)
    outside = QPoint(240, 20)
    assert bar._isDragRegion(inside) is False
    assert bar._isDragRegion(outside) is True

    toggled = []
    monkeypatch.setattr(bar, "_TitleBarBase__toggleMaxState", lambda: toggled.append(True), raising=False)
    dbl_inside = QMouseEvent(
        QEvent.Type.MouseButtonDblClick,
        QPointF(inside),
        QPointF(inside),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    bar.mouseDoubleClickEvent(dbl_inside)
    assert not toggled


@pytest.mark.full_window
@pytest.mark.macos
@pytest.mark.skipif(sys.platform != "darwin", reason="仅 macOS 有原生左上角红绿灯按钮")
def test_macos_window_uses_top_left_native_traffic_lights(window):
    pytest.importorskip("AppKit")
    import Cocoa
    import objc

    assert window.isSystemButtonVisible()
    assert window.titleBar.minBtn.isHidden()
    assert window.titleBar.maxBtn.isHidden()
    assert window.titleBar.closeBtn.isHidden()

    native = window.systemTitleBarRect(window.titleBar.size())
    assert native.left() < 20
    assert native.right() < 100
    assert window.titleBar.hBoxLayout.contentsMargins().left() > native.right()
    assert window.titleBar.iconLabel.x() > native.right()

    hit_target = window.titleBar.findChild(QWidget, "logoClickTarget")
    assert hit_target is not None
    assert not hit_target.geometry().intersects(native)

    view = objc.objc_object(c_void_p=int(window.winId()))
    ns_window = view.window()
    close_btn = ns_window.standardWindowButton_(Cocoa.NSWindowCloseButton)
    mini_btn = ns_window.standardWindowButton_(Cocoa.NSWindowMiniaturizeButton)
    zoom_btn = ns_window.standardWindowButton_(Cocoa.NSWindowZoomButton)
    for btn in (close_btn, mini_btn, zoom_btn):
        assert not btn.isHidden()
    assert 0 <= close_btn.frame().origin.x < mini_btn.frame().origin.x < zoom_btn.frame().origin.x < 100
