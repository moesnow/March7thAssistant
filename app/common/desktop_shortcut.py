"""跟随主窗口更新当前用户已有的桌面快捷方式。"""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import stat
import sys

from PySide6.QtCore import QStandardPaths

from app.common.theme_assets import STANDARD_DESKTOP_NAMES, desktop_icon_paths, desktop_name
from module.logger import log
from utils import paths
from utils.desktop_twin import in_desktop_twin


# 与窗口换装按同一顺序执行。重定向的桌面可能很慢，不能在界面线程上读写。
_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix='DesktopShortcut')


def _desktop_directory():
    return QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DesktopLocation)


def sync_desktop_shortcuts(evernight: bool, icon_path: str):
    if sys.platform not in ('win32', 'linux', 'darwin') or in_desktop_twin():
        return
    try:
        desktop = _desktop_directory()
        if not desktop or Path(desktop) == Path.home():
            return
        icon = paths.resource_dir() / icon_path
        if sys.platform == 'darwin':
            bundle = paths.bundle_path()
            if bundle is None:
                return
            from .macos_shortcut import sync_finder_aliases
            from .window_icon import _build_macos_dock_nsimage

            # Qt 的 QPixmap 只能在界面线程上生成。工作线程独用一份 NSImage。
            image = None
            if icon.name.casefold() != 'march7th.ico':
                image = _build_macos_dock_nsimage(str(icon))
                if image is None:
                    return
                image = image.copy()
            _worker.submit(sync_finder_aliases, Path(desktop), bundle, evernight, icon, image)
        else:
            _worker.submit(_sync, Path(desktop), evernight, icon)
    except Exception as error:
        log.warning(f'无法安排桌面快捷方式更新：{error}')


def _sync(desktop: Path, evernight: bool, icon: Path):
    try:
        if not icon.is_file() or not desktop.is_dir():
            return
        if sys.platform == 'win32':
            import pythoncom

            pythoncom.CoInitializeEx(pythoncom.COINIT_APARTMENTTHREADED)
            try:
                _sync_windows_shortcuts(desktop, evernight, icon)
            finally:
                pythoncom.CoUninitialize()
        elif sys.platform == 'linux':
            from .linux_shortcut import sync_linux_shortcuts
            sync_linux_shortcuts(desktop, evernight, icon)
    except Exception as error:
        log.warning(f'桌面快捷方式未能同步，已保留应用内主题：{error}')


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


def _sync_windows_shortcuts(desktop: Path, evernight: bool, icon: Path):
    import pythoncom
    import win32api
    from win32com.shell import shell, shellcon

    dest = desktop / (desktop_name(evernight) + '.lnk')
    icons = desktop_icon_paths(paths.resource_dir())
    links = {p.stem: p for p in desktop.glob('*.lnk') if p.stem in _WINDOWS_NAMES}
    for name in _WINDOWS_NAMES:
        path = links.get(name)
        if path is None:
            continue
        try:
            info = path.lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                    or info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
                    or (dest != path and os.path.lexists(dest))):
                continue
            link = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None, pythoncom.CLSCTX_INPROC_SERVER,
                                              shell.IID_IShellLink)
            persist = link.QueryInterface(pythoncom.IID_IPersistFile)
            persist.Load(str(path), 2)  # STGM_READWRITE，不解析或启动目标。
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
            if old_icon != icon:
                link.SetIconLocation(str(icon), 0)
                persist.Save(str(path), True)
            elif dest == path:
                continue
            if dest != path:
                path.rename(dest)  # Windows 同名时失败，不覆盖其他入口。
                shell.SHChangeNotify(shellcon.SHCNE_RENAMEITEM, shellcon.SHCNF_PATHW, str(path), str(dest))
            shell.SHChangeNotify(shellcon.SHCNE_UPDATEITEM, shellcon.SHCNF_PATHW, str(dest), None)
        except Exception as error:
            log.warning(f'桌面快捷方式 {path.name} 未能同步：{error}')
