"""仅同步当前源码安装在 Linux 桌面上已有的标准启动器。"""
import os
from pathlib import Path
import shlex
import shutil
import stat
import subprocess
import sys

from app.common.desktop_shortcut import ShortcutUpdate
from app.common.theme_assets import STANDARD_DESKTOP_NAMES, desktop_icon_paths
from module.logger import log
from utils.paths import gui_executable_path, resource_dir


_STEMS = {'March7thAssistant', 'march7thassistant', *STANDARD_DESKTOP_NAMES}
_XFCE_CHECKSUM = 'metadata::xfce-exe-checksum'


def _may_edit_launcher(path: Path) -> bool:
    # Thunar 用 GVfs 记录文件内容的校验值。即使原地写入也会使授权失效，
    # 只查询，不替用户重新授权，也不覆盖已有但暂时失效的校验值。
    try:
        attributes = subprocess.check_output(
            ['gio', 'info', '-n', '-a', _XFCE_CHECKSUM, str(path)], stderr=subprocess.PIPE, timeout=2,
        )
    except FileNotFoundError:
        # 精简桌面可能没有 gio 命令。仍需防范其他桌面上单独使用 Thunar。
        session = ':'.join(os.getenv(key, '') for key in (
            'XDG_CURRENT_DESKTOP', 'XDG_SESSION_DESKTOP', 'DESKTOP_SESSION',
        )).casefold()
        return 'xfce' not in session and 'xubuntu' not in session and not shutil.which('thunar')
    return _XFCE_CHECKSUM.encode() not in attributes


def _updated_entry(text, command, icons, update):
    # 只改主组中的名称和图标，保留注释、原始命令、换行和其他动作组。
    lines = text.splitlines(keepends=True)
    fields = {}
    main = False
    for index, line in enumerate(lines):
        value = line.strip()
        if value.startswith('['):
            main = value == '[Desktop Entry]'
            if main and fields:
                return text
        elif main and value and not value.startswith('#'):
            key, sep, value = value.partition('=')
            key = key.strip()
            if not sep or key in fields or key.startswith('Icon['):
                return text
            fields[key] = index, value.strip()

    if not {'Type', 'Exec', 'Name', 'Icon'} <= fields.keys():
        return text
    if fields['Type'][1] != 'Application' or fields['Icon'][1] not in icons:
        return text
    try:
        if shlex.split(fields['Exec'][1]) != command:
            return text
    except ValueError:
        return text
    for key, (index, value) in fields.items():
        if key == 'Name' or key.startswith('Name['):
            if value not in STANDARD_DESKTOP_NAMES:
                return text
            replacement = update.name
        elif key == 'Icon':
            replacement = str(update.icon) if update.icon is not None else None
        else:
            continue
        if replacement is not None and replacement != value:
            prefix, _, raw = lines[index].partition('=')
            lines[index] = prefix + '=' + raw.replace(value, replacement, 1)
    return ''.join(lines)


def sync_linux_shortcuts(desktop: Path, update: ShortcutUpdate):
    if getattr(sys, 'frozen', False) or (update.icon is not None and not update.icon.is_file()):
        return
    root = resource_dir()
    command = [gui_executable_path(), str(root / 'app.py')]
    icons = {str(path) for path in desktop_icon_paths(root)}
    # 在不区分大小写的卷上，两个候选名可能打开同一文件。始终按真实文件名查询信任标记。
    for path in desktop.glob('*.desktop'):
        if update.cancelled.is_set():
            return
        if path.stem not in _STEMS:
            continue
        try:
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                continue
            # 不重命名或替换文件，保留桌面入口 ID 和权限。
            with path.open('r+b') as stream:
                if not os.path.samestat(info, os.fstat(stream.fileno())):
                    continue
                text = stream.read().decode('utf-8')
                updated = _updated_entry(text, command, icons, update)
                if updated == text or not _may_edit_launcher(path):
                    continue
                # 查询元数据期间用户可能已修改或替换此文件。
                current = path.lstat()
                if not os.path.samestat(info, current) or current.st_mtime_ns != info.st_mtime_ns or current.st_nlink != 1:
                    continue
                if update.cancelled.is_set():
                    return
                stream.seek(0)
                stream.write(updated.encode('utf-8'))
                stream.truncate()
        except FileNotFoundError:
            continue
        except (OSError, UnicodeError, subprocess.SubprocessError) as error:
            log.warning(f'桌面快捷方式 {path.name} 未能同步：{error}')
