"""位于控件下层的忆灵与节日装饰。"""
import sys

from PySide6.QtCore import QEvent, QRectF, Qt
from PySide6.QtGui import QPainter, QPixmap
from PySide6.QtWidgets import QSizePolicy, QWidget
from qfluentwidgets import isDarkTheme

from ..common.evernight_artwork import evernight_artwork
from ..common.holiday import current_holiday_key, holiday_clock, holiday_image


class EveyDecoration(QWidget):
    motif_role = None

    def __init__(self, parent, image_name, opacity=1.0):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self._active = False
        self._opacity = opacity
        self._image_name = image_name
        self._sprite = None
        self._holiday = QPixmap()
        self._overlay_cache = None
        holiday_clock().changed.connect(self._refresh)
        self.hide()

    def setActive(self, active):
        self._active = active
        if active and self._sprite is None:
            self._sprite = evernight_artwork()[self._image_name]
        self._refresh()

    def _refresh(self):
        self._holiday = QPixmap()
        self._overlay_cache = None
        if holiday := current_holiday_key():
            if self._active:
                pose = self._image_name.removeprefix('evey-decoration-').removesuffix('.png')
                self._holiday = holiday_image(holiday, 'evey', pose)
            elif self.motif_role:
                mode = 'dark' if isDarkTheme() else 'light'
                self._holiday = self._load_motif(holiday, mode)
        self._position()
        self.setVisible(self._active or not self._holiday.isNull())
        self.update()

    def _show_motif(self):
        return not self._active and not self._holiday.isNull()

    def _load_motif(self, holiday, mode):
        return holiday_image(holiday, self.motif_role, mode)

    def _artwork(self, size):
        if self._holiday.isNull():
            return self._sprite
        # 先将装饰与忆灵合成，再对整张图使用原透明度。换装时清空缓存。
        pixels = size * self.devicePixelRatioF()
        if self._overlay_cache is None or self._overlay_cache.size() != pixels:
            image = self._sprite.scaled(pixels, Qt.AspectRatioMode.IgnoreAspectRatio,
                                        Qt.TransformationMode.SmoothTransformation)
            with QPainter(image) as painter:
                painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
                painter.drawPixmap(image.rect(), self._holiday)
            self._overlay_cache = image
        return self._overlay_cache

    def paintEvent(self, event):
        if self._show_motif():
            with QPainter(self) as painter:
                painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
                painter.drawPixmap(self._motif_rect, self._holiday, QRectF(self._holiday.rect()))
            return
        if not self._active:
            return
        area = self.rect().adjusted(2, 2, -2, -2)
        if area.isEmpty():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.setOpacity(self._opacity)
        size = self._sprite.size().scaled(area.size(), Qt.AspectRatioMode.KeepAspectRatio)
        x = area.center().x() - size.width() / 2
        y = area.center().y() - size.height() / 2
        image = self._artwork(size)
        painter.drawPixmap(QRectF(x, y, size.width(), size.height()), image, QRectF(image.rect()))


class EveyControlDecoration(EveyDecoration):
    """Paint behind a sibling control, allowing artwork outside its bounds."""

    def __init__(self, control, image_name, outsets, opacity=0.85):
        super().__init__(control.parentWidget(), image_name, opacity)
        self._control = control
        self._outsets = outsets
        control.installEventFilter(self)
        self._refresh()
        self.lower()  # Keep the original icon, text and hit area in front.

    def _position(self):
        self.setGeometry(self._control.geometry().adjusted(*self._outsets))

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Type.Resize, QEvent.Type.Move):
            self._position()
        return super().eventFilter(watched, event)


class EveyTitleDecoration(EveyDecoration):
    motif_role = 'title'

    def __init__(self, title_bar):
        super().__init__(title_bar, 'evey-decoration-folded.png', opacity=0.65)
        title_bar.installEventFilter(self)
        title_bar.minBtn.installEventFilter(self)
        self._refresh()
        self.lower()  # Window buttons paint and receive clicks above the artwork.

    def _position(self):
        title_bar = self.parentWidget()
        window = title_bar.window()
        height = title_bar.height()
        if sys.platform == 'darwin' and window.isSystemButtonVisible():
            # Fluent positions the native controls separately from its hidden Qt buttons.
            native = window.systemTitleBarRect(title_bar.size())
            left = native.left()
            if self._show_motif() and native.center().x() < title_bar.width() / 2:
                left = max(native.right() + 1, title_bar.width() - 138)
        else:
            left = title_bar.minBtn.x()
            height = min(height, title_bar.minBtn.height())
        width = title_bar.width() - left
        self.setGeometry(left, 0, width, title_bar.height())
        # 角饰贴着按钮上缘，保持原画比例。
        self._motif_rect = QRectF(0, 0, width, min(height, width * 38 / 138))

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Type.Resize, QEvent.Type.Move):
            self._position()
        return super().eventFilter(watched, event)
