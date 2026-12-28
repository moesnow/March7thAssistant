"""总览和关于页共用的节日挂饰。横幅留在静态星轨中，吊线和挂饰一起摆动。"""
import math
from functools import lru_cache

from PySide6.QtCore import QRect, QRectF, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QColor, QImage, QPainter, QRegion, QTransform
from PySide6.QtWidgets import QAbstractButton

from app.common.holiday import holiday_image
from module.localization import tr
from utils.holiday import HolidayKey

from . import star_track, style


@lru_cache(maxsize=3)
def _ornament(holiday: HolidayKey, mode):
    return holiday_image(holiday, "ornament", mode, QImage)


def _smoothstep(t):
    return t * t * (3 - 2 * t)


def _highlighted(art, strength):
    # 与 Android 一致，只给挂饰叠加最多 24% 白色，保留原图的透明轮廓。
    image = art.copy()
    with QPainter(image) as painter:
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceAtop)
        painter.fillRect(art.rect(), QColor.fromRgbF(1, 1, 1, .24 * strength))
    return image


class HolidayOrnament(QAbstractButton):
    def __init__(self, parent):
        super().__init__(parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self._appearance = None
        self._art = None
        self._flash = QTimer(self, singleShot=True, interval=300)
        self._flash.timeout.connect(self.update)
        self._relight = QVariantAnimation(self, duration=90)
        self._relight.setStartValue(0.)
        self._relight.setEndValue(1.)
        self._relight.valueChanged.connect(self.update)
        self._held = False
        self.pressed.connect(self._brighten)
        self.released.connect(self._release)
        self._angle = self._start = 0.
        self.animation = QVariantAnimation(self)
        self.animation.setDuration(900)
        self.animation.setStartValue(0.)
        self.animation.setEndValue(1.)
        self.animation.valueChanged.connect(self._advance)
        self.clicked.connect(self._swing)
        self.hide()

    def place(self, holiday: HolidayKey | None, mode, fade_from):
        if holiday is None or star_track.holiday_banner(holiday, mode).isNull():
            self.hide()
            return
        art = _ornament(holiday, mode)
        if art.isNull():
            self.hide()
            return
        if self._appearance != (holiday, mode) or self._art is not art:
            self._reset()
            self._appearance = (holiday, mode)
            self._art = art
            self._lit = _highlighted(art, 1.)
        theme = holiday.definition
        self.setAccessibleName(tr(theme.ornament_label or theme.name))
        width = self.parentWidget().width()
        scale = star_track.banner_width(width, fade_from) / star_track.BANNER_WIDTH
        # 挂点跟随横幅右上角，两侧留出摆动空间。
        px, py = theme.pivot
        x, y = width - (star_track.BANNER_WIDTH - px) * scale, py * scale
        bounds = QRectF(x - 46 * scale, y - 2 * scale, 92 * scale, 80 * scale).toAlignedRect()
        self.setGeometry(bounds)
        self._anchor = QTransform.fromTranslate(x - bounds.x(), y - bounds.y()).scale(scale, scale)
        self._position()
        self.show()

    def hitButton(self, pos):
        return self.mask().contains(pos)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        # 挂饰摆离指针后原地松手，Qt 会取消按压，但不会发出 released。
        if event.button() == Qt.MouseButton.LeftButton and self._held:
            self._release()

    def _brighten(self):
        self._held = True
        # 淡出期间再按下，从当前亮度回升。快速松手或继续连点都不打断这段回升。
        if self._relight.state() == QVariantAnimation.State.Running:
            return
        strength = self._swingHighlight()
        if 0 < strength < 1 and style.animations_enabled():
            self._relightFrom = strength
            self._relight.start()

    def _release(self):
        # Qt 会在 isDown() 变为 False 后、发出 released 前重绘一次，保留这帧的高光。
        self._held = False
        self.update()

    def _swing(self):
        if not style.animations_enabled():
            self._reset()
            self._flash.start()
            self._position()
            return
        self._flash.stop()
        self._start = self._angle
        self.animation.stop()
        self.animation.start()
        self.update()

    def _advance(self, t):
        # 连点时从当前角度向另一侧摆，逐渐衰减并准确回零。
        impulse = -18 if self._start > 0 else 18
        self._angle = self._start * max(0, 1 - 8 * t) ** 2 + impulse * (1 - t) ** 2 * math.sin(4 * math.pi * t)
        self._position()

    def _position(self):
        self._transform = QTransform(self._anchor).rotate(self._angle)
        # 只有挂饰和吊线附近响应点击，给摆动预留的透明区域仍可点到后方控件。
        self.setMask(self._transform.map(QRegion(QRect(-28, 15, 56, 57)) | QRegion(QRect(-3, -1, 6, 20))))
        self.update()

    def _reset(self):
        self.setDown(False)
        self._held = False
        self._flash.stop()
        self._relight.stop()
        self.animation.stop()
        self._angle = self._start = 0.

    def hideEvent(self, event):
        if self._art is not None:
            self._reset()
            self._position()
        super().hideEvent(event)

    def _swingHighlight(self):
        if self.animation.state() == QVariantAnimation.State.Stopped:
            return 0.
        # 松手后先保持 300 ms，再随摆动平滑淡出。
        hold = self._flash.interval()
        elapsed = max(0, self.animation.currentTime() - hold)
        return 1 - _smoothstep(elapsed / (self.animation.duration() - hold))

    def _currentArt(self):
        if self._relight.state() == QVariantAnimation.State.Running:
            t = _smoothstep(self._relight.currentValue())
            strength = self._relightFrom + (1 - self._relightFrom) * t
        elif self._held or self._flash.isActive():
            return self._lit
        else:
            strength = self._swingHighlight()
        if strength == 0:
            # 首次按下也可能先重绘，再发出 pressed。
            return self._lit if self.isDown() else self._art
        return self._lit if strength == 1 else _highlighted(self._art, strength)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        painter.setTransform(self._transform)
        if self.hasFocus():
            painter.setPen(QColor("#fff2b8"))
            painter.drawEllipse(QRectF(-26, 17, 52, 52))
        painter.drawImage(QRectF(-30, -1, 60, 78), self._currentArt())
