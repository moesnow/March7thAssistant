"""用 Windows 分层窗口一次提交完整的 Qt 画面和屏幕坐标，避免系统先搬动旧帧。"""
import ctypes
from contextlib import ExitStack, contextmanager
from ctypes import wintypes
from math import ceil

import win32con as wc
import win32gui as gui
from PySide6.QtCore import QCoreApplication, QEvent, QRect, Qt
from PySide6.QtGui import QImage, QPainter, QRegion

from .windows_resize_backdrop import capture_backdrop, paint_backdrop


class _BitmapInfoHeader(ctypes.Structure):
    _fields_ = [
        ('size', wintypes.DWORD), ('width', wintypes.LONG), ('height', wintypes.LONG),
        ('planes', wintypes.WORD), ('depth', wintypes.WORD), ('compression', wintypes.DWORD),
        ('image_size', wintypes.DWORD), ('x_ppm', wintypes.LONG), ('y_ppm', wintypes.LONG),
        ('colors', wintypes.DWORD), ('important', wintypes.DWORD),
    ]


_create_dib = ctypes.windll.gdi32.CreateDIBSection
_create_dib.argtypes = [wintypes.HDC, ctypes.POINTER(_BitmapInfoHeader), wintypes.UINT,
                        ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD]
_create_dib.restype = wintypes.HBITMAP


class LayerSurface:
    """Qt 直接画进 Windows 要显示的位图，连续拉宽或拉高时复用内存。"""

    def __init__(self, width, height):
        self.width = (width + 511) // 512 * 512
        self.height = (height + 127) // 128 * 128
        stride = self.width * 4
        header = _BitmapInfoHeader(ctypes.sizeof(_BitmapInfoHeader), self.width, -self.height, 1, 32)
        bits = ctypes.c_void_p()
        with ExitStack() as resources:
            bitmap = _create_dib(None, ctypes.byref(header), 0, ctypes.byref(bits), None, 0)
            if not bitmap:
                raise OSError("CreateDIBSection failed")
            resources.callback(gui.DeleteObject, bitmap)
            self.dc = gui.CreateCompatibleDC(0)
            resources.callback(gui.DeleteDC, self.dc)
            previous = gui.SelectObject(self.dc, bitmap)
            resources.callback(gui.SelectObject, self.dc, previous)
            self.memory = (ctypes.c_ubyte * (stride * self.height)).from_address(bits.value)
            self.image = QImage(self.memory, self.width, self.height, stride, QImage.Format.Format_ARGB32_Premultiplied)
            if self.image.isNull():
                raise MemoryError("Cannot create resize surface")
            self.resources = resources.pop_all()

    def close(self):
        self.image = self.memory = None
        self.resources.close()


@contextmanager
def _painted_frame(window):
    # 先画完这个宽度的脏区域。Qt 的像素缓冲只在 beginPaint/endPaint 之间有效。
    QCoreApplication.sendPostedEvents(window, QEvent.Type.UpdateRequest)
    store = window.backingStore()
    if store and store.size() == window.size():
        store.beginPaint(QRegion())
        try:
            image = store.paintDevice()
            if isinstance(image, QImage) and not image.isNull():
                yield image
                return
        finally:
            store.endPaint()
    yield window.grab().toImage()


class ResizeFrame:
    def __init__(self, window, edges):
        self.window = window
        self.hwnd = int(window.winId())
        self.left, self.top = gui.ClientToScreen(self.hwnd, (0, 0))
        self.right, self.bottom = gui.ClientToScreen(self.hwnd, gui.GetClientRect(self.hwnd)[2:])
        self.from_left = bool(edges & Qt.Edge.LeftEdge)
        self.from_top = bool(edges & Qt.Edge.TopEdge)
        scale = window.devicePixelRatioF()
        self.border = ceil(scale)
        self.corner = round(8 * scale)
        self.surface = self.backdrop = None
        flags = wc.WS_EX_LAYERED | wc.WS_EX_TRANSPARENT | wc.WS_EX_TOOLWINDOW | wc.WS_EX_NOACTIVATE
        self.layer = gui.CreateWindowEx(flags, 'STATIC', '', wc.WS_POPUP, 0, 0, 0, 0, self.hwnd, 0, 0, None)
        try:
            self.draw()
            gui.ShowWindow(self.layer, wc.SW_SHOWNOACTIVATE)
        except Exception:
            self.close()
            raise

    def draw(self):
        with _painted_frame(self.window) as image:
            if not self.layer:  # 完成待处理的重绘时，窗口可能已关闭或离开拖动状态。
                return
            width, height = image.width(), image.height()
            if not width or not height:
                raise RuntimeError("Window has no drawable frame")
            if self.backdrop is None:
                self.backdrop = capture_backdrop(self.window, self.hwnd, image)
            if self.surface is None or width > self.surface.width or height > self.surface.height:
                replacement = LayerSurface(width, height)
                if self.surface:
                    self.surface.close()
                self.surface = replacement
            area = QRect(0, 0, width, height)
            with QPainter(self.surface.image) as painter:
                painter.setClipRect(area)
                x = width - self.backdrop.width() if self.from_left else 0
                y = height - self.backdrop.height() if self.from_top else 0
                paint_backdrop(painter, self.backdrop, width, height, x, y)
                painter.drawImage(area, image, area)
                # 四角露出真实窗口的系统圆角；紧贴直边的内容仍随预览一次提交。
                painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
                for cx in (0, width - self.corner):
                    for cy in (0, height - self.corner):
                        painter.fillRect(cx, cy, self.corner, self.corner, Qt.GlobalColor.transparent)

        left = self.right - width if self.from_left else self.left
        top = self.bottom - height if self.from_top else self.top
        inset = min(self.border, (width - 1) // 2, (height - 1) // 2)
        gui.UpdateLayeredWindow(self.layer, 0, (left + inset, top + inset), (width - 2 * inset, height - 2 * inset),
                                self.surface.dc, (inset, inset), 0, (0, 0, 255, wc.AC_SRC_ALPHA), wc.ULW_ALPHA)

    def flush_window(self):
        # 松手时让真实窗口的最后一帧先上屏，再移除预览。
        self.window.repaint()
        ctypes.windll.dwmapi.DwmFlush()

    def close(self):
        layer, self.layer = self.layer, 0
        try:
            if gui.IsWindow(layer):
                gui.DestroyWindow(layer)
        finally:
            if self.surface:
                self.surface.close()
                self.surface = None
