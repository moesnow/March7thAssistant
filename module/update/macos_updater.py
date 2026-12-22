"""macOS 打包版（.app）自动更新引擎。

借鉴 Sparkle 2 的三阶段安装架构：
1. 预检与暂存（应用运行中）：校验非 App Translocation / 非只读卷、单连接下载并校验 SHA-256、
   校验 UDIF koly 魔数、私密挂载 DMG（-nobrowse -noautoopen）、使用 ditto 解压 .app、
   校验包标识 / arm64 架构 / 最低系统版本 / 防降级 / codesign --verify --deep --strict、
   清除隔离属性（com.apple.quarantine）并刷新时间戳。
2. 退出交接：启动脱离会话的后台安装脚本，主程序正常退出并完成配置落盘。
3. 替换与重启：等待旧进程退出，同卷 O(1) 原子重命名替换（失败自动回滚；跨卷先 ditto 到目标卷再替换；
   若目标目录无写权限且处于交互模式，按需通过 macOS 原生管理员授权弹窗提权），刷新 LaunchServices 并重启新版。
"""
from __future__ import annotations

import errno
try:
    import fcntl
except ImportError:  # Windows 等非 POSIX 平台
    fcntl = None  # type: ignore[assignment]
import os
import platform
import plistlib
import secrets
import shutil
import stat
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

import psutil

from module.localization import tr
from module.logger import log
from module.update.downloader import Downloader, DownloadError, DownloadRecovery
from module.update.extractor import _decode_process_output, _drain_pipe, _run_subprocess_with_cancel
from module.update.update_engine import (
    LogCallback,
    ProgressCallback,
    UpdateCancelledError,
    UpdateError,
    UpdateProgress,
    UpdateStage,
)
from module.update.version_check import UpdateInfo, check_for_update, get_local_version
from utils import paths
from utils.version import Version

MACOS_BUNDLE_IDENTIFIER = "top.m7a.March7thAssistant"
MACOS_APP_BUNDLE_NAME = "March7th Assistant.app"
MACOS_APP_EXECUTABLE = "March7th Assistant"
MACOS_CLI_EXECUTABLE = "m7a"
MACOS_UPDATE_CACHE_SUBDIR = "macos_update"
MACOS_UPDATER_LOG_NAME = "macos_updater.log"
MACOS_ROLLBACK_BACKUP_MARKER = "rollback_backup_path.txt"
MACOS_SESSION_LOCK_NAME = ".session.lock"
MACOS_HELPER_PID_NAME = ".helper.pid"

UDIF_TRAILER_SIZE = 512
UDIF_TRAILER_MAGIC = b"koly"

# Mach-O 魔数与 arm64 CPU 类型常量（纯 Python 校验，不依赖 Xcode CLT / lipo）
_MH_MAGIC_64 = 0xFEEDFACF
_MH_CIGAM_64 = 0xCFFAEDFE
_FAT_MAGIC = 0xCAFEBABE
_FAT_CIGAM = 0xBEBAFECA
_FAT_MAGIC_64 = 0xCAFEBABF
_FAT_CIGAM_64 = 0xBFBAFECA
_CPU_TYPE_ARM64 = 0x0100000C

_SYSTEM_HDIUTIL = "/usr/bin/hdiutil"
_SYSTEM_DITTO = "/usr/bin/ditto"
_SYSTEM_CODESIGN = "/usr/bin/codesign"
_SYSTEM_XATTR = "/usr/bin/xattr"


# ── 环境与包体校验工具 ────────────────────────────────────────────────

def parse_macos_version_tuple(version_str: str | None) -> tuple[int, ...]:
    """将 macOS 版本字符串（如 ``15.0`` / ``15.2.1``）解析为整数元组。"""
    if not version_str:
        return ()
    parts: list[int] = []
    for token in str(version_str).strip().split("."):
        if not token.isdigit():
            break
        parts.append(int(token))
    return tuple(parts)


def is_translocated_path(path: Path | str) -> bool:
    """判断应用是否运行在 macOS Gatekeeper App Translocation 临时只读路径下。"""
    raw = str(path)
    if "/AppTranslocation/" in raw:
        return True
    try:
        resolved = str(Path(path).resolve())
    except OSError:
        return False
    return "/AppTranslocation/" in resolved


def is_read_only_volume(path: Path | str) -> bool:
    """判断路径所在文件系统是否为只读挂载（如直接从挂载的 DMG 运行）。"""
    st_rdonly = getattr(os, "ST_RDONLY", 0)
    if not st_rdonly or not hasattr(os, "statvfs"):
        return False
    try:
        return bool(os.statvfs(str(path)).f_flag & st_rdonly)
    except OSError:
        return False


def needs_admin_privileges(target_app: Path) -> bool:
    """判断当前用户是否缺少直接替换并清理目标 ``.app`` 所需的写权限。"""
    parent = target_app.parent
    if not os.access(str(parent), os.W_OK | os.X_OK):
        return True
    try:
        parent_stat = os.stat(str(parent))
        app_stat = os.stat(str(target_app))
    except OSError:
        return True
    geteuid = getattr(os, "geteuid", None)
    uid = geteuid() if callable(geteuid) else None
    # 若父目录带 sticky bit，仅目录或目标所有者可重命名/删除目标。
    if (parent_stat.st_mode & stat.S_ISVTX) and uid is not None and app_stat.st_uid != uid and parent_stat.st_uid != uid:
        return True
    # 替换后还需要删除旧 .app 备份；若旧 .app 及其 Contents 不可写，则需管理员授权。
    if uid is not None and app_stat.st_uid != uid:
        if not os.access(str(target_app), os.W_OK):
            return True
        contents = target_app / "Contents"
        if contents.exists() and not os.access(str(contents), os.W_OK):
            return True
    return False


def check_macos_update_environment(
    target_app: Path | None = None,
    *,
    interactive: bool = True,
) -> Path:
    """预检当前 macOS 应用安装位置是否允许执行原地自动更新。"""
    resolved_target = target_app if target_app is not None else paths.bundle_path()
    if resolved_target is None:
        raise UpdateError(tr("当前未以 macOS 应用包（.app）方式运行，无法执行自动更新"))

    app_path = Path(resolved_target)
    if not app_path.exists() or app_path.is_symlink() or not app_path.is_dir() or app_path.suffix.lower() != ".app":
        raise UpdateError(tr("未找到有效的 macOS 应用包路径，无法执行自动更新"))

    if is_translocated_path(app_path):
        raise UpdateError(tr("当前应用正在系统临时隔离路径运行，请先将其移入「应用程序」文件夹后再自动更新"))

    if is_read_only_volume(app_path) or is_read_only_volume(app_path.parent):
        raise UpdateError(tr("当前应用位于只读磁盘映像或只读目录，请先拖入「应用程序」文件夹后再自动更新"))

    if not interactive and needs_admin_privileges(app_path):
        raise UpdateError(
            tr("当前账户对 {path} 缺少写入权限，请在图形界面中进行更新（按提示授权），或将应用移入用户「应用程序」目录后重试").format(
                path=str(app_path)
            )
        )

    return app_path


def verify_udif_dmg(dmg_path: Path) -> None:
    """校验下载文件是否包含 Apple UDIF DMG 尾部 ``koly`` 魔数头。"""
    if not dmg_path.is_file():
        raise UpdateError(tr("下载的 macOS 安装包不存在"))
    try:
        size = dmg_path.stat().st_size
    except OSError as exc:
        raise UpdateError(f"{tr('无法读取 macOS 安装包')}: {exc}") from exc
    if size < UDIF_TRAILER_SIZE:
        raise UpdateError(tr("下载的 macOS 安装包不完整或已损坏，请重试"))
    try:
        with dmg_path.open("rb") as fh:
            fh.seek(-UDIF_TRAILER_SIZE, os.SEEK_END)
            magic = fh.read(4)
    except OSError as exc:
        raise UpdateError(f"{tr('无法读取 macOS 安装包')}: {exc}") from exc
    if magic != UDIF_TRAILER_MAGIC:
        raise UpdateError(tr("下载的文件不是有效的 macOS 磁盘映像（.dmg），请重试或切换更新源"))


def binary_supports_arm64(binary_path: Path) -> bool:
    """使用纯 Python 读取 Mach-O / Universal Fat 头，确认二进制包含 arm64 架构。"""
    try:
        with binary_path.open("rb") as fh:
            header = fh.read(8)
            if len(header) < 8:
                return False
            magic_be = struct.unpack(">I", header[:4])[0]
            magic_le = struct.unpack("<I", header[:4])[0]

            if magic_le == _MH_MAGIC_64:
                cputype = struct.unpack("<I", header[4:8])[0]
                return cputype == _CPU_TYPE_ARM64
            if magic_be == _MH_MAGIC_64:
                cputype = struct.unpack(">I", header[4:8])[0]
                return cputype == _CPU_TYPE_ARM64

            if magic_be in (_FAT_MAGIC, _FAT_MAGIC_64):
                nfat = struct.unpack(">I", header[4:8])[0]
                entry_size = 20 if magic_be == _FAT_MAGIC else 32
                for _ in range(min(nfat, 16)):
                    entry = fh.read(entry_size)
                    if len(entry) < 4:
                        break
                    cputype = struct.unpack(">I", entry[:4])[0]
                    if cputype == _CPU_TYPE_ARM64:
                        return True
                return False

            if magic_le in (_FAT_MAGIC, _FAT_MAGIC_64):
                nfat = struct.unpack("<I", header[4:8])[0]
                entry_size = 20 if magic_le == _FAT_MAGIC else 32
                for _ in range(min(nfat, 16)):
                    entry = fh.read(entry_size)
                    if len(entry) < 4:
                        break
                    cputype = struct.unpack("<I", entry[:4])[0]
                    if cputype == _CPU_TYPE_ARM64:
                        return True
                return False
    except OSError:
        return False
    return False


def _read_bundle_identifier(app_dir: Path) -> str:
    plist_path = app_dir / "Contents" / "Info.plist"
    if not plist_path.is_file() or plist_path.is_symlink():
        return ""
    try:
        with plist_path.open("rb") as fh:
            data = plistlib.load(fh)
        return str(data.get("CFBundleIdentifier") or "").strip()
    except Exception:
        return ""


def find_app_bundle_in_mount(
    mount_point: Path,
    expected_bundle_id: str = MACOS_BUNDLE_IDENTIFIER,
) -> Path:
    """从已挂载 DMG 根目录安全定位目标 ``.app`` 应用包（忽略隐藏项与符号链接）。"""
    if not mount_point.is_dir():
        raise UpdateError(tr("挂载目录无效，无法定位新版本应用"))

    candidates: list[Path] = []
    preferred = mount_point / MACOS_APP_BUNDLE_NAME
    if preferred.exists() and not preferred.is_symlink() and preferred.is_dir():
        candidates.append(preferred)

    try:
        entries = sorted(mount_point.iterdir(), key=lambda p: p.name)
    except OSError as exc:
        raise UpdateError(f"{tr('无法读取安装包内容')}: {exc}") from exc

    for entry in entries:
        if entry == preferred:
            continue
        if entry.name.startswith(".") or entry.is_symlink() or not entry.is_dir():
            continue
        if entry.suffix.lower() == ".app":
            candidates.append(entry)

    for candidate in candidates:
        if _read_bundle_identifier(candidate) == expected_bundle_id:
            return candidate

    raise UpdateError(tr("安装包中未找到有效的三月七小助手应用包（.app）"))


def _ensure_contained_executable(app_root: Path, rel_path: str) -> Path:
    resolved_root = app_root.resolve()
    target = app_root / rel_path
    if not target.exists() or target.is_symlink() or not target.is_file():
        raise UpdateError(tr("新版本应用缺少必要组件：{path}").format(path=rel_path))
    resolved_target = target.resolve()
    if not resolved_target.is_relative_to(resolved_root):
        raise UpdateError(tr("新版本应用包含越界链接：{path}").format(path=rel_path))
    if not os.access(str(target), os.X_OK):
        raise UpdateError(tr("新版本应用可执行文件缺少执行权限：{path}").format(path=rel_path))
    return target


def validate_staged_macos_app(
    staged_app: Path,
    *,
    current_version: str = "",
    expected_version: str | None = None,
    expected_bundle_id: str = MACOS_BUNDLE_IDENTIFIER,
    host_macos_version: str | None = None,
    verify_codesign: bool = True,
    allow_same_version: bool = False,
    cancel_check: Callable[[], None] | None = None,
    log_fn: LogCallback | None = None,
) -> str:
    """在退出旧应用前全面校验暂存的 ``.app`` 完整性、架构、系统兼容性、版本与代码签名。"""
    _log = log_fn or (lambda level, msg: None)
    if cancel_check:
        cancel_check()

    if not staged_app.exists() or staged_app.is_symlink() or not staged_app.is_dir():
        raise UpdateError(tr("暂存的新版本应用包无效"))

    plist_path = staged_app / "Contents" / "Info.plist"
    if not plist_path.is_file() or plist_path.is_symlink():
        raise UpdateError(tr("新版本应用缺少 Info.plist，已中止安装"))

    try:
        with plist_path.open("rb") as fh:
            info_plist = plistlib.load(fh)
    except Exception as exc:
        raise UpdateError(f"{tr('新版本应用 Info.plist 无法解析')}: {exc}") from exc

    bundle_id = str(info_plist.get("CFBundleIdentifier") or "").strip()
    if bundle_id != expected_bundle_id:
        raise UpdateError(
            tr("新版本应用标识不匹配（期望 {expected}，实际 {actual}），已中止安装").format(
                expected=expected_bundle_id,
                actual=bundle_id or "<empty>",
            )
        )

    min_sys = str(info_plist.get("LSMinimumSystemVersion") or "").strip()
    effective_host_ver = (
        platform.mac_ver()[0] if host_macos_version is None and sys.platform == "darwin" else (host_macos_version or "")
    )
    min_tuple = parse_macos_version_tuple(min_sys)
    host_tuple = parse_macos_version_tuple(effective_host_ver)
    if min_tuple and host_tuple and host_tuple < min_tuple:
        raise UpdateError(
            tr("新版本要求 macOS {required} 及以上，当前系统为 macOS {current}，已中止安装").format(
                required=min_sys,
                current=effective_host_ver,
            )
        )

    gui_exe = _ensure_contained_executable(staged_app, f"Contents/MacOS/{MACOS_APP_EXECUTABLE}")
    cli_exe = _ensure_contained_executable(staged_app, f"Contents/MacOS/{MACOS_CLI_EXECUTABLE}")

    if not binary_supports_arm64(gui_exe) or not binary_supports_arm64(cli_exe):
        raise UpdateError(tr("新版本应用架构与当前 Apple Silicon（arm64）不兼容，已中止安装"))

    version_file = staged_app / "Contents" / "Resources" / "assets" / "config" / "version.txt"
    if not version_file.is_file() or version_file.is_symlink():
        raise UpdateError(tr("新版本应用缺少版本标识文件，已中止安装"))
    staged_version = version_file.read_text(encoding="utf-8").strip()
    try:
        parsed_staged = Version(staged_version.lstrip("v"))
    except Exception as exc:
        raise UpdateError(tr("新版本应用的版本号格式无效：{version}").format(version=staged_version)) from exc

    if expected_version:
        try:
            parsed_expected = Version(expected_version.lstrip("v"))
        except Exception:
            parsed_expected = None
        if parsed_expected is not None and parsed_staged != parsed_expected:
            raise UpdateError(
                tr("安装包版本（{actual}）与目标版本（{expected}）不一致，已中止安装").format(
                    actual=staged_version,
                    expected=expected_version,
                )
            )

    if current_version:
        try:
            parsed_current = Version(current_version.lstrip("v"))
        except Exception:
            parsed_current = None
        if parsed_current is not None:
            if parsed_staged < parsed_current:
                raise UpdateError(
                    tr("为防止异常降级，已拒绝从 {current} 降级安装到 {target}").format(
                        current=current_version,
                        target=staged_version,
                    )
                )
            if not allow_same_version and not expected_version and parsed_staged == parsed_current:
                _log("info", f"安装包版本与当前版本一致: {staged_version}")

    if verify_codesign and sys.platform == "darwin":
        if cancel_check:
            cancel_check()
        _log("info", "正在校验新版本应用签名完整性")
        try:
            _run_subprocess_with_cancel(
                [_SYSTEM_CODESIGN, "--verify", "--deep", "--strict", str(staged_app)],
                cancel_check=cancel_check,
                capture_output=True,
            )
        except subprocess.CalledProcessError as exc:
            detail = _decode_process_output(exc.stderr) or _decode_process_output(exc.stdout)
            _log("error", f"新版本应用签名校验失败: {detail}")
            raise UpdateError(tr("新版本应用签名校验未通过，安装包可能已损坏，已中止安装")) from exc

    _log("info", f"新版本应用包校验通过: {staged_version} ({bundle_id})")
    return staged_version


def clear_quarantine_attribute(app_path: Path, log_fn: LogCallback | None = None) -> None:
    """递归移除应用包上的 ``com.apple.quarantine`` 扩展属性（不跟随符号链接）。"""
    if sys.platform != "darwin":
        return
    _log = log_fn or (lambda level, msg: None)
    try:
        subprocess.run(
            [_SYSTEM_XATTR, "-drs", "com.apple.quarantine", str(app_path)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
            timeout=30,
        )
    except Exception as exc:
        _log("warning", f"清除暂存应用隔离属性失败（非致命）: {exc}")


def preserve_bundle_metadata(old_app: Path, new_app: Path, log_fn: LogCallback | None = None) -> None:
    """沿用旧应用包 Finder 标签，并更新新应用包修改时间以触发 LaunchServices 刷新。"""
    _log = log_fn or (lambda level, msg: None)
    if sys.platform == "darwin":
        tag_attr = "com.apple.metadata:_kMDItemUserTags"
        try:
            probe = subprocess.run(
                [_SYSTEM_XATTR, "-px", tag_attr, str(old_app)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
                timeout=10,
            )
            if probe.returncode == 0 and probe.stdout.strip():
                hex_payload = "".join(probe.stdout.split())
                subprocess.run(
                    [_SYSTEM_XATTR, "-wx", tag_attr, hex_payload, str(new_app)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                    timeout=10,
                )
        except Exception as exc:
            _log("debug", f"同步 Finder 标签跳过: {exc}")

    try:
        os.utime(str(new_app), None, follow_symlinks=False)
    except OSError as exc:
        _log("warning", f"更新新应用包时间戳失败（非致命）: {exc}")


def _detach_mountpoint(mount_point: Path, log_fn: LogCallback | None = None) -> None:
    """安全卸载 DMG 挂载点（失败时带短暂重试，避免目录占用残留）。"""
    if sys.platform != "darwin" or not mount_point.exists():
        return
    _log = log_fn or (lambda level, msg: None)
    for attempt in range(3):
        try:
            proc = subprocess.run(
                [_SYSTEM_HDIUTIL, "detach", str(mount_point), "-force"],
                capture_output=True,
                check=False,
                timeout=30,
            )
            if proc.returncode == 0 or not os.path.ismount(str(mount_point)):
                return
            detail = _decode_process_output(proc.stderr) or _decode_process_output(proc.stdout)
            _log("warning", f"卸载 DMG 挂载点重试 ({attempt + 1}/3): {detail}")
        except Exception as exc:
            _log("warning", f"卸载 DMG 挂载点异常 ({attempt + 1}/3): {exc}")
        time.sleep(0.5)


_ACTIVE_SESSION_DIRS_LOCK = threading.Lock()
_ACTIVE_SESSION_DIRS: dict[Path, int] = {}


class MacOSSessionLease:
    """持有单个 macOS 更新暂存会话的活跃租约（跨进程 flock + 进程内引用计数）。

    用于在「准备完成 → 等待点击开始安装」期间保护待安装会话不被同数据目录的
    其他更新准备流程误清理；持有进程异常退出时操作系统会自动释放 flock。
    """

    def __init__(self, session_dir: Path):
        self.session_dir = Path(session_dir).resolve()
        self._lock_fh = None
        self._released = False
        self._acquire()

    def _acquire(self) -> None:
        self.session_dir.mkdir(parents=True, exist_ok=True)
        lock_path = self.session_dir / MACOS_SESSION_LOCK_NAME
        fh = open(lock_path, "ab")
        try:
            if fcntl is not None:
                fcntl.flock(fh.fileno(), fcntl.LOCK_SH)
        except Exception:
            fh.close()
            raise
        self._lock_fh = fh
        with _ACTIVE_SESSION_DIRS_LOCK:
            _ACTIVE_SESSION_DIRS[self.session_dir] = _ACTIVE_SESSION_DIRS.get(self.session_dir, 0) + 1

    def release(self) -> None:
        if self._released:
            return
        self._released = True
        with _ACTIVE_SESSION_DIRS_LOCK:
            count = _ACTIVE_SESSION_DIRS.get(self.session_dir, 0)
            if count <= 1:
                _ACTIVE_SESSION_DIRS.pop(self.session_dir, None)
            else:
                _ACTIVE_SESSION_DIRS[self.session_dir] = count - 1
        fh = self._lock_fh
        self._lock_fh = None
        if fh is not None:
            if fcntl is not None:
                try:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
            try:
                fh.close()
            except OSError:
                pass

    def __del__(self) -> None:
        try:
            self.release()
        except Exception:
            pass


def _is_helper_pid_alive(session_dir: Path) -> bool:
    """判断是否有与该会话绑定的脱离式换包脚本仍在运行。"""
    pid_file = session_dir / MACOS_HELPER_PID_NAME
    if not pid_file.is_file():
        return False
    try:
        lines = pid_file.read_text(encoding="utf-8").strip().splitlines()
        if not lines or not lines[0].strip().isdigit():
            return False
        pid = int(lines[0].strip())
    except OSError:
        return False
    try:
        proc = psutil.Process(pid)
        if not proc.is_running() or proc.status() == psutil.STATUS_ZOMBIE:
            return False
        cmdline = proc.cmdline()
    except (psutil.NoSuchProcess, psutil.ZombieProcess):
        return False
    except psutil.AccessDenied:
        return True
    except Exception:
        return False
    joined = " ".join(cmdline)
    return not joined or session_dir.name in joined or "apply_update.sh" in joined


def _is_session_in_use(session_dir: Path) -> bool:
    """判断暂存会话是否仍被等待安装的界面或正在执行的换包脚本持有。"""
    try:
        resolved = session_dir.resolve()
    except OSError:
        resolved = session_dir
    with _ACTIVE_SESSION_DIRS_LOCK:
        if _ACTIVE_SESSION_DIRS.get(resolved, 0) > 0:
            return True
    if _is_helper_pid_alive(session_dir):
        return True
    lock_path = session_dir / MACOS_SESSION_LOCK_NAME
    if fcntl is not None and lock_path.is_file():
        try:
            with open(lock_path, "rb") as fh:
                try:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError as exc:
                    if exc.errno in (errno.EACCES, errno.EAGAIN):
                        return True
                    return False
                finally:
                    try:
                        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                    except OSError:
                        pass
        except OSError:
            return False
    return False


def _session_has_preserved_backup(session_dir: Path) -> bool:
    """判断暂存目录是否保留着换包回滚失败后的旧应用备份，避免后续清理误删。"""
    marker = session_dir / MACOS_ROLLBACK_BACKUP_MARKER
    if marker.is_file():
        try:
            lines = marker.read_text(encoding="utf-8").strip().splitlines()
            if lines and Path(lines[0]).exists():
                return True
        except OSError:
            return True
    backup_dir = session_dir / "backup"
    if backup_dir.is_dir():
        try:
            if any(backup_dir.iterdir()):
                return True
        except OSError:
            return True
    return False


def cleanup_stale_staging_dirs(
    base_dir: Path,
    *,
    keep_dir: Path | None = None,
    log_fn: LogCallback | None = None,
) -> None:
    """清理已失效的历史 macOS 更新暂存目录，保留活跃会话与未恢复的回滚备份。"""
    if not base_dir.is_dir():
        return
    _log = log_fn or (lambda level, msg: None)
    keep_resolved = keep_dir.resolve() if keep_dir is not None and keep_dir.exists() else None
    try:
        entries = list(base_dir.iterdir())
    except OSError:
        return
    for entry in entries:
        if not entry.is_dir() or not entry.name.startswith("session-"):
            continue
        if keep_resolved is not None:
            try:
                if entry.resolve() == keep_resolved:
                    continue
            except OSError:
                pass
        if _is_session_in_use(entry):
            _log("debug", f"跳过仍处于活跃/待安装状态的暂存目录: {entry}")
            continue
        if _session_has_preserved_backup(entry):
            _log("warning", f"跳过包含未恢复旧应用备份的暂存目录: {entry}")
            continue
        mnt = entry / "mnt"
        if mnt.exists() and os.path.ismount(str(mnt)):
            _detach_mountpoint(mnt, log_fn=_log)
        if mnt.exists() and os.path.ismount(str(mnt)):
            _log("warning", f"跳过仍处于挂载状态的残留目录: {entry}")
            continue
        shutil.rmtree(entry, ignore_errors=True)


def find_running_bundle_pids(
    target_app: Path,
    *,
    exclude_pids: set[int] | None = None,
) -> list[int]:
    """查找当前正在从指定 ``.app`` 内部运行的进程 PID 列表。"""
    excluded = set(exclude_pids or set())
    try:
        prefix = str(target_app.resolve() / "Contents") + os.sep
    except OSError:
        prefix = str(target_app / "Contents") + os.sep

    matched: list[int] = []
    for proc in psutil.process_iter(attrs=["pid", "exe", "cmdline"]):
        pid = proc.info.get("pid")
        if pid is None or pid in excluded:
            continue
        exe = proc.info.get("exe") or ""
        cmdline = proc.info.get("cmdline") or []
        cmd0 = cmdline[0] if cmdline else ""
        for candidate in (exe, cmd0):
            if not candidate:
                continue
            try:
                resolved = str(Path(candidate).resolve())
            except OSError:
                resolved = candidate
            if resolved.startswith(prefix) or candidate.startswith(prefix):
                matched.append(pid)
                break
    return matched


def _redact_url_for_log(url: str | None) -> str:
    """脱敏下载 URL，仅保留协议、主机与路径，不记录签名参数或令牌。"""
    if not url:
        return ""
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}{parts.path}" if parts.scheme and parts.netloc else "<url>"


# ── 脱离主进程运行的 macOS 安装替换脚本 ──────────────────────────────

_MACOS_SWAP_SCRIPT = r"""#!/bin/sh
set -eu

TARGET_APP="$1"
STAGED_APP="$2"
SESSION_DIR="$3"
ORIG_UID="$4"
ORIG_GID="$5"

if [ -z "$TARGET_APP" ] || [ -z "$STAGED_APP" ] || [ -z "$SESSION_DIR" ]; then
    echo "[swap] missing required arguments" >&2
    exit 2
fi
if [ ! -d "$TARGET_APP" ] || [ -L "$TARGET_APP" ]; then
    echo "[swap] invalid target bundle: $TARGET_APP" >&2
    exit 3
fi
if [ ! -d "$STAGED_APP" ] || [ -L "$STAGED_APP" ]; then
    echo "[swap] invalid staged bundle: $STAGED_APP" >&2
    exit 4
fi

TARGET_PARENT=$(dirname "$TARGET_APP")
TARGET_NAME=$(basename "$TARGET_APP")
ROLLBACK_MARKER="$SESSION_DIR/rollback_backup_path.txt"
/bin/rm -f "$ROLLBACK_MARKER" 2>/dev/null || true

TARGET_DEV=$(/usr/bin/stat -f %d "$TARGET_PARENT")
STAGED_DEV=$(/usr/bin/stat -f %d "$STAGED_APP")

SAME_VOL_WORK=""
BACKUP_DIR=""
if [ "$TARGET_DEV" = "$STAGED_DEV" ]; then
    BACKUP_DIR="$SESSION_DIR/backup"
    /bin/mkdir -p "$BACKUP_DIR"
    BACKUP_APP="$BACKUP_DIR/$TARGET_NAME"
    SWAP_SRC="$STAGED_APP"
else
    SAME_VOL_WORK="$TARGET_PARENT/.m7a-update-$$"
    /bin/mkdir -p "$SAME_VOL_WORK"
    SWAP_SRC="$SAME_VOL_WORK/new.app"
    BACKUP_APP="$SAME_VOL_WORK/old.app"
    if ! /usr/bin/ditto "$STAGED_APP" "$SWAP_SRC"; then
        /bin/rm -rf "$SAME_VOL_WORK" 2>/dev/null || true
        echo "[swap] cross-volume ditto failed" >&2
        exit 5
    fi
fi

/bin/rm -rf "$BACKUP_APP" 2>/dev/null || true

if ! /bin/mv "$TARGET_APP" "$BACKUP_APP"; then
    if [ -n "$SAME_VOL_WORK" ]; then
        /bin/rm -rf "$SAME_VOL_WORK" 2>/dev/null || true
    fi
    echo "[swap] failed to move old bundle aside" >&2
    exit 10
fi

if ! /bin/mv "$SWAP_SRC" "$TARGET_APP"; then
    echo "[swap] failed to move new bundle into place; rolling back" >&2
    if /bin/mv "$BACKUP_APP" "$TARGET_APP"; then
        if [ -n "$SAME_VOL_WORK" ]; then
            /bin/rm -rf "$SAME_VOL_WORK" 2>/dev/null || true
        fi
        exit 11
    fi
    echo "[swap] rollback also failed; preserving original bundle backup at: $BACKUP_APP" >&2
    if [ "$(/usr/bin/id -u)" = "0" ] && [ -n "$ORIG_UID" ] && [ -n "$ORIG_GID" ]; then
        /usr/sbin/chown -Rh "$ORIG_UID:$ORIG_GID" "$BACKUP_APP" 2>/dev/null || true
    fi
    (printf '%s\n' "$BACKUP_APP" > "$ROLLBACK_MARKER") 2>/dev/null || true
    if [ "$(/usr/bin/id -u)" = "0" ] && [ -n "$ORIG_UID" ] && [ -n "$ORIG_GID" ]; then
        /usr/sbin/chown "$ORIG_UID:$ORIG_GID" "$ROLLBACK_MARKER" 2>/dev/null || true
    fi
    if [ -n "$SAME_VOL_WORK" ]; then
        /bin/rm -rf "$SWAP_SRC" 2>/dev/null || true
    fi
    exit 12
fi

if [ "$(/usr/bin/id -u)" = "0" ] && [ -n "$ORIG_UID" ] && [ -n "$ORIG_GID" ]; then
    CUR_OWNER=$(/usr/bin/stat -f '%u:%g' "$TARGET_APP" 2>/dev/null || true)
    if [ "$CUR_OWNER" != "$ORIG_UID:$ORIG_GID" ]; then
        /usr/sbin/chown -Rh "$ORIG_UID:$ORIG_GID" "$TARGET_APP" 2>/dev/null || true
    fi
fi

/usr/bin/xattr -drs com.apple.quarantine "$TARGET_APP" 2>/dev/null || true
/usr/bin/touch "$TARGET_APP" 2>/dev/null || true
LSREG="/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"
if [ -x "$LSREG" ]; then
    "$LSREG" -f "$TARGET_APP" 2>/dev/null || true
fi

/bin/rm -rf "$BACKUP_APP" 2>/dev/null || true
if [ -n "$BACKUP_DIR" ]; then
    /bin/rmdir "$BACKUP_DIR" 2>/dev/null || true
fi
if [ -n "$SAME_VOL_WORK" ]; then
    /bin/rm -rf "$SAME_VOL_WORK" 2>/dev/null || true
fi
exit 0
"""

_MACOS_APPLY_SCRIPT = r"""#!/bin/sh
{
set -u

TARGET_APP="$1"
STAGED_APP="$2"
SESSION_DIR="$3"
SWAP_SCRIPT="$4"
WAIT_PID="$5"
START_MINIMIZED="$6"
INTERACTIVE="$7"
RELAUNCH_APP="$8"
CUSTOM_DATA_DIR="$9"
PREFER_ADMIN="${10:-0}"

log_msg() {
    printf '[%s] %s\n' "$(/bin/date '+%Y-%m-%d %H:%M:%S')" "$1"
}

log_msg "macOS updater helper started (pid=$$, wait_pid=$WAIT_PID, target=$TARGET_APP)"
HELPER_PID_FILE="$SESSION_DIR/.helper.pid"
(printf '%s\n' "$$" > "$HELPER_PID_FILE") 2>/dev/null || true

# 1. 等待触发更新的主进程退出（让主程序完成窗口状态与配置保存）
if [ -n "$WAIT_PID" ] && [ "$WAIT_PID" != "0" ]; then
    elapsed=0
    while /bin/kill -0 "$WAIT_PID" 2>/dev/null; do
        if [ "$elapsed" -eq 100 ]; then
            log_msg "wait_pid=$WAIT_PID still running after 20s, sending SIGTERM"
            /bin/kill -TERM "$WAIT_PID" 2>/dev/null || true
        elif [ "$elapsed" -ge 150 ]; then
            log_msg "wait_pid=$WAIT_PID still running after 30s, sending SIGKILL"
            /bin/kill -KILL "$WAIT_PID" 2>/dev/null || true
            /bin/sleep 1
            break
        fi
        /bin/sleep 0.2
        elapsed=$((elapsed + 1))
    done
    log_msg "wait_pid=$WAIT_PID exited"
fi

# 2. 清理仍在目标 .app 内运行的残留进程（如独立任务子进程或另一实例）
BUNDLE_PREFIX="$TARGET_APP/Contents/"
find_bundle_pids() {
    /bin/ps -axo pid=,command= 2>/dev/null | while IFS= read -r line; do
        trimmed=$(printf '%s' "$line" | /usr/bin/sed 's/^[[:space:]]*//')
        pid=${trimmed%%[[:space:]]*}
        cmd=${trimmed#"$pid"}
        cmd=$(printf '%s' "$cmd" | /usr/bin/sed 's/^[[:space:]]*//')
        case "$pid" in
            ''|*[!0-9]*) continue ;;
        esac
        if [ "$pid" = "$$" ]; then
            continue
        fi
        case "$cmd" in
            "$BUNDLE_PREFIX"*) printf '%s\n' "$pid" ;;
        esac
    done
}

remaining=$(find_bundle_pids)
if [ -n "$remaining" ]; then
    log_msg "terminating remaining bundle processes: $(printf '%s' "$remaining" | /usr/bin/tr '\n' ' ')"
    for pid in $remaining; do
        /bin/kill -TERM "$pid" 2>/dev/null || true
    done
    wait_round=0
    while [ "$wait_round" -lt 25 ]; do
        remaining=$(find_bundle_pids)
        if [ -z "$remaining" ]; then
            break
        fi
        /bin/sleep 0.2
        wait_round=$((wait_round + 1))
    done
    remaining=$(find_bundle_pids)
    if [ -n "$remaining" ]; then
        log_msg "force killing stubborn bundle processes: $(printf '%s' "$remaining" | /usr/bin/tr '\n' ' ')"
        for pid in $remaining; do
            /bin/kill -KILL "$pid" 2>/dev/null || true
        done
        /bin/sleep 0.5
    fi
fi

ORIG_UID=$(/usr/bin/stat -f '%u' "$TARGET_APP" 2>/dev/null || true)
ORIG_GID=$(/usr/bin/stat -f '%g' "$TARGET_APP" 2>/dev/null || true)

run_privileged_swap() {
    /usr/bin/osascript \
        -e 'on run argv' \
        -e 'set cmd to quoted form of (item 1 of argv)' \
        -e 'repeat with i from 2 to count of argv' \
        -e 'set cmd to cmd & " " & quoted form of (item i of argv)' \
        -e 'end repeat' \
        -e 'do shell script cmd with administrator privileges' \
        -e 'end run' \
        -- /bin/sh "$SWAP_SCRIPT" "$TARGET_APP" "$STAGED_APP" "$SESSION_DIR" "$ORIG_UID" "$ORIG_GID"
}

relaunch_target() {
    if [ "$RELAUNCH_APP" != "1" ]; then
        return 0
    fi
    unset PYINSTALLER_RESET_ENVIRONMENT MARCH7TH_CONFIG_READONLY M7A_SESSION_LAYOUT
    if [ "$START_MINIMIZED" = "1" ] && [ -n "$CUSTOM_DATA_DIR" ]; then
        /usr/bin/open -n "$TARGET_APP" --args --start-minimized-to-tray --data-dir "$CUSTOM_DATA_DIR" && return 0
        /usr/bin/nohup "$TARGET_APP/Contents/MacOS/March7th Assistant" --start-minimized-to-tray --data-dir "$CUSTOM_DATA_DIR" >/dev/null 2>&1 &
    elif [ "$START_MINIMIZED" = "1" ]; then
        /usr/bin/open -n "$TARGET_APP" --args --start-minimized-to-tray && return 0
        /usr/bin/nohup "$TARGET_APP/Contents/MacOS/March7th Assistant" --start-minimized-to-tray >/dev/null 2>&1 &
    elif [ -n "$CUSTOM_DATA_DIR" ]; then
        /usr/bin/open -n "$TARGET_APP" --args --data-dir "$CUSTOM_DATA_DIR" && return 0
        /usr/bin/nohup "$TARGET_APP/Contents/MacOS/March7th Assistant" --data-dir "$CUSTOM_DATA_DIR" >/dev/null 2>&1 &
    else
        /usr/bin/open -n "$TARGET_APP" && return 0
        /usr/bin/nohup "$TARGET_APP/Contents/MacOS/March7th Assistant" >/dev/null 2>&1 &
    fi
}

# 3. 执行原子替换（无权限时交互模式自动拉起 macOS 原生管理员授权对话框）
swap_ok=0
swap_rc=1
if [ "$PREFER_ADMIN" = "1" ]; then
    if [ "$INTERACTIVE" = "1" ]; then
        log_msg "target requires elevated permissions, requesting administrator authorization"
        if run_privileged_swap; then
            swap_ok=1
            swap_rc=0
        else
            swap_rc=$?
        fi
    else
        log_msg "target requires elevated permissions in non-interactive mode; aborting swap"
    fi
else
    if /bin/sh "$SWAP_SCRIPT" "$TARGET_APP" "$STAGED_APP" "$SESSION_DIR" "$ORIG_UID" "$ORIG_GID"; then
        swap_ok=1
        swap_rc=0
    else
        swap_rc=$?
        if [ "$INTERACTIVE" = "1" ] && [ -d "$TARGET_APP" ]; then
            log_msg "unprivileged swap failed (rc=$swap_rc), retrying with administrator authorization"
            if run_privileged_swap; then
                swap_ok=1
                swap_rc=0
            else
                swap_rc=$?
            fi
        fi
    fi
fi

if [ "$swap_ok" != "1" ]; then
    ROLLBACK_MARKER="$SESSION_DIR/rollback_backup_path.txt"
    if [ ! -d "$TARGET_APP" ] || [ "$swap_rc" = "12" ] || [ -f "$ROLLBACK_MARKER" ]; then
        BACKUP_PATH=""
        if [ -f "$ROLLBACK_MARKER" ]; then
            BACKUP_PATH=$(/usr/bin/head -n 1 "$ROLLBACK_MARKER" 2>/dev/null || true)
        fi
        if [ -z "$BACKUP_PATH" ]; then
            TARGET_NAME=$(basename "$TARGET_APP")
            if [ -d "$SESSION_DIR/backup/$TARGET_NAME" ]; then
                BACKUP_PATH="$SESSION_DIR/backup/$TARGET_NAME"
                (printf '%s\n' "$BACKUP_PATH" > "$ROLLBACK_MARKER") 2>/dev/null || true
            else
                BACKUP_PATH="$SESSION_DIR/backup"
            fi
        fi
        log_msg "bundle replacement failed and rollback did not restore target (rc=$swap_rc); original app backup preserved at: $BACKUP_PATH"
        /bin/rm -f "$HELPER_PID_FILE" 2>/dev/null || true
        if [ "$INTERACTIVE" = "1" ]; then
            /usr/bin/osascript \
                -e 'on run argv' \
                -e 'set backupPath to item 1 of argv' \
                -e 'display alert "March7th Assistant" message ("未能完成应用替换，且未能自动恢复原有应用。旧版应用备份已保留在以下路径：" & return & backupPath & return & return & "请将其移回安装目录，或前往发布页重新下载安装包（您的用户数据未受影响）。") as critical' \
                -e 'end run' \
                -- "$BACKUP_PATH" >/dev/null 2>&1 || true
        fi
        exit 12
    fi

    log_msg "bundle replacement failed; original app remains intact"
    /bin/rm -rf "$SESSION_DIR" 2>/dev/null || true
    if [ "$INTERACTIVE" = "1" ]; then
        /usr/bin/osascript -e 'display alert "March7th Assistant" message "未能完成应用替换（可能取消了系统授权或目标目录不可写）。原有应用未受影响，请稍后重试或前往发布页手动下载安装包。" as warning' >/dev/null 2>&1 || true
        relaunch_target || true
    fi
    exit 1
fi

log_msg "bundle replacement succeeded"
/bin/sleep 0.3
if [ "$RELAUNCH_APP" = "1" ]; then
    log_msg "relaunching updated application (minimized=$START_MINIMIZED)"
    relaunch_target || log_msg "warning: relaunch returned non-zero"
fi

/bin/rm -rf "$SESSION_DIR" 2>/dev/null || true
log_msg "macOS updater helper completed"
exit 0
}
"""


def _build_helper_env() -> dict[str, str]:
    """为脱离主进程的 macOS 更新脚本构造干净环境，移除 PyInstaller 与 Qt 注入变量。"""
    keep_prefixes = ("LC_",)
    keep_exact = {"HOME", "USER", "LOGNAME", "TMPDIR", "LANG", "XDG_DATA_HOME", "SSH_AUTH_SOCK"}
    env: dict[str, str] = {
        "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
    }
    for key, value in os.environ.items():
        if key in keep_exact or any(key.startswith(prefix) for prefix in keep_prefixes):
            env[key] = value
    return env


def write_macos_helper_scripts(session_dir: Path) -> tuple[Path, Path]:
    """在更新暂存目录写出静态且无路径插值的安装替换脚本，并返回 (apply_script, swap_script)。"""
    session_dir.mkdir(parents=True, exist_ok=True)
    swap_script = session_dir / "swap_bundle.sh"
    apply_script = session_dir / "apply_update.sh"
    swap_script.write_text(_MACOS_SWAP_SCRIPT, encoding="utf-8", newline="\n")
    apply_script.write_text(_MACOS_APPLY_SCRIPT, encoding="utf-8", newline="\n")
    os.chmod(swap_script, 0o700)
    os.chmod(apply_script, 0o700)
    return apply_script, swap_script


def launch_macos_finalize_helper(
    staged_app_path: str | Path,
    *,
    target_app_path: str | Path | None = None,
    wait_pid: int | None = None,
    start_minimized_to_tray: bool = False,
    interactive: bool = True,
    relaunch_app: bool = True,
    custom_data_dir: str | None = None,
    log_file_path: str | Path | None = None,
) -> subprocess.Popen:
    """启动脱离当前会话的 macOS 安装替换进程，供旧主程序退出后执行原子换包与重启。"""
    staged_app = Path(staged_app_path).resolve()
    target_app = check_macos_update_environment(
        Path(target_app_path) if target_app_path is not None else None,
        interactive=interactive,
    )

    if not staged_app.is_dir() or staged_app.is_symlink():
        raise UpdateError(tr("暂存的新版本应用包不存在，请重新下载更新"))

    # staged_app 通常位于 <session_dir>/staged/March7th Assistant.app
    session_dir = staged_app.parent.parent if staged_app.parent.name == "staged" else staged_app.parent
    apply_script, swap_script = write_macos_helper_scripts(session_dir)

    prefer_admin = "1" if needs_admin_privileges(target_app) else "0"
    if custom_data_dir is None:
        current_layout = paths.layout()
        resolved_custom_data = str(current_layout.root) if current_layout.mode == "custom" else ""
    else:
        resolved_custom_data = custom_data_dir

    if log_file_path is None:
        logs_root = Path(paths.logs_dir())
        logs_root.mkdir(parents=True, exist_ok=True)
        log_path = logs_root / MACOS_UPDATER_LOG_NAME
    else:
        log_path = Path(log_file_path)
        log_path.parent.mkdir(parents=True, exist_ok=True)

    command = [
        "/bin/sh",
        str(apply_script),
        str(target_app),
        str(staged_app),
        str(session_dir),
        str(swap_script),
        str(wait_pid or 0),
        "1" if start_minimized_to_tray else "0",
        "1" if interactive else "0",
        "1" if relaunch_app else "0",
        resolved_custom_data,
        prefer_admin,
    ]

    with open(log_path, "ab") as log_stream:
        proc = subprocess.Popen(
            command,
            cwd="/",
            env=_build_helper_env(),
            stdin=subprocess.DEVNULL,
            stdout=log_stream,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            close_fds=True,
        )
    try:
        (session_dir / MACOS_HELPER_PID_NAME).write_text(f"{proc.pid}\n", encoding="utf-8")
    except OSError:
        pass
    return proc


# ── macOS 更新引擎 ────────────────────────────────────────────────────

class MacOSUpdateEngine:
    """macOS 打包版（.app）更新引擎，接口与 ``UpdateEngine`` 对齐。"""

    def __init__(
        self,
        logger=None,
        progress_callback: ProgressCallback | None = None,
        log_callback: LogCallback | None = None,
        checksum_in_subprocess: bool = False,
        recovery_callback: Callable[[DownloadRecovery], None] | None = None,
        *,
        expected_version: str | None = None,
        target_app_path: Path | None = None,
        cache_root: Path | None = None,
        interactive: bool = True,
        verify_codesign: bool = True,
        allow_same_version: bool = False,
    ):
        del checksum_in_subprocess
        self.logger = log if logger is None else logger
        self.progress_callback = progress_callback
        self.recovery_callback = recovery_callback
        self.log_callback = log_callback

        self.cache_root = (
            Path(cache_root)
            if cache_root is not None
            else Path(paths.cache_dir()) / MACOS_UPDATE_CACHE_SUBDIR
        )
        self.cache_root.mkdir(parents=True, exist_ok=True)
        self.session_dir: Path | None = None
        self._session_lease: MacOSSessionLease | None = None

        self.target_app_path = target_app_path
        self.interactive = interactive
        self.verify_codesign = verify_codesign
        self.allow_same_version = allow_same_version

        self.download_url: str | None = None
        self.file_name: str | None = None
        self.sha256: str = ""
        self.expected_version: str | None = expected_version
        self.download_file_path: str | None = None
        self.extract_folder_path: str | None = None

        self._cancel_requested = False
        self._active_downloader: Downloader | None = None
        self._state_lock = threading.Lock()

        self._log("debug", f"MacOSUpdateEngine 初始化，缓存根目录: {self.cache_root}")

    def set_package(
        self,
        download_url: str,
        file_name: str,
        sha256: str | None = None,
        expected_version: str | None = None,
    ):
        self.download_url = download_url
        self.file_name = file_name
        self.sha256 = sha256 or ""
        if expected_version is not None:
            self.expected_version = expected_version
        self._log("debug", f"设置 macOS 更新包: {file_name} ({_redact_url_for_log(download_url)})")

    def set_update_info(self, info: UpdateInfo):
        self.set_package(info.url, info.file_name, info.sha256, expected_version=info.version)

    def check_and_set_update(
        self,
        source: str = "GitHub",
        cdk: str = "",
        prerelease: bool = False,
        full: bool = True,
    ) -> str | None:
        self._log("info", "开始检测 macOS 更新")
        try:
            info = check_for_update(source, cdk, prerelease, full)
        except Exception as exc:
            self._log("error", f"检测更新失败: {exc}")
            raise UpdateError(tr("检测更新失败")) from exc

        if info is None:
            self._log("info", "当前已是最新版本")
            return None

        self.set_update_info(info)
        self._log("info", f"发现新版本: {info.version} ({info.source})")
        return info.url

    def _emit_progress(
        self,
        stage: UpdateStage,
        message: str,
        current: int | None = None,
        total: int | None = None,
        indeterminate: bool = False,
    ):
        if self.progress_callback:
            self.progress_callback(UpdateProgress(stage, message, current, total, indeterminate))

    def _log(self, level: str, message: str):
        if self.log_callback:
            self.log_callback(level, message)
        if self.logger:
            method = getattr(self.logger, level, None)
            if callable(method):
                method(message)

    def request_cancel(self):
        with self._state_lock:
            self._cancel_requested = True
        if self._active_downloader is not None:
            self._active_downloader.request_cancel()

    def _check_cancelled(self):
        with self._state_lock:
            if self._cancel_requested:
                raise UpdateCancelledError(tr("更新已取消"))

    def _acquire_prepare_lock(self):
        lock_path = self.cache_root / "update.lock"
        lock_fh = open(lock_path, "a+", encoding="utf-8")
        if fcntl is not None:
            try:
                fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                lock_fh.close()
                if exc.errno in (errno.EACCES, errno.EAGAIN):
                    raise UpdateError(tr("已有更新任务正在进行中，请稍候")) from exc
                raise
        return lock_fh

    def take_session_lease(self) -> MacOSSessionLease | None:
        """移交当前暂存会话的活跃租约所有权（供 GUI 等待开始安装期间持有）。"""
        lease = self._session_lease
        self._session_lease = None
        return lease

    def release_session_lease(self) -> None:
        """释放当前暂存会话的活跃租约。"""
        lease = self._session_lease
        self._session_lease = None
        if lease is not None:
            lease.release()

    def _create_session_dir(self) -> Path:
        self.release_session_lease()
        token = f"session-{int(time.time())}-{os.getpid()}-{secrets.token_hex(4)}"
        session = self.cache_root / token
        session.mkdir(parents=True, exist_ok=True)
        self.session_dir = session
        self._session_lease = MacOSSessionLease(session)
        return session

    def _cleanup_current_session(self):
        self.release_session_lease()
        session = self.session_dir
        if session is None or not session.exists():
            return
        mnt = session / "mnt"
        if mnt.exists() and os.path.ismount(str(mnt)):
            _detach_mountpoint(mnt, log_fn=self._log)
        if not (mnt.exists() and os.path.ismount(str(mnt))):
            shutil.rmtree(session, ignore_errors=True)

    def download_with_progress(self):
        if not self.download_url or not self.file_name:
            raise UpdateError(tr("更新包信息不完整"))
        if self.session_dir is None:
            self._create_session_dir()
        assert self.session_dir is not None

        self._check_cancelled()
        self.download_file_path = str(self.session_dir / self.file_name)
        self._emit_progress(UpdateStage.DOWNLOAD, tr("正在下载更新包..."), indeterminate=True)

        downloader = Downloader(
            url=self.download_url,
            dest_path=self.download_file_path,
            file_name=self.file_name,
            sha256=self.sha256,
            checksum_in_subprocess=False,
            aria2_path=None,
            log_fn=self._log,
            recovery_fn=self.recovery_callback,
            progress_fn=lambda cur, tot: self._emit_progress(
                UpdateStage.DOWNLOAD, tr("正在下载更新包..."), cur, tot, tot is None
            ),
            cancel_check=self._check_cancelled,
        )
        self._active_downloader = downloader
        try:
            downloader.download()
        except UpdateCancelledError:
            raise
        except DownloadError as exc:
            raise UpdateError(str(exc) or tr("更新失败")) from exc
        finally:
            self._active_downloader = None

        self.file_name = downloader.file_name
        self.download_file_path = downloader.dest_path

        dmg_path = Path(self.download_file_path)
        verify_udif_dmg(dmg_path)
        if dmg_path.suffix.lower() != ".dmg":
            renamed = dmg_path.with_name(f"{dmg_path.stem}.dmg")
            dmg_path.replace(renamed)
            self.download_file_path = str(renamed)
            self.file_name = renamed.name

    def extract_file(self):
        if not self.download_file_path:
            raise UpdateError(tr("更新包信息不完整"))
        if self.session_dir is None:
            self.session_dir = Path(self.download_file_path).parent

        dmg_path = Path(self.download_file_path)
        verify_udif_dmg(dmg_path)
        self._check_cancelled()

        target_app = check_macos_update_environment(self.target_app_path, interactive=self.interactive)
        mount_point = self.session_dir / "mnt"
        staged_root = self.session_dir / "staged"
        mount_point.mkdir(parents=True, exist_ok=True)
        staged_root.mkdir(parents=True, exist_ok=True)

        self._emit_progress(UpdateStage.EXTRACT, tr("正在挂载并解压 macOS 安装包..."), indeterminate=True)
        self._log("info", f"正在挂载 DMG: {dmg_path.name}")

        mounted = False
        try:
            self._attach_dmg(dmg_path, mount_point)
            mounted = True
            self._check_cancelled()

            source_app = find_app_bundle_in_mount(mount_point)
            staged_app = staged_root / source_app.name
            if staged_app.exists():
                shutil.rmtree(staged_app, ignore_errors=True)

            self._log("info", f"正在提取应用包: {source_app.name}")
            try:
                _run_subprocess_with_cancel(
                    [_SYSTEM_DITTO, str(source_app), str(staged_app)],
                    cancel_check=self._check_cancelled,
                    capture_output=True,
                )
            except subprocess.CalledProcessError as exc:
                detail = _decode_process_output(exc.stderr) or _decode_process_output(exc.stdout)
                self._log("error", f"ditto 解压应用包失败: {detail}")
                raise UpdateError(tr("解压 macOS 安装包失败，请检查磁盘空间后重试")) from exc
        finally:
            if mounted or os.path.ismount(str(mount_point)):
                _detach_mountpoint(mount_point, log_fn=self._log)
            shutil.rmtree(mount_point, ignore_errors=True)

        self._check_cancelled()
        self._emit_progress(UpdateStage.EXTRACT, tr("正在校验新版本应用完整性..."), indeterminate=True)
        local_version = ""
        target_version_file = target_app / "Contents" / "Resources" / "assets" / "config" / "version.txt"
        if target_version_file.is_file():
            try:
                local_version = target_version_file.read_text(encoding="utf-8").strip()
            except OSError:
                local_version = ""
        if not local_version:
            local_version = get_local_version()
        validate_staged_macos_app(
            staged_app,
            current_version=local_version,
            expected_version=self.expected_version,
            verify_codesign=self.verify_codesign,
            allow_same_version=self.allow_same_version,
            cancel_check=self._check_cancelled,
            log_fn=self._log,
        )

        # 借鉴 Sparkle：在主程序退出前提前清除隔离属性、同步标签并刷新时间戳。
        clear_quarantine_attribute(staged_app, log_fn=self._log)
        preserve_bundle_metadata(target_app, staged_app, log_fn=self._log)

        self.extract_folder_path = str(staged_app)
        self._log("info", f"macOS 更新包暂存就绪: {staged_app}")

    def _attach_dmg(self, dmg_path: Path, mount_point: Path) -> None:
        command = [
            _SYSTEM_HDIUTIL,
            "attach",
            str(dmg_path),
            "-mountpoint",
            str(mount_point),
            "-nobrowse",
            "-noautoopen",
            "-readonly",
            "-noverify",
            "-stdinpass",
        ]
        process = subprocess.Popen(
            command,
            cwd="/",
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=False,
        )
        out_buf: dict[str, bytes] = {"data": b""}
        err_buf: dict[str, bytes] = {"data": b""}
        threads: list[threading.Thread] = []
        for stream, target in ((process.stdout, out_buf), (process.stderr, err_buf)):
            if stream is not None:
                thread = threading.Thread(target=_drain_pipe, args=(stream, target), daemon=True)
                thread.start()
                threads.append(thread)
        try:
            if process.stdin is not None:
                try:
                    # 借鉴 Sparkle SUDiskImageUnarchiver：同时喂入空口令终止符与许可协议确认，防止阻塞等待输入。
                    process.stdin.write(b"\0yes\n")
                    process.stdin.close()
                except OSError:
                    pass
            while True:
                self._check_cancelled()
                ret = process.poll()
                if ret is not None:
                    for thread in threads:
                        thread.join(timeout=5.0)
                    if ret != 0:
                        detail = _decode_process_output(err_buf["data"]) or _decode_process_output(out_buf["data"])
                        self._log("error", f"hdiutil 挂载失败 (exit={ret}): {detail}")
                        raise UpdateError(tr("无法挂载 macOS 安装包（.dmg），文件可能已损坏"))
                    return
                time.sleep(0.1)
        except Exception:
            try:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=2)
            except Exception:
                pass
            for thread in threads:
                thread.join(timeout=2.0)
            raise

    def prepare_update(self) -> bool:
        """准备 macOS 更新：环境预检 → 下载校验 → 挂载解压 → 包体与签名校验。"""
        self._log("info", "开始准备 macOS 更新")
        self._check_cancelled()

        lock_fh = self._acquire_prepare_lock()
        try:
            self._emit_progress(UpdateStage.PREPARE, tr("正在检查更新环境..."), indeterminate=True)
            check_macos_update_environment(self.target_app_path, interactive=self.interactive)

            if not self.download_url or not self.file_name:
                if not self.check_and_set_update():
                    return False

            self._check_cancelled()
            self._create_session_dir()
            cleanup_stale_staging_dirs(self.cache_root, keep_dir=self.session_dir, log_fn=self._log)

            self._check_cancelled()
            self.download_with_progress()
            self._check_cancelled()
            self.extract_file()
            return True
        except Exception:
            self._cleanup_current_session()
            raise
        finally:
            if fcntl is not None:
                try:
                    fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
            lock_fh.close()
