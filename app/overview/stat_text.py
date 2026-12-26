"""状态卡的可选小字绘制。保留原标签的布局、省略、提示和无障碍文本。"""
import logging
from math import floor
import re

from PySide6.QtCore import QEvent, QObject, QPointF, Qt
from PySide6.QtGui import QFont, QFontMetricsF, QImage, QPainter


def _curve(power):
    # 只调字形覆盖率，保留半覆盖处的笔画边界，不对背景或整张卡片做锐化。
    return bytes(round(255 * a ** power / (a ** power + (255 - a) ** power)) for a in range(256))


_CURVES = {"soft": _curve(1.55), "crisp": _curve(3.2)}
_HAN = re.compile(r"[\u4e00-\u9fff]{1,48}")


def _snap(value):
    return floor(value + .5)


def _render(text, font, color, mode, scale, width, height, left, center):
    """在物理像素上生成透明文字层。空间不足交还 QLabel，不挤压或截掉笔画。"""
    if width <= 0 or height <= 0 or width * height > 256_000:
        return None
    font = QFont(font)
    if mode == "crisp":
        font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    metrics = QFontMetricsF(font)
    if metrics.horizontalAdvance(text) * scale > width + 1 or any(not metrics.inFontUcs4(ord(ch)) for ch in text):
        return None
    pad = 4
    mask = QImage(width + 2 * pad, height + 2 * pad, QImage.Format.Format_Alpha8)
    mask.fill(0)
    mask.setDevicePixelRatio(scale)
    y = pad + _snap(center + (metrics.ascent() - metrics.descent()) * scale / 2)
    with QPainter(mask) as painter:
        painter.setFont(font)
        painter.setPen(Qt.GlobalColor.white)
        for i, char in enumerate(text):
            # 对齐每个字的绝对起点，避免累加取整后的字宽造成整行漂移。
            x = pad + _snap(left + metrics.horizontalAdvance(text, i) * scale)
            painter.drawText(QPointF(x / scale, y / scale), char)

    # 以最终覆盖率检查边缘。左右有一个像素的外伸时，只在整行放得下时平移。
    import numpy as np
    alpha = np.ndarray((mask.height(), mask.width()), dtype=np.uint8, buffer=mask.bits(),
                       strides=(mask.bytesPerLine(), 1))
    alpha[:] = np.frombuffer(_CURVES[mode], dtype=np.uint8)[alpha]
    rows, columns = np.nonzero(alpha)
    if not rows.size or rows.min() < pad or rows.max() >= pad + height:
        return None
    start = max(pad, int(columns.max()) + 1 - width)
    start = min(start, int(columns.min()))
    if abs(start - pad) > 1 or columns.max() >= start + width:
        return None
    del alpha
    mask.setDevicePixelRatio(1)
    image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(color)
    image.setAlphaChannel(mask.copy(start, pad, width, height))
    image.setDevicePixelRatio(scale)
    return image


class StatText(QObject):
    """每个标签只保留当前一行。原生模式不安装事件过滤器。"""
    def __init__(self, label):
        super().__init__(label)
        self._mode = "native"
        self._key = self._image = None

    def setMode(self, mode):
        if mode == self._mode:
            return
        label = self.parent()
        if self._mode == "native":
            label.installEventFilter(self)
        elif mode == "native":
            label.removeEventFilter(self)
        self._mode = mode
        self._key = self._image = None
        label.update()

    def eventFilter(self, label, event):
        if event.type() != QEvent.Type.Paint:
            return False
        text = label.text()
        if not _HAN.fullmatch(text) or not label.isEnabled() or label.isRightToLeft() or label.hasSelectedText():
            return False
        with QPainter(label) as painter:
            transform = painter.deviceTransform()
            scale = transform.m11()
            if transform.isRotating() or scale != transform.m22() or not 0 < scale <= 4:
                return False
            rect = transform.mapRect(label.contentsRect().toRectF())
            x, y = _snap(rect.left()), _snap(rect.top())
            color = label.palette().color(label.foregroundRole())
            key = (text, label.font(), color, self._mode, scale, _snap(rect.right()) - x,
                   _snap(rect.bottom()) - y, rect.left() - x, rect.center().y() - y)
            if self._key != key:
                try:
                    self._image = _render(*key)
                except Exception:
                    logging.getLogger("March7thAssistant").warning("总览小字绘制失败，改用原生显示", exc_info=True)
                    self._image = None
                self._key = key
            if self._image is None:
                return False
            painter.drawImage(QPointF((x - transform.dx()) / scale, (y - transform.dy()) / scale), self._image)
            return True
