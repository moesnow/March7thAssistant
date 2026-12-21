import sys

from PySide6.QtCore import QEvent, QObject, QTimer
from PySide6.QtWidgets import QApplication, QDialog


class MacOSDockActivateFilter(QObject):
    """macOS 下主窗口隐藏到托盘后，点击 Dock 图标或再次打开 .app 时恢复显示主窗口。"""

    def __init__(self, window_getter, parent=None):
        super().__init__(parent)
        self._window_getter = window_getter
        self._restoring = False

    def eventFilter(self, obj, event):
        if not self._restoring and event.type() == QEvent.Type.ApplicationActivate:
            window = self._window_getter()
            if self._should_restore(window):
                self._restoring = True
                try:
                    self._restore(window)
                finally:
                    self._restoring = False
        return super().eventFilter(obj, event)

    @staticmethod
    def _should_restore(window) -> bool:
        if window is None or getattr(window, "_quitting", False):
            return False
        if QApplication.activeModalWidget() is not None:
            return False
        is_tray = getattr(window, "is_minimized_to_tray", None)
        if callable(is_tray):
            return bool(is_tray())
        return not window.isVisible()

    @staticmethod
    def _restore(window):
        show_main = getattr(window, "_show_main_window", None)
        if callable(show_main):
            show_main()
            return
        window.showNormal()
        window.raise_()
        window.activateWindow()


class MacOSQuitEventFilter(QObject):
    """macOS 下拦截应用级退出事件（Cmd+Q、顶部菜单栏退出、Dock 右键退出）。

    Qt Cocoa 默认在收到 [NSApp terminate:] 时向 QApplication 发送 QEvent.Quit 并调用
    closeAllWindows()，这会触发 MainWindow.closeEvent() 弹出「最小化到托盘 / 关闭程序」
    对话框；而且一旦用户点选「最小化到托盘」（或配置为最小化）调用 hide()，Qt 会认为所有
    窗口已关闭而直接退出，同时跳过 _do_quit() 清理流程。

    拦截 QEvent.Quit 后直接调度主窗口 quitApp()，使 Cmd+Q 符合 macOS 原生退出语义，
    并确保退出前完整保存窗口状态、停止运行中任务与主题监听。
    """

    def __init__(self, window, parent=None):
        super().__init__(parent if parent is not None else window)
        self._window = window

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Quit and obj is QApplication.instance():
            event.ignore()
            if not getattr(self._window, "_quitting", False):
                self._dismiss_active_modals()
                QTimer.singleShot(0, self._window.quitApp)
            return True
        return super().eventFilter(obj, event)

    def _dismiss_active_modals(self):
        # 若当前存在模态对话框（例如由 Cmd+W 触发的关闭确认框），先用 QDialog.done(0)
        # 温和结束嵌套 exec() 循环，避免触发子类 reject() 改写用户配置。
        while True:
            modal = QApplication.activeModalWidget()
            if modal is None or modal is self._window:
                break
            if isinstance(modal, QDialog):
                QDialog.done(modal, 0)
            else:
                modal.close()
            if QApplication.activeModalWidget() is modal:
                break


def install_macos_quit_event_filter(app, window):
    """仅在 macOS 上安装应用级退出事件过滤器；其他平台或缺少 app 实例时返回 None。"""
    if sys.platform != "darwin" or app is None or window is None:
        return None
    event_filter = MacOSQuitEventFilter(window, parent=window)
    app.installEventFilter(event_filter)
    return event_filter


def install_macos_dock_activate_filter(app, window_getter):
    """仅在 macOS 上安装应用激活事件过滤器；其他平台返回 None。"""
    if sys.platform != "darwin":
        return None
    event_filter = MacOSDockActivateFilter(window_getter, parent=app)
    app.installEventFilter(event_filter)
    return event_filter


def configure_application_fonts(app):
    """Apply the configured UI font to this process only.

    In auto mode Windows and Linux keep their existing platform defaults, while
    macOS retains its existing PingFang SC selection. Choosing a custom family
    applies it on every platform with the fallback chain coming from fonts.py.
    """
    from qfluentwidgets import setFontFamilies
    from app.common.fonts import AUTO_FONT, configured_font_family, ui_font_families

    custom = configured_font_family("ui_font") != AUTO_FONT
    if not custom and sys.platform != "darwin":
        return

    families = list(ui_font_families())
    setFontFamilies(families, save=False)
    if custom:
        font = app.font()
        font.setFamilies(families)
        app.setFont(font)


def create_application(argv):
    app = QApplication(argv)
    # 对话框关闭后保留托盘任务，退出由主窗口显式调用 quit。
    app.setQuitOnLastWindowClosed(False)
    return app
