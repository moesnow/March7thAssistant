"""只更新当前 .app 的桌面 Finder 替身。解析出的目标仅用于核对身份。"""
import ctypes
import errno
from hashlib import sha256
from itertools import product
import os
from pathlib import Path
import stat

from app.common.desktop_shortcut import ShortcutUpdate
from app.common.theme_assets import STANDARD_DESKTOP_NAMES
from module.logger import log


_MARKER = b'top.m7a.March7thAssistant.aliasIcon'
_NOFOLLOW = 1  # Darwin XATTR_NOFOLLOW
_CUSTOM_ICON = 0x0400  # FileInfo.finderFlags 中的 kHasCustomIcon


def _read_attr(path, name):
    # macOS 的 Python 没有 os.getxattr。Darwin 比 Linux 多一个 position 参数。
    get = ctypes.CDLL(None, use_errno=True).getxattr
    get.argtypes = (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_size_t,
                    ctypes.c_uint32, ctypes.c_int)
    get.restype = ctypes.c_ssize_t
    raw_path = os.fsencode(path)
    size = get(raw_path, name, None, 0, 0, _NOFOLLOW)
    if size < 0:
        code = ctypes.get_errno()
        if code == errno.ENOATTR:
            return b''
        raise OSError(code, os.strerror(code))
    if size > 8 * 1024 * 1024:
        raise ValueError('替身图标元数据过大')
    data = ctypes.create_string_buffer(size)
    if get(raw_path, name, data, size, 0, _NOFOLLOW) != size:
        raise OSError('替身元数据读取失败或已改变')
    return data.raw


def _write_marker(path, marker):
    lib = ctypes.CDLL(None, use_errno=True)
    if marker is None:
        lib.removexattr.argtypes = (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int)
        result = lib.removexattr(os.fsencode(path), _MARKER, _NOFOLLOW)
    else:
        lib.setxattr.argtypes = (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_size_t,
                                ctypes.c_uint32, ctypes.c_int)
        result = lib.setxattr(os.fsencode(path), _MARKER, marker, len(marker), 0, _NOFOLLOW)
    if result != 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))


def _icon_digest(path):
    # 以系统实际写回的资源分支为准。Finder 会重新编码图标，不能与源图片直接比较。
    data = _read_attr(path, b'com.apple.ResourceFork')
    if not data:
        raise ValueError('无法确认替身的自定义图标')
    return sha256(data).digest()


def _matches_bundle(path, bundle):
    from Foundation import (NSURL, NSURLBookmarkResolutionWithoutMounting,
                            NSURLBookmarkResolutionWithoutUI, NSURLIsAliasFileKey)

    url = NSURL.fileURLWithPath_isDirectory_(str(path), False)
    ok, alias, error = url.getResourceValue_forKey_error_(None, NSURLIsAliasFileKey, None)
    if not ok or not alias or error:
        return False
    options = NSURLBookmarkResolutionWithoutUI | NSURLBookmarkResolutionWithoutMounting
    target, error = NSURL.URLByResolvingAliasFileAtURL_options_error_(url, options, None)
    return (not error and target is not None and target.isFileURL()
            and bundle.samefile(str(target.path())))


def _sync_alias(path, dest, bundle, update, image):
    from Foundation import NSFileManager

    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        return
    if dest != path and os.path.lexists(dest):
        return
    if not _matches_bundle(path, bundle):
        return

    finder_info = _read_attr(path, b'com.apple.FinderInfo')
    if finder_info and len(finder_info) != 32:
        return
    previous = None
    if int.from_bytes(finder_info[8:10], 'big') & _CUSTOM_ICON:
        marker = _read_attr(path, _MARKER)
        if not marker or marker[:32] != _icon_digest(path):
            return  # 用户设置的图标，包括同步后又手动替换的图标。
        previous = marker[32:]
    current = path.lstat()
    if (not os.path.samestat(info, current) or current.st_nlink != 1
            or info.st_ctime_ns != current.st_ctime_ns or info.st_mtime_ns != current.st_mtime_ns):
        return
    icon = update.icon
    icon_id = f'{icon.parent.name}/{icon.name}'.encode() if image is not None else None
    if icon is not None and previous != icon_id:
        from AppKit import NSWorkspace

        # 传 nil 清除本应用写入的自定义头像，恢复跟随应用包的日常三月七图标。
        workspace = NSWorkspace.sharedWorkspace()
        if update.cancelled.is_set():
            return
        if not workspace.setIcon_forFile_options_(image, str(path), 0):
            raise OSError('Finder 未能设置替身图标')
        updated = path.lstat()
        if not os.path.samestat(info, updated) or updated.st_nlink != 1:
            return
        try:
            _write_marker(path, _icon_digest(path) + icon_id if image is not None else None)
        except Exception:
            # 未能记录归属时撤回刚写入的图标，否则下次会被当成用户自定义头像。
            current = path.lstat()
            if (image is not None and os.path.samestat(updated, current)
                    and current.st_ctime_ns == updated.st_ctime_ns and current.st_nlink == 1):
                if not workspace.setIcon_forFile_options_(None, str(path), 0):
                    log.warning(f'无法恢复桌面替身 {path.name} 的默认图标')
            raise
    if dest != path:
        current = path.lstat()
        if not os.path.samestat(info, current) or current.st_nlink != 1 or update.cancelled.is_set():
            return
        # NSFileManager 遇到同名文件会失败，避免 POSIX rename 覆盖并发创建的文件。
        ok, error = NSFileManager.defaultManager().moveItemAtPath_toPath_error_(str(path), str(dest), None)
        if not ok:
            raise OSError(f'Finder 替身无法改名：{error}')


def _candidates(desktop, name):
    # 保留替身文件自身的 .alias 扩展名，去掉旧名称中的 .app 和 Finder 添加的文字。
    # 先检查目标本身，避免同一轮再处理刚改名的替身。
    if name:
        for dest in (desktop / name, desktop / (name + '.alias')):
            yield dest, dest
    for extension, suffix, old_name in product(
            ('', '.app'), ('', '.alias', ' alias', ' 替身', '替身', '的替身'), STANDARD_DESKTOP_NAMES):
        source = desktop / (old_name + extension + suffix)
        if not name:
            yield source, source
            continue
        dest = desktop / (name + ('.alias' if suffix == '.alias' else ''))
        if source != dest:
            yield source, dest


def sync_finder_aliases(desktop: Path, bundle: Path, update: ShortcutUpdate, image):
    try:
        import objc

        with objc.autorelease_pool():
            for path, dest in _candidates(desktop, update.name):
                if update.cancelled.is_set():
                    return
                try:
                    _sync_alias(path, dest, bundle, update, image)
                except FileNotFoundError:
                    continue
                except PermissionError:
                    raise
                except Exception as error:
                    log.warning(f'桌面替身 {path.name} 未能同步：{error}')
    except Exception as error:
        log.warning(f'桌面替身未能同步，已保留应用内主题：{error}')
