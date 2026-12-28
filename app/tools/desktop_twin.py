"""桌面分身的连接、显示和子会话 GUI 生命周期。"""

import ctypes
import os
import sys
import time
from ctypes import wintypes
from pathlib import Path

import win32con
import win32gui
from PySide6.QtCore import QEvent, QPoint, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QTextLayout
from PySide6.QtWidgets import (QApplication, QBoxLayout, QDialog, QFrame, QHBoxLayout, QLayout, QPushButton,
                               QSizePolicy, QVBoxLayout, QWidget)
from qfluentwidgets import (Action, BodyLabel, Dialog, HyperlinkButton, IconWidget, IndeterminateProgressRing,
                            InfoBarIcon, MenuAnimationType, PrimaryPushButton, PushButton, RoundMenu, SegmentedWidget,
                            SplitPushButton, SubtitleLabel, TextWrap, ToolTipFilter, ToolTipPosition, isDarkTheme, qconfig)
from qfluentwidgets import FluentIcon as FIF

from utils import paths
from app.common.icon import UiIcon
from app.common.local_instance import notify_existing_instance
from module.config import cfg
from app.common.style_sheet import StyleSheet
from app.common.holiday import holiday_clock
from app.common.theme_assets import application_name
from app.common.window_icon import runtime_icon_path, set_window_icon
from app.components.notice_bar import InfoBar, NoticeBar
from app.components.pill_label import PillLabel, pill_colors
from app.pages.common import is_evernight
from app.tools.process_audio import ProcessAudioMuter
from app.tools.desktop_twin_policy import TwinAuthPolicy
from app.tools.rdp_control import DESKTOP_SIZE, RdpControl
from module.localization import tr
from module.logger import log
from utils.admin import is_user_admin
from utils.desktop_twin import (
    DESKTOP_TWIN_MODE_DESKTOP, DESKTOP_TWIN_MODE_GAME_ONLY, DesktopTwinError, ScheduledLauncher,
    check_child_available, check_parent_session, claim_child_session, cleanup_stray_apps_in_session,
    connection_reserved, desktop_twin_selected_account, disconnected_child_session,
    explorer_running_in_session, game_running_in_session, launch_game_in_session, launcher_server_key,
    logoff_owned_session, normalize_desktop_twin_mode, owned_session_info, reserve_connection,
    reserve_disconnected_child, session_exists, shell_start_command, terminate_game_in_session,
)
from utils.desktop_twin_shell import (
    CustomShellOverride, confirm_shell_host, shell_host_ready, signal_shell_exit,
)
from utils.desktop_twin_diagnostics import record_error
from utils.windows_session import child_sessions_enabled, enable_child_sessions, process_session_id, session_info

_STRAY_CLEANUP_OFFSETS = (2.0, 5.0, 10.0, 16.0)


_DESKTOP_ASPECT = DESKTOP_SIZE[0] / DESKTOP_SIZE[1]
_INTRO_WIDTH = 580
_DOCS_URL = "https://m7a.top/docs/#/assets/docs/{doc}"
# 内容区底色，与 assets/app/qss/*/desktop_twin.qss 一致；系统标题栏用同一颜色
_SURFACE_COLOR = {False: QColor(255, 255, 255), True: QColor(43, 43, 43)}
# WinUI 状态色 (浅色, 深色)
_STATUS_COLORS = {
    "idle": ("#8a8a8a", "#9d9d9d"),
    "ok": ("#0f7b0f", "#6ccb5f"),
    "warn": ("#9d5d00", "#fce100"),
    "error": ("#c42b1c", "#ff99a4"),
}
_ALTERNATIVE = 2  # 确认窗口第三个按钮的返回值
# RDP OnDisconnected 低字节为 0x07（>= 256）属于安全 / 认证层断开。
_RDP_SECURITY_DISCONNECT_CLASS = 0x07


def _is_authentication_error(rdp_code):
    """判断 RDP 断开码是否属于安全 / 认证层（0x**07，且 >= 256）。

    覆盖 519 (0x0207)、2055 (0x0807)、2823 (0x0B07)、4871 (0x1307)、6151 (0x1807) 等；
    排除网络层（如 516 / 0x0204）、超时或内部错误（如 7 / 0x0007、1032 / 0x0408）。
    """
    return (
        isinstance(rdp_code, int)
        and not isinstance(rdp_code, bool)
        and rdp_code >= 256
        and (rdp_code & 0xFF) == _RDP_SECURITY_DISCONNECT_CLASS
    )
# 处于这些状态时窗口尺寸由系统决定，换页后等还原再调整
_STATE_KEEPS_SIZE = Qt.WindowState.WindowMinimized | Qt.WindowState.WindowMaximized | Qt.WindowState.WindowFullScreen
# 按钮栏的内边距 (左, 上, 右, 下)：False 为底栏，True 为右侧竖排的侧栏
_BAR_MARGINS = {False: (16, 12, 16, 12), True: (12, 12, 12, 12)}
_BAR_BORDER = 1  # 按钮栏与画面之间的描边，与 qss 中 #footerBar 的描边宽度一致


def docs_url(section=None):
    """按界面语言打开对应译本，没有译本时回退到简体中文文档。"""
    from module.localization.languages import localized_doc_path

    doc = os.path.splitext(os.path.basename(localized_doc_path("DesktopTwin")))[0]
    url = _DOCS_URL.format(doc=doc)
    return f"{url}?id={section}" if section else url


def _set_frame_theme(hwnd, dark):
    """系统标题栏跟随应用主题，并与内容区同色。"""
    dwmapi = ctypes.windll.dwmapi
    enabled = ctypes.c_int(int(dark))
    # 20 = DWMWA_USE_IMMERSIVE_DARK_MODE；Windows 10 2004 之前为 19
    if dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(enabled), ctypes.sizeof(enabled)):
        dwmapi.DwmSetWindowAttribute(hwnd, 19, ctypes.byref(enabled), ctypes.sizeof(enabled))
    color = _SURFACE_COLOR[dark]
    colorref = wintypes.DWORD(color.red() | color.green() << 8 | color.blue() << 16)
    # 35 = DWMWA_CAPTION_COLOR，仅 Windows 11 支持，旧系统会忽略
    dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(colorref), ctypes.sizeof(colorref))
    win32gui.SetWindowPos(hwnd, 0, 0, 0, 0, 0, win32con.SWP_FRAMECHANGED | win32con.SWP_NOMOVE
                          | win32con.SWP_NOSIZE | win32con.SWP_NOZORDER | win32con.SWP_NOACTIVATE)


class _HeroIcon(QWidget):
    """说明页的主题色图标块。"""

    def __init__(self, icon, parent=None):
        super().__init__(parent)
        self._icon = icon
        self.setFixedSize(48, 48)
        qconfig.themeChanged.connect(self._onThemeChanged)

    def _onThemeChanged(self):
        self.update()

    def paintEvent(self, e):
        text, background, border = pill_colors(isDarkTheme())
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(border, 1))
        painter.setBrush(background)
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 10, 10)
        self._icon.render(painter, QRectF(12, 12, 24, 24), fill=text.name())


class _StatusIndicator(QWidget):
    """状态圆点；进行中的状态改为转圈，按钮暂时变灰时不会像是卡住了。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(16, 16)
        self._level = "idle"
        self._ring = IndeterminateProgressRing(self, start=False)
        self._ring.setFixedSize(16, 16)
        self._ring.setStrokeWidth(2)
        self._ring.hide()
        qconfig.themeChanged.connect(self._onThemeChanged)

    def level(self):
        return self._level

    def setLevel(self, level):
        if level == self._level:
            return
        self._level = level
        busy = level == "busy"
        self._ring.setVisible(busy)
        if busy:
            self._ring.start()
        else:
            self._ring.stop()
        self.update()

    def _onThemeChanged(self):
        self.update()

    def paintEvent(self, e):
        if self._level == "busy":
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(_STATUS_COLORS[self._level][isDarkTheme()]))
        painter.drawEllipse(QRectF(4, 4, 8, 8))


def _inset(widget):
    """控件四周不属于内容的 (宽, 高)：样式表描边占用的内容边距，加上它的布局边距。"""
    margins = widget.contentsMargins()
    if widget.layout() is not None:
        margins += widget.layout().contentsMargins()
    return margins.left() + margins.right(), margins.top() + margins.bottom()


class _AspectLayout(QLayout):
    """按分身桌面的比例摆放唯一的控件，并在剩余空间中居中。

    控件自身的描边和边距不计入比例。窗口比例与画面不一致时，例如最大化或贴靠到屏幕一侧，
    两侧或上下留白，画面不会被拉伸。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._item = None

    def addItem(self, item):
        self._item = item

    def count(self):
        return 0 if self._item is None else 1

    def itemAt(self, index):
        return self._item if index == 0 else None

    def takeAt(self, index):
        item = self.itemAt(index)
        if item is not None:
            self._item = None
        return item

    def minimumSize(self):
        size = self._item.minimumSize() if self._item is not None else QSize(0, 0)
        return size.grownBy(self.contentsMargins())

    def sizeHint(self):
        return self.minimumSize()

    def setGeometry(self, rect):
        super().setGeometry(rect)
        if self._item is None:
            return
        area = rect.marginsRemoved(self.contentsMargins())
        border = self._border()
        width = area.width() - border.width()
        height = area.height() - border.height()
        # 相差 1 像素以内是缩放取整的误差，直接铺满
        if width > round(height * _DESKTOP_ASPECT) + 1:
            width = round(height * _DESKTOP_ASPECT)
        elif height > round(width / _DESKTOP_ASPECT) + 1:
            height = round(width / _DESKTOP_ASPECT)
        size = (QSize(width, height) + border).expandedTo(self._item.minimumSize())
        self._item.setGeometry(QRect(area.x() + (area.width() - size.width()) // 2,
                                     area.y() + (area.height() - size.height()) // 2, size.width(), size.height()))

    def _border(self):
        widget = self._item.widget()
        if widget is None:
            return QSize(0, 0)
        return QSize(*_inset(widget))


class _StatusLabel(BodyLabel):
    """底栏里单行显示，放不下时省略，悬停查看全文；底栏高度固定，分身画面才能保持 16:9。

    侧栏里宽度有限、高度充足，按宽度换行显示全文。换行不用 QLabel 自带的 wordWrap：
    它会让整个窗口的布局变成高度随宽度变化，Qt 会因此改写窗口的最小尺寸。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._fullText = ""
        self._wrapping = False
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(64)
        self.installEventFilter(ToolTipFilter(self, 300, ToolTipPosition.TOP))

    def fullText(self):
        return self._fullText

    def setFullText(self, text):
        self._fullText = text
        self._refresh()

    def setWrapping(self, wrapping):
        self._wrapping = wrapping
        self._refresh()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._refresh()

    def _refresh(self):
        if self._wrapping:
            shown = "\n".join(self._wrappedLines())
        else:
            shown = self.fontMetrics().elidedText(self._fullText, Qt.TextElideMode.ElideRight, self.width())
        if shown != self.text():
            self.setText(shown)
        self.setToolTip(self._fullText if not self._wrapping and shown != self._fullText else "")

    def _wrappedLines(self):
        layout = QTextLayout(self._fullText, self.font())
        lines = []
        layout.beginLayout()
        while (line := layout.createLine()).isValid():
            line.setLineWidth(self.width())
            start = line.textStart()
            lines.append(self._fullText[start:start + line.textLength()].rstrip())
        layout.endLayout()
        return lines


class _GameSplitButton(SplitPushButton):
    """启动游戏拆分按钮：在侧栏里与普通按钮同宽，靠近屏幕底边时向上展开菜单。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        self.button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.hBoxLayout.setAlignment(self.button, Qt.AlignmentFlag(0))
        self.button.setAutoDefault(False)
        self.button.installEventFilter(ToolTipFilter(self.button, 300, ToolTipPosition.TOP))
        self.dropButton.installEventFilter(ToolTipFilter(self.dropButton, 300, ToolTipPosition.TOP))

    def setToolTip(self, text):
        super().setToolTip(text)
        self.button.setToolTip(text)

    def showFlyout(self):
        if not self.flyout:
            return
        menu = self.flyout
        if isinstance(menu, RoundMenu):
            menu.view.setMinimumWidth(self.width())
            menu.view.adjustSize()
            menu.adjustSize()
            dx = menu.layout().contentsMargins().left()
            x = -menu.width() // 2 + dx + self.width() // 2
            below = self.mapToGlobal(QPoint(x, self.height()))
            above = self.mapToGlobal(QPoint(x, 0))
            area = self.screen().availableGeometry() if self.screen() else None
            if (area is not None and below.y() + menu.height() > area.bottom()
                    and above.y() - menu.height() >= area.top()):
                menu.exec(above, aniType=MenuAnimationType.PULL_UP)
            else:
                menu.exec(below, aniType=MenuAnimationType.DROP_DOWN)
            return
        super().showFlyout()


class DesktopTwinDialog(QDialog):
    hostingChanged = Signal(bool)
    gameOnlyHostingChanged = Signal(bool)
    sessionChanged = Signal(object)

    def __init__(self, parent, log_page, check_ready=None):
        super().__init__(parent)
        self.setWindowFlag(Qt.WindowType.WindowMinMaxButtonsHint)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setObjectName("desktopTwinDialog")
        self._log = log_page
        self._check_ready = check_ready
        self._selected_mode = normalize_desktop_twin_mode(cfg.get_value("desktop_twin_mode", DESKTOP_TWIN_MODE_DESKTOP))
        self._active_mode = None
        self._recovery_mode = None
        self._lease = None
        self._child_lease = None
        self._session = None
        self._recovery_session = None
        self._recovery_check_at = 0.0
        self._connected = False
        self._connect_until = None
        self._launcher = None
        self._launch_until = None
        self._replace_assistant = False
        self._quit_until = None
        self._game_starting_until = None
        self._game_process_name = ""
        self._game_executable = ""
        self._shell_confirmed = False
        self._stop_task_until = None
        self._logoff_until = None
        self._logoff_lease = None
        self._display_restore_timer = QTimer(self, singleShot=True, interval=15000)
        self._display_restore_timer.timeout.connect(self._restore_display_after_launch)
        self._error = ""
        self._error_doc_section = None
        self._auth_policy = TwinAuthPolicy()
        self._force_guest_available = False
        self._shell_override = CustomShellOverride()
        self._shell_override_deadline = None
        self._explorer_check_until = None
        self._explorer_warned = False
        self._shell_confirmed = False
        self._stray_cleanup_deadlines = []
        self._restore_shell_override()
        # 分身的声音由本进程里的 RDP 控件播放，窗口看不见时静音
        self._audio = ProcessAudioMuter(marker=os.path.abspath(os.path.join(paths.cache_dir(), "desktop_twin_muted")))
        self._audio_check_at = 0.0
        self._audio_error = ""
        self._sizing_from = None  # 拖动边框开始时的窗口矩形
        self._fit_on_restore = False

        self._intro = self._createIntro()

        # RDP 控件是原生子窗口，会盖住同区域的 Qt 控件，所以外框和底栏都放在它的四周。
        self._screen = QWidget(self)
        self._screenFrame = QFrame(self._screen)
        self._screenFrame.setObjectName("screenFrame")
        self._rdp = RdpControl(self._screenFrame)
        self._rdp.setMinimumSize(360, 202)
        self._rdp.hide()
        frameLayout = QVBoxLayout(self._screenFrame)
        frameLayout.setContentsMargins(1, 1, 1, 1)
        frameLayout.addWidget(self._rdp)
        screenLayout = _AspectLayout(self._screen)
        screenLayout.setContentsMargins(12, 12, 12, 12)
        screenLayout.addWidget(self._screenFrame)
        self._screen.hide()

        self._footerBar = QFrame(self)
        self._footerBar.setObjectName("footerBar")
        self._indicator = _StatusIndicator(self._footerBar)
        self._status = _StatusLabel(self._footerBar)
        self._docs_button = HyperlinkButton(self._footerBar)
        self._docs_button.setIcon(FIF.HELP)
        self._credentials_button = PushButton(FIF.FINGERPRINT, "", self._footerBar)
        self._connect_button = PrimaryPushButton(self._footerBar)
        self._assistant_button = _GameSplitButton(self._footerBar)
        self._assistant_menu = RoundMenu(parent=self)
        self._switch_window_action = Action(FIF.LAYOUT, "", self._assistant_menu, triggered=self._switch_window)
        self._show_desktop_action = Action(FIF.HOME, "", self._assistant_menu, triggered=self._show_desktop)
        self._assistant_menu.addActions([self._switch_window_action, self._show_desktop_action])
        self._assistant_button.setFlyout(self._assistant_menu)
        self._game_button = _GameSplitButton(self._footerBar)
        self._game_menu = RoundMenu(parent=self)
        self._restart_game_action = Action(FIF.SYNC, "", self._game_menu, triggered=self._restart_game)
        self._stop_game_action = Action(FIF.CLOSE, "", self._game_menu, triggered=self._stop_game)
        self._game_menu.addActions([self._restart_game_action, self._stop_game_action])
        self._game_button.setFlyout(self._game_menu)
        self._mute_button = PushButton(self._footerBar)
        self._mute_button.setCheckable(True)
        self._hide_button = PushButton(FIF.HIDE, "", self._footerBar)
        self._logoff_button = PushButton(FIF.POWER_BUTTON, "", self._footerBar)
        self._logoff_button.setAutoDefault(False)
        self._bar_buttons = (self._docs_button, self._credentials_button, self._connect_button,
                             self._assistant_button, self._game_button, self._mute_button,
                             self._hide_button, self._logoff_button)
        for button in self._bar_buttons:
            if button not in (self._assistant_button, self._game_button):
                button.installEventFilter(ToolTipFilter(button, 300, ToolTipPosition.TOP))

        # 底栏和侧栏共用这一套控件，切换时只改排列方向、拉伸和留白，见 _apply_bar_layout
        self._statusRow = QHBoxLayout()
        self._statusRow.setSpacing(8)
        self._statusRow.addWidget(self._indicator)
        self._statusRow.addWidget(self._status, 1)
        self._footer = QBoxLayout(QBoxLayout.Direction.LeftToRight, self._footerBar)
        self._footer.setSpacing(8)
        self._footer.addLayout(self._statusRow)
        self._footer.addStretch()
        self._footer.addWidget(self._docs_button)
        self._footer.addSpacing(4)
        for button in self._bar_buttons[1:]:
            self._footer.addWidget(button)

        self._body = QBoxLayout(QBoxLayout.Direction.TopToBottom)
        self._body.setSpacing(0)
        self._body.addWidget(self._screen, 1)
        self._body.addWidget(self._footerBar)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._intro, 1)
        layout.addLayout(self._body)
        self._side_bar = None
        self._arranging_bar = False
        self._apply_bar_layout(False)

        self._credentials_button.clicked.connect(self._manage_credentials)
        self._connect_button.clicked.connect(self._toggle_connection)
        self._assistant_button.clicked.connect(self._open_assistant)
        self._game_button.clicked.connect(self._start_game)
        self._mute_button.clicked.connect(self._toggle_mute)
        self._hide_button.clicked.connect(self.hide)
        self._logoff_button.clicked.connect(self._request_logoff)
        StyleSheet.DESKTOP_TWIN.apply(self)
        qconfig.themeChanged.connect(self._applyFrameTheme)
        qconfig.themeColorChanged.connect(self._updateBrandIcon)
        holiday_clock().changed.connect(self._updateBrandIcon)
        self._updateBrandIcon()
        self._timer = QTimer(self, interval=250)
        self._timer.timeout.connect(self._poll)
        self._timer.start()
        set_viewport = getattr(self._log, "setDesktopTwinViewport", None)
        if callable(set_viewport):
            set_viewport(self)
        self.retranslateUi()
        self._set_screen_visible(False)

    def _effective_mode(self) -> str:
        return self._active_mode or self._recovery_mode or self._selected_mode

    def _is_game_only(self) -> bool:
        return self._effective_mode() == DESKTOP_TWIN_MODE_GAME_ONLY

    def _set_mode(self, mode: str) -> None:
        if (self._session is not None or self._connect_until is not None
                or self._recovery_session is not None or self._logoff_until is not None
                or self._quit_until is not None or self._stop_task_until is not None):
            current = self._effective_mode()
            if hasattr(self, "_modeSegment") and self._modeSegment.currentRouteKey() != current:
                self._modeSegment.setCurrentItem(current)
            return
        normalized = normalize_desktop_twin_mode(mode)
        if normalized == self._selected_mode:
            return
        self._selected_mode = normalized
        if not getattr(cfg, "_readonly", False) and not getattr(cfg, "writes_suspended", False):
            try:
                cfg.set_value("desktop_twin_mode", normalized)
            except OSError as exc:
                log.warning(f"桌面分身：保存模式偏好失败（{exc}）")
        self.retranslateUi()
        self._fit_intro()

    def overlayTarget(self):
        if (not self._is_game_only() or not self._connected or not self.isVisible() or self.isMinimized()
                or self._rdp.isHidden() or getattr(self._rdp, "_parked", False)
                or self._rdp.width() <= 0 or self._rdp.height() <= 0
                or QApplication.activeModalWidget() is not None):
            return None
        top_left = self._rdp.mapToGlobal(QPoint(0, 0))
        return int(self.winId()), (top_left.x(), top_left.y(), self._rdp.width(), self._rdp.height())

    def _sync_overlay(self):
        sync = getattr(self._log, "updateLogOverlay", None)
        if callable(sync):
            sync()

    def _createIntro(self):
        intro = QWidget(self)
        self._heroIcon = _HeroIcon(FIF.APPLICATION, intro)
        self._titleLabel = SubtitleLabel(intro)
        self._experimentalPill = PillLabel(parent=intro)
        self._descLabel = BodyLabel(intro)
        self._descLabel.setWordWrap(True)
        self._descLabel.setTextColor(QColor(96, 96, 96), QColor(206, 206, 206))

        self._modeSegment = SegmentedWidget(intro)
        self._modeSegment.addItem(
            DESKTOP_TWIN_MODE_DESKTOP, "",
            onClick=lambda _=False: self._set_mode(DESKTOP_TWIN_MODE_DESKTOP),
        )
        self._modeSegment.addItem(
            DESKTOP_TWIN_MODE_GAME_ONLY, "",
            onClick=lambda _=False: self._set_mode(DESKTOP_TWIN_MODE_GAME_ONLY),
        )
        self._modeSegment.setCurrentItem(self._effective_mode())

        self._pointsCard = QFrame(intro)
        self._pointsCard.setObjectName("pointsCard")
        pointsLayout = QVBoxLayout(self._pointsCard)
        pointsLayout.setContentsMargins(16, 14, 16, 14)
        pointsLayout.setSpacing(10)
        self._pointLabels = []
        for icon in (UiIcon.PERSON, FIF.FINGERPRINT, FIF.GAME, UiIcon.PEOPLE_SWAP, FIF.POWER_BUTTON):
            iconWidget = IconWidget(icon, self._pointsCard)
            iconWidget.setFixedSize(16, 16)
            label = BodyLabel(self._pointsCard)
            label.setWordWrap(True)
            iconLayout = QVBoxLayout()
            iconLayout.setContentsMargins(0, 2, 0, 0)
            iconLayout.addWidget(iconWidget)
            iconLayout.addStretch(1)
            row = QHBoxLayout()
            row.setSpacing(12)
            row.addLayout(iconLayout)
            row.addWidget(label, 1)
            pointsLayout.addLayout(row)
            self._pointLabels.append(label)

        # 错误放在说明页里完整显示；连接后画面区域固定，改由底栏显示
        self._errorHolder = QWidget(intro)
        self._errorBar = NoticeBar(InfoBarIcon.ERROR, self._errorHolder, closable=True)
        self._error_docs_button = HyperlinkButton(self._errorBar)
        self._error_docs_button.setIcon(FIF.HELP)
        self._errorBar.addWidget(self._error_docs_button)
        self._fix_auth_button = PushButton(self._errorBar)
        self._fix_auth_button.setAutoDefault(False)
        self._fix_auth_button.clicked.connect(self._fix_auth_policy)
        self._errorBar.addWidget(self._fix_auth_button)
        self._errorBar.closed.connect(self._dismiss_error)
        errorLayout = QVBoxLayout(self._errorHolder)
        errorLayout.setContentsMargins(0, 12, 0, 0)
        errorLayout.addWidget(self._errorBar)
        self._errorHolder.hide()
        self._restore_policy_button = HyperlinkButton(intro)
        self._restore_policy_button.setAutoDefault(False)
        self._restore_policy_button.clicked.connect(self._restore_auth_policy)

        titleRow = QHBoxLayout()
        titleRow.setSpacing(10)
        titleRow.addWidget(self._titleLabel)
        titleRow.addWidget(self._experimentalPill, 0, Qt.AlignmentFlag.AlignVCenter)
        titleRow.addStretch(1)
        headText = QVBoxLayout()
        headText.setSpacing(4)
        headText.addLayout(titleRow)
        headText.addWidget(self._descLabel)
        header = QHBoxLayout()
        header.setSpacing(16)
        header.addWidget(self._heroIcon, 0, Qt.AlignmentFlag.AlignTop)
        header.addLayout(headText, 1)

        layout = QVBoxLayout(intro)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(0)
        layout.addLayout(header)
        layout.addSpacing(14)
        layout.addWidget(self._modeSegment, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addSpacing(14)
        layout.addWidget(self._pointsCard)
        layout.addWidget(self._errorHolder)
        layout.addWidget(self._restore_policy_button, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addStretch(1)
        return intro

    def _manage_credentials(self):
        from app.tools.desktop_twin_credentials import saved_account
        from app.tools.desktop_twin_password_dialog import TwinPasswordDialog

        try:
            account = saved_account()
        except RuntimeError as exc:
            record_error("读取分身凭据", exc)
            self._log.appendLog(f"桌面分身：{exc}\n")
            InfoBar.error(tr("自动登录"), str(exc), orient=Qt.Vertical, duration=5000, parent=self)
            return
        box = TwinPasswordDialog(account, self)
        try:
            box.exec()
        finally:
            box.deleteLater()

    @property
    def active(self):
        return self._lease is not None

    def _picture_chrome(self):
        """分身画面四周占用的 (宽, 高)：外边距、画面框的描边和边距。"""
        outer = self._screen.layout().contentsMargins()
        border_width, border_height = _inset(self._screenFrame)
        return outer.left() + outer.right() + border_width, outer.top() + outer.bottom() + border_height

    def _screen_chrome(self):
        """按钮放在底栏时，分身画面以外占用的 (宽, 高)。普通窗口始终按底栏定尺寸。"""
        width, height = self._picture_chrome()
        return width, height + self._bar_extent(False)

    def _bar_extent(self, side):
        """底栏的高度（side=False）或侧栏的宽度（side=True）。按控件尺寸计算，与当前的排法无关。"""
        left, top, right, bottom = _BAR_MARGINS[side]
        buttons = [button for button in self._bar_buttons if not button.isHidden()]
        if side:
            status = self._indicator.width() + self._statusRow.spacing() + self._status.minimumWidth()
            return _BAR_BORDER + left + right + max([status] + [button.sizeHint().width() for button in buttons])
        line = max(self._indicator.height(), self._status.fontMetrics().height())
        return _BAR_BORDER + top + bottom + max([line] + [button.sizeHint().height() for button in buttons])

    def _wants_side_bar(self, size):
        """侧栏能让画面更大时改用侧栏，例如在 16:9 屏幕上最大化。说明页始终用底栏。"""
        if self._rdp.isHidden():
            return False
        chrome_width, chrome_height = self._picture_chrome()

        def picture_width(width, height):
            return min(width - chrome_width, (height - chrome_height) * _DESKTOP_ASPECT)

        bottom = picture_width(size.width(), size.height() - self._bar_extent(False))
        side = picture_width(size.width() - self._bar_extent(True), size.height())
        return side > bottom

    def _update_bar_layout(self):
        """按窗口尺寸选择底栏或侧栏，排法变了返回 True。"""
        side = self._wants_side_bar(self.size())
        if side == self._side_bar:
            return False
        self._apply_bar_layout(side)
        return True

    def _apply_bar_layout(self, side):
        """在底栏和右侧竖排的侧栏之间切换：控件不变，只改排列方向、拉伸、留白和描边位置。"""
        self._side_bar = side
        horizontal, vertical = QBoxLayout.Direction.LeftToRight, QBoxLayout.Direction.TopToBottom
        self._body.setDirection(horizontal if side else vertical)
        self._footer.setDirection(vertical if side else horizontal)
        self._footer.setContentsMargins(*_BAR_MARGINS[side])
        # 底栏：状态文字占满按钮左侧；侧栏：状态在顶端，按钮靠底部，仍在窗口右下角附近
        self._footer.setStretch(0, 0 if side else 1)
        self._footer.setStretch(1, 1 if side else 0)
        self._statusRow.setAlignment(self._indicator,
                                     Qt.AlignmentFlag.AlignTop if side else Qt.AlignmentFlag.AlignVCenter)
        self._status.setWrapping(side)
        # 描边从顶边换到左边。重新套用样式表后，QFrame 要收到 StyleChange 才会按新描边更新内容边距
        self._footerBar.setProperty("side", side)
        self._footerBar.style().unpolish(self._footerBar)
        self._footerBar.style().polish(self._footerBar)
        QApplication.sendEvent(self._footerBar, QEvent(QEvent.Type.StyleChange))

    def moveEvent(self, e):
        super().moveEvent(e)
        self._sync_overlay()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self._arranging_bar:
            return
        self._arranging_bar = True
        try:
            # 换了排法立即重排，不等下一轮事件，避免先按旧排法画出一帧
            if self._update_bar_layout():
                self.layout().activate()
        finally:
            self._arranging_bar = False
            self._sync_overlay()

    def _height_for_desktop(self, width):
        chrome_width, chrome_height = self._screen_chrome()
        return round((width - chrome_width) / _DESKTOP_ASPECT) + chrome_height

    def _set_screen_visible(self, visible):
        """在说明页和分身画面之间切换，按内容调整窗口大小并保持窗口中心不动。"""
        center = self.frameGeometry().center() if self.isVisible() else None
        self._intro.setVisible(not visible)
        self._credentials_button.setVisible(not visible)
        self._screen.setVisible(visible)
        self._rdp.setVisible(visible)
        self._update_bar_layout()
        self._fit_page(center)

    def _fit_page(self, center=None):
        """按当前页设定窗口大小。最大化或最小化时只换页，还原后再调整。"""
        if self.windowState() & _STATE_KEEPS_SIZE:
            self._fit_on_restore = True
            return
        self._fit_on_restore = False
        if self._rdp.isHidden():
            self.resize(_INTRO_WIDTH, self._intro_height(_INTRO_WIDTH))
        else:
            area = self.screen().availableGeometry()
            chrome_width, chrome_height = self._screen_chrome()
            caption = max(self.frameGeometry().height() - self.height(), 32)
            fit_width = int((area.height() - 48 - caption - chrome_height) * _DESKTOP_ASPECT) + chrome_width
            width = max(self.minimumSizeHint().width(), min(960, area.width() - 48, fit_width))
            self.resize(width, self._height_for_desktop(width))
        if center is not None:
            self._keep_center(center)

    def _fit_restored(self):
        if self._fit_on_restore and not self.windowState() & _STATE_KEEPS_SIZE:
            self._fit_page(self.frameGeometry().center() if self.isVisible() else None)

    def _intro_height(self, width):
        layout = self.layout()
        height = layout.totalHeightForWidth(width) if layout.hasHeightForWidth() else -1
        return max(height, layout.totalMinimumSize().height())

    def _fit_intro(self):
        if self._rdp.isHidden() and self.isVisible():
            if self.windowState() & _STATE_KEEPS_SIZE:
                self._fit_on_restore = True
            else:
                self.resize(self.width(), self._intro_height(self.width()))

    def _keep_center(self, center):
        frame = self.frameGeometry()
        frame.moveCenter(center)
        area = self.screen().availableGeometry()
        x = min(max(frame.left(), area.left()), area.right() - frame.width() + 1)
        y = min(max(frame.top(), area.top()), area.bottom() - frame.height() + 1)
        self.move(x, y)

    def nativeEvent(self, event_type, message):
        if bytes(event_type) == b"windows_generic_MSG":
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == win32con.WM_ENTERSIZEMOVE:
                self._sizing_from = win32gui.GetWindowRect(msg.hWnd)
            elif msg.message == win32con.WM_EXITSIZEMOVE:
                self._sizing_from = None
            elif msg.message == win32con.WM_SIZING and not self._rdp.isHidden():
                self._constrain_desktop_resize(msg)
                return True, 1
            elif msg.message == win32con.WM_SHOWWINDOW:
                # 父窗口最小化时 Windows 通过 WM_SHOWWINDOW 隐藏被拥有窗口，Qt 不会派发 hideEvent/showEvent
                if msg.lParam == win32con.SW_PARENTCLOSING and not msg.wParam:
                    self._rdp.park()
                elif (msg.lParam == win32con.SW_PARENTOPENING and msg.wParam
                      and self.isVisible() and not self.isMinimized()):
                    self._rdp.unpark()
        return super().nativeEvent(event_type, message)

    def _constrain_desktop_resize(self, msg):
        """拖动边框时让分身画面保持桌面比例。

        系统给出的矩形里，正在拖动的边取自鼠标位置，其余的边沿用上一次调整的结果。尺寸只按拖动的边计算，
        结果就只取决于鼠标位置；若按与当前尺寸的差值计算，拖角时宽、高两个方向的修正互相拉扯，
        窗口会在两个尺寸之间来回跳。
        """
        rect = wintypes.RECT.from_address(msg.lParam)
        edge = msg.wParam
        horizontal_edge = edge in (win32con.WMSZ_LEFT, win32con.WMSZ_RIGHT)
        vertical_edge = edge in (win32con.WMSZ_TOP, win32con.WMSZ_BOTTOM)
        # WM_SIZING 的矩形含系统边框和标题栏，单位是物理像素；Qt 布局尺寸使用逻辑像素。
        left, top, right, bottom = win32gui.GetWindowRect(msg.hWnd)
        _, _, client_width, client_height = win32gui.GetClientRect(msg.hWnd)
        extra_width = right - left - client_width
        extra_height = bottom - top - client_height
        scale = self.devicePixelRatioF()
        chrome_width, chrome_height = self._screen_chrome()

        width_from_width = (rect.right - rect.left - extra_width) / scale
        width_from_height = (((rect.bottom - rect.top - extra_height) / scale - chrome_height) * _DESKTOP_ASPECT
                             + chrome_width)
        if horizontal_edge:
            width = width_from_width
        elif vertical_edge:
            width = width_from_height
        else:
            # 拖角时取刚好包住鼠标的尺寸：窗口的一条边贴着鼠标，另一条边按比例延伸
            width = max(width_from_width, width_from_height)
        width = max(self.minimumWidth(), round(width))
        frame_width = round(width * scale) + extra_width
        frame_height = round(self._height_for_desktop(width) * scale) + extra_height

        # 拖角时对角不动；拖单边时对边不动，另一方向按开始拖动时的中线居中，来回拖也不会漂移
        start_left, start_top, start_right, start_bottom = self._sizing_from or (left, top, right, bottom)
        if vertical_edge:
            rect.left = (start_left + start_right - frame_width) // 2
            rect.right = rect.left + frame_width
        elif edge in (win32con.WMSZ_LEFT, win32con.WMSZ_TOPLEFT, win32con.WMSZ_BOTTOMLEFT):
            rect.left = rect.right - frame_width
        else:
            rect.right = rect.left + frame_width

        if horizontal_edge:
            rect.top = (start_top + start_bottom - frame_height) // 2
            rect.bottom = rect.top + frame_height
        elif edge in (win32con.WMSZ_TOP, win32con.WMSZ_TOPLEFT, win32con.WMSZ_TOPRIGHT):
            rect.top = rect.bottom - frame_height
        else:
            rect.bottom = rect.top + frame_height

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() == QEvent.Type.WindowStateChange:
            if self._fit_on_restore and not self.windowState() & _STATE_KEEPS_SIZE:
                # 等系统完成还原，再按当前页调整窗口
                QTimer.singleShot(0, self, self._fit_restored)
            self._sync_overlay()

    def showEvent(self, e):
        super().showEvent(e)
        self._show_in_taskbar()
        self._applyFrameTheme()
        if not self._mute_button.isChecked() and not self._restore_audio():
            self._mute_button.setChecked(True)
            self.retranslateUi()
        self._refresh_recovery_session()
        self._rdp.unpark()
        self._sync_overlay()

    def _show_in_taskbar(self):
        """分身窗口归属于主窗口，默认没有任务栏按钮，最小化后只会缩成屏幕左下角的小标题栏。

        在窗口第一次显示前加上 WS_EX_APPWINDOW，让它和普通窗口一样最小化到任务栏。
        """
        try:
            hwnd = int(self.winId())
            style = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
            if not style & win32con.WS_EX_APPWINDOW:
                win32gui.SetWindowLong(hwnd, win32con.GWL_EXSTYLE, style | win32con.WS_EX_APPWINDOW)
        except Exception:
            pass

    def hideEvent(self, e):
        super().hideEvent(e)
        # 包括窗口最小化，以及主窗口最小化时随之隐藏；连接中隐藏也要静音，避免连上后直接出声
        if self._session is not None or self._connect_until:
            self._mute_audio()
        # 只隐藏可见性时控件窗口仍留在原矩形，客户端会继续把分身里的光标换算到主桌面
        self._rdp.park()
        self._sync_overlay()

    def _toggle_mute(self, checked):
        if checked:
            muted = self._mute_audio()
            if not muted and self._audio.muting:
                # 静音中途失败时，也要恢复已经处理过的音频会话。
                muted = not self._restore_audio()
        else:
            muted = not self._restore_audio()
        self._mute_button.setChecked(muted)
        self.retranslateUi()

    def _mute_audio(self) -> bool:
        try:
            self._audio.mute()
            return True
        except Exception as error:
            self._audio_failed(error)
            return False

    def _restore_audio(self) -> bool:
        try:
            self._audio.restore()
            return True
        except Exception as error:
            self._audio_failed(error)
            return False

    def _check_audio(self, now):
        """静音期间处理新出现的音频会话，并在恢复播放时清理上次异常退出的标记。"""
        if now < self._audio_check_at:
            return
        self._audio_check_at = now + 1
        try:
            if self._audio.muting:
                self._audio.mute()
            elif self._audio.stale and self._connected and self.isVisible():
                self._audio.clear_stale()
        except Exception as error:
            self._audio_failed(error)

    def _audio_failed(self, error):
        if str(error) != self._audio_error:
            self._audio_error = str(error)
            record_error("切换分身声音", error)
            self._log.appendLog(f"桌面分身：无法切换分身声音（{error}）\n")

    def _updateBrandIcon(self):
        evernight = is_evernight()
        set_window_icon(self, runtime_icon_path(evernight), application_name(evernight))
        self._assistant_button.setIcon(self.windowIcon())
        self._game_button.setIcon(FIF.GAME)

    def _applyFrameTheme(self):
        if not self.isVisible():
            return
        try:
            _set_frame_theme(int(self.winId()), isDarkTheme())
        except Exception:
            pass

    def retranslateUi(self):
        self.setWindowTitle(tr("桌面分身（实验）"))
        self._titleLabel.setText(tr("桌面分身"))
        self._credentials_button.setText(tr("自动登录"))
        self._experimentalPill.setText(tr("实验性"))
        game_only = self._is_game_only()
        self._modeSegment.items[DESKTOP_TWIN_MODE_DESKTOP].setText(tr("完整桌面"))
        self._modeSegment.items[DESKTOP_TWIN_MODE_GAME_ONLY].setText(tr("单游戏窗口"))
        if self._modeSegment.currentRouteKey() != self._effective_mode():
            self._modeSegment.setCurrentItem(self._effective_mode())
        closing = self._quit_until is not None or self._stop_task_until is not None or self._logoff_until is not None
        self._modeSegment.setEnabled(
            self._session is None and self._connect_until is None
            and self._recovery_session is None and not closing
        )
        if game_only:
            self._descLabel.setText(tr("在独立的 Windows 子会话中仅运行游戏全屏画面，不启动桌面和多余应用，由主界面小助手直接控制。"))
            points = (
                tr("分身不加载资源管理器和任务栏，只保持极轻量外壳并直接显示游戏画面"),
                tr("通过“自动登录”保存 Windows 密码至本地凭证，后续启动无需输入密码"),
                tr("连接后自动启动游戏；同一时间游戏只能在一个会话运行，请先关闭主桌面中的游戏"),
                tr("不再打开第二个小助手，主界面所有任务、定时、设置与抽卡记录均可正常使用"),
                tr("注销分身会先停止分身任务，再关闭其中的游戏和会话"),
            )
        else:
            self._descLabel.setText(tr("在独立的 Windows 桌面中运行游戏和小助手，执行任务时不占用你的鼠标和键盘。"))
            points = (
                tr("分身以当前 Windows 账户登录，首次使用需要允许系统开启本地子会话"),
                tr("通过“自动登录”保存Windows密码至本地凭证，后续启动无需输入密码"),
                tr("游戏同一时间只能在一个桌面运行，连接前请先关闭主桌面中的游戏"),
                tr("运行期间，任务、定时和设置交给分身内的小助手，主界面暂停操作"),
                tr("注销分身会关闭其中的游戏和所有应用"),
            )
        for label, text in zip(self._pointLabels, points):
            label.setText(text)
        self._docs_button.setText(tr("常见问题") if self._error else tr("使用文档"))
        self._docs_button.setUrl(docs_url(self._error_doc_section if self._error else None))
        self._docs_button.setToolTip(tr("在浏览器中打开桌面分身的使用文档"))
        self._error_docs_button.setText(tr("查看排查方法"))
        self._error_docs_button.setUrl(self._docs_button.getUrl())
        self._error_docs_button.setVisible(not self._force_guest_available)
        self._fix_auth_button.setText(tr("调整并重试"))
        self._fix_auth_button.setVisible(self._force_guest_available)
        self._restore_policy_button.setText(tr("恢复原验证设置"))
        self._restore_policy_button.setVisible(self._auth_policy.restore_available)
        self._restore_policy_button.setEnabled(
            self._lease is None and self._session is None and not self._connect_until
            and not self._quit_until and not self._stop_task_until and not self._logoff_until
        )

        opening = not game_only and (self._launcher is not None or self._launch_until is not None)
        starting_game = game_only and self._game_starting_until is not None
        recovery_logoff = self._recovery_session is not None and not self._connect_until
        if self._connect_until:
            connect_text, connect_icon = tr("取消连接"), FIF.CLOSE
        elif self._session or self._recovery_session:
            connect_text, connect_icon = tr("重新连接"), FIF.SYNC
        else:
            connect_text, connect_icon = tr("启动分身"), FIF.PLAY
        self._connect_button.setText(connect_text)
        self._connect_button.setIcon(connect_icon)
        self._connect_button.setVisible(not self._connected)
        self._connect_button.setEnabled(not closing)
        self._connect_button.setToolTip(tr("创建或连接本机的分身桌面") if not self._connect_until else "")
        self._assistant_button.setText(tr("打开小助手"))
        self._assistant_button.setToolTip(tr("在分身中打开小助手，已打开时切换到它"))
        self._assistant_button.dropButton.setToolTip(tr("切换分身窗口（Alt+Tab）或显示桌面（Win+D）"))
        self._switch_window_action.setText(tr("切换窗口"))
        self._show_desktop_action.setText(tr("显示桌面"))
        self._assistant_button.setVisible(self._connected and not game_only)
        self._assistant_button.setEnabled(not closing and not opening)
        self._game_button.setText(tr("启动游戏"))
        self._game_button.setToolTip(tr("在分身中以 1920×1080 全屏启动游戏（已在运行则复用）"))
        self._game_button.dropButton.setToolTip(tr("重启或关闭分身中的游戏"))
        self._restart_game_action.setText(tr("重启游戏"))
        self._stop_game_action.setText(tr("关闭游戏"))
        self._game_button.setVisible(self._connected and game_only)
        self._game_button.setEnabled(not closing and not starting_game)
        muted = self._mute_button.isChecked()
        self._mute_button.setText(tr("声音关闭") if muted else tr("声音开启"))
        self._mute_button.setIcon(FIF.MUTE if muted else FIF.VOLUME)
        self._mute_button.setToolTip(tr("取消静音") if muted else tr("静音"))
        self._mute_button.setVisible(self._connected)
        self._mute_button.setEnabled(not closing)
        self._hide_button.setText(tr("隐藏"))
        self._hide_button.setToolTip(tr("隐藏此窗口并静音分身，分身继续在后台运行。可从托盘菜单或工具箱重新打开"))
        self._hide_button.setVisible(self._connected)
        self._hide_button.setEnabled(not closing)
        self._logoff_button.setText(tr("注销分身"))
        self._logoff_button.setToolTip(
            tr("注销分身会关闭其中的游戏和所有应用")
            if recovery_logoff else (
                tr("停止分身任务并注销分身，其中的游戏会随之关闭")
                if game_only else tr("退出分身中的小助手并注销分身，其中的游戏和应用都会关闭")
            )
        )
        self._logoff_button.setVisible(self._session is not None or recovery_logoff)
        self._logoff_button.setEnabled(not closing)

        screen_visible = not self._rdp.isHidden()
        if self._error and screen_visible:
            level, status = "error", self._error
        elif closing:
            level, status = "busy", tr("正在注销分身…")
        elif opening:
            level, status = "busy", tr("正在启动小助手…")
        elif starting_game:
            level, status = "busy", tr("正在启动游戏…")
        elif self._connect_until:
            level, status = "busy", tr("正在连接分身…")
        elif self._connected:
            level, status = "ok", tr("已连接")
        elif self._session or self._recovery_session:
            level, status = "warn", tr("分身连接已断开")
        else:
            level, status = "idle", tr("未连接")
        if (level == "error") != (self._indicator.level() == "error") or not self._status.fullText():
            light, dark = _STATUS_COLORS["error"] if level == "error" else ("#606060", "#cecece")
            self._status.setTextColor(QColor(light), QColor(dark))
        self._indicator.setLevel(level)
        self._status.setFullText(status)

        show_error = bool(self._error) and not screen_visible
        error_changed = show_error != (not self._errorHolder.isHidden())
        if show_error:
            content = self._error
            if self._force_guest_available:
                content += "\n" + tr("Windows 当前使用“仅来宾”验证，可能导致分身登录失败。"
                                      "调整为“经典”后将按实际账户验证，也会影响本机共享资源的访问方式。")
            self._errorBar.setContent(content)
            self._errorBar.show()
        self._errorHolder.setVisible(show_error)
        if error_changed or show_error:
            # 排查按钮会压缩文字宽度；更换错误或切换语言后也要按换行重新计算高度。
            for widget in (self._errorBar, self._errorHolder, self._intro):
                widget.updateGeometry()
            self._fit_intro()
        self._update_bar_layout()  # 显示哪些按钮、按钮文字都会影响侧栏宽度

    def _dismiss_error(self):
        self._error = ""
        self._force_guest_available = False
        self.retranslateUi()

    def _report(self, error, *, stage="分身操作", rdp_code=None, logged_on=False, is_disconnect=True,
                details="", cause=None):
        self._error = str(error)
        self._error_doc_section = "rdp-516" if rdp_code == 516 else "常见问题"
        self._force_guest_available = False
        pre_login_rdp_failure = rdp_code is not None and not logged_on
        # Windows 可能在控件内部反复提示凭据错误，直到用户取消才回报 RDP 1。
        authentication_cancelled = pre_login_rdp_failure and is_disconnect and rdp_code == 1
        offer_fix = (
            pre_login_rdp_failure and is_disconnect and _is_authentication_error(rdp_code)
        ) or authentication_cancelled
        if pre_login_rdp_failure:
            try:
                guest_only = self._auth_policy.guest_only()
                self._force_guest_available = offer_fix and guest_only
                details = f"ForceGuest={int(guest_only)} | {details}" if details else f"ForceGuest={int(guest_only)}"
            except Exception as exc:
                # 策略读取失败只影响辅助修复，保留原来的连接错误和手动重试入口。
                details = f"ForceGuest=未知 | {details}" if details else "ForceGuest=未知"
                log.warning(f"桌面分身：无法检查 ForceGuest 策略：{exc}")
        record_error(stage, cause if cause is not None else error, details=details)
        self._log.appendLog(f"桌面分身：{error}\n")
        self.retranslateUi()

    def _fix_auth_policy(self):
        if (not self._force_guest_available or self._connect_until or self._connected
                or self._stop_task_until or self._logoff_until):
            return
        # 提示条已经说明系统范围的影响；点击“调整并重试”即为本次修改的确认。
        self._force_guest_available = False
        self.retranslateUi()
        try:
            changed = self._auth_policy.use_classic()
        except PermissionError as exc:
            self._report(tr("无法调整账户验证设置，请以管理员身份运行小助手；若电脑受组织管理，请联系管理员。"),
                         stage="调整账户验证设置被拒绝", cause=exc)
            return
        except Exception as exc:
            self._report(tr("无法调整账户验证设置：{error}").format(error=exc), stage="调整账户验证设置", cause=exc)
            return
        if changed:
            log.info("桌面分身：经用户确认，将 ForceGuest 从 1 调整为 0，已保存恢复记录")
        self._toggle_connection()

    def _restore_auth_policy(self):
        if self._lease is not None or self._session is not None or self._connect_until or self._stop_task_until or self._logoff_until:
            return
        if self._ask(
            tr("恢复原验证设置？"),
            tr("将恢复为“仅来宾”验证方式，桌面分身可能再次无法连接。"),
            tr("恢复"),
        ) != "accept":
            return
        try:
            self._auth_policy.restore()
        except PermissionError as exc:
            self._report(tr("请以管理员身份运行小助手"), stage="恢复账户验证设置被拒绝", cause=exc)
            return
        except Exception as exc:
            self._report(tr("无法恢复账户验证设置：{error}").format(error=exc), stage="恢复账户验证设置", cause=exc)
            return
        log.info("桌面分身：经用户确认，恢复 ForceGuest 原设置")
        self._dismiss_error()

    def _ask(self, title, content, accept_text, alternative_text=None):
        """独立的确认窗口：遮罩式 MessageBox 会被 RDP 原生画面挡住。

        返回 "accept"、"alternative" 或 None（取消）。
        """
        box = Dialog(title, content, self)
        box.setTitleBarVisible(False)
        box.setContentCopyable(True)
        box.contentLabel.setText(TextWrap.wrap(content, 56, False)[0])
        box.yesButton.setText(accept_text)
        box.cancelButton.setText(tr("取消"))
        if alternative_text:
            alternative = QPushButton(alternative_text, box.buttonGroup)
            alternative.setObjectName("cancelButton")  # 沿用对话框次要按钮的样式
            alternative.setAttribute(Qt.WidgetAttribute.WA_LayoutUsesWidgetRect)
            alternative.clicked.connect(lambda: box.done(_ALTERNATIVE))
            box.buttonLayout.insertWidget(1, alternative, 1, Qt.AlignmentFlag.AlignVCenter)
        box.setMinimumSize(0, 0)
        box.setMaximumSize(16777215, 16777215)
        box.adjustSize()
        box.setFixedSize(box.size())
        try:
            result = box.exec()
        finally:
            box.deleteLater()
        if result == QDialog.DialogCode.Accepted:
            return "accept"
        return "alternative" if result == _ALTERNATIVE else None

    def _refresh_recovery_session(self):
        if self._lease is not None or self._session is not None or self._connect_until or self._logoff_until:
            return
        candidate = None
        try:
            if not connection_reserved():
                candidate = disconnected_child_session()
                if candidate and connection_reserved(candidate.session_id):
                    candidate = None
        except Exception:
            # 展示时尽力查询，启动按钮仍会执行常规检查并显示具体错误。
            candidate = None
        if candidate != self._recovery_session:
            self._recovery_session = candidate
            if candidate is None:
                self._recovery_mode = None
            else:
                try:
                    self._recovery_mode = (
                        DESKTOP_TWIN_MODE_GAME_ONLY
                        if shell_host_ready(candidate.session_id)
                        else DESKTOP_TWIN_MODE_DESKTOP
                    )
                except Exception:
                    self._recovery_mode = DESKTOP_TWIN_MODE_DESKTOP
            self.retranslateUi()

    def _toggle_connection(self):
        if self._quit_until or self._stop_task_until or self._logoff_until:
            return
        self._error = ""
        self._force_guest_available = False
        if self._connect_until:
            if self._rdp.logged_on and self._rdp.error is None:
                self._poll_connection(time.monotonic())
            else:
                self._cancel_connection()
            return
        if self._session is None and self._recovery_session is None:
            self._refresh_recovery_session()
            if self._recovery_session is not None:
                # 窗口打开后才断开的分身，先把可用操作显示出来。
                return
        stage = "检查分身启动条件"
        try:
            mode = self._effective_mode()
            game_only = mode == DESKTOP_TWIN_MODE_GAME_ONLY
            if self._session is None:
                if self._check_ready:
                    self._check_ready()
                check_parent_session()
                if self._recovery_session is not None:
                    self._lease = reserve_disconnected_child(self._recovery_session)
                else:
                    check_child_available()
                    self._lease = reserve_connection()
                self._active_mode = mode
                if game_only:
                    self.gameOnlyHostingChanged.emit(True)
                else:
                    self.hostingChanged.emit(True)
            elif owned_session_info(self._session) is None:
                raise RuntimeError(tr("会话身份已变化，请在 Windows 中检查分身"))
            stage = "初始化 RDP 控件"
            start_program = None
            if game_only:
                work_dir, start_program = shell_start_command()
                self._rdp.prepare(start_program=start_program, work_dir=work_dir)
            else:
                self._rdp.prepare()
            stage = "检查或开启本地子会话"
            if not child_sessions_enabled():
                if not is_user_admin():
                    raise RuntimeError(tr("请以管理员身份运行小助手"))
                if self._ask(
                    tr("开启本地子会话"),
                    tr("桌面分身依赖 Windows 的本地子会话功能。开启后这项系统设置会一直保留，关闭分身也不会自动还原。"),
                    tr("开启"),
                ) != "accept":
                    self._cancel_connection()
                    return
                enable_child_sessions()
            stage = "连接本地子会话"
            if self._session is None and self._recovery_session is None:
                check_child_available()
                self._login_started_at = session_info(process_session_id()).current_time
            self._set_screen_visible(True)
            self._connect_until = time.monotonic() + 90
            if game_only and self._session is None and self._recovery_session is None:
                self._activate_shell_override(start_program)
            self._rdp.connect_child()
        except Exception as error:
            self._cancel_connection()
            self._report(error, stage=stage)
        self.retranslateUi()

    def _activate_shell_override(self, command):
        try:
            self._shell_override.activate(command)
        except OSError as exc:
            log.warning(f"桌面分身：无法临时设置自定义外壳（{exc}），将继续使用默认连接")

    def _restore_shell_override(self):
        self._shell_override_deadline = None
        try:
            self._shell_override.restore()
        except OSError as exc:
            log.warning(f"桌面分身：恢复自定义外壳设置失败（{exc}）")

    def _cancel_connection(self):
        was_connected = self._connected
        game_only = self._is_game_only()
        self._connect_until = None
        self._connected = False
        self._game_starting_until = None
        self._force_guest_available = False
        self._explorer_check_until = None
        self._explorer_warned = False
        self._shell_confirmed = False
        self._stray_cleanup_deadlines = []
        self._restore_shell_override()
        if was_connected and game_only:
            self.sessionChanged.emit(None)
        try:
            self._rdp.dispose()
        except Exception as error:
            self._report(error, stage="释放 RDP 控件")
        if self._session is None:
            self._finish_launch(cancel=True)
            self._replace_assistant = False
            self._display_restore_timer.stop()
            if self._child_lease is not None:
                self._child_lease.Close()
                self._child_lease = None
            if self._lease is not None:
                self._lease.Close()
                self._lease = None
                if self._active_mode == DESKTOP_TWIN_MODE_GAME_ONLY:
                    self.gameOnlyHostingChanged.emit(False)
                else:
                    self.hostingChanged.emit(False)
            self._active_mode = None
            # 手动静音只属于本次分身会话。
            self._mute_button.setChecked(False)
            self._restore_audio()
        self._set_screen_visible(False)
        self.retranslateUi()
        self._refresh_recovery_session()

    def _poll_connection(self, now, *, auto_launch=True):
        rdp_code = self._rdp.error
        details = ""
        if rdp_code is not None:
            stage = "重新连接分身" if self._session or self._recovery_session else "首次连接分身"
            details = self._rdp.error_details()
            error = tr("分身连接失败（RDP {code}）").format(code=rdp_code)
        elif self._rdp.logged_on:
            stage = "登录后核对分身会话"
            first_connection = self._session is None
            fresh_session = self._session is None and self._recovery_session is None
            try:
                identity = self._session or self._recovery_session
                if identity is None:
                    identity = claim_child_session(self._login_started_at)
                else:
                    info = owned_session_info(identity)
                    if info is None:
                        raise RuntimeError(tr("会话身份已变化，请在 Windows 中检查分身"))
                    if not info.active:
                        if now < self._connect_until:
                            return
                        stage = "等待分身会话激活超时"
                        raise RuntimeError(tr("连接分身超时"))
                if first_connection:
                    self._child_lease = reserve_connection(identity.session_id)
                    self._session = identity
                    if not self._is_game_only():
                        self._replace_assistant = self._recovery_session is not None
                    self._recovery_session = None
            except Exception as exc:
                error = exc
            else:
                self._connect_until = None
                self._connected = True
                if self._is_game_only():
                    try:
                        self._shell_confirmed = bool(confirm_shell_host(identity.session_id))
                    except Exception:
                        self._shell_confirmed = False
                    self.sessionChanged.emit(identity)
                    if self._shell_override.active:
                        self._shell_override_deadline = now + 8.0
                    self._explorer_check_until = now + 5.0
                    self._explorer_warned = False
                    self._stray_cleanup_deadlines = (
                        [now + offset for offset in _STRAY_CLEANUP_OFFSETS] if fresh_session else []
                    )
                    if auto_launch:
                        self._start_game(silent_if_running=True)
                else:
                    if first_connection:
                        self._log.startDesktopTwinLog(identity)
                    if auto_launch and (first_connection or self._replace_assistant):
                        self._open_assistant()
                self.retranslateUi()
                return
        elif now >= self._connect_until:
            stage = "等待分身登录超时"
            error = tr("连接分身超时")
        else:
            return
        # Windows 可能在控件内部反复提示凭据错误，直到用户取消才回报 RDP 1。
        # 只在尚未完成登录时检查策略修复并记录 ForceGuest；工具栏取消连接仍走原来的取消路径。
        logged_on = self._rdp.logged_on
        is_disconnect = rdp_code is not None and getattr(self._rdp, "disconnect_reason", rdp_code) == rdp_code
        self._cancel_connection()
        self._report(error, stage=stage, rdp_code=rdp_code, logged_on=logged_on, is_disconnect=is_disconnect,
                     details=details)

    def _resolve_game_target(self, *, validate: bool = True) -> tuple[str, str | None]:
        account_model = getattr(self.parent(), "accountModel", None)
        if validate and account_model is not None:
            binding_blocked = getattr(account_model, "binding_blocked", None)
            if callable(binding_blocked) and binding_blocked():
                refresh = getattr(account_model, "refresh", None)
                if not callable(refresh) or not refresh(require_sync=True):
                    raise DesktopTwinError(tr("读取最新账号配置失败，已暂停账号相关编辑和任务启动，请稍后重试"))
        account = desktop_twin_selected_account(account_model, twin_active=True)
        if account is not None:
            path = account.game_path or cfg.get_value("game_path") or ""
            if validate and getattr(account, "server", None):
                from utils.registry import gameaccount
                if gameaccount.server_for_path(path) != account.server:
                    raise DesktopTwinError(tr("请为这个账号设置同一服务器的游戏路径"))
            return path, account.uid
        return (cfg.get_value("game_path") or ""), None

    def _start_game(self, checked=False, *, silent_if_running=False):
        if not self._connected or self._stop_task_until or self._logoff_until or self._session is None:
            return
        self._error = ""
        try:
            raw_path, uid = self._resolve_game_target()
            launched = launch_game_in_session(self._session, cfg, game_path=raw_path, uid=uid, logger=log)
            self._game_executable = raw_path
            self._game_process_name = os.path.basename(raw_path)
            if launched:
                self._game_starting_until = time.monotonic() + 30
                self._display_restore_timer.start()
            elif not silent_if_running:
                self._log.appendLog("桌面分身：游戏已在运行，直接复用\n")
        except Exception as error:
            self._report(error, stage="在分身中启动游戏")
        self.retranslateUi()

    def _stop_game(self):
        if not self._connected or self._stop_task_until or self._logoff_until or self._session is None:
            return
        try:
            raw_path, _ = self._resolve_game_target(validate=False)
            proc_name = (
                self._game_process_name
                or os.path.basename(raw_path)
                or cfg.get_value("game_process_name")
                or "StarRail.exe"
            )
            terminate_game_in_session(proc_name, self._session.session_id, executable=self._game_executable or None)
            if game_running_in_session(proc_name, self._session.session_id):
                terminate_game_in_session(proc_name, self._session.session_id, executable=None)
            if game_running_in_session(proc_name, self._session.session_id):
                raise RuntimeError(tr("未能关闭分身中的游戏，请手动关闭后重试"))
            self._display_restore_timer.stop()
            self._recover_after_logoff()
            self._game_executable = ""
            self._game_starting_until = None
            self._error = ""
        except Exception as error:
            self._report(error, stage="关闭分身中的游戏")
        self.retranslateUi()

    def _restart_game(self):
        if not self._connected or self._stop_task_until or self._logoff_until or self._session is None:
            return
        self._stop_game()
        if not self._error:
            self._start_game()

    def _restore_display_after_launch(self):
        from utils.temporary_graphics import restore_temporary_display

        restore_temporary_display(final=False)

    def _contact_assistant(self, payload=None):
        if owned_session_info(self._session) is None:
            return False
        return notify_existing_instance(launcher_server_key(self._session.session_id), payload, timeout=40)

    def _open_assistant(self):
        if (not self._connected or self._is_game_only() or self._launcher or self._launch_until
                or self._quit_until or self._logoff_until):
            return
        self._error = ""
        try:
            if self._child_lease is None:
                self._child_lease = reserve_connection(self._session.session_id)
            if self._replace_assistant and self._contact_assistant(b'{"action":"quit-desktop-twin"}'):
                # 强制结束宿主后，旧小助手可能还在退出。新实例必须绑定当前宿主。
                self._launch_until = time.monotonic() + 12
            elif self._replace_assistant or not self._contact_assistant(b'{"action":"activate"}'):
                self._replace_assistant = False
                self._launcher = ScheduledLauncher()
                self._launcher.start(self._session)
                self._launch_until = time.monotonic() + 45
        except Exception as error:
            self._finish_launch()
            self._report(error, stage="启动分身中的小助手")
        self.retranslateUi()

    def _send_shortcut(self, action, *, stage, failure_message):
        if not self._connected or self._quit_until or self._logoff_until:
            return
        had_error = bool(self._error)
        try:
            action()
        except Exception as error:
            self._report(failure_message, stage=stage, cause=error)
            return
        if had_error:
            self._error = ""
            self.retranslateUi()

    def _switch_window(self):
        self._send_shortcut(
            self._rdp.send_window_switch,
            stage="切换分身窗口",
            failure_message=tr("无法向分身发送窗口切换快捷键"),
        )

    def _show_desktop(self):
        self._send_shortcut(
            self._rdp.send_show_desktop,
            stage="显示分身桌面",
            failure_message=tr("无法向分身发送显示桌面快捷键"),
        )

    def _poll_assistant_launch(self, now):
        ready = self._contact_assistant()
        if self._launcher is not None and ready:
            self._finish_launch()
            self.retranslateUi()
        elif self._launcher is None and not ready:
            self._launch_until = None
            self._open_assistant()
        elif now >= self._launch_until:
            self._finish_launch(cancel=True)
            self._report(tr("等待分身中的小助手启动超时"), stage="等待分身中的小助手启动超时")

    def _finish_launch(self, *, cancel=False):
        launcher = getattr(self, "_launcher", None)
        self._launcher = None
        self._launch_until = None
        if launcher is None:
            return
        try:
            if cancel:
                launcher.cancel_launch()
        except Exception as error:
            self._report(error, stage="取消分身启动任务")
        finally:
            try:
                launcher.remove_registration()
            except Exception as error:
                self._report(error, stage="清理分身启动任务")

    def _poll(self):
        now = time.monotonic()
        self._check_audio(now)
        try:
            if self._logoff_until:
                self._poll_logoff(now)
                return
            if self._connect_until:
                self._poll_connection(now)
            elif self._connected and self._rdp.error is not None:
                if not self._quit_until and not self._stop_task_until:
                    record_error("运行中分身连接断开", details=self._rdp.error_details())
                self._cancel_connection()
            if self._is_game_only():
                if self._connected and self._session is not None:
                    if not self._shell_confirmed:
                        try:
                            if shell_host_ready(self._session.session_id):
                                self._shell_confirmed = bool(confirm_shell_host(self._session.session_id))
                        except Exception:
                            pass
                    if self._shell_override.active:
                        try:
                            ready = shell_host_ready(self._session.session_id)
                            explorer_up = explorer_running_in_session(self._session.session_id)
                        except Exception:
                            ready = False
                            explorer_up = False
                        if self._shell_confirmed or ready or explorer_up or (
                            self._shell_override_deadline is not None and now >= self._shell_override_deadline
                        ):
                            if not self._shell_confirmed:
                                try:
                                    self._shell_confirmed = bool(confirm_shell_host(self._session.session_id))
                                except Exception:
                                    pass
                            self._restore_shell_override()
                    if self._explorer_check_until is not None:
                        try:
                            explorer_up = explorer_running_in_session(self._session.session_id)
                        except Exception:
                            explorer_up = False
                        if not self._explorer_warned and explorer_up:
                            self._explorer_warned = True
                            self._explorer_check_until = None
                            record_error("分身外壳检查", details="explorer.exe 仍在子会话中运行，自定义外壳可能未生效")
                            log.warning("桌面分身：检测到子会话中仍在运行 explorer.exe，自定义外壳可能未生效")
                        elif now >= self._explorer_check_until:
                            self._explorer_check_until = None
                    if (self._stray_cleanup_deadlines and not self._stop_task_until
                            and not self._logoff_until and now >= self._stray_cleanup_deadlines[0]):
                        self._stray_cleanup_deadlines.pop(0)
                        try:
                            cleanup_stray_apps_in_session(
                                self._session,
                                allowed_roots=self._stray_cleanup_allowed_roots(),
                                allowed_names=self._stray_cleanup_allowed_names(),
                                logger=log,
                            )
                        except Exception as exc:
                            log.debug(f"桌面分身：清理子会话无关进程时出错：{exc}")
                if self._game_starting_until and not self._stop_task_until:
                    if (self._session and self._game_process_name
                            and game_running_in_session(self._game_process_name, self._session.session_id,
                                                        executable=self._game_executable or None)):
                        self._game_starting_until = None
                        self.retranslateUi()
                    elif now >= self._game_starting_until:
                        self._game_starting_until = None
                        self.retranslateUi()
                if self._stop_task_until:
                    is_running = getattr(self._log, "isDesktopTwinTaskRunning", None)
                    if now >= self._stop_task_until or not (callable(is_running) and is_running()):
                        self._start_logoff()
                elif self._session and not self._connected and not self._connect_until and not session_exists(self._session):
                    self._display_restore_timer.stop()
                    self._session = None
                    self._cancel_connection()
                    self._recover_after_logoff()
                elif self._session is None and self.isVisible() and now >= self._recovery_check_at:
                    self._recovery_check_at = now + 1.0
                    self._refresh_recovery_session()
            else:
                if self._launch_until and not self._quit_until:
                    self._poll_assistant_launch(now)
                if self._quit_until:
                    if now >= self._quit_until or not self._contact_assistant():
                        self._start_logoff()
                elif self._session and not self._connected and not self._connect_until and not session_exists(self._session):
                    self._finish_launch(cancel=True)
                    self._replace_assistant = False
                    self._session = None
                    self._cancel_connection()
                    self._recover_after_logoff()
                elif self._session is None and self.isVisible() and now >= self._recovery_check_at:
                    self._recovery_check_at = now + 1.0
                    self._refresh_recovery_session()
        except Exception as error:
            if str(error) != self._error:
                self._report(error, stage="检查分身运行状态")

    def _request_logoff(self):
        if self._session is not None:
            self.close()
        elif self._recovery_session is not None and not self._connect_until and not self._logoff_until:
            try:
                self._logoff_lease = reserve_disconnected_child(self._recovery_session)
            except Exception as error:
                self._refresh_recovery_session()
                self._report(error, stage="接管待注销的分身")
                return
            self._start_logoff()

    def _release_logoff_lease(self):
        if self._logoff_lease is not None:
            self._logoff_lease.Close()
            self._logoff_lease = None
            self._refresh_recovery_session()

    def _stray_cleanup_allowed_roots(self) -> list[str]:
        roots = [
            str(paths.executable_dir()),
            str(paths.resource_dir()),
            str(Path(sys.executable).resolve().parent),
            str(Path(sys.base_prefix).resolve()),
        ]
        for candidate in self._configured_game_and_launcher_paths():
            parent = str(Path(candidate).parent)
            if parent:
                roots.append(parent)
        return roots

    def _stray_cleanup_allowed_names(self) -> set[str]:
        return {Path(candidate).name.casefold() for candidate in self._configured_game_and_launcher_paths() if Path(candidate).name}

    def _configured_game_and_launcher_paths(self) -> list[str]:
        found = []
        for raw in (cfg.get_value("game_path"), cfg.get_value("launcher_path"), getattr(self, "_game_executable", "")):
            if raw:
                found.append(str(raw))
        model = getattr(self.parent(), "accountModel", None)
        accounts_fn = getattr(model, "accounts", None) if model is not None else None
        if callable(accounts_fn):
            try:
                for account in accounts_fn() or ():
                    gp = getattr(account, "game_path", None)
                    if gp:
                        found.append(str(gp))
            except Exception:
                pass
        return found

    def _start_logoff(self):
        self._quit_until = None
        self._stop_task_until = None
        self._stray_cleanup_deadlines = []
        self._display_restore_timer.stop()
        self._finish_launch(cancel=True)
        self._restore_shell_override()
        self._error = ""
        try:
            identity = self._session or self._recovery_session
            if not logoff_owned_session(identity) and session_exists(identity):
                raise RuntimeError(tr("会话身份已变化，请在 Windows 中检查分身"))
            if self._is_game_only() and identity is not None:
                try:
                    signal_shell_exit(identity.session_id)
                except Exception:
                    pass
            self._logoff_until = time.monotonic() + 20
        except Exception as error:
            self._release_logoff_lease()
            self._report(error, stage="注销分身")
        self.retranslateUi()

    def _poll_logoff(self, now):
        try:
            gone = not session_exists(self._session or self._recovery_session)
        except Exception:
            if now < self._logoff_until:
                raise
            gone = False
        if not gone and now < self._logoff_until:
            return
        self._logoff_until = None
        self._release_logoff_lease()
        if not gone:
            self._report(tr("等待分身注销超时"), stage="等待分身注销超时")
            return
        self._error = ""
        self._recover_after_logoff()
        if self._session is not None:
            self._session = None
            self.close()
        else:
            self.retranslateUi()

    @staticmethod
    def _recover_after_logoff():
        from utils.temporary_graphics import recover_temporary_graphics, restore_temporary_display

        restore_temporary_display(final=True)
        recover_temporary_graphics(log)

    def reject(self):
        self.close()

    def closeEvent(self, event):
        if self._quit_until or self._stop_task_until or self._logoff_until:
            event.ignore()
            return
        if self._connect_until and self._rdp.logged_on and self._rdp.error is None:
            self._poll_connection(time.monotonic(), auto_launch=False)
        if self._session is None:
            self._timer.stop()
            self._display_restore_timer.stop()
            self._cancel_connection()
            set_viewport = getattr(self._log, "setDesktopTwinViewport", None)
            if callable(set_viewport):
                set_viewport(None)
            event.accept()
            return
        event.ignore()
        if self._is_game_only():
            choice = self._ask(
                tr("注销桌面分身？"),
                tr("正在运行的分身任务会先停止，随后注销分身并关闭其中的游戏。"
                   "只是不想看到这个窗口的话，可以选择“隐藏窗口”，分身会在后台继续运行。"),
                tr("注销分身"),
                tr("隐藏窗口"),
            )
            if choice == "alternative":
                self.hide()
                return
            if choice != "accept":
                return
            self._error = ""
            is_running = getattr(self._log, "isDesktopTwinTaskRunning", None)
            stop_task = getattr(self._log, "stopDesktopTwinTask", None)
            if callable(is_running) and is_running() and callable(stop_task):
                stop_task()
                self._stop_task_until = time.monotonic() + 12
                self.retranslateUi()
            else:
                self._start_logoff()
            return
        choice = self._ask(
            tr("注销桌面分身？"),
            tr("分身中的小助手会先停止任务并退出，随后注销分身，其中打开的游戏和应用都会关闭。"
               "只是不想看到这个窗口的话，可以选择“隐藏窗口”，分身会在后台继续运行。"),
            tr("注销分身"),
            tr("隐藏窗口"),
        )
        if choice == "alternative":
            self.hide()
            return
        if choice != "accept":
            return
        self._error = ""
        # 先让分身 GUI 按正常退出路径停止任务，随后由 Windows 注销会话。
        try:
            notified = self._contact_assistant(b'{"action":"quit-desktop-twin"}')
        except Exception as error:
            self._report(error, stage="通知分身中的小助手退出")
            return
        if notified:
            self._quit_until = time.monotonic() + 12
            self.retranslateUi()
        else:
            self._start_logoff()
