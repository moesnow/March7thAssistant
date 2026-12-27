import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QEventPoint, QInputDevice, QPointingDevice, QTouchEvent, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QScroller, QScrollerProperties, QStyle, QWidget

from app.common.scroll_area import PageScrollArea


@pytest.fixture
def scroll_area(qtbot, monkeypatch):
    area = PageScrollArea()
    qtbot.addWidget(area)
    content = QWidget()
    content.setMinimumHeight(2000)
    area.setWidget(content)
    area.setWidgetResizable(True)
    area.resize(480, 400)
    area.show()
    original_hint = area.style().styleHint
    monkeypatch.setattr(area.style(), "styleHint", lambda hint, *args: (
        1 if hint == QStyle.StyleHint.SH_Widget_Animate else original_hint(hint, *args)
    ))
    original_lines = QApplication.wheelScrollLines()
    QApplication.setWheelScrollLines(3)
    try:
        yield area
    finally:
        QApplication.setWheelScrollLines(original_lines)


def send_wheel(area, angle, pixel=0):
    event = QWheelEvent(QPointF(80, 80), QPointF(80, 80), QPoint(0, pixel), QPoint(0, angle),
                        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                        Qt.ScrollPhase.ScrollUpdate if pixel else Qt.ScrollPhase.NoScrollPhase, False)
    QApplication.sendEvent(area.viewport(), event)


def test_wheel_starts_immediately_and_merges_consecutive_steps(scroll_area, qtbot):
    bar = scroll_area.verticalScrollBar()
    step = QApplication.wheelScrollLines() * bar.singleStep()
    send_wheel(scroll_area, -120)
    first = bar.value()
    assert 0 < first < step

    send_wheel(scroll_area, -120)
    assert first < bar.value() < 2 * step
    qtbot.waitUntil(lambda: bar.value() == 2 * step)


def test_reversing_and_external_scroll_cancel_pending_movement(scroll_area, qtbot):
    bar = scroll_area.verticalScrollBar()
    bar.setValue(200)
    send_wheel(scroll_area, -120)
    before_reverse = bar.value()
    send_wheel(scroll_area, 120)
    assert bar.value() < before_reverse
    qtbot.waitUntil(lambda: bar.value() == before_reverse - QApplication.wheelScrollLines() * bar.singleStep())

    send_wheel(scroll_area, -120)
    bar.setValue(600)
    qtbot.wait(120)
    assert bar.value() == 600


def test_fine_wheel_input_keeps_native_response(scroll_area, qtbot):
    bar = scroll_area.verticalScrollBar()
    send_wheel(scroll_area, -30, pixel=-14)
    immediate = bar.value()
    assert immediate > 0
    qtbot.wait(120)
    assert bar.value() == immediate


def test_page_scroll_area_grabs_touch_scroll_gesture(scroll_area):
    viewport = scroll_area.viewport()
    assert QScroller.grabbedGesture(viewport) != Qt.GestureType(0)
    properties = QScroller.scroller(viewport).scrollerProperties()
    assert properties.scrollMetric(
        QScrollerProperties.ScrollMetric.OvershootDragDistanceFactor) == pytest.approx(0.05)
    assert properties.scrollMetric(
        QScrollerProperties.ScrollMetric.OvershootScrollDistanceFactor) == pytest.approx(0.05)
    assert properties.scrollMetric(QScrollerProperties.ScrollMetric.DecelerationFactor) == pytest.approx(0.5)
    assert properties.scrollMetric(QScrollerProperties.ScrollMetric.MousePressEventDelay) == pytest.approx(0.0)


_TOUCH_DEVICE = None


def touch_device():
    """明确的触屏设备：host 的 primaryPointingDevice 是通用 pointer，Qt 对触控板/触屏判定不同。"""
    global _TOUCH_DEVICE
    if _TOUCH_DEVICE is None:
        _TOUCH_DEVICE = QPointingDevice(
            "legion-test-touchscreen", 1, QInputDevice.DeviceType.TouchScreen,
            QPointingDevice.PointerType.Finger, QInputDevice.Capability.Position, 1, 0)
    return _TOUCH_DEVICE


def send_touch(area, kind, state, x, y, timestamp):
    """向滚动区视口发送一个单点触摸事件（PySide6 的 QEventPoint 关键字构造不可用，只能 4 个位置参数）。"""
    viewport = area.viewport()
    point = QEventPoint(1, state, QPointF(viewport.mapTo(viewport.window(), QPoint(x, y))),
                        QPointF(viewport.mapToGlobal(QPoint(x, y))))
    point.position = QPointF(x, y)
    point.pressPosition = QPointF(80, 320)
    point.lastPosition = QPointF(x, y)
    point.grabPosition = QPointF(x, y)
    event = QTouchEvent(kind, touch_device(), Qt.KeyboardModifier.NoModifier, [point])
    event.setTimestamp(timestamp)
    QApplication.sendEvent(viewport, event)


def test_touch_drag_scrolls_page(scroll_area, qtbot):
    viewport = scroll_area.viewport()
    bar = scroll_area.verticalScrollBar()
    scroller = QScroller.scroller(viewport)
    qtbot.waitExposed(scroll_area)
    assert viewport.width() > 0 and viewport.height() > 0
    assert bar.maximum() > 0
    send_touch(scroll_area, QEvent.Type.TouchBegin, QEventPoint.State.Pressed, 80, 320, 1000)
    QApplication.processEvents()
    for step in range(1, 9):
        send_touch(scroll_area, QEvent.Type.TouchUpdate, QEventPoint.State.Updated,
                   80, 320 - 20 * step, 1000 + step * 15)
        qtbot.wait(15)
    qtbot.waitUntil(lambda: scroller.state() in (QScroller.State.Dragging, QScroller.State.Scrolling),
                    timeout=2000)
    # 保持按下，等 QScroller 真的把位移提交出来再释放（Linux offscreen 下同步发完就释放会来不及）。
    qtbot.waitUntil(lambda: bar.value() > 0, timeout=3000)
    send_touch(scroll_area, QEvent.Type.TouchEnd, QEventPoint.State.Released, 80, 160, 1200)
    QApplication.processEvents()


def test_left_button_drag_does_not_scroll_page(scroll_area, qtbot):
    """全局左键手势会抢走总览页小三月等已有左键拖拽，故只保留触摸手势。"""
    bar = scroll_area.verticalScrollBar()
    viewport = scroll_area.viewport()
    QTest.mousePress(viewport, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(80, 320))
    for step in range(1, 9):
        QTest.mouseMove(viewport, QPoint(80, 320 - 20 * step))
        qtbot.wait(15)
    QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(80, 160))
    qtbot.wait(80)
    assert bar.value() == 0
