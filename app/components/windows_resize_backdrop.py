"""还原 Qt 透明区域下方的 Windows 材质，在一次拖动中复用。"""
import mss
import numpy as np
import win32gui as gui
from mss.exception import ScreenShotError
from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QImage
from qfluentwidgets import isDarkTheme


def _sample_grid(grid, hwnd, foreground, origin):
    height, width = foreground.shape[:2]
    ox, oy = origin
    rows, columns = grid.shape[:2]
    with mss.MSS() as capture:
        screen = capture.monitors[0]
        left, top = max(ox, screen['left']), max(oy, screen['top'])
        right = min(ox + width, screen['left'] + screen['width'])
        bottom = min(oy + height, screen['top'] + screen['height'])
        if left >= right or top >= bottom:
            return
        pixels = np.asarray(capture.grab((left, top, right, bottom)))

    for row, col in np.ndindex(rows, columns):
        for fx, fy in ((0.5, 0.5), (0.2, 0.25), (0.8, 0.75)):
            x, y = int((col + fx) * width / columns), int((row + fy) * height / rows)
            ax, ay = ox + x, oy + y
            if not (left <= ax < right and top <= ay < bottom and 6 <= x < width - 6 and 6 <= y < height - 6):
                continue
            pixel = foreground[y, x]
            alpha = int(pixel[3])
            # 按钮、文字或被别的窗口盖住的位置都不能代表背景。
            if alpha > 150 or np.any(foreground[y-1:y+2, x-1:x+2] != pixel):
                continue
            owner = gui.WindowFromPoint((ax, ay))
            if not owner or gui.GetAncestor(owner, 2) != hwnd:
                continue
            # Qt 缓冲是预乘 BGRA。根据桌面混合后的颜色反推出底色。
            visible = pixels[ay - top, ax - left, :3].astype(np.float32)
            color = (visible - pixel[:3]) * (255 / (255 - alpha))
            if color.min() >= -3 and color.max() <= 258:
                grid[row, col] = np.clip(color[::-1], 0, 255)
                break


def capture_backdrop(window, hwnd, image):
    fallback = window._darkBackgroundColor if isDarkTheme() else window._lightBackgroundColor
    if not window.isMicaEffectEnabled():
        solid = QImage(1, 1, QImage.Format.Format_RGB32)
        solid.fill(fallback)
        return solid

    image = image.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    width, height = image.width(), image.height()
    pixels = np.ndarray((height, width, 4), dtype=np.uint8, buffer=image.constBits(),
                        strides=(image.bytesPerLine(), 4, 1))
    columns, rows = max(2, (width + 79) // 80), max(2, (height + 79) // 80)
    grid = np.full((rows, columns, 3), np.nan, dtype=np.float32)
    try:
        _sample_grid(grid, hwnd, pixels, gui.ClientToScreen(hwnd, (0, 0)))
    except (ScreenShotError, gui.error):
        # 桌面捕获不可用时用 Fluent 的主题底色，仍可继续拖动。
        pass

    missing = ~np.isfinite(grid[:, :, 0])
    known = np.argwhere(~missing)
    if len(known):
        for point in np.argwhere(missing):
            distances = ((known - point) ** 2).sum(axis=1)
            nearest = np.argsort(distances)[:4]
            locations = known[nearest]
            grid[tuple(point)] = np.average(grid[locations[:, 0], locations[:, 1]], axis=0,
                                            weights=1 / distances[nearest])
    else:
        grid[:] = fallback.getRgb()[:3]

    colors = np.ascontiguousarray(np.rint(grid), dtype=np.uint8)
    small = QImage(colors.data, columns, rows, colors.strides[0], QImage.Format.Format_RGB888)
    return small.scaled(width, height, Qt.AspectRatioMode.IgnoreAspectRatio,
                        Qt.TransformationMode.SmoothTransformation).convertToFormat(QImage.Format.Format_RGB32)


def paint_backdrop(painter, image, width, height, x, y):
    if image.width() == image.height() == 1:
        painter.fillRect(0, 0, width, height, image.pixelColor(0, 0))
        return
    # 原材质留在原屏幕位置，新露出的边带延续最近一行/列，对角的交集延续角点。
    iw, ih = image.width(), image.height()
    extra_w, extra_h = width - iw, height - ih
    strip_x, source_x = (0, 0) if x > 0 else (iw, iw - 1)
    strip_y, source_y = (0, 0) if y > 0 else (ih, ih - 1)
    if extra_w > 0:
        painter.drawImage(QRect(strip_x, y, extra_w, ih), image, QRect(source_x, 0, 1, ih))
    if extra_h > 0:
        painter.drawImage(QRect(x, strip_y, iw, extra_h), image, QRect(0, source_y, iw, 1))
    if extra_w > 0 and extra_h > 0:
        painter.fillRect(strip_x, strip_y, extra_w, extra_h, image.pixelColor(source_x, source_y))
    painter.drawImage(x, y, image)
