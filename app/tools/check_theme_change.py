from contextlib import contextmanager
import sys

from qfluentwidgets import setTheme, Theme, qconfig
from PySide6.QtCore import QObject, QThread, Qt, Signal, Slot
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
import darkdetect
from app.common.accent import default_accent_color, is_evernight, set_accent_color
from app.components.window_frame import hold_window_frame
from app.overview.style import animations_enabled
from module.config import cfg

# 自动模式交还给系统（Unknown），其余偏好固定 Qt 配色。
_QT_COLOR_SCHEMES = {'light': Qt.ColorScheme.Light, 'dark': Qt.ColorScheme.Dark,
                     'evernight': Qt.ColorScheme.Dark}


def current_theme_preference(window):
    if window is not None and window._evernight.selected:
        return 'evernight'
    preference = cfg.get_value('ui_theme', 'auto')
    return 'auto' if preference == 'evernight' else preference


def resolve_theme(window):
    preference = current_theme_preference(window)
    theme = {'light': Theme.LIGHT, 'dark': Theme.DARK, 'evernight': Theme.DARK}.get(preference)
    if theme is None:
        return Theme.DARK if darkdetect.isDark() else Theme.LIGHT
    return theme


@contextmanager
def _hold_theme_frame(window, palette_changed):
    if (window is None or not window.isVisible() or window.isMinimized()
            or not window.updatesEnabled()):
        yield
        return

    # 切换明暗时 Mica 会继续渐变约 200 毫秒；只换长夜装扮时可以立即开始淡出。
    settle_ms = 250 if palette_changed and window.isMicaEffectEnabled() else 0
    fade_ms = 180 if animations_enabled() else 0
    with hold_window_frame(window, settle_ms=settle_ms, fade_ms=fade_ms, palette_changed=palette_changed):
        window.setUpdatesEnabled(False)
        try:
            yield
        finally:
            window.backgroundColorAni.stop()
            window.setBackgroundColor(window._normalBackgroundColor())
            window.setUpdatesEnabled(True)


def applyTheme(window, theme=None, *, on_palette_unchanged=None):
    """Apply the current theme preference, following the system in auto mode."""
    preference = current_theme_preference(window)
    scheme = None
    if theme is not None:
        if preference != 'auto':
            return
    else:
        # 系统切换深浅色时，Qt 会把所有窗口的 Mica 深色标记和调色板改成系统配色，
        # 而 qfluentwidgets 主题没变就不会重设 Mica。固定主题时要让 Qt 不再跟随系统。
        scheme = _QT_COLOR_SCHEMES.get(preference, Qt.ColorScheme.Unknown)
        theme = {'light': Theme.LIGHT, 'dark': Theme.DARK, 'evernight': Theme.DARK}.get(preference)
        if theme is None:
            theme = Theme.DARK if darkdetect.isDark() else Theme.LIGHT
    # setTheme() 会刷新全部控件的样式，即使传入的主题没有变化。
    changed = theme != qconfig.theme
    with _hold_theme_frame(window if changed or on_palette_unchanged else None, changed):
        if changed:
            if window is None and not is_evernight():
                set_accent_color(default_accent_color(dark=theme == Theme.DARK), refresh_styles=False)
            is_minimized_to_tray = hasattr(window, 'tray_icon') and not window.isVisible() and window.tray_icon.isVisible()
            setTheme(theme, lazy=not is_minimized_to_tray)
        elif on_palette_unchanged:
            # 深色与长夜共用 Fluent 调色板，装扮也要在同一次过渡内更新。
            on_palette_unchanged()
        # Qt 可立即改变原生背景，等 Fluent 的文字和装饰都切换完再应用。
        if scheme is not None and (app := QApplication.instance()) is not None:
            app.styleHints().setColorScheme(scheme)
    # Refresh Mica after the light-to-dark transition (PyQt-Frameless-Window #158).
    if changed and window is not None and window.isMicaEffectEnabled():
        QTimer.singleShot(500, window, lambda: window.setMicaEffectEnabled(True))


class SystemThemeListener(QThread):
    """系统主题监听线程

    darkdetect.listener() 是阻塞调用，会一直运行监听系统主题变化，
    需要在单独的线程中运行。
    """
    systemThemeChanged = Signal(Theme)  # 系统主题变化信号
    initCompleted = Signal(bool)  # 初始化完成信号，参数表示是否支持

    def __init__(self, parent=None):
        super().__init__(parent=parent)
        self._isSupported = False
        self._stopFlag = False

    def run(self):
        try:
            # darkdetect.listener() 是阻塞调用
            # 如果平台不支持会抛出 NotImplementedError
            # 如果支持则会一直阻塞运行
            self._isSupported = True
            self.initCompleted.emit(True)

            # 这个调用会阻塞，直到线程被终止
            darkdetect.listener(self._onThemeChanged)
        except NotImplementedError as e:
            self._isSupported = False
            self.initCompleted.emit(False)
        except Exception as e:
            self._isSupported = False
            self.initCompleted.emit(False)

    def _onThemeChanged(self, theme: str):
        """系统主题变化回调"""
        if self._stopFlag:
            return

        new_theme = Theme.DARK if theme.lower() == "dark" else Theme.LIGHT

        # 避免重复触发
        if new_theme == qconfig.theme:
            return

        self.systemThemeChanged.emit(new_theme)

    def stop(self):
        """停止监听线程"""
        self._stopFlag = True
        # darkdetect.listener 无法被中断，只能等待或强制终止
        if self.isRunning():
            self.terminate()  # 强制终止线程
            self.wait(500)  # 等待最多500ms


class QtThemeListener(QObject):
    """通过 Qt 原生 QStyleHints.colorSchemeChanged 监听系统深浅色切换（macOS）。

    macOS 下 darkdetect.listener() 会派生子 Python 进程（_mac_detect._listen_child），
    通过 QThread.terminate() 强杀线程不仅会让该子进程变成孤儿进程泄露，还会通过
    pthread_cancel 破坏 CPython 线程状态。Qt 6 在 macOS 上本身通过
    NSApplication.effectiveAppearance KVO 监听系统外观变化，无需额外线程或子进程。
    """
    systemThemeChanged = Signal(Theme)

    def __init__(self, parent=None):
        super().__init__(parent=parent)
        self._stopFlag = False
        app = QApplication.instance()
        self._styleHints = app.styleHints() if app is not None else None
        if self._styleHints is not None:
            self._styleHints.colorSchemeChanged.connect(
                self._onColorSchemeChanged, Qt.ConnectionType.QueuedConnection
            )

    @Slot(Qt.ColorScheme)
    def _onColorSchemeChanged(self, scheme):
        if self._stopFlag:
            return
        if scheme == Qt.ColorScheme.Dark:
            new_theme = Theme.DARK
        elif scheme == Qt.ColorScheme.Light:
            new_theme = Theme.LIGHT
        else:
            return
        if new_theme == qconfig.theme:
            return
        self.systemThemeChanged.emit(new_theme)

    def stop(self):
        """停止监听"""
        self._stopFlag = True
        if self._styleHints is not None:
            try:
                self._styleHints.colorSchemeChanged.disconnect(self._onColorSchemeChanged)
            except (RuntimeError, TypeError):
                pass
            self._styleHints = None


def checkThemeChange(self):
    """初始化系统主题监听

    在 MainWindow 中调用，self 是 MainWindow 实例
    """
    if sys.platform == 'darwin':
        self.themeListener = QtThemeListener(self)
        self.themeListener.systemThemeChanged.connect(lambda theme: applyTheme(self, theme))
        return self.themeListener

    def on_init_completed(is_supported):
        if is_supported:
            pass
        else:
            # 清理不支持的监听器
            if hasattr(self, 'themeListener') and self.themeListener:
                self.themeListener.quit()
                self.themeListener = None

    # 创建监听器
    self.themeListener = SystemThemeListener(self)
    self.themeListener.systemThemeChanged.connect(lambda theme: applyTheme(self, theme))
    self.themeListener.initCompleted.connect(on_init_completed)

    # 启动线程（阻塞调用会在线程中运行）
    self.themeListener.start()

    return self.themeListener
