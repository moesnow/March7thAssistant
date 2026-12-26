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
@pytest.mark.parametrize("close_action", ["close", "ask", "minimize"])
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

        orig_do_quit = w._do_quit
        def tracked_do_quit(*a, **k):
            print("DO_QUIT_CALLED", flush=True)
            return orig_do_quit(*a, **k)
        w._do_quit = tracked_do_quit

        orig_close_event = w.closeEvent
        def tracked_close_event(e):
            print("CLOSE_EVENT_CALLED", flush=True)
            return orig_close_event(e)
        w.closeEvent = tracked_close_event

        w.setWindowOpacity(0.0)
        w.show()

        def trigger():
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
    assert "DO_QUIT_CALLED" in result.stdout, result.stdout + result.stderr
    assert "CLOSE_EVENT_CALLED" not in result.stdout, result.stdout + result.stderr
    assert "EXEC_RETURNED rc=0" in result.stdout, result.stdout + result.stderr
    assert "ATEXIT_OK" in result.stdout, result.stdout + result.stderr


@pytest.mark.skipif(sys.platform != "darwin", reason="仅 macOS 有 Cmd+W 与 Cocoa 退出交互")
def test_macos_cmd_w_minimizes_without_quitting_and_cmd_q_quits_even_with_modal(tmp_path):
    pytest.importorskip("AppKit")

    source = textwrap.dedent("""\
        import atexit
        import faulthandler
        from functools import partial
        import os
        import resource
        import sys
        import time
        import traceback

        import AppKit
        from PySide6.QtCore import Qt, QTimer
        from PySide6.QtGui import QKeySequence
        from PySide6.QtTest import QTest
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
        cfg.set_value("close_window_action", "ask")
        cfg.set_value("auto_update", True)

        from app import main_window as mw
        from app.card.messagebox_custom import MessageBoxCloseWindow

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
        assert w._closeWindowShortcut.key() == QKeySequence(QKeySequence.StandardKey.Close)
        w.setWindowOpacity(0.0)
        w.show()
        w.activateWindow()

        active_timers = []
        step1_dialogs = []

        def run_checked(fn, *args):
            try:
                fn(*args)
            except Exception:
                traceback.print_exc()
                sys.stderr.flush()
                os._exit(1)

        def wait_until(predicate, on_ready, timeout_ms, error_msg, interval_ms=20):
            deadline = time.monotonic() + timeout_ms / 1000.0
            timer = QTimer(app)
            timer.setInterval(interval_ms)
            active_timers.append(timer)

            def check():
                try:
                    result = predicate()
                    if result:
                        timer.stop()
                        if timer in active_timers:
                            active_timers.remove(timer)
                        timer.deleteLater()
                        on_ready(result)
                    elif time.monotonic() >= deadline:
                        timer.stop()
                        if timer in active_timers:
                            active_timers.remove(timer)
                        timer.deleteLater()
                        raise AssertionError(error_msg)
                except Exception:
                    timer.stop()
                    if timer in active_timers:
                        active_timers.remove(timer)
                    timer.deleteLater()
                    traceback.print_exc()
                    sys.stderr.flush()
                    os._exit(1)

            timer.timeout.connect(check)
            timer.start()
            return timer

        def visible_close_dialog():
            for dialog in w.findChildren(MessageBoxCloseWindow):
                if dialog.isVisible():
                    return dialog
            return None

        # 第 1 步：真实发送 Cmd+W 按键事件 -> 弹出关闭确认 -> 点「最小化到托盘」-> 等淡出动画与隐藏完成后再进第 2 步
        def step1_cmd_w_minimize():
            def click_minimize(dialog):
                step1_dialogs.append(dialog)
                dialog.yesButton.click()
                wait_until(
                    lambda: (not w.isVisible()) and (visible_close_dialog() is None),
                    lambda _: QTimer.singleShot(50, lambda: run_checked(step2_verify_minimized_then_cmd_q_with_modal)),
                    timeout_ms=3000,
                    error_msg="点最小化到托盘后主窗口仍可见",
                )

            wait_until(
                visible_close_dialog,
                click_minimize,
                timeout_ms=3000,
                error_msg="Cmd+W 未弹出关闭确认弹窗",
            )
            QTest.keyClick(w, Qt.Key.Key_W, Qt.KeyboardModifier.ControlModifier)

        # 第 2 步：确认主窗口已最小化到托盘且程序未退出，再恢复窗口并打开关闭确认弹窗，此时按 Cmd+Q 应干净退出且不改写配置
        def step2_verify_minimized_then_cmd_q_with_modal():
            assert not w.isVisible(), "点最小化到托盘后主窗口仍可见"
            assert w.is_minimized_to_tray(), "未进入最小化到托盘状态"
            assert not w._quitting, "点最小化到托盘不应退出程序"
            print("MINIMIZE_OK", flush=True)

            w.show()
            w.activateWindow()

            def open_modal_and_cmd_q():
                def trigger_cmd_q(dialog):
                    assert dialog not in step1_dialogs, "恢复窗口后未弹出新的关闭确认弹窗"
                    AppKit.NSApp.terminate_(None)

                wait_until(
                    visible_close_dialog,
                    trigger_cmd_q,
                    timeout_ms=3000,
                    error_msg="恢复窗口后 Cmd+W 未弹出关闭确认弹窗",
                )
                QTest.keyClick(w, Qt.Key.Key_W, Qt.KeyboardModifier.ControlModifier)

            QTimer.singleShot(50, lambda: run_checked(open_modal_and_cmd_q))

        QTimer.singleShot(150, lambda: run_checked(step1_cmd_w_minimize))
        QTimer.singleShot(10000, lambda: (print("TIMEOUT", flush=True), os._exit(99)))
        rc = app.exec()
        assert cfg.get_value("close_window_action") == "ask", f"Cmd+Q 不应改写配置: {cfg.get_value('close_window_action')}"
        print(f"EXEC_RETURNED rc={rc}", flush=True)
        sys.exit(rc)
    """)

    data_dir = tmp_path / "data_cmd_w_q"
    data_dir.mkdir()
    environment = dict(
        os.environ,
        QT_QPA_PLATFORM="cocoa",
        TEST_DATA_DIR=str(data_dir),
    )
    result = subprocess.run(
        [sys.executable, "-c", source],
        cwd=Path(__file__).resolve().parents[2],
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "MINIMIZE_OK" in result.stdout, result.stdout + result.stderr
    assert "EXEC_RETURNED rc=0" in result.stdout, result.stdout + result.stderr
    assert "ATEXIT_OK" in result.stdout, result.stdout + result.stderr
