"""支持花饰开合和窗口左边缘拖动的主窗口侧栏。"""
import sys
from contextlib import ExitStack

from PySide6.QtCore import (QAbstractAnimation, QCoreApplication, QEasingCurve, QEvent, QObject, QPropertyAnimation,
                            QSignalBlocker, Signal, QSize, Qt, QTimer, QVariantAnimation)
from PySide6.QtGui import QCursor, QIcon, QMouseEvent, QPixmap
from PySide6.QtWidgets import QGraphicsOpacityEffect
from qfluentwidgets import NavigationTreeWidget, ToolButton, ToolTipFilter, isDarkTheme, setCustomStyleSheet

from app.common.holiday import HOLIDAY_BY_ID, current_holiday, holiday_clock
from app.components.window_frame import hold_sidebar_frame
from app.overview import style
from module.localization import tr


COMPACT_WIDTH = 48
EXPANDED_WIDTH = 240


class _FlowerButton(ToolButton):
    def __init__(self, parent):
        super().__init__(parent)
        self.folded = 0.0

    def setSidebarWidth(self, width):
        self.folded = (EXPANDED_WIDTH - width) / (EXPANDED_WIDTH - COMPACT_WIDTH)
        self.update()

    def _drawIcon(self, icon, painter, rect, state=QIcon.State.Off):
        # 两款花饰都从正面绘制，围绕花心转动。两端相差整整一瓣，停稳时都端正。
        painter.save()
        center = rect.center()
        painter.translate(center)
        painter.rotate(90 * self.folded)
        scale = 1 - 0.16 * self.folded
        painter.scale(scale, scale)
        painter.translate(-center)
        super()._drawIcon(icon, painter, rect, state)
        painter.restore()


class WindowSidebar(QObject):
    settled = Signal()

    def __init__(self, window, initial_width):
        super().__init__(window)
        self.window = window
        self.navigation = window.navigationInterface
        self.minimumPageWidth = window.minimumWidth() - initial_width
        self.targetWidth = initial_width
        self._dragWindowWidth = None
        self._pageBounds = None
        self._pendingNormalGeometry = None
        self._frame = ExitStack()
        self._present = None
        self._flowerPressed = False
        self._pointer = None
        self._keyboardFocus = False
        self.navigation.panel.expandAni.setDuration(0)
        self.navigation.setCollapsible(False)

        self.button = _FlowerButton(window)
        self.button.setFixedSize(32, 36)
        self.button.setIconSize(QSize(28, 28))
        self.button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.button.installEventFilter(ToolTipFilter(self.button, 300))
        # 实色底挡住侧栏与页面的分界线。
        def button_style(base, hover, pressed):
            return (f"ToolButton {{ background-color: {base}; border-radius: 10px; }}"
                    f"ToolButton:hover {{ background-color: {hover}; }}"
                    f"ToolButton:pressed {{ background-color: {pressed}; }}")
        setCustomStyleSheet(self.button, button_style('#fdfdfd', '#f6f6f6', '#f0f0f0'),
                           button_style('#373737', '#404040', '#323232'))
        self.button.clicked.connect(self.toggle)
        self.opacity = QGraphicsOpacityEffect(self.button)
        self.opacity.setOpacity(0)
        self.button.setGraphicsEffect(self.opacity)
        self.fade = QPropertyAnimation(self.opacity, b'opacity', self)
        self.fade.setDuration(140)
        self.fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.animation = QVariantAnimation(self)
        # 降低中段的峰值速度，避免连续两帧横跨整段导航文字。
        self.animation.setEasingCurve(QEasingCurve.Type.InOutSine)
        self.animation.valueChanged.connect(self._layoutAtWidth)
        self.animation.finished.connect(self._finishSlide)
        self.button.installEventFilter(self)
        self.navigation.panel.scrollArea.installEventFilter(self)
        window.installEventFilter(self)
        self._watchWindowHandle()
        self._setWidth(initial_width)
        holiday_clock().changed.connect(self.retranslateUi)
        self.retranslateUi()
        self.button.show()
        if window.underMouse():
            self._pointer = QCursor.pos()
            self._updateVisibility()

    def retranslateUi(self):
        compact = self.targetWidth == COMPACT_WIDTH
        label = tr("展开侧边栏") if compact else tr("收起侧边栏")
        evernight = self.window._evernight_active
        motif = 'evernight-brooch' if evernight else 'march-clasp'
        icon = QIcon(f'./assets/app/images/sidebar/{motif}.svg')
        holiday = current_holiday()
        theme = HOLIDAY_BY_ID.get(holiday) if holiday else None
        if holiday and theme and theme.sidebar:
            mode = 'evernight' if evernight else 'dark' if isDarkTheme() else 'light'
            flake = QPixmap(f'./assets/app/images/{holiday}/{mode}-{theme.sidebar}.webp')
            if not flake.isNull():
                icon = QIcon(flake)
        self.button.setIcon(icon)
        self.button.setAccessibleName(label)
        self.button.setToolTip(label)

    def positionButton(self):
        # 上下导航组之间的弹性区域随窗口高度和导航行布局一起变化。
        gap = self.navigation.panel.scrollArea
        y = gap.mapTo(self.window, gap.rect().center()).y() - self.button.rect().center().y()
        x = self.navigation.width()
        if gap.height() >= self.button.height():
            x -= self.button.width() // 2
        self.button.move(x, y)

    def _updateVisibility(self, *, sliding=False):
        if sliding or self._dragWindowWidth is not None or self.animation.state() != QAbstractAnimation.State.Stopped:
            self.fade.stop()
            self.opacity.setOpacity(1)
            return
        pos = self.window.mapFromGlobal(self._pointer) if self._pointer is not None else None
        near = pos is not None and self.window.rect().contains(pos) and pos.x() <= self.button.geometry().right() + 8
        target = float(near or self._keyboardFocus)
        if self.fade.state() == QAbstractAnimation.State.Running and self.fade.endValue() == target:
            return
        self.fade.stop()
        if self.opacity.opacity() == target:
            return
        if not style.animations_enabled():
            self.opacity.setOpacity(target)
            return
        self.fade.setStartValue(self.opacity.opacity())
        self.fade.setEndValue(target)
        self.fade.start()

    def _setWidth(self, width):
        panel = self.navigation.panel
        compact = width == COMPACT_WIDTH
        if compact != panel.isCollapsed():
            if compact:
                panel.collapse()
            else:
                panel.expand(useAni=False)
        row_width = max(40, width - 10)
        for item in panel.items.values():
            row = item.widget
            if isinstance(row, NavigationTreeWidget):
                row.expandAni.stop()
                row.itemWidget.setFixedWidth(row_width)
            row.setFixedWidth(row_width)
        panel.resize(width, panel.height())
        self.navigation.setFixedWidth(width)
        self.button.setSidebarWidth(width)
        self.positionButton()

    def _isNormalWindow(self):
        return not (self.window.isMaximized() or self.window.isFullScreen() or self.window.isMinimized())

    def settledGeometry(self):
        """普通窗口的最终边界，供窗口记忆使用。"""
        if self._pageBounds is not None:
            return self._pageBounds.adjusted(-self.targetWidth, 0, 0, 0)
        if self._pendingNormalGeometry is not None:
            return self._pendingNormalGeometry
        if self.window.isMaximized() or self.window.isFullScreen():
            return None
        return self.window.geometry()

    def _layoutAtWidth(self, width):
        window = self.window
        changed = self.navigation.width() != width
        if changed:
            self._setWidth(width)
        if self._pageBounds is None or not self._isNormalWindow():
            window.hBoxLayout.activate()
            return
        target = self._pageBounds.adjusted(-width, 0, 0, 0)
        minimum = self.minimumPageWidth + width
        if window.minimumWidth() > minimum:
            window.setMinimumWidth(minimum)
        # 移动窗口前先准备好同一宽度的标题和导航，避免系统搬动旧文字。
        if changed and self._present is not None:
            self._present()
        # 让系统窗口的左边缘就是图标栏的左边缘，连同 Mica 背景一起收放。
        window.setGeometry(target)
        window.setMinimumWidth(minimum)
        window.hBoxLayout.activate()

    def _finishSlide(self):
        try:
            if self._pageBounds is not None and not self._isNormalWindow():
                # 系统记住的是动画中途的窗口；还原时补上这次开合原本要到达的位置和尺寸。
                self._pendingNormalGeometry = self.settledGeometry()
            self._layoutAtWidth(self.targetWidth)
        finally:
            self._pageBounds = None
            self._present = None
            self._frame.close()
        self._updateVisibility()
        self.settled.emit()

    def toggle(self):
        target = COMPACT_WIDTH if self.targetWidth == EXPANDED_WIDTH else EXPANDED_WIDTH
        self._slideTo(target)

    def _slideTo(self, target):
        self.animation.stop()
        window = self.window
        self._updateVisibility(sliding=True)
        distance = abs(target - self.navigation.width())
        animate = distance > 0 and style.animations_enabled()
        if self._pageBounds is None and self._isNormalWindow():
            self._restoreNormalWindow()
            self._pageBounds = window.geometry().adjusted(self.navigation.width(), 0, 0, 0)
            if animate:
                self._present = self._frame.enter_context(hold_sidebar_frame(window))
        self.targetWidth = target
        self.retranslateUi()
        if not animate:
            self._finishSlide()
            return
        with QSignalBlocker(self.animation):
            self.animation.setStartValue(self.navigation.width())
            self.animation.setEndValue(self.targetWidth)
            self.animation.setDuration(max(1, round(200 * distance / (EXPANDED_WIDTH - COMPACT_WIDTH))))
        self.animation.start()

    def finishPendingSlide(self):
        if self._flowerPressed:
            self._flowerPressed = False
            self.button.setDown(False)
        if self.animation.state() != QAbstractAnimation.State.Stopped:
            self.animation.stop()
            self._finishSlide()

    def beginLeftResize(self):
        window = self.window
        if self._dragWindowWidth is not None or not self._isNormalWindow():
            return
        self.finishPendingSlide()
        self._restoreNormalWindow()
        self._dragWindowWidth = window.width()
        # 系统开始拖动时就要允许缩到图标栏，否则从默认窗口宽度向内拖不动。
        window.setMinimumWidth(self.minimumPageWidth + COMPACT_WIDTH)
        self._updateVisibility()

    def resizeFromLeft(self, width):
        if self._dragWindowWidth is None:
            return
        delta = width - self._dragWindowWidth
        self._dragWindowWidth = width
        rail = max(COMPACT_WIDTH, min(EXPANDED_WIDTH, self.navigation.width() + delta))
        if rail != self.navigation.width():
            self._setWidth(rail)
            self.window.hBoxLayout.activate()

    def endLeftResize(self, *, cancelled=False):
        if self._dragWindowWidth is None:
            return
        self._dragWindowWidth = None
        width = self.navigation.width()
        if cancelled:
            # 鼠标来回拖过两端后，相同的窗口宽度也可能对应不同的侧栏宽度。
            if width != self.targetWidth:
                self._setWidth(self.targetWidth)
                self.window.hBoxLayout.activate()
            self._restoreNormalWindow()
            self._updateVisibility()
            return
        target = EXPANDED_WIDTH if width * 2 >= COMPACT_WIDTH + EXPANDED_WIDTH else COMPACT_WIDTH
        if width != target:
            self._slideTo(target)
        else:
            self.targetWidth = target
            self.retranslateUi()
            self._restoreNormalWindow()
            self._updateVisibility()
            self.settled.emit()

    def _restoreNormalWindow(self):
        if not self._isNormalWindow() or self._dragWindowWidth is not None:
            return
        minimum = self.minimumPageWidth + self.navigation.width()
        if self._pendingNormalGeometry is not None:
            geometry, self._pendingNormalGeometry = self._pendingNormalGeometry, None
            if self.window.minimumWidth() > minimum:
                self.window.setMinimumWidth(minimum)
            self.window.setGeometry(geometry)
        self.window.setMinimumWidth(minimum)

    def _watchWindowHandle(self):
        handle = self.window.windowHandle()
        if handle is not None:
            handle.installEventFilter(self)

    def _routeFlowerClick(self, event):
        # 原生窗口移动后，排队的鼠标事件仍可能指向上一帧的子控件。
        # 花饰的屏幕位置固定，用实际按下和松开的位置完成这一次点击。
        kind = event.type()
        if kind not in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick, QEvent.Type.MouseButtonRelease):
            return False
        if event.button() != Qt.MouseButton.LeftButton:
            return False
        pos = self.button.mapFromGlobal(event.globalPosition())
        if kind == QEvent.Type.MouseButtonRelease:
            if not self._flowerPressed:
                return False
            self._flowerPressed = False
        elif self._pageBounds is not None and self.button.rect().contains(pos.toPoint()):
            self._flowerPressed = True
            if event.flags() & Qt.MouseEventFlag.MouseEventCreatedDoubleClick:
                return True
        else:
            return False
        click = QMouseEvent(kind, pos, event.globalPosition(), event.button(), event.buttons(),
                            event.modifiers(), event.pointingDevice())
        click.setTimestamp(event.timestamp())
        QCoreApplication.sendEvent(self.button, click)
        return True

    def eventFilter(self, watched, event):
        kind = event.type()
        if watched is self.navigation.panel.scrollArea:
            if kind in (QEvent.Type.Move, QEvent.Type.Resize):
                self.positionButton()
            return False
        if watched is self.button:
            if kind == QEvent.Type.FocusIn:
                self._keyboardFocus = event.reason() in (Qt.FocusReason.TabFocusReason, Qt.FocusReason.BacktabFocusReason,
                                                         Qt.FocusReason.ShortcutFocusReason)
                self._updateVisibility()
            elif kind in (QEvent.Type.FocusOut, QEvent.Type.MouseButtonPress):
                self._keyboardFocus = False
                self._updateVisibility()
            return False
        if watched is not self.window:
            # X11/Wayland 无边框窗口从客户区发起系统缩放，macOS 也可能投递非客户区事件。
            if sys.platform != 'win32':
                if kind in (QEvent.Type.MouseButtonPress, QEvent.Type.NonClientAreaMouseButtonPress):
                    pos = self.window.mapFromGlobal(event.globalPosition()).toPoint()
                    border = getattr(self.window, 'BORDER_WIDTH', 5)
                    if (event.button() == Qt.MouseButton.LeftButton and -border <= pos.x() < border
                            and border <= pos.y() < self.window.height() - border):
                        self.beginLeftResize()
                        if (kind == QEvent.Type.MouseButtonPress and self._dragWindowWidth is not None
                                and watched.startSystemResize(Qt.Edge.LeftEdge)):
                            return True
                    else:
                        self.endLeftResize()
                elif kind in (QEvent.Type.MouseButtonRelease, QEvent.Type.NonClientAreaMouseButtonRelease):
                    if event.button() == Qt.MouseButton.LeftButton:
                        self.endLeftResize()
                elif kind == QEvent.Type.MouseMove and not (event.buttons() & Qt.MouseButton.LeftButton):
                    self.endLeftResize()
            if kind in (QEvent.Type.Enter, QEvent.Type.MouseMove):
                self._pointer = event.globalPosition().toPoint()
                self._updateVisibility()
            elif kind == QEvent.Type.Leave:
                self._pointer = None
                self._updateVisibility()
            return self._routeFlowerClick(event)
        if kind == QEvent.Type.WinIdChange:
            # 从托盘启动时，原生窗口可能直到首次显示才创建。
            self._watchWindowHandle()
        if kind in (QEvent.Type.WindowDeactivate, QEvent.Type.WindowStateChange, QEvent.Type.Hide):
            self.endLeftResize()
        if kind in (QEvent.Type.Show, QEvent.Type.Hide):
            self._pointer = QCursor.pos() if kind == QEvent.Type.Show and self.window.underMouse() else None
            self._updateVisibility()
        if kind in (QEvent.Type.NonClientAreaMouseButtonPress, QEvent.Type.WindowStateChange,
                    QEvent.Type.WindowDeactivate, QEvent.Type.Hide):
            self.finishPendingSlide()
        if kind == QEvent.Type.WindowStateChange:
            if self.window.isMaximized() or self.window.isFullScreen():
                self.window.setMinimumWidth(0)
            else:
                # Windows 还原时先计入系统边框，待普通窗口就位后再恢复下限。
                QTimer.singleShot(0, self, self._restoreNormalWindow)
        return False
