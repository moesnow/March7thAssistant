import os
import sys
from utils.paths import gui_executable_path, init_process_paths, is_macos_app_bundle
# 将当前工作目录设置为程序所在的目录，确保无论从哪里执行，其工作目录都正确设置为程序本身的位置，避免路径错误。
init_process_paths(__file__)

import ctypes
import argparse
from utils.console import connect_launcher_console, ensure_utf8_output
from utils.dpi import configure_dpi_awareness
from utils.tasks import AVAILABLE_TASKS


ensure_utf8_output()
configure_dpi_awareness()


class LauncherArgumentParser(argparse.ArgumentParser):
    # argparse 会在 parse_args 返回前直接输出帮助或参数错误。
    def print_help(self, file=None):
        connect_launcher_console()
        super().print_help(file)

    def error(self, message):
        connect_launcher_console()
        super().error(message)


def filter_launcher_argv(argv=None):
    """过滤 macOS LaunchServices 启动 .app 时可能传入的 -psn_* 参数。"""
    raw = list(sys.argv[1:] if argv is None else argv)
    if sys.platform == "darwin":
        return [arg for arg in raw if not arg.startswith("-psn_")]
    return raw


def _launcher_example_command() -> str:
    if is_macos_app_bundle():
        return f'"{gui_executable_path()}"'
    if getattr(sys, "frozen", False) and sys.platform != "win32":
        name = os.path.basename(sys.executable)
        return f'"{name}"' if " " in name else name
    if sys.platform != "win32":
        return "python app.py"
    return "March7th Launcher.exe"


def parse_args(argv=None):
    """解析命令行参数"""
    parser = LauncherArgumentParser(
        prog='March7th Assistant' if is_macos_app_bundle() else 'March7th Launcher',
        description='三月七小助手 - 崩坏：星穹铁道自动化工具',
        epilog='更多信息请访问: https://m7a.top',
        add_help=False
    )

    # 位置参数组
    positional = parser.add_argument_group('位置参数')
    positional.add_argument(
        'task',
        nargs='?',
        choices=list(AVAILABLE_TASKS.keys()),
        metavar='TASK',
        help='要执行的任务名称（可选，不指定则仅启动图形界面）'
    )

    # 可选参数组
    optional = parser.add_argument_group('可选参数')
    optional.add_argument(
        '-h', '--help',
        action='help',
        help='显示此帮助信息并退出'
    )
    optional.add_argument(
        '-l', '--list',
        action='store_true',
        help='列出所有可用的任务'
    )
    optional.add_argument(
        '-e', '--exit',
        action='store_true',
        help='任务正常完成后自动退出程序（需配合 TASK 参数使用）'
    )
    optional.add_argument(
        "-S", "--no-silent",
        action="store_true",
        help="在终端显示启动日志和错误（仅 Windows）"
    )
    optional.add_argument(
        "--start-minimized-to-tray",
        action="store_true",
        help="启动后最小化到托盘"
    )
    optional.add_argument(
        "--autostart",
        action="store_true",
        help="开机自启入口（由启动项自动传入，按配置决定是否打开图形界面及自动执行的任务）"
    )
    optional.add_argument("--desktop-twin-session", nargs=4, help=argparse.SUPPRESS)

    optional.add_argument("--data-dir", help="指定数据文件夹（直接使用，不迁移）")
    optional.add_argument("--data-session", help=argparse.SUPPRESS)
    if sys.platform == "win32":
        # 仅透传 Windows 字体引擎选项，不放开任意 Qt 插件或未知启动参数。
        optional.add_argument(
            "-platform", action="append", help=argparse.SUPPRESS,
            choices=("windows", "windows:fontengine=directwrite", "windows:fontengine=gdi"),
        )
    launcher_argv = filter_launcher_argv(argv)
    args = parser.parse_args(launcher_argv)
    if sys.platform == "win32" and args.platform:
        # argparse 还会接受 -plat 等缩写，Qt 却只识别完整选项。
        if len(args.platform) != 1 or not any(arg.partition("=")[0] == "-platform" for arg in launcher_argv):
            parser.error("请只指定一次完整的 -platform 参数")
    if args.no_silent or args.list:
        connect_launcher_console(create=args.no_silent)
    if args.desktop_twin_session and (sys.platform != "win32" or args.task or args.autostart):
        parser.error("桌面分身入口只用于打开分身内的小助手界面")

    # 旧更新器可能传入只读角色；操作入口在加载配置前清除，查询入口保留。
    if not args.list:
        os.environ.pop("MARCH7TH_CONFIG_READONLY", None)

    # 处理 --list 参数
    if args.list:
        from utils.data_migration import initialize
        # 初始化先识别继承的只读角色。普通启动仍遵循平台的首次迁移策略。
        initialize(override=args.data_dir, session=args.data_session)
        os.environ["MARCH7TH_CONFIG_READONLY"] = "1"
        from module.localization import load_language
        from utils.tasks import task_display_names, tasks_for_listing

        load_language()
        print("\n可用的任务列表:")
        print("-" * 40)
        for task_id, task_name in task_display_names(tasks_for_listing()).items():
            print(f"  {task_id:<20} {task_name}")
        print("-" * 40)
        launcher_cmd = _launcher_example_command()
        print("\n使用示例:")
        print(f"  启动图形界面:           {launcher_cmd}")
        print(f"  启动并执行完整运行:     {launcher_cmd} main")
        print(f"  启动并执行每日实训:     {launcher_cmd} daily")
        sys.exit(0)

    return args


# 解析命令行参数（在请求管理员权限之前）
args = parse_args()

_desktop_twin_context = None
os.environ.pop("MARCH7TH_DESKTOP_TWIN", None)
if args.desktop_twin_session:
    from utils.desktop_twin import SESSION_ENV, SessionContext
    from utils.desktop_twin_diagnostics import record_startup_error

    try:
        _desktop_twin_context = SessionContext.from_args(args.desktop_twin_session)
        _desktop_twin_context.check()
    except Exception as error:
        record_startup_error(args, "校验分身启动会话", error)
        print(f"桌面分身校验失败：{error}", flush=True)
        sys.exit(1)
    os.environ[SESSION_ENV] = " ".join(_desktop_twin_context.as_args())

if args.autostart and sys.platform == "win32":
    from utils.desktop_twin import connection_reserved

    # 子会话登录也可能触发 Windows 登录任务，只保留已有主界面。
    if connection_reserved():
        sys.exit(0)

# 源码通过 python.exe 启动时沿用原有的隐藏行为；打包版默认没有控制台。
if sys.platform == 'win32' and not getattr(sys, 'frozen', False) and not args.no_silent:
    hwnd = ctypes.windll.kernel32.GetConsoleWindow()
    if hwnd:
        ctypes.windll.user32.ShowWindow(hwnd, 0)

if sys.platform == 'win32':
    from utils.admin import is_user_admin, run_as_admin
    if not is_user_admin():
        if _desktop_twin_context:
            record_startup_error(args, "分身启动缺少管理员权限")
            print("桌面分身中的小助手需要管理员权限", flush=True)
            sys.exit(1)
        try:
            run_as_admin()
            sys.exit(0)
        except Exception:
            sys.exit(1)


from utils import data_migration
data_migration.initialize(override=args.data_dir, session=args.data_session)

# 控制台已隐藏，崩溃信息写入 logs/crash.log，否则闪退时什么都留不下
from utils.crash_log import enable_crash_log, record_crash
enable_crash_log()

# 开机自启：按配置决定是否打开图形界面，以及启动后自动执行的任务
_autostart_gui_task = None
_autostart_minimized = False
if args.autostart:
    try:
        from module.config import cfg as _autostart_cfg
        if not _autostart_cfg.get_value("autostart_open_gui", True):
            # 不打开图形界面：交由命令行版在命令行窗口中执行所选任务（与手动运行一致）
            from utils.autostart import launch_headless_task
            launch_headless_task(_autostart_cfg.get_value("autostart_headless_task") or "main")
            sys.exit(0)
        _autostart_gui_task = _autostart_cfg.get_value("autostart_gui_task") or None
        _autostart_minimized = bool(_autostart_cfg.get_value("autostart_minimize", False))
    except Exception:
        pass

from PySide6.QtCore import Qt, QLocale, QTimer, qInstallMessageHandler, QtMsgType
from PySide6.QtWidgets import QApplication
from app.common.application import (
    configure_application_fonts,
    create_application,
    desktop_platform_arguments,
    install_macos_dock_activate_filter,
)
from PySide6.QtNetwork import QLocalServer
from app.common.local_instance import notify_existing_instance
import json
from contextlib import redirect_stdout
with redirect_stdout(None):
    from qfluentwidgets import FluentTranslator


# 自定义消息处理器，过滤掉特定的 Qt 警告
def qt_message_handler(mode, context, message):
    # SwitchButton 组件在某些环境下会触发以下警告，暂时忽略：
    # QFont::setPointSize: Point size <= 0 (-1), must be greater than 0
    if "QFont::setPointSize: Point size <= 0" in message:
        return  # 忽略这个警告
    # 其他消息正常输出
    if mode == QtMsgType.QtWarningMsg:
        print(f"Qt Warning: {message}")
    elif mode == QtMsgType.QtCriticalMsg:
        print(f"Qt Critical: {message}")
    elif mode == QtMsgType.QtFatalMsg:
        print(f"Qt Fatal: {message}")
        record_crash(f"Qt Fatal: {message}")


qInstallMessageHandler(qt_message_handler)

# 单实例相关变量
_main_window = None
_pending_messages = []


def _handle_local_message(window, message):
    if message.get("action") == "quit-desktop-twin":
        if _desktop_twin_context:
            QTimer.singleShot(0, window.quitApp)
        return
    window.handle_external_activate(task=message.get("task"), exit_on_complete=message.get("exit", False))


def start_local_server(key):
    """启动 QLocalServer，接收其他实例消息并交给主窗口处理。"""
    try:
        try:
            QLocalServer.removeServer(key)
        except Exception:
            pass
        server = QLocalServer()
        if not server.listen(key):
            return None

        def _on_new_conn():
            conn = server.nextPendingConnection()
            if not conn:
                return

            def _read():
                try:
                    raw = bytes(conn.readAll())
                    if not raw:
                        return
                    try:
                        msg = json.loads(raw.decode('utf-8'))
                    except Exception:
                        # 兼容性：如果不是 JSON，则当作简单激活请求处理
                        msg = {'action': 'activate', 'raw': raw.decode('utf-8', errors='ignore')}

                    # 如果主窗口已就绪，直接调用处理方法，否则缓存起来等待主窗口创建
                    if _main_window is not None:
                        try:
                            _handle_local_message(_main_window, msg)
                        except Exception:
                            pass
                    else:
                        _pending_messages.append(msg)
                finally:
                    try:
                        conn.close()
                    except Exception:
                        pass

            conn.readyRead.connect(_read)
            conn.disconnected.connect(conn.deleteLater)
            if conn.bytesAvailable():
                _read()

        server.newConnection.connect(_on_new_conn)
        return server
    except Exception:
        return None


# 启用 DPI 缩放 (PySide6 默认启用高 DPI 缩放)
QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)


if __name__ == "__main__":
    # 设置应用属性，必须在创建 QApplication 之前调用
    QApplication.setAttribute(Qt.AA_DontCreateNativeWidgetSiblings)

    # 避免用户环境中已有的 Qt 环境变量干扰打包后的 Qt 插件加载
    if getattr(sys, 'frozen', False):
        for _qt_key in ('QT_PLUGIN_PATH', 'QT_QPA_PLATFORM_PLUGIN_PATH', 'QML2_IMPORT_PATH', 'QT_QPA_FONTDIR'):
            os.environ.pop(_qt_key, None)

    app = create_application(desktop_platform_arguments(sys.argv))

    # 单实例：尝试通知现有实例（若存在），若成功则退出；否则在本实例启动 server
    from utils.desktop_twin import connection_reserved, launcher_server_key
    from utils.windows_session import process_session_id

    _session_id = process_session_id() if sys.platform == "win32" else None
    _managed_session = _desktop_twin_context is not None or (
        _session_id is not None and connection_reserved(_session_id)
    )
    _key = launcher_server_key(_session_id if _managed_session else None)
    # 开机自启时把配置的任务一并转发给已有实例，保证任务照常执行
    _startup_task = args.task or _autostart_gui_task
    try:
        payload = json.dumps({'action': 'activate', 'task': _startup_task, 'exit': args.exit}).encode('utf-8')
    except Exception:
        payload = b'ACTIVATE'

    if notify_existing_instance(_key, payload):
        print("已有程序实例在运行，已将激活请求发送给它，退出当前实例。")
        sys.exit(0)
    if not _desktop_twin_context and _managed_session:
        print("请从桌面分身窗口打开小助手。", flush=True)
        sys.exit(1)
    if not _desktop_twin_context:
        _server = start_local_server(_key)

    configure_application_fonts(app)

    # 加载界面语言 / Load UI language
    translator = None
    try:
        from module.config import cfg
        from module.localization import load_language, detect_lang
        from app.common.translator import create_fluent_translator
        ui_language = cfg.get_value("ui_language", "zh_CN")

        if ui_language == "auto":
            ui_language = detect_lang()

        cfg.ui_language_now = ui_language

        # 创建翻译器实例，生命周期必须和 app 相同
        translator = create_fluent_translator(ui_language)

        load_language(ui_language)
    except Exception:
        pass  # 如果加载失败，使用默认中文

    if translator is None:
        translator = FluentTranslator(QLocale(QLocale.Language.Chinese, QLocale.Country.China))

    # 安装登记（含图形界面进程标识）：供 AI Agent / 脚本查找本机安装，并判断图形界面是否在运行
    if not _desktop_twin_context:
        try:
            from module.config import cfg
            from utils.install_registry import register_install
            register_install(cfg.version, gui_pid=os.getpid())
        except Exception:
            pass

        # AI 助手里已安装的 Skill 副本跟随小助手更新（仅打包版）。
        try:
            from utils.agent_skill import sync_installed_skills
            sync_installed_skills()
        except Exception:
            pass

    # 即使用户已关闭画质选项，也恢复上次崩溃留下的持久配置。
    from module.logger import log
    from utils.temporary_graphics import recover_temporary_graphics
    recover_temporary_graphics(log)

    app.installTranslator(translator)

    # 传递任务参数给主窗口
    if sys.platform == "win32":
        from module.config import cfg
        from module.accounts.layers import bind_desktop
        from module.accounts.store import AccountStore
        try:
            bind_desktop(cfg, AccountStore(role="ui"))
        except (OSError, ValueError) as error:
            import logging
            logging.getLogger("March7thAssistant").warning("账号设置暂时无法读取（%s）", type(error).__name__)

    from app.main_window import MainWindow
    w = MainWindow(
        task=_startup_task,
        exit_on_complete=args.exit,
        start_minimized_to_tray=args.start_minimized_to_tray or _autostart_minimized,
    )

    from app.data_settings import show_migration
    QTimer.singleShot(0, lambda: show_migration(w, data_migration.result))

    # 注册主窗口并处理启动期间收到的挂起消息
    _main_window = w
    _dock_activate_filter = install_macos_dock_activate_filter(app, lambda: _main_window)
    if _pending_messages:
        for msg in _pending_messages:
            try:
                _handle_local_message(w, msg)
            except Exception:
                pass
        _pending_messages.clear()

    if _desktop_twin_context:
        from utils.desktop_twin_diagnostics import record_error

        # 宿主通过此端点判断分身界面已经初始化完成。
        _server = start_local_server(_key)
        if _server is None:
            record_error("分身中的小助手无法启动本地通信服务")
            w.quitApp()
            sys.exit(1)
        from app.common.desktop_twin_log import TwinLogPublisher, log_server_key
        _log_publisher = TwinLogPublisher(
            log_server_key(_desktop_twin_context.session, _desktop_twin_context.host_pid), w.runController)
        _session_timer = QTimer(w, interval=1000)

        def check_desktop_twin_host():
            try:
                info = _desktop_twin_context.check(require_active=False)
            except Exception as error:
                record_error("分身中的小助手校验宿主和会话", error)
                _session_timer.stop()
                w.quitApp()
            else:
                if not info.active and w.runController._hasActiveStartedProcess():
                    w.runController.stopTask(user_initiated=False)

        _session_timer.timeout.connect(check_desktop_twin_host)
        _session_timer.start()

    sys.exit(app.exec())
