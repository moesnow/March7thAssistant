"""在 Windows 侧栏动画期间，将页面的已合成画面留在原位。"""
import sys
from contextlib import ExitStack, contextmanager

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QGuiApplication, QRegion, QTransform

from module.logger import log

if sys.platform == 'win32':
    from ctypes import windll
    import win32con
    import win32gui


def _show_frame(resources, window):
    owner = int(window.winId())
    page = window.stackedWidget
    origin = page.mapTo(window, QPoint())
    scale = window.devicePixelRatioF()
    inset = round(origin.x() * scale)
    x, y = win32gui.ClientToScreen(owner, (0, 0))
    _, _, width, height = win32gui.GetClientRect(owner)
    x += inset
    width -= inset
    flags = (win32con.WS_EX_LAYERED | win32con.WS_EX_TOOLWINDOW |
             win32con.WS_EX_NOACTIVATE | win32con.WS_EX_TRANSPARENT)
    frame = win32gui.CreateWindowEx(flags, 'STATIC', '', win32con.WS_POPUP, x, y, width, height, owner, 0, 0, None)
    resources.callback(win32gui.DestroyWindow, frame)

    # 仅覆盖固定的页面和右上角窗口按钮。花饰和左上角标题始终由真实窗口绘制。
    shape = QRegion(QRect(origin, page.size()))
    caption = window.titleBar.minBtn.mapTo(window, QPoint()).x()
    shape |= QRegion(caption, 0, window.width() - caption, window.titleBar.height())
    shape -= QRegion(window.sidebar.button.geometry())
    shape.translate(-origin.x(), 0)
    region = QTransform.fromScale(scale, scale).map(shape).toHRGN()
    try:
        win32gui.SetWindowRgn(frame, region, False)
    except Exception:
        win32gui.DeleteObject(region)
        raise

    # Mica 的最终底色由桌面合成。整次开合只复制一次，反向播放也沿用这张图。
    with ExitStack() as copy:
        screen = win32gui.GetDC(0)
        copy.callback(win32gui.ReleaseDC, 0, screen)
        dc = win32gui.CreateCompatibleDC(screen)
        copy.callback(win32gui.DeleteDC, dc)
        bitmap = win32gui.CreateCompatibleBitmap(screen, width, height)
        copy.callback(win32gui.DeleteObject, bitmap)
        previous = win32gui.SelectObject(dc, bitmap)
        copy.callback(win32gui.SelectObject, dc, previous)
        capture_blt = 0x40000000
        win32gui.BitBlt(dc, 0, 0, width, height, screen, x, y, win32con.SRCCOPY | capture_blt)
        win32gui.UpdateLayeredWindow(frame, 0, (x, y), (width, height), dc,
                                     (0, 0), 0, (0, 0, 255, 0), win32con.ULW_OPAQUE)
    win32gui.ShowWindow(frame, win32con.SW_SHOWNOACTIVATE)
    windll.dwmapi.DwmFlush()


@contextmanager
def hold_sidebar_frame(window):
    """让临时图层一直覆盖到真实窗口的新尺寸已完成绘制。"""
    if (sys.platform != 'win32' or QGuiApplication.platformName() != 'windows' or
            not window.isVisible() or window.isMinimized() or
            window.testAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen) or
            win32gui.GetForegroundWindow() != int(window.winId())):
        yield
        return

    with ExitStack() as resources:
        try:
            _show_frame(resources, window)
        except (win32gui.error, OSError) as error:
            resources.close()
            log.debug(f'侧栏换尺寸时无法保留当前画面：{error}')
            yield
            return
        yield
        window.repaint()
        windll.gdi32.GdiFlush()
        windll.dwmapi.DwmFlush()
