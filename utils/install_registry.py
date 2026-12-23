# coding:utf-8
"""安装登记：记录本机三月七小助手的安装位置，供 AI Agent 与脚本查找已有安装，而不必搜索整个磁盘。

登记文件位于当前用户目录（Windows：``%LOCALAPPDATA%\\March7thAssistant\\installs.json``），
图形界面与命令行任务启动时更新。只记录安装路径、版本、是否为打包版，以及图形界面进程标识
（用于判断图形界面是否正在运行），不包含任何配置内容。
"""
import os
import sys
from datetime import datetime

from utils import paths
from utils.pause import _atomic_write_json, _read_json
from utils.runs import is_process_alive, process_create_time

REGISTRY_SCHEMA = 1
MAX_INSTALLS = 10


def registry_path() -> str:
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
    elif sys.platform == "darwin" and not os.environ.get("XDG_DATA_HOME"):
        base = os.path.join(os.path.expanduser("~"), "Library", "Application Support")
    else:
        base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(base, "March7thAssistant", "installs.json")


def _same_path(a, b) -> bool:
    if not a or not b:
        return False
    a = paths.strip_windows_long_path(a)
    b = paths.strip_windows_long_path(b)
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


def load_installs() -> list:
    data = _read_json(registry_path())
    installs = data.get("installs") if isinstance(data, dict) else None
    return [entry for entry in installs or [] if isinstance(entry, dict) and entry.get("path")]


def find_install(install_dir: str):
    for entry in load_installs():
        if _same_path(entry.get("path"), install_dir):
            return entry
    return None


def register_install(version: str, gui_pid: int = None, install_dir: str = None):
    """登记（或刷新）当前安装。gui_pid 由图形界面传入；命令行登记时保留已有的图形界面信息。"""
    default_dir = str(paths.resource_dir()) if paths.is_macos_app_bundle() else os.getcwd()
    install_dir = paths.strip_windows_long_path(os.path.abspath(paths.strip_windows_long_path(install_dir or default_dir)))
    previous = find_install(install_dir) or {}
    raw_data_dir = paths.data_dir() if _same_path(str(paths.layout().install), install_dir) else str(
        paths.select(install_dir, os.getenv("M7A_DATA_DIR")).root)
    entry = {
        "path": install_dir,
        "data_dir": paths.strip_windows_long_path(raw_data_dir),
        "version": version,
        "frozen": bool(getattr(sys, "frozen", False)),
        "last_seen": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    bundle = paths.bundle_path()
    if bundle is not None and _same_path(str(paths.resource_dir()), install_dir):
        entry["bundle_path"] = str(bundle)
        entry["cli"] = paths.cli_executable_path()
    if gui_pid:
        entry["gui_pid"] = gui_pid
        entry["gui_pid_create_time"] = process_create_time(gui_pid)
    elif previous.get("gui_pid"):
        entry["gui_pid"] = previous["gui_pid"]
        entry["gui_pid_create_time"] = previous.get("gui_pid_create_time")
    others = [item for item in load_installs() if not _same_path(item.get("path"), install_dir)]
    _atomic_write_json(registry_path(), {"schema": REGISTRY_SCHEMA, "installs": ([entry] + others)[:MAX_INSTALLS]})


def is_gui_running(install_dir: str = None):
    """该安装的图形界面是否正在运行；从未登记过图形界面时返回 None（未知）。"""
    default_dir = str(paths.resource_dir()) if paths.is_macos_app_bundle() else os.getcwd()
    entry = find_install(os.path.abspath(install_dir or default_dir))
    if not entry or not entry.get("gui_pid"):
        return None
    return is_process_alive(entry["gui_pid"], entry.get("gui_pid_create_time"))
