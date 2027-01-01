import sys
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="桌面分身使用 Windows RDP")


class FakeMuter:
    """记录静音调用，窗口测试不碰真实的音频会话，也不写标记文件。"""

    instances = []

    def __init__(self, *args, **kwargs):
        self.muting = False
        self.stale = False
        self.calls = []
        FakeMuter.instances.append(self)

    def mute(self):
        self.muting = True
        self.calls.append("mute")

    def restore(self):
        if self.muting:
            self.calls.append("restore")
        self.muting = False

    def clear_stale(self):
        self.stale = False
        self.calls.append("clear_stale")


@pytest.fixture(autouse=True)
def fake_audio(monkeypatch):
    from app.tools import desktop_twin as ui

    FakeMuter.instances.clear()
    monkeypatch.setattr(ui, "ProcessAudioMuter", FakeMuter)
    return FakeMuter.instances


@pytest.fixture(autouse=True)
def no_existing_child_session(monkeypatch):
    from app.tools import desktop_twin as ui

    monkeypatch.setattr(ui, "connection_reserved", lambda session_id=None: False)
    monkeypatch.setattr(ui, "disconnected_child_session", lambda: None)


def test_tools_button_opens_one_desktop_twin_window(qtbot, monkeypatch):
    from PySide6.QtWidgets import QWidget
    from app.tools_interface import ToolsInterface
    from tasks import tool

    monkeypatch.setattr(tool, "start", Mock())
    parent = QWidget()
    parent.runController = Mock()
    qtbot.addWidget(parent)
    page = ToolsInterface(parent)

    page.desktopTwinCard.button.click()
    dialog = page._desktop_twin
    assert dialog.isVisible()
    assert dialog._connect_button.isEnabled()
    assert not dialog._assistant_button.isVisible()
    page.desktopTwinCard.button.click()
    assert page._desktop_twin is dialog
    assert page.closeDesktopTwin()
    qtbot.waitUntil(lambda: page._desktop_twin is None)


def test_window_taskbar_and_launcher_follow_the_theme(qtbot, christmas_day):
    from pathlib import Path
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QWidget
    from qfluentwidgets import qconfig, setThemeColor
    from win32com.propsys import propsys, pscon
    from app.common.design_tokens import EVERNIGHT_RED, MARCH7TH_PINK
    from app.common.theme_assets import application_icon_path
    from app.tools.desktop_twin import DesktopTwinDialog

    parent = QWidget()
    qtbot.addWidget(parent)
    previous = qconfig.get(qconfig.themeColor)
    try:
        setThemeColor(EVERNIGHT_RED, save=False)
        dialog = DesktopTwinDialog(parent, Mock())
        dialog.show()
        for connected_view, night, day in ((False, True, 23), (True, True, 24), (True, False, 25), (False, False, 28)):
            dialog._set_screen_visible(connected_view)
            setThemeColor(EVERNIGHT_RED if night else MARCH7TH_PINK, save=False)
            christmas_day(day)
            path = application_icon_path(night)
            if 24 <= day <= 27:
                path = str(Path(path).with_name('christmas.ico'))
            expected = QIcon(path).pixmap(32, 32).toImage()
            assert dialog.windowIcon().pixmap(32, 32).toImage() == expected
            assert dialog._assistant_button.icon().pixmap(32, 32).toImage() == expected
            store = propsys.SHGetPropertyStoreForWindow(int(dialog.winId()))
            assert store.GetValue(pscon.PKEY_AppUserModel_RelaunchIconResource).GetValue() == str(Path(path).resolve()) + ',0'
    finally:
        setThemeColor(previous, save=False)


def test_login_opens_gui_and_hide_keeps_session(qtbot, monkeypatch):
    from PySide6.QtWidgets import QWidget
    from app.tools import desktop_twin as ui
    from utils.windows_session import SessionIdentity

    parent = QWidget()
    qtbot.addWidget(parent)
    dialog = ui.DesktopTwinDialog(parent, Mock())
    dialog._login_started_at = 150
    dialog._connect_until = float("inf")
    dialog._rdp._events.logged_on = True
    identity = SessionIdentity(2, 200)
    monkeypatch.setattr(ui, "claim_child_session", lambda _: identity)
    lease = Mock()
    monkeypatch.setattr(ui, "reserve_connection", lambda _: lease)
    dialog._contact_assistant = Mock(side_effect=[False, True])
    launcher = Mock()
    monkeypatch.setattr(ui, "ScheduledLauncher", lambda: launcher)
    dialog.show()

    dialog._poll_connection(0)
    dialog._log.startDesktopTwinLog.assert_called_once_with(identity)
    launcher.start.assert_called_once_with(identity)
    dialog._poll()
    launcher.remove_registration.assert_called_once()

    dialog._rdp.dispose = Mock()
    dialog._hide_button.click()
    assert not dialog.isVisible()
    assert dialog._connected and dialog._session == identity
    dialog._rdp.dispose.assert_not_called()
    lease.Close.assert_not_called()
    dialog._session = None
    dialog.close()
    lease.Close.assert_called_once()


def test_dialog_close_waits_for_gui_exit_before_logoff(qtbot, monkeypatch):
    from PySide6.QtWidgets import QWidget
    from app.tools import desktop_twin as ui
    from utils.windows_session import SessionIdentity

    parent = QWidget()
    qtbot.addWidget(parent)
    dialog = ui.DesktopTwinDialog(parent, Mock())
    dialog._session = SessionIdentity(2, 200)
    dialog._contact_assistant = Mock(side_effect=[True, True, False])
    logoff = Mock(return_value=True)
    monkeypatch.setattr(ui, "logoff_owned_session", logoff)
    dialog._ask = Mock(return_value="accept")
    dialog.show()

    assert not dialog.close()
    dialog._contact_assistant.assert_called_once_with(b'{"action":"quit-desktop-twin"}')
    logoff.assert_not_called()

    dialog._poll()
    logoff.assert_not_called()
    dialog._poll()
    logoff.assert_called_once_with(SessionIdentity(2, 200))
    monkeypatch.setattr(ui, "session_exists", lambda _: False)
    dialog._poll()
    assert not dialog.isVisible()


def test_close_prompt_can_hide_instead_of_signing_out(qtbot, monkeypatch):
    from PySide6.QtWidgets import QWidget
    from app.tools import desktop_twin as ui
    from utils.windows_session import SessionIdentity

    parent = QWidget()
    qtbot.addWidget(parent)
    dialog = ui.DesktopTwinDialog(parent, Mock())
    dialog._session = SessionIdentity(2, 200)
    dialog._contact_assistant = Mock()
    logoff = Mock()
    monkeypatch.setattr(ui, "logoff_owned_session", logoff)
    dialog._ask = Mock(return_value="alternative")
    dialog.show()

    assert not dialog.close()
    assert not dialog.isVisible()
    assert dialog._session == SessionIdentity(2, 200)
    dialog._contact_assistant.assert_not_called()
    logoff.assert_not_called()

    dialog._ask.return_value = None
    dialog.show()
    assert not dialog.close()
    assert dialog.isVisible()
    dialog._session = None
    dialog.close()


@pytest.mark.parametrize("clicked,expected", [("注销", "accept"), ("隐藏窗口", "alternative"), (None, None)])
def test_confirm_prompt_is_a_separate_window_with_three_choices(qtbot, monkeypatch, clicked, expected):
    """遮罩式弹窗会被 RDP 原生画面挡住，确认框必须是独立窗口。"""
    from PySide6.QtWidgets import QPushButton, QWidget
    from qfluentwidgets import Dialog
    from app.tools import desktop_twin as ui

    parent = QWidget()
    qtbot.addWidget(parent)
    dialog = ui.DesktopTwinDialog(parent, Mock())
    seen = {}

    def answer(box):
        buttons = {button.text(): button for button in box.buttonGroup.findChildren(QPushButton)}
        seen["window"] = box.isWindow()
        seen["buttons"] = sorted(buttons)
        buttons[clicked or ui.tr("取消")].click()
        return box.result()

    monkeypatch.setattr(Dialog, "exec", answer)
    assert dialog._ask("标题", "内容", "注销", "隐藏窗口") == expected
    assert seen["window"]
    assert seen["buttons"] == sorted(["注销", ui.tr("取消"), "隐藏窗口"])
    dialog.close()


def test_intro_offers_docs_and_reports_errors_inline(qtbot):
    from PySide6.QtWidgets import QWidget
    from app.tools import desktop_twin as ui

    parent = QWidget()
    qtbot.addWidget(parent)
    dialog = ui.DesktopTwinDialog(parent, Mock())
    dialog.show()

    assert dialog._docs_button.isVisible()
    assert dialog._docs_button.getUrl().toString() == "https://m7a.top/docs/#/assets/docs/DesktopTwin"
    assert dialog._intro.isVisible() and dialog._rdp.isHidden()

    height = dialog.height()
    dialog._report("会话 3 已占用桌面分身")
    assert dialog._errorBar.isVisible()
    assert dialog._errorBar.content() == "会话 3 已占用桌面分身"
    assert dialog._docs_button.text() == ui.tr("常见问题")
    assert dialog._docs_button.getUrl().toString().endswith("?id=常见问题")
    assert dialog.height() > height
    dialog._errorBar.closeButton.click()
    assert dialog._error == "" and not dialog._errorHolder.isVisible()
    assert dialog._docs_button.text() == ui.tr("使用文档")
    assert dialog._docs_button.getUrl().toString() == "https://m7a.top/docs/#/assets/docs/DesktopTwin"
    dialog.close()


@pytest.mark.parametrize(("rdp_code", "section"), [(516, "rdp-516"), (2055, "常见问题")])
def test_connection_error_opens_matching_docs(qtbot, monkeypatch, rdp_code, section):
    from PySide6.QtGui import QDesktopServices
    from PySide6.QtWidgets import QWidget
    from app.tools import desktop_twin as ui

    parent = QWidget()
    qtbot.addWidget(parent)
    dialog = ui.DesktopTwinDialog(parent, Mock())
    dialog._timer.stop()
    dialog.show()
    dialog._connect_until = float("inf")
    dialog._set_screen_visible(True)
    dialog._rdp._events.OnDisconnected(rdp_code)
    dialog._poll()

    assert dialog._errorBar.isVisible()
    assert dialog._errorBar.content() == ui.tr("分身连接失败（RDP {code}）").format(code=rdp_code)
    assert dialog._docs_button.isVisible()
    open_url = Mock()
    monkeypatch.setattr(QDesktopServices, "openUrl", open_url)
    dialog._docs_button.click()
    open_url.assert_called_once()
    assert open_url.call_args.args[0].toString() == f"https://m7a.top/docs/#/assets/docs/DesktopTwin?id={section}"
    dialog.close()


def test_failed_login_exports_windows_reason_before_dispose(qtbot, isolated_layout, tmp_path):
    """复现 #1539 的导出顺序。只创建真实控件读取系统错误文字，不建立连接。"""
    import zipfile
    from app.tools import desktop_twin as ui
    from utils import data_backup

    dialog = ui.DesktopTwinDialog(None, Mock())
    qtbot.addWidget(dialog)
    dialog._timer.stop()
    dialog._auth_policy = Mock(restore_available=False)
    dialog._auth_policy.guest_only.return_value = True
    dialog._rdp.prepare()
    try:
        expected = dialog._rdp._client.GetErrorDescription(4871, 0)
        assert expected
        dialog._connect_until = float("inf")
        dialog._rdp._events.OnDisconnected(4871)
        dialog._poll()
        assert dialog._rdp._client is None and dialog._connect_until is None
        assert "RDP 4871" in dialog._error
        assert dialog._force_guest_available
        dialog._auth_policy.use_classic.assert_not_called()
        output = tmp_path / "report.zip"
        data_backup.diagnostics(output)
        with zipfile.ZipFile(output) as archive:
            report = archive.read("desktop-twin.log").decode()
        assert "首次连接分身" in report and "RDP 4871" in report
        assert "ExtendedDisconnectReason=0" in report and "logged_on=False" in report
        assert "ForceGuest=1" in report and " ".join(expected.split()) in report
    finally:
        dialog._rdp.dispose()


@pytest.mark.parametrize("fatal_code", [1, 7])
def test_rdp_fatal_error_records_force_guest_without_offering_fix(qtbot, isolated_layout, fatal_code):
    from app.tools import desktop_twin as ui
    from utils import paths

    dialog = ui.DesktopTwinDialog(None, Mock())
    qtbot.addWidget(dialog)
    dialog._timer.stop()
    dialog._auth_policy = Mock(restore_available=False)
    dialog._auth_policy.guest_only.return_value = True
    dialog._rdp._client = Mock(Connected=0)
    dialog._connect_until = float("inf")
    dialog._rdp._events.OnFatalError(fatal_code)
    dialog._poll()

    assert f"RDP {fatal_code}" in dialog._error
    assert not dialog._force_guest_available
    assert not dialog._fix_auth_button.isVisible()
    dialog._auth_policy.use_classic.assert_not_called()
    report = (isolated_layout.path(paths.LOGS) / "desktop-twin.log").read_text(encoding="utf-8")
    assert f"OnFatalError={fatal_code}" in report and "ForceGuest=1" in report


def test_live_disconnect_keeps_code_if_description_unavailable(qtbot, isolated_layout):
    from app.tools import desktop_twin as ui
    from utils import paths

    dialog = ui.DesktopTwinDialog(None, Mock())
    qtbot.addWidget(dialog)
    dialog._timer.stop()
    dialog._connected = True
    client = Mock(Connected=0, ExtendedDisconnectReason=7)
    client.GetErrorDescription.side_effect = RuntimeError("private argument")
    dialog._rdp._client = client
    dialog._rdp._events.OnLoginComplete()
    dialog._rdp._events.OnDisconnected(2308)
    dialog._poll()
    dialog._poll()
    assert not dialog._connected and dialog._rdp._client is None
    client.GetErrorDescription.assert_called_once_with(2308, 7)
    report = (isolated_layout.path(paths.LOGS) / "desktop-twin.log").read_text(encoding="utf-8")
    assert report.count("运行中分身连接断开") == 1
    assert "RDP 2308" in report and "logged_on=True" in report and "ExtendedDisconnectReason=7" in report
    assert "private argument" not in report


def test_rdp_fatal_error_does_not_use_disconnect_descriptions(qtbot):
    from app.tools.rdp_control import RdpControl

    control = RdpControl()
    qtbot.addWidget(control)
    control._client = Mock(Connected=0)
    control._events.OnFatalError(5)
    assert "OnFatalError=5" in control.error_details()
    control._client.GetErrorDescription.assert_not_called()
    control._events.OnDisconnected(1)
    details = control.error_details()
    assert "OnFatalError=5" in details and "OnDisconnected=1" in details
    control._client.GetErrorDescription.assert_called_once_with(1, 0)


def test_busy_states_explain_disabled_buttons(qtbot):
    from PySide6.QtWidgets import QWidget
    from app.tools import desktop_twin as ui
    from utils.windows_session import SessionIdentity

    parent = QWidget()
    qtbot.addWidget(parent)
    dialog = ui.DesktopTwinDialog(parent, Mock())
    dialog._timer.stop()
    dialog._session = SessionIdentity(2, 200)
    dialog._connected = True
    dialog._launcher = Mock()
    dialog._set_screen_visible(True)
    dialog.retranslateUi()

    assert not dialog._assistant_button.isEnabled()
    assert dialog._indicator.level() == "busy"
    assert dialog._status.fullText() == ui.tr("正在启动小助手…")

    dialog._launcher = None
    dialog._error = "等待分身中的小助手启动超时"
    dialog.retranslateUi()
    assert dialog._indicator.level() == "error"
    assert dialog._status.fullText() == "等待分身中的小助手启动超时"
    assert not dialog._errorHolder.isVisible()  # 画面区域固定，错误留在底栏
    dialog._session = None
    dialog.close()


def test_screen_keeps_16_9_and_native_frame_follows_theme(qtbot, monkeypatch):
    from PySide6.QtWidgets import QWidget
    from qfluentwidgets import Theme, qconfig, setTheme
    from app.tools import desktop_twin as ui

    parent = QWidget()
    qtbot.addWidget(parent)
    dialog = ui.DesktopTwinDialog(parent, Mock())
    frame_theme = Mock()
    monkeypatch.setattr(ui, "_set_frame_theme", frame_theme)
    dialog.show()
    dialog._set_screen_visible(True)
    qtbot.wait(10)
    assert abs(dialog._rdp.width() / dialog._rdp.height() - 16 / 9) < 0.02

    original = qconfig.get(qconfig.themeMode)
    try:
        setTheme(Theme.DARK)
        assert frame_theme.call_args.args[1] is True
        setTheme(Theme.LIGHT)
        assert frame_theme.call_args.args[1] is False
    finally:
        setTheme(original)
    dialog._set_screen_visible(False)
    dialog.close()


@pytest.fixture
def screen_dialog(qtbot):
    """切到分身画面的窗口，不连接分身。"""
    from PySide6.QtWidgets import QWidget
    from app.tools import desktop_twin as ui

    parent = QWidget()
    qtbot.addWidget(parent)
    dialog = ui.DesktopTwinDialog(parent, Mock())
    dialog._timer.stop()
    dialog.show()
    dialog._set_screen_visible(True)
    qtbot.wait(10)
    # 测试窗口不上屏，Qt 不会改原生窗口的尺寸，手动同步，拖动边框的模拟才从真实尺寸开始
    import win32con
    import win32gui

    hwnd = int(dialog.winId())
    left, top, right, bottom = win32gui.GetWindowRect(hwnd)
    _, _, client_width, client_height = win32gui.GetClientRect(hwnd)
    scale = dialog.devicePixelRatioF()
    win32gui.SetWindowPos(hwnd, 0, 0, 0, round(dialog.width() * scale) + right - left - client_width,
                          round(dialog.height() * scale) + bottom - top - client_height,
                          win32con.SWP_NOMOVE | win32con.SWP_NOZORDER | win32con.SWP_NOACTIVATE)
    qtbot.wait(10)
    yield dialog
    dialog.close()


def _assert_desktop_fits(dialog):
    """画面保持 16:9，在画面区域内居中，并占满其中一个方向。"""
    area = dialog._screen.rect().marginsRemoved(dialog._screen.layout().contentsMargins())
    frame = dialog._screenFrame.geometry()
    assert abs(dialog._rdp.width() - dialog._rdp.height() * 16 / 9) <= 2
    assert abs((frame.left() - area.left()) - (area.right() - frame.right())) <= 1
    assert abs((frame.top() - area.top()) - (area.bottom() - frame.bottom())) <= 1
    assert frame.width() >= area.width() - 1 or frame.height() >= area.height() - 1


def test_window_has_min_max_buttons_and_minimizes_to_taskbar(screen_dialog):
    import win32con
    import win32gui

    # 按画面比例定的窗口尺寸，画面恰好铺满，不留白
    _assert_desktop_fits(screen_dialog)
    frame = screen_dialog._screenFrame.geometry()
    assert frame.width() == screen_dialog._screen.width() - 24 and frame.height() == screen_dialog._screen.height() - 24

    hwnd = int(screen_dialog.winId())
    style = win32gui.GetWindowLong(hwnd, win32con.GWL_STYLE)
    assert style & win32con.WS_MINIMIZEBOX and style & win32con.WS_MAXIMIZEBOX
    # 归属于主窗口的窗口没有任务栏按钮时，最小化只会缩到屏幕左下角
    assert win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE) & win32con.WS_EX_APPWINDOW


@pytest.mark.parametrize("size", [(1600, 700), (700, 1000), (1280, 760)])
def test_desktop_keeps_ratio_when_window_shape_differs(qtbot, screen_dialog, size):
    """最大化或贴靠到屏幕一侧时窗口比例由系统决定，画面居中留白而不是被拉伸。"""
    from PySide6.QtCore import QSize

    screen_dialog.resize(*size)
    qtbot.waitUntil(lambda: screen_dialog.size() == QSize(*size))
    _assert_desktop_fits(screen_dialog)


def test_wide_window_moves_buttons_to_side_bar(qtbot, screen_dialog):
    """例如在 1920×1080 屏幕上最大化：按钮竖排到画面右侧，画面比按钮在底部时更大；变回普通尺寸恢复底栏。"""
    from PySide6.QtCore import QSize

    dialog = screen_dialog
    dialog._connected = True
    dialog.retranslateUi()
    normal = dialog.size()
    assert not dialog._side_bar
    assert dialog._footerBar.height() == dialog._bar_extent(False)

    dialog.resize(1920, 1009)
    qtbot.waitUntil(lambda: dialog.size() == QSize(1920, 1009))
    assert dialog._side_bar
    bar, screen = dialog._footerBar.geometry(), dialog._screen.geometry()
    assert bar.left() > screen.right() and bar.height() == dialog.height()
    assert bar.width() == dialog._bar_extent(True)
    _, chrome_height = dialog._picture_chrome()
    assert dialog._rdp.height() > dialog.height() - dialog._bar_extent(False) - chrome_height
    _assert_desktop_fits(dialog)

    dialog.resize(normal)
    qtbot.waitUntil(lambda: dialog.size() == normal)
    assert not dialog._side_bar
    assert dialog._footerBar.geometry().top() > dialog._screen.geometry().bottom()
    assert dialog._footerBar.height() == dialog._bar_extent(False)
    _assert_desktop_fits(dialog)


def test_side_bar_wraps_status_instead_of_eliding(qtbot, screen_dialog):
    from PySide6.QtCore import QSize

    dialog = screen_dialog
    message = "会话身份已变化，请在 Windows 中检查分身"
    dialog._report(message)
    dialog.resize(1920, 1009)
    qtbot.waitUntil(lambda: dialog.size() == QSize(1920, 1009) and dialog._side_bar)
    label = dialog._status
    qtbot.waitUntil(lambda: "\n" in label.text())
    lines = label.text().split("\n")
    assert "".join(lines).replace(" ", "") == message.replace(" ", "")  # 换行显示全文，不省略
    assert all(label.fontMetrics().horizontalAdvance(line) <= label.width() for line in lines)
    assert label.toolTip() == ""
    qtbot.waitUntil(lambda: label.height() >= label.sizeHint().height())  # 每一行都显示得下

    dialog.resize(960, 609)
    qtbot.waitUntil(lambda: not dialog._side_bar)
    assert "\n" not in label.text()


def test_intro_page_keeps_bottom_bar_in_wide_window(qtbot, screen_dialog):
    from PySide6.QtCore import QSize

    dialog = screen_dialog
    dialog.resize(1920, 1009)
    qtbot.waitUntil(lambda: dialog.size() == QSize(1920, 1009) and dialog._side_bar)
    dialog.showMaximized()  # 最大化时换页不改窗口尺寸
    dialog._set_screen_visible(False)
    assert dialog.size() == QSize(1920, 1009) and not dialog._side_bar


def test_page_switch_while_maximized_resizes_after_restore(qtbot):
    from PySide6.QtWidgets import QWidget
    from app.tools import desktop_twin as ui

    parent = QWidget()
    qtbot.addWidget(parent)
    dialog = ui.DesktopTwinDialog(parent, Mock())
    dialog._timer.stop()
    dialog.show()
    dialog.showMaximized()
    size = dialog.size()

    dialog._set_screen_visible(True)
    assert dialog.isMaximized() and dialog.size() == size  # 不改尺寸，否则会打乱最大化状态
    dialog.showNormal()
    qtbot.waitUntil(lambda: dialog.height() == dialog._height_for_desktop(dialog.width()))
    _assert_desktop_fits(dialog)

    dialog.showMinimized()
    dialog._set_screen_visible(False)
    dialog.showNormal()
    qtbot.waitUntil(lambda: dialog.width() == ui._INTRO_WIDTH)
    dialog.close()


def test_reopening_minimized_twin_keeps_it_maximized(qtbot, monkeypatch):
    from PySide6.QtWidgets import QWidget
    from app.tools_interface import ToolsInterface
    from tasks import tool

    monkeypatch.setattr(tool, "start", Mock())
    parent = QWidget()
    parent.runController = Mock()
    qtbot.addWidget(parent)
    page = ToolsInterface(parent)
    page.desktopTwinCard.button.click()
    dialog = page._desktop_twin
    dialog.showMaximized()
    dialog.showMinimized()

    page.desktopTwinCard.button.click()
    assert dialog.isMaximized() and not dialog.isMinimized()
    assert page.closeDesktopTwin()


class SizingLoop:
    """按系统拖动边框的方式驱动 WM_SIZING：被拖动的边取鼠标位置，其余的边沿用上一次调整后的结果。

    结果用 SetWindowPos 设给窗口。窗口超过屏幕允许的最大尺寸时，系统会保留左上角、截短宽高，
    拖左边或上边时本应不动的对边就被挪动了，和真实拖动不同（CI 的屏幕只有 1024×768）。
    所以拖动路径不要让窗口大于开始时的尺寸。
    """

    def __init__(self, dialog, edge):
        import win32con
        import win32gui

        self.dialog = dialog
        self.hwnd = int(dialog.winId())
        self.edge = edge
        self.start = win32gui.GetWindowRect(self.hwnd)
        self._left = edge in (win32con.WMSZ_LEFT, win32con.WMSZ_TOPLEFT, win32con.WMSZ_BOTTOMLEFT)
        self._right = edge in (win32con.WMSZ_RIGHT, win32con.WMSZ_TOPRIGHT, win32con.WMSZ_BOTTOMRIGHT)
        self._top = edge in (win32con.WMSZ_TOP, win32con.WMSZ_TOPLEFT, win32con.WMSZ_TOPRIGHT)
        self._bottom = edge in (win32con.WMSZ_BOTTOM, win32con.WMSZ_BOTTOMLEFT, win32con.WMSZ_BOTTOMRIGHT)
        self._send(win32con.WM_ENTERSIZEMOVE)

    def _send(self, message, wparam=0, lparam=0):
        import ctypes
        from ctypes import wintypes
        from shiboken6 import VoidPtr

        msg = wintypes.MSG(self.hwnd, message, wparam, lparam)
        return self.dialog.nativeEvent(b"windows_generic_MSG", VoidPtr(ctypes.addressof(msg)))

    def move(self, x, y):
        """鼠标移到 (x, y)，返回窗口调整后的矩形。"""
        import ctypes
        from ctypes import wintypes
        import win32con
        import win32gui
        from PySide6.QtWidgets import QApplication

        left, top, right, bottom = win32gui.GetWindowRect(self.hwnd)
        left, right = (x if self._left else left), (x if self._right else right)
        top, bottom = (y if self._top else top), (y if self._bottom else bottom)
        rect = wintypes.RECT(left, top, right, bottom)
        assert self._send(win32con.WM_SIZING, self.edge, ctypes.addressof(rect)) == (True, 1)
        win32gui.SetWindowPos(self.hwnd, 0, rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top,
                              win32con.SWP_NOZORDER | win32con.SWP_NOACTIVATE)
        QApplication.processEvents()
        return rect.left, rect.top, rect.right, rect.bottom

    def finish(self):
        import win32con

        self._send(win32con.WM_EXITSIZEMOVE)


def test_corner_drag_follows_the_mouse_without_jumping(screen_dialog):
    """拖角时宽高不能按与当前尺寸的差值轮流修正，否则鼠标不动窗口也会在两个尺寸之间来回跳。"""
    import math
    import win32con

    slack = math.ceil(2 * screen_dialog.devicePixelRatioF())
    loop = SizingLoop(screen_dialog, win32con.WMSZ_BOTTOMRIGHT)
    x, y = loop.start[2], loop.start[3]
    # 横向为主往里收、纵向为主往里收、再往外拉。窗口始终不大于开始时的尺寸，见 SizingLoop
    for dx, dy in [(-6, -1)] * 20 + [(-1, -6)] * 20 + [(5, 2)] * 20:
        x, y = x + dx, y + dy
        rect = loop.move(x, y)
        assert loop.move(x, y) == rect  # 鼠标不动，窗口也不动
        assert rect[:2] == loop.start[:2]  # 对角不动
        # 窗口刚好包住鼠标：一个方向贴着鼠标，另一个方向不小于鼠标位置
        assert rect[2] >= x - slack and rect[3] >= y - slack
        assert min(rect[2] - x, rect[3] - y) <= slack
    loop.finish()
    _assert_desktop_fits(screen_dialog)


@pytest.mark.parametrize("edge", ["RIGHT", "BOTTOM", "LEFT", "TOP"])
def test_edge_drag_returns_to_start_without_drift(screen_dialog, edge):
    import win32con

    loop = SizingLoop(screen_dialog, getattr(win32con, f"WMSZ_{edge}"))
    left, top, right, bottom = loop.start
    x, y = (left, top) if edge in ("LEFT", "TOP") else (right, bottom)
    sign = 1 if edge in ("LEFT", "TOP") else -1  # 先往里收再拉回，见 SizingLoop
    for offset in list(range(7, 141, 7)) + list(range(133, 0, -7)):
        rect = loop.move(x + sign * offset, y + sign * offset)
        if edge in ("LEFT", "RIGHT"):
            assert abs((rect[1] + rect[3]) - (top + bottom)) <= 1  # 以开始拖动时的中线上下居中
        else:
            assert abs((rect[0] + rect[2]) - (left + right)) <= 1
    # 拖回原处，窗口回到原来的位置和大小；按高度反推宽度时取整可能差 1 像素
    assert all(abs(a - b) <= 1 for a, b in zip(loop.move(x, y), loop.start))
    loop.finish()


def test_reconnect_keeps_the_existing_gui(qtbot, monkeypatch):
    from PySide6.QtWidgets import QWidget
    from app.tools import desktop_twin as ui
    from utils.windows_session import SessionIdentity

    parent = QWidget()
    qtbot.addWidget(parent)
    dialog = ui.DesktopTwinDialog(parent, Mock())
    dialog._session = identity = SessionIdentity(2, 200)
    dialog._connect_until = float("inf")
    dialog._rdp._events.logged_on = True
    monkeypatch.setattr(ui, "owned_session_info", lambda _: SimpleNamespace(active=True))
    dialog._open_assistant = Mock()

    dialog._poll_connection(0)

    assert dialog._connected and dialog._session == identity
    dialog._open_assistant.assert_not_called()
    dialog._session = None
    dialog.close()


@pytest.mark.parametrize("session_matches", [True, False])
def test_recover_disconnected_session_from_new_window(qtbot, monkeypatch, session_matches):
    from PySide6.QtWidgets import QWidget
    from app.tools import desktop_twin as ui
    from utils.windows_session import SessionIdentity

    identity = SessionIdentity(6, 200)
    monkeypatch.setattr(ui, "disconnected_child_session", lambda: identity)
    lease, child_lease = Mock(), Mock()
    reserve_recovery = Mock(return_value=lease)
    reserve_child = Mock(return_value=child_lease)
    monkeypatch.setattr(ui, "reserve_disconnected_child", reserve_recovery)
    monkeypatch.setattr(ui, "reserve_connection", reserve_child)
    monkeypatch.setattr(ui, "child_sessions_enabled", lambda: True)
    session_info = Mock(return_value=SimpleNamespace(active=False))
    monkeypatch.setattr(ui, "owned_session_info", session_info)
    logoff = Mock()
    monkeypatch.setattr(ui, "logoff_owned_session", logoff)

    parent = QWidget()
    qtbot.addWidget(parent)
    dialog = ui.DesktopTwinDialog(parent, Mock())
    dialog._rdp.prepare = Mock()
    dialog._rdp.connect_child = Mock()
    dialog._rdp.dispose = Mock()
    dialog._open_assistant = Mock()
    dialog.show()
    assert dialog._connect_button.text() == ui.tr("重新连接")
    assert dialog._logoff_button.isVisible()

    dialog._connect_button.click()
    reserve_recovery.assert_called_once_with(identity)
    dialog._rdp.connect_child.assert_called_once()
    assert not dialog._logoff_button.isVisible()
    dialog._rdp._events.logged_on = True
    dialog._poll_connection(0)
    assert dialog._connect_until and not dialog._connected
    dialog._open_assistant.assert_not_called()
    session_info.return_value = SimpleNamespace(active=True) if session_matches else None
    dialog._poll_connection(0)

    if session_matches:
        assert dialog._connected and dialog._session == identity
        assert dialog._replace_assistant
        reserve_child.assert_called_once_with(identity.session_id)
        dialog._open_assistant.assert_called_once_with()
        lease.Close.assert_not_called()
        dialog._session = None
    else:
        assert not dialog.active and not dialog._connected and dialog._session is None
        assert dialog._recovery_session == identity and dialog._logoff_button.isVisible()
        reserve_child.assert_not_called()
        dialog._open_assistant.assert_not_called()
        lease.Close.assert_called_once_with()
    logoff.assert_not_called()
    dialog.close()


def test_open_recovery_window_updates_when_child_disconnects(qtbot, monkeypatch):
    from PySide6.QtWidgets import QWidget
    from app.tools import desktop_twin as ui
    from utils.windows_session import SessionIdentity

    candidate = Mock(return_value=None)
    monkeypatch.setattr(ui, "disconnected_child_session", candidate)
    parent = QWidget()
    qtbot.addWidget(parent)
    dialog = ui.DesktopTwinDialog(parent, Mock())
    dialog.show()
    assert dialog._connect_button.text() == ui.tr("启动分身")

    candidate.return_value = SessionIdentity(6, 200)
    dialog._poll()
    assert dialog._connect_button.text() == ui.tr("重新连接")
    assert dialog._logoff_button.isVisible()
    assert not dialog.active
    dialog.close()


def test_recovery_waits_for_old_gui_before_starting_new_one(qtbot, monkeypatch):
    from PySide6.QtWidgets import QWidget
    from app.tools import desktop_twin as ui
    from utils.windows_session import SessionIdentity

    parent = QWidget()
    qtbot.addWidget(parent)
    dialog = ui.DesktopTwinDialog(parent, Mock())
    dialog._session = SessionIdentity(6, 200)
    dialog._connected = True
    dialog._child_lease = Mock()
    dialog._replace_assistant = True
    dialog._contact_assistant = Mock(side_effect=[True, False, False])
    launcher = Mock()
    monkeypatch.setattr(ui, "ScheduledLauncher", lambda: launcher)

    dialog._open_assistant()
    dialog._contact_assistant.assert_called_once_with(b'{"action":"quit-desktop-twin"}')
    launcher.start.assert_not_called()

    dialog._poll()
    launcher.start.assert_called_once_with(dialog._session)
    assert not dialog._replace_assistant
    dialog._session = None
    dialog.close()


@pytest.mark.parametrize("outcome", ["success", "timeout", "changed"])
def test_logoff_from_recovery_window(qtbot, monkeypatch, outcome):
    from PySide6.QtWidgets import QWidget
    from app.tools import desktop_twin as ui
    from utils.windows_session import SessionIdentity

    identity = SessionIdentity(6, 200)
    candidate = Mock(return_value=identity)
    lease = Mock()
    reserve = Mock(return_value=lease)
    if outcome == "changed":
        reserve.side_effect = RuntimeError("分身会话已变化")
    monkeypatch.setattr(ui, "disconnected_child_session", candidate)
    monkeypatch.setattr(ui, "reserve_disconnected_child", reserve)
    logoff = Mock(return_value=True)
    monkeypatch.setattr(ui, "logoff_owned_session", logoff)
    monkeypatch.setattr(ui, "session_exists", lambda _: True)

    parent = QWidget()
    qtbot.addWidget(parent)
    check_ready = Mock(side_effect=RuntimeError("主桌面任务仍在运行"))
    dialog = ui.DesktopTwinDialog(parent, Mock(), check_ready)
    dialog._ask = Mock()
    dialog._rdp.prepare = Mock()
    dialog.show()

    dialog._logoff_button.click()
    reserve.assert_called_once_with(identity)
    check_ready.assert_not_called()
    dialog._rdp.prepare.assert_not_called()
    dialog._ask.assert_not_called()
    if outcome == "changed":
        logoff.assert_not_called()
        assert dialog._error == "分身会话已变化"
    else:
        logoff.assert_called_once_with(identity)
        assert not dialog._connect_button.isEnabled()
        assert not dialog.close()
        assert dialog.isVisible()
        dialog._poll()
        lease.Close.assert_not_called()
        if outcome == "success":
            candidate.return_value = None
            monkeypatch.setattr(ui, "session_exists", lambda _: False)
        else:
            dialog._logoff_until = 0.1
        dialog._poll()
        lease.Close.assert_called_once_with()
        assert dialog.isVisible() and dialog._connect_button.isEnabled()
        if outcome == "success":
            assert dialog._connect_button.text() == ui.tr("启动分身")
            assert not dialog._logoff_button.isVisible()
        else:
            assert dialog._logoff_button.isVisible()
            assert dialog._error == ui.tr("等待分身注销超时")
    dialog.close()


def test_host_leaves_manual_and_scheduled_tasks_to_child():
    from app.content.run_controller import RunController

    host = SimpleNamespace(_desktop_twin_hosting=True, appendLog=Mock())
    assert RunController.runScheduledTask(host, {"program": "self", "args": "daily"}) is False
    RunController._checkScheduledTime(host)
    RunController.startTask(host, "daily")
    host.appendLog.assert_called_once()


@pytest.fixture
def main_window(qtbot, monkeypatch, tmp_path):
    """真实主窗口；只替换启动检查、托盘和后台定时，不连接分身也不写配置。"""
    from copy import deepcopy
    from app import main_window as module
    from module.config import cfg
    from tasks import tool

    def build():
        monkeypatch.setattr(cfg, "config", deepcopy(cfg.config))
        monkeypatch.setattr(cfg, "config_path", str(tmp_path / "config.yaml"))
        monkeypatch.setattr(cfg, "save_config", Mock())
        monkeypatch.setattr(cfg, "writes_suspended", False)
        monkeypatch.setattr(tool, "start", Mock())
        monkeypatch.setattr(tool, "stop_plot", Mock())
        monkeypatch.setattr(module, "checkThemeChange", lambda _: Mock())
        monkeypatch.setattr(module, "checkUpdate", lambda *a, **k: None)
        monkeypatch.setattr(module, "checkAnnouncement", lambda *a, **k: None)
        monkeypatch.setattr(module, "disclaimer", lambda *a, **k: None)
        monkeypatch.setattr(module.MainWindow, "initSystemTray",
                            lambda self: setattr(self, "_tray_actions", [Mock() for _ in range(4)]))
        monkeypatch.setattr(module.MainWindow, "closeEvent", lambda self, event: event.accept())
        monkeypatch.setattr(module.RunController, "_RunController__initShortcut", lambda _: None)
        monkeypatch.setattr(module.RunController, "_migrate_legacy_schedule", lambda _: None)
        monkeypatch.setattr(module.RunController, "_startScheduleTimer", lambda _: None)
        monkeypatch.setattr(module.RunController, "_initOverlayMonitor", lambda _: None)
        window = module.MainWindow(start_minimized_to_tray=True)
        qtbot.addWidget(window)
        window.show()
        qtbot.wait(10)
        return window

    yield build


def test_host_window_explains_why_pages_are_disabled(main_window, qtbot, monkeypatch):
    from app.tools import desktop_twin as ui

    window = main_window()
    window.toolsInterface.openDesktopTwin = Mock()
    assert window._desktop_twin_notice is None

    window.setDesktopTwinHosting(True)
    notice = window._desktop_twin_notice
    assert notice.isVisible() and not window.homeInterface.isEnabled()
    save = window.homeInterface.model.config.save_config
    save.reset_mock()
    window.homeInterface.model.refresh()
    assert not window.homeInterface.shortcutsCard.editLink.isEnabled()
    save.assert_not_called()
    assert notice.titleLabel.text() == ui.tr("桌面分身运行中")
    assert not notice.iconWidget.accent
    assert notice.geometry().bottom() < window.stackedWidget.geometry().top()
    assert window.toolsInterface.desktopTwinCard.isEnabled()
    assert not window.toolsInterface.twinPill.isHidden()
    assert window.toolsInterface.twinPill.text() == ui.tr("运行中")
    assert not window.toolsInterface.gameScreenshotCard.fileButton.isEnabled()
    run_page = window.logInterface
    window.stackedWidget.setAnimationEnabled(False)
    window.switchTo(run_page)
    run_page.showPage("current")
    panel = run_page.currentPage.log
    assert panel.isEnabled() and not run_page.currentPage.card.isEnabled()
    assert not run_page.historyPage.retryButton.isEnabled() and not run_page.schedulePage.isEnabled()
    window.runController._append("12:34:56 | DEBUG | 分身调试信息\n")
    panel.chips["all"].click()
    qtbot.waitUntil(lambda: "分身调试信息" in panel.view.toPlainText())
    copy = Mock()
    monkeypatch.setattr("utils.clipboard.copy", copy)
    panel.copyButton.click()
    copy.assert_called_once_with(panel.view.toPlainText())
    notice.openButton.click()
    window.toolsInterface.openDesktopTwin.assert_called_once()

    # 快捷方式等外部入口请求任务时给出提示，而不是没有任何反应
    from app import main_window as module
    warning = Mock()
    window.runController.startTask = Mock()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(module.InfoBar, "warning", warning)
        window._onStartTask("daily")
    warning.assert_called_once()
    window.runController.startTask.assert_not_called()

    window.setDesktopTwinHosting(False)
    assert not notice.isVisible() and window.homeInterface.isEnabled()
    assert run_page.currentPage.card.isEnabled() and run_page.schedulePage.isEnabled()
    assert window.toolsInterface.twinPill.isHidden()
    assert window.toolsInterface.gameScreenshotCard.fileButton.isEnabled()
    window.hide()


def test_twin_title_bar_marks_the_child_assistant(main_window, monkeypatch):
    from app.components.pill_label import PillLabel

    monkeypatch.setenv("MARCH7TH_DESKTOP_TWIN", "2 200 1 1")
    window = main_window()
    badges = window.titleBar.findChildren(PillLabel)
    assert len(badges) == 1 and badges[0].isVisible()
    assert window.titleBar.titleLabel.text() == window._baseTitleBarText()
    assert "·" not in window._baseTitleBarText()
    window.hide()


def test_hidden_twin_is_muted_and_restored_when_shown(qtbot):
    from PySide6.QtWidgets import QWidget
    from app.tools import desktop_twin as ui
    from utils.windows_session import SessionIdentity

    parent = QWidget()
    qtbot.addWidget(parent)
    dialog = ui.DesktopTwinDialog(parent, Mock())
    dialog._timer.stop()
    audio = dialog._audio
    dialog.show()
    dialog.hide()
    assert audio.calls == []  # 没有分身时隐藏窗口不静音

    dialog._session = SessionIdentity(2, 200)
    dialog._connected = True
    dialog.show()
    dialog.hide()
    assert audio.muting
    dialog._check_audio(10 ** 9)  # 隐藏期间补静音新出现的会话
    assert audio.calls == ["mute", "mute"]
    dialog.show()
    assert not audio.muting and audio.calls[-1] == "restore"

    dialog.showMinimized()  # 最小化同样看不见窗口
    assert audio.muting
    dialog.showNormal()
    assert not audio.muting

    dialog.hide()
    dialog._session = None
    dialog._cancel_connection()  # 隐藏期间分身被注销，也要恢复
    assert not audio.muting
    dialog.close()


def test_hiding_parks_rdp_control_and_showing_restores_it(qtbot):
    from PySide6.QtWidgets import QWidget
    from app.tools import desktop_twin as ui

    parent = QWidget()
    qtbot.addWidget(parent)
    dialog = ui.DesktopTwinDialog(parent, Mock())
    dialog._timer.stop()
    dialog.show()
    dialog._rdp.park = Mock()
    dialog._rdp.unpark = Mock()

    # 隐藏只改变可见性时，控件窗口仍留在原矩形，客户端会继续把分身里的光标换算到主桌面
    dialog.hide()
    dialog._rdp.park.assert_called_once_with()

    dialog.show()
    dialog._rdp.unpark.assert_called_once_with()
    dialog.close()


def test_minimizing_parent_parks_rdp_control_and_restoring_unparks_it(qtbot):
    import ctypes
    from ctypes import wintypes
    import win32con
    from PySide6.QtWidgets import QWidget
    from shiboken6 import VoidPtr
    from app.tools import desktop_twin as ui

    parent = QWidget()
    qtbot.addWidget(parent)
    dialog = ui.DesktopTwinDialog(parent, Mock())
    dialog._timer.stop()
    dialog.show()
    hwnd = int(dialog.winId())
    dialog._rdp.park = Mock()
    dialog._rdp.unpark = Mock()

    def send_show_window(shown, status):
        msg = wintypes.MSG(hwnd, win32con.WM_SHOWWINDOW, int(shown), status)
        dialog.nativeEvent(b"windows_generic_MSG", VoidPtr(ctypes.addressof(msg)))

    # 主窗口最小化时 Windows 仅发送 WM_SHOWWINDOW(SW_PARENTCLOSING)，Qt 不会触发 hideEvent
    send_show_window(False, win32con.SW_PARENTCLOSING)
    dialog._rdp.park.assert_called_once_with()
    dialog._rdp.unpark.assert_not_called()

    send_show_window(True, win32con.SW_PARENTOPENING)
    dialog._rdp.unpark.assert_called_once_with()

    # 普通 lParam=0 的 WM_SHOWWINDOW 不应重复触发停靠/恢复（由 hideEvent/showEvent 处理）
    dialog._rdp.park.reset_mock()
    dialog._rdp.unpark.reset_mock()
    send_show_window(False, 0)
    send_show_window(True, 0)
    dialog._rdp.park.assert_not_called()
    dialog._rdp.unpark.assert_not_called()

    # 分身本身已手动隐藏或最小化时，收到 SW_PARENTOPENING 不应误把控件搬回桌面
    dialog.hide()
    dialog._rdp.unpark.reset_mock()
    send_show_window(True, win32con.SW_PARENTOPENING)
    dialog._rdp.unpark.assert_not_called()

    dialog.show()
    dialog.showMinimized()
    dialog._rdp.unpark.reset_mock()
    send_show_window(True, win32con.SW_PARENTOPENING)
    dialog._rdp.unpark.assert_not_called()
    dialog.close()


def test_manual_mute_survives_hiding_until_unmuted_or_session_ends(qtbot):
    from PySide6.QtWidgets import QWidget
    from app.tools import desktop_twin as ui
    from utils.windows_session import SessionIdentity

    parent = QWidget()
    qtbot.addWidget(parent)
    dialog = ui.DesktopTwinDialog(parent, Mock())
    dialog._timer.stop()
    dialog.show()
    button = dialog._mute_button
    assert not button.isVisible()
    dialog._session = SessionIdentity(2, 200)
    dialog._connected = True
    dialog.retranslateUi()
    assert button.isVisible() and not button.isChecked() and not dialog._audio.muting
    assert button.text() == ui.tr("声音开启") and button.toolTip() == ui.tr("静音")

    button.click()
    assert dialog.isVisible() and dialog._audio.muting
    assert button.text() == ui.tr("声音关闭") and button.toolTip() == ui.tr("取消静音")
    dialog.hide()
    dialog.show()
    dialog.showMinimized()
    dialog.showNormal()
    assert dialog._audio.muting and "restore" not in dialog._audio.calls

    button.click()
    assert not dialog._audio.muting and button.text() == ui.tr("声音开启")
    button.click()
    dialog._session = None
    dialog._cancel_connection()
    assert not dialog._audio.muting and not button.isChecked()
    dialog.close()


@pytest.mark.parametrize("failure_at", ["marker", "enumeration"])
def test_manual_mute_failure_restores_button_and_allows_retry(qtbot, monkeypatch, failure_at):
    from PySide6.QtWidgets import QWidget
    from app.tools import desktop_twin as ui
    from app.tools.process_audio import ProcessAudioMuter

    volume = Mock()
    volume.muted.return_value = False
    fail_once = Mock(side_effect=[PermissionError("mute failed"), None])

    def visit_sessions(pid, apply):
        apply("rdp", volume)
        if failure_at == "enumeration" and audio.muting:
            fail_once()  # 一个会话已静音，枚举后续会话时失败。

    audio = ProcessAudioMuter(visit_sessions=visit_sessions)
    if failure_at == "marker":
        monkeypatch.setattr(audio, "_write_marker", fail_once)
    parent = QWidget()
    qtbot.addWidget(parent)
    log = Mock()
    dialog = ui.DesktopTwinDialog(parent, log)
    dialog._audio = audio
    dialog._connected = True
    dialog.retranslateUi()
    button = dialog._mute_button

    button.click()
    assert not button.isChecked() and button.text() == ui.tr("声音开启")
    assert button.toolTip() == ui.tr("静音") and not audio.muting
    log.appendLog.assert_called_once()
    if failure_at == "enumeration":
        volume.set_muted.assert_called_with(False)

    button.click()
    assert audio.muting and button.isChecked() and button.text() == ui.tr("声音关闭")
    volume.set_muted.assert_called_with(True)
    button.click()
    volume.set_muted.assert_called_with(False)


@pytest.fixture
def audio_dialog(qtbot, tmp_path):
    from app.tools import desktop_twin as ui
    from app.tools.process_audio import ProcessAudioMuter

    sessions = {}

    def visit_sessions(pid, apply):
        for instance, volume in sessions.items():
            apply(instance, volume)

    dialog = ui.DesktopTwinDialog(None, Mock())
    dialog._timer.stop()
    dialog._audio = ProcessAudioMuter(visit_sessions=visit_sessions, marker=str(tmp_path / "muted"))
    dialog.show()
    dialog._connected = True
    dialog.retranslateUi()
    yield dialog, sessions
    dialog._session = None
    dialog.close()


@pytest.mark.parametrize("from_hidden", [False, True], ids=["button", "show-window"])
def test_unmute_failure_keeps_button_off_and_allows_retry(audio_dialog, from_hidden):
    from app.tools import desktop_twin as ui
    from utils.windows_session import SessionIdentity

    dialog, sessions = audio_dialog
    button = dialog._mute_button
    volume = sessions["rdp"] = Mock()
    volume.muted.return_value = False

    def set_muted(muted):
        if not muted and volume.set_muted.call_count == 2:
            raise OSError("restore failed")
        volume.muted.return_value = muted

    volume.set_muted.side_effect = set_muted
    if from_hidden:
        dialog._session = SessionIdentity(2, 200)
        dialog.hide()
        dialog.show()
    else:
        button.click()
        button.click()

    assert volume.muted.return_value and button.isChecked()
    assert button.text() == ui.tr("声音关闭") and button.toolTip() == ui.tr("取消静音")
    dialog._poll()
    assert volume.set_muted.call_args_list == [call(True), call(False)]

    button.click()
    assert not volume.muted.return_value and not button.isChecked()
    assert button.text() == ui.tr("声音开启") and button.toolTip() == ui.tr("静音")
    assert volume.set_muted.call_args_list == [call(True), call(False), call(False)]
    dialog._log.appendLog.assert_called_once()


def test_mute_poll_retries_new_audio_session_after_first_write_fails(audio_dialog, monkeypatch):
    from app.tools import desktop_twin as ui

    dialog, sessions = audio_dialog
    button = dialog._mute_button
    button.click()  # 播放前静音，还没有音频会话。
    volume = sessions["rdp"] = Mock()
    volume.muted.return_value = False
    other = sessions["other"] = Mock()
    other.muted.return_value = False

    def set_muted(muted):
        if volume.set_muted.call_count == 1:
            raise OSError("mute failed")
        volume.muted.return_value = muted

    volume.set_muted.side_effect = set_muted
    monkeypatch.setattr(ui, "time", SimpleNamespace(monotonic=Mock(side_effect=[10, 11])))
    dialog._poll()
    assert not volume.muted.return_value
    assert button.isChecked() and button.text() == ui.tr("声音关闭")
    other_writes_after_failure = other.set_muted.call_args_list.copy()

    dialog._poll()
    assert volume.muted.return_value
    assert other_writes_after_failure == [call(True)]
    assert other.set_muted.call_args_list == [call(True)]
    assert volume.set_muted.call_args_list == [call(True), call(True)]
    volume.muted.assert_called_once_with()

    button.click()
    assert not volume.muted.return_value and button.text() == ui.tr("声音开启")
    dialog._log.appendLog.assert_called_once()


def test_stale_mute_is_cleared_once_twin_is_visible_and_connected(qtbot):
    from PySide6.QtWidgets import QWidget
    from app.tools import desktop_twin as ui

    parent = QWidget()
    qtbot.addWidget(parent)
    dialog = ui.DesktopTwinDialog(parent, Mock())
    dialog._timer.stop()
    audio = dialog._audio
    audio.stale = True
    dialog.show()
    dialog._check_audio(1)
    assert "clear_stale" not in audio.calls  # 还没连上，没有会话可解除
    dialog._connected = True
    dialog._check_audio(10)
    assert audio.calls == ["clear_stale"]
    dialog._connected = False
    dialog.close()


def test_tray_menu_shrinks_after_text_gets_shorter(qtbot):
    from PySide6.QtGui import QAction
    from qfluentwidgets import SystemTrayMenu
    from app.main_window import fit_menu_width

    menu = SystemTrayMenu()
    qtbot.addWidget(menu)
    twin = QAction("桌面分身", menu)
    menu.addAction(QAction("显示主界面", menu))
    menu.addAction(twin)
    width = menu.width()
    twin.setText("桌面分身（运行中）")
    assert menu.width() > width
    twin.setText("桌面分身")
    fit_menu_width(menu)
    assert menu.width() == width


def test_twin_notice_icon_uses_info_color(main_window, monkeypatch):
    from app.common.design_tokens import LIGHT_INFO_ICON
    from module.config import cfg

    monkeypatch.setitem(cfg.config, "ui_theme", "light")
    window = main_window()
    notice = window._ensureDesktopTwinNotice()
    image = notice.iconWidget.grab().toImage()
    scale = image.devicePixelRatio()
    assert image.pixelColor(round(3 * scale), round(8 * scale)).name() == LIGHT_INFO_ICON


def test_rdp_control_prepares_windows_key_and_finds_input_window(qtbot, monkeypatch):
    import pywintypes
    from app.tools import rdp_control as rdp_mod

    control = rdp_mod.RdpControl()
    qtbot.addWidget(control)
    control.prepare()
    try:
        assert int(control._client.AdvancedSettings8.EnableWindowsKey) == 1
    finally:
        control.dispose()

    # _find_input_hwnd 优先匹配 IHWindowClass，其次按标题匹配，找不到时退回宿主窗口。
    monkeypatch.setattr(rdp_mod.win32gui, "IsWindow", lambda hwnd: hwnd == 100)
    children = [(101, "UIMainClass", ""), (102, "Static", "Input Capture Window"), (103, "IHWindowClass", "")]

    def fake_enum(host, cb, param):
        for hwnd, _, _ in children:
            if not cb(hwnd, param):
                break

    monkeypatch.setattr(rdp_mod.win32gui, "EnumChildWindows", fake_enum)
    monkeypatch.setattr(rdp_mod.win32gui, "GetClassName", lambda h: dict((c[0], c[1]) for c in children)[h])
    monkeypatch.setattr(rdp_mod.win32gui, "GetWindowText", lambda h: dict((c[0], c[2]) for c in children)[h])
    assert rdp_mod._find_input_hwnd(100) == 103

    children.pop()
    assert rdp_mod._find_input_hwnd(100) == 102
    children.pop()
    assert rdp_mod._find_input_hwnd(100) == 100

    # focus_input 遇到 SetFocus 异常或焦点未落到目标窗口时返回 False。
    control._hwnd = 100
    monkeypatch.setattr(rdp_mod.win32gui, "SetFocus", Mock())
    monkeypatch.setattr(rdp_mod.win32gui, "GetFocus", lambda: 100)
    assert control.focus_input() is True
    monkeypatch.setattr(rdp_mod.win32gui, "GetFocus", lambda: 999)
    assert control.focus_input() is False
    monkeypatch.setattr(rdp_mod.win32gui, "SetFocus", Mock(side_effect=pywintypes.error(5, "SetFocus", "denied")))
    assert control.focus_input() is False


def test_rdp_control_parks_offscreen_and_restores_geometry(qtbot):
    import win32gui
    from app.tools.rdp_control import _PARK_ORIGIN, RdpControl

    control = RdpControl()
    qtbot.addWidget(control)
    control.resize(480, 270)
    control.show()
    qtbot.wait(100)
    control.prepare()
    try:
        shown = win32gui.GetWindowRect(control._hwnd)
        # 子窗口坐标是 16 位有符号整数，停靠目标应落在合法范围内而非依赖系统截断
        assert -32768 <= _PARK_ORIGIN < 0
        control.park()
        parked = win32gui.GetWindowRect(control._hwnd)
        # 停靠后控件窗口离开桌面，尺寸保持不变
        assert parked[:2] == (shown[0] + _PARK_ORIGIN, shown[1] + _PARK_ORIGIN)
        assert (parked[2] - parked[0], parked[3] - parked[1]) == (shown[2] - shown[0], shown[3] - shown[1])
        assert control._parked is True

        # 停靠期间收到 resizeEvent 也不能把控件搬回桌面
        control.resize(520, 292)
        qtbot.wait(100)
        assert win32gui.GetWindowRect(control._hwnd)[:2] == (shown[0] + _PARK_ORIGIN, shown[1] + _PARK_ORIGIN)

        # 恢复时按当前客户区尺寸搬回原位，不依赖停靠前的快照
        expected = win32gui.GetClientRect(int(control.winId()))
        control.unpark()
        restored = win32gui.GetWindowRect(control._hwnd)
        assert restored[:2] == shown[:2]
        assert win32gui.GetClientRect(control._hwnd)[2:] == expected[2:]
        assert control._parked is False

        # 停靠状态下释放控件应重置停靠标记，后续调用 park/unpark 也应安全无副作用
        control.park()
        assert control._parked is True
        control.dispose()
        assert control._parked is False
        control.park()
        control.unpark()
        assert control._parked is False
    finally:
        control.dispose()


def test_rdp_control_send_keys_com_marshaling_and_chords(qtbot, monkeypatch):
    import ctypes
    from app.tools import rdp_control as rdp_mod

    released = []
    sent = []
    send_hr = [0]

    qi_type = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_char_p, ctypes.POINTER(ctypes.c_void_p))
    rel_type = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)
    send_type = ctypes.WINFUNCTYPE(
        ctypes.c_long, ctypes.c_void_p, ctypes.c_long,
        ctypes.POINTER(ctypes.c_short), ctypes.POINTER(ctypes.c_long),
    )

    ns_vtable = (ctypes.c_void_p * 15)()
    ctrl_vtable = (ctypes.c_void_p * 3)()

    class FakeComObj(ctypes.Structure):
        _fields_ = [("lpVtbl", ctypes.POINTER(ctypes.c_void_p))]

    ns_obj = FakeComObj(ns_vtable)
    ctrl_obj = FakeComObj(ctrl_vtable)

    @qi_type
    def fake_qi(this, iid_ptr, out_ptr):
        assert ctypes.string_at(iid_ptr, 16) == rdp_mod._NON_SCRIPTABLE
        out_ptr[0] = ctypes.addressof(ns_obj)
        return 0

    @rel_type
    def fake_ns_release(this):
        released.append("ns")
        return 0

    @send_type
    def fake_send_keys(this, count, key_up, key_data):
        sent.append(([key_up[i] for i in range(count)], [key_data[i] for i in range(count)]))
        return send_hr[0]

    ctrl_vtable[0] = ctypes.cast(fake_qi, ctypes.c_void_p).value
    ns_vtable[2] = ctypes.cast(fake_ns_release, ctypes.c_void_p).value
    ns_vtable[14] = ctypes.cast(fake_send_keys, ctypes.c_void_p).value

    # 成功发送扩展键与普通键，并释放 IMsRdpClientNonScriptable。
    rdp_mod._send_keys_to_control(
        ctypes.c_void_p(ctypes.addressof(ctrl_obj)),
        [(0x5B, True, False), (0x20, False, False), (0x20, False, True), (0x5B, True, True)],
    )
    assert sent == [([0, 0, -1, -1], [0x015B, 0x20, 0x20, 0x015B])]
    assert released == ["ns"]

    # SendKeys 返回失败 HRESULT 时也会释放接口并抛异常。
    send_hr[0] = -2147467259  # E_FAIL
    with pytest.raises(OSError):
        rdp_mod._send_keys_to_control(ctypes.c_void_p(ctypes.addressof(ctrl_obj)), [(0x0F, False, False)])
    assert released == ["ns", "ns"]

    with pytest.raises(ValueError):
        rdp_mod._send_keys_to_control(ctypes.c_void_p(ctypes.addressof(ctrl_obj)), [])
    with pytest.raises(ValueError):
        rdp_mod._send_keys_to_control(
            ctypes.c_void_p(ctypes.addressof(ctrl_obj)), [(0x0F, False, False)] * 21
        )

    # 未连接或无法获取焦点时拒绝发送。
    control = rdp_mod.RdpControl()
    qtbot.addWidget(control)
    with pytest.raises(RuntimeError, match="尚未连接"):
        control.send_keys([(0x0F, False, False)])

    control._hwnd = 100
    control._client = Mock(Connected=1)
    monkeypatch.setattr(control, "focus_input", lambda: False)
    with pytest.raises(RuntimeError, match="键盘焦点"):
        control.send_keys([(0x0F, False, False)])

    # 高层快捷键方法按正确顺序构造 Ctrl+Alt+Tab 与 Win+D。
    recorded = []
    monkeypatch.setattr(control, "send_keys", lambda strokes: recorded.append(strokes))
    monkeypatch.setattr(rdp_mod, "_vk_to_scan_code", lambda vk, fallback: 0x20)
    control.send_window_switch()
    control.send_show_desktop()
    assert recorded == [
        [(0x1D, False, False), (0x38, False, False), (0x0F, False, False),
         (0x0F, False, True), (0x38, False, True), (0x1D, False, True)],
        [(0x5B, True, False), (0x20, False, False), (0x20, False, True), (0x5B, True, True)],
    ]


def test_assistant_split_button_runs_primary_and_dropdown_shortcuts(qtbot, monkeypatch):
    from PySide6.QtCore import QPoint, QRect, QSize
    from PySide6.QtWidgets import QWidget
    from qfluentwidgets import MenuAnimationType, SplitPushButton
    from app.tools import desktop_twin as ui
    from utils.windows_session import SessionIdentity

    parent = QWidget()
    qtbot.addWidget(parent)
    dialog = ui.DesktopTwinDialog(parent, Mock())
    dialog._timer.stop()
    dialog.show()

    assert isinstance(dialog._assistant_button, SplitPushButton)
    actions = dialog._assistant_menu.actions()
    assert [action.text() for action in actions] == [ui.tr("切换窗口"), ui.tr("显示桌面")]
    assert dialog._assistant_button.flyout is dialog._assistant_menu

    # 未连接时触发下拉菜单项不调用 RDP。
    dialog._rdp.send_window_switch = Mock()
    dialog._rdp.send_show_desktop = Mock()
    dialog._switch_window_action.trigger()
    dialog._show_desktop_action.trigger()
    dialog._rdp.send_window_switch.assert_not_called()
    dialog._rdp.send_show_desktop.assert_not_called()

    # 连接后主按钮仍打开小助手，下拉项分别发送 Ctrl+Alt+Tab 与 Win+D。
    dialog._session = SessionIdentity(2, 200)
    dialog._connected = True
    dialog._set_screen_visible(True)
    dialog.retranslateUi()
    dialog._open_assistant = Mock()
    dialog._assistant_button.button.click()
    dialog._open_assistant.assert_called_once_with()

    dialog._switch_window_action.trigger()
    dialog._rdp.send_window_switch.assert_called_once_with()
    dialog._show_desktop_action.trigger()
    dialog._rdp.send_show_desktop.assert_called_once_with()

    # 快捷键发送失败时仅报告错误，不断开分身；下次发送成功后清除错误提示。
    dialog._rdp.send_window_switch.side_effect = RuntimeError("E_FAIL")
    dialog._switch_window_action.trigger()
    assert dialog._connected
    assert dialog._indicator.level() == "error"
    assert dialog._status.fullText() == ui.tr("无法向分身发送窗口切换快捷键")

    dialog._rdp.send_window_switch.side_effect = None
    dialog._show_desktop_action.trigger()
    assert dialog._error == ""
    assert dialog._indicator.level() == "ok"

    # 侧栏模式下，即使其他按钮更宽，拆分按钮也与它们保持等宽对齐。
    dialog._game_button.setVisible(True)
    dialog._logoff_button.setText("注销当前分身窗口")
    dialog.resize(1920, 1009)
    qtbot.waitUntil(lambda: dialog.size() == QSize(1920, 1009) and dialog._side_bar)
    assert dialog._logoff_button.sizeHint().width() > dialog._assistant_button.sizeHint().width()
    assert dialog._assistant_button.width() == dialog._logoff_button.width()

    # 靠近屏幕底边时向上展开菜单，留有下方空间时向下展开。
    exec_calls = []
    monkeypatch.setattr(dialog._assistant_menu, "exec", lambda pos, aniType=None: exec_calls.append((pos, aniType)))
    fake_screen = Mock(availableGeometry=lambda: QRect(0, 0, 1920, 1040))
    monkeypatch.setattr(dialog._assistant_button, "screen", lambda: fake_screen)

    monkeypatch.setattr(dialog._assistant_button, "mapToGlobal", lambda pt: QPoint(500 + pt.x(), 1000 + pt.y()))
    dialog._assistant_button.showFlyout()
    assert exec_calls[-1][1] == MenuAnimationType.PULL_UP

    monkeypatch.setattr(dialog._assistant_button, "mapToGlobal", lambda pt: QPoint(500 + pt.x(), 400 + pt.y()))
    dialog._assistant_button.showFlyout()
    assert exec_calls[-1][1] == MenuAnimationType.DROP_DOWN

    dialog._session = None
    dialog.close()


def test_desktop_twin_supports_independent_account_plan_and_state_edits(tmp_path, monkeypatch, qtbot):
    from PySide6.QtWidgets import QWidget
    from app.content.account_model import AccountModel
    from module.accounts import layers
    from module.accounts.store import AccountStore
    from module.config.config import Config
    from utils import paths
    from utils.registry import gameaccount

    monkeypatch.setenv("MARCH7TH_DESKTOP_TWIN", "2 200 1 1")
    monkeypatch.setattr(paths, "_layout", paths.select(tmp_path, tmp_path))
    monkeypatch.setattr(gameaccount, "gamereg_uid", lambda _=None: 100000001)
    monkeypatch.setattr(gameaccount, "server_for_path", lambda _=None: "cn")
    cfg_path = tmp_path / "config.yaml"
    cfg_path.write_text("control_backend: local\nweekly_divergent_type: period\n", encoding="utf-8")
    config = Config.__new__(Config)
    Config.__init__(config, "assets/config/version.txt", "assets/config/config.example.yaml", str(cfg_path))
    store = AccountStore(role="ui")
    store.add("100000001", name="账号甲", server="cn")
    store.add("100000002", name="账号乙", server="cn")
    store.update("100000001", plan="independent")
    layers.set_enabled(store, config, True, logged_uid="100000001")
    config.bind_account(None)

    layers.bind_desktop(config, store)
    assert config.bound_account == "100000001"

    # 不显式传入 store，验证分身内默认创建的 AccountStore 就是可写 ui 角色。
    host = QWidget()
    qtbot.addWidget(host)
    model = AccountModel(host, config=config)
    assert model.store.role == "ui"
    assert model.active() and not model.readonly()
    assert model.unsupported_reason() == ""
    assert model.editing().uid == "100000001"

    # 分身内修改独立方案配置和重置任务进度均应落盘生效，不抛 PermissionError。
    config.set_value("weekly_divergent_type", "normal")
    assert config.get_value("weekly_divergent_type") == "normal"
    assert store.read("100000001", "plan.yaml")["weekly_divergent_type"] == "normal"
    assert config.shared_value("weekly_divergent_type") == "period"

    config.set_value("weekly_divergent_timestamp", 0)
    assert store.read("100000001", "state.yaml")["weekly_divergent_timestamp"] == 0

    config.restore_shared("weekly_divergent_type")
    assert "weekly_divergent_type" not in store.read("100000001", "plan.yaml")
    assert config.get_value("weekly_divergent_type") == "period"

    # 分身内可直接切换编辑账号。
    assert model.set_current("100000002").ok
    assert config.bound_account == "100000002"
    assert model.editing().uid == "100000002"


def test_account_switch_bind_failure_blocks_stale_writes_and_recovers(tmp_path, monkeypatch, qtbot):
    from PySide6.QtWidgets import QWidget
    from app.content.account_model import AccountModel
    from module.accounts import layers
    from module.accounts.store import AccountStore
    from module.config.config import Config
    from utils import paths
    from utils.registry import gameaccount

    monkeypatch.setenv("MARCH7TH_DESKTOP_TWIN", "2 200 1 1")
    monkeypatch.setattr(paths, "_layout", paths.select(tmp_path, tmp_path))
    monkeypatch.setattr(gameaccount, "gamereg_uid", lambda _=None: 100000001)
    monkeypatch.setattr(gameaccount, "server_for_path", lambda _=None: "cn")
    cfg_path = tmp_path / "config.yaml"
    cfg_path.write_text("control_backend: local\n", encoding="utf-8")
    config = Config.__new__(Config)
    Config.__init__(config, "assets/config/version.txt", "assets/config/config.example.yaml", str(cfg_path))
    store = AccountStore(role="ui")
    store.add("100000001", name="账号甲", server="cn")
    store.add("100000002", name="账号乙", server="cn")
    store.modify("100000001", "state.yaml", lambda s: s.update(weekly_divergent_timestamp=11111))
    store.modify("100000002", "state.yaml", lambda s: s.update(weekly_divergent_timestamp=22222))
    layers.set_enabled(store, config, True, logged_uid="100000001")

    host = QWidget()
    qtbot.addWidget(host)
    model = AccountModel(host, config=config)
    assert model.current() == "100000001" and config.bound_account == "100000001"

    real_bind = config.bind_account
    fail_once = {"armed": True}

    def flaky_bind(uid, *, runtime=False, store=None):
        if fail_once["armed"] and uid == "100000002":
            fail_once["armed"] = False
            raise OSError("模拟读取乙方案失败")
        return real_bind(uid, runtime=runtime, store=store)

    monkeypatch.setattr(config, "bind_account", flaky_bind)

    outcome = model.set_current("100000002")
    assert not outcome.ok
    assert model.current() == "100000001"
    assert config.bound_account == "100000001"
    assert config._account_binding_blocked is True

    # 绑定处于未完成状态时，不能把重置操作写进甲账号，但无关全局配置仍可正常写入。
    with pytest.raises(RuntimeError, match="尚未加载完成"):
        config.set_value("weekly_divergent_timestamp", 0)
    assert store.read("100000001", "state.yaml")["weekly_divergent_timestamp"] == 11111
    config.set_value("play_audio", True)
    assert config.shared_value("play_audio") is True

    # 故障解除后再次刷新应自动重绑到乙并恢复写入，重置落在乙账号上。
    assert model.refresh() is True
    assert model.current() == "100000002"
    assert config.bound_account == "100000002"
    assert config._account_binding_blocked is False
    config.set_value("weekly_divergent_timestamp", 0)
    assert store.read("100000001", "state.yaml")["weekly_divergent_timestamp"] == 11111
    assert store.read("100000002", "state.yaml")["weekly_divergent_timestamp"] == 0


def test_manual_start_game_respects_switch_method_account_path_and_uid(main_window, tmp_path, monkeypatch):
    from app import main_window as mw
    from module.accounts import layers, snapshots
    from module.accounts.store import AccountStore
    from utils import paths
    from utils.registry import gameaccount
    import tasks.game.starrailcontroller as src

    monkeypatch.setenv("MARCH7TH_DESKTOP_TWIN", "2 200 1 1")
    monkeypatch.setattr(paths, "_layout", paths.select(tmp_path, tmp_path))
    monkeypatch.setattr(mw.cfg, "_account_layer", None)
    monkeypatch.setattr(mw.cfg, "_account_binding_blocked", False)
    cn_exe = tmp_path / "cn" / "StarRail.exe"
    global_exe = tmp_path / "global" / "StarRail.exe"
    cn_exe.parent.mkdir()
    global_exe.parent.mkdir()
    cn_exe.write_bytes(b"")
    global_exe.write_bytes(b"")

    window = main_window()
    window.accountModel.store = AccountStore(role="ui")
    store = window.accountModel.store
    store.set_switch_method("game")
    store.add("100000001", name="国服甲", server="cn", game_path=str(cn_exe), login_hint="138******01")
    store.add("100000002", name="国服乙", server="cn", game_path=str(global_exe), login_hint="138******02")
    # 故意在磁盘保留旧快照，验证 game 模式绝不能回退导入旧快照。
    store.path("100000002", "login.reg").parent.mkdir(parents=True, exist_ok=True)
    store.path("100000002", "login.reg").write_bytes(b"legacy-snapshot")
    monkeypatch.setattr(mw.cfg, "config", {**mw.cfg.config, "control_backend": "local",
                                           "game_path": str(cn_exe), "auto_battle_detect_enable": True,
                                           "game_optimization_enable": True})
    monkeypatch.setattr(gameaccount, "server_for_path", lambda p=None: "cn")
    monkeypatch.setattr(gameaccount, "gamereg_uid", lambda p=None: 100000001)
    layers.set_enabled(store, mw.cfg, True, logged_uid="100000001")
    store.set_current("100000002")
    assert window.accountModel.refresh() is True

    # prepare_login 直接调用也必须拒绝 game 模式。
    assert not window.accountModel.prepare_login("100000002").ok

    import_spy = Mock(side_effect=AssertionError("game 模式不得导入快照"))
    monkeypatch.setattr(snapshots, "switch_login", import_spy)
    monkeypatch.setattr(mw, "show_notice", Mock())
    monkeypatch.setattr("utils.desktop_twin.check_game_config", Mock())

    fake_game = Mock(is_game_running=Mock(return_value=False), game_path=str(cn_exe))
    monkeypatch.setattr(mw, "get_game_controller", lambda: fake_game)
    launched = []

    class DummyThread:
        finished = Mock(connect=Mock())
        finished_signal = Mock(connect=Mock())

        def __init__(self, g, c):
            launched.append(g.game_path)

        def start(self):
            pass

    monkeypatch.setattr(mw, "GameLaunchThread", DummyThread)
    battle_calls = []

    class FakeStarRail:
        def __init__(self, cfg, logger):
            self.game_path = cfg.game_path

        def change_auto_battle(self, status, *, uid=None):
            battle_calls.append((self.game_path, status, uid))

    monkeypatch.setattr(src, "StarRailController", FakeStarRail)

    window.startGame()

    import_spy.assert_not_called()
    assert launched == [str(global_exe)]
    assert battle_calls == [(str(global_exe), True, "100000002")]
    window.hide()


@pytest.mark.parametrize("host_backend", ["cloud", "adb"])
def test_desktop_twin_toggle_multi_account_isolates_cloud_adb_state_and_keeps_reset(tmp_path, monkeypatch, host_backend):
    from module.accounts import layers, runtime
    from module.accounts.files import read_yaml, write_yaml
    from module.accounts.store import AccountStore, _valid_index
    from module.config.config import Config
    from utils.registry import gameaccount

    logged = {"uid": 100000001}
    monkeypatch.setattr(runtime, "running_clients", lambda: [])
    monkeypatch.setattr(gameaccount, "gamereg_uid", lambda _=None: logged["uid"])

    def open_cfg(path):
        instance = Config.__new__(Config)
        Config.__init__(instance, "assets/config/version.txt", "assets/config/config.example.yaml", str(path))
        return instance

    # 1. 主桌面底层是 cloud/adb 时，分身首次开启与关闭均不继承、不回写共享完成进度；
    #    之后回到主桌面切回 local 并复用同一份配置和账号索引开启多账号，也不得把旧 cloud/adb 进度或历史归给本地甲。
    monkeypatch.setenv("MARCH7TH_DESKTOP_TWIN", "2 200 1 1")
    cfg_path = tmp_path / "config.yaml"
    cfg_path.write_text(
        f"control_backend: {host_backend}\nweekly_divergent_timestamp: 12345\nlast_run_timestamp: 0\n",
        encoding="utf-8",
    )
    config = open_cfg(cfg_path)
    store = AccountStore(tmp_path / "accounts", role="ui", storage=tmp_path)
    store.add("100000001", name="本地甲", server="cn")
    store.add("100000002", name="本地乙", server="cn")

    layers.set_enabled(store, config, True, logged_uid="100000001")
    assert "weekly_divergent_timestamp" not in store.read("100000001", "state.yaml")
    assert store.index()["inherited"] is None
    assert store.index()["initial_import_done"] is True
    config.set_value("last_run_timestamp", 99999)
    assert store.read("100000001", "state.yaml")["last_run_timestamp"] == 99999

    layers.set_enabled(store, config, False, logged_uid="100000001")
    assert config.shared_value("last_run_timestamp") == 0
    assert config.shared_value("weekly_divergent_timestamp") == 12345

    monkeypatch.delenv("MARCH7TH_DESKTOP_TWIN", raising=False)
    host_after_disable = open_cfg(cfg_path)
    host_after_disable.set_value("control_backend", "local")
    layers.set_enabled(store, host_after_disable, True, logged_uid="100000001")
    assert "weekly_divergent_timestamp" not in store.read("100000001", "state.yaml")
    assert host_after_disable.get_value("last_run_timestamp") == 99999
    assert store.index()["inherited"] is None

    # 2. 复用同一份共享配置与账号索引：主端 cloud/adb -> 分身首次启用（inherited 为空）-> 回到主端切 local -> 甲关闭多账号。
    #    场景 A：甲未完成每日实训，手动换乙由独立 Config 写入实训时间戳，再切回甲重开多账号，不得把乙的进度带给甲。
    b_dir = tmp_path / "twin_to_local_b_write"
    b_dir.mkdir()
    b_cfg_path = b_dir / "config.yaml"
    b_cfg_path.write_text(
        f"control_backend: {host_backend}\nweekly_divergent_timestamp: 12345\nlast_run_timestamp: 0\n",
        encoding="utf-8",
    )
    b_store = AccountStore(b_dir / "accounts", role="ui", storage=b_dir)
    b_store.add("100000001", name="本地甲", server="cn")
    b_store.add("100000002", name="本地乙", server="cn")

    monkeypatch.setenv("MARCH7TH_DESKTOP_TWIN", "2 200 1 1")
    b_twin_cfg = open_cfg(b_cfg_path)
    layers.set_enabled(b_store, b_twin_cfg, True, logged_uid="100000001")
    assert b_store.index()["inherited"] is None
    assert b_store.index()["initial_import_done"] is True

    monkeypatch.delenv("MARCH7TH_DESKTOP_TWIN", raising=False)
    b_host_cfg = open_cfg(b_cfg_path)
    b_host_cfg.set_value("control_backend", "local")
    b_host_cfg.bind_account("100000001", store=b_store)
    layers.set_enabled(b_store, b_host_cfg, False, logged_uid="100000001")
    assert b_store.index()["inherited"] is None
    assert b_host_cfg.shared_value("shared_state_claim") is not None

    logged["uid"] = 100000002
    b_task_cfg = open_cfg(b_cfg_path)
    b_task_cfg.save_timestamp("last_run_timestamp")
    assert b_task_cfg.shared_value("shared_state_claim") is None
    assert b_task_cfg.shared_value("last_run_timestamp") > 0

    logged["uid"] = 100000001
    layers.set_enabled(b_store, b_host_cfg, True, logged_uid="100000001")
    assert b_host_cfg.get_value("last_run_timestamp") == 0
    assert b_store.read("100000001", "state.yaml").get("last_run_timestamp", 0) == 0
    assert b_store.index()["inherited"] is None

    # 3. 场景 B：同一转换路径下，甲原有 weekly_divergent_timestamp=55555，单账号期间主动清零后重开多账号，必须保留 0。
    c_dir = tmp_path / "twin_to_local_a_reset"
    c_dir.mkdir()
    c_cfg_path = c_dir / "config.yaml"
    c_cfg_path.write_text(
        f"control_backend: {host_backend}\nweekly_divergent_timestamp: 12345\nlast_run_timestamp: 0\n",
        encoding="utf-8",
    )
    c_store = AccountStore(c_dir / "accounts", role="ui", storage=c_dir)
    c_store.add("100000001", name="本地甲", server="cn")
    c_store.add("100000002", name="本地乙", server="cn")

    monkeypatch.setenv("MARCH7TH_DESKTOP_TWIN", "2 200 1 1")
    c_twin_cfg = open_cfg(c_cfg_path)
    layers.set_enabled(c_store, c_twin_cfg, True, logged_uid="100000001")
    c_twin_cfg.set_value("weekly_divergent_timestamp", 55555)

    monkeypatch.delenv("MARCH7TH_DESKTOP_TWIN", raising=False)
    c_host_cfg = open_cfg(c_cfg_path)
    c_host_cfg.set_value("control_backend", "local")
    c_host_cfg.bind_account("100000001", store=c_store)
    layers.set_enabled(c_store, c_host_cfg, False, logged_uid="100000001")
    assert c_host_cfg.shared_value("weekly_divergent_timestamp") == 55555
    assert c_host_cfg.shared_value("shared_state_claim") is not None

    c_host_cfg.set_value("weekly_divergent_timestamp", 0)
    assert c_host_cfg.shared_value("shared_state_claim") is not None
    layers.set_enabled(c_store, c_host_cfg, True, logged_uid="100000001")
    assert c_host_cfg.get_value("weekly_divergent_timestamp") == 0
    assert c_store.read("100000001", "state.yaml")["weekly_divergent_timestamp"] == 0
    assert c_store.index()["inherited"] is None

    # 4. 兼容升级中间态：旧版已分身启用（enabled=True, inherited=None 且无 initial_import_done）时，
    #    主端切 local 关闭多账号后同样标记首次导入结束，且不强行归属旧历史。
    d_dir = tmp_path / "upgrade_midstate"
    d_dir.mkdir()
    d_cfg_path = d_dir / "config.yaml"
    d_cfg_path.write_text("control_backend: local\nweekly_divergent_timestamp: 12345\nlast_run_timestamp: 0\n", encoding="utf-8")
    d_store = AccountStore(d_dir / "accounts", role="ui", storage=d_dir)
    d_store.add("100000001", name="本地甲", server="cn")
    d_store.add("100000002", name="本地乙", server="cn")
    raw_index = read_yaml(d_store.index_path, issue=d_store.issue)
    raw_index.update(enabled=True, current="100000001", inherited=None)
    raw_index.pop("initial_import_done", None)
    write_yaml(d_store.index_path, raw_index)

    d_host_cfg = open_cfg(d_cfg_path)
    d_host_cfg.bind_account("100000001", store=d_store)
    d_host_cfg.set_value("weekly_divergent_timestamp", 55555)
    layers.set_enabled(d_store, d_host_cfg, False, logged_uid="100000001")
    assert d_store.index()["initial_import_done"] is True
    assert d_store.index()["inherited"] is None
    d_host_cfg.set_value("weekly_divergent_timestamp", 0)
    layers.set_enabled(d_store, d_host_cfg, True, logged_uid="100000001")
    assert d_host_cfg.get_value("weekly_divergent_timestamp") == 0
    assert d_store.index()["inherited"] is None

    # 非布尔 initial_import_done 会被索引校验拒绝。
    assert _valid_index({"accounts": [], "enabled": False, "initial_import_done": True}) is True
    assert _valid_index({"accounts": [], "enabled": False, "initial_import_done": "yes"}) is False
    assert _valid_index({"accounts": [], "enabled": False, "initial_import_done": None}) is False

    # 5. 主桌面底层本身是 local 时，真正首次本地启用仍继承旧进度与历史归属；
    #    之后显式重置为 0、单账号期间新完成/清零和换号隔离均正常。
    local_cfg_path = tmp_path / "local_config.yaml"
    local_cfg_path.write_text("control_backend: local\nweekly_divergent_timestamp: 12345\n", encoding="utf-8")
    local_cfg = open_cfg(local_cfg_path)
    local_store = AccountStore(tmp_path / "local_accounts", role="ui", storage=tmp_path)
    local_store.add("100000001", name="本地甲", server="cn")
    local_store.add("100000002", name="本地乙", server="cn")
    layers.set_enabled(local_store, local_cfg, True, logged_uid="100000001")
    assert local_cfg.get_value("weekly_divergent_timestamp") == 12345
    assert local_store.index()["inherited"] == "100000001"
    assert local_store.index()["initial_import_done"] is True
    local_cfg.set_value("weekly_divergent_timestamp", 0)
    assert local_store.read("100000001", "state.yaml")["weekly_divergent_timestamp"] == 0
    layers.set_enabled(local_store, local_cfg, False, logged_uid="100000001")
    assert local_cfg.shared_value("weekly_divergent_timestamp") == 0
    layers.set_enabled(local_store, local_cfg, True, logged_uid="100000001")
    assert local_cfg.get_value("weekly_divergent_timestamp") == 0

    # 关闭多账号后在单账号期间完成的新进度和主动清零，再次开启同一账号时必须同步回来。
    local_cfg.set_value("currencywars_timestamp", 77777)
    layers.set_enabled(local_store, local_cfg, False, logged_uid="100000001")
    local_cfg.set_value("last_run_timestamp", 88888)
    local_cfg.set_value("currencywars_timestamp", 0)
    layers.set_enabled(local_store, local_cfg, True, logged_uid="100000001")
    assert local_cfg.get_value("last_run_timestamp") == 88888
    assert local_cfg.get_value("currencywars_timestamp") == 0

    # 关闭多账号时状态归属甲，但重新开启时登录的是乙，不得把甲的进度同步给乙。
    layers.set_enabled(local_store, local_cfg, False, logged_uid="100000001")
    layers.set_enabled(local_store, local_cfg, True, logged_uid="100000002")
    assert local_cfg.get_value("last_run_timestamp") == 0


def test_host_exit_hosting_recovers_graphics_and_syncs_accounts(main_window, tmp_path, monkeypatch):
    import utils.temporary_graphics as temp_graphics
    from app import main_window as mw
    from module.accounts import layers
    from module.accounts.store import AccountStore
    from utils import paths
    from utils.registry import gameaccount

    monkeypatch.setattr(paths, "_layout", paths.select(tmp_path, tmp_path))
    monkeypatch.setattr(mw.cfg, "_account_layer", None)
    monkeypatch.setattr(mw.cfg, "_account_binding_blocked", False)
    cn_exe = tmp_path / "cn" / "StarRail.exe"
    other_exe = tmp_path / "other" / "StarRail.exe"
    cn_exe.parent.mkdir()
    other_exe.parent.mkdir()
    cn_exe.write_bytes(b"")
    other_exe.write_bytes(b"")

    window = main_window()
    store = AccountStore(role="ui")
    window.accountModel.store = store
    store.add("100000001", name="账号甲", server="cn")
    store.add("100000002", name="账号乙", server="cn")
    store.update("100000001", plan="independent")
    monkeypatch.setattr(gameaccount, "gamereg_uid", lambda p=None: 100000002 if str(p) == str(other_exe) else 100000001)
    monkeypatch.setattr(gameaccount, "server_for_path", lambda p=None: "cn")
    layers.set_enabled(store, mw.cfg, True, logged_uid="100000001")
    assert window.accountModel.refresh() is True

    # 后台账号操作运行中时禁止进入托管。
    window.accountModel._working = True
    with pytest.raises(RuntimeError):
        window.checkDesktopTwinReady()
    window.accountModel._working = False

    recover = Mock()
    monkeypatch.setattr(temp_graphics, "recover_temporary_graphics", recover)

    window.stackedWidget.setAnimationEnabled(False)
    window.switchTo(window.accountsInterface)
    window.setDesktopTwinHosting(True)
    window.accountsInterface.refresh()
    assert not window.accountsInterface.addButton.isEnabled()

    # 托管期间主桌面刷新必须走只读 observer，不清理旧键、不迁移旧文件。
    plan_file = store.path("100000001", "plan.yaml")
    plan_file.write_text("daily_himeko_try_enable: true\nweekly_divergent_type: normal\n", encoding="utf-8")
    before_plan = plan_file.read_bytes()
    window.accountModel.refresh()
    assert plan_file.read_bytes() == before_plan

    # 模拟分身在磁盘把刷新时间改为 15 点。
    twin_store = AccountStore(role="ui")
    twin_store.update("100000001", refresh_hour=15)

    recover.reset_mock()
    window.setDesktopTwinHosting(False)
    recover.assert_called_once()
    assert window.accountsInterface.addButton.isEnabled()
    assert mw.cfg.refresh_hour == 15
    assert mw.cfg._account_layer.row["refresh_hour"] == 15
    window.hide()


def test_desktop_twin_overrides_adb_touch_profile_and_disables_local_mode_card(qtbot, page_config, monkeypatch):
    from PySide6.QtWidgets import QWidget
    from app.content.base import PageHost
    from app.content.settings.run_mode import build
    from module.config.platform import get_ui_profile

    config = page_config("control_backend: adb\nui_profile: touch_720\nlocal_control_mode: background\n")
    monkeypatch.setenv("MARCH7TH_DESKTOP_TWIN", "2 200 1 1")
    assert config.get_value("control_backend") == "local"
    assert config.get_value("ui_profile") == "pc_1080"
    assert get_ui_profile(config).name == "pc_1080"
    assert config.shared_value("ui_profile") == "touch_720"

    window = QWidget()
    qtbot.addWidget(window)
    host = PageHost(window, window)
    build(host)
    assert not host.localControlModeCard.isEnabled()
    assert not host.backgroundMouseProtectionCard.isEnabled()


def test_recovery_logoff_recovers_temporary_graphics_and_display(qtbot, monkeypatch):
    from PySide6.QtWidgets import QWidget
    from app.tools import desktop_twin as ui
    from utils.windows_session import SessionIdentity
    import utils.temporary_graphics as temp_graphics

    parent = QWidget()
    qtbot.addWidget(parent)
    dialog = ui.DesktopTwinDialog(parent, Mock())
    dialog._timer.stop()
    dialog._recovery_session = SessionIdentity(3, 300)
    dialog._logoff_until = 10 ** 9
    recover = Mock()
    monkeypatch.setattr(temp_graphics, "recover_temporary_graphics", recover)
    monkeypatch.setattr(ui, "session_exists", lambda _identity: False)
    monkeypatch.setattr(dialog, "_refresh_recovery_session", Mock())

    dialog._poll_logoff(1.0)
    recover.assert_called_once()
    dialog.close()


def test_desktop_twin_launcher_rejects_other_session_process(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import pywintypes
    import utils.desktop_twin as twin
    from module.game.launcher import LauncherController
    import module.game.local as local
    import tasks.game as game

    launcher_exe = tmp_path / "HoYoPlay" / "launcher.exe"
    launcher_exe.parent.mkdir()
    launcher_exe.write_bytes(b"")
    unrelated_launcher = tmp_path / "OtherApp" / "launcher.exe"
    other_hyp = SimpleNamespace(pid=4321, info={"name": "HYP.exe"}, is_running=lambda: True, exe=lambda: str(tmp_path / "HoYoPlay" / "HYP.exe"))
    other_unrelated = SimpleNamespace(pid=4322, info={"name": "launcher.exe"}, is_running=lambda: True, exe=lambda: str(unrelated_launcher))
    exited_proc = SimpleNamespace(pid=4323, info={"name": "HYP.exe"}, is_running=lambda: True, exe=lambda: str(tmp_path / "HoYoPlay" / "HYP.exe"))
    denied_proc = SimpleNamespace(pid=4324, info={"name": "HYP.exe"}, is_running=lambda: True, exe=lambda: str(tmp_path / "HoYoPlay" / "HYP.exe"))
    same_proc = SimpleNamespace(pid=1234, info={"name": "HYP.exe"}, is_running=lambda: True, exe=lambda: str(tmp_path / "HoYoPlay" / "HYP.exe"))

    monkeypatch.setenv("MARCH7TH_DESKTOP_TWIN", "2 200 1 1")

    def fake_session(pid=None):
        if pid == 4323:
            raise pywintypes.error(87, "ProcessIdToSessionId", "参数错误。")
        if pid == 4324:
            raise OSError("Access denied")
        return 1 if pid in (4321, 4322) else 2

    monkeypatch.setattr("utils.windows_session.process_session_id", fake_session)
    monkeypatch.setattr(twin, "process_session_id", fake_session)

    # 无关目录下的 launcher.exe 不误拦截；扫描中途退出的 pywintypes.error(87) 安全跳过。
    monkeypatch.setattr(twin.psutil, "process_iter", lambda attrs: [other_unrelated, exited_proc, same_proc])
    twin.check_launcher_not_running_elsewhere("HYP", 2, executable=str(launcher_exe))

    # 权限异常导致无法确认会话时按保守失败处理，不静默放行。
    monkeypatch.setattr(twin.psutil, "process_iter", lambda attrs: [denied_proc])
    with pytest.raises(twin.DesktopTwinError, match="无法核对"):
        twin.check_launcher_not_running_elsewhere("HYP", 2, executable=str(launcher_exe))

    # 其他会话运行 HYP.exe 时，更新任务必须抛 DesktopTwinError 而不是静默返回成功。
    monkeypatch.setattr(twin.psutil, "process_iter", lambda attrs: [other_hyp])
    controller = LauncherController(str(launcher_exe), "HYP", "米哈游启动器", logger=Mock())
    with pytest.raises(twin.DesktopTwinError, match="启动器"):
        controller.start_game_process("--game=hkrpg_cn")

    sleep = Mock()
    monkeypatch.setattr(game, "cfg", SimpleNamespace(
        launcher_path=str(launcher_exe), launcher_process_name="HYP", launcher_title_name="米哈游启动器"))
    monkeypatch.setattr(game.time, "sleep", sleep)
    with pytest.raises(twin.DesktopTwinError, match="启动器"):
        game.update_via_launcher("hkrpg_cn")
    with pytest.raises(twin.DesktopTwinError, match="启动器"):
        game.pre_download_via_launcher("hkrpg_cn")
    sleep.assert_not_called()

    # 终止 HYP 时不得误杀名称仅包含子串 HYP 的 HyperExample.exe。
    killed = []
    unrelated_hyp = SimpleNamespace(
        pid=6001,
        info={"pid": 6001, "name": "HyperExample.exe", "username": local.getpass.getuser()},
        terminate=lambda: killed.append("HyperExample.exe"),
        wait=lambda timeout=None: 0,
    )
    monkeypatch.setattr(local.psutil, "process_iter", lambda attrs=None: [unrelated_hyp])
    assert local.LocalGameController.terminate_named_process("HYP") is False
    assert killed == []


@pytest.mark.parametrize("scene", ["same_uid_observer_role", "switched_uid"])
def test_host_exit_hosting_binding_failure_blocks_edits_preserves_global_and_retries(
    main_window, qtbot, tmp_path, monkeypatch, scene
):
    from app import main_window as mw
    from module.accounts import layers
    from module.accounts.store import AccountStore
    from utils import paths
    from utils.registry import gameaccount

    monkeypatch.setattr(paths, "_layout", paths.select(tmp_path, tmp_path))
    monkeypatch.setattr(mw.cfg, "_account_layer", None)
    monkeypatch.setattr(mw.cfg, "_account_binding_blocked", False)
    monkeypatch.setattr(gameaccount, "gamereg_uid", lambda _=None: 100000001)
    monkeypatch.setattr(gameaccount, "server_for_path", lambda _=None: "cn")

    window = main_window()
    window.ACCOUNT_BINDING_RETRY_INTERVAL_MS = 30
    store = AccountStore(role="ui")
    window.accountModel.store = store
    store.add("100000001", name="账号甲", server="cn")
    store.add("100000002", name="账号乙", server="cn")
    store.update("100000001", plan="independent")
    store.update("100000002", plan="independent")
    store.modify("100000001", "state.yaml", lambda s: s.update(weekly_divergent_timestamp=11111))
    store.modify("100000002", "state.yaml", lambda s: s.update(weekly_divergent_timestamp=22222))
    layers.set_enabled(store, mw.cfg, True, logged_uid="100000001")
    assert window.accountModel.refresh() is True
    # 提前构建任务页以验证托管交回失败时页面禁用状态。
    task_page = window.taskInterface
    assert task_page.isEnabled()

    window.setDesktopTwinHosting(True)
    # 托管期间刷新使配置层切换为 observer。
    assert window.accountModel.refresh() is True
    assert mw.cfg._account_layer.store.role == "observer"

    target_uid = "100000001"
    if scene == "switched_uid":
        AccountStore(role="ui").set_current("100000002")
        target_uid = "100000002"

    fail_plan = [True]
    original_read = AccountStore.read

    def flaky_read(self, uid, name):
        if fail_plan[0] and uid == target_uid and name == "plan.yaml":
            raise OSError("temporary plan read failure")
        return original_read(self, uid, name)

    monkeypatch.setattr(AccountStore, "read", flaky_read)

    window.setDesktopTwinHosting(False)

    # 绑定未确认前：阻止账号相关编辑和任务启动，但不得吞掉无关全局配置修改。
    assert mw.cfg._account_binding_blocked is True
    assert window.accountModel.readonly() is True
    assert not task_page.isEnabled()
    assert window._account_binding_notice is not None and not window._account_binding_notice.isHidden()
    assert window.runController._account_for("main") is None
    assert window.runController._launch_problem("main")
    assert window.taskModel.reset_progress("weekly_divergent_timestamp") is False
    assert store.read("100000001", "state.yaml")["weekly_divergent_timestamp"] == 11111
    assert store.read("100000002", "state.yaml")["weekly_divergent_timestamp"] == 22222

    # 直接写入受保护的账号键应显式报错，写入无关全局键（如声音提示）应正常落盘。
    with pytest.raises(RuntimeError, match="尚未加载完成"):
        mw.cfg.set_value("weekly_divergent_timestamp", 0)
    before_audio = mw.cfg.shared_value("play_audio", False)
    mw.cfg.set_value("play_audio", not before_audio)
    assert mw.cfg.shared_value("play_audio") == (not before_audio)

    # 故障解除后 Qt 重试定时器自动恢复绑定、角色与编辑能力。
    fail_plan[0] = False
    qtbot.waitUntil(lambda: not window.accountModel.binding_blocked(), timeout=2000)

    assert mw.cfg.bound_account == target_uid
    assert mw.cfg._account_layer.store.role == "ui"
    assert window.accountModel.current() == target_uid
    assert window.accountModel.readonly() is False
    assert task_page.isEnabled()
    assert window.runController._account_for("main") == target_uid
    assert window.taskModel.reset_progress("weekly_divergent_timestamp") is True
    assert store.read(target_uid, "state.yaml")["weekly_divergent_timestamp"] == 0
    window.hide()


def test_single_account_switch_clear_backend_and_fallback_invalidate_shared_owner(tmp_path, monkeypatch):
    from pathlib import Path
    from module.accounts import layers, runtime, snapshots
    from module.accounts.store import AccountStore
    from module.config.config import Config
    from utils.registry import gameaccount

    def make_reg(uid):
        return (
            "Windows Registry Editor Version 5.00\r\n\r\n"
            f"[HKEY_CURRENT_USER\\{gameaccount.reg_path_cn}]\r\n"
            f'"{gameaccount.uid_key}"=dword:{int(uid):08x}\r\n'
        ).encode("utf-8")

    state = {"uid": 100000001}

    def fake_import(reg_file):
        text = Path(reg_file).read_text(encoding="utf-8")
        state["uid"] = 100000002 if "05f5e102" in text.lower() else 100000001

    def fake_delete(_path=None):
        state["uid"] = None

    monkeypatch.setattr(snapshots, "_idle", lambda: None)
    monkeypatch.setattr(snapshots.registry, "get_reg_path", lambda _=None: gameaccount.reg_path_cn)
    monkeypatch.setattr(snapshots.registry, "gamereg_uid", lambda _=None: state["uid"])
    monkeypatch.setattr(snapshots.registry, "local_settings", lambda _=None: {})
    monkeypatch.setattr(snapshots.registry, "restore_settings", lambda *_a: None)
    monkeypatch.setattr(snapshots.registry, "gamereg_import", fake_import)
    monkeypatch.setattr(snapshots.registry, "gamereg_delete_all", fake_delete)
    monkeypatch.setattr(runtime, "current_login", lambda _=None: state["uid"])

    cfg_path = tmp_path / "config.yaml"
    cfg_path.write_text("control_backend: local\nlast_run_timestamp: 0\nweekly_divergent_timestamp: 0\n", encoding="utf-8")
    config = Config.__new__(Config)
    Config.__init__(config, "assets/config/version.txt", "assets/config/config.example.yaml", str(cfg_path))
    store = AccountStore(tmp_path / "accounts", role="ui", storage=tmp_path)
    store.add("100000001", name="甲", server="cn")
    store.add("100000002", name="乙", server="cn")
    for uid in ("100000001", "100000002"):
        snap = store.path(uid, "login.reg")
        snap.parent.mkdir(parents=True, exist_ok=True)
        snap.write_bytes(make_reg(uid))

    # 1. 甲 -> 乙 -> 甲：乙完成每日实训，不得把完成时间写给甲。
    layers.set_enabled(store, config, True, logged_uid="100000001")
    layers.set_enabled(store, config, False, logged_uid="100000001")
    assert store.index()["shared_state_owner"] == "100000001"
    assert snapshots.switch_login(store, "100000002") is True
    assert store.index()["shared_state_owner"] is None
    config.set_value("last_run_timestamp", 88888)
    assert snapshots.switch_login(store, "100000001") is True
    assert store.index()["shared_state_owner"] is None
    layers.set_enabled(store, config, True, logged_uid="100000001")
    assert config.get_value("last_run_timestamp") == 0

    # 2. 甲 -> 乙 -> 甲：乙主动清零周常，不得清掉甲原有完成记录。
    config.set_value("weekly_divergent_timestamp", 55555)
    layers.set_enabled(store, config, False, logged_uid="100000001")
    assert snapshots.switch_login(store, "100000002") is True
    config.set_value("weekly_divergent_timestamp", 0)
    assert snapshots.switch_login(store, "100000001") is True
    layers.set_enabled(store, config, True, logged_uid="100000001")
    assert config.get_value("weekly_divergent_timestamp") == 55555

    # 3. 单账号期间清除登录后，共享进度归属失效。
    layers.set_enabled(store, config, False, logged_uid="100000001")
    snapshots.clear_login(store)
    assert store.index()["shared_state_owner"] is None
    config.set_value("last_run_timestamp", 77777)
    state["uid"] = 100000001
    layers.set_enabled(store, config, True, logged_uid="100000001")
    assert config.get_value("last_run_timestamp") == 0

    # 4. 单账号期间切到云游戏后端再切回本地，共享进度归属失效。
    layers.set_enabled(store, config, False, logged_uid="100000001")
    assert store.index()["shared_state_owner"] == "100000001"
    config.set_value("control_backend", "cloud")
    assert store.index()["shared_state_owner"] is None
    config.set_value("last_run_timestamp", 66666)
    config.set_value("control_backend", "local")
    layers.set_enabled(store, config, True, logged_uid="100000001")
    assert config.get_value("last_run_timestamp") == 0

    # 5. 重新启用时未确认到甲（无登录或第三方未保存账号回退到 ids[0]），不得回写共享进度。
    layers.set_enabled(store, config, False, logged_uid="100000001")
    assert store.index()["shared_state_owner"] == "100000001"
    config.set_value("last_run_timestamp", 99999)
    state["uid"] = None
    layers.set_enabled(store, config, True, logged_uid="300000003")
    assert config.bound_account == "100000001"
    assert config.get_value("last_run_timestamp") == 0

    # 6. 同一 UID 未切号时，正常完成与显式清零仍同步回甲。
    state["uid"] = 100000001
    config.set_value("currencywars_timestamp", 44444)
    layers.set_enabled(store, config, False, logged_uid="100000001")
    config.set_value("last_run_timestamp", 123456)
    config.set_value("currencywars_timestamp", 0)
    layers.set_enabled(store, config, True, logged_uid="100000001")
    assert config.get_value("last_run_timestamp") == 123456
    assert config.get_value("currencywars_timestamp") == 0


def test_manual_switch_without_snapshot_or_gui_refresh_invalidates_shared_claim(tmp_path, monkeypatch):
    from module.accounts import layers, runtime
    from module.accounts.store import AccountStore
    from module.config.config import Config
    from utils.registry import gameaccount

    logged = {"uid": 100000001, "clients_error": False}

    def fake_running_clients():
        if logged["clients_error"]:
            raise runtime.AccountError("account_mismatch", "无法核对游戏客户端")
        return []

    monkeypatch.setattr(runtime, "running_clients", fake_running_clients)
    monkeypatch.setattr(gameaccount, "gamereg_uid", lambda _=None: logged["uid"])

    cfg_path = tmp_path / "config.yaml"
    cfg_path.write_text("control_backend: local\nlast_run_timestamp: 0\nweekly_divergent_timestamp: 0\n", encoding="utf-8")

    def open_cfg():
        instance = Config.__new__(Config)
        Config.__init__(instance, "assets/config/version.txt", "assets/config/config.example.yaml", str(cfg_path))
        return instance

    config1 = open_cfg()
    store = AccountStore(tmp_path / "accounts", role="ui", storage=tmp_path)
    store.add("100000001", name="甲", server="cn")
    store.add("100000002", name="乙", server="cn")

    # 1. 甲关闭多账号后，手动换到乙，由第二个独立 Config 实例完成每日实训，再手动切回甲并重开多账号。
    layers.set_enabled(store, config1, True, logged_uid="100000001")
    layers.set_enabled(store, config1, False, logged_uid="100000001")
    assert config1.shared_value("shared_state_claim") is not None
    # 共享配置中不写明文 UID。
    assert "100000001" not in cfg_path.read_text(encoding="utf-8")
    index_before = store.index_path.read_bytes()

    logged["uid"] = 100000002
    config2 = open_cfg()
    assert config2.bound_account is None
    config2.save_timestamp("last_run_timestamp")
    assert config2.shared_value("shared_state_claim") is None
    # 任务侧独立配置实例不得改写 accounts.yaml。
    assert store.index_path.read_bytes() == index_before

    logged["uid"] = 100000001
    layers.set_enabled(store, config1, True, logged_uid="100000001")
    assert config1.get_value("last_run_timestamp") == 0
    assert config1.shared_value("shared_state_claim") is None

    # 2. 甲已有周常完成记录，手动换到乙后由第二个 Config 实例主动清零，切回甲重开不得抹掉甲原记录。
    config1.set_value("weekly_divergent_timestamp", 55555)
    layers.set_enabled(store, config1, False, logged_uid="100000001")
    logged["uid"] = 100000002
    config2 = open_cfg()
    config2.set_value("weekly_divergent_timestamp", 0)
    assert config2.shared_value("shared_state_claim") is None

    logged["uid"] = 100000001
    layers.set_enabled(store, config1, True, logged_uid="100000001")
    assert config1.get_value("weekly_divergent_timestamp") == 55555

    # 3. 已打开的同进程 Config 未刷新账号模型，手动换到乙后点击重置，切回甲重开同样不得抹掉甲原记录。
    layers.set_enabled(store, config1, False, logged_uid="100000001")
    logged["uid"] = 100000002
    config1.set_value("weekly_divergent_timestamp", 0)
    assert config1.shared_value("shared_state_claim") is None
    logged["uid"] = 100000001
    layers.set_enabled(store, config1, True, logged_uid="100000001")
    assert config1.get_value("weekly_divergent_timestamp") == 55555

    # 4. 写入进度时无法确认身份（无登录或客户端核对失败），同样立即使归属失效。
    for unreadable in ("no_uid", "client_error"):
        layers.set_enabled(store, config1, False, logged_uid="100000001")
        logged["uid"] = None if unreadable == "no_uid" else 100000001
        logged["clients_error"] = unreadable == "client_error"
        config2 = open_cfg()
        config2.save_timestamp("last_run_timestamp")
        assert config2.shared_value("shared_state_claim") is None
        logged["uid"] = 100000001
        logged["clients_error"] = False
        layers.set_enabled(store, config1, True, logged_uid="100000001")
        assert config1.get_value("last_run_timestamp") == 0

    # 5. 第二个独立 Config 实例切换后端到 cloud 再切回 local，同样使共享归属失效。
    layers.set_enabled(store, config1, False, logged_uid="100000001")
    config2 = open_cfg()
    config2.set_value("control_backend", "cloud")
    assert config2.shared_value("shared_state_claim") is None
    config2.save_timestamp("last_run_timestamp")
    config2.set_value("control_backend", "local")
    layers.set_enabled(store, config1, True, logged_uid="100000001")
    assert config1.get_value("last_run_timestamp") == 0

    # 6. 同一账号甲通过第二个 Config 实例完成新进度和主动清零，重开多账号时正常同步并清理令牌。
    config1.set_value("currencywars_timestamp", 44444)
    layers.set_enabled(store, config1, False, logged_uid="100000001")
    config2 = open_cfg()
    config2.save_timestamp("last_run_timestamp")
    saved_ts = config2.shared_value("last_run_timestamp")
    assert saved_ts > 0
    config2.set_value("currencywars_timestamp", 0)
    assert config2.shared_value("shared_state_claim") is not None
    layers.set_enabled(store, config1, True, logged_uid="100000001")
    assert config1.get_value("last_run_timestamp") == saved_ts
    assert config1.get_value("currencywars_timestamp") == 0
    assert config1.shared_value("shared_state_claim") is None


def test_cloud_env_override_backend_priority_for_shared_state_migration_and_claim(tmp_path, monkeypatch):
    from module.accounts import layers, runtime
    from module.accounts.store import AccountStore
    from module.config.config import Config
    from module.config.platform import pin_game_connection
    from utils.registry import gameaccount

    monkeypatch.setattr(runtime, "running_clients", lambda: [])
    monkeypatch.setattr(gameaccount, "gamereg_uid", lambda _=None: 100000001)
    monkeypatch.delenv("MARCH7TH_DESKTOP_TWIN", raising=False)
    monkeypatch.delenv("MARCH7TH_CLOUD_GAME_ENABLE", raising=False)

    def open_cfg(path):
        instance = Config.__new__(Config)
        Config.__init__(instance, "assets/config/version.txt", "assets/config/config.example.yaml", str(path))
        return instance

    # 1. 本地 -> 云端环境变量写入 -> 本地重开：control_backend 留空且文件为 cloud_game_enable=false。
    #    云端环境变量实例写入清零和实训时间后，本地归属凭据必须失效，重开不得覆盖甲原有的 55555 和 0。
    d1 = tmp_path / "local_cloud_env_write_local"
    d1.mkdir()
    c1_path = d1 / "config.yaml"
    c1_path.write_text(
        "control_backend: null\ncloud_game_enable: false\nweekly_divergent_timestamp: 55555\nlast_run_timestamp: 0\n",
        encoding="utf-8",
    )
    s1 = AccountStore(d1 / "accounts", role="ui", storage=d1)
    s1.add("100000001", name="本地甲", server="cn")
    cfg1 = open_cfg(c1_path)
    layers.set_enabled(s1, cfg1, True, logged_uid="100000001")
    assert cfg1.get_value("weekly_divergent_timestamp") == 55555
    layers.set_enabled(s1, cfg1, False, logged_uid="100000001")
    assert cfg1.shared_value("shared_state_claim") is not None

    monkeypatch.setenv("MARCH7TH_CLOUD_GAME_ENABLE", "true")
    cloud_writer = open_cfg(c1_path)
    cloud_writer.set_value("weekly_divergent_timestamp", 0)
    cloud_writer.save_timestamp("last_run_timestamp")
    assert cloud_writer.shared_value("weekly_divergent_timestamp") == 0
    assert cloud_writer.shared_value("last_run_timestamp") > 0
    assert cloud_writer.shared_value("shared_state_claim") is None

    monkeypatch.delenv("MARCH7TH_CLOUD_GAME_ENABLE", raising=False)
    layers.set_enabled(s1, cfg1, True, logged_uid="100000001")
    assert cfg1.get_value("weekly_divergent_timestamp") == 55555
    assert cfg1.get_value("last_run_timestamp") == 0

    # 2. 分身首次启用：control_backend 留空、文件 cloud_game_enable=false、环境变量为 true。
    #    主端实际是 cloud，分身首次启用不得导入共享的 12345，且 inherited 保持为空。
    d2 = tmp_path / "twin_first_enable_with_cloud_env"
    d2.mkdir()
    c2_path = d2 / "config.yaml"
    c2_path.write_text(
        "control_backend: null\ncloud_game_enable: false\nweekly_divergent_timestamp: 12345\n",
        encoding="utf-8",
    )
    s2 = AccountStore(d2 / "accounts", role="ui", storage=d2)
    s2.add("100000001", name="本地甲", server="cn")
    monkeypatch.setenv("MARCH7TH_CLOUD_GAME_ENABLE", "true")
    monkeypatch.setenv("MARCH7TH_DESKTOP_TWIN", "2 200 1 1")
    cfg2 = open_cfg(c2_path)
    layers.set_enabled(s2, cfg2, True, logged_uid="100000001")
    assert "weekly_divergent_timestamp" not in s2.read("100000001", "state.yaml")
    assert cfg2.get_value("weekly_divergent_timestamp") == 0
    assert s2.index()["inherited"] is None
    assert s2.index()["initial_import_done"] is True
    monkeypatch.delenv("MARCH7TH_DESKTOP_TWIN", raising=False)
    monkeypatch.delenv("MARCH7TH_CLOUD_GAME_ENABLE", raising=False)

    # 3. 反向对照：无分身，control_backend 留空、文件 cloud_game_enable=true、环境变量为 false。
    #    实际运行方式为 local，首次启用应继承 12345，关闭多账号应生成归属凭据并保留单账号主动清零。
    d3 = tmp_path / "reverse_cloud_file_local_env"
    d3.mkdir()
    c3_path = d3 / "config.yaml"
    c3_path.write_text(
        "control_backend: null\ncloud_game_enable: true\nweekly_divergent_timestamp: 12345\n",
        encoding="utf-8",
    )
    s3 = AccountStore(d3 / "accounts", role="ui", storage=d3)
    s3.add("100000001", name="本地甲", server="cn")
    monkeypatch.setenv("MARCH7TH_CLOUD_GAME_ENABLE", "false")
    cfg3 = open_cfg(c3_path)
    layers.set_enabled(s3, cfg3, True, logged_uid="100000001")
    assert cfg3.get_value("weekly_divergent_timestamp") == 12345
    assert s3.index()["inherited"] == "100000001"
    layers.set_enabled(s3, cfg3, False, logged_uid="100000001")
    assert cfg3.shared_value("shared_state_claim") is not None
    assert s3.index()["shared_state_owner"] == "100000001"
    cfg3.set_value("weekly_divergent_timestamp", 0)
    assert cfg3.shared_value("shared_state_claim") is not None
    layers.set_enabled(s3, cfg3, True, logged_uid="100000001")
    assert cfg3.get_value("weekly_divergent_timestamp") == 0
    monkeypatch.delenv("MARCH7TH_CLOUD_GAME_ENABLE", raising=False)

    # 4. 显式后端对照：control_backend=local、环境变量为 true 时，显式后端仍优先按 local 处理。
    d4 = tmp_path / "explicit_local_overrides_cloud_env"
    d4.mkdir()
    c4_path = d4 / "config.yaml"
    c4_path.write_text(
        "control_backend: local\ncloud_game_enable: false\nweekly_divergent_timestamp: 12345\n",
        encoding="utf-8",
    )
    s4 = AccountStore(d4 / "accounts", role="ui", storage=d4)
    s4.add("100000001", name="本地甲", server="cn")
    monkeypatch.setenv("MARCH7TH_CLOUD_GAME_ENABLE", "true")
    cfg4 = open_cfg(c4_path)
    layers.set_enabled(s4, cfg4, True, logged_uid="100000001")
    assert cfg4.get_value("weekly_divergent_timestamp") == 12345
    assert s4.index()["inherited"] == "100000001"
    layers.set_enabled(s4, cfg4, False, logged_uid="100000001")
    assert cfg4.shared_value("shared_state_claim") is not None
    assert s4.index()["shared_state_owner"] == "100000001"
    cfg4.set_value("weekly_divergent_timestamp", 0)
    assert cfg4.shared_value("shared_state_claim") is not None
    layers.set_enabled(s4, cfg4, True, logged_uid="100000001")
    assert cfg4.get_value("weekly_divergent_timestamp") == 0
    monkeypatch.delenv("MARCH7TH_CLOUD_GAME_ENABLE", raising=False)

    # 5. 运行期固定为 cloud 连接的实例写入共享进度时，同样使本地归属凭据失效。
    layers.set_enabled(s4, cfg4, False, logged_uid="100000001")
    assert cfg4.shared_value("shared_state_claim") is not None
    pinned_writer = open_cfg(c4_path)
    with pin_game_connection(pinned_writer, connection=("cloud", "pc_1080")):
        pinned_writer.save_timestamp("last_run_timestamp")
    assert pinned_writer.shared_value("shared_state_claim") is None
    layers.set_enabled(s4, cfg4, True, logged_uid="100000001")
    assert cfg4.get_value("last_run_timestamp") == 0


def test_persistent_binding_failure_honors_retry_limit_and_recovers_on_manual_retry(
    main_window, qtbot, tmp_path, monkeypatch
):
    from app import main_window as mw
    from module.accounts import layers
    from module.accounts.store import AccountStore
    from utils import paths
    from utils.registry import gameaccount

    monkeypatch.setattr(paths, "_layout", paths.select(tmp_path, tmp_path))
    monkeypatch.setattr(mw.cfg, "_account_layer", None)
    monkeypatch.setattr(mw.cfg, "_account_binding_blocked", False)
    monkeypatch.setattr(gameaccount, "gamereg_uid", lambda _=None: 100000001)
    monkeypatch.setattr(gameaccount, "server_for_path", lambda _=None: "cn")

    window = main_window()
    window.ACCOUNT_BINDING_RETRY_INTERVAL_MS = 20
    store = AccountStore(role="ui")
    window.accountModel.store = store
    store.add("100000001", name="账号甲", server="cn")
    store.add("100000002", name="账号乙", server="cn")
    store.update("100000001", plan="independent")
    store.update("100000002", plan="independent")
    layers.set_enabled(store, mw.cfg, True, logged_uid="100000001")
    assert window.accountModel.refresh() is True
    task_page = window.taskInterface

    window.setDesktopTwinHosting(True)
    AccountStore(role="ui").set_current("100000002")

    state = {"fail": True, "attempts": 0}
    original_read = AccountStore.read

    def flaky_read(self, uid, name):
        if state["fail"] and uid == "100000002" and name == "plan.yaml":
            state["attempts"] += 1
            raise OSError("persistent plan read failure")
        return original_read(self, uid, name)

    monkeypatch.setattr(AccountStore, "read", flaky_read)

    window.setDesktopTwinHosting(False)
    qtbot.waitUntil(lambda: window._account_binding_retry_exhausted, timeout=2000)
    assert not window._account_binding_retry_timer.isActive()
    # 首次尝试 1 次 + 5 次自动重试 = 6 次，之后停止。
    assert state["attempts"] == 1 + window.ACCOUNT_BINDING_RETRY_LIMIT
    qtbot.wait(120)
    assert state["attempts"] == 1 + window.ACCOUNT_BINDING_RETRY_LIMIT
    assert not task_page.isEnabled()

    # 手动重试成功：恢复目标账号与 ui 写权限，且下一次独立故障重新获得完整预算。
    state["fail"] = False
    window._retryAccountBinding(manual=True)
    assert not window.accountModel.binding_blocked()
    assert mw.cfg.bound_account == "100000002"
    assert mw.cfg._account_layer.store.role == "ui"
    assert task_page.isEnabled()

    window.setDesktopTwinHosting(True)
    state["fail"] = True
    state["attempts"] = 0
    window.setDesktopTwinHosting(False)
    qtbot.waitUntil(lambda: window._account_binding_retry_exhausted, timeout=2000)
    assert state["attempts"] == 1 + window.ACCOUNT_BINDING_RETRY_LIMIT
    window.hide()


def test_startup_binding_failure_shows_notice_retries_and_recovers_task_page(
    main_window, qtbot, tmp_path, monkeypatch
):
    from app import main_window as mw
    from module.accounts import layers
    from module.accounts.store import AccountStore
    from utils import paths
    from utils.registry import gameaccount

    monkeypatch.setattr(paths, "_layout", paths.select(tmp_path, tmp_path))
    monkeypatch.setattr(mw.cfg, "_account_layer", None)
    monkeypatch.setattr(mw.cfg, "_account_binding_blocked", False)
    monkeypatch.setattr(gameaccount, "gamereg_uid", lambda _=None: 100000001)
    monkeypatch.setattr(gameaccount, "server_for_path", lambda _=None: "cn")
    store = AccountStore(role="ui")
    store.add("100000001", name="账号甲", server="cn")
    store.update("100000001", plan="independent")
    layers.set_enabled(store, mw.cfg, True, logged_uid="100000001")

    fail_plan = [True]
    original_read = AccountStore.read

    def flaky_read(self, uid, name):
        if fail_plan[0] and uid == "100000001" and name == "plan.yaml":
            raise OSError("startup plan read failure")
        return original_read(self, uid, name)

    monkeypatch.setattr(AccountStore, "read", flaky_read)

    window = main_window()
    # 构造期间读取失败：不依赖后续用户操作，主窗口立即显示告警条、禁用任务页并启动自动重试。
    assert window.accountModel.binding_blocked() is True
    assert window._account_binding_notice is not None and not window._account_binding_notice.isHidden()
    assert window._account_binding_retry_timer.isActive() is True
    task_page = window.taskInterface
    assert not task_page.isEnabled()

    # 读取恢复后，仅靠已启动的自动重试定时器即自动解除阻塞并启用任务页。
    fail_plan[0] = False
    qtbot.waitUntil(lambda: not window.accountModel.binding_blocked(), timeout=3000)
    assert window._account_binding_notice.isHidden()
    assert task_page.isEnabled()
    assert mw.cfg.bound_account == "100000001"
    assert mw.cfg._account_layer.store.role == "ui"
    window.hide()


def test_start_game_button_stays_locked_across_refresh_duplicate_click_and_blocked_finish(
    main_window, tmp_path, monkeypatch
):
    from PySide6.QtCore import QObject, Signal
    from app import main_window as mw
    from app.tools.game_starter import GameStartStatus
    from utils import paths
    import tasks.game.starrailcontroller as src

    monkeypatch.setattr(paths, "_layout", paths.select(tmp_path, tmp_path))
    monkeypatch.setattr(mw.cfg, "_account_layer", None)
    monkeypatch.setattr(mw.cfg, "_account_binding_blocked", False)
    monkeypatch.setattr(mw, "show_notice", Mock())
    fake_game = Mock(is_game_running=Mock(return_value=False), game_path=str(tmp_path / "StarRail.exe"))
    monkeypatch.setattr(mw, "get_game_controller", lambda: fake_game)

    class FakeStarRail:
        def __init__(self, cfg, logger):
            self.game_path = cfg.game_path

        def change_auto_battle(self, status, *, uid=None):
            pass

    monkeypatch.setattr(src, "StarRailController", FakeStarRail)

    threads = []

    class FakeLaunchThread(QObject):
        finished = Signal()
        finished_signal = Signal(object)

        def __init__(self, game, config):
            super().__init__()
            self._running = False
            self.error_msg = ""
            self.local_path_missing = False
            threads.append(self)

        def isRunning(self):
            return self._running

        def start(self):
            self._running = True

        def complete(self, status=GameStartStatus.SUCCESS):
            self.finished_signal.emit(status)

        def finish_thread(self):
            self._running = False
            self.finished.emit()

    monkeypatch.setattr(mw, "GameLaunchThread", FakeLaunchThread)

    window = main_window()
    start_btn = window.navigationInterface.widget("startGameButton")
    assert start_btn.isEnabled()

    # 1. 启动期间刷新账号模型不得提前解锁按钮，重复点击也不得创建第二个线程。
    window.startGame()
    assert len(threads) == 1
    assert not start_btn.isEnabled()
    window.accountModel.refresh()
    assert not start_btn.isEnabled()
    window.startGame()
    assert len(threads) == 1

    # 2. 结果回调到达但线程仍在运行时，按钮保持禁用。
    threads[0].complete(GameStartStatus.SUCCESS)
    assert not start_btn.isEnabled()

    # 3. 线程结束时恰好账号绑定处于阻塞状态，按钮仍须保持禁用，解除阻塞后才恢复。
    mw.cfg._account_binding_blocked = True
    threads[0].finish_thread()
    assert not start_btn.isEnabled()

    mw.cfg._account_binding_blocked = False
    window.accountModel.changed.emit()
    assert start_btn.isEnabled()
    window.hide()


def test_login_auto_launches_game_and_hide_keeps_session(qtbot, monkeypatch):
    from PySide6.QtWidgets import QWidget
    from app.tools import desktop_twin as ui
    from utils.windows_session import SessionIdentity

    parent = QWidget()
    qtbot.addWidget(parent)
    dialog = ui.DesktopTwinDialog(parent, Mock())
    dialog._selected_mode = "game_only"
    dialog._login_started_at = 150
    dialog._connect_until = float("inf")
    dialog._rdp._events.logged_on = True
    identity = SessionIdentity(2, 200)
    monkeypatch.setattr(ui, "claim_child_session", lambda _: identity)
    monkeypatch.setattr(ui, "explorer_running_in_session", lambda _: False)
    lease = Mock()
    monkeypatch.setattr(ui, "reserve_connection", lambda _: lease)
    launch = Mock(return_value=True)
    monkeypatch.setattr(ui, "launch_game_in_session", launch)
    sessions = []
    dialog.sessionChanged.connect(sessions.append)
    dialog.show()

    dialog._poll_connection(0)
    assert sessions == [identity]
    launch.assert_called_once()

    dialog._rdp.dispose = Mock()
    dialog._hide_button.click()
    assert not dialog.isVisible()
    assert dialog._connected and dialog._session == identity
    dialog._rdp.dispose.assert_not_called()
    lease.Close.assert_not_called()
    dialog._session = None
    dialog.close()
    lease.Close.assert_called_once()


def test_dialog_close_waits_for_twin_task_stop_before_logoff(qtbot, monkeypatch):
    from PySide6.QtWidgets import QWidget
    from app.tools import desktop_twin as ui
    from utils.windows_session import SessionIdentity

    parent = QWidget()
    qtbot.addWidget(parent)
    controller = Mock()
    controller.isDesktopTwinTaskRunning.side_effect = [True, True, False]
    controller.stopDesktopTwinTask.return_value = True
    dialog = ui.DesktopTwinDialog(parent, controller)
    dialog._active_mode = "game_only"
    dialog._session = SessionIdentity(2, 200)
    logoff = Mock(return_value=True)
    signal_exit = Mock(return_value=True)
    monkeypatch.setattr(ui, "logoff_owned_session", logoff)
    monkeypatch.setattr(ui, "signal_shell_exit", signal_exit)
    dialog._ask = Mock(return_value="accept")
    dialog.show()

    assert not dialog.close()
    controller.stopDesktopTwinTask.assert_called_once_with()
    logoff.assert_not_called()

    dialog._poll()
    logoff.assert_not_called()
    dialog._poll()
    signal_exit.assert_called_once_with(2)
    logoff.assert_called_once_with(SessionIdentity(2, 200))
    monkeypatch.setattr(ui, "session_exists", lambda _: False)
    dialog._poll()
    assert not dialog.isVisible()


def test_desktop_twin_process_streams_logs_and_finishes(qtbot, tmp_path, monkeypatch):
    from pathlib import Path
    from PySide6.QtCore import QProcess
    from app.tools.desktop_twin_process import DesktopTwinProcess
    from utils import runs
    from utils.windows_session import SessionIdentity

    monkeypatch.setattr(runs.paths, "_layout", runs.paths.select(tmp_path))
    monkeypatch.setattr(runs, "process_create_time", lambda _: 100.0)
    rid = runs.new_run_id()
    launcher = Mock()
    proc = DesktopTwinProcess(
        SessionIdentity(7, 200), rid, runs.run_file(rid, ".control"),
        launcher_factory=lambda: launcher, poll_interval_ms=20,
    )
    chunks = []
    finished = []
    proc.readyReadStandardOutput.connect(lambda: chunks.append(proc.readAllStandardOutput()))
    proc.finished.connect(lambda code, status: finished.append((code, status)))

    proc.start(sys.executable, ["daily"])
    assert proc.state() == QProcess.Running
    launcher.start_program.assert_called_once()
    launcher.remove_registration.assert_called_once()

    log_path = Path(runs.run_file(rid, ".log"))
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text("任务开始\n", encoding="utf-8", newline="\n")
    Path(runs.run_file(rid, ".json")).write_text(
        '{"run_id": "%s", "status": "success", "exit_code": 0, "pid": 1234, "pid_create_time": 100.0}' % rid,
        encoding="utf-8",
    )
    qtbot.waitUntil(lambda: bool(finished))
    assert b"".join(chunks).decode("utf-8") == "任务开始\n"
    assert finished == [(0, QProcess.NormalExit)]
    assert proc.state() == QProcess.NotRunning


def test_run_controller_routes_tasks_when_twin_session_connected():
    from app.content.run_controller import RunController
    from utils.windows_session import SessionIdentity

    host = SimpleNamespace(_desktop_twin_session=SessionIdentity(7, 200))
    assert RunController._shouldUseDesktopTwin(host, "daily")
    assert RunController._shouldUseDesktopTwin(host, None, is_workflow=True)
    assert not RunController._shouldUseDesktopTwin(host, "notify")
    assert not RunController._shouldUseDesktopTwin(host, "app_update")
    assert not RunController._shouldUseDesktopTwin(host, None, is_external=True)


def test_host_window_shows_notice_and_keeps_pages_enabled(main_window, qtbot, monkeypatch):
    from app.tools import desktop_twin as ui

    window = main_window()
    window.toolsInterface.openDesktopTwin = Mock()
    assert window._desktop_twin_notice is None

    window.setDesktopTwinGameOnlyHosting(True)
    notice = window._desktop_twin_notice
    assert notice.isVisible() and window.homeInterface.isEnabled()
    assert notice.titleLabel.text() == ui.tr("桌面分身运行中（单游戏窗口）")
    assert not notice.iconWidget.accent
    assert notice.geometry().bottom() < window.stackedWidget.geometry().top()
    assert window.toolsInterface.desktopTwinCard.isEnabled()
    assert not window.toolsInterface.twinPill.isHidden()
    assert window.toolsInterface.twinPill.text() == ui.tr("运行中")
    assert window.toolsInterface.redemptionCodeCard.isEnabled()
    assert window.toolsInterface.gameScreenshotCard.fileButton.isEnabled()
    run_page = window.logInterface
    window.stackedWidget.setAnimationEnabled(False)
    window.switchTo(run_page)
    run_page.showPage("current")
    panel = run_page.currentPage.log
    assert panel.isEnabled() and run_page.currentPage.card.isEnabled()
    assert run_page.historyPage.retryButton.isEnabled() and run_page.schedulePage.isEnabled()
    notice.openButton.click()
    window.toolsInterface.openDesktopTwin.assert_called_once()

    window.setDesktopTwinGameOnlyHosting(False)
    assert not notice.isVisible() and window.homeInterface.isEnabled()
    assert window.toolsInterface.twinPill.isHidden()
    window.hide()


def test_game_split_button_runs_primary_and_dropdown_actions(qtbot, monkeypatch):
    from PySide6.QtCore import QPoint, QRect, QSize
    from PySide6.QtWidgets import QWidget
    from qfluentwidgets import MenuAnimationType, SplitPushButton
    from app.tools import desktop_twin as ui
    from utils.windows_session import SessionIdentity

    parent = QWidget()
    qtbot.addWidget(parent)
    dialog = ui.DesktopTwinDialog(parent, Mock())
    dialog._timer.stop()
    dialog.show()

    assert isinstance(dialog._game_button, SplitPushButton)
    actions = dialog._game_menu.actions()
    assert [action.text() for action in actions] == [ui.tr("重启游戏"), ui.tr("关闭游戏")]
    assert dialog._game_button.flyout is dialog._game_menu

    terminate = Mock(return_value=True)
    monkeypatch.setattr(ui, "terminate_game_in_session", terminate)
    dialog._restart_game_action.trigger()
    dialog._stop_game_action.trigger()
    terminate.assert_not_called()

    dialog._session = SessionIdentity(2, 200)
    dialog._connected = True
    dialog._set_screen_visible(True)
    dialog._selected_mode = "game_only"
    dialog.retranslateUi()
    dialog._start_game = Mock()
    dialog._game_button.button.click()
    dialog._start_game.assert_called_once()

    dialog._stop_game_action.trigger()
    terminate.assert_called_once()

    dialog._game_button.setVisible(True)
    dialog._logoff_button.setText("注销当前分身窗口")
    dialog.resize(1920, 1009)
    qtbot.waitUntil(lambda: dialog.size() == QSize(1920, 1009) and dialog._side_bar)
    assert dialog._logoff_button.sizeHint().width() > dialog._game_button.sizeHint().width()
    assert dialog._game_button.width() == dialog._logoff_button.width()

    exec_calls = []
    monkeypatch.setattr(dialog._game_menu, "exec", lambda pos, aniType=None: exec_calls.append((pos, aniType)))
    fake_screen = Mock(availableGeometry=lambda: QRect(0, 0, 1920, 1040))
    monkeypatch.setattr(dialog._game_button, "screen", lambda: fake_screen)

    monkeypatch.setattr(dialog._game_button, "mapToGlobal", lambda pt: QPoint(500 + pt.x(), 1000 + pt.y()))
    dialog._game_button.showFlyout()
    assert exec_calls[-1][1] == MenuAnimationType.PULL_UP

    monkeypatch.setattr(dialog._game_button, "mapToGlobal", lambda pt: QPoint(500 + pt.x(), 400 + pt.y()))
    dialog._game_button.showFlyout()
    assert exec_calls[-1][1] == MenuAnimationType.DROP_DOWN

    dialog._session = None
    dialog.close()


def test_desktop_twin_overrides_adb_touch_profile_in_config_layer(qtbot, page_config, monkeypatch):
    from PySide6.QtWidgets import QWidget
    from app.content.base import PageHost
    from app.content.settings.run_mode import build
    from module.config.platform import get_ui_profile

    config = page_config("control_backend: adb\nui_profile: touch_720\nlocal_control_mode: background\n")
    monkeypatch.setenv("MARCH7TH_DESKTOP_TWIN", "2 200 1 1")
    assert config.get_value("control_backend") == "local"
    assert config.get_value("ui_profile") == "pc_1080"
    assert get_ui_profile(config).name == "pc_1080"
    assert config.shared_value("ui_profile") == "touch_720"

    window = QWidget()
    qtbot.addWidget(window)
    host = PageHost(window, window)
    build(host)
    assert not host.localControlModeCard.isEnabled()


def test_shell_override_handshake_and_delayed_explorer_warning(qtbot, monkeypatch):
    from PySide6.QtWidgets import QWidget
    from app.tools import desktop_twin as ui
    from utils.windows_session import SessionIdentity

    class FakeShellOverride:
        def __init__(self):
            self.active = False
            self.commands = []
            self.restores = 0

        def activate(self, command):
            self.active = True
            self.commands.append(command)
            return True

        def restore(self):
            self.active = False
            self.restores += 1
            return True

    fake_override = FakeShellOverride()
    monkeypatch.setattr(ui, "CustomShellOverride", lambda: fake_override)
    monkeypatch.setattr(ui, "check_parent_session", lambda: None)
    monkeypatch.setattr(ui, "check_child_available", lambda: None)
    monkeypatch.setattr(ui, "reserve_connection", lambda *args: Mock())
    monkeypatch.setattr(ui, "child_sessions_enabled", lambda: True)
    monkeypatch.setattr(ui, "process_session_id", lambda: 1)
    monkeypatch.setattr(ui, "session_info", lambda _: SimpleNamespace(current_time=100))
    monkeypatch.setattr(ui, "shell_start_command", lambda: ("C:\\app", '"C:\\app\\m7a.exe" --desktop-twin-shell'))
    monkeypatch.setattr(ui, "disconnected_child_session", lambda: None)
    monkeypatch.setattr(ui, "connection_reserved", lambda *args: False)
    monkeypatch.setattr(ui, "claim_child_session", lambda _: SessionIdentity(2, 200))
    ready = {"value": False}
    explorer = {"value": False}
    monkeypatch.setattr(ui, "shell_host_ready", lambda sid: ready["value"])
    monkeypatch.setattr(ui, "explorer_running_in_session", lambda sid: explorer["value"])
    warnings = []
    monkeypatch.setattr(ui, "record_error", lambda stage, error=None, details="": warnings.append((stage, details)))

    parent = QWidget()
    qtbot.addWidget(parent)
    dialog = ui.DesktopTwinDialog(parent, Mock())
    dialog._selected_mode = "game_only"
    dialog._rdp.prepare = Mock()
    dialog._rdp.connect_child = Mock()
    dialog._rdp.dispose = Mock()
    dialog._start_game = Mock()
    dialog._timer.stop()

    # 1. 新建连接时激活覆盖；登录完成瞬间尚未就绪时不能立即恢复。
    import time as _time

    dialog._toggle_connection()
    assert fake_override.commands == ['"C:\\app\\m7a.exe" --desktop-twin-shell']
    assert fake_override.active is True
    dialog._rdp._events.logged_on = True
    dialog._poll_connection(_time.monotonic())
    assert fake_override.active is True

    # 2. 外壳就绪后才恢复注册表覆盖。
    dialog._poll()
    assert fake_override.active is True
    ready["value"] = True
    dialog._poll()
    assert fake_override.active is False

    # 3. 延迟出现的 explorer.exe 会触发告警。
    explorer["value"] = True
    dialog._poll()
    assert any("explorer.exe" in details for _, details in warnings)

    # 4. 取消/出错时立即恢复覆盖。
    dialog._session = None
    dialog._active_mode = "game_only"
    dialog._connected = False
    dialog._toggle_connection()
    assert fake_override.active is True
    dialog._cancel_connection()
    assert fake_override.active is False

    # 5. 恢复已断开子会话时不激活覆盖。
    fake_override.commands.clear()
    dialog._recovery_session = SessionIdentity(6, 200)
    monkeypatch.setattr(ui, "reserve_disconnected_child", lambda _: Mock())
    dialog._toggle_connection()
    assert fake_override.commands == []
    assert fake_override.active is False
    dialog._connect_until = None
    dialog._session = None
    dialog._recovery_session = None
    dialog.close()


def test_desktop_twin_log_overlay_tracks_viewport_and_detaches_on_hide_or_close(qtbot, monkeypatch):
    from PySide6.QtWidgets import QWidget
    from app.content import run_controller as rc
    from app.tools import desktop_twin as ui
    from utils.windows_session import SessionIdentity

    controller = rc.RunController.__new__(rc.RunController)
    controller._desktop_twin_session = SessionIdentity(2, 200)
    controller._desktop_twin_viewport = None
    controller._overlay_enabled = True
    overlay = Mock()
    controller._log_overlay = overlay
    controller._syncPauseState = Mock()
    controller._hasActiveStartedProcess = Mock(return_value=True)
    controller._getForegroundGameWindowHandle = Mock(return_value=None)
    controller._getClientScreenRect = Mock(return_value=None)

    parent = QWidget()
    qtbot.addWidget(parent)
    dialog = ui.DesktopTwinDialog(parent, controller)
    dialog._timer.stop()
    assert controller._desktop_twin_viewport is dialog

    dialog._connected = True
    dialog._session = SessionIdentity(2, 200)
    dialog._set_screen_visible(True)
    dialog.resize(960, 580)
    dialog.show()
    expected_owner = int(dialog.winId())
    monkeypatch.setattr(dialog, "overlayTarget", lambda: (expected_owner, (100, 50, 960, 540)))

    overlay.reset_mock()
    controller._updateLogOverlay()
    overlay.set_owner_hwnd.assert_called_once_with(expected_owner)
    overlay.update_logical_geometry.assert_called_once_with(100, 50, 960, 540)
    overlay.show_overlay.assert_called_once_with()
    overlay.hide_overlay.assert_not_called()

    # 隐藏窗口后自动隐藏悬浮窗
    overlay.reset_mock()
    dialog.hide()
    monkeypatch.setattr(dialog, "overlayTarget", lambda: None)
    controller._updateLogOverlay()
    overlay.hide_overlay.assert_called()

    # 关闭并注销后解绑视口
    dialog._session = None
    dialog._connected = False
    dialog.close()
    assert controller._desktop_twin_viewport is None


def test_game_log_overlay_logical_geometry_clamps_to_viewport(qtbot):
    from app.run.overlay import GameLogOverlay

    overlay = GameLogOverlay()
    qtbot.addWidget(overlay)

    # 1920x1080 大视口：按比例贴靠左下角
    overlay.update_logical_geometry(100, 50, 1920, 1080)
    assert overlay.x() == 100 + overlay._margin
    assert overlay.y() + overlay.height() == 50 + 1080 - overlay._margin
    assert overlay.width() <= 1920 - 2 * overlay._margin
    assert overlay.height() <= 1080 - 2 * overlay._margin

    # 400x225 小视口：不得越界
    overlay.update_logical_geometry(20, 30, 400, 225)
    assert overlay.x() == 20 + overlay._margin
    assert overlay.y() >= 30 + overlay._margin
    assert overlay.y() + overlay.height() <= 30 + 225 - overlay._margin
    assert overlay.width() <= 400 - 2 * overlay._margin
    assert overlay.height() <= 225 - 2 * overlay._margin
    overlay.close()


def test_desktop_twin_game_only_hosting_blocks_tasks_and_app_update(monkeypatch):
    from app.common.schedule import task_launch_block_reason

    config = SimpleNamespace(control_backend="local", cloud_game_enable=False, ui_profile="pc_1080")
    # 连接中/断开（hosting=True, active=False）：阻塞分身任务与 app_update，允许其他宿主工具。
    assert task_launch_block_reason("main", config, desktop_twin_active=False, desktop_twin_hosting=True)
    assert task_launch_block_reason(
        {"program": "workflow", "args": "wf1"}, config,
        desktop_twin_active=False, desktop_twin_hosting=True,
    )
    assert task_launch_block_reason("app_update", config, desktop_twin_active=False, desktop_twin_hosting=True)
    assert task_launch_block_reason("notify", config, desktop_twin_active=False, desktop_twin_hosting=True) is None
    # 已连接（active=True）：仍阻止 app_update。
    assert task_launch_block_reason("app_update", config, desktop_twin_active=True, desktop_twin_hosting=True)


def test_desktop_twin_post_action_skipped_even_after_disconnect():
    from app.content import run_controller as rc

    controller = rc.RunController.__new__(rc.RunController)
    controller._desktop_twin_session = None
    controller._desktop_twin_game_only_hosting = False
    controller._pending_post_action_timer = None
    controller._pending_post_action = None
    logs = []
    controller.appendLog = logs.append
    controller._post_action_label = lambda action: action
    controller.changed = Mock()

    controller._schedulePostAction("Shutdown", desktop_twin=True)
    assert controller._pending_post_action_timer is None
    assert any("已跳过系统完成后操作" in line for line in logs)


def test_desktop_twin_account_for_keeps_all_when_host_is_adb(monkeypatch):
    from app.content import run_controller as rc

    model = SimpleNamespace(
        binding_blocked=lambda: False,
        active=lambda: False,
        _index={"enabled": True},
        accounts=lambda: [SimpleNamespace(uid="1"), SimpleNamespace(uid="2")],
        current=lambda: "1",
    )
    controller = rc.RunController.__new__(rc.RunController)
    controller._desktop_twin_session = SimpleNamespace(session_id=2, logon_time=100)
    controller.parent = lambda: SimpleNamespace(accountModel=model)

    assert controller._account_for({"program": "self", "args": "main", "account": "all"}) == "all"
    assert controller._account_problem({"program": "self", "args": "main", "account": "1"}) == ""


def test_force_kill_ignores_replaced_process(qtbot):
    from PySide6.QtCore import QProcess
    from app.content import run_controller as rc

    controller = rc.RunController.__new__(rc.RunController)
    old_proc = Mock(state=lambda: QProcess.Running, processId=lambda: 0)
    new_proc = Mock(state=lambda: QProcess.Running, processId=lambda: 0)
    controller.process = new_proc
    controller.appendLog = Mock()
    controller._forceKillProcess(old_proc)
    new_proc.kill.assert_not_called()


def test_desktop_twin_process_kill_waits_for_confirmed_exit(qtbot, monkeypatch):
    from PySide6.QtCore import QProcess
    from app.tools import desktop_twin_process as dtp
    from utils.windows_session import SessionIdentity

    proc = dtp.DesktopTwinProcess(SessionIdentity(2, 200), "20261226-000000-abcd")
    proc._state = QProcess.Running
    proc._pid = 4321
    proc._pid_create_time = 100.0
    finished = []
    proc.finished.connect(lambda code, status: finished.append((code, status)))
    monkeypatch.setattr(dtp, "_terminate_worker_tree", lambda pid, ct: False)
    monkeypatch.setattr(proc, "_poll", lambda: None)

    proc.kill()
    assert finished == []
    assert proc.state() == QProcess.Running

    monkeypatch.setattr(dtp, "_terminate_worker_tree", lambda pid, ct: True)
    proc.kill()
    assert len(finished) == 1
    assert proc.state() == QProcess.NotRunning


def test_recover_after_logoff_restores_host_display_before_recover(monkeypatch):
    from app.tools import desktop_twin as ui
    import utils.temporary_graphics as tg

    calls = []
    monkeypatch.setattr(tg, "restore_temporary_display", lambda *, final=True: calls.append(("restore", final)))
    monkeypatch.setattr(tg, "recover_temporary_graphics", lambda logger: calls.append(("recover",)))
    ui.DesktopTwinDialog._recover_after_logoff()
    assert calls == [("restore", True), ("recover",)]


def test_main_window_start_game_blocks_when_twin_connecting_and_allows_game_switch(monkeypatch):
    from app import main_window as mw
    from utils.windows_session import SessionIdentity

    notices = []
    monkeypatch.setattr(mw, "show_notice", lambda level, content, **kw: notices.append((level, content, kw.get("title"))))
    window = mw.MainWindow.__new__(mw.MainWindow)
    window._desktop_twin_game_only_hosting = True
    window._desktop_twin_session = None
    window.accountModel = Mock(binding_blocked=lambda: False)
    monkeypatch.setattr(mw.MainWindow, "_game_launch_in_progress", staticmethod(lambda w: False))
    monkeypatch.setattr(mw.MainWindow, "_binding_blocked_state", staticmethod(lambda w: False))

    window.startGame()
    assert len(notices) == 1
    assert "尚未连接" in notices[0][1]

    # 已连接且 switch_method == "game"：提示后继续启动目标游戏
    notices.clear()
    window._desktop_twin_session = SessionIdentity(2, 200)
    account = SimpleNamespace(uid="2", game_path="D:\\GameB\\StarRail.exe", server="cn", switch_method="game")
    window.accountModel.editing = lambda: account
    import utils.registry.gameaccount as ga
    import utils.desktop_twin as dt
    monkeypatch.setattr(ga, "server_for_path", lambda p: "cn")
    monkeypatch.setattr(ga, "gamereg_uid", lambda p: 1)
    launched = []
    monkeypatch.setattr(dt, "launch_game_in_session", lambda session, cfg, **kw: (launched.append(kw), True)[1])
    monkeypatch.setattr(mw.QTimer, "singleShot", lambda *args, **kw: None)

    window.startGame()
    assert any("游戏登录框" in content for _, content, _ in notices)
    assert len(launched) == 1
    assert launched[0]["game_path"] == "D:\\GameB\\StarRail.exe"


def test_desktop_twin_resolves_account_path_under_non_local_host(monkeypatch):
    from app import main_window as mw
    from app.tools import desktop_twin as ui
    from utils import desktop_twin as dt
    from utils.registry import gameaccount as ga
    from utils.windows_session import SessionIdentity

    account_b = SimpleNamespace(
        uid="2", game_path="D:\\GameB\\StarRail.exe", server="global", switch_method="game",
    )
    model = SimpleNamespace(
        binding_blocked=lambda: False,
        active=lambda: False,
        editing=lambda: None,
        _index={"enabled": True},
        current=lambda: "2",
        accounts=lambda: [SimpleNamespace(uid="1", game_path="C:\\GameA\\StarRail.exe", server="cn"), account_b],
    )
    monkeypatch.setattr(ui.cfg, "get_value", lambda key, default=None: "C:\\GameA\\StarRail.exe" if key == "game_path" else default)
    monkeypatch.setattr(ga, "server_for_path", lambda p: "global" if "GameB" in p else "cn")
    monkeypatch.setattr(ga, "gamereg_uid", lambda p: 1)

    dialog = ui.DesktopTwinDialog.__new__(ui.DesktopTwinDialog)
    dialog.parent = lambda: SimpleNamespace(accountModel=model)
    assert dialog._resolve_game_target() == ("D:\\GameB\\StarRail.exe", "2")

    account_b.server = "cn"
    with pytest.raises(dt.DesktopTwinError, match="同一服务器"):
        dialog._resolve_game_target()
    assert dialog._resolve_game_target(validate=False) == ("D:\\GameB\\StarRail.exe", "2")
    account_b.server = "global"

    notices = []
    launched = []
    monkeypatch.setattr(mw, "show_notice", lambda level, content, **kw: notices.append((level, content)))
    monkeypatch.setattr(dt, "launch_game_in_session", lambda session, cfg, **kw: (launched.append(kw), True)[1])
    monkeypatch.setattr(mw.QTimer, "singleShot", lambda *args, **kw: None)
    window = mw.MainWindow.__new__(mw.MainWindow)
    window._desktop_twin_game_only_hosting = True
    window._desktop_twin_session = SessionIdentity(2, 200)
    window.accountModel = model
    monkeypatch.setattr(mw.MainWindow, "_game_launch_in_progress", staticmethod(lambda w: False))
    monkeypatch.setattr(mw.MainWindow, "_binding_blocked_state", staticmethod(lambda w: False))

    window.startGame()
    assert len(launched) == 1
    assert launched[0]["game_path"] == "D:\\GameB\\StarRail.exe"
    assert launched[0]["uid"] == "2"


def test_desktop_twin_start_all_and_history_retry_use_effective_backend(monkeypatch):
    from app.content import run_controller as rc
    from app.content import run_models as rm
    from utils.windows_session import SessionIdentity

    started = []
    model = SimpleNamespace(
        binding_blocked=lambda: False,
        active=lambda: False,
        _index={"enabled": True},
        accounts=lambda: [
            SimpleNamespace(uid="1", rotate=True),
            SimpleNamespace(uid="2", rotate=True),
        ],
    )
    parent = SimpleNamespace(
        accountModel=model,
        _desktop_twin_session=SessionIdentity(2, 200),
        _desktop_twin_game_only_hosting=True,
        _onStartTask=lambda cmd: (started.append(cmd), True)[1],
    )
    controller = rc.RunController.__new__(rc.RunController)
    controller._desktop_twin_session = SessionIdentity(2, 200)
    controller.parent = lambda: parent
    controller.isTaskRunning = lambda: False
    parent.runController = controller

    assert controller.start_all() is True
    assert started == [{"program": "self", "args": "main", "account": "all"}]

    monkeypatch.setattr(rm.cfg, "get_value", lambda key, default=None: {"control_backend": "adb", "ui_profile": "touch_720"}.get(key, default))
    history = rm.RunHistory.__new__(rm.RunHistory)
    history.parent = lambda: parent
    history.raw = lambda run_id: {"task": "currencywars"}
    entry = SimpleNamespace(
        id="r1",
        status="failed",
        accounts=(SimpleNamespace(uid="1"), SimpleNamespace(uid="2")),
        account=None,
        page_task=None,
        retry_step=None,
    )
    assert history._retry_command(entry) == {"program": "self", "args": "currencywars", "account": "all"}


def test_desktop_twin_process_early_stop_waits_when_cancel_fails(qtbot, monkeypatch):
    from PySide6.QtCore import QProcess
    from app.tools import desktop_twin_process as dtp
    from utils import runs
    from utils.windows_session import SessionIdentity

    state = {"cancel_calls": 0, "cancel_fail": True, "removed": False, "running": True, "record": None, "killed": False}

    class FlakyLauncher:
        def cancel_launch(self):
            state["cancel_calls"] += 1
            if state["cancel_fail"]:
                raise RuntimeError("transient COM error")

        def remove_registration(self):
            state["removed"] = True

        def is_launch_running(self):
            return state["running"]

    proc = dtp.DesktopTwinProcess(SessionIdentity(2, 200), "20261227-000000-abcd")
    proc._state = QProcess.Running
    proc._launcher = FlakyLauncher()
    finished = []
    proc.finished.connect(lambda code, status: finished.append((code, status)))
    monkeypatch.setattr(runs, "load_run", lambda rid: state["record"])
    monkeypatch.setattr(dtp, "_terminate_worker_tree", lambda pid, ct: state["killed"])

    proc.kill()
    assert proc._stopping is True
    assert proc._launcher is not None
    assert finished == []
    assert proc.state() == QProcess.Running

    # 如果随后出现了运行记录和 PID，必须先确认原进程退出再发 finished。
    state["record"] = {"pid": 5678, "pid_create_time": 123.0, "status": runs.STATUS_RUNNING}
    proc._poll()
    assert finished == []
    assert proc.state() == QProcess.Running

    state["killed"] = True
    proc._poll()
    assert len(finished) == 1
    assert proc.state() == QProcess.NotRunning

    # 无运行记录时，cancel_launch 仍失败但排程已结束（is_launch_running=False）也应安全收尾。
    state2 = {"removed": False}

    class FinishedLauncher:
        def cancel_launch(self):
            raise RuntimeError("access denied")

        def remove_registration(self):
            state2["removed"] = True

        def is_launch_running(self):
            return False

    proc2 = dtp.DesktopTwinProcess(SessionIdentity(2, 200), "20261227-000001-abcd")
    proc2._state = QProcess.Running
    proc2._launcher = FinishedLauncher()
    finished2 = []
    proc2.finished.connect(lambda code, status: finished2.append((code, status)))
    state["record"] = None
    proc2.kill()
    assert state2["removed"] is True
    assert len(finished2) == 1
    assert proc2.state() == QProcess.NotRunning


def test_desktop_twin_process_startup_timeout_waits_when_cancel_fails(qtbot, monkeypatch):
    import time
    from PySide6.QtCore import QProcess
    from app.tools import desktop_twin_process as dtp
    from utils import runs
    from utils.windows_session import SessionIdentity

    state = {"cancel_fail": True, "running": True, "record": None, "killed": False}

    class FlakyLauncher:
        def cancel_launch(self):
            if state["cancel_fail"]:
                raise RuntimeError("transient COM error")

        def remove_registration(self):
            pass

        def is_launch_running(self):
            return state["running"]

    monkeypatch.setattr(runs, "load_run", lambda rid: state["record"])
    monkeypatch.setattr(dtp, "_terminate_worker_tree", lambda pid, ct: state["killed"])

    # 场景 1：超时且 Stop 失败时保留句柄，随后出现迟到 PID 必须先确认退出再报 FailedToStart/finished。
    proc = dtp.DesktopTwinProcess(SessionIdentity(2, 200), "20261227-100000-abcd")
    proc._state = QProcess.Running
    proc._startup_deadline = time.monotonic() - 1
    proc._launcher = FlakyLauncher()
    errors, finished = [], []
    proc.errorOccurred.connect(errors.append)
    proc.finished.connect(lambda code, status: finished.append((code, status)))

    proc._poll()
    assert proc._stopping is True
    assert proc._launcher is not None
    assert proc.state() == QProcess.Running
    assert errors == []
    assert finished == []

    state["record"] = {"pid": 6789, "pid_create_time": 456.0, "status": runs.STATUS_RUNNING}
    proc._poll()
    assert proc.state() == QProcess.Running
    assert errors == []
    assert finished == []

    state["killed"] = True
    proc._poll()
    assert errors == [QProcess.FailedToStart]
    assert len(finished) == 1
    assert proc.state() == QProcess.NotRunning

    # 场景 2：超时后 Stop 首次失败、次次成功且无运行记录时，在取消成功后报 FailedToStart/finished。
    state.update(cancel_fail=True, running=True, record=None, killed=False)
    proc2 = dtp.DesktopTwinProcess(SessionIdentity(2, 200), "20261227-100001-abcd")
    proc2._state = QProcess.Running
    proc2._startup_deadline = time.monotonic() - 1
    proc2._launcher = FlakyLauncher()
    errors2, finished2 = [], []
    proc2.errorOccurred.connect(errors2.append)
    proc2.finished.connect(lambda code, status: finished2.append((code, status)))

    proc2._poll()
    assert proc2.state() == QProcess.Running
    assert errors2 == []
    assert finished2 == []

    state["cancel_fail"] = False
    proc2._poll()
    assert errors2 == [QProcess.FailedToStart]
    assert len(finished2) == 1
    assert proc2.state() == QProcess.NotRunning


def test_desktop_twin_process_kill_with_cached_pid_and_missing_record_waits_for_exit(qtbot, monkeypatch):
    from PySide6.QtCore import QProcess
    from app.tools import desktop_twin_process as dtp
    from utils import runs
    from utils.windows_session import SessionIdentity

    state = {"killed": False}
    proc = dtp.DesktopTwinProcess(SessionIdentity(2, 200), "20261227-110000-abcd")
    proc._state = QProcess.Running
    proc._pid = 4321
    proc._pid_create_time = 100.0
    proc._launcher = None
    finished = []
    proc.finished.connect(lambda code, status: finished.append((code, status)))
    monkeypatch.setattr(runs, "load_run", lambda rid: None)
    monkeypatch.setattr(dtp, "_terminate_worker_tree", lambda pid, ct: state["killed"])

    proc.kill()
    assert finished == []
    assert proc.state() == QProcess.Running

    proc._poll()
    assert finished == []
    assert proc.state() == QProcess.Running

    state["killed"] = True
    proc._poll()
    assert len(finished) == 1
    assert proc.state() == QProcess.NotRunning


def test_desktop_twin_process_exits_when_record_missing_and_cached_pid_gone(qtbot, monkeypatch):
    from PySide6.QtCore import QProcess
    from app.tools import desktop_twin_process as dtp
    from utils import runs
    from utils.windows_session import SessionIdentity

    state = {"alive": True}

    def forbid_terminate(_pid, _ct):
        raise AssertionError("非主动停止路径不应终止 worker")

    monkeypatch.setattr(dtp, "_pid_alive_with_create_time", lambda pid, ct: state["alive"])
    monkeypatch.setattr(dtp, "_terminate_worker_tree", forbid_terminate)
    monkeypatch.setattr(runs, "load_run", lambda rid: None)

    proc = dtp.DesktopTwinProcess(SessionIdentity(2, 200), "20261227-120000-abcd")
    proc._state = QProcess.Running
    proc._pid = 4321
    proc._pid_create_time = 100.0
    proc._launcher = None
    finished = []
    proc.finished.connect(lambda code, status: finished.append((code, status)))

    proc._poll()
    assert finished == []
    assert proc.state() == QProcess.Running

    state["alive"] = False
    proc._poll()
    assert finished == [(-1, QProcess.CrashExit)]
    assert proc.state() == QProcess.NotRunning

    # 进程退出后若补读到终态运行记录，应按记录结果正常收尾。
    reads = [None, {"pid": 4322, "status": runs.STATUS_SUCCESS, "exit_code": 0}]
    monkeypatch.setattr(runs, "load_run", lambda rid: reads.pop(0))
    proc2 = dtp.DesktopTwinProcess(SessionIdentity(2, 200), "20261227-120001-abcd")
    proc2._state = QProcess.Running
    proc2._pid = 4322
    proc2._pid_create_time = 100.0
    proc2._launcher = None
    finished2 = []
    proc2.finished.connect(lambda code, status: finished2.append((code, status)))

    proc2._poll()
    assert finished2 == [(0, QProcess.NormalExit)]
    assert proc2.state() == QProcess.NotRunning


def test_desktop_twin_dialog_schedules_and_clears_stray_app_cleanup(monkeypatch):
    from unittest.mock import Mock
    from app.tools import desktop_twin as ui
    from utils.windows_session import SessionIdentity

    calls = []
    monkeypatch.setattr(
        ui, "cleanup_stray_apps_in_session",
        lambda session, **kw: (calls.append((session, kw)), ["Weixin.exe"])[1],
    )
    dialog = ui.DesktopTwinDialog.__new__(ui.DesktopTwinDialog)
    dialog._session = SessionIdentity(2, 200)
    dialog._active_mode = "game_only"
    dialog._connected = True
    dialog._stop_task_until = None
    dialog._logoff_until = None
    dialog._connect_until = None
    dialog._shell_confirmed = True
    dialog._shell_override = Mock(active=False)
    dialog._shell_override_deadline = None
    dialog._explorer_check_until = None
    dialog._explorer_warned = False
    dialog._game_starting_until = None
    dialog._game_executable = r"D:\Games\Star Rail\StarRail.exe"
    dialog._game_process_name = "StarRail.exe"
    dialog._rdp = Mock(error=None)
    dialog._audio_check_at = float("inf")
    dialog._stray_cleanup_deadlines = [100.0, 105.0]
    dialog.parent = lambda: SimpleNamespace(accountModel=None)
    dialog.isVisible = lambda: False

    monkeypatch.setattr(ui.time, "monotonic", lambda: 101.0)
    dialog._poll()
    assert len(calls) == 1
    assert calls[0][0] == SessionIdentity(2, 200)
    assert dialog._stray_cleanup_deadlines == [105.0]

    # 注销时清空尚未触发的清理计划。
    dialog._display_restore_timer = Mock()
    dialog._restore_shell_override = Mock()
    dialog._release_logoff_lease = Mock()
    dialog.retranslateUi = Mock()
    monkeypatch.setattr(ui, "logoff_owned_session", lambda ident: True)
    monkeypatch.setattr(ui, "signal_shell_exit", lambda sid: None)
    dialog._start_logoff()
    assert dialog._stray_cleanup_deadlines == []


def test_desktop_twin_reconnect_skips_stray_app_cleanup(monkeypatch):
    from unittest.mock import Mock
    from app.tools import desktop_twin as ui
    from utils.windows_session import SessionIdentity

    def make_dialog(*, session=None, recovery_session=None):
        dialog = ui.DesktopTwinDialog.__new__(ui.DesktopTwinDialog)
        dialog._session = session
        dialog._recovery_session = recovery_session
        dialog._login_started_at = 100
        dialog._connect_until = 999.0
        dialog._active_mode = "game_only"
        dialog._connected = False
        dialog._child_lease = None
        dialog._shell_confirmed = False
        dialog._shell_override = Mock(active=False)
        dialog._shell_override_deadline = None
        dialog._explorer_check_until = None
        dialog._explorer_warned = False
        dialog._stray_cleanup_deadlines = []
        dialog._rdp = Mock(error=None, logged_on=True)
        dialog.sessionChanged = Mock()
        dialog.retranslateUi = Mock()
        dialog._start_game = Mock()
        dialog._cancel_connection = Mock()
        dialog._report = Mock()
        return dialog

    ident = SessionIdentity(2, 200)
    monkeypatch.setattr(ui, "claim_child_session", lambda _at: ident)
    monkeypatch.setattr(ui, "owned_session_info", lambda _ident: SimpleNamespace(active=True, identity=ident))
    monkeypatch.setattr(ui, "reserve_connection", lambda _sid: Mock())
    monkeypatch.setattr(ui, "confirm_shell_host", lambda _sid: True)

    # 新建会话时安排清理计划。
    fresh = make_dialog()
    fresh._poll_connection(100.0, auto_launch=False)
    assert fresh._stray_cleanup_deadlines == [100.0 + offset for offset in ui._STRAY_CLEANUP_OFFSETS]

    # 重连已有 _session 时不安排清理。
    reconnect = make_dialog(session=ident)
    reconnect._poll_connection(100.0, auto_launch=False)
    assert reconnect._stray_cleanup_deadlines == []

    # 恢复 _recovery_session 时不安排清理。
    recover = make_dialog(recovery_session=ident)
    recover._poll_connection(100.0, auto_launch=False)
    assert recover._stray_cleanup_deadlines == []


def test_desktop_twin_mode_selector_defaults_persists_and_locks(qtbot, monkeypatch):
    from unittest.mock import Mock
    from app.tools import desktop_twin as ui
    from utils.desktop_twin import DESKTOP_TWIN_MODE_DESKTOP, DESKTOP_TWIN_MODE_GAME_ONLY
    from utils.windows_session import SessionIdentity

    saved = {}
    monkeypatch.setattr(ui.cfg, "get_value", lambda k, d=None: saved.get(k, d))
    monkeypatch.setattr(ui.cfg, "set_value", lambda k, v: saved.__setitem__(k, v))
    monkeypatch.setattr(ui.cfg, "_readonly", False, raising=False)
    monkeypatch.setattr(ui.cfg, "writes_suspended", False, raising=False)
    monkeypatch.setattr(ui.DesktopTwinDialog, "_refresh_recovery_session", lambda self: None)
    monkeypatch.setattr(ui.DesktopTwinDialog, "_restore_shell_override", lambda self: None)

    dialog = ui.DesktopTwinDialog(None, Mock())
    qtbot.addWidget(dialog)
    assert dialog._effective_mode() == DESKTOP_TWIN_MODE_DESKTOP
    assert dialog._modeSegment.isEnabled()

    dialog._set_mode(DESKTOP_TWIN_MODE_GAME_ONLY)
    assert dialog._effective_mode() == DESKTOP_TWIN_MODE_GAME_ONLY
    assert saved["desktop_twin_mode"] == DESKTOP_TWIN_MODE_GAME_ONLY
    assert "不加载资源管理器" in dialog._pointLabels[0].text()

    # 已有会话时锁定模式选择，禁止切换
    dialog._session = SessionIdentity(2, 200)
    dialog.retranslateUi()
    assert not dialog._modeSegment.isEnabled()
    dialog._set_mode(DESKTOP_TWIN_MODE_DESKTOP)
    assert dialog._effective_mode() == DESKTOP_TWIN_MODE_GAME_ONLY
    assert saved["desktop_twin_mode"] == DESKTOP_TWIN_MODE_GAME_ONLY
    dialog._timer.stop()
    dialog._session = None


def test_desktop_twin_recovery_detects_mode_from_shell_host(monkeypatch):
    from app.tools import desktop_twin as ui
    from utils.desktop_twin import DESKTOP_TWIN_MODE_DESKTOP, DESKTOP_TWIN_MODE_GAME_ONLY
    from utils.windows_session import SessionIdentity

    ident = SessionIdentity(5, 500)
    dialog = ui.DesktopTwinDialog.__new__(ui.DesktopTwinDialog)
    dialog._lease = None
    dialog._session = None
    dialog._connect_until = None
    dialog._logoff_until = None
    dialog._recovery_session = None
    dialog._recovery_mode = None
    dialog.retranslateUi = lambda: None
    monkeypatch.setattr(ui, "connection_reserved", lambda *a: False)
    monkeypatch.setattr(ui, "disconnected_child_session", lambda: ident)

    monkeypatch.setattr(ui, "shell_host_ready", lambda sid: True)
    dialog._refresh_recovery_session()
    assert dialog._recovery_session == ident
    assert dialog._recovery_mode == DESKTOP_TWIN_MODE_GAME_ONLY

    dialog._recovery_session = None
    monkeypatch.setattr(ui, "shell_host_ready", lambda sid: False)
    dialog._refresh_recovery_session()
    assert dialog._recovery_session == ident
    assert dialog._recovery_mode == DESKTOP_TWIN_MODE_DESKTOP


def test_desktop_twin_full_desktop_connect_skips_shell_override_and_cleanup(monkeypatch):
    from unittest.mock import Mock
    from app.tools import desktop_twin as ui
    from utils.desktop_twin import DESKTOP_TWIN_MODE_DESKTOP
    from utils.windows_session import SessionIdentity

    ident = SessionIdentity(3, 300)
    shell_calls = []
    log_calls = []
    opened = []
    dialog = ui.DesktopTwinDialog.__new__(ui.DesktopTwinDialog)
    dialog._active_mode = DESKTOP_TWIN_MODE_DESKTOP
    dialog._recovery_mode = None
    dialog._selected_mode = DESKTOP_TWIN_MODE_DESKTOP
    dialog._session = None
    dialog._recovery_session = None
    dialog._login_started_at = 100
    dialog._connect_until = 999.0
    dialog._connected = False
    dialog._child_lease = None
    dialog._replace_assistant = False
    dialog._shell_override = Mock(active=False)
    dialog._stray_cleanup_deadlines = []
    dialog._rdp = Mock(error=None, logged_on=True)
    dialog._log = Mock(startDesktopTwinLog=log_calls.append)
    dialog._open_assistant = lambda: opened.append(True)
    dialog._start_game = lambda **kw: (_ for _ in ()).throw(AssertionError("full desktop mode must not auto launch game"))
    dialog.sessionChanged = Mock()
    dialog.retranslateUi = Mock()
    dialog._cancel_connection = Mock()
    dialog._report = Mock()
    monkeypatch.setattr(ui, "claim_child_session", lambda _at: ident)
    monkeypatch.setattr(ui, "reserve_connection", lambda _sid: Mock())
    monkeypatch.setattr(ui, "confirm_shell_host", lambda _sid: shell_calls.append(_sid))

    dialog._poll_connection(100.0, auto_launch=True)
    assert shell_calls == []
    assert dialog._stray_cleanup_deadlines == []
    assert log_calls == [ident]
    assert opened == [True]
    dialog.sessionChanged.emit.assert_not_called()


def test_run_controller_game_only_pause_resume_and_cooperative_stop(qtbot, tmp_path, monkeypatch):
    import json
    import os
    from pathlib import Path
    from PySide6.QtCore import QProcess
    from app.content import run_controller as rc
    from app.tools.desktop_twin_process import DesktopTwinProcess
    from utils.pause import (
        COMMAND_PAUSE,
        COMMAND_RESUME,
        COMMAND_STOP,
        STATE_PAUSED,
        STATE_RUNNING,
        STATE_STOPPING,
    )
    from utils.windows_session import SessionIdentity

    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    monkeypatch.setattr(rc.paths, "cache_dir", lambda: str(cache_dir))

    controller = rc.RunController()
    qtbot.addWidget(controller.parent()) if controller.parent() is not None else None
    control_file = tmp_path / "run.control"
    proc = DesktopTwinProcess(SessionIdentity(7, 700), "20261228-120000-abcd", str(control_file), controller)
    proc._desktop_twin_session_id = 7
    proc._state = QProcess.Running
    proc._pid = 4321
    proc.kill = Mock()

    controller.process = proc
    controller._pause_supported = True
    controller._pause_state = STATE_RUNNING

    assert controller._pauseControlPath() == os.path.abspath(str(control_file))

    controller._onPauseToggle()
    assert json.loads(control_file.read_text(encoding="utf-8"))["command"] == COMMAND_PAUSE
    assert not (cache_dir / "pause.json").exists()

    state_file = Path(str(control_file) + ".state")
    state_file.write_text(json.dumps({"state": STATE_PAUSED}), encoding="utf-8")
    controller._syncPauseState()
    assert controller._pause_state == STATE_PAUSED

    controller._onPauseToggle()
    assert json.loads(control_file.read_text(encoding="utf-8"))["command"] == COMMAND_RESUME

    scheduled = []
    monkeypatch.setattr(rc.QTimer, "singleShot", lambda _ms, cb: scheduled.append(cb))
    controller.stopTask()
    assert json.loads(control_file.read_text(encoding="utf-8"))["command"] == COMMAND_STOP
    assert scheduled

    state_file.write_text(json.dumps({"state": STATE_STOPPING}), encoding="utf-8")
    scheduled.pop(0)()
    proc.kill.assert_called_once_with()
    proc._timer.stop()


def test_run_controller_kill_processes_scopes_to_desktop_twin_session(monkeypatch):
    import os
    import subprocess
    from PySide6.QtCore import QProcess
    from app.content import run_controller as rc

    commands = []
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: commands.append(cmd))
    monkeypatch.setattr(subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    monkeypatch.setattr(os, "name", "nt")
    monkeypatch.setattr(rc, "in_desktop_twin", lambda: False)

    # 1. 单游戏窗口分身进程：应按保存的 _desktop_twin_session_id 限定 SESSION 过滤
    controller = rc.RunController()
    twin_proc = SimpleNamespace(
        _desktop_twin_session_id=7,
        state=lambda: QProcess.NotRunning,
        readAllStandardOutput=lambda: b"",
        readAllStandardError=lambda: b"",
        deleteLater=lambda: None,
    )
    controller.process = twin_proc
    controller._pending_task_meta = {"kill_processes": ["Game.exe"], "notify": False}
    controller._onProcessFinished(0, QProcess.NormalExit, twin_proc)
    assert commands[-1] == ["taskkill", "/IM", "Game.exe", "/F", "/FI", "SESSION eq 7"]

    # 2. 普通宿主进程：保持原有无 SESSION 过滤的命令
    host_proc = SimpleNamespace(
        state=lambda: QProcess.NotRunning,
        readAllStandardOutput=lambda: b"",
        readAllStandardError=lambda: b"",
        deleteLater=lambda: None,
    )
    controller.process = host_proc
    controller._pending_task_meta = {"kill_processes": ["Game.exe"], "notify": False}
    controller._onProcessFinished(0, QProcess.NormalExit, host_proc)
    assert commands[-1] == ["taskkill", "/IM", "Game.exe", "/F"]
