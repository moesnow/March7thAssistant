import locale
import sys
import re
import pytest

@pytest.fixture(scope="session")
def qapp():
    try:
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
        if app is None:
            app = QApplication(sys.argv)
        return app
    except ImportError:
        pytest.skip("PySide6 未安装")


class TestStripAnsiSequences:
    """测试 RunController._strip_ansi_sequences 方法"""

    def _create_instance(self, qapp):
        from module.overview.run_log import _ANSI
        return lambda text: _ANSI.sub("", text)

    def test_plain_text(self, qapp):
        iface = self._create_instance(qapp)
        assert iface("hello world") == "hello world"

    def test_removes_color_codes(self, qapp):
        iface = self._create_instance(qapp)
        text = "\x1b[31mred text\x1b[0m"
        result = iface(text)
        assert result == "red text"

    def test_removes_multiple_codes(self, qapp):
        iface = self._create_instance(qapp)
        text = "\x1b[1m\x1b[32mbold green\x1b[0m"
        result = iface(text)
        assert result == "bold green"

    def test_empty_string(self, qapp):
        iface = self._create_instance(qapp)
        assert iface("") == ""

    def test_no_escape_codes(self, qapp):
        iface = self._create_instance(qapp)
        assert iface("no codes here") == "no codes here"

    def test_complex_escape_sequence(self, qapp):
        iface = self._create_instance(qapp)
        text = "\x1b[38;5;196mred\x1b[0m normal \x1b[48;5;82mgreen_bg\x1b[0m"
        result = iface(text)
        assert "red" in result
        assert "normal" in result
        assert "green_bg" in result
        assert "\x1b" not in result


class TestPostActionLabel:
    """测试 RunController._post_action_label 方法"""

    def _create_instance(self, qapp):
        from app.content.run_controller import RunController
        iface = RunController.__new__(RunController)
        # mock self.tr to return the input
        iface.tr = lambda x: x
        return iface

    def test_none_action(self, qapp):
        iface = self._create_instance(qapp)
        result = iface._post_action_label("None")
        assert isinstance(result, str)
        assert len(result) > 0

    def test_shutdown_action(self, qapp):
        iface = self._create_instance(qapp)
        result = iface._post_action_label("Shutdown")
        assert isinstance(result, str)

    def test_sleep_action(self, qapp):
        iface = self._create_instance(qapp)
        result = iface._post_action_label("Sleep")
        assert isinstance(result, str)

    def test_unknown_action(self, qapp):
        iface = self._create_instance(qapp)
        result = iface._post_action_label("UnknownAction")
        # Should return something (either mapped or the action itself)
        assert isinstance(result, str)


class TestParseHotkeyForHook:
    """测试 RunController._parseHotkeyForHook 方法"""

    def _create_instance(self, qapp):
        from app.content.run_controller import RunController
        iface = RunController.__new__(RunController)
        return iface

    def test_empty_string(self, qapp):
        iface = self._create_instance(qapp)
        groups, trigger = iface._parseHotkeyForHook("")
        assert groups == []
        assert trigger is None

    def test_none_input(self, qapp):
        iface = self._create_instance(qapp)
        groups, trigger = iface._parseHotkeyForHook(None)
        assert groups == []
        assert trigger is None

    def test_single_key(self, qapp):
        iface = self._create_instance(qapp)
        groups, trigger = iface._parseHotkeyForHook("f9")
        assert isinstance(groups, list)
        assert trigger is not None

    def test_combo_key(self, qapp):
        iface = self._create_instance(qapp)
        groups, trigger = iface._parseHotkeyForHook("ctrl+shift+f9")
        assert isinstance(groups, list)
        assert trigger is not None


class TestDecodeOutput:
    """子进程输出的解码：UTF-8 优先、系统编码兜底（回归「同一进程里一半行乱码」）。"""

    def _create_instance(self, qapp):
        from app.content.run_controller import RunController
        return RunController.__new__(RunController)

    @staticmethod
    def _pin_system_encoding(monkeypatch, encoding):
        """钉死系统默认编码。

        CI runner 的语言环境各不相同（中文 Windows=cp936、英文 Windows=cp1252、
        Unix=UTF-8），不钉死时 GBK 用例只有 cp936 环境能通过——cp1252 会把 GBK
        字节「成功」解成乱码、UTF-8 则落到替换兜底，两种都断言失败。
        """
        monkeypatch.setattr(locale, "getencoding", lambda: encoding)

    def test_utf8_line_whose_bytes_are_also_valid_gbk(self, qapp, monkeypatch):
        # 这行的 UTF-8 字节恰好也是合法 GBK 序列：先按 GBK 解就会整行变乱码
        self._pin_system_encoding(monkeypatch, "gbk")
        line = "识别到主界面，无月卡，图片匹配度: 1.00 (241, 70)\n"
        assert self._create_instance(qapp)._decodeOutput(line.encode("utf-8")) == line

    def test_plain_utf8_chinese(self, qapp, monkeypatch):
        self._pin_system_encoding(monkeypatch, "gbk")
        line = "检测到游戏主界面，非战斗/传送/黑屏状态，耗时 0.1 秒\n"
        assert self._create_instance(qapp)._decodeOutput(line.encode("utf-8")) == line

    def test_gbk_output_still_decodes(self, qapp, monkeypatch):
        # 老式 GBK 子进程的输出必须照旧正常（落到系统编码兜底）
        self._pin_system_encoding(monkeypatch, "gbk")
        line = "游戏窗口已切换到前台，开始检测\n"
        assert self._create_instance(qapp)._decodeOutput(line.encode("gbk")) == line

    def test_literal_unicode_escape_is_recovered(self, qapp, monkeypatch):
        # #808 加的那半要保留：字面 \uXXXX 仍然被还原成汉字
        self._pin_system_encoding(monkeypatch, "gbk")
        assert self._create_instance(qapp)._decodeOutput(rb"\u5f00\u68c0\u6d4b") == "开检测"


class TestLogRetentionLimit:
    """日志保留上限：logTextEdit 文档与隐藏缓冲都限制在 MAX_LOG_LINES 行内。"""

    def _create_instance(self, qapp):
        from app.content.run_controller import RunController
        from module.overview.run_log import LogParser
        from PySide6.QtCore import QObject
        from collections import deque
        iface = RunController.__new__(RunController)
        QObject.__init__(iface)
        iface._log_overlay = None
        iface._entries = deque(maxlen=iface.MAX_LOG_LINES)
        iface._parser = LogParser()
        return iface

    def test_init_widget_sets_maximum_block_count(self, qapp):
        from app.run.log_view import LogView, MAX_LINES
        assert LogView().document().maximumBlockCount() == MAX_LINES

    @pytest.mark.parametrize("incremental", [True, False])
    def test_retains_newest_entries_without_a_visible_page(self, qapp, incremental):
        iface = self._create_instance(qapp)
        lines = [f"line{i}\n" for i in range(iface.MAX_LOG_LINES + 500)]
        for chunk in lines if incremental else ["".join(lines)]:
            iface.appendLog(chunk)
        entries = iface.log_entries()
        assert len(entries) == iface.MAX_LOG_LINES
        assert entries[0].text == "line500" and entries[-1].text == lines[-1].strip()

    def test_partial_line_survives_until_finish(self, qapp):
        iface = self._create_instance(qapp)
        iface.appendLog("半")
        assert not iface.log_entries()
        iface._append("行", final=True)
        assert iface.log_entries()[0].text == "半行"


class TestOverlayMonitorLifecycle:
    """_overlay_timer 仅在本地任务需要暂停同步或日志悬浮窗时运行，空闲时保持停止。"""

    def _create_instance(self, qapp, *, active=False, pause_supported=False, overlay_enabled=False, remote=False):
        from PySide6.QtCore import QObject
        from unittest.mock import Mock
        from app.content.run_controller import RunController

        iface = RunController.__new__(RunController)
        QObject.__init__(iface)
        iface._active_flag = active
        iface._hasActiveStartedProcess = lambda: iface._active_flag
        iface._pause_supported = pause_supported
        iface._overlay_enabled = overlay_enabled
        iface._remote = remote
        iface._log_overlay = Mock()
        iface._overlay_timer = None
        iface._external_task_active = False
        iface._external_task_name = None
        iface._syncPauseState = Mock()
        iface.changed = Mock()
        iface._initOverlayMonitor()
        return iface

    def test_idle_startup_keeps_timer_stopped(self, qapp):
        iface = self._create_instance(qapp, active=False, pause_supported=False, overlay_enabled=True)
        try:
            assert iface._overlay_timer is not None
            assert iface._overlay_timer.interval() == 150
            assert iface._overlay_timer.isActive() is False
        finally:
            iface._overlay_timer.stop()

    def test_pausable_local_task_starts_timer_even_without_overlay(self, qapp):
        iface = self._create_instance(qapp, active=True, pause_supported=True, overlay_enabled=False)
        try:
            assert iface._overlay_timer.isActive() is True
            iface._active_flag = False
            iface._updateFinishedStatus(0)
            assert iface._overlay_timer.isActive() is False
        finally:
            iface._overlay_timer.stop()

    def test_non_pausable_local_task_follows_overlay_toggle(self, qapp, monkeypatch):
        import app.content.run_controller as module

        monkeypatch.setattr(module.sys, "platform", "win32")
        monkeypatch.setattr(module.cfg, "set_value", lambda *_args, **_kwargs: None)
        iface = self._create_instance(qapp, active=True, pause_supported=False, overlay_enabled=False)
        try:
            assert iface._overlay_timer.isActive() is False
            iface._onLogOverlayToggled(True)
            assert iface._overlay_timer.isActive() is True
            iface._onLogOverlayToggled(False)
            assert iface._overlay_timer.isActive() is False
            iface._log_overlay.hide_overlay.assert_called()
        finally:
            iface._overlay_timer.stop()

    def test_remote_only_task_keeps_timer_stopped(self, qapp):
        iface = self._create_instance(qapp, active=False, pause_supported=True, overlay_enabled=True, remote=True)
        try:
            assert iface._overlay_timer.isActive() is False
        finally:
            iface._overlay_timer.stop()

    def test_update_log_overlay_stops_timer_when_process_exits_unexpectedly(self, qapp):
        iface = self._create_instance(qapp, active=True, pause_supported=True, overlay_enabled=False)
        try:
            assert iface._overlay_timer.isActive() is True
            iface._active_flag = False
            iface._updateLogOverlay()
            assert iface._overlay_timer.isActive() is False
            iface._log_overlay.hide_overlay.assert_called()
        finally:
            iface._overlay_timer.stop()

    def test_sync_overlay_monitor_is_noop_when_timer_missing(self, qapp):
        iface = self._create_instance(qapp)
        iface._overlay_timer.stop()
        iface._overlay_timer = None
        iface._syncOverlayMonitor()

    def test_unbound_methods_tolerate_stub_without_sync_overlay_monitor(self, qapp):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from app.content.run_controller import RunController

        stub = SimpleNamespace(_pause_supported=True, _task_status="running", changed=Mock())
        RunController._updateFinishedStatus(stub, 0)
        assert stub._pause_supported is False
        assert stub._task_status == "completed"
        stub.changed.emit.assert_called_once()

