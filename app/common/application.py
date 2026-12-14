import sys

from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QApplication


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


def install_macos_dock_activate_filter(app, window_getter):
    """仅在 macOS 上安装应用激活事件过滤器；其他平台返回 None。"""
    if sys.platform != "darwin":
        return None
    event_filter = MacOSDockActivateFilter(window_getter, parent=app)
    app.installEventFilter(event_filter)
    return event_filter


def create_application(argv):
    app = QApplication(argv)
    # 对话框关闭后保留托盘任务，退出由主窗口显式调用 quit。
    app.setQuitOnLastWindowClosed(False)
    return app
