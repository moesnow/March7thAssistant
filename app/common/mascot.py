"""桌面插画。QPixmap 请在 GUI 线程中加载。"""
import math
from enum import Enum
from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QPainter, QPixmap, QPixmapCache
from PySide6.QtWidgets import QLabel

from app.common.accent import is_evernight
from app.common.holiday import current_holiday_key, holiday_clock, holiday_image
from utils.holiday import HolidayKey


class Mascot(str, Enum):
    FULL = "chibi_full"
    TYPING = "chibi_typing"
    WAVE = "chibi_wave"
    LOST = "chibi_lost"
    OK = "chibi_ok"
    CAMERA = "chibi_camera"
    GIFT = "chibi_gift"
    SERIOUS = "chibi_serious"
    SEARCH = "chibi_search"
    VIEWFINDER = "chibi_viewfinder"
    CLOUD = "chibi_cloud"
    DIZZY = "chibi_dizzy"
    LATER = "chibi_later"
    STAMP = "chibi_stamp"
    STARTLED = "chibi_startled"
    BOX = "chibi_box"


_ROOT = "./assets/app/images/mascot"
# 相对实际插画宽度的左上角、帽宽，以及绕帽子中心顺时针旋转的角度。
# 半身和全身 OK 是不同的原图。长夜缺少的动作也按最终回退的原图来选。
_HATS = {
    "chibi_full": (.01, -.11, .61, 0),
    "chibi_typing": (.18, -.055, .394, 2),
    "chibi_wave": (.057, -.095, .54, 2),
    "chibi_lost": (.035, -.09, .54, 0),
    "chibi_ok": (.09, -.055, .45, 2),
    "overview/chibi_ok": (.065, -.08, .52, 2),
    "chibi_camera": (.035, -.09, .55, 3),
    "chibi_gift": (.042, -.052, .445, -3),
    "chibi_serious": (.015, -.095, .565, 2),
    "chibi_search": (.055, -.045, .54, 3),
    "chibi_viewfinder": (.045, -.08, .54, 2),
    "chibi_cloud": (.075, -.07, .47, 0),
    "chibi_dizzy": (.018, .181, .402, -4),
    "chibi_later": (.04, -.09, .55, 0),
    "chibi_stamp": (.02, .15, .44, 1),
    "chibi_startled": (.13, .015, .47, 2),
    "chibi_box": (.012, .115, .46, -4),
    "evernight/chibi_full": (.015, -.064, .60, -2),
    "evernight/chibi_typing": (.199, -.041, .432, -4),
    "evernight/chibi_wave": (.034, .163, .407, -1),
    "evernight/chibi_lost": (.02, -.05, .48, -3),
    "evernight/chibi_ok": (.14, -.065, .45, -3),
    "evernight/overview/chibi_ok": (.075, -.044, .42, -3),
    "evernight/chibi_camera": (.012, -.078, .61, -2),
    "evernight/chibi_gift": (.014, -.069, .595, -3),
    "evernight/chibi_serious": (.01, -.07, .61, -2),
    "evernight/chibi_search": (.012, -.075, .61, -2),
    "evernight/chibi_later": (.03, -.067, .62, -1),
    "evernight/chibi_stamp": (.02, -.068, .60, -3),
    "evernight/chibi_startled": (.024, -.075, .61, -1),
    "evernight/chibi_box": (.012, -.055, .61, -1),
}


def mascot_path(pose: Mascot, *, evernight: bool = False, overview: bool = False) -> str:
    root = _ROOT
    filename = f"{pose.value}.webp"
    # 先确定默认主题的原图。同一张三月七在所有场景共用同一张长夜月。
    if overview and Path(root, "overview", filename).is_file():
        filename = f"overview/{filename}"
    if evernight and Path(root, "evernight", filename).is_file():
        return f"{root}/evernight/{filename}"
    return f"{root}/{filename}"


def with_mascot_hat(pixmap: QPixmap, path: str, key: HolidayKey, *, expand=False) -> QPixmap:
    """总览向上扩出帽尖的空间，固定布局的插画则在原框内按鞋底对齐。"""
    pose = path.removeprefix(_ROOT + "/").removesuffix(".webp")
    placement = _HATS.get(pose)
    if pixmap.isNull() or not placement:
        return pixmap
    hat = holiday_image(key, "headwear", "evernight" if pose.startswith("evernight/") else "default")
    if hat.isNull():
        return pixmap
    u, v, size, angle = placement
    width = pixmap.width()
    w = width * size
    h = w * hat.height() / hat.width()
    top = max(0, math.ceil(-v * width + w * abs(math.sin(math.radians(angle))) / 2))
    result = QPixmap(width, pixmap.height() + (top if expand else 0))
    result.fill(Qt.GlobalColor.transparent)
    with QPainter(result) as painter:
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        scale = result.height() / (pixmap.height() + top)
        painter.translate((1 - scale) * width / 2, top * scale)
        painter.scale(scale, scale)
        painter.drawPixmap(0, 0, pixmap)
        painter.translate(u * width + w / 2, v * width + h / 2)
        painter.rotate(angle)
        painter.drawPixmap(QRectF(-w / 2, -h / 2, w, h), hat, QRectF(hat.rect()))
    return result


def load_mascot(pose: Mascot, height: int, dpr: float = 1.0, *, evernight: bool = False,
                overview: bool = False) -> QPixmap:
    path = mascot_path(pose, evernight=evernight, overview=overview)
    if height <= 0 or dpr <= 0:
        return QPixmap()
    holiday = current_holiday_key()
    key = f"mascot:{Path(path).absolute()}:{height}:{dpr}:{holiday}"
    cached = QPixmapCache.find(key)
    if cached is not None:
        return cached
    pixmap = QPixmap(path)
    if not pixmap.isNull():
        if holiday:
            pixmap = with_mascot_hat(pixmap, path, holiday)
        pixmap = pixmap.scaledToHeight(max(1, round(height * dpr)), Qt.SmoothTransformation)
        pixmap.setDevicePixelRatio(dpr)
        QPixmapCache.insert(key, pixmap)
    return pixmap


class MascotLabel(QLabel):
    """空页面和对话框只刷新插画，保留当前输入、滚动位置和按钮。"""

    def __init__(self, pose: Mascot, height: int, parent):
        super().__init__(parent)
        self._pose = pose
        self._height = height
        holiday_clock().changed.connect(self.refresh)

    def refresh(self):
        self.setPixmap(load_mascot(self._pose, self._height, self.devicePixelRatioF(), evernight=is_evernight()))
