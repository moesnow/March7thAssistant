"""Windows 主窗口左边缘拖动：一起显示新的窗口位置和该宽度的画面。"""
from ctypes.wintypes import MSG

import win32api
import win32con as wc
import win32gui as gui
from PySide6.QtCore import QRect, QTimer, Qt

from module.logger import log

WM_DPICHANGED = 0x02E0
WINDOW_ERRORS = (OSError, gui.error, RuntimeError, MemoryError)


class LeftEdgeDrag:
    def __init__(self, window, hwnd):
        from .windows_resize_frame import ResizeFrame

        self.window = window
        self.hwnd = hwnd
        self.origin = window.geometry()
        self.start_x = win32api.GetCursorPos()[0]
        self.scale = window.devicePixelRatioF()
        self.left = self.origin.left()
        self.timer = QTimer(window)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self.update)
        self.frame = None
        try:
            self.frame = ResizeFrame(window)
            self.timer.start(8)
            gui.SetCapture(hwnd)
        except Exception:
            self.timer.stop()
            self.timer.deleteLater()
            if self.frame:
                self.frame.close()
            raise

    def set_left(self, left):
        if left != self.left:
            self.left = left
            geometry = QRect(self.origin)
            geometry.setLeft(left)
            self.window.setGeometry(geometry)

    def target_left(self, cursor_x):
        delta = round((cursor_x - self.start_x) / self.scale)
        width = max(self.window.minimumWidth(), min(self.window.maximumWidth(), self.origin.width() - delta))
        return self.origin.right() + 1 - width

    def update(self):
        if gui.GetCapture() != self.hwnd or win32api.GetAsyncKeyState(wc.VK_ESCAPE) < 0:
            self.finish(self.origin.left())
            return
        target = self.target_left(win32api.GetCursorPos()[0])
        if win32api.GetAsyncKeyState(wc.VK_LBUTTON) >= 0:
            self.finish(target)
        elif target != self.left:
            self.set_left(target)
            # 改变几何尺寸可能同步触发取消拖动（例如切换显示器 DPI）。
            frame = self.frame
            if frame is not None:
                try:
                    frame.draw()
                except WINDOW_ERRORS as error:
                    log.warning(f"窗口缩放预览中断，继续调整实际窗口大小：{error}")
                    frame.close()
                    self.frame = None

    def finish(self, left=None, *, repaint=True):
        self.window._left_edge_drag = None  # ReleaseCapture 会同步发出 WM_CAPTURECHANGED。
        self.timer.stop()
        self.timer.deleteLater()
        frame, self.frame = self.frame, None
        try:
            if gui.GetCapture() == self.hwnd:
                gui.ReleaseCapture()
            if left is not None:
                self.set_left(left)
            if frame and repaint:
                frame.flush_window()
        finally:
            if frame:
                frame.close()


def handle_resize_message(window, message):
    msg = MSG.from_address(int(message))
    drag = getattr(window, '_left_edge_drag', None)
    if drag is None:
        if msg.message != wc.WM_NCLBUTTONDOWN or msg.wParam != wc.HTLEFT:
            return False
        try:
            window._left_edge_drag = LeftEdgeDrag(window, msg.hWnd)
        except WINDOW_ERRORS as error:
            log.warning(f"无法创建窗口缩放预览，使用系统拖动：{error}")
            return False
        return True

    if msg.message == wc.WM_MOUSEMOVE:
        drag.update()
    elif msg.message == wc.WM_LBUTTONUP:
        drag.finish(drag.target_left(msg.pt.x))
    elif msg.message == wc.WM_KEYDOWN and msg.wParam == wc.VK_ESCAPE:
        drag.finish(drag.origin.left())
    elif msg.message in (wc.WM_CANCELMODE, wc.WM_CAPTURECHANGED):
        drag.finish(drag.origin.left())
        return False
    elif (msg.message in (wc.WM_DESTROY, WM_DPICHANGED)
          or (msg.message == wc.WM_SHOWWINDOW and not msg.wParam)
          or (msg.message == wc.WM_SIZE and msg.wParam == wc.SIZE_MINIMIZED)):
        drag.finish(repaint=False)
        return False
    else:
        return False
    return True
