# coding:utf-8
import os
import sys


def ensure_utf8_output(streams=None) -> None:
    """把输出流切换到 UTF-8（无法编码的字符替换掉）。

    Windows 的控制台/管道可能把 stdout 绑定到 cp1252 等本地编码，
    打印中文警告会直接抛 UnicodeEncodeError（CI 曾因此挂掉）；
    本地 UTF-8 终端不复现，所以必须在程序入口统一兜底。
    """
    if streams is None:
        streams = (sys.stdout, sys.stderr)
    for stream in streams:
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def connect_launcher_console(*, create=False):
    """窗口版启动器按需连接调用方的终端，保留已有的管道和文件重定向。"""
    if sys.platform != "win32" or (sys.stdout is not None and sys.stderr is not None):
        return

    import ctypes
    kernel32 = ctypes.windll.kernel32
    if not kernel32.GetConsoleWindow() and not kernel32.AttachConsole(-1):  # ATTACH_PARENT_PROCESS
        # 从快捷方式显式要求 -S 时，调用方可能没有终端。
        if not create or not kernel32.AllocConsole():
            return

    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            try:
                stream = open("CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1)
            except OSError:
                continue
            setattr(sys, name, stream)


def minimize_console_window():
    """最小化当前控制台窗口且不抢焦点（仅 Windows，没有控制台窗口时不做任何事）。"""
    if sys.platform != "win32":
        return
    import ctypes
    from utils.admin import SW_SHOWMINNOACTIVE
    hwnd = ctypes.windll.kernel32.GetConsoleWindow()
    if hwnd:
        ctypes.windll.user32.ShowWindow(hwnd, SW_SHOWMINNOACTIVE)


def is_gui_started():
    """检查是否从图形界面启动"""
    # 宽容写法（与 config.py/build.py 的环境变量布尔解析同一风格）：
    # 兼容 "true"/"1"，避免写入方与读取方取值习惯不一致导致误判
    return os.environ.get("MARCH7TH_GUI_STARTED", "").lower() in ("true", "1")


def is_docker_started():
    """检查是否从Docker启动"""
    # 与 is_gui_started() 同风格的宽容写法："true"/"1" 均认可
    return os.environ.get("MARCH7TH_DOCKER_STARTED", "").lower() in ("true", "1")


def is_non_interactive():
    """检查是否为非交互模式（命令行 --non-interactive 或环境变量 MARCH7TH_NON_INTERACTIVE）。

    供脚本、计划任务与 AI Agent 使用：任何情况下都不等待按回车。
    不能靠 isatty() 自动判断——Windows 上 stdin 重定向到 NUL 时 isatty() 仍返回 True。
    """
    return os.environ.get("MARCH7TH_NON_INTERACTIVE", "").lower() in ("true", "1")


def should_skip_pause():
    """检查是否应该跳过暂停（GUI、Docker 启动或非交互模式时跳过）"""
    return is_gui_started() or is_docker_started() or is_non_interactive()


def pause_on_error():
    """
    失败/错误时暂停（按回车继续）
    仅在非 GUI/Docker/非交互模式启动且配置允许时暂停
    """
    from module.config import cfg
    if not cfg.exit_after_failure and not should_skip_pause():
        input("按回车键关闭窗口. . .")


def pause_on_success():
    """
    成功后暂停（按回车继续）
    仅在非 GUI/Docker/非交互模式启动且配置允许时暂停
    """
    from module.config import cfg
    if cfg.pause_after_success and not should_skip_pause():
        input("按回车键关闭窗口. . .")


def pause_always():
    """
    始终暂停（按回车继续）
    仅在非 GUI/Docker/非交互模式启动时暂停
    """
    if not should_skip_pause():
        input("按回车键关闭窗口. . .")


def pause_and_retry():
    """
    暂停等待重试（按回车重试）
    仅在非 GUI/Docker/非交互模式启动时暂停，否则直接退出
    """
    import sys
    if should_skip_pause():
        sys.exit(1)
    input("按回车键重试. . .")


def pause_and_continue():
    """
    暂停等待继续（按回车继续）
    仅在非 GUI/Docker/非交互模式启动时暂停，否则直接继续
    """
    if not should_skip_pause():
        input("按回车键继续. . .")
