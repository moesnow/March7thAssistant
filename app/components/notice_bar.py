# coding: utf-8
"""嵌在布局里的提示条，配色与 Fluent InfoBar 一致并随主题切换。"""
from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QFrame, QHBoxLayout, QVBoxLayout
from qfluentwidgets import (BodyLabel, FluentIcon, InfoBar as FluentInfoBar, InfoBarIcon, InfoBarPosition,
                            StrongBodyLabel, TransparentToolButton, isDarkTheme, qconfig)
from app.common.accent import is_evernight
from app.common.icon import NoticeIcon
from app.common.notice import NoticeLevel
from app.overview.style import hint_gradient

# (浅色, 深色)，取自 qfluentwidgets InfoBar 的配色
_BACKGROUND = {
    InfoBarIcon.INFORMATION: ((244, 244, 244), (39, 39, 39)),
    InfoBarIcon.SUCCESS: ((223, 246, 221), (57, 61, 27)),
    InfoBarIcon.WARNING: ((255, 244, 206), (67, 53, 25)),
    InfoBarIcon.ERROR: ((253, 231, 233), (68, 39, 38)),
}
_BORDER = ((229, 229, 229), (29, 29, 29))


class InfoBar(FluentInfoBar):
    """浮动信息提示沿用 Fluent 的弹出、关闭和计时行为。"""

    def __init__(self, icon, title, content, orient=Qt.Horizontal, isClosable=True, duration=1000,
                 position=InfoBarPosition.TOP_RIGHT, parent=None):
        super().__init__(icon, title, content, orient, isClosable, duration, position, parent)
        if icon not in (InfoBarIcon.INFORMATION, InfoBarIcon.WARNING):
            return
        # 保留 Fluent 的 36 × 36 图标位，中间的 15 × 15 图标与常驻提示共用配色。
        widget = NoticeIcon(icon, self)
        widget.setFixedSize(self.iconWidget.size())
        widget.setContentsMargins(10, 10, 11, 11)
        self.hBoxLayout.replaceWidget(self.iconWidget, widget)
        self.iconWidget.hide()
        self.iconWidget.deleteLater()
        self.iconWidget = widget
        qconfig.themeChanged.connect(self._onThemeChanged)
        qconfig.themeColorChanged.connect(self._onThemeChanged)

    @classmethod
    def new(cls, icon, title, content, orient=Qt.Horizontal, isClosable=True, duration=1000,
            position=InfoBarPosition.TOP_RIGHT, parent=None):
        # Fluent 的四个快捷入口都经过 new，默认实现会直接构造基类。
        bar = cls(icon, title, content, orient, isClosable, duration, position, parent)
        bar.show()
        return bar

    def _onThemeChanged(self):
        self.update()
        self.iconWidget.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.icon == InfoBarIcon.INFORMATION and is_evernight():
            # 浮层先由 Fluent 绘制不透明底板，渐变叠在其上，避免下方页面的文字透出。
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
            painter.setBrush(hint_gradient(rect, True))
            painter.drawRoundedRect(rect, 6, 6)


def show_notice(level: NoticeLevel, text: str, *, parent, title="", duration=1000,
                position=InfoBarPosition.TOP_RIGHT, orient=Qt.Horizontal):
    """按级别显示浮动提示，返回提示条以便调用方添加按钮或关闭。"""
    show = {
        NoticeLevel.INFO: InfoBar.info,
        NoticeLevel.SUCCESS: InfoBar.success,
        NoticeLevel.WARNING: InfoBar.warning,
        NoticeLevel.ERROR: InfoBar.error,
    }[level]
    return show(title, text, parent=parent, duration=duration, position=position, orient=orient)


class NoticeBar(QFrame):
    """常驻提示：文字按实际宽度换行，不像 InfoBar 那样浮在内容上或自动消失。"""

    closed = Signal()

    def __init__(self, icon=InfoBarIcon.INFORMATION, parent=None, *, closable=False, accent=False):
        super().__init__(parent)
        self._icon = icon
        # 兼容旧调用的 accent 参数，常驻普通提示与浮动提示共用信息色。
        self.iconWidget = NoticeIcon(icon, self)
        self.titleLabel = StrongBodyLabel(self)
        self.titleLabel.hide()
        self.contentLabel = BodyLabel(self)
        self.contentLabel.setWordWrap(True)
        self.contentLabel.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.closeButton = TransparentToolButton(FluentIcon.CLOSE, self)
        self.closeButton.setFixedSize(28, 28)
        self.closeButton.setIconSize(QSize(10, 10))
        self.closeButton.setVisible(closable)
        self.closeButton.clicked.connect(self._onCloseClicked)

        # 图标与第一行文字居中对齐
        iconLayout = QVBoxLayout()
        iconLayout.setContentsMargins(0, 2, 0, 0)
        iconLayout.addWidget(self.iconWidget)
        iconLayout.addStretch(1)

        textLayout = QVBoxLayout()
        textLayout.setContentsMargins(0, 0, 0, 0)
        textLayout.setSpacing(2)
        textLayout.addWidget(self.titleLabel)
        textLayout.addWidget(self.contentLabel)

        self.widgetLayout = QHBoxLayout()
        self.widgetLayout.setContentsMargins(0, 0, 0, 0)
        self.widgetLayout.setSpacing(8)

        self.hBoxLayout = QHBoxLayout(self)
        self.hBoxLayout.setContentsMargins(16, 12, 12, 12)
        self.hBoxLayout.setSpacing(12)
        self.hBoxLayout.addLayout(iconLayout)
        self.hBoxLayout.addLayout(textLayout, 1)
        self.hBoxLayout.addLayout(self.widgetLayout)
        self.hBoxLayout.addWidget(self.closeButton, 0, Qt.AlignmentFlag.AlignTop)

        qconfig.themeChanged.connect(self._onThemeChanged)
        qconfig.themeColorChanged.connect(self._onThemeChanged)

    def setIcon(self, icon):
        self._icon = icon
        self.iconWidget.setIcon(icon)
        self.update()

    def setTitle(self, text: str):
        self.titleLabel.setText(text)
        self.titleLabel.setVisible(bool(text))

    def setContent(self, text: str):
        self.contentLabel.setText(text)
        self.contentLabel.setVisible(bool(text))

    def content(self) -> str:
        return self.contentLabel.text()

    def addWidget(self, widget, stretch=0):
        self.widgetLayout.addWidget(widget, stretch, Qt.AlignmentFlag.AlignVCenter)

    def _onCloseClicked(self):
        self.hide()
        self.closed.emit()

    def _onThemeChanged(self):
        self.update()
        self.iconWidget.update()

    def paintEvent(self, e):
        dark = isDarkTheme()
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        background = QColor(*_BACKGROUND.get(self._icon, _BACKGROUND[InfoBarIcon.INFORMATION])[dark])
        if self._icon == InfoBarIcon.INFORMATION and is_evernight():
            background = hint_gradient(rect, True)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(*_BORDER[dark]), 1))
        painter.setBrush(background)
        painter.drawRoundedRect(rect, 6, 6)
