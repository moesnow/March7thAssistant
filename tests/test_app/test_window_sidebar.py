import sys

import pytest
from PySide6.QtCore import QAbstractAnimation, QEvent, QPoint, QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QMouseEvent, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QWidget
from qfluentwidgets import NavigationSeparator

from app.components.window_sidebar import COMPACT_WIDTH, EXPANDED_WIDTH
from module.config import cfg
from tests.test_app.test_language_switch import window


@pytest.mark.parametrize('window', [{'ui_theme': 'light', 'evernight_unlocked': True}], indirect=True)
def test_evernight_navigation_rows_survive_clicks_and_sidebar_toggle(window, qtbot):
    nav = window.navigationInterface
    assert window.set_ui_theme('evernight')
    assert window._evernight_active
    for rail_width in (EXPANDED_WIDTH, COMPACT_WIDTH, EXPANDED_WIDTH):
        if nav.width() != rail_width:
            qtbot.mouseClick(window.sidebar.button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: window.sidebar.animation.state() == QAbstractAnimation.State.Stopped)
        assert nav.width() == rail_width
        for route in ('toolsInterface', 'settingInterface', 'homeInterface'):
            row = nav.widget(route)
            point = row.itemWidget.mapTo(window, QPoint(20, 18))
            assert window.childAt(point) is row.itemWidget, route
            qtbot.mouseClick(row.itemWidget, Qt.MouseButton.LeftButton, pos=QPoint(20, 18))
            qtbot.wait(180)  # Fluent 在点击后还会播放导航项动画。
            assert window.stackedWidget.currentWidget().objectName() == route
            assert row.width() == row.itemWidget.width() == window.searchBox.width()
            assert window.childAt(point) is row.itemWidget, (route, row.size(), row.itemWidget.size())
        assert window.childAt(window.sidebar.button.geometry().center()) is window.sidebar.button


def test_icons_keep_their_vertical_alignment_when_toggled(window, qtbot):
    panel = window.navigationInterface.panel

    def centers():
        return {key: item.widget.mapTo(window, item.widget.rect().center()).y() for key, item in panel.items.items()}

    before = centers()
    qtbot.mouseClick(window.sidebar.button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(panel.isCollapsed)
    assert centers() == before
    assert not panel.findChildren(NavigationSeparator)


@pytest.mark.parametrize('height', [656, 516])
def test_short_settings_window_keeps_its_height_when_toggling_sidebar(window, qtbot, qtlog, height):
    # 小屏启动时 initWindow 会把最小高度限制到屏幕的可用高度。
    window.setMinimumHeight(min(window.minimumHeight(), height))
    window.resize(window.width(), height)
    original = window.geometry()
    settings = window.settingInterface
    window.switchTo(settings)
    assert settings.showCategory('appearance')
    qtbot.waitUntil(lambda: not window._navigation_animation_running)
    assert not window.hasHeightForWidth()

    for rail in (COMPACT_WIDTH, EXPANDED_WIDTH):
        with qtbot.waitSignal(window.sidebar.settled):
            window.sidebar.button.click()
        expected = original.adjusted(EXPANDED_WIDTH - rail, 0, 0, 0)
        assert window.geometry() == expected
        if not window.testAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen):
            assert window.windowHandle().size() == expected.size()
    assert not [
        record.message for record in qtlog.records
        if 'MainWindowClassWindow' in record.message and 'Unable to set geometry' in record.message
    ]

    assert settings.showCategory('about')
    categories = settings.categoryList
    last = categories.items['about']
    assert categories.viewport().rect().contains(QRect(last.mapTo(categories.viewport(), QPoint()), last.size()))


def test_right_edge_and_programmatic_resizes_only_change_page_width(window, qtbot):
    nav = window.navigationInterface
    page = window.stackedWidget
    button = window.sidebar.button
    default = window.minimumWidth() - EXPANDED_WIDTH
    for rail in (EXPANDED_WIDTH, COMPACT_WIDTH, EXPANDED_WIDTH):
        if rail != nav.width():
            qtbot.keyClick(button, Qt.Key.Key_Space)
            qtbot.waitUntil(lambda: window.sidebar.animation.state() == QAbstractAnimation.State.Stopped)
        assert window.minimumWidth() == default + rail
        for edge in ('left', 'right'):
            for extra in (120, 55, -100):
                rect = window.geometry()
                width = default + rail + extra
                if edge == 'left':
                    rect.setLeft(rect.right() + 1 - width)
                else:
                    rect.setWidth(width)
                window.setGeometry(rect)
                QApplication.processEvents()
                assert nav.width() == nav.panel.width() == rail
                assert page.width() == default + max(extra, 0)
                assert window.width() == rail + page.width()
                assert abs(button.geometry().center().x() - page.x()) <= 1
                assert window.childAt(button.geometry().center()) is button


def test_left_edge_uses_sidebar_first_in_both_directions(window):
    sidebar = window.sidebar
    page = window.stackedWidget
    default = sidebar.minimumPageWidth
    window.resize(default + EXPANDED_WIDTH + 100, window.height())
    right = window.geometry().right()

    def drag(width, expected_rail, expected_page):
        rect = window.geometry()
        width = max(window.minimumWidth(), width)
        rect.setLeft(right + 1 - width)
        window.setGeometry(rect)
        QApplication.processEvents()
        assert window.geometry().right() == right
        assert window.navigationInterface.width() == expected_rail
        assert page.width() == expected_page

    sidebar.beginLeftResize()
    drag(default + 250, 150, default + 100)
    drag(default + 148, COMPACT_WIDTH, default + 100)
    drag(default + 90, COMPACT_WIDTH, default + 42)
    drag(default - 100, COMPACT_WIDTH, default)
    sidebar.endLeftResize()
    assert sidebar.targetWidth == COMPACT_WIDTH
    sidebar.beginLeftResize()
    drag(default + 120, 120, default)
    drag(default + 100, 100, default)  # 同一次拖动中反向。
    drag(default + 280, EXPANDED_WIDTH, default + 40)
    sidebar.endLeftResize()
    assert window.minimumWidth() == default + EXPANDED_WIDTH
    assert cfg.set_values.call_args.args[0]['window_sidebar_width'] == EXPANDED_WIDTH


@pytest.mark.parametrize('width, endpoint', [(110, COMPACT_WIDTH), (180, EXPANDED_WIDTH)])
def test_releasing_partway_settles_without_moving_the_page(window, qtbot, width, endpoint):
    sidebar = window.sidebar
    page = window.stackedWidget
    sidebar.beginLeftResize()
    rect = window.geometry()
    rect.setLeft(rect.left() + EXPANDED_WIDTH - width)
    window.setGeometry(rect)
    def bounds():
        return QRect(window.geometry().topLeft() + page.mapTo(window, QPoint()), page.size())

    before = bounds()
    with qtbot.waitSignal(sidebar.settled):
        sidebar.endLeftResize()
    assert window.navigationInterface.width() == endpoint
    assert bounds() == before
    assert window.minimumWidth() == sidebar.minimumPageWidth + endpoint
    assert cfg.set_values.call_args.args[0]['window_sidebar_width'] == endpoint


@pytest.mark.parametrize('window, rail', [
    ({'window_width': 1290, 'window_sidebar_width': 120}, COMPACT_WIDTH),
    ({'window_width': 1350, 'window_sidebar_width': 180}, EXPANDED_WIDTH),
], indirect=['window'])
def test_legacy_partial_sidebar_preserves_page_width(window, rail):
    assert window.navigationInterface.width() == rail
    assert window.stackedWidget.width() == min(1170, window.screen().availableGeometry().width() - rail)
    window._saveWindowState()
    values, = cfg.set_values.call_args.args
    assert values['window_width'] == window.width()
    assert values['window_sidebar_width'] == rail


@pytest.mark.parametrize('window', [{'window_memory': mode} for mode in ('none', 'position', 'size', 'size_and_position')],
                         indirect=True)
def test_manual_sidebar_choice_survives_restart(window, qtbot, monkeypatch, tmp_path):
    from app.main_window import MainWindow
    from module.config import EXAMPLE_PATH, VERSION_PATH, Config

    def read_config():
        instance = object.__new__(Config)
        instance.__init__(VERSION_PATH, EXAMPLE_PATH, str(tmp_path / 'sidebar.yaml'))
        return instance

    mode = cfg.get_value('window_memory')
    saved = read_config()
    saved.set_value('window_memory', mode)
    cfg.set_values.side_effect = saved.set_values
    assert saved.get_value('window_sidebar_width') == window.navigationInterface.width() == EXPANDED_WIDTH
    original_page_width = window.stackedWidget.width()
    with qtbot.waitSignal(window.sidebar.settled):
        window.sidebar.button.click()
    reopened = read_config()
    assert reopened.get_value('window_sidebar_width') == COMPACT_WIDTH
    assert ('window_width' in cfg.set_values.call_args.args[0]) == (mode in ('size', 'size_and_position'))

    window.hide()
    monkeypatch.setattr(cfg, 'config', reopened.config)
    restored = MainWindow(start_minimized_to_tray=True)
    qtbot.addWidget(restored)
    restored.show()
    QApplication.processEvents()
    assert restored.navigationInterface.width() == COMPACT_WIDTH
    assert restored.stackedWidget.width() == original_page_width
    with qtbot.waitSignal(restored.sidebar.settled):
        restored.sidebar.button.click()
    assert read_config().get_value('window_sidebar_width') == EXPANDED_WIDTH


@pytest.mark.parametrize('window', [{'ui_theme': 'light', 'evernight_unlocked': True}], indirect=True)
def test_button_art_follows_theme_and_state(window, monkeypatch):
    monkeypatch.setattr('app.overview.style.animations_enabled', lambda: True)
    button = window.sidebar.button
    animation = window.sidebar.animation

    def artwork():
        image = QImage(56, 56, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        button._drawIcon(button.icon(), painter, QRectF(4, 4, 48, 48))
        painter.end()
        assert image.pixelColor(28, 28).alpha() > 0
        return image

    def toggle():
        button.click()
        animation.setCurrentTime(animation.duration() // 2)
        # 转到 45° 时正上方露出花瓣间隙；只缩放或只切换两张静态图都不满足。
        assert artwork().pixelColor(28, 12).alpha() < 40
        animation.setCurrentTime(animation.duration())
        assert artwork().pixelColor(28, 12).alpha() > 100

    march_open = artwork()
    toggle()
    assert button.accessibleName() == '展开侧边栏'
    march_closed = artwork()
    assert window.set_ui_theme('evernight') and window._evernight_active
    night_closed = artwork()
    toggle()
    assert button.toolTip() == '收起侧边栏'
    night_open = artwork()
    images = [march_open, march_closed, night_closed, night_open]
    for i, image in enumerate(images):
        assert all(image != other for other in images[:i])
    assert window.set_ui_theme('dark')
    assert artwork() == march_open


def test_maximizing_preserves_normal_size_and_sidebar(window, qtbot):
    button = window.sidebar.button
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(window.navigationInterface.panel.isCollapsed)
    normal = window.size()
    window.showMaximized()
    QApplication.processEvents()
    window.showNormal()
    QApplication.processEvents()
    assert window.size() == normal
    assert window.minimumWidth() == normal.width()
    assert window.navigationInterface.panel.isCollapsed()


@pytest.mark.parametrize(('window', 'state'), [
    ({'window_sidebar_width': EXPANDED_WIDTH, 'window_memory': 'size_and_position'}, Qt.WindowState.WindowMaximized),
    ({'window_sidebar_width': COMPACT_WIDTH, 'window_memory': 'size_and_position'}, Qt.WindowState.WindowFullScreen),
], indirect=['window'])
def test_restore_after_state_change_mid_slide(window, qtbot, monkeypatch, state):
    monkeypatch.setattr('app.overview.style.animations_enabled', lambda: True)
    sidebar = window.sidebar
    page = window.stackedWidget
    original = window.geometry()
    page_bounds = QRect(original.topLeft() + page.mapTo(window, QPoint()), page.size())
    start = sidebar.navigation.width()
    target = COMPACT_WIDTH if start == EXPANDED_WIDTH else EXPANDED_WIDTH
    expected = original.adjusted(start - target, 0, 0, 0)

    sidebar.button.click()
    sidebar.animation.setCurrentTime(sidebar.animation.duration() // 2)
    assert COMPACT_WIDTH < sidebar.navigation.width() < EXPANDED_WIDTH
    window.setWindowState(state)
    QApplication.processEvents()
    assert window.windowState() & state and sidebar.navigation.width() == target

    def assert_saved_normal_geometry():
        window._saveWindowState()
        saved, = cfg.set_values.call_args.args
        assert (saved['window_x'], saved['window_y'], saved['window_width'], saved['window_height']) == expected.getRect()
        assert saved['window_sidebar_width'] == target

    assert_saved_normal_geometry()  # 此时退出也应保存普通窗口的最终边界。
    window.showNormal()
    qtbot.waitUntil(lambda: window.minimumWidth() == sidebar.minimumPageWidth + target)
    assert window.geometry() == expected
    assert QRect(window.geometry().topLeft() + page.mapTo(window, QPoint()), page.size()) == page_bounds
    assert_saved_normal_geometry()


@pytest.mark.parametrize('state', [Qt.WindowState.WindowMaximized, Qt.WindowState.WindowFullScreen])
def test_toggle_in_fixed_window_state_only_resizes_page(window, qtbot, state, monkeypatch):
    from app.components import window_sidebar

    monkeypatch.setattr(window_sidebar, 'hold_sidebar_frame', lambda *_: pytest.fail('固定窗口应实时布局页面'))
    monkeypatch.setattr('app.overview.style.animations_enabled', lambda: True)
    normal = window.geometry()
    window.setWindowState(state)
    QApplication.processEvents()
    fixed = window.geometry()
    sidebar = window.sidebar
    for width in (COMPACT_WIDTH, EXPANDED_WIDTH, COMPACT_WIDTH):
        qtbot.mouseClick(sidebar.button, Qt.MouseButton.LeftButton)
        for fraction in (0.5, 1):
            sidebar.animation.setCurrentTime(round(sidebar.animation.duration() * fraction))
            assert window.windowState() & state
            assert window.geometry() == fixed
            assert window.stackedWidget.width() == fixed.width() - sidebar.navigation.width()
        values, = cfg.set_values.call_args.args
        assert sidebar.navigation.width() == values['window_sidebar_width'] == width
        assert not {'window_width', 'window_height', 'window_x', 'window_y'} & values.keys()
    window.showNormal()
    qtbot.waitUntil(lambda: window.minimumWidth() == sidebar.minimumPageWidth + COMPACT_WIDTH)
    assert window.geometry() == normal


def test_flower_stays_in_gap_as_window_and_sidebar_resize(window, qtbot):
    sidebar = window.sidebar
    nav = sidebar.navigation
    for height in (window.minimumHeight(), window.minimumHeight() + 100):
        window.resize(window.width(), height)
        for _ in range(2):
            with qtbot.waitSignal(sidebar.settled):
                sidebar.button.click()
            help_row, start_row = nav.widget('helpInterface'), nav.widget('startGameButton')
            top = help_row.mapTo(window, QPoint(0, help_row.height())).y()
            bottom = start_row.mapTo(window, QPoint()).y()
            flower = sidebar.button.geometry()
            assert abs(flower.center().y() - (top + bottom) // 2) <= 1
            if bottom - top >= flower.height():
                assert top <= flower.top() < flower.bottom() < bottom
                assert abs(flower.center().x() - nav.width()) <= 1


def test_flower_fades_on_hover_and_stays_visible_during_slide(window, qtbot, monkeypatch):
    monkeypatch.setattr('app.overview.style.animations_enabled', lambda: True)
    sidebar = window.sidebar
    handle = window.windowHandle()
    row = sidebar.navigation.widget('helpInterface')
    page = QPoint(sidebar.navigation.width() + 100, row.mapTo(window, QPoint()).y())
    qtbot.mouseMove(handle, page)
    qtbot.waitUntil(lambda: sidebar.opacity.opacity() == 0)
    for pos in (row.mapTo(window, row.rect().center()), QPoint(sidebar.navigation.width() + 10, page.y())):
        qtbot.mouseMove(handle, pos)
        assert sidebar.fade.state() == QAbstractAnimation.State.Running
        assert sidebar.fade.endValue() == 1
        sidebar.fade.pause()
        sidebar.fade.setCurrentTime(sidebar.fade.duration() // 2)
        assert 0 < sidebar.opacity.opacity() < 1
        sidebar.fade.resume()
        qtbot.waitUntil(lambda: sidebar.opacity.opacity() == 1)
        qtbot.mouseMove(handle, page)
        assert sidebar.fade.state() == QAbstractAnimation.State.Running
        assert sidebar.fade.endValue() == 0
        sidebar.fade.pause()
        sidebar.fade.setCurrentTime(sidebar.fade.duration() // 2)
        assert 0 < sidebar.opacity.opacity() < 1
        sidebar.fade.resume()
        qtbot.waitUntil(lambda: sidebar.opacity.opacity() == 0)
    sidebar.button.click()
    sidebar.animation.pause()
    sidebar.animation.setCurrentTime(sidebar.animation.duration() // 2)
    QApplication.sendEvent(handle, QEvent(QEvent.Type.Leave))
    qtbot.wait(160)
    assert sidebar.opacity.opacity() == 1
    sidebar.animation.resume()
    qtbot.waitUntil(lambda: sidebar.opacity.opacity() == 0)
    QApplication.setActiveWindow(window)
    sidebar.button.setFocus(Qt.FocusReason.TabFocusReason)
    assert sidebar.button.hasFocus()
    qtbot.waitUntil(lambda: sidebar.opacity.opacity() == 1)
    qtbot.keyClick(sidebar.button, Qt.Key.Key_Space)
    qtbot.waitUntil(lambda: sidebar.navigation.width() == EXPANDED_WIDTH)


def test_toggle_animates_left_edge_and_can_reverse_midflight(window, qtbot, monkeypatch):
    monkeypatch.setattr('app.overview.style.animations_enabled', lambda: True)
    sidebar = window.sidebar
    settings = window.settingInterface
    window.switchTo(settings)
    assert settings.showCategory('appearance')
    qtbot.wait(300)
    appearance = settings.pages['appearance']
    controls = (window.stackedWidget, settings.titleLabel, appearance.titleLabel,
                appearance.host.overviewBackgroundCard.rightButton, sidebar.button)

    def screen_rects():
        return [QRect(window.geometry().topLeft() + widget.mapTo(window, QPoint()), widget.size()) for widget in controls]

    original = window.geometry()
    stationary = screen_rects()

    def advance(fraction):
        sidebar.animation.setCurrentTime(round(sidebar.animation.duration() * fraction))
        assert screen_rects() == stationary
        rect = window.geometry()
        assert rect.right() == original.right() and rect.top() == original.top()
        assert window.mask().isEmpty()
        assert window.navigationInterface.panel.mapToGlobal(QPoint()).x() == window.mapToGlobal(QPoint()).x()
        assert window.titleBar.x() == 0
        assert rect.width() == window.navigationInterface.width() + stationary[0].width()
        return rect.left()

    sidebar.button.click()
    first, midway = advance(0.25), advance(0.5)
    assert original.left() < first < midway < original.left() + EXPANDED_WIDTH - COMPACT_WIDTH
    assert sidebar.button.accessibleName() == '展开侧边栏'
    window._saveWindowState()
    values, = cfg.set_values.call_args.args
    assert values['window_sidebar_width'] == COMPACT_WIDTH
    assert values['window_width'] == stationary[0].width() + COMPACT_WIDTH
    sidebar.button.click()
    assert advance(0) == midway
    assert original.left() < advance(0.5) < midway
    assert advance(1) == original.left()
    assert window.geometry() == original and window.mask().isEmpty()

    # 完整收放时，每一帧真实左边缘都贴着侧栏，固定内容保持原来的屏幕坐标。
    sidebar.button.click()
    assert original.left() < advance(0.5) < advance(0.9)
    compact_left = advance(1)
    assert compact_left == original.left() + EXPANDED_WIDTH - COMPACT_WIDTH
    assert window.mask().isEmpty()
    sidebar.button.click()
    left_edges = [compact_left] + [advance(t) for t in (0.25, 0.5, 0.75, 1)]
    assert all(a > b for a, b in zip(left_edges, left_edges[1:]))
    assert left_edges[-1] == original.left()
    assert window.mask().isEmpty() and window.geometry() == original


def test_toggle_without_system_animations_still_anchors_right(window, qtbot, monkeypatch):
    monkeypatch.setattr('app.overview.style.animations_enabled', lambda: False)
    right = window.geometry().right()
    for width in (COMPACT_WIDTH, EXPANDED_WIDTH):
        qtbot.mouseClick(window.sidebar.button, Qt.MouseButton.LeftButton)
        assert window.navigationInterface.width() == width
        assert window.geometry().right() == right


def test_click_queued_before_the_window_moved_still_reverses_the_sidebar(window, monkeypatch):
    monkeypatch.setattr('app.overview.style.animations_enabled', lambda: True)
    sidebar = window.sidebar
    old_local = QPointF(sidebar.button.mapTo(window, sidebar.button.rect().center()))
    sidebar.button.click()
    sidebar.animation.setCurrentTime(sidebar.animation.duration() // 2)
    global_pos = QPointF(sidebar.button.mapToGlobal(sidebar.button.rect().center()))
    assert abs(window.mapFromGlobal(global_pos).x() - old_local.x()) > sidebar.button.width()
    left = Qt.MouseButton.LeftButton
    for kind, buttons in ((QEvent.Type.MouseButtonDblClick, left),
                          (QEvent.Type.MouseButtonRelease, Qt.MouseButton.NoButton)):
        event = QMouseEvent(kind, old_local, old_local, global_pos, left, buttons, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(window.windowHandle(), event)
    assert sidebar.targetWidth == EXPANDED_WIDTH


def test_hiding_mid_slide_restores_the_window_for_the_next_show(window, monkeypatch):
    monkeypatch.setattr('app.overview.style.animations_enabled', lambda: True)
    sidebar = window.sidebar
    sidebar.button.click()
    sidebar.animation.setCurrentTime(sidebar.animation.duration() // 2)
    window.hide()
    assert window.mask().isEmpty()
    assert sidebar.animation.state() == QAbstractAnimation.State.Stopped
    window.show()
    QApplication.processEvents()
    assert window.navigationInterface.width() == COMPACT_WIDTH
    assert window.minimumWidth() == sidebar.minimumPageWidth + COMPACT_WIDTH
    assert window.childAt(sidebar.button.geometry().center()) is sidebar.button


@pytest.mark.skipif(sys.platform != 'win32', reason='Windows 分层窗口')
@pytest.mark.parametrize('failure_at', [None, 1, 2])
def test_sidebar_layer_reversal_and_failure_restore_updates(window, monkeypatch, failure_at):
    from contextlib import nullcontext
    from app.components import window_frame

    sidebar = window.sidebar
    widgets = (window.titleBar, sidebar.navigation, window.stackedWidget, sidebar.button)
    monkeypatch.setattr(window_frame, 'hold_window_frame', lambda *_: nullcontext(True))
    monkeypatch.setattr(window_frame.win32gui, 'ShowWindow', lambda *_: None)
    frames = []
    logo = window.titleBar.iconLabel
    scale = window.devicePixelRatioF()
    logo_pixels = []

    def publish(layer, _, position, size, dc, *args):
        frames.append((layer, position))
        # 直接从待提交的位图取样，检查标题移动后图标仍画在正确的位置。
        left = round(EXPANDED_WIDTH * scale) - round(sidebar.navigation.width() * scale)
        center = logo.geometry().center()
        logo_pixels.append(window_frame.win32gui.GetPixel(dc, left + round(center.x() * scale),
                                                         round(center.y() * scale)))
        if len(frames) == failure_at:
            raise OSError('desktop unavailable')

    monkeypatch.setattr(window_frame.win32gui, 'UpdateLayeredWindow', publish)
    sidebar.button.click()
    sidebar.animation.setCurrentTime(sidebar.animation.duration() // 2)
    if failure_at is None:
        assert not any(widget.updatesEnabled() for widget in widgets)
        assert COMPACT_WIDTH < sidebar.navigation.width() < EXPANDED_WIDTH
        sidebar.button.click()
    else:
        assert all(widget.updatesEnabled() for widget in widgets)
    sidebar.animation.setCurrentTime(sidebar.animation.duration())
    assert all(widget.updatesEnabled() for widget in widgets)
    assert sidebar.opacity.isEnabled()
    assert logo.graphicsEffect().isEnabled()
    assert logo_pixels[0] > 0 and len(set(logo_pixels)) == 1
    assert sidebar.navigation.width() == (COMPACT_WIDTH if failure_at else EXPANDED_WIDTH)
    # 换向也要复用同一块固定在原地的画布，否则桌面合成时花饰会随图层移动。
    assert len(set(frames)) == 1
    assert not window_frame.win32gui.IsWindow(frames[0][0])
    if failure_at:
        assert len(frames) == failure_at
    else:
        assert len(frames) >= 3
        sidebar.button.click()
        sidebar.animation.setCurrentTime(sidebar.animation.duration() // 2)
        window.hide()
        assert all(widget.updatesEnabled() for widget in widgets)
        assert sidebar.opacity.isEnabled()
        assert logo.graphicsEffect().isEnabled()
        assert not window_frame.win32gui.IsWindow(frames[-1][0])


@pytest.mark.skipif(sys.platform != 'win32', reason='检查 Windows 桌面合成后的像素')
def test_windows_keeps_the_presented_page_until_the_new_frame_is_ready(window, qtbot, request):
    if not request.config.getoption('--show-ui') or QApplication.platformName() != 'windows':
        pytest.skip('需要可见的 Windows 桌面')
    import win32gui
    from ctypes import windll
    from app.components.window_frame import hold_sidebar_frame

    window.raise_()
    window.activateWindow()
    window.switchTo(window.settingInterface)
    assert window.settingInterface.showCategory('appearance')
    qtbot.wait(600)
    if win32gui.GetForegroundWindow() != int(window.winId()):
        pytest.skip('测试窗口需要在前台')
    page = window.settingInterface.pages['appearance']
    labels = (page.titleLabel, page.host.overviewBackgroundCard.rightButton)

    spots = []
    for widget in labels:
        screen = widget.screen()
        pos = widget.mapToGlobal(QPoint()) - screen.geometry().topLeft()
        width = min(widget.width(), widget.sizeHint().width())
        spots.append((screen, pos.x(), pos.y(), width, widget.height()))

    def desktop_pixels():
        return [screen.grabWindow(0, x, y, w, h).toImage() for screen, x, y, w, h in spots]

    before = desktop_pixels()
    assert all(not image.isNull() for image in before)
    flower = window.sidebar.button
    qtbot.mouseMove(window.windowHandle(), flower.geometry().center())
    qtbot.waitUntil(lambda: window.sidebar.opacity.opacity() == 1)
    screen = flower.screen()
    point = flower.mapToGlobal(QPoint(flower.width() // 2, 0)) - screen.geometry().topLeft()

    def flower_right_half():
        return screen.grabWindow(0, point.x(), point.y(), flower.width() // 2, flower.height()).toImage()

    initial_flower = flower_right_half()
    if win32gui.GetForegroundWindow() != int(window.winId()):
        pytest.skip('等待花饰显示期间测试窗口失去前台焦点')
    with hold_sidebar_frame(window) as present:
        assert present is not None, '未能创建侧栏动画图层'
        # 制造一个可辨认的中间帧，即使机器足够快也能检验桌面合成时看到哪一帧。
        page.titleLabel.setText('■■■■■')
        page.host.overviewBackgroundCard.rightButton.setText('■■■■')
        flower.setSidebarWidth((EXPANDED_WIDTH + COMPACT_WIDTH) // 2)
        present()
        window.repaint()
        windll.gdi32.GdiFlush()
        windll.dwmapi.DwmFlush()
        assert desktop_pixels() == before
        assert flower_right_half() != initial_flower
    qtbot.waitUntil(lambda: all(a != b for a, b in zip(desktop_pixels(), before)))


@pytest.mark.parametrize('window', [{'ui_theme': 'light'}, {'ui_theme': 'dark'},
                                    {'ui_theme': 'evernight', 'evernight_unlocked': True}],
                         indirect=True)
def test_visible_sidebar_edge_uncovers_desktop_and_preserves_backdrop(window, qtbot, monkeypatch, request):
    if not request.config.getoption('--show-ui') or QApplication.platformName() != 'windows':
        pytest.skip('需要可见的 Windows 桌面')
    from ctypes import windll
    import win32con
    import win32gui

    monkeypatch.setattr('app.overview.style.animations_enabled', lambda: True)
    sidebar = window.sidebar
    # 标记标题和导航的前景，检查系统已移动窗口、Qt 尚未处理下一轮重绘时的桌面像素。
    # 给图标本身上色，不能用额外的色块遮住它，否则测不到图标绘制效果导致的裁剪。
    logo = window.titleBar.iconLabel
    pixmap = QPixmap(logo.size())
    pixmap.fill(QColor('#13db91'))
    logo.setPixmap(pixmap)
    marker = QWidget(sidebar.navigation)
    marker.setStyleSheet('background: #13db91')
    marker.setGeometry(15, 155, 18, 18)
    marker.show()
    markers = (logo, marker)
    # 花瓣会旋转，在花心放一个小色块，检查整条水平带上是否有移位或第二份残影。
    flower = sidebar.button
    center = QWidget(flower)
    center.setStyleSheet('background: #f30cb6')
    center.setGeometry(12, 14, 8, 8)
    center.show()
    # 放一块颜色已知的窗口在侧栏后面，检测真实桌面有没有被多余的 Mica 底板挡住。
    witness = window.mapToGlobal(QPoint(24, window.height() // 2))
    behind = QWidget(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowDoesNotAcceptFocus)
    qtbot.addWidget(behind)
    behind.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    behind.setStyleSheet('background: #327baa')
    behind.setGeometry(witness.x() - 6, witness.y() - 6, 24, 24)
    behind.show()
    window.activateWindow()
    qtbot.wait(600)
    # 将色块排在主窗口的正下方，以免采到其他应用或被色块盖住的侧栏。
    flags = win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE
    win32gui.SetWindowPos(int(window.winId()), win32con.HWND_TOPMOST, 0, 0, 0, 0, flags)
    win32gui.SetWindowPos(int(behind.winId()), int(window.winId()), 0, 0, 0, 0, flags)
    windll.dwmapi.DwmFlush()
    if win32gui.GetForegroundWindow() != int(window.winId()):
        pytest.skip('测试窗口需要在前台')
    screen = window.screen()
    title = window.mapToGlobal(QPoint(window.width() - 190, 19))
    body = window.homeInterface.greeting.mapToGlobal(QPoint(12, -10))
    sidebar.fade.stop()
    sidebar.opacity.setOpacity(1)
    window.repaint()
    windll.dwmapi.DwmFlush()
    strip = flower.mapToGlobal(flower.rect().center()) - screen.geometry().topLeft() - QPoint(80, 10)

    def flower_pixels():
        import numpy as np
        image = screen.grabWindow(0, strip.x(), strip.y(), 160, 20).toImage().convertToFormat(QImage.Format.Format_RGB32)
        rgb = np.frombuffer(image.constBits(), dtype=np.uint8).reshape(image.height(), image.width(), 4)
        mask = np.all(np.abs(rgb[..., :3].astype(np.int16) - [182, 12, 243]) <= 2, axis=2)
        return np.flatnonzero(mask).tolist()

    fixed_flower = flower_pixels()
    assert fixed_flower

    def sample(point):
        offset = point - screen.geometry().topLeft()
        image = screen.grabWindow(0, offset.x(), offset.y(), 5, 5).toImage()
        assert not image.isNull()
        colors = [image.pixelColor(x, y).getRgb()[:3] for y in range(image.height()) for x in range(image.width())]
        return tuple(sum(channel) / len(colors) for channel in zip(*colors))

    def assert_color(point, expected):
        assert sample(point) == pytest.approx(expected, abs=2)

    backdrop = [sample(title), sample(body)]
    page_left = window.geometry().left() + EXPANDED_WIDTH
    for target in (COMPACT_WIDTH, EXPANDED_WIDTH):
        sidebar.button.click()
        sidebar.animation.pause()
        # 选取露出桌面色块或完全覆盖色块的帧，避开深色主题的窗口阴影。
        for fraction in (0.125, 0.3, 0.5, 0.7, 0.875):
            previous = [marker.mapToGlobal(QPoint(6, 6)) for marker in markers]
            sidebar.animation.setCurrentTime(round(sidebar.animation.duration() * fraction))
            windll.dwmapi.DwmFlush()
            assert flower_pixels() == fixed_flower
            for marker, old in zip(markers, previous):
                current = marker.mapToGlobal(QPoint(6, 6))
                assert_color(current, (19, 219, 145))
                if old.x() - current.x() > marker.width():
                    assert sample(old) != pytest.approx((19, 219, 145), abs=2)
            QApplication.processEvents()
            windll.dwmapi.DwmFlush()
            assert flower_pixels() == fixed_flower
            assert window.geometry().left() == page_left - sidebar.animation.currentValue()
            if window.geometry().left() > witness.x() + 28:  # 避开系统窗口阴影。
                assert_color(witness, (50, 123, 170))
            elif window.geometry().left() < witness.x() - 8:
                assert sample(witness) != pytest.approx((50, 123, 170), abs=2)
            assert_color(title, backdrop[0])
            assert_color(body, backdrop[1])
        sidebar.animation.resume()
        sidebar.animation.setCurrentTime(sidebar.animation.duration())
        assert window.navigationInterface.width() == target
