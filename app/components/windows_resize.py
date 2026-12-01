"""拖动会移动 Windows 主窗口原点的边或角时，同时更新画面和屏幕位置。"""
from ctypes.wintypes import MSG

import win32api
import win32con as wc
import win32gui as gui
from PySide6.QtCore import QRect, QTimer, Qt

from module.logger import log

WM_DPICHANGED = 0x02E0
WINDOW_ERRORS = (OSError, gui.error, RuntimeError, MemoryError)
RESIZE_EDGES = {
    wc.HTLEFT: Qt.Edge.LeftEdge,
    wc.HTTOP: Qt.Edge.TopEdge,
    wc.HTTOPLEFT: Qt.Edge.TopEdge | Qt.Edge.LeftEdge,
    wc.HTBOTTOMLEFT: Qt.Edge.BottomEdge | Qt.Edge.LeftEdge,
    wc.HTTOPRIGHT: Qt.Edge.TopEdge | Qt.Edge.RightEdge,
}


class EdgeDrag:
    def __init__(self, window, hwnd, edges):
        from .windows_resize_frame import ResizeFrame

        self.window = window
        self.hwnd = hwnd
        self.edges = edges
        # Windows 发送逻辑主键消息，GetAsyncKeyState 查询的却是物理按键。
        self.primary_button = wc.VK_RBUTTON if win32api.GetSystemMetrics(wc.SM_SWAPBUTTON) else wc.VK_LBUTTON
        self.origin = window.geometry()
        self.start_x, self.start_y = win32api.GetCursorPos()
        self.scale = window.devicePixelRatioF()
        self.timer = QTimer(window)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self.update)
        self.frame = None
        try:
            self.frame = ResizeFrame(window, edges)
            self.timer.start(8)
            gui.SetCapture(hwnd)
        except Exception:
            self.timer.stop()
            self.timer.deleteLater()
            if self.frame:
                self.frame.close()
            raise

    def target_geometry(self, x, y):
        geometry = QRect(self.origin)
        if self.edges & (Qt.Edge.LeftEdge | Qt.Edge.RightEdge):
            delta = round((x - self.start_x) / self.scale)
            width = self.origin.width() + (-delta if self.edges & Qt.Edge.LeftEdge else delta)
            geometry.setWidth(max(self.window.minimumWidth(), min(self.window.maximumWidth(), width)))
            if self.edges & Qt.Edge.LeftEdge:
                geometry.moveRight(self.origin.right())
        if self.edges & (Qt.Edge.TopEdge | Qt.Edge.BottomEdge):
            delta = round((y - self.start_y) / self.scale)
            height = self.origin.height() + (-delta if self.edges & Qt.Edge.TopEdge else delta)
            geometry.setHeight(max(self.window.minimumHeight(), min(self.window.maximumHeight(), height)))
            if self.edges & Qt.Edge.TopEdge:
                geometry.moveBottom(self.origin.bottom())
        return geometry

    def update(self):
        if gui.GetCapture() != self.hwnd or win32api.GetAsyncKeyState(wc.VK_ESCAPE) < 0:
            self.finish(self.origin, cancelled=True)
            return
        target = self.target_geometry(*win32api.GetCursorPos())
        if win32api.GetAsyncKeyState(self.primary_button) >= 0:
            self.finish(target)
        elif target != self.window.geometry():
            self.window.setGeometry(target)
            # 改变几何尺寸可能同步触发取消拖动（例如切换显示器 DPI）。
            frame = self.frame
            if frame is not None:
                try:
                    frame.draw()
                except WINDOW_ERRORS as error:
                    log.warning(f"窗口缩放预览中断，继续调整实际窗口大小：{error}")
                    frame.close()
                    self.frame = None

    def finish(self, geometry=None, *, repaint=True, cancelled=False):
        self.window._edge_drag = None  # ReleaseCapture 会同步发出 WM_CAPTURECHANGED。
        self.timer.stop()
        self.timer.deleteLater()
        frame, self.frame = self.frame, None
        try:
            if gui.GetCapture() == self.hwnd:
                gui.ReleaseCapture()
            if geometry is not None and geometry != self.window.geometry():
                self.window.setGeometry(geometry)
            if frame and repaint:
                frame.flush_window()
        finally:
            if frame:
                frame.close()
            if self.edges == Qt.Edge.LeftEdge and hasattr(self.window, 'sidebar'):
                self.window.sidebar.endLeftResize(cancelled=cancelled)


def handle_resize_message(window, message):
    msg = MSG.from_address(int(message))
    drag = getattr(window, '_edge_drag', None)
    if drag is None:
        if msg.message == wc.WM_EXITSIZEMOVE and hasattr(window, 'sidebar'):
            # 预览创建失败时由系统接管，松手会走系统的结束消息。
            window.sidebar.endLeftResize()
        if msg.message != wc.WM_NCLBUTTONDOWN or msg.wParam not in RESIZE_EDGES:
            return False
        if hasattr(window, 'sidebar'):
            # 接管按下消息后 Qt 不会再收到非客户区点击，必须在记录起始边界前收尾动画。
            if msg.wParam == wc.HTLEFT:
                window.sidebar.beginLeftResize()
            else:
                window.sidebar.finishPendingSlide()
        try:
            window._edge_drag = EdgeDrag(window, msg.hWnd, RESIZE_EDGES[msg.wParam])
        except WINDOW_ERRORS as error:
            log.warning(f"无法创建窗口缩放预览，使用系统拖动：{error}")
            return False
        return True

    if msg.message == wc.WM_MOUSEMOVE:
        drag.update()
    elif msg.message == wc.WM_LBUTTONUP:
        drag.finish(drag.target_geometry(msg.pt.x, msg.pt.y))
    elif msg.message == wc.WM_KEYDOWN and msg.wParam == wc.VK_ESCAPE:
        drag.finish(drag.origin, cancelled=True)
    elif msg.message in (wc.WM_CANCELMODE, wc.WM_CAPTURECHANGED):
        drag.finish(drag.origin, cancelled=True)
        return False
    elif (msg.message in (wc.WM_DESTROY, WM_DPICHANGED)
          or (msg.message == wc.WM_SHOWWINDOW and not msg.wParam)
          or (msg.message == wc.WM_SIZE and msg.wParam == wc.SIZE_MINIMIZED)):
        drag.finish(repaint=False, cancelled=True)
        return False
    else:
        return False
    return True
