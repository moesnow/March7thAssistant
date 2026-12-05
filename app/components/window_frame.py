"""暂时保留 Windows 已合成的画面，包括透明控件下的 Mica 材质。"""
import sys
from contextlib import ExitStack, contextmanager

from PySide6.QtCore import QEasingCurve, QEvent, QPoint, QRect, QSequentialAnimationGroup, Qt, QVariantAnimation
from PySide6.QtGui import QGuiApplication, QRegion, QTransform

from module.logger import log

if sys.platform == 'win32':
    from ctypes import windll
    import win32api
    import win32con
    import win32gui


def _destroy_frame(frame):
    # 所属主窗口可能已先被 Windows 销毁。
    if win32gui.IsWindow(frame):
        win32gui.DestroyWindow(frame)


def _show_frame(resources, window, shape):
    owner = int(window.winId())
    x, y = win32gui.ClientToScreen(owner, (0, 0))
    _, _, width, height = win32gui.GetClientRect(owner)
    if shape is None:
        # 同时保留 DWM 绘制的边框和投影。裁到虚拟桌面，支持负坐标及跨屏窗口。
        margin = 0 if window.isMaximized() or window.isFullScreen() else round(96 * window.devicePixelRatioF())
        desktop = QRect(*(win32api.GetSystemMetrics(metric) for metric in (
            win32con.SM_XVIRTUALSCREEN, win32con.SM_YVIRTUALSCREEN,
            win32con.SM_CXVIRTUALSCREEN, win32con.SM_CYVIRTUALSCREEN)))
        bounds = QRect(x, y, width, height).adjusted(-margin, -margin, margin, margin).intersected(desktop)
        if bounds.isEmpty():
            raise OSError('窗口不在可见桌面内')
        x, y, width, height = bounds.getRect()
    else:
        scale = window.devicePixelRatioF()
        shape = QTransform.fromScale(scale, scale).map(shape)
        bounds = shape.boundingRect()
        x, y = x + bounds.x(), y + bounds.y()
        width, height = bounds.width(), bounds.height()
        shape.translate(-bounds.topLeft())
    flags = (win32con.WS_EX_LAYERED | win32con.WS_EX_TOOLWINDOW |
             win32con.WS_EX_NOACTIVATE | win32con.WS_EX_TRANSPARENT)
    frame = win32gui.CreateWindowEx(flags, 'STATIC', '', win32con.WS_POPUP, x, y, width, height, owner, 0, 0, None)
    resources.callback(_destroy_frame, frame)

    if shape is not None:
        region = shape.toHRGN()
        try:
            win32gui.SetWindowRgn(frame, region, False)
        except Exception:
            win32gui.DeleteObject(region)
            raise

    # 整次过渡复用这一张位图，每一帧只改变统一的不透明度。
    screen = win32gui.GetDC(0)
    try:
        dc = win32gui.CreateCompatibleDC(screen)
        resources.callback(win32gui.DeleteDC, dc)
        bitmap = win32gui.CreateCompatibleBitmap(screen, width, height)
        resources.callback(win32gui.DeleteObject, bitmap)
        previous = win32gui.SelectObject(dc, bitmap)
        resources.callback(win32gui.SelectObject, dc, previous)
        capture_blt = 0x40000000
        win32gui.BitBlt(dc, 0, 0, width, height, screen, x, y, win32con.SRCCOPY | capture_blt)
    finally:
        win32gui.ReleaseDC(0, screen)

    def set_opacity(alpha):
        win32gui.UpdateLayeredWindow(frame, 0, (x, y), (width, height), dc,
                                     (0, 0), 0, (0, 0, alpha, 0), win32con.ULW_ALPHA)

    set_opacity(255)
    win32gui.ShowWindow(frame, win32con.SW_SHOWNOACTIVATE)
    windll.dwmapi.DwmFlush()
    return set_opacity


class _FrameTransition(QSequentialAnimationGroup):
    """等新画面提交后淡出快照；移动、隐藏或再次切换时撤下旧图层。"""

    def __init__(self, window, resources, set_opacity, settle_ms, fade_ms, palette_changed):
        super().__init__(window)
        self.resources = resources
        self.set_opacity = set_opacity
        self.waiting_for_palette = palette_changed
        self.pending_brand = None
        previous = getattr(window, '_theme_transition', None)
        if previous is not None:
            # 连续切换时，把尚未发布的任务栏更新交给新画面。
            self.pending_brand, previous.pending_brand = previous.pending_brand, None
            previous.close()
        window._theme_transition = self
        self.destroyed.connect(lambda: resources.close())
        if settle_ms:
            self.addPause(settle_ms)
        if fade_ms:
            fade = QVariantAnimation()
            fade.setDuration(fade_ms)
            fade.setStartValue(255)
            fade.setEndValue(0)
            fade.setEasingCurve(QEasingCurve.Type.InOutSine)
            fade.valueChanged.connect(self._fade)
            self.addAnimation(fade)
        self.finished.connect(self.close)
        window.installEventFilter(self)

    def _fade(self, alpha):
        try:
            self.set_opacity(alpha)
        except (win32gui.error, OSError) as error:
            log.debug(f'无法继续窗口主题过渡：{error}')
            self.close()
            return
        if self.waiting_for_palette and alpha <= 127:
            self.publish_brand()

    def publish_brand(self):
        self.waiting_for_palette = False
        update, self.pending_brand = self.pending_brand, None
        if update is not None:
            update()

    def present(self):
        if not self.waiting_for_palette:
            self.publish_brand()
        if self.animationCount():
            self.start()
        else:
            self.close()

    def close(self):
        window = self.parent()
        if window._theme_transition is not self:
            return
        self.stop()
        window.removeEventFilter(self)
        window._theme_transition = None
        self.resources.close()
        self.publish_brand()
        self.deleteLater()

    def eventFilter(self, window, event):
        if event.type() in (QEvent.Type.Move, QEvent.Type.Resize, QEvent.Type.Hide, QEvent.Type.WindowDeactivate,
                            QEvent.Type.DevicePixelRatioChange):
            self.close()
        return False


def publish_brand_with_theme(window, update):
    """明暗快照覆盖窗口时，在新主题占主导的那一帧更新系统图标和标题。"""
    transition = getattr(window, '_theme_transition', None)
    if transition is None:
        update()
    else:
        transition.pending_brand = update
        if not transition.waiting_for_palette:
            transition.publish_brand()


@contextmanager
def hold_window_frame(window, shape=None, *, settle_ms=0, fade_ms=0, palette_changed=False):
    """保留指定区域（默认包括窗外阴影），直到真实窗口的新画面提交给桌面。"""
    if (sys.platform != 'win32' or QGuiApplication.platformName() != 'windows' or
            not window.isVisible() or window.isMinimized() or
            window.testAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen) or
            win32gui.GetForegroundWindow() != int(window.winId())):
        yield
        return

    with ExitStack() as resources:
        try:
            set_opacity = _show_frame(resources, window, shape)
        except (win32gui.error, OSError) as error:
            resources.close()
            log.debug(f'无法保留窗口当前画面：{error}')
            yield
            return
        # 快速切换时先拍下屏幕上已经混合的画面，再撤下上一层，避免旧动画透出来。
        transition = None
        if settle_ms or fade_ms or getattr(window, '_theme_transition', None) is not None:
            transition = _FrameTransition(window, resources.pop_all(), set_opacity, settle_ms, fade_ms, palette_changed)
        try:
            yield
            window.repaint()
            windll.gdi32.GdiFlush()
            windll.dwmapi.DwmFlush()
            if transition is not None and window._theme_transition is transition:
                transition.present()
        except BaseException:
            if transition is not None and window._theme_transition is transition:
                transition.close()
            raise


def hold_sidebar_frame(window):
    # 仅覆盖固定的页面和右上角窗口按钮，侧栏花饰始终由真实窗口绘制。
    page = window.stackedWidget
    shape = QRegion(QRect(page.mapTo(window, QPoint()), page.size()))
    caption = window.titleBar.minBtn.mapTo(window, QPoint()).x()
    shape |= QRegion(caption, 0, window.width() - caption, window.titleBar.height())
    shape -= QRegion(window.sidebar.button.geometry())
    return hold_window_frame(window, shape)
