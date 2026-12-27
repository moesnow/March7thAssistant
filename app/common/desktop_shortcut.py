"""跟随主窗口更新当前用户已有的桌面快捷方式。"""
import atexit
from dataclasses import dataclass, field
import os
from pathlib import Path
import stat
import sys
from threading import Event, Lock, Thread

from PySide6.QtCore import QStandardPaths

from app.common.theme_assets import STANDARD_DESKTOP_NAMES, desktop_icon_paths, desktop_name
from module.logger import log
from utils import paths
from utils.desktop_twin import in_desktop_twin


@dataclass(frozen=True)
class ShortcutUpdate:
    """只传入用户允许更改的字段。设置或外观变化时，正在识别旧入口的任务在写入前退出。"""
    name: str | None
    icon: Path | None
    cancelled: Event = field(default_factory=Event)


# 桌面重定向到失联的文件服务器时，ThreadPoolExecutor 会让解释器一直等待。
# 单个守护线程串行写入，忙碌期间只保留最后一次换装。
_lock = Lock()
_pending = None
_worker = None
_latest = None


def _schedule(action, *args):
    global _pending, _worker
    with _lock:
        _pending = action, args
        if _worker is None:
            worker = Thread(target=_run_pending, name='DesktopShortcut', daemon=True)
            worker.start()
            _worker = worker


def _run_pending():
    global _pending, _worker
    while True:
        with _lock:
            if _pending is None:
                _worker = None
                return
            action, args = _pending
            _pending = None
        try:
            action(*args)
        except Exception as error:
            log.warning(f'桌面快捷方式未能同步，已保留应用内主题：{error}')


def _wait_for_sync(timeout):
    worker = _worker
    if worker is None:
        return True
    worker.join(timeout)
    return not worker.is_alive()


# 正常退出时允许本地写入收尾，不因网络文件系统阻塞退出。
atexit.register(_wait_for_sync, 1)


def _desktop_directory():
    return QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DesktopLocation)


def sync_desktop_shortcuts(evernight: bool, icon_path: str, *, sync_icon=False, sync_name=False):
    global _latest
    if _latest is not None:
        _latest.cancelled.set()
        _latest = None
    if not (sync_icon or sync_name) or sys.platform not in ('win32', 'linux', 'darwin') or in_desktop_twin():
        return
    try:
        icon = paths.resource_dir() / icon_path if sync_icon else None
        bundle = image = None
        if sys.platform == 'darwin':
            bundle = paths.bundle_path()
            if bundle is None:
                return
            # Qt 的 QPixmap 只能在界面线程上生成。工作线程独用一份 NSImage。
            if icon is not None and icon.name.casefold() != 'march7th.ico':
                from .window_icon import _build_macos_dock_nsimage

                image = _build_macos_dock_nsimage(str(icon))
                if image is None:
                    return
                image = image.copy()
        _latest = ShortcutUpdate(desktop_name(evernight) if sync_name else None, icon)
        _schedule(_sync, _desktop_directory, _latest, bundle, image)
    except Exception as error:
        log.warning(f'无法安排桌面快捷方式更新：{error}')


def _sync(get_desktop, update: ShortcutUpdate, bundle, image):
    if update.cancelled.is_set():
        return
    directory = get_desktop()
    if update.cancelled.is_set() or not directory or Path(directory) == Path.home():
        return
    desktop = Path(directory)
    if sys.platform == 'linux':
        import psutil

        # 先读本机挂载表，避免对断线的网络挂载点发起 stat 或写入。
        if any(m.fstype in ('nfs', 'nfs4', 'cifs', 'smb3', 'fuse.sshfs') and desktop.is_relative_to(m.mountpoint)
               for m in psutil.disk_partitions(all=True)):
            return
    if (update.icon is not None and not update.icon.is_file()) or not desktop.is_dir() or update.cancelled.is_set():
        return
    if sys.platform == 'win32':
        import pythoncom

        pythoncom.CoInitializeEx(pythoncom.COINIT_APARTMENTTHREADED)
        try:
            _sync_windows_shortcuts(desktop, update)
        finally:
            pythoncom.CoUninitialize()
    elif sys.platform == 'linux':
        from .linux_shortcut import sync_linux_shortcuts
        sync_linux_shortcuts(desktop, update)
    elif bundle is not None:
        from .macos_shortcut import sync_finder_aliases
        sync_finder_aliases(desktop, bundle, update, image)


_WINDOWS_NAMES = tuple(
    name + suffix
    for suffix in ('', ' - 快捷方式', ' - Shortcut')
    for name in STANDARD_DESKTOP_NAMES + (
        'March7th Launcher', 'Evernight Launcher', 'March7th Launcher.exe', 'Evernight Launcher.exe',
    )
)


def _is_gui_command(target: Path, arguments: str) -> bool:
    import win32api

    gui = Path(paths.gui_executable_path())
    if getattr(sys, 'frozen', False):
        return target == gui and not arguments.strip()
    if target not in (gui, gui.with_name('pythonw.exe'), gui.with_name('python.exe')) or not arguments:
        return False
    args = win32api.CommandLineToArgv(arguments)
    return len(args) == 1 and Path(args[0]) == paths.resource_dir() / 'app.py'


def _sync_windows_shortcuts(desktop: Path, update: ShortcutUpdate):
    import pythoncom
    import win32api
    from win32com.shell import shell, shellcon

    icons = desktop_icon_paths(paths.resource_dir())
    links = {p.stem: p for p in desktop.glob('*.lnk') if p.stem in _WINDOWS_NAMES}
    for name in _WINDOWS_NAMES:
        if update.cancelled.is_set():
            return
        path = links.get(name)
        if path is None:
            continue
        dest = desktop / (update.name + '.lnk') if update.name else path
        try:
            info = path.lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                    or info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
                    or (dest != path and os.path.lexists(dest))):
                continue
            link = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None, pythoncom.CLSCTX_INPROC_SERVER,
                                              shell.IID_IShellLink)
            persist = link.QueryInterface(pythoncom.IID_IPersistFile)
            persist.Load(str(path), 2 if update.icon else 0)  # 仅改名时只读链接，不解析或启动目标。
            # Shell 可原样返回 %LOCALAPPDATA% 等变量。只展开用于比较的路径，不改写启动目标。
            target = Path(win32api.ExpandEnvironmentStrings(link.GetPath(shell.SLGP_RAWPATH)[0]))
            if not _is_gui_command(target, link.GetArguments()):
                continue
            raw_icon, index = link.GetIconLocation()
            old_icon = Path(win32api.ExpandEnvironmentStrings(raw_icon)) if raw_icon else None
            if index or (old_icon and old_icon not in icons | {target}):
                continue
            # Shell 读取期间，用户可能已删除、替换或手动修改快捷方式。
            current = path.lstat()
            if not os.path.samestat(info, current) or current.st_mtime_ns != info.st_mtime_ns or current.st_nlink != 1:
                continue
            if update.cancelled.is_set():
                return
            if update.icon is not None and old_icon != update.icon:
                link.SetIconLocation(str(update.icon), 0)
                persist.Save(str(path), True)
            elif dest == path:
                continue
            if dest != path and not update.cancelled.is_set():
                path.rename(dest)  # Windows 同名时失败，不覆盖其他入口。
                shell.SHChangeNotify(shellcon.SHCNE_RENAMEITEM, shellcon.SHCNF_PATHW, str(path), str(dest))
                path = dest
            shell.SHChangeNotify(shellcon.SHCNE_UPDATEITEM, shellcon.SHCNF_PATHW, str(path), None)
        except Exception as error:
            log.warning(f'桌面快捷方式 {path.name} 未能同步：{error}')
