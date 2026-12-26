"""总览和关于页共用的圣诞挂饰。灯串留在静态星轨中，吊线和挂饰一起摆动。"""
import math
from functools import lru_cache

from PySide6.QtCore import QRect, QRectF, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QColor, QImage, QPainter, QRegion, QTransform
from PySide6.QtWidgets import QAbstractButton

from module.localization import tr

from . import star_track, style


@lru_cache(maxsize=3)
def _ornament(mode):
    return QImage(f"./assets/app/images/christmas/{mode}-ornament.webp")


class ChristmasOrnament(QAbstractButton):
    def __init__(self, parent):
        super().__init__(parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self._art = None
        self._flash = QTimer(self, singleShot=True, interval=100)
        self._flash.timeout.connect(self.update)
        self._angle = self._start = 0.
        self.animation = QVariantAnimation(self)
        self.animation.setDuration(900)
        self.animation.setStartValue(0.)
        self.animation.setEndValue(1.)
        self.animation.valueChanged.connect(self._advance)
        self.clicked.connect(self._swing)
        self.hide()

    def place(self, mode, fade_from):
        if mode is None or star_track._christmas_art(mode).isNull() or _ornament(mode).isNull():
            self.hide()
            return
        art = _ornament(mode)
        if self._art is not art:
            self._reset()
            self._art = art
            # 与 Android 一致，只给挂饰叠加 24% 白色，保留原图的透明轮廓。
            self._highlighted = art.copy()
            with QPainter(self._highlighted) as painter:
                painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceAtop)
                painter.fillRect(art.rect(), QColor.fromRgbF(1, 1, 1, .24))
        self.setAccessibleName(tr("摇一摇圣诞挂饰"))
        width = self.parentWidget().width()
        scale = star_track.christmas_width(width, fade_from) / 404
        # 404 宽的原画中，灯线在 (129.28, 32.55) 处接住挂饰。两侧留出摆动空间。
        x, y = width - (404 - 129.28) * scale, 32.55 * scale
        bounds = QRectF(x - 46 * scale, y - 2 * scale, 92 * scale, 80 * scale).toAlignedRect()
        self.setGeometry(bounds)
        self._anchor = QTransform.fromTranslate(x - bounds.x(), y - bounds.y()).scale(scale, scale)
        self._position()
        self.show()

    def hitButton(self, pos):
        return self.mask().contains(pos)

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
        self._flash.stop()
        self.animation.stop()
        self._angle = self._start = 0.

    def hideEvent(self, event):
        if self._flash.isActive() or self.animation.state() != QVariantAnimation.State.Stopped:
            self._reset()
            self._position()
        super().hideEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        painter.setTransform(self._transform)
        if self.hasFocus():
            painter.setPen(QColor("#fff2b8"))
            painter.drawEllipse(QRectF(-26, 17, 52, 52))
        art = self._highlighted if self.isDown() or self._flash.isActive() else self._art
        painter.drawImage(QRectF(-30, -1, 60, 78), art)
