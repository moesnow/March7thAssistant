"""复用图形后，缩放、主题和透明像素与原始绘制一致。"""
import numpy as np
import pytest
from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QRegion
from PySide6.QtWidgets import QWidget
from qfluentwidgets import FluentIcon

from app.common.design_tokens import EVERNIGHT_RED
from app.common.icon import UiIcon, paint_tinted_icon
from app.overview import star_track
from app.overview.ornament import HolidayOrnament
from utils.holiday import HolidayKey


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


@pytest.mark.parametrize("mode", ["light", "dark", "evernight"])
def test_christmas_art_retains_text_margin_and_falls_back_to_normal_track(qtbot, monkeypatch, tmp_path, mode):
    card = QWidget()
    qtbot.addWidget(card)
    card.resize(616, 196)
    button = HolidayOrnament(card)
    christmas = HolidayKey("christmas")

    def surface(holiday):
        image = render(616, 196, 1, lambda p: star_track.paint_star_track(
            p, QRectF(0, 0, 616, 196), mode, 510, fade_from=408, holiday=holiday))
        button.place(holiday, mode, 408)
        # 从父卡片绘制，保留带掩膜的挂饰在卡片中的位置，避免把系统窗口底色也画进来。
        with QPainter(image) as painter:
            card.render(painter, QPoint(), QRegion(), QWidget.RenderFlag.DrawChildren)
        return image

    plain = surface(None)
    decorated = surface(christmas)
    assert plain != decorated
    # 版本号一侧保持透明。窄窗也能看清右侧的主挂饰。
    assert decorated.copy(0, 0, 368, 196) == plain.copy(0, 0, 368, 196)
    # 双铃中心是镂空的，按整块金色区域的覆盖率检查。
    pixels = (decorated.pixelColor(x, y) for x in range(389, 421) for y in range(49, 78))
    assert sum(c.alpha() > 220 and c.red() > 190 and c.green() > 120 and c.red() > c.blue() + 20
               for c in pixels) > 250

    # 变体资源损坏时逐项取基础图。若基础图也不可用，只隐藏依赖它的图层和点击区。
    broken = tmp_path / "broken.webp"
    broken.write_bytes(b"broken")
    candidates = HolidayKey.candidates

    def damaged_images(key, role, selector):
        if key.variant == f"no_{role}":
            return (broken,)
        return (broken, *candidates(christmas, role, selector))

    monkeypatch.setattr(HolidayKey, "candidates", damaged_images)
    assert surface(HolidayKey("christmas", "damaged")) == decorated
    banner = surface(HolidayKey("christmas", "no_ornament"))
    assert banner != plain and banner != decorated and button.isHidden()
    assert surface(HolidayKey("christmas", "no_banner")) == plain
    assert button.isHidden()
