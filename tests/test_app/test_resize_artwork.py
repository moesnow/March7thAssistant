"""复用图形后，缩放、主题和透明像素与原始绘制一致。"""
import numpy as np
import pytest
from PySide6.QtCore import QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from qfluentwidgets import FluentIcon

from app.common.design_tokens import EVERNIGHT_RED
from app.common.icon import UiIcon, paint_tinted_icon
from app.overview import star_track


def render(width, height, ratio, draw):
    image = QImage(round(width * ratio), round(height * ratio), QImage.Format.Format_ARGB32_Premultiplied)
    image.setDevicePixelRatio(ratio)
    image.fill(Qt.GlobalColor.transparent)
    with QPainter(image) as painter:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        draw(painter)
    return image


@pytest.mark.parametrize('symbol,color', [(FluentIcon.SEARCH, '#333333'), (UiIcon.GIFT, EVERNIGHT_RED)])
def test_tinted_icon_matches_fluent_at_multiple_scales(qapp, symbol, color):
    rect, tint = QRect(3, 2, 16, 16), QColor(color)
    for ratio in (1, 1.5, 2):
        expected = render(24, 24, ratio, lambda p: symbol.icon(color=tint).paint(p, rect))
        assert expected == render(24, 24, ratio, lambda p: paint_tinted_icon(symbol, p, rect, tint))


@pytest.mark.parametrize('mode,ratio', [('light', 1), ('dark', 1.5), ('evernight', 2)])
def test_star_track_moves_with_anchor_across_widths(qapp, mode, ratio):
    height, margin = 120, 68
    picture = star_track._track_picture(mode, height, margin)
    for width in (400, 450):
        center = width - margin
        rect = QRectF(0, 0, width, height)
        expected = render(width, height, ratio, lambda p: star_track._paint_shapes(p, rect, star_track.COLORS[mode], center))
        actual = render(width, height, ratio, lambda p: p.drawPicture(QPointF(center, 0), picture))
        # QPicture 平移后的抗锯齿边缘有少量舍入误差，比较预乘像素的各通道。
        diff = np.abs(np.frombuffer(actual.constBits(), np.uint8).astype(np.int16)
                      - np.frombuffer(expected.constBits(), np.uint8))
        assert diff.max() <= 4
        assert diff.mean() < 0.1
