"""验证 macOS 原生退出不会重入 NSApplication terminate: 触发崩溃，且不泄露主题监听子进程。"""

import os
from pathlib import Path
import subprocess
import sys
import textwrap
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QObject, QThread, Qt, Signal
from qfluentwidgets import Theme


def test_macos_theme_listener_uses_qt_color_scheme_without_thread(qtbot, monkeypatch):
    from app.tools import check_theme_change

    class FakeStyleHints(QObject):
        colorSchemeChanged = Signal(Qt.ColorScheme)

    hints = FakeStyleHints()
    applied = []
    window = QObject()

    monkeypatch.setattr(check_theme_change.sys, "platform", "darwin")
    monkeypatch.setattr(check_theme_change, "QApplication", Mock(instance=lambda: Mock(styleHints=lambda: hints)))
    monkeypatch.setattr(check_theme_change, "applyTheme", lambda target, theme: applied.append((target, theme)))
    monkeypatch.setattr(check_theme_change.darkdetect, "listener",
                        Mock(side_effect=AssertionError("macOS 不应调用阻塞的 darkdetect.listener")))
    monkeypatch.setattr(check_theme_change.qconfig, "theme", Theme.LIGHT)

    listener = check_theme_change.checkThemeChange(window)
    assert isinstance(listener, check_theme_change.QtThemeListener)
    assert not isinstance(listener, QThread)

    # 未知配色或与当前一致的配色不触发切换；切到深色后经队列信号送达 applyTheme。
    hints.colorSchemeChanged.emit(Qt.ColorScheme.Unknown)
    hints.colorSchemeChanged.emit(Qt.ColorScheme.Light)
    hints.colorSchemeChanged.emit(Qt.ColorScheme.Dark)
    qtbot.waitUntil(lambda: len(applied) == 1)
    assert applied == [(window, Theme.DARK)]

    # 停止后断开监听，后续系统变化不再触发，也不再调用 QThread.terminate()。
    listener.stop()
    monkeypatch.setattr(check_theme_change.qconfig, "theme", Theme.DARK)
    hints.colorSchemeChanged.emit(Qt.ColorScheme.Light)
    qtbot.wait(20)
    assert applied == [(window, Theme.DARK)]


@pytest.mark.skipif(sys.platform != "darwin", reason="仅 macOS 有 Cocoa 退出流程")
@pytest.mark.parametrize("close_action", ["close", "ask"])
def test_macos_terminate_unwinds_event_loop_cleanly(tmp_path, close_action):
    pytest.importorskip("AppKit")

    source = textwrap.dedent("""\
        import atexit
        import faulthandler
        from functools import partial
        import os
        import resource
        import sys

        import AppKit
        from PySide6.QtCore import Qt, QTimer
        from PySide6.QtWidgets import QApplication, QWidget

        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        faulthandler.enable(all_threads=True)
        atexit.register(lambda: print("ATEXIT_OK", flush=True))

        from utils import data_migration
        data_migration.initialize(override=os.environ["TEST_DATA_DIR"])

        from app.common.application import create_application
        QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
        QApplication.setAttribute(Qt.AA_DontCreateNativeWidgetSiblings)
        app = create_application(sys.argv)

        from module.config import cfg
        close_action = os.environ["TEST_CLOSE_ACTION"]
        cfg.set_value("close_window_action", close_action)
        cfg.set_value("auto_update", True)

        from app import main_window as mw
        from app.tools.check_theme_change import QtThemeListener

        def _stub_page(object_name, parent=None):
            page = QWidget(parent)
            page.setObjectName(object_name)
            return page

        mw.checkUpdate = lambda *a, **k: None
        mw.checkAnnouncement = lambda *a, **k: None
        mw.disclaimer = lambda *a, **k: None
        mw.SetupModel.pending = staticmethod(lambda *a, **k: False)
        for name, object_name in (
            ("HelpInterface", "helpInterface"),
            ("WarpInterface", "warpInterface"),
            ("ToolsInterface", "toolsInterface"),
            ("WorkflowInterface", "workflowInterface"),
            ("SettingInterface", "settingInterface"),
        ):
            setattr(mw, name, partial(_stub_page, object_name))

        w = mw.MainWindow()
        assert isinstance(w.themeListener, QtThemeListener), type(w.themeListener)
        w.setWindowOpacity(0.0)
        w.show()

        def trigger():
            if close_action == "ask":
                def confirm_close():
                    from app.card.messagebox_custom import MessageBoxCloseWindow
                    dialog = w.findChild(MessageBoxCloseWindow)
                    if dialog is not None:
                        dialog.cancelButton.click()
                QTimer.singleShot(150, confirm_close)
            AppKit.NSApp.terminate_(None)

        QTimer.singleShot(200, trigger)
        QTimer.singleShot(6000, lambda: (print("TIMEOUT", flush=True), os._exit(99)))
        rc = app.exec()
        print(f"EXEC_RETURNED rc={rc}", flush=True)
        sys.exit(rc)
    """)

    data_dir = tmp_path / f"data_{close_action}"
    data_dir.mkdir()
    environment = dict(
        os.environ,
        QT_QPA_PLATFORM="cocoa",
        TEST_DATA_DIR=str(data_dir),
        TEST_CLOSE_ACTION=close_action,
    )
    result = subprocess.run(
        [sys.executable, "-c", source],
        cwd=Path(__file__).resolve().parents[2],
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=20,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "EXEC_RETURNED rc=0" in result.stdout, result.stdout + result.stderr
    assert "ATEXIT_OK" in result.stdout, result.stdout + result.stderr
