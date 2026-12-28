from utils.game_options import game_option_enabled
from utils.desktop_twin import in_desktop_twin
from PySide6.QtCore import (QAbstractAnimation, QEasingCurve, QEvent, QFileSystemWatcher, QObject, QPoint, QRectF, QSignalBlocker,
                            QSize, QThread, QTimer, Qt, Signal, QVariantAnimation)
from PySide6.QtGui import QAction, QColor, QIcon, QKeySequence, QPainter, QRadialGradient, QShortcut
from PySide6.QtWidgets import (QAbstractScrollArea, QApplication, QGraphicsEffect, QHBoxLayout, QLabel, QStackedWidget,
                               QSystemTrayIcon, QVBoxLayout, QWidget)

from .components.evey_decoration import EveyControlDecoration, EveyTitleDecoration
from .components.window_frame import publish_brand_with_theme
from .components.window_sidebar import COMPACT_WIDTH, EXPANDED_WIDTH, WindowSidebar
from .common.accent import default_accent_color, set_accent_color
from .common.holiday import HOLIDAY_CHRISTMAS, holiday_clock, normalize_holiday_preference

from qfluentwidgets import NavigationItemPosition, FluentWindow, SplashScreen, Theme, isDarkTheme, setThemeColor, themeColor, qconfig
from qfluentwidgets import FluentIcon as FIF
from qfluentwidgets import InfoBarIcon, InfoBarPosition, PrimaryPushButton, SystemTrayMenu, ToolTipFilter, ToolTipPosition
from app.common.notice import NoticeEvent, NoticeLevel
from app.components.notice_bar import InfoBar, show_notice
from app.tools.game_starter import GameStartStatus, GameLaunchThread

from .overview_interface import OverviewInterface
from .overview_model import OverviewModel
from .help_interface import HelpInterface
from .warp_interface import WarpInterface
from .tools_interface import ToolsInterface
from .workflow_interface import WorkflowInterface
from .setting_interface import SettingInterface
from .task_interface import TaskInterface
from .special_interface import SpecialInterface
from .accounts_interface import AccountsInterface
from .pages.nav_search import NavigationSearchBox
from .content.run_controller import RunController
from .content.setup_model import SetupModel
from .run_interface import RunInterface
from .common.signal_bus import signalBus
from .common.evernight import EvernightEasterEgg
from .common.evernight_artwork import evernight_artwork
from .common.theme_assets import application_name, sponsor_image_path
from .common.window_icon import in_app_icon_path, runtime_icon_path, set_application_icon
from .components.evey_animation import EveyAnimation

from .card.messagebox_custom import MessageBoxSupport
from .tools.check_update import checkUpdate
from .tools.network_check import NetworkCheckThread
from .tools.check_theme_change import checkThemeChange, applyTheme, resolve_theme
from .tools.announcement import checkAnnouncement
from .tools.disclaimer import disclaimer

from module.config import cfg
from app.tools.adb_service import display_connection
from module.automation import auto
from module.logger import log
from module.game import get_game_controller
from module.localization import tr
from module.screen import screen
from tasks.tool import stop_plot
import base64
import os
import sys

if sys.platform == 'win32':
    from ctypes.wintypes import MSG
    import win32con

    from .components.windows_resize import handle_resize_message


def fit_menu_width(menu):
    """按当前菜单项文字重新计算 Fluent 菜单宽度。

    qfluentwidgets 调整列表尺寸时用 setFixedSize 锁住了最小宽度，之后只会变宽：
    菜单项文字改短（例如“桌面分身（运行中）”恢复为“桌面分身”）后要先放开再重算。
    """
    view = getattr(menu, 'view', None)
    if view is None:
        return
    view.setMinimumWidth(0)
    view.adjustSize()
    menu.adjustSize()


def _lazy_interface(name):
    """把页面属性改成「取用时才构建」。

    启动时先只建总览，其余页面等第一次显示或第一次被访问时再构造；构建前的
    赋值（例如语言切换时替换设置页）直接写进页面表，不会触发多余构建。
    """

    def fget(self):
        page = self.ensurePage(name)
        if page is None:
            raise AttributeError(name)
        return page

    def fset(self, widget):
        self._pages[name] = widget

    return property(fget, fset)


class ConfigWatcher(QObject):
    """配置文件监视器"""
    config_changed = Signal()

    def __init__(self, config_path, parent=None):
        super().__init__(parent)
        self.config_path = config_path
        self.watcher = QFileSystemWatcher()
        self.debounce_timer = None

        # 监视配置
        if os.path.exists(self.config_path):
            self.watcher.addPath(self.config_path)
            self.watcher.fileChanged.connect(self.request_check)

    def request_check(self, path):
        """检测到文件变化，延迟处理避免频繁触发"""

        log.debug(f"[config-watch] 文件变化事件: {path}")

        # 配置保存采用临时文件原子替换，替换后旧的监视句柄可能失效，需要重新挂载
        try:
            if os.path.exists(self.config_path) and self.config_path not in self.watcher.files():
                self.watcher.addPath(self.config_path)
                log.debug("[config-watch] 监视句柄失效，已重新挂载")
        except Exception:
            pass

        # 清除之前的定时器
        if self.debounce_timer:
            self.debounce_timer.stop()
            self.debounce_timer.deleteLater()

        # 创建新的定时器，延迟1秒处理（避免文件写入过程中多次触发）
        self.debounce_timer = QTimer()
        self.debounce_timer.setSingleShot(True)
        self.debounce_timer.timeout.connect(self._emit_change)
        self.debounce_timer.start(1000)

    def _emit_change(self):
        """检查文件是否真的改变，然后发送信号"""
        exists = os.path.exists(self.config_path)
        if exists and cfg.is_config_changed():
            log.info("[config-watch] 检测到配置文件被外部修改，准备重载界面")
            self.config_changed.emit()
        else:
            log.debug(f"[config-watch] 无需重载: exists={exists}")


class ClickableLabel(QLabel):
    clicked = Signal()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
            event.accept()
            return

        super().mousePressEvent(event)


class LogoShakeEffect(QGraphicsEffect):
    """Rotate only the artwork, keeping the logo's layout and hit area fixed."""
    def __init__(self, parent):
        super().__init__(parent)
        self.angle = 0.0
        self.timeline = QVariantAnimation(self)
        self.timeline.setDuration(440)
        self.timeline.setKeyValues([(0.0, 0.0), (0.16, -14.0), (0.34, 12.0),
                                    (0.54, -8.0), (0.74, 5.0), (1.0, 0.0)])
        self.timeline.valueChanged.connect(self._advance)

    def shake(self):
        self.timeline.stop()
        self.timeline.start()

    def _advance(self, angle):
        self.angle = angle
        self.update()

    def boundingRectFor(self, rect):
        return rect.adjusted(-4, -4, 4, 4)

    def draw(self, painter):
        offset = QPoint()
        pixmap = self.sourcePixmap(Qt.CoordinateSystem.LogicalCoordinates, offset,
                                   QGraphicsEffect.PixmapPadMode.NoPad)
        center = self.sourceBoundingRect().center()
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.translate(center)
        painter.rotate(self.angle)
        painter.translate(-center)
        painter.drawPixmap(offset, pixmap)
        painter.restore()


class EasterEggClickFilter(QObject):
    clicked = Signal()

    def __init__(self, logo):
        super().__init__(logo)
        self.logo = logo
        self.shake_effect = LogoShakeEffect(logo)
        logo.setGraphicsEffect(self.shake_effect)
        self.hit_target = QWidget(logo.parentWidget())
        self.hit_target.setObjectName('logoClickTarget')
        self.hit_target.setFixedSize(48, 48)
        self.hit_target.setCursor(Qt.CursorShape.PointingHandCursor)
        self.hit_target.installEventFilter(self)
        logo.installEventFilter(self)
        self._position_target()

    def _position_target(self):
        self.hit_target.move(max(0, self.logo.x() - (self.hit_target.width() - self.logo.width()) // 2),
                             max(0, self.logo.y() - (self.hit_target.height() - self.logo.height()) // 2))
        self.hit_target.raise_()

    def eventFilter(self, obj, event):
        if obj is self.logo and event.type() in (QEvent.Type.Move, QEvent.Type.Resize):
            self._position_target()
        if (event.type() in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick,
                             QEvent.Type.MouseButtonRelease)
                and event.button() == Qt.MouseButton.LeftButton):
            # 只记录完整点击；吞掉双击，避免快速连点 LOGO 使窗口最大化。
            if (event.type() == QEvent.Type.MouseButtonRelease
                    and obj.rect().contains(event.position().toPoint())):
                self.shake_effect.shake()
                self.clicked.emit()
            return True
        if event.type() == QEvent.Type.MouseMove and event.buttons() & Qt.MouseButton.LeftButton:
            return True
        return super().eventFilter(obj, event)


# 所有设置卡和任务卡都能完整显示的最小窗口尺寸。
MIN_WINDOW_WIDTH = 1320
MIN_WINDOW_HEIGHT = 640
DEFAULT_WINDOW_HEIGHT = 758


class NavIconDecoration(EveyControlDecoration):
    """侧栏展开后按钮变宽，装饰只贴着图标那一格。"""

    holiday_slot = 'gear'
    christmas_motif = 'pom'
    # 给左下的圆角留边，画布内的锚点与齿轮中心重合。
    _size = 42
    _gear_x, _gear_y = 24.5, 17

    def _load_motif(self, mode, holiday=HOLIDAY_CHRISTMAS, motif=None):
        image = super()._load_motif(mode, holiday, motif)
        if image.isNull():
            return image
        # 仅在帕姆图层淡化齿轮交叠处。按素材的实际分辨率处理，保留耳尖和帽徽的细节。
        mask = QRadialGradient(self._gear_x, self._gear_y, 10)
        faint = QColor.fromRgbF(0, 0, 0, .91 * .36)
        mask.setColorAt(0, faint)
        mask.setColorAt(.55, faint)
        mask.setColorAt(1, QColor.fromRgbF(0, 0, 0, .91))
        with QPainter(image) as painter:
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
            painter.scale(image.width() / self._size, image.height() / self._size)
            painter.fillRect(0, 0, self._size, self._size, mask)
        return image

    def _position(self):
        rect = self._control.geometry()
        if self._show_christmas_motif():
            # Fluent 在 (11.5, 10) 绘制 16×16 齿轮。帕姆的画布以齿轮中心为锚点。
            target = QRectF(rect.left() + 19.5 - self._gear_x, rect.top() + rect.height() / 2 - self._gear_y,
                            self._size, self._size)
            bounds = target.toAlignedRect()
            self._motif_rect = target.translated(-bounds.x(), -bounds.y())
            self.setGeometry(bounds)
            return
        rect.setWidth(min(rect.width(), 40))
        self.setGeometry(rect.adjusted(*self._outsets))


class MainWindow(FluentWindow):
    TASK_EXIT_DELAY_MS = 5000
    _desktop_twin_hosting = False
    _desktop_twin_game_only_hosting = False
    _desktop_twin_session = None
    ACCOUNT_BINDING_RETRY_LIMIT = 5
    ACCOUNT_BINDING_RETRY_INTERVAL_MS = 500
    PREWARM_INITIAL_DELAY_MS = 400
    PREWARM_INTERVAL_MS = 40
    PREWARM_RETRY_MS = 200
    PREWARM_PAGE_ORDER = (
        'taskInterface',
        'settingInterface',
        'specialInterface',
        'toolsInterface',
        'warpInterface',
        'workflowInterface',
        'helpInterface',
    )
    # 这些页面启动时先放占位页，取用时才真正构造（见 _lazy_interface）。
    taskInterface = _lazy_interface('taskInterface')
    specialInterface = _lazy_interface('specialInterface')
    settingInterface = _lazy_interface('settingInterface')
    warpInterface = _lazy_interface('warpInterface')
    toolsInterface = _lazy_interface('toolsInterface')
    workflowInterface = _lazy_interface('workflowInterface')
    helpInterface = _lazy_interface('helpInterface')

    def __init__(self, task=None, exit_on_complete=False, start_minimized_to_tray=False):
        super().__init__()
        self._pages = {}  # 已构建的页面，键是页面属性名
        self._page_slots = {}  # 未构建页面的占位控件，占住导航和堆栈位置
        self._page_builders = {}
        self._desktop_twin_hosting = False
        self._desktop_twin_game_only_hosting = False
        self._desktop_twin_session = None
        self._desktop_twin_tray_action = None
        self._notice_column = None
        self._desktop_twin_notice = None
        self._account_binding_notice = None
        self._account_binding_retry_timer = QTimer(self)
        self._account_binding_retry_timer.setSingleShot(True)
        self._account_binding_retry_timer.timeout.connect(self._retryAccountBinding)
        self._account_binding_retry_left = 0
        self._account_binding_retry_exhausted = False
        self._retrying_account_binding = False
        self._starting_game = False
        self._game_launch_active = False
        self.game_launch_thread = None
        self._desktop_twin_badge = None
        self._backend_connection = display_connection(cfg)
        self._pending_ui_language = None
        self._navigation_animation_running = False
        self.stackedWidget.view.aniStart.connect(lambda: setattr(self, '_navigation_animation_running', True))
        self.stackedWidget.view.aniFinished.connect(lambda: setattr(self, '_navigation_animation_running', False))
        # 关闭切页时的上滑弹入动画，让已预热的页面点击即刻呈现。
        self.stackedWidget.setAnimationEnabled(False)
        self._defer_prewarm = False
        self._prewarm_failed = set()
        self._prewarm_timer = QTimer(self)
        self._prewarm_timer.setSingleShot(True)
        self._prewarm_timer.timeout.connect(self._runPrewarmStep)
        self._language_change_timer = QTimer(self)
        self._language_change_timer.setSingleShot(True)
        self._language_change_timer.timeout.connect(self._rebuild_interfaces_for_language)
        self._config_reload_timer = QTimer(self)
        self._config_reload_timer.setSingleShot(True)
        self._config_reload_timer.timeout.connect(self._on_config_file_changed)
        self._quitting = False
        self._startup_checks_timer = QTimer(self)
        self._startup_checks_timer.setSingleShot(True)
        self._startup_checks_timer.timeout.connect(self._runStartupChecks)
        self.startup_task = task  # 保存启动时要执行的任务
        self.exit_on_complete = exit_on_complete  # 命令行指定的单次退出请求
        self._task_exit_pending = False
        self._task_exit_requested_by_cli = False
        self._task_exit_timer = QTimer(self)
        self._task_exit_timer.setSingleShot(True)
        self._task_exit_timer.timeout.connect(self._quitAfterTask)
        self.start_minimized_to_tray = start_minimized_to_tray
        self._defer_startup_checks = False  # 静默启动时推迟的启动检查（检查更新/公告）
        self._setup_dialog = None
        self._setup_model = None
        self._setup_checks_pending = False
        self._reload_after_setup = False
        self.detected_update_version = None
        self.updateVersionBadge = None
        self._evernight = EvernightEasterEgg()
        self._evey_animation = None
        self._evernight.selected = self._load_evernight_selection()
        self._evernight_active = self._evernight.selected

        self.initWindow()

        self.config_watcher = ConfigWatcher(os.path.abspath(cfg.config_path), self)
        self.config_watcher.config_changed.connect(self._on_config_file_changed)
        self.initInterface()
        self.initNavigation()
        self.initSystemTray()
        self._syncAccountBindingUi()
        qconfig.themeChanged.connect(self._on_theme_changed)
        if self._evernight.selected:
            self._on_theme_changed()

        if self.start_minimized_to_tray:
            self.hide()

        self._finishStartup()

    def _finishStartup(self):
        # 记住的自动对话是后台功能，不能依赖用户打开工具箱。
        if (sys.platform == 'win32' and cfg.get_value('autoplot_remember_enable', False)
                and cfg.get_value('autoplot_enable', False)):
            QTimer.singleShot(0, self, self._restoreAutoPlot)
        # 如果有启动任务，延迟执行
        if self.startup_task:
            QTimer.singleShot(1000, self._executeStartupTask)
        elif self.start_minimized_to_tray:
            # 最小化到托盘启动：不弹出任何窗口，检查更新、公告与页面预热推迟到主窗口首次显示
            self._defer_startup_checks = True
            self._defer_prewarm = True
        elif self._shouldOpenSetup():
            self._setup_checks_pending = True
            QTimer.singleShot(0, self, self._openInitialSetup)
        else:
            self._scheduleStartupChecks()
            self._schedulePrewarm(self.PREWARM_INITIAL_DELAY_MS)

    def _restoreAutoPlot(self):
        # 复用工具箱既有的平台、连接状态及选项检查；已创建时不会再次启动。
        if self._desktop_twin_hosting or not (cfg.get_value('autoplot_remember_enable', False)
                                              and cfg.get_value('autoplot_enable', False)):
            return
        try:
            self.ensurePage('toolsInterface')
        except Exception as exc:
            log.error(f'恢复自动对话失败，请打开工具箱检查自动对话状态：{type(exc).__name__}: {exc}')

    def _scheduleStartupChecks(self, delay=200):
        """首帧渲染之后再检查更新和公告。

        两者都会起线程跑网络请求，放在窗口构造末尾会和首帧的排版、绘制抢资源；
        推迟一拍不影响用户看到界面，提示出现也只是晚了一瞬。用可取消的定时器，
        首次配置向导打开期间要取消，避免向导还没结束就弹出更新提示。
        """
        if not self._quitting:
            self._startup_checks_timer.start(delay)

    def _runStartupChecks(self):
        if self._quitting:
            return
        try:
            checkUpdate(self, flag=True)
            checkAnnouncement(self)
        except Exception as exc:
            log.warning(f'启动检查更新或公告失败：{type(exc).__name__}: {exc}')

    @property
    def setupModel(self):
        if self._setup_model is None:
            self._setup_model = SetupModel(self)
        return self._setup_model

    def _shouldOpenSetup(self):
        return (not self.startup_task and not self.start_minimized_to_tray
                and SetupModel.pending(cfg) and not self.setupModel.blocked_reason()
                and not self.runController.isTaskRunning())

    def _openInitialSetup(self):
        if not self._shouldOpenSetup() or not self.openSetup(automatic=True):
            self._finishSetupChecks()

    def _finishSetupChecks(self):
        if self._setup_checks_pending:
            self._setup_checks_pending = False
            self._scheduleStartupChecks()
        self._schedulePrewarm(self.PREWARM_INITIAL_DELAY_MS)

    def _schedulePrewarm(self, delay=None):
        """在界面空闲时逐片预建尚未构造的页面和子分类，不拖慢冷启动，也减少首次切页卡顿。"""
        if (self._quitting or self.startup_task or self._defer_prewarm
                or self._desktop_twin_hosting or self._setup_checks_pending or self._setup_dialog is not None
                or not self.isVisible() or self.isMinimized()):
            return
        if self._nextPrewarmStep() is None:
            return
        self._prewarm_timer.start(self.PREWARM_INTERVAL_MS if delay is None else delay)

    def _canPrewarm(self):
        if (self._quitting or not self.isVisible() or self.isMinimized()
                or self._desktop_twin_hosting
                or self._setup_checks_pending or self._setup_dialog is not None):
            return 'stop'
        sidebar = getattr(self, 'sidebar', None)
        sidebar_busy = (sidebar is not None and (
            sidebar._dragWindowWidth is not None
            or sidebar.animation.state() != QAbstractAnimation.State.Stopped
        ))
        if (self._navigation_animation_running
                or self._evey_animation is not None
                or self._pending_ui_language is not None
                or self._language_change_timer.isActive()
                or self._config_reload_timer.isActive()
                or sidebar_busy
                or QApplication.activeModalWidget() is not None
                or QApplication.activePopupWidget() is not None
                or QApplication.mouseButtons() != Qt.MouseButton.NoButton):
            return 'defer'
        return 'ready'

    def _nextSubpageStep(self, name, page):
        """返回已构建页面中下一个待预热的子项 (key, callable)；都已预热则返回 None。"""
        if name in ('settingInterface', 'taskInterface', 'specialInterface'):
            pages = getattr(page, 'pages', None)
            if pages is None or not hasattr(pages, 'built'):
                return None
            built = pages.built()
            for sub_id in pages:
                key = (name, sub_id)
                if sub_id not in built and key not in self._prewarm_failed:
                    return key, lambda p=page, sid=sub_id: p.ensurePage(sid)
            return None
        if name == 'helpInterface':
            from module.docs.catalog import SIDEBAR
            docs = getattr(page, 'pages', None)
            if docs is None:
                return None
            for manual in SIDEBAR:
                doc_id = manual.id
                key = (name, doc_id)
                if doc_id not in docs and key not in self._prewarm_failed:
                    return key, lambda p=page, did=doc_id: p.prewarmDocument(did)
            return None
        if name == 'warpInterface':
            key = (name, '_data')
            if (getattr(page, '_dirty', False) and key not in self._prewarm_failed
                    and not cfg._readonly and not cfg.writes_suspended):
                return key, page.reload
        return None

    def _nextPrewarmStep(self):
        # 1. 若用户已打开某个多子页界面，优先把当前页其余子项补齐。
        current = self.stackedWidget.currentWidget() if hasattr(self, 'stackedWidget') else None
        if current is not None:
            for name, page in self._pages.items():
                if page is current:
                    step = self._nextSubpageStep(name, page)
                    if step is not None:
                        return step
                    break

        # 2. 先补齐所有顶层页面（以及帮助默认文档、抽卡数据），保证侧栏各入口即点即开。
        for name in self.PREWARM_PAGE_ORDER:
            if name in self._page_builders and name not in self._prewarm_failed:
                return name, lambda n=name: self.ensurePage(n)
            page = self.builtPage(name)
            if page is None:
                continue
            if name == 'helpInterface':
                from .help_interface import DEFAULT_DOCUMENT
                key = (name, DEFAULT_DOCUMENT)
                if DEFAULT_DOCUMENT not in page.pages and key not in self._prewarm_failed:
                    return key, lambda p=page, did=DEFAULT_DOCUMENT: p.prewarmDocument(did)
            elif name == 'warpInterface':
                step = self._nextSubpageStep(name, page)
                if step is not None:
                    return step

        # 3. 再把其余已建页面里的子分类、子任务和帮助文档逐个补齐。
        for name in ('settingInterface', 'taskInterface', 'specialInterface', 'helpInterface'):
            page = self.builtPage(name)
            if page is not None:
                step = self._nextSubpageStep(name, page)
                if step is not None:
                    return step

        return None

    def _runPrewarmStep(self):
        state = self._canPrewarm()
        if state == 'stop':
            return
        if state == 'defer':
            self._prewarm_timer.start(self.PREWARM_RETRY_MS)
            return
        step = self._nextPrewarmStep()
        if step is None:
            return
        key, action = step
        try:
            action()
        except Exception as exc:
            self._prewarm_failed.add(key)
            log.warning(f'后台预热页面失败：{key} {type(exc).__name__}: {exc}')
        else:
            # 某些步骤（例如损坏的帮助文档）内部吞掉异常而未产出页面，避免同一项反复重试。
            next_step = self._nextPrewarmStep()
            if next_step is not None and next_step[0] == key:
                self._prewarm_failed.add(key)
        if self._canPrewarm() != 'stop' and self._nextPrewarmStep() is not None:
            self._prewarm_timer.start(self.PREWARM_INTERVAL_MS)

    def _executeStartupTask(self):
        """执行启动时指定的任务"""
        if self.startup_task:
            from tasks.base.tasks import start_task
            start_task({"program": "self", "args": self.startup_task, "trigger": "startup", "account": "all"})

    def initWindow(self):
        # 开启 “在标题栏和窗口边框上显示强调色” 后，会导致窗口顶部出现异色横条 bug 已经修复
        # https://github.com/zhiyiYo/PyQt-Frameless-Window/pull/186
        # 要求 PySideSix-Frameless-Window>=0.7.0
        # self.setMicaEffectEnabled(False)

        setThemeColor(default_accent_color(dark=resolve_theme(self) == Theme.DARK,
                                           evernight=self._evernight_active), lazy=True)
        applyTheme(self)

        # 禁用最大化
        # self.titleBar.maxBtn.setHidden(True)
        # self.titleBar.maxBtn.setDisabled(True)
        # self.titleBar.setDoubleClickEnabled(False)
        # self.setResizeEnabled(False)

        # self.setWindowFlags(Qt.WindowCloseButtonHint)
        # self.setWindowFlags(Qt.WindowMinimizeButtonHint | Qt.WindowCloseButtonHint)

        window_memory = cfg.get_value('window_memory', 'size')
        saved_x = cfg.get_value('window_x', None)
        saved_y = cfg.get_value('window_y', None)
        screen = QApplication.primaryScreen()
        restore_position = (window_memory in ('position', 'size_and_position')
                            and saved_x is not None and saved_y is not None)
        if restore_position:
            screen = QApplication.screenAt(QPoint(int(saved_x), int(saved_y))) or screen
        available = screen.availableGeometry()
        min_width = min(MIN_WINDOW_WIDTH, available.width())
        min_height = min(MIN_WINDOW_HEIGHT, available.height())

        # 侧栏的开合是独立偏好。旧版的中间宽度归到最近的一档。
        saved_rail = cfg.get_value('window_sidebar_width', EXPANDED_WIDTH)
        if isinstance(saved_rail, bool) or not isinstance(saved_rail, int):
            saved_rail = EXPANDED_WIDTH
        saved_rail = max(COMPACT_WIDTH, min(EXPANDED_WIDTH, saved_rail))
        rail_width = COMPACT_WIDTH if saved_rail < (COMPACT_WIDTH + EXPANDED_WIDTH) // 2 else EXPANDED_WIDTH
        minimum_page_width = min_width - EXPANDED_WIDTH
        window_width, window_height = minimum_page_width + rail_width, min_height
        if window_memory in ('size', 'size_and_position'):
            saved_page = cfg.get_value('window_width', minimum_page_width + saved_rail) - saved_rail
            saved_height = cfg.get_value('window_height', DEFAULT_WINDOW_HEIGHT)
            window_width = min(available.width(), max(minimum_page_width, saved_page) + rail_width)
            window_height = max(saved_height, min_height)
        self._initial_sidebar_width = rail_width
        self.setMinimumSize(minimum_page_width + rail_width, min_height)
        self.resize(window_width, window_height)

        # 标题栏从窗口最左边开始，给图标留出和侧栏一致的左边距。
        self.titleBar.hBoxLayout.setContentsMargins(14, 0, 0, 0)
        easter_egg_click = EasterEggClickFilter(self.titleBar.iconLabel)
        easter_egg_click.clicked.connect(self._on_logo_clicked)
        self._window_icon_path = None
        holiday_clock().changed.connect(self._publish_window_brand)
        self._publish_window_brand()
        # 分离系统窗口标题与应用内标题栏文本
        self._refreshWindowTitleBar()

        self._evey_title_decoration = EveyTitleDecoration(self.titleBar)

        self.splashScreen = SplashScreen(QIcon(in_app_icon_path(self._evernight_active)), self)
        self.splashScreen.setIconSize(QSize(128, 128))
        self.splashScreen.titleBar.maxBtn.setHidden(True)
        self.splashScreen.raise_()

        if restore_position:
            max_x = max(available.left(), available.right() - self.width() + 1)
            max_y = max(available.top(), available.bottom() - self.height() + 1)
            restored_x = max(available.left(), min(int(saved_x), max_x))
            restored_y = max(available.top(), min(int(saved_y), max_y))
            self.move(restored_x, restored_y)
        else:
            self.move(available.center() - self.rect().center())

        # 记录期望的窗口几何（尺寸与位置）
        target_geometry = self.geometry()

        # 根据配置决定窗口显示方式
        if self.start_minimized_to_tray:
            # 最小化到托盘启动：不显示主窗口与启动画面（SplashScreen 是主窗口子控件，随父窗口隐藏），直接进托盘
            self.hide()
        elif window_memory in ('size', 'size_and_position') and cfg.get_value('window_maximized', False):
            self.showMaximized()
        else:
            self.show()

        QApplication.processEvents()

        if self.start_minimized_to_tray:
            # 托盘启动跳过了 show() 的几何同步：构造期堆积的窗口几何事件会在 processEvents 中被处理，
            # 把窗口尺寸打回原生默认值（500x500），导致从托盘恢复后窗口异常变小，需重新应用一次几何
            self.setGeometry(target_geometry)

    def _baseTitleBarText(self):
        return f"{self._assistant_name()} {cfg.version}"

    def _assistant_name(self):
        return application_name(self._evernight_active)

    def _refresh_title_logo(self):
        self.titleBar.setIcon(QIcon(in_app_icon_path(self._evernight_active)))

    def _publish_window_brand(self):
        name = self._assistant_name()
        if self.windowTitle() != name:
            self.setWindowTitle(name)
            # Fluent 同时响应 windowTitleChanged，恢复窗口内带版本号的标题。
            self.titleBar.setTitle(self._baseTitleBarText())
            if hasattr(self, 'tray_icon'):
                self._refreshDesktopTwinIndicators()
        path = runtime_icon_path(self._evernight_active)
        if self._window_icon_path != path:
            set_application_icon(self, path, name)
            self._window_icon_path = path
        self._refresh_title_logo()

    def _refreshDesktopTwinBadge(self):
        """分身内的小助手在标题栏标出身份，透过分身画面也能和主桌面的小助手区分开。"""
        if not in_desktop_twin() or not hasattr(getattr(self, 'titleBar', None), 'hBoxLayout'):
            return
        if self._desktop_twin_badge is None:
            from .components.pill_label import PillLabel
            badge = PillLabel(parent=self.titleBar)
            badge.installEventFilter(ToolTipFilter(badge, 300, ToolTipPosition.BOTTOM))
            layout = self.titleBar.hBoxLayout
            index = layout.indexOf(self.titleBar.titleLabel) + 1
            layout.insertWidget(index, badge, 0, Qt.AlignmentFlag.AlignVCenter)
            layout.insertSpacing(index + 1, 8)
            self._desktop_twin_badge = badge
        self._desktop_twin_badge.setText(tr('桌面分身'))
        self._desktop_twin_badge.setToolTip(
            tr('这是运行在桌面分身中的小助手。分身内固定使用本地客户端与前台模式，也不执行任务完成后的关机等操作'))

    def _ensureUpdateVersionBadge(self):
        if self.updateVersionBadge is not None:
            return self.updateVersionBadge

        if not hasattr(self, 'titleBar') or not hasattr(self.titleBar, 'hBoxLayout'):
            return None

        badge = ClickableLabel(self.titleBar)
        badge.hide()
        badge.setStyleSheet(f"color: {themeColor().name()}; font-weight: 700;")
        badge.setCursor(Qt.CursorShape.PointingHandCursor)
        badge.clicked.connect(self._on_update_version_badge_clicked)
        # 紧跟在标题后面。Fluent 标题栏把窗口按钮放在布局末尾，固定下标会排到关闭按钮右侧。
        layout = self.titleBar.hBoxLayout
        title = getattr(self.titleBar, 'titleLabel', None)
        index = layout.indexOf(title) + 1 if title is not None else 0
        if index > 0:
            layout.insertSpacing(index, 12)
            layout.insertWidget(index + 1, badge, 0, Qt.AlignmentFlag.AlignVCenter)
        else:
            layout.insertWidget(max(0, layout.count() - 1), badge, 0, Qt.AlignmentFlag.AlignVCenter)
        self.updateVersionBadge = badge
        return badge

    def _refreshWindowTitleBar(self):
        if hasattr(self, 'titleBar') and hasattr(self.titleBar, 'setTitle'):
            self.titleBar.setTitle(self._baseTitleBarText())

        badge = self._ensureUpdateVersionBadge()
        # 更新徽章先插入，分身徽章再插到标题后面，两者依次排列
        self._refreshDesktopTwinBadge()
        if badge is None:
            return

        badge.setStyleSheet(f"color: {themeColor().name()}; font-weight: 700;")
        if self.detected_update_version:
            badge.setText(tr('检测到新版本：{version}').format(version=self.detected_update_version))
            badge.show()
        else:
            badge.hide()

    def setDetectedUpdateVersion(self, version: str | None):
        self.detected_update_version = version or None
        self._refreshWindowTitleBar()
        if hasattr(self, 'runController') and self.runController:
            try:
                self.runController.setDetectedUpdateVersion(self.detected_update_version)
            except Exception:
                pass

    @staticmethod
    def _prepare_evernight():
        try:
            evernight_artwork()
        except OSError as error:
            log.warning(f'无法加载长夜主题：{error}')
            return False
        return True

    def _load_evernight_selection(self):
        if not self._evernight.unlocked and cfg.get_value('evernight_unlocked') is True:
            self._evernight = EvernightEasterEgg(unlocked=True)
        return (self._evernight.unlocked and cfg.get_value('ui_theme') == 'evernight'
                and self._prepare_evernight())

    def _apply_ui_theme(self, evernight_selected):
        selection_changed = evernight_selected != self._evernight.selected
        self._evernight.selected = evernight_selected
        applyTheme(self, on_palette_unchanged=self._on_theme_changed if selection_changed else None)

    def _show_theme_error(self, text):
        bar = show_notice(NoticeEvent.FAILED.level, text, title=tr("界面主题"), duration=5000, parent=self)
        bar.setObjectName("themeChangeError")

    def set_ui_theme(self, preference, *, unlock_evernight=False):
        # 重试时只撤下上一次切换失败的提示，避免成功后仍显示旧错误。
        if notice := self.findChild(QWidget, "themeChangeError", Qt.FindChildOption.FindDirectChildrenOnly):
            notice.close()
        if cfg._readonly or cfg.writes_suspended:
            self._show_theme_error(tr("配置写入已暂停，请恢复后再保存。"))
            return False
        selected = preference == 'evernight'
        if selected and (not self._evernight.unlocked or not self._prepare_evernight()):
            self._show_theme_error(tr("无法加载长夜主题，已保留当前主题。"))
            return False

        values = {'ui_theme': preference}
        if unlock_evernight:
            values['evernight_unlocked'] = True
        previous = {key: cfg.config[key] for key in values if key in cfg.config}
        try:
            if unlock_evernight:
                cfg.set_values(values)
            else:
                cfg.set_value('ui_theme', preference)
        except OSError as error:
            for key in values.keys() - previous.keys():
                cfg.config.pop(key, None)
            cfg.config.update(previous)
            log.warning(f'无法保存界面主题：{error}')
            self._show_theme_error(tr("无法保存设置：{error}").format(error=error))
            return False

        self._apply_ui_theme(selected)
        return True

    def _show_holiday_error(self, text):
        bar = show_notice(NoticeEvent.FAILED.level, text, title=tr("节日限定外观"), duration=5000, parent=self)
        bar.setObjectName("holidayThemeChangeError")

    def set_ui_holiday_theme(self, preference):
        if notice := self.findChild(QWidget, "holidayThemeChangeError", Qt.FindChildOption.FindDirectChildrenOnly):
            notice.close()
        if cfg._readonly or cfg.writes_suspended:
            self._show_holiday_error(tr("配置写入已暂停，请恢复后再保存。"))
            return False
        preference = normalize_holiday_preference(preference)
        had_previous = 'ui_holiday_theme' in cfg.config
        previous = cfg.config.get('ui_holiday_theme')
        try:
            cfg.set_value('ui_holiday_theme', preference)
        except OSError as error:
            if had_previous:
                cfg.config['ui_holiday_theme'] = previous
            else:
                cfg.config.pop('ui_holiday_theme', None)
            log.warning(f'无法保存节日限定外观：{error}')
            self._show_holiday_error(tr("无法保存设置：{error}").format(error=error))
            return False
        holiday_clock().refresh()
        return True

    def _on_theme_changed(self, palette_theme=None):
        selected = self._evernight.selected
        if not selected and self._evey_animation is not None:
            self._evey_animation.close()  # closed 回调按当前主题统一刷新。
            return
        # 首次动画到中点时替换角色，动画继续；之后随主题即时切换。
        active = (selected and self._evernight.animation_played
                  and (self._evey_animation is None
                       or self._evey_animation.timeline.currentValue() >= 0.5))
        target_accent = default_accent_color(dark=isDarkTheme(), evernight=active)
        if qconfig.get(qconfig.themeColor).name() != target_accent:
            # Fluent 的 setTheme 在发出 themeChanged 后会统一刷新样式；只换强调色时才需自行刷新。
            set_accent_color(target_accent, refresh_styles=palette_theme is None)
        if active != self._evernight_active:
            self._evernight_active = active
            self._refresh_title_logo()
            publish_brand_with_theme(self, self._publish_window_brand)
        self._evey_title_decoration.setActive(active)
        self.settingInterface.themeCard.setEvernightMode(active)
        self._evey_settings_decoration.setActive(active)
        self.sidebar.retranslateUi()
        self.homeInterface.setEvernightMode(active, animate=self._evey_animation is not None)
        if self._evernight.unlocked:
            # 解锁就收起提示文字，三月七保持眩晕直到长夜月接替她或用户取消切换。
            self.homeInterface.dismissLogoHint(keep_dizzy=selected and not active)
        self._refreshWindowTitleBar()
        # 先让深色三月七界面重绘，再播放首次替换动画。
        if selected and not self._evernight.animation_played:
            QTimer.singleShot(0, self._play_evey_animation)

    def _on_logo_clicked(self):
        self._on_easter_egg_click('logo')

    def _on_mascot_clicked(self):
        self._on_easter_egg_click('mascot')

    def _on_easter_egg_click(self, source):
        result = self._evernight.record_click(source)
        if result == 'warning':
            self.homeInterface.playLogoHint(source)
            return
        if result != 'unlocked':
            return
        if not self.set_ui_theme('evernight', unlock_evernight=True):
            self._evernight.unlocked = False
            self.homeInterface.dismissLogoHint()
            return
        self.settingInterface.themeCard.showEvernightOption()

    def _play_evey_animation(self):
        if not self.isVisible() or self.isMinimized():
            return
        if not self._evernight.consume_animation(self._evernight.selected):
            return
        animation = EveyAnimation(self)
        self._evey_animation = animation
        animation.midpointReached.connect(self._on_theme_changed)
        animation.closed.connect(self._on_evey_animation_closed)
        if animation.sprite.isNull():
            animation.close()  # A missing intro alone need not prevent the prepared theme from working.
        else:
            animation.play()

    def _on_evey_animation_closed(self):
        self._evey_animation = None
        if not self._evernight_active or not self._evernight.selected:
            self._on_theme_changed()

    def _on_update_version_badge_clicked(self):
        if self.detected_update_version:
            checkUpdate(self)

    def initInterface(self):
        from app.content.account_model import AccountModel
        self.accountModel = AccountModel(self)
        self.homeInterface = OverviewInterface(self)
        self.homeInterface.mascotClicked.connect(self._on_mascot_clicked)
        self.runController = RunController(self)
        self.logInterface = RunInterface(self)
        self.homeInterface.attachModel(OverviewModel(self, config_changed=self.config_watcher.request_check))
        from module.search import SearchIndex
        self._search_popup = None
        self.searchIndex = SearchIndex(cfg)
        self.destroyed.connect(self.searchIndex.close)
        self.accountsInterface = AccountsInterface(self)
        # 设置页和任务页原本在构造时顺手创建这两个模型，页面改为按需构建后由
        # 主窗口先建好，向导模型和搜索在启动阶段就会用到它们。
        from .content.notify_model import NotifyModel
        from .content.task_model import TaskModel
        from .pages.common import shared
        self.notifyModel = shared(self, 'notifyModel', lambda: NotifyModel(self))
        self.taskModel = shared(self, 'taskModel', lambda: TaskModel(self))
        # 其余页面在首次显示或首次被访问时构造：十个分类/任务全建要 1 秒以上，
        # 而启动后只会显示总览。
        self._page_builders = {
            'taskInterface': lambda: TaskInterface(self),
            'specialInterface': lambda: SpecialInterface(self),
            'settingInterface': lambda: SettingInterface(self),
            'warpInterface': lambda: WarpInterface(self),
            'toolsInterface': lambda: ToolsInterface(self),
            'workflowInterface': lambda: WorkflowInterface(self),
            'helpInterface': lambda: HelpInterface(self),
        }
        self.accountModel.bindingChanged.connect(self._accountBindingChanged)
        self.accountModel.changed.connect(self._syncAccountBindingUi)
        self.accountModel.changed.connect(self.homeInterface.model.request_refresh)
        self.accountModel.changed.connect(self.runController.changed)
        self.accountModel.changed.connect(self.scheduleModel.changed)
        self.runHistory.changed.connect(self.accountModel.refresh)
        self.runController.taskFinished.connect(self.accountModel.refresh)
        self.runController.sync_records()

        # 连接任务启动信号
        signalBus.startTaskSignal.connect(self._onStartTask)
        # 连接热键配置改变信号
        signalBus.hotkeyChangedSignal.connect(self._onHotkeyChanged)
        # 连接 UI 语言改变信号
        signalBus.uiLanguageChanged.connect(self._on_ui_language_changed)
        # 连接任务完成信号
        self.runController.taskSequenceFinished.connect(self._onTaskFinished)
        self.runController.taskStarted.connect(self._cancelTaskExit)
        # 连接自动对话切换信号
        self.runController.autoplotToggleRequested.connect(self._onAutoplotToggleRequested)

    def _addLazySubInterface(self, name, icon, text, position):
        """先放一个占位页占住导航和堆栈位置，页面在取用时才真正构造。"""
        slot = QWidget(self)
        slot.setObjectName(name)
        slot.setProperty('isStackedTransparent', False)
        self.stackedWidget.addWidget(slot)
        self._page_slots[name] = slot
        self.navigationInterface.addItem(
            routeKey=name, icon=icon, text=text,
            onClick=lambda: self.openPage(name), position=position, tooltip=text,
        )

    def builtPage(self, name):
        """已构建的页面；未构建返回 None，不会触发构建。"""
        return self._pages.get(name)

    def ensurePage(self, name):
        """构建页面并顶替占位页；已构建则直接返回。"""
        page = self._pages.get(name)
        if page is not None:
            return page
        builder = self._page_builders.get(name)
        if builder is None:
            return None
        page = builder()
        # 构造成功后才摘除构建器：构造失败时下次访问仍会重试，不会把页面变成死键。
        self._page_builders.pop(name, None)
        page.setProperty('isStackedTransparent', False)
        if self._desktop_twin_hosting and name in ('taskInterface', 'specialInterface', 'settingInterface',
                                                    'workflowInterface', 'warpInterface'):
            # 桌面分身接管期间新建的页面同样要禁用，否则会出现可操作窗口期。
            page.setDisabled(True)
        elif (hasattr(self, 'accountModel') and self.accountModel.binding_blocked()
              and name in ('taskInterface', 'specialInterface')):
            page.setDisabled(True)
        slot = self._page_slots.pop(name, None)
        if slot is not None:
            self._swap_slot(slot, page)
        self._pages[name] = page
        return page

    def _swap_slot(self, slot, page):
        """用真正的页面顶替占位页，过程中不发出导航事件。"""
        view = self.stackedWidget.view
        was_current = self.stackedWidget.currentWidget() is slot
        index = view.indexOf(slot)
        with QSignalBlocker(self.stackedWidget), QSignalBlocker(view):
            view.addWidget(page)
            # Fluent 的 addWidget 会同步创建动画信息；将新页面和对应动画一起移回
            # 占位页的位置，避免正在运行的导航动画持有的目标索引发生变化。
            info = view.aniInfos.pop()
            view.removeWidget(slot)
            QStackedWidget.removeWidget(view, page)
            QStackedWidget.insertWidget(view, index, page)
            view.aniInfos.insert(index, info)
            if was_current:
                # 绕过 Fluent 的 switchTo，它会清零滚动位置。
                view.setCurrentWidget(page)
        slot.deleteLater()
        self._updateStackedBackground()

    def openPage(self, name):
        """导航项点击入口：确保页面已构建再切换。"""
        page = self.ensurePage(name)
        if page is None:
            return False
        if name == 'helpInterface' and page.current is None:
            page._showDefault()
        self.switchTo(page)
        # 用户刚主动切页时把下一次预热往后让一拍，优先让当前页完成首帧绘制。
        if self._prewarm_timer.isActive():
            self._prewarm_timer.start(self.PREWARM_RETRY_MS)
        return True

    def switchTo(self, interface):
        # 和 Fluent 的页面切换一样，打开整页滚动区域时先回到顶部。
        if isinstance(interface, QAbstractScrollArea):
            interface.verticalScrollBar().setValue(0)
        self.stackedWidget.view.setCurrentWidget(interface, duration=150)

    @staticmethod
    def _speedUpNavigationIndicator(navigation):
        motion = navigation.panel.indicator.scaleSlideAni

        def shorten(state, _previous):
            if state != QAbstractAnimation.State.Running:
                return
            # Fluent 每次启动都会重设时长和曲线，所以在动画组开始时调整。
            for animation in (motion.slidePosAni1, motion.slideLengthAni1):
                animation.setDuration(55)
                animation.setEasingCurve(QEasingCurve.Type.OutQuad)
            for animation in (motion.slidePosAni2, motion.slideLengthAni2):
                animation.setDuration(105)
            for animation in (motion.crossPosAni, motion.crossLenAni):
                animation.setDuration(160)

        motion.slideAniGroup.stateChanged.connect(shorten)
        motion.crossAniGroup.stateChanged.connect(shorten)

    def initNavigation(self):
        navigation = self.navigationInterface
        self._speedUpNavigationIndicator(navigation)
        navigation.setReturnButtonVisible(False)
        # 标题栏占满窗口宽度，侧栏从标题栏下方开始。
        navigation.setMenuButtonVisible(False)
        navigation.setExpandWidth(EXPANDED_WIDTH)
        navigation.panel.vBoxLayout.insertSpacing(0, 42)
        from .accounts.nav_card import AccountNavCard
        self.accountNavCard = AccountNavCard(self)
        navigation.addWidget("accountsInterface", self.accountNavCard,
                             lambda: self.openAccountSwitcher(self.accountNavCard), NavigationItemPosition.TOP)
        self.accountModel.changed.connect(self._refreshAccountNavigation)
        self.searchBox = NavigationSearchBox(self)
        navigation.addWidget('searchBox', self.searchBox, self.openSearch, NavigationItemPosition.TOP)
        self.addSubInterface(self.homeInterface, FIF.HOME, tr('总览'))
        self._addLazySubInterface('taskInterface', FIF.CHECKBOX, tr('任务'), NavigationItemPosition.TOP)
        self._addLazySubInterface('specialInterface', FIF.FLAG, tr('专项任务'), NavigationItemPosition.TOP)
        self.addSubInterface(self.logInterface, FIF.COMMAND_PROMPT, tr('运行'))
        self._addLazySubInterface('warpInterface', FIF.SHARE, tr('抽卡记录'), NavigationItemPosition.TOP)
        self._addLazySubInterface('toolsInterface', FIF.DEVELOPER_TOOLS, tr('工具箱'), NavigationItemPosition.TOP)
        self._addLazySubInterface('workflowInterface', FIF.CODE, tr('流程编排'), NavigationItemPosition.TOP)
        self._addLazySubInterface('helpInterface', FIF.BOOK_SHELF, tr('帮助'), NavigationItemPosition.TOP)
        # self.addSubInterface(self.changelogInterface, FIF.UPDATE, '更新日志')

        navigation.addItem('startGameButton', FIF.PLAY, tr('启动游戏'), self.startGame, selectable=False,
                           position=NavigationItemPosition.BOTTOM, tooltip=tr('启动游戏'))

        # self.navigationInterface.addWidget(
        #     'refreshButton',
        #     NavigationBarPushButton(FIF.SYNC, '刷新', isSelectable=False),
        #     self._on_config_file_changed,
        #     NavigationItemPosition.BOTTOM)

        navigation.addItem(
            'avatar', FIF.HEART, tr('赞赏'),
            lambda: MessageBoxSupport(
                tr('支持作者🥰'),
                tr('此程序为免费开源项目，如果你付了钱请立刻退款\n如果喜欢本项目，可以微信赞赏送作者一杯咖啡☕\n您的支持就是作者开发和维护项目的动力🚀'),
                sponsor_image_path(self._evernight_active, isDarkTheme()),
                self
            ).exec(),
            selectable=False, position=NavigationItemPosition.BOTTOM, tooltip=tr('赞赏')
        )
        self.accountsInterface.setProperty('isStackedTransparent', False)
        self.stackedWidget.addWidget(self.accountsInterface)
        self._refreshAccountNavigation()

        # 回调每次读取当前实例，替换设置页时不删除导航项或污染导航历史。
        self._addLazySubInterface('settingInterface', FIF.SETTING, tr('设置'), NavigationItemPosition.BOTTOM)
        self._evey_settings_decoration = NavIconDecoration(
            self.navigationInterface.widget('settingInterface'),
            'evey-decoration-upright.png', (-4, -9, 4, 3))
        self._searchShortcut = QShortcut(QKeySequence('Ctrl+K'), self)
        self._searchShortcut.activated.connect(self.openSearch)
        if sys.platform == 'darwin':
            from .common.application import install_macos_quit_event_filter

            self._closeWindowShortcut = QShortcut(QKeySequence.StandardKey.Close, self)
            self._closeWindowShortcut.setContext(Qt.ShortcutContext.WindowShortcut)
            self._closeWindowShortcut.activated.connect(self.close)
            self._macos_quit_filter = install_macos_quit_event_filter(QApplication.instance(), self)
        self.sidebar = WindowSidebar(self, self._initial_sidebar_width)
        self.sidebar.settled.connect(self._saveWindowState)

        self.splashScreen.finish()

        # 免责声明可能退出进程，要先于后台线程：线程运行时退出会触发 Qt Fatal 中止
        if not cfg.get_value(base64.b64decode("YXV0b191cGRhdGU=").decode("utf-8")):
            disclaimer(self)

        self.themeListener = checkThemeChange(self)

    def initSystemTray(self):
        """初始化系统托盘"""
        from .tools.macos_tray import patch_macos_tray

        patch_macos_tray()
        self.tray_icon = QSystemTrayIcon(self)
        self.tray_icon.setIcon(self.windowIcon())
        self.tray_icon.setToolTip(self._assistant_name())

        # 创建托盘菜单
        tray_menu = SystemTrayMenu(parent=self)
        tray_menu.aboutToShow.connect(self._on_tray_menu_about_to_show)

        # 显示主界面
        show_action = QAction(tr('显示主界面'), self)
        show_action.triggered.connect(self._show_main_window)
        tray_menu.addAction(show_action)

        # 完整运行
        run_action = QAction(tr('完整运行'), self)
        run_action.triggered.connect(self.startFullTask)
        tray_menu.addAction(run_action)

        if sys.platform == "win32" and not in_desktop_twin():
            self._desktop_twin_tray_action = QAction(tr("桌面分身"), self)
            self._desktop_twin_tray_action.triggered.connect(lambda: self.toolsInterface.openDesktopTwin())
            tray_menu.addAction(self._desktop_twin_tray_action)

        tray_menu.addSeparator()

        # 打开设置界面
        setting_action = QAction(tr('设置'), self)

        def _open_settings():
            try:
                self.showNormal()
                self.activateWindow()
                if hasattr(self, 'settingInterface'):
                    self.switchTo(self.settingInterface)
            except Exception:
                pass
        setting_action.triggered.connect(_open_settings)
        tray_menu.addAction(setting_action)

        # 退出程序
        quit_action = QAction(tr('退出'), self)
        quit_action.triggered.connect(self.quitApp)
        tray_menu.addAction(quit_action)

        self._tray_actions = (show_action, run_action, setting_action, quit_action)
        self.tray_icon.setContextMenu(tray_menu)
        if sys.platform == 'win32':
            self.tray_icon.activated.connect(self.onTrayIconActivated)
        self.tray_icon.show()

    def navigate(self, link: str) -> bool:
        from app.navigation import navigate
        return navigate(self, link)

    def hasHeightForWidth(self):
        # 主窗口的宽高独立调整，页面内的文字换行只参与内容布局。
        # 若把当前页的高度约束传给 Windows，横向收放侧栏也会撑高窗口。
        return False

    def resizeEvent(self, e):
        if hasattr(self, 'sidebar'):
            self.sidebar.resizeFromLeft(e.size().width())
        super().resizeEvent(e)
        # 标题栏从窗口最左边开始。
        self.titleBar.move(0, 0)
        self.titleBar.resize(self.width(), self.titleBar.height())
        if hasattr(self, 'sidebar'):
            self.sidebar.positionButton()

    if sys.platform == 'win32':
        def nativeEvent(self, eventType, message):
            if eventType == b'windows_generic_MSG':
                msg = MSG.from_address(int(message))
                if msg.message == win32con.WM_TIMECHANGE or (
                        msg.message == win32con.WM_POWERBROADCAST and msg.wParam in (
                            win32con.PBT_APMRESUMEAUTOMATIC, win32con.PBT_APMRESUMESUSPEND,
                            win32con.PBT_APMRESUMECRITICAL)):
                    # 包括隐藏到托盘的窗口。离开原生消息回调后再刷新任务栏和托盘图标。
                    QTimer.singleShot(0, self, holiday_clock().refresh)
                if msg.message == win32con.WM_NCACTIVATE and not msg.wParam and not self.isMinimized():
                    # 保留 DWM 的活动窗口 Mica 和阴影。返回 TRUE 让焦点正常转移。
                    return True, 1
                if handle_resize_message(self, msg):
                    return True, 0
            return super().nativeEvent(eventType, message)

    def openSetup(self, *, automatic=False):
        if reason := self.setupModel.blocked_reason():
            show_notice(NoticeLevel.WARNING, reason, title=tr("首次配置向导"), parent=self)
            return False
        if self._setup_dialog is not None:
            self._setup_dialog.raise_()
            return True
        try:
            from app.setup.dialog import SetupDialog
            self.setupModel.begin(automatic)
            dialog = SetupDialog(self.setupModel, self)
        except Exception as error:
            log.error(f"打开首次配置向导失败：{type(error).__name__}: {error}")
            show_notice(NoticeEvent.FAILED.level, str(error), title=tr("无法打开首次配置向导"), parent=self)
            return False
        self._setup_dialog = dialog
        # 向导还没走完时不要弹更新提示，也暂停页面预热。
        self._startup_checks_timer.stop()
        self._prewarm_timer.stop()
        actions = []

        def after_close(action):
            if self._setup_dialog is dialog:
                actions.append(action)
            else:
                QTimer.singleShot(0, self, action)

        def closed(completed):
            if self._setup_dialog is not dialog:
                return
            self._setup_dialog = None
            if self._reload_after_setup:
                self._reload_after_setup = False
                self._config_reload_timer.start(0)
            if not self.setupModel.close_result.ok:
                show_notice(NoticeEvent.FAILED.level, self.setupModel.close_result.text,
                            title=tr("无法保存设置"), parent=self)
            elif automatic and not completed:
                show_notice(NoticeLevel.INFO, tr("可以在「设置 › 高级」重新打开向导"),
                            title=tr("首次配置向导"), duration=6000, parent=self)
            for action in actions:
                QTimer.singleShot(0, self, action)
            actions.clear()
            QTimer.singleShot(0, self, self._finishSetupChecks)

        dialog.closed.connect(closed)
        dialog.runRequested.connect(lambda: after_close(self.startFullTask))
        dialog.linkRequested.connect(lambda link: after_close(lambda: self.navigate(link)))
        dialog.open()
        return True

    def openSearch(self, *_):
        if self._setup_dialog is not None:
            return
        if self._search_popup is None:
            from .search_popup import SearchPopup
            self._search_popup = SearchPopup(self)
        self._search_popup.open()

    def is_minimized_to_tray(self) -> bool:
        """是否处于最小化到托盘状态（主窗口隐藏且托盘图标可见）"""
        try:
            return not self.isVisible() and self.tray_icon.isVisible()
        except Exception:
            return False

    def showEvent(self, event):
        """主窗口显示时补做静默启动推迟的启动检查（检查更新/公告）与页面预热"""
        super().showEvent(event)
        holiday_clock().refresh()
        if self._defer_startup_checks:
            self._defer_startup_checks = False
            self._scheduleStartupChecks()
        if self._defer_prewarm:
            self._defer_prewarm = False
            self._schedulePrewarm(self.PREWARM_INITIAL_DELAY_MS)
        elif not self.startup_task and not self._prewarm_timer.isActive():
            self._schedulePrewarm(self.PREWARM_INITIAL_DELAY_MS)
        if self._evernight.unlocked and not self._evernight.animation_played:
            QTimer.singleShot(0, self._play_evey_animation)

    def hideEvent(self, event):
        self._prewarm_timer.stop()
        super().hideEvent(event)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            if self.isMinimized():
                self._prewarm_timer.stop()
            elif not self.startup_task and not self._prewarm_timer.isActive():
                self._schedulePrewarm(self.PREWARM_INITIAL_DELAY_MS)

    def _show_main_window(self):
        """显示主界面，macOS 下确保窗口置顶"""
        self.showNormal()
        try:
            if sys.platform == 'darwin':
                self.raise_()
                self.activateWindow()
                QApplication.setActiveWindow(self)
            else:
                self.activateWindow()
        except Exception:
            pass

    def onTrayIconActivated(self, reason):
        """托盘图标被激活时的处理"""
        if reason == QSystemTrayIcon.Trigger:
            if self.isVisible():
                self.hide()
            else:
                self.showNormal()
                self.activateWindow()

    def handle_external_activate(self, task=None, exit_on_complete=False):
        """响应来自其他实例的激活请求：置顶窗口并根据需要启动任务或设置退出行为"""
        try:
            # 显示并置顶窗口
            self.showNormal()
            self.raise_()
            self.activateWindow()
        except Exception:
            pass

        # 如果指定了任务，延迟执行以保证界面初始化完成
        if task:
            self.startup_task = task
            QTimer.singleShot(200, self._executeStartupTask)

        # 设置任务完成后是否退出的标志
        if exit_on_complete:
            self.exit_on_complete = exit_on_complete

    def _on_tray_menu_about_to_show(self):
        """托盘菜单即将显示时激活窗口，解决 Windows 上点击外部区域无法关闭菜单的问题"""
        self.activateWindow()

    def _onStartTask(self, command):
        """处理任务启动信号"""
        if self._desktop_twin_hosting:
            # 快捷方式或其他实例转来的任务请求不能静默丢弃
            show_notice(
                NoticeLevel.WARNING, tr('主界面暂停期间无法启动任务，请在分身内的小助手中运行'),
                title=tr('桌面分身运行中'), position=InfoBarPosition.BOTTOM, duration=5000, parent=self,
            )
            return
        if self.accountModel.binding_blocked() and not self.accountModel.refresh(require_sync=True):
            show_notice(
                NoticeLevel.WARNING, tr('读取最新账号配置失败，已暂停账号相关编辑和任务启动，请稍后重试'),
                title=tr('现在无法运行'), position=InfoBarPosition.TOP, duration=5000, parent=self,
            )
            return
        # 检查是否有任务正在运行
        if self.runController.isTaskRunning():
            show_notice(
                NoticeLevel.WARNING, tr("请先停止当前任务后再启动新任务"),
                title=tr('任务正在运行'), position=InfoBarPosition.TOP, duration=5000, parent=self,
            )
            # 切换到日志界面
            self.switchTo(self.logInterface)
            return
        # 静默检查更新
        checkUpdate(self, silent=True)
        # 切换到日志界面
        self.switchTo(self.logInterface)
        # 启动任务
        self.runController.startTask(command)

    def startFullTask(self):
        """启动完整运行任务"""
        from tasks.base.tasks import start_task
        start_task("main")

    def _refreshAccountNavigation(self):
        self.accountNavCard.setAccount(*self.accountModel.card())

    def _accountBindingChanged(self):
        task = self.builtPage('taskInterface')
        if task is not None:
            try:
                task.rebuild(account_changed=True)
            except Exception as exc:
                # 切账号后重建任务页失败不应该让绑定流程整体失败。
                log.warning(f'切换账号后刷新任务页失败：{type(exc).__name__}: {exc}')
        special = self.builtPage('specialInterface')
        if special is not None:
            try:
                special.rebuild(account_changed=True)
            except Exception as exc:
                log.warning(f'切换账号后刷新专项任务页失败：{type(exc).__name__}: {exc}')
        self.searchIndex.invalidate()
        self.homeInterface.model.request_refresh()
        self._prewarm_failed.clear()
        self._schedulePrewarm(self.PREWARM_INITIAL_DELAY_MS)

    def openAccountSwitcher(self, target):
        from .accounts.switcher import AccountSwitcher
        from .content.account_model import account_rejection_level
        self.accountModel.refresh()
        switcher = AccountSwitcher(self.accountModel)
        def select(uid):
            if self.accountModel.active():
                result = self.accountModel.set_current(uid)
                if not result.ok:
                    show_notice(account_rejection_level(result), result.text, title=tr("切换账号"), parent=self)
                    return
                name = next((a.name for a in self.accountModel.accounts() if a.uid == uid), "")
                InfoBar.success(tr("切换账号"), result.text or tr("正在查看「{name}」").format(name=name), parent=self)
            else:
                self.switchTo(self.accountsInterface)
                self.accountsInterface.showAccount(uid)
        def add():
            self.switchTo(self.accountsInterface)
            self.accountsInterface.addAccount()
        switcher.accountClicked.connect(select)
        switcher.addClicked.connect(add)
        switcher.manageClicked.connect(lambda: self.switchTo(self.accountsInterface))
        return switcher.open(target)

    def refreshBackendTasks(self):
        connection = display_connection(cfg)
        changed = connection != self._backend_connection
        if changed:
            stop_plot()
            if connection.error is None:
                auto.reload_connection()
                screen.reload_profile()
            self._backend_connection = connection
        self.accountModel.refresh()
        self.homeInterface.refreshBackendTasks()
        tools = self.builtPage('toolsInterface')
        if tools is not None:
            try:
                tools.refreshBackendTasks(connection_changed=changed)
            except Exception as exc:
                log.warning(f'刷新工具箱失败：{type(exc).__name__}: {exc}')
        elif changed and sys.platform == 'win32':
            self._restoreAutoPlot()

    def _onHotkeyChanged(self):
        """处理热键配置改变信号"""
        if hasattr(self, 'runController'):
            self.runController.updateHotkey()
        if hasattr(self, 'toolsInterface'):
            self.toolsInterface.automaticPlotCard.updateHotkeyHint()

    def _onAutoplotToggleRequested(self):
        """处理自动对话切换请求（全局热键触发）"""
        if not self._desktop_twin_hosting and hasattr(self, 'toolsInterface'):
            self.toolsInterface.toggleAutoPlot()

    def checkDesktopTwinReady(self):
        from utils.runs import read_active_run

        account_working = hasattr(self, "accountModel") and self.accountModel.working()
        if (self.runController.autoCloseBlockReason(preserve_schedule=False) or read_active_run()
                or account_working
                or MainWindow._game_launch_in_progress(self)):
            raise RuntimeError(tr("请先结束主桌面的任务再连接分身"))

    def setDesktopTwinHosting(self, active):
        """把定时和共享设置的写入权交给分身 GUI，注销后恢复主界面。"""
        self._desktop_twin_hosting = active
        cfg.writes_suspended = active
        if active:
            self._prewarm_timer.stop()
            self._stopAccountBindingRetry(reset_exhausted=True)
        self._cancelTaskExit()
        self.runController.setDesktopTwinHosting(active)
        self.accountNavCard.setDisabled(active)
        for page in (self.homeInterface, self.builtPage('taskInterface'), self.builtPage('settingInterface'),
                     self.builtPage('workflowInterface'), self.builtPage('warpInterface'),
                     self.builtPage('specialInterface'), self.accountsInterface):
            if page is not None:
                page.setDisabled(active)
        self.logInterface.setDesktopTwinHosting(active)
        MainWindow._sync_start_game_button(self)
        for action in self._tray_actions[1:3]:
            action.setDisabled(active)
        # 页面整体变灰时要说明原因，并给出回到分身窗口的入口
        notice = self._ensureDesktopTwinNotice() if active else self._desktop_twin_notice
        if notice is not None:
            notice.setVisible(active)
        self._refreshDesktopTwinIndicators()
        if not active:
            from utils.temporary_graphics import recover_temporary_graphics
            recover_temporary_graphics(log)
            if cfg.is_config_changed():
                self._on_config_file_changed()
            if not self.accountModel.refresh(require_sync=True):
                self._startAccountBindingRetry(force=True)
            else:
                self._stopAccountBindingRetry(reset_exhausted=True)
        self._syncAccountBindingUi()
        self.toolsInterface.setDesktopTwinHosting(active)
        if not active:
            self._schedulePrewarm(self.PREWARM_INITIAL_DELAY_MS)

    def setDesktopTwinSession(self, session):
        """绑定或解除单游戏窗口模式已连接的桌面分身子会话。"""
        self._desktop_twin_session = session
        if session is not None:
            self._desktop_twin_game_only_hosting = True
        if hasattr(self, 'runController'):
            set_session = getattr(self.runController, 'setDesktopTwinSession', None)
            if callable(set_session):
                set_session(session)
        overview = getattr(self, 'overviewModel', None)
        if overview is not None and callable(getattr(overview, 'request_refresh', None)):
            overview.request_refresh()
        self._refreshDesktopTwinIndicators()

    def setDesktopTwinGameOnlyHosting(self, active):
        """记录单游戏窗口模式是否占用子会话；主界面保持可用，仅提示并限制主桌面游戏窗工具。"""
        self._desktop_twin_game_only_hosting = bool(active)
        if hasattr(self, 'runController'):
            set_hosting = getattr(self.runController, 'setDesktopTwinGameOnlyHosting', None)
            if callable(set_hosting):
                set_hosting(active)
        if not active:
            self.setDesktopTwinSession(None)
            from utils.temporary_graphics import recover_temporary_graphics, restore_temporary_display
            restore_temporary_display(final=True)
            recover_temporary_graphics(log)
        visible = bool(self._desktop_twin_hosting or self._desktop_twin_game_only_hosting)
        notice = self._ensureDesktopTwinNotice() if visible else self._desktop_twin_notice
        if notice is not None:
            notice.setVisible(visible)
        overview = getattr(self, 'overviewModel', None)
        if overview is not None and callable(getattr(overview, 'request_refresh', None)):
            overview.request_refresh()
        self._refreshDesktopTwinIndicators()
        self.toolsInterface.setDesktopTwinGameOnlyHosting(active)
        MainWindow._sync_start_game_button(self)

    def _restoreDesktopTwinDisplay(self):
        from utils.temporary_graphics import restore_temporary_display
        restore_temporary_display(final=False)

    def _ensureNoticeColumn(self):
        if self._notice_column is not None:
            return self._notice_column
        column = QVBoxLayout()
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        index = self.widgetLayout.indexOf(self.stackedWidget)
        self.widgetLayout.removeWidget(self.stackedWidget)
        column.addWidget(self.stackedWidget, 1)
        self.widgetLayout.insertLayout(index, column, 1)
        self._notice_column = column
        return column

    def _ensureDesktopTwinNotice(self):
        """在页面区域上方插入提示条，挤开页面而不是盖住页面顶部的标题和标签页。"""
        if self._desktop_twin_notice is not None:
            return self._desktop_twin_notice
        from .components.notice_bar import NoticeBar

        notice = NoticeBar(InfoBarIcon.INFORMATION, self)
        notice.openButton = PrimaryPushButton(notice)
        notice.openButton.clicked.connect(self.toolsInterface.openDesktopTwin)
        notice.addWidget(notice.openButton)
        notice.hide()
        noticeRow = QHBoxLayout()
        noticeRow.setContentsMargins(0, 0, 12, 10)
        noticeRow.addWidget(notice)
        self._ensureNoticeColumn().insertLayout(0, noticeRow)
        self._desktop_twin_notice = notice
        self._refreshDesktopTwinIndicators()
        return notice

    def _ensureAccountBindingNotice(self):
        if self._account_binding_notice is not None:
            return self._account_binding_notice
        from .components.notice_bar import NoticeBar

        notice = NoticeBar(InfoBarIcon.WARNING, self)
        notice.retryButton = PrimaryPushButton(notice)
        notice.retryButton.clicked.connect(lambda: self._retryAccountBinding(manual=True))
        notice.addWidget(notice.retryButton)
        notice.hide()
        noticeRow = QHBoxLayout()
        noticeRow.setContentsMargins(0, 0, 12, 10)
        noticeRow.addWidget(notice)
        self._ensureNoticeColumn().insertLayout(0, noticeRow)
        self._account_binding_notice = notice
        self._refreshAccountBindingNotice()
        return notice

    def _refreshAccountBindingNotice(self):
        notice = self._account_binding_notice
        if notice is None:
            return
        notice.setTitle(tr("账号配置同步失败"))
        notice.setContent(tr("读取最新账号配置失败，已暂停账号相关编辑和任务启动，请稍后重试"))
        notice.retryButton.setText(tr("重试"))

    def _startAccountBindingRetry(self, *, force=False):
        if self._desktop_twin_hosting or self._quitting:
            return
        if not force and (self._account_binding_retry_timer.isActive() or self._account_binding_retry_exhausted):
            return
        self._account_binding_retry_exhausted = False
        self._account_binding_retry_left = self.ACCOUNT_BINDING_RETRY_LIMIT
        self._account_binding_retry_timer.start(self.ACCOUNT_BINDING_RETRY_INTERVAL_MS)

    def _stopAccountBindingRetry(self, *, reset_exhausted=False):
        self._account_binding_retry_timer.stop()
        self._account_binding_retry_left = 0
        if reset_exhausted:
            self._account_binding_retry_exhausted = False

    def _retryAccountBinding(self, *, manual=False):
        if self._desktop_twin_hosting or self._quitting:
            self._stopAccountBindingRetry()
            return
        if not self.accountModel.binding_blocked():
            self._stopAccountBindingRetry(reset_exhausted=True)
            self._syncAccountBindingUi()
            return
        self._retrying_account_binding = True
        try:
            ok = self.accountModel.refresh(require_sync=True)
        finally:
            self._retrying_account_binding = False
        if ok:
            self._stopAccountBindingRetry(reset_exhausted=True)
            self._syncAccountBindingUi()
            return
        if not manual:
            self._account_binding_retry_left = max(0, self._account_binding_retry_left - 1)
            if self._account_binding_retry_left > 0:
                self._account_binding_retry_timer.start(self.ACCOUNT_BINDING_RETRY_INTERVAL_MS)
                return
            self._account_binding_retry_exhausted = True
        elif self.isVisible():
            show_notice(
                NoticeLevel.WARNING,
                tr("读取最新账号配置失败，已暂停账号相关编辑和任务启动，请稍后重试"),
                title=tr("账号配置同步失败"),
                position=InfoBarPosition.TOP,
                duration=5000,
                parent=self,
            )

    @staticmethod
    def _binding_blocked_state(window):
        model = getattr(window, "accountModel", None)
        if model is None:
            return False
        fn = getattr(model, "binding_blocked", None)
        return fn() is True if callable(fn) else False

    @staticmethod
    def _game_launch_in_progress(window):
        if getattr(window, "_starting_game", False) is True:
            return True
        thread = getattr(window, "game_launch_thread", None)
        if thread is None:
            return False
        is_running = getattr(thread, "isRunning", None)
        if callable(is_running):
            running = is_running()
            if isinstance(running, bool):
                return running
        return getattr(window, "_game_launch_active", False) is True

    @staticmethod
    def _sync_start_game_button(window):
        nav = getattr(window, "navigationInterface", None)
        start_game = nav.widget('startGameButton') if nav is not None else None
        if start_game is not None:
            enabled = not (
                getattr(window, "_desktop_twin_hosting", False) is True
                or MainWindow._binding_blocked_state(window)
                or MainWindow._game_launch_in_progress(window)
            )
            start_game.setEnabled(enabled)

    def _onGameLaunchThreadFinished(self):
        self._game_launch_active = False
        MainWindow._sync_start_game_button(self)

    def _syncAccountBindingUi(self):
        if self._desktop_twin_hosting:
            if self._account_binding_notice is not None:
                self._account_binding_notice.setVisible(False)
            MainWindow._sync_start_game_button(self)
            return
        blocked = self.accountModel.binding_blocked()
        if not blocked:
            self._stopAccountBindingRetry(reset_exhausted=True)
        elif (
            not self._retrying_account_binding
            and not self._account_binding_retry_timer.isActive()
            and not self._account_binding_retry_exhausted
        ):
            self._startAccountBindingRetry()
        if hasattr(self, 'accountNavCard'):
            self.accountNavCard.setDisabled(blocked)
        for page in (self.builtPage('taskInterface'), self.builtPage('specialInterface'),
                     getattr(self, 'accountsInterface', None)):
            if page is not None:
                page.setDisabled(blocked)
        MainWindow._sync_start_game_button(self)
        if hasattr(self, '_tray_actions'):
            for action in self._tray_actions[1:3]:
                action.setDisabled(blocked)
        notice = self._ensureAccountBindingNotice() if blocked else self._account_binding_notice
        if notice is not None:
            notice.setVisible(blocked)
        if blocked:
            self._refreshAccountBindingNotice()

    def _refreshDesktopTwinIndicators(self):
        hosting = bool(self._desktop_twin_hosting)
        game_only = bool(self._desktop_twin_game_only_hosting)
        any_hosting = hosting or game_only
        if self._desktop_twin_tray_action is not None:
            self._desktop_twin_tray_action.setText(tr("桌面分身（运行中）") if any_hosting else tr("桌面分身"))
        if hasattr(self, 'tray_icon'):
            self.tray_icon.setToolTip(
                f"{self._assistant_name()}\n{tr('桌面分身运行中')}" if any_hosting else self._assistant_name())
            fit_menu_width(self.tray_icon.contextMenu())
        notice = self._desktop_twin_notice
        if notice is not None:
            if hosting:
                notice.setTitle(tr("桌面分身运行中"))
                notice.setContent(tr("任务、定时和设置已交给分身内的小助手。为避免冲突，主界面暂停操作，注销分身后自动恢复。"))
            else:
                notice.setTitle(tr("桌面分身运行中（单游戏窗口）"))
                notice.setContent(tr("任务和「启动游戏」将自动控制分身中的游戏窗口，主界面其他功能不受影响。"))
            notice.openButton.setText(tr("打开分身窗口"))
        self._refreshAccountBindingNotice()

    def _on_ui_language_changed(self, lang_code: str):
        """合并连续选择；等下拉菜单退出回调后再刷新，不主动导航。"""
        self._pending_ui_language = lang_code
        self._language_change_timer.start(0)

    def _can_replace_settings(self):
        # 导航动画保存的是页面索引，运行期间不能增删页面。
        # 模态编辑和 QQ 绑定回调也必须结束，避免丢失编辑或销毁运行中的 QThread。
        return not (
            self._navigation_animation_running
            or QApplication.activeModalWidget()
            or QApplication.activePopupWidget()
            or getattr(getattr(self, 'notifyModel', None), 'binding_pending', False)
            or any(thread.isRunning() for thread in self.settingInterface.findChildren(QThread))
        )

    def _replace_settings_interface(self, replacement, state):
        """新页面已成功构建后才替换旧页，期间不发出导航事件。"""
        old = self.settingInterface
        was_current = self.stackedWidget.currentWidget() is old
        replacement.setProperty('isStackedTransparent', False)
        replacement.resize(old.size())
        replacement.setDisabled(self._desktop_twin_hosting)
        animation_enabled = self.stackedWidget.isAnimationEnabled()
        try:
            with QSignalBlocker(self.stackedWidget):
                self.stackedWidget.setAnimationEnabled(False)
                self.stackedWidget.addWidget(replacement)
                try:
                    if was_current:
                        # 绕过 Fluent 的 switchTo，它会清零滚动位置。
                        self.stackedWidget.view.setCurrentWidget(replacement)
                    replacement.restoreViewState(state)
                except Exception:
                    if was_current:
                        self.stackedWidget.view.setCurrentWidget(old)
                    self.stackedWidget.removeWidget(replacement)
                    raise
                self.stackedWidget.removeWidget(old)
                self.settingInterface = replacement
            self._updateStackedBackground()
        finally:
            self.stackedWidget.setAnimationEnabled(animation_enabled)
        old.hide()
        old.deleteLater()

    def _retranslate_persistent_interfaces(self):
        for interface in (self.homeInterface, self.toolsInterface, self.workflowInterface):
            position = interface.verticalScrollBar().value()
            interface.retranslateUi()
            interface.verticalScrollBar().setValue(position)
        # 帮助页按小节保存和恢复阅读位置：换语言后文档长度不同，不能沿用像素位置。
        self.runController.retranslateOverlay()
        self.accountModel.refresh()
        self.runHistory.refresh()
        self.logInterface.retranslateUi()
        self.helpInterface.retranslateUi()
        # 抽卡记录页的页头固定，统计和明细各自滚动、保留位置。
        self.warpInterface.retranslateUi()
        labels = {
            'homeInterface': tr('总览'), 'taskInterface': tr('任务'), 'specialInterface': tr('专项任务'),
            'helpInterface': tr('帮助'),
            'warpInterface': tr('抽卡记录'), 'toolsInterface': tr('工具箱'),
            'workflowInterface': tr('流程编排'), 'logInterface': tr('运行'),
            'settingInterface': tr('设置'), 'startGameButton': tr('启动游戏'), 'avatar': tr('赞赏'),
        }
        for route, text in labels.items():
            item = self.navigationInterface.widget(route)
            item.setText(text)
            item.setToolTip(text)
        self.sidebar.retranslateUi()
        self.searchBox.setText(tr('搜索功能、设置、帮助'))
        self.searchBox.setToolTip(tr('搜索（Ctrl+K）'))
        if self._search_popup is not None:
            self._search_popup.retranslateUi()
        task = self.builtPage('taskInterface')
        if task is not None:
            task.rebuild()
        special = self.builtPage('specialInterface')
        if special is not None:
            special.rebuild()
        self.accountsInterface.retranslateUi()
        for action, text in zip(self._tray_actions, [tr('显示主界面'), tr('完整运行'), tr('设置'), tr('退出')]):
            action.setText(text)
        self._refreshDesktopTwinIndicators()
        self._refreshWindowTitleBar()

    def _reinstall_fluent_translator(self, lang_code: str):
        """重新安装 FluentTranslator 以使 Qt 内置组件翻译同步更新"""
        from app.common.translator import create_fluent_translator
        app = QApplication.instance()
        if hasattr(self, '_fluent_translator') and self._fluent_translator:
            try:
                app.removeTranslator(self._fluent_translator)
            except Exception:
                pass
        self._fluent_translator = create_fluent_translator(lang_code)
        app.installTranslator(self._fluent_translator)

    def _rebuild_interfaces_for_language(self):
        """状态型页面原位翻译；设置页先构建，再在原位置无动画替换。"""
        if self._pending_ui_language is None:
            return
        if not self._can_replace_settings():
            self._language_change_timer.start(100)
            return

        from module.localization import load_language, detect_lang, get_current_language
        lang_code = self._pending_ui_language
        self._pending_ui_language = None
        previous_lang = get_current_language()
        previous_setting = cfg.get_value('ui_language', 'auto')
        replacement = None
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            if lang_code != previous_setting:
                cfg.set_value('ui_language', lang_code)
            actual_lang = detect_lang() if lang_code == 'auto' else lang_code
            cfg.ui_language_now = actual_lang
            load_language(actual_lang)
            self._reinstall_fluent_translator(actual_lang)
            state = self.settingInterface.captureViewState()
            # 不提前移除旧页，也不调用 processEvents：构造失败时旧页仍完整可用，
            # 任务/热键/配置回调不会在半替换状态下重入。
            replacement = SettingInterface(self)
            self._retranslate_persistent_interfaces()
            self.refreshBackendTasks()
            self._replace_settings_interface(replacement, state)
            replacement = None
            self._prewarm_failed.clear()
            self._schedulePrewarm(self.PREWARM_INITIAL_DELAY_MS)
            if (cfg._readonly or cfg.writes_suspended) and lang_code != previous_setting:
                show_notice(NoticeEvent.PARTIAL.level, tr("配置写入已暂停，请恢复后再保存。"),
                            title=tr("已切换界面语言"), position=InfoBarPosition.TOP, duration=5000, parent=self)
            else:
                show_notice(NoticeEvent.COMPLETED.level, "", title=tr("已切换界面语言"),
                            position=InfoBarPosition.TOP, duration=1500, parent=self)
        except Exception as e:
            # 原位回滚运行时语言、持久配置及旧页面的选择，允许重选同一语言。
            cfg.ui_language_now = previous_lang
            load_language(previous_lang)
            import traceback
            log.error(f'切换界面语言失败: {e}\n{traceback.format_exc()}')
            try:
                if cfg.get_value('ui_language', 'auto') != previous_setting:
                    cfg.set_value('ui_language', previous_setting)
            except Exception:
                log.error(f'还原界面语言配置失败\n{traceback.format_exc()}')
            combo = self.settingInterface.languageCard.comboBox
            with QSignalBlocker(combo):
                combo.setCurrentIndex(combo.findData(previous_setting))
            try:
                self._reinstall_fluent_translator(previous_lang)
                self._retranslate_persistent_interfaces()
            except Exception:
                log.error(f'还原界面文案失败\n{traceback.format_exc()}')
            show_notice(NoticeEvent.FAILED.level, str(e), title=tr('语言切换失败'),
                        position=InfoBarPosition.TOP, duration=3000, parent=self)
        finally:
            if replacement is not None:
                replacement.hide()
                replacement.deleteLater()
            QApplication.restoreOverrideCursor()

    def _cancelTaskExit(self):
        self._task_exit_timer.stop()
        self._task_exit_pending = False
        self._task_exit_requested_by_cli = False

    def _onTaskFinished(self, exit_code):
        """仅在整次运行全部成功、没有需要保留的后台工作时关闭助手。"""
        self._cancelTaskExit()
        requested_by_cli = bool(self.exit_on_complete and self.startup_task)
        self.exit_on_complete = False
        if exit_code != 0 or self.runController._finish_skipped:
            return
        if not requested_by_cli and not cfg.get_value('exit_app_after_success', False):
            return
        reason = self.runController.autoCloseBlockReason(preserve_schedule=not requested_by_cli)
        if reason:
            self.runController.appendLog(f"本次不自动关闭助手：{reason}。\n")
            return
        self._task_exit_requested_by_cli = requested_by_cli
        self._task_exit_pending = True
        self.runController.appendLog("全部任务已成功完成，5 秒后关闭助手；启动新任务可取消。\n")
        self._task_exit_timer.start(self.TASK_EXIT_DELAY_MS)
        self.runController.changed.emit()

    def _quitAfterTask(self):
        # stop() 不能撤回已经排队的回调，因此还需检查请求是否仍有效。
        if not self._task_exit_pending:
            return
        requested_by_cli = self._task_exit_requested_by_cli
        self._cancelTaskExit()
        if not requested_by_cli and not cfg.get_value('exit_app_after_success', False):
            return
        reason = self.runController.autoCloseBlockReason(preserve_schedule=not requested_by_cli)
        if reason:
            self.runController.appendLog(f"已取消自动关闭助手：{reason}。\n")
            return
        self.quitApp()

    def quitApp(self):
        """退出应用程序"""
        self._do_quit()

    def _saveWindowState(self):
        """保存侧栏开合状态，并按窗口记忆设置一并保存窗口几何。"""
        try:
            is_maximized = self.isMaximized()
            log.debug(f"[config-save] 保存窗口状态开始: maximized={is_maximized}")

            values = {'window_sidebar_width': self.sidebar.targetWidth}
            if not self.isFullScreen():
                values['window_maximized'] = is_maximized
            geometry = self.sidebar.settledGeometry()
            if geometry is not None:
                window_memory = cfg.get_value('window_memory', 'size')
                if window_memory in ('size', 'size_and_position'):
                    # 动画中退出也保存按钮选择的最终档位与对应的窗口边界。
                    values['window_width'] = geometry.width()
                    values['window_height'] = geometry.height()
                if window_memory in ('position', 'size_and_position'):
                    values['window_x'] = geometry.x()
                    values['window_y'] = geometry.y()
            # 批量一次落盘：逐项 set_value 会保存多次，放大与更新器并发写的冲突窗口
            cfg.set_values(values)
            log.debug("[config-save] 保存窗口状态完成")
        except Exception as e:
            import traceback
            log.error(f"[config-save] 保存窗口状态失败: {e}\n{traceback.format_exc()}")

    def _on_config_file_changed(self):
        """重新加载配置文件并刷新界面"""
        if self._desktop_twin_hosting:
            return
        replacement = None
        try:
            if self._setup_dialog is not None:
                # 向导继续显示已编辑的草稿，侧栏和其他页的卡片照常接收配置变化。
                self._config_reload_timer.stop()
                self._reload_after_setup = True
                cfg._load_config(None, save=False)
                self.accountModel.refresh()
                return
            if not self._can_replace_settings() or self._pending_ui_language is not None:
                self._config_reload_timer.start(100)
                return
            self._config_reload_timer.stop()

            # 重新加载配置
            log.info("[config-watch] 重新加载配置文件并刷新界面")
            loaded = cfg._load_config(None, save=False)
            self.accountModel.refresh()
            self.homeInterface.model.request_refresh()
            evernight = self._load_evernight_selection()
            self._apply_ui_theme(evernight)
            holiday_clock().refresh()

            # 重新初始化通知器
            try:
                from module.notification import init_notifiers
                init_notifiers()
            except Exception:
                pass

            # 更新日志界面的热键与日志悬浮窗开关
            if hasattr(self, 'runController'):
                self.runController.reloadConfigState()

            state = self.settingInterface.captureViewState()
            replacement = SettingInterface(self)
            task = self.builtPage('taskInterface')
            if task is not None:
                task.rebuild()
            special = self.builtPage('specialInterface')
            if special is not None:
                special.rebuild()
            self._replace_settings_interface(replacement, state)
            replacement = None
            self._prewarm_failed.clear()
            self._schedulePrewarm(self.PREWARM_INITIAL_DELAY_MS)
            if self._search_popup is not None and self._search_popup.isVisible():
                self._search_popup.open(self._search_popup.input.text())
            if display_connection(cfg) != self._backend_connection:
                self.refreshBackendTasks()

            # 只有在窗口可见时才显示提示
            if self.isVisible():
                if not loaded:
                    show_notice(NoticeEvent.FAILED.level, tr("未能读取新配置，继续使用当前设置。请检查配置文件。"),
                                position=InfoBarPosition.TOP, duration=5000, parent=self)
                elif cfg.get_value('ui_theme') == 'evernight' and not evernight:
                    show_notice(NoticeEvent.DEGRADED.level, tr("无法加载长夜主题，已改为跟随系统。"),
                                title=tr('配置已更新'), position=InfoBarPosition.TOP, duration=5000, parent=self)
                else:
                    show_notice(NoticeEvent.COMPLETED.level, tr("检测到配置文件变化，已自动重新加载"),
                                title=tr('配置已更新'), position=InfoBarPosition.TOP, duration=2000, parent=self)
        except Exception as e:
            # 只有在窗口可见时才显示提示
            if self.isVisible():
                show_notice(NoticeEvent.FAILED.level, str(e), title=tr('配置加载失败'),
                            position=InfoBarPosition.TOP, duration=3000, parent=self)
        finally:
            if replacement is not None:
                replacement.hide()
                replacement.deleteLater()

    def _stopThemeListener(self):
        """停止主题监听线程"""
        if hasattr(self, 'themeListener') and self.themeListener:
            self.themeListener.stop()
            self.themeListener = None

    def _stopRunningTask(self):
        if hasattr(self, "runController"):
            self.runController.stopOwnedTasksOnExit()

    def _do_quit(self, e=None):
        """执行退出前的清理并退出程序
        e: 可选的 QCloseEvent，用于调用 e.accept()
        """
        if self._quitting:
            if e is not None:
                e.accept()
            return
        close_twin = getattr(self.builtPage('toolsInterface'), "closeDesktopTwin", None)
        if close_twin and not close_twin():
            if e is not None:
                e.ignore()
            return
        # 保存窗口和清理任务期间会处理 Qt 事件，先停止定时器并拦住已排队的回调。
        self._quitting = True
        self._startup_checks_timer.stop()
        self._prewarm_timer.stop()
        self._account_binding_retry_timer.stop()
        for check in self.findChildren(NetworkCheckThread):
            check.cancelAndWait()
        self._cancelTaskExit()
        # 保存窗口尺寸和最大化状态
        log.info(f"[config-save] 主程序退出，保存窗口状态 PID={os.getpid()}（更新期间此处会与更新器并发写配置）")
        self._saveWindowState()

        try:
            self.hide()
            self.tray_icon.hide()
            QApplication.processEvents()
        except Exception:
            pass

        # 停止运行任务和主题监听
        self._stopRunningTask()
        self._stopThemeListener()

        # 可选地清理日志界面资源
        if hasattr(self, 'runController'):
            try:
                self.runController.cleanup()
            except Exception:
                pass

        # 如果传入了事件，接受它
        if e is not None:
            try:
                e.accept()
            except Exception:
                pass

        # 使用 QApplication.exit(0) 直接结束事件循环，避免 macOS 上 QApplication.quit()
        # 经 QCocoaIntegration::quit() 调用 [NSApp terminate:nil] 在 closeEvent 内重入，
        # 触发 AppKit 直接执行 C exit(0) 跳过 Python 清理并在 Shiboken 析构时崩溃。
        QApplication.exit(0)

    def closeEvent(self, e):
        """关闭窗口时根据配置执行对应操作"""
        from .card.messagebox_custom import MessageBoxCloseWindow

        close_action = cfg.get_value('close_window_action', 'ask')

        if close_action == 'ask':
            # 弹出询问对话框
            dialog = MessageBoxCloseWindow(self)
            dialog.exec()

            if dialog.action == 'minimize':
                # 最小化到托盘
                e.ignore()
                self.hide()
                self.tray_icon.showMessage(
                    'March7th Assistant',
                    tr('程序已最小化到托盘'),
                    QSystemTrayIcon.Information,
                    2000
                )
                # 若用户选择记住，则刷新设置界面以同步显示
                try:
                    if dialog.rememberCheckBox.isChecked():
                        self._on_config_file_changed()
                except Exception:
                    pass
            elif dialog.action == 'close':
                # 关闭程序
                self._do_quit(e)
            else:
                # 用户取消操作（例如点击了 X 按钮）
                e.ignore()
        elif close_action == 'minimize':
            # 直接最小化到托盘
            e.ignore()
            self.hide()
            # self.tray_icon.showMessage(
            #     'March7th Assistant',
            #     '程序已最小化到托盘',
            #     QSystemTrayIcon.Information,
            #     2000
            # )
        elif close_action == 'close':
            # 直接关闭程序
            self._do_quit(e)
        else:
            # 默认行为：最小化到托盘
            e.ignore()
            self.hide()
            self.tray_icon.showMessage(
                'March7th Assistant',
                tr('程序已最小化到托盘'),
                QSystemTrayIcon.Information,
                2000
            )

    def startGame(self):
        if self._desktop_twin_hosting:
            return
        if MainWindow._game_launch_in_progress(self):
            return
        if MainWindow._binding_blocked_state(self) and not self.accountModel.refresh(require_sync=True):
            show_notice(NoticeLevel.WARNING, tr("读取最新账号配置失败，已暂停账号相关编辑和任务启动，请稍后重试"),
                        title=tr("现在无法运行"), position=InfoBarPosition.TOP, duration=5000, parent=self)
            return
        twin_hosting = getattr(self, "_desktop_twin_game_only_hosting", False) is True
        twin_session = getattr(self, "_desktop_twin_session", None) if twin_hosting else None
        if twin_hosting and twin_session is None:
            show_notice(NoticeLevel.WARNING, tr("桌面分身尚未连接或已断开，请先完成连接后再运行"),
                        title=tr("现在无法运行"), position=InfoBarPosition.TOP, duration=5000, parent=self)
            return
        if twin_session is not None:
            from utils.desktop_twin import desktop_twin_selected_account, launch_game_in_session
            account = desktop_twin_selected_account(self.accountModel, twin_active=True)
            launch_path = None
            if account:
                from utils.registry import gameaccount
                path = account.game_path or cfg.game_path
                if gameaccount.server_for_path(path) != account.server:
                    show_notice(NoticeLevel.WARNING, tr("请为这个账号设置同一服务器的游戏路径"),
                                title=tr("现在无法运行"), duration=5000, parent=self)
                    return
                launch_path = path
                if str(gameaccount.gamereg_uid(path)) != account.uid:
                    if account.switch_method == "game":
                        show_notice(NoticeLevel.INFO, tr("这个账号在游戏登录框里切换，请在游戏里登出后选择它"),
                                    title=tr("切换账号"), position=InfoBarPosition.TOP, duration=5000, parent=self)
                    else:
                        outcome = self.accountModel.prepare_login(account.uid, after=self.startGame)
                        if not outcome.ok:
                            show_notice(NoticeLevel.WARNING, outcome.text, title=tr("现在无法运行"), duration=5000, parent=self)
                        return
            try:
                launched = launch_game_in_session(
                    twin_session, cfg, game_path=launch_path,
                    uid=account.uid if account else None, logger=log,
                )
            except Exception as error:
                show_notice(NoticeLevel.WARNING, str(error), title=tr("现在无法运行"),
                            position=InfoBarPosition.TOP, duration=5000, parent=self)
                return
            if launched:
                QTimer.singleShot(15000, self, self._restoreDesktopTwinDisplay)
                show_notice(NoticeEvent.COMPLETED.level, "", title=tr('启动成功(＾∀＾●)'),
                            position=InfoBarPosition.TOP, duration=2000, parent=self)
            else:
                show_notice(NoticeLevel.INFO, tr('无需重复启动游戏'), title=tr('游戏已在运行'),
                            position=InfoBarPosition.TOP, duration=5000, parent=self)
            return
        connection = display_connection(cfg)
        if connection.error:
            show_notice(NoticeLevel.WARNING, connection.error, title=tr("现在无法运行"),
                        position=InfoBarPosition.TOP, duration=5000, parent=self)
            return
        if connection.control_backend == "adb":
            # 设备会话属于任务进程，在界面进程里启动游戏会一直占着设备端服务。
            show_notice(
                NoticeLevel.INFO, tr('运行任务时会自动在设备上启动游戏'),
                title=tr('Android 设备不需要单独启动游戏'), position=InfoBarPosition.TOP, duration=5000, parent=self,
            )
            return
        if connection.control_backend == "playcover":
            # 任务进程会自己连接游戏，界面进程不占用 MaaTools 连接。
            show_notice(
                NoticeLevel.INFO, tr('运行任务时会自动在后台启动游戏，也可以直接在 PlayCover 中打开'),
                title=tr('PlayCover 不需要单独启动游戏'), position=InfoBarPosition.TOP, duration=5000, parent=self,
            )
            return
        self._starting_game = True
        MainWindow._sync_start_game_button(self)
        started = False
        try:
            game = get_game_controller()
            if game.is_game_running():
                show_notice(NoticeLevel.INFO, tr('无需重复启动游戏'), title=tr('游戏已在运行'),
                            position=InfoBarPosition.TOP, duration=5000, parent=self)
                return
            account = self.accountModel.editing()
            launch_path = None
            if account and connection.control_backend == "local":
                from copy import copy
                from utils.registry import gameaccount
                path = account.game_path or cfg.game_path
                if gameaccount.server_for_path(path) != account.server:
                    show_notice(NoticeLevel.WARNING, tr("请为这个账号设置同一服务器的游戏路径"),
                                title=tr("现在无法运行"), duration=5000, parent=self)
                    return
                game = copy(game)
                game.game_path = path
                launch_path = path
                if str(gameaccount.gamereg_uid(path)) != account.uid:
                    if account.switch_method == "game":
                        show_notice(NoticeLevel.INFO, tr("这个账号在游戏登录框里切换，请在游戏里登出后选择它"),
                                    title=tr("切换账号"), position=InfoBarPosition.TOP, duration=5000, parent=self)
                    else:
                        outcome = self.accountModel.prepare_login(account.uid, after=self.startGame)
                        if not outcome.ok:
                            show_notice(NoticeLevel.WARNING, outcome.text, title=tr("现在无法运行"), duration=5000, parent=self)
                        return
            progress = None
            if cfg.cloud_game_enable and cfg.browser_type == "integrated" and not game.is_integrated_browser_downloaded():
                progress = show_notice(
                    NoticeEvent.IN_PROGRESS.level, tr("下载成功后，将自动启动云·星穹铁道"),
                    title=tr('正在下载内置浏览器(ง •̀_•́)ง'), position=InfoBarPosition.TOP, duration=10000, parent=self,
                )
            elif cfg.cloud_game_enable:
                progress = show_notice(NoticeEvent.IN_PROGRESS.level, "", title=tr('正在启动游戏(❁´◡`❁)'),
                                       position=InfoBarPosition.TOP, duration=5000, parent=self)
            else:
                from tasks.game.starrailcontroller import StarRailController
                starrail = StarRailController(cfg=cfg, logger=log)
                if launch_path:
                    starrail.game_path = os.path.normpath(launch_path)
                if in_desktop_twin():
                    from utils.desktop_twin import DesktopTwinError, check_game_config
                    from utils.windows_session import process_session_id
                    try:
                        check_game_config(cfg, process_session_id(), game_path=starrail.game_path)
                    except DesktopTwinError as error:
                        show_notice(NoticeLevel.WARNING, str(error), title=tr("现在无法运行"),
                                    position=InfoBarPosition.TOP, duration=5000, parent=self)
                        return
                if game_option_enabled(cfg, "auto_battle_detect_enable"):
                    starrail.change_auto_battle(True, uid=account.uid if account else None)

            thread = GameLaunchThread(game, cfg)
            self.game_launch_thread = thread
            if progress is not None:
                # 快速返回时及时撤下进度提示。提示已被关闭或自动销毁时，Qt 会断开连接。
                thread.finished.connect(progress.close)
            if isinstance(self, MainWindow):
                thread.finished.connect(self._onGameLaunchThreadFinished)
            thread.finished_signal.connect(self.on_game_launched)
            self._game_launch_active = True
            thread.start()
            started = True
        finally:
            self._starting_game = False
            if not started:
                self._game_launch_active = False
                MainWindow._sync_start_game_button(self)

    def on_game_launched(self, result):
        if result == GameStartStatus.SUCCESS:
            show_notice(NoticeEvent.COMPLETED.level, "", title=tr('启动成功(＾∀＾●)'),
                        position=InfoBarPosition.TOP, duration=2000, parent=self)
        else:
            if result == GameStartStatus.BROWSER_DOWNLOAD_FAIL:
                title, text = tr('浏览器或驱动下载失败 (╥╯﹏╰╥)'), tr("请检查网络连接是否正常")
            elif result == GameStartStatus.BROWSER_LAUNCH_FAIL:
                title, text = tr('云游戏启动失败(╥╯﹏╰╥)'), tr("请检查所选浏览器是否存在，网络连接是否正常")
            elif result == GameStartStatus.LOCAL_LAUNCH_FAIL:
                title = tr("启动失败")
                if self.game_launch_thread.local_path_missing:
                    text = tr("请在「设置 → 运行方式 → 游戏路径」中选择正确的游戏文件")
                else:
                    text = tr("请检查日志后重试")
            else:
                title, text = tr('启动失败'), str(self.game_launch_thread.error_msg)
            show_notice(NoticeEvent.FAILED.level, text, title=title,
                        position=InfoBarPosition.TOP, duration=5000, parent=self)
        MainWindow._sync_start_game_button(self)
