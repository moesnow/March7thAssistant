"""暂时保留 Windows 已合成的画面，包括透明控件下的 Mica 材质。"""
import sys
from contextlib import ExitStack, contextmanager

from PySide6.QtCore import QEasingCurve, QEvent, QPoint, QRect, QSequentialAnimationGroup, Qt, QVariantAnimation
from PySide6.QtGui import QGuiApplication, QPainter, QPainterPath, QRegion, QTransform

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


def _create_layer(resources, owner):
    flags = (win32con.WS_EX_LAYERED | win32con.WS_EX_TOOLWINDOW |
             win32con.WS_EX_NOACTIVATE | win32con.WS_EX_TRANSPARENT)
    frame = win32gui.CreateWindowEx(flags, 'STATIC', '', win32con.WS_POPUP, 0, 0, 0, 0, owner, 0, 0, None)
    resources.callback(_destroy_frame, frame)
    return frame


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
    frame = _create_layer(resources, owner)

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
            yield True
            window.repaint()
            windll.gdi32.GdiFlush()
            windll.dwmapi.DwmFlush()
            if transition is not None and window._theme_transition is transition:
                transition.present()
        except BaseException:
            if transition is not None and window._theme_transition is transition:
                transition.close()
            raise


def _sidebar_layer(resources, window, caption):
    """一起提交标题、导航和花饰。标题与导航随左边缘移动，花饰只在原地旋转。"""
    from .windows_resize_frame import LayerSurface

    nav, title, flower = window.navigationInterface, window.titleBar, window.sidebar.button
    scale = window.devicePixelRatioF()
    owner = int(window.winId())
    x, y = win32gui.ClientToScreen(owner, (0, 0))
    # 分层窗口本身保持静止。若同时更新窗口位置和位图，桌面合成器仍可能短暂
    # 把新位图贴在旧位置，连已经补偿过坐标的花饰也会跟着跳一次。
    expanded = nav.panel.expandWidth
    page_left = round(expanded * scale)
    origin = x + round(nav.width() * scale) - page_left, y
    flower_x = x + round(flower.x() * scale) - origin[0]
    flower_y = round(flower.y() * scale)
    width = expanded + max(flower.width(), min(caption, title.sizeHint().width()))
    size = round(width * scale), round(window.height() * scale)
    surface = LayerSurface(*size)
    resources.callback(surface.close)
    layer = _create_layer(resources, owner)
    surface.image.setDevicePixelRatio(scale)
    top = title.height()

    def draw():
        # 原控件仍然接收点击，开合期间只在这一张位图里绘制它们。
        nav.setUpdatesEnabled(True)
        title.setUpdatesEnabled(True)
        flower.setUpdatesEnabled(True)
        try:
            surface.image.fill(Qt.GlobalColor.transparent)
            with QPainter(surface.image) as painter:
                painter.translate((page_left - round(nav.width() * scale)) / scale, 0)
                title.render(painter, QPoint(), QRegion(0, 0, title.minBtn.x(), top), title.RenderFlag.DrawChildren)
                nav.render(painter, QPoint(0, top), QRegion(0, top, nav.width(), nav.height() - top),
                           nav.RenderFlag.DrawChildren)
                painter.resetTransform()
                painter.translate(flower_x / scale, flower_y / scale)
                flower.render(painter, QPoint(), QRegion(), flower.RenderFlag.DrawChildren)
        finally:
            flower.setUpdatesEnabled(False)
            title.setUpdatesEnabled(False)
            nav.setUpdatesEnabled(False)
        win32gui.UpdateLayeredWindow(layer, 0, origin, size, surface.dc, (0, 0), 0,
                                     (0, 0, 255, win32con.AC_SRC_ALPHA), win32con.ULW_ALPHA)

    draw()
    win32gui.ShowWindow(layer, win32con.SW_SHOWNOACTIVATE)
    # 等首帧提交后再清掉原窗口的标题和导航，避免交接时短暂露出空白背景。
    windll.dwmapi.DwmFlush()
    return draw


@contextmanager
def hold_sidebar_frame(window):
    page, nav, title = window.stackedWidget, window.navigationInterface, window.titleBar
    flower = window.sidebar.button
    if not all(widget.updatesEnabled() for widget in (page, nav, title, flower)):
        yield
        return
    # 主题过渡会在窗口移动时撤下；先完成它，避免连同本次固定页面的快照一起撤下。
    transition = getattr(window, '_theme_transition', None)
    if transition is not None:
        transition.close()
        windll.dwmapi.DwmFlush()

    shape = QRegion(QRect(page.mapTo(window, QPoint()), page.size()))
    caption = title.minBtn.mapTo(window, QPoint()).x()
    shape |= QRegion(caption, 0, window.width() - caption, title.height())
    # 固定快照里排除旧花瓣，圆角外的页面底色仍保留。
    button = QPainterPath()
    button.addRoundedRect(flower.geometry(), 10, 10)
    shape -= QRegion(button.toFillPolygon().toPolygon())

    # 先恢复真实控件并等待最终画面上屏，再撤下移动图层。
    with ExitStack() as layer, hold_window_frame(window, shape) as held, ExitStack() as updates:
        if not held:
            yield
            return

        from .windows_resize import WINDOW_ERRORS
        for widget in (page, title, nav, flower):
            updates.callback(widget.setUpdatesEnabled, True)
        try:
            # 平移绘制时，Qt 图形效果仍可能按原位置裁剪，导致标题图标消失或花饰移位。
            # 开合期间直接绘制控件，退出图层时恢复图标晃动和花饰淡入淡出。
            for effect in (title.iconLabel.graphicsEffect(), window.sidebar.opacity):
                if effect is not None and effect.isEnabled():
                    updates.callback(effect.setEnabled, True)
                    effect.setEnabled(False)
            draw = _sidebar_layer(layer, window, caption)
            page.setUpdatesEnabled(False)
            window.repaint()
        except WINDOW_ERRORS as error:
            updates.close()
            layer.close()
            log.debug(f'无法创建侧栏动画图层：{error}')
            yield
            return

        def present():
            nonlocal draw
            if draw is None:
                return
            try:
                draw()
            except WINDOW_ERRORS as error:
                draw = None
                updates.close()
                layer.close()
                log.debug(f'侧栏动画图层已停用，继续绘制实际窗口：{error}')

        yield present
