"""更新引擎。

负责协调下载 → 解压 → 终止进程 → 覆盖 → 清理 → 启动的完整更新流程。
不直接处理网络请求和压缩包解析，而是委托给 downloader / extractor 模块。
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from enum import Enum
from itertools import batched
from pathlib import Path
from typing import Callable

import psutil

from utils import paths
from module.localization import tr
from module.logger import log
from module.update.downloader import Downloader, DownloadError, DownloadRecovery, format_size
from module.update.extractor import (
    extract as extract_archive,
    strip_windows_long_path,
    to_windows_long_path,
)
from module.update.version_check import UpdateInfo, check_for_update


def _resolve_clean_path(path: str | Path) -> Path:
    """在支持 Windows 长路径的前提下规范化并解析符号链接，返回不带 ``\\\\?\\`` 前缀的 Path。"""
    return Path(strip_windows_long_path(os.path.realpath(to_windows_long_path(str(path)))))


def _clean_abs_path(path: str | Path) -> str:
    """返回规范化且不带 Windows ``\\\\?\\`` 前缀的绝对路径字符串。"""
    raw = strip_windows_long_path(str(path))
    if not raw:
        return ""
    return strip_windows_long_path(os.path.normpath(os.path.abspath(raw)))


def _normalize_compare_path(path: str | Path) -> str:
    """返回可用于跨长路径前缀、大小写不敏感比较的规范路径。"""
    return os.path.normcase(_clean_abs_path(path))


FILE_COMPARE_CHUNK_SIZE = 64 * 1024
FILE_COMPARE_WORKERS = 4
FILE_COMPARE_BATCH_SIZE = 64

# 更新流程中需要重点盯防的用户数据文件（损坏/丢失即用户可感知的故障）
USER_DATA_MARKERS = (*paths.LEGACY_MARKERS, paths.USERDATA)


def describe_path(path: str) -> str:
    """返回文件的简要指纹（大小/sha256 前 12 位），用于更新前后对比用户数据文件"""
    try:
        with open(to_windows_long_path(path), "rb") as f:
            data = f.read()
    except OSError as e:
        return f"<读取失败: {e}>"
    return f"size={len(data)} sha256={hashlib.sha256(data).hexdigest()[:12]}"


def build_independent_process_env() -> dict[str, str]:
    env = os.environ.copy()
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    # 避免 Qt 环境变量干扰重启后的主程序
    for _qt_key in ('QT_PLUGIN_PATH', 'QT_QPA_PLATFORM_PLUGIN_PATH', 'QML2_IMPORT_PATH', 'QT_QPA_FONTDIR'):
        env.pop(_qt_key, None)
    return env


# ── 阶段与进度 ───────────────────────────────────────────────────────

class UpdateStage(str, Enum):
    PREPARE = "prepare"
    DOWNLOAD = "download"
    EXTRACT = "extract"
    TERMINATE = "terminate"
    COVER = "cover"
    CLEANUP = "cleanup"
    LAUNCH = "launch"
    DONE = "done"


class UpdateProgress:
    __slots__ = ("stage", "message", "current", "total", "indeterminate")

    def __init__(
        self,
        stage: UpdateStage,
        message: str,
        current: int | None = None,
        total: int | None = None,
        indeterminate: bool = False,
    ):
        self.stage = stage
        self.message = message
        self.current = current
        self.total = total
        self.indeterminate = indeterminate


# ── 异常 ─────────────────────────────────────────────────────────────

class UpdateError(RuntimeError):
    """更新流程基础异常。"""


class UpdateBlockedError(UpdateError):
    """更新流程被占用文件阻塞。"""

    def __init__(self, message: str, locked_files: list[str] | None = None):
        super().__init__(message)
        self.locked_files = locked_files or []


class UpdateCancelledError(UpdateError):
    """更新流程被用户取消。"""


# ── 回调类型 ─────────────────────────────────────────────────────────

ProgressCallback = Callable[[UpdateProgress], None]
LogCallback = Callable[[str, str], None]


# ── 引擎 ─────────────────────────────────────────────────────────────

class UpdateEngine:
    """共享更新引擎，供 GUI 更新器、独立更新程序和其他入口复用。"""

    def __init__(
        self,
        logger=None,
        progress_callback: ProgressCallback | None = None,
        log_callback: LogCallback | None = None,
        checksum_in_subprocess: bool = False,
        recovery_callback: Callable[[DownloadRecovery], None] | None = None,
    ):
        self.logger = log if logger is None else logger
        self.progress_callback = progress_callback
        self.recovery_callback = recovery_callback
        self.log_callback = log_callback
        self.checksum_in_subprocess = checksum_in_subprocess

        # 需要终止的进程名
        self.process_names = [
            "March7th Assistant.exe",
            "March7th Launcher.exe",
            "m7a.exe",
            "flet.exe",
            "gui.exe",
            "Fhoe-Rail.exe",
            "chromedriver.exe",
            "PaddleOCR-json.exe",
        ]

        # 路径
        self.temp_path = _clean_abs_path(paths.cache_dir())
        os.makedirs(to_windows_long_path(self.temp_path), exist_ok=True)
        self.cover_folder_path = _clean_abs_path("./")
        self.exe_path = _clean_abs_path("./assets/binary/7za.exe")
        self.aria2_path = _clean_abs_path("./assets/binary/aria2c.exe")

        # 更新包信息
        self.download_url: str | None = None
        self.file_name: str | None = None
        self.sha256: str = ""
        self.download_file_path: str | None = None
        self.extract_folder_path: str | None = None
        self.self_backup_path: str | None = None

        # 取消与子进程管理
        self._cancel_requested = False
        self._active_downloader: Downloader | None = None
        self._state_lock = threading.Lock()

        self._log("debug", f"UpdateEngine 初始化，临时路径: {self.temp_path}")

    # ── 包配置 ───────────────────────────────────────────────────────

    def set_package(self, download_url: str, file_name: str, sha256: str | None = None):
        """设置更新包的下载 URL 和文件名。"""
        self.download_url = download_url
        self.file_name = file_name
        self.sha256 = sha256 or ""
        self.download_file_path = os.path.join(self.temp_path, file_name)
        self.extract_folder_path = os.path.join(
            self.temp_path, file_name.rsplit(".", 1)[0]
        )
        self._log("debug", f"设置更新包: {file_name}")

    def set_local_package(self, file_name: str, extract_folder_path: str | None = None):
        """设置已下载的本地更新包（用于 finalize 模式）。"""
        self.download_url = None
        self.file_name = file_name
        self.sha256 = ""
        self.download_file_path = os.path.join(self.temp_path, file_name)
        self.extract_folder_path = (
            strip_windows_long_path(extract_folder_path)
            if extract_folder_path
            else os.path.join(self.temp_path, file_name.rsplit(".", 1)[0])
        )
        self._log("debug", f"设置本地更新包: {file_name}")

    def set_update_info(self, info: UpdateInfo):
        """从 UpdateInfo（check_for_update 的结果）设置更新包。"""
        self.set_package(info.url, info.file_name, info.sha256)

    # ── 版本与更新检测 ───────────────────────────────────────────────

    def get_local_version(self) -> str:
        """获取本地版本号。"""
        try:
            base_dir = getattr(self, "cover_folder_path", "./")
            version_file = os.path.join(base_dir, "assets", "config", "version.txt")
            with open(to_windows_long_path(version_file), "r", encoding="utf-8") as f:
                return f.read().strip()
        except Exception:
            return ""

    def check_and_set_update(
        self,
        source: str = "GitHub",
        cdk: str = "",
        prerelease: bool = False,
        full: bool = True,
    ) -> str | None:
        """检测更新并自动设置更新包信息。

        返回下载 URL 如果有新版本；返回 None 如果已是最新。
        """
        self._log("info", "开始检测更新")
        try:
            info = check_for_update(source, cdk, prerelease, full)
        except Exception as e:
            self._log("error", f"检测更新失败: {e}")
            raise UpdateError(tr("检测更新失败")) from e

        if info is None:
            self._log("info", "当前已是最新版本")
            return None

        self.set_update_info(info)
        self._log("info", f"发现新版本: {info.version} ({info.source})")
        return info.url

    # ── 进度与日志 ───────────────────────────────────────────────────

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

    # ── 取消控制 ─────────────────────────────────────────────────────

    def request_cancel(self):
        with self._state_lock:
            self._cancel_requested = True
        if self._active_downloader:
            self._active_downloader.request_cancel()

    def _check_cancelled(self):
        with self._state_lock:
            if self._cancel_requested:
                raise UpdateCancelledError(tr("更新已取消"))

    # ── 下载 ─────────────────────────────────────────────────────────

    def download_with_progress(self):
        """下载更新包（支持断点续传，失败后自动切换 aria2）。"""
        self._require_package()
        self._check_cancelled()
        self._emit_progress(UpdateStage.DOWNLOAD, tr("正在下载更新包..."), indeterminate=True)

        downloader = Downloader(
            url=self.download_url,
            dest_path=self.download_file_path,
            file_name=self.file_name,
            sha256=self.sha256,
            checksum_in_subprocess=self.checksum_in_subprocess,
            aria2_path=self.aria2_path,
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
        except DownloadError as e:
            raise UpdateError(str(e) or tr("更新失败")) from e
        finally:
            self._active_downloader = None

        # 下载完成后同步可能被更新的文件名
        self.file_name = downloader.file_name
        self.download_file_path = downloader.dest_path
        self.extract_folder_path = os.path.join(
            self.temp_path, downloader.file_name.rsplit(".", 1)[0]
        )

    # ── 解压 ─────────────────────────────────────────────────────────

    def extract_file(self):
        """解压下载的更新包。"""
        self._require_package()
        self._check_cancelled()
        self._emit_progress(UpdateStage.EXTRACT, tr("正在解压更新包..."), indeterminate=True)

        result = extract_archive(
            self.download_file_path,
            self.temp_path,
            exe_path=self.exe_path,
            log_fn=self._log,
            cancel_check=self._check_cancelled,
        )
        self.extract_folder_path = result
        self._check_cancelled()

    # ── 终止进程 ─────────────────────────────────────────────────────

    def terminate_processes(self):
        """终止所有相关进程。"""
        self._emit_progress(UpdateStage.TERMINATE, tr("正在关闭相关进程..."), indeterminate=True)
        self._log("info", "开始终止相关进程")
        count = 0
        for proc in psutil.process_iter(attrs=["pid", "name"]):
            self._check_cancelled()
            if proc.info["name"] in self.process_names:
                self._log("debug", f"终止: {proc.info['name']} (PID={proc.info['pid']})")
                try:
                    proc.terminate()
                    proc.wait(10)
                    count += 1
                except (psutil.NoSuchProcess, psutil.TimeoutExpired, psutil.AccessDenied):
                    pass
        self._log("info", f"终止完成，共 {count} 个进程")
        # 被强杀的进程可能正在写配置，记录此刻的用户数据状态便于事后定责
        self._log("info", f"[config-snapshot] 进程终止后用户数据: {self._describe_user_data()}")

    def wait_for_process_exit(
        self, pid: int | None, timeout: float = 30.0, poll_interval: float = 0.2
    ) -> bool:
        """等待指定进程退出。"""
        if not pid:
            return True

        self._emit_progress(UpdateStage.PREPARE, tr("正在等待主程序退出..."), indeterminate=True)
        self._log("info", f"正在等待主程序退出... PID={pid}")

        try:
            process = psutil.Process(pid)
        except psutil.NoSuchProcess:
            return True

        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self._check_cancelled()
            try:
                process.wait(timeout=min(poll_interval, max(0.05, deadline - time.monotonic())))
                return True
            except psutil.TimeoutExpired:
                continue
            except psutil.NoSuchProcess:
                return True

        self._log("warning", "等待主程序退出超时，尝试继续处理")
        return False

    # ── 覆盖安装 ─────────────────────────────────────────────────────

    def cover_folder(self):
        """将解压后的文件覆盖到应用目录。"""
        self._check_cancelled()
        self._emit_progress(UpdateStage.COVER, tr("正在扫描更新文件..."), indeterminate=True)
        self._log("info", "开始覆盖安装")
        self._log("info", f"[config-snapshot] 覆盖前用户数据: {self._describe_user_data()}")

        started = time.monotonic()
        files = self._get_files_to_overwrite()
        scanned = time.monotonic()
        self._log("debug", f"扫描到 {len(files)} 个更新文件，耗时 {scanned - started:.2f} 秒")
        files = self._filter_changed_files(files)
        self._check_cancelled()
        compared = time.monotonic()
        self._log("debug", f"比对完成，需覆盖 {len(files)} 个文件，耗时 {compared - scanned:.2f} 秒")

        if not files:
            self._log("info", f"覆盖完成: {self.cover_folder_path}")
            return

        locked = self._check_target_files_locked(files)
        self._log("debug", f"检测到 {len(locked)} 个占用文件，耗时 {time.monotonic() - compared:.2f} 秒")
        if locked:
            raise UpdateBlockedError(
                tr("以下目标文件正在被占用，暂时无法覆盖。请打开任务管理器尝试关闭相关进程后重试，或直接重启电脑后再试。"),
                locked,
            )

        self._emit_progress(UpdateStage.COVER, tr("正在覆盖安装新版本..."), 0, len(files))

        # 分离"自身文件"和"其他文件"
        self_path = self._get_self_path()
        others = []
        self_items = []
        for src, dest in files:
            if self_path and _normalize_compare_path(dest) == self_path:
                self_items.append((src, dest))
            else:
                others.append((src, dest))

        created_dirs: set[str] = set()

        # 先覆盖其他文件
        completed = 0
        completed = self._overwrite_files(others, completed, len(files), created_dirs)

        # 重命名自身
        if not self._ensure_self_renamed(files):
            self_display = self._get_self_raw_path() or strip_windows_long_path(sys.argv[0])
            raise UpdateBlockedError(
                tr("无法为当前更新程序创建备份，请关闭占用后重试"), [self_display]
            )

        # 再覆盖自身文件
        completed = self._overwrite_files(self_items, completed, len(files), created_dirs)

        self._log("info", f"覆盖完成: {self.cover_folder_path}")
        self._log("info", f"[config-snapshot] 覆盖后用户数据: {self._describe_user_data()}")

    # ── 清理 ─────────────────────────────────────────────────────────

    def cleanup(self):
        """清理临时文件。"""
        self._check_cancelled()
        self._emit_progress(UpdateStage.CLEANUP, tr("正在清理临时文件..."), indeterminate=True)

        if self.download_file_path and os.path.exists(to_windows_long_path(self.download_file_path)):
            self._check_cancelled()
            self._check_staging_path(self.download_file_path)
            self._remove_cleanup_file(self.download_file_path)
        if self.extract_folder_path and os.path.exists(to_windows_long_path(self.extract_folder_path)):
            self._check_cancelled()
            self._check_staging_path(self.extract_folder_path)
            self._remove_cleanup_tree(self.extract_folder_path)

        self._log("info", "清理临时文件完成")

    # ── 启动应用 ─────────────────────────────────────────────────────

    def launch_application(self, start_minimized_to_tray: bool = False):
        """启动新版本的 March7th Launcher。"""
        self._check_cancelled()
        self._emit_progress(UpdateStage.LAUNCH, tr("正在启动新版本..."), indeterminate=True)

        launcher = paths.runtime_path(os.path.abspath("./March7th Launcher.exe"))
        env = build_independent_process_env()
        # 主程序需要写配置，不能继承更新器的只读角色；仅修改子进程环境。
        env.pop("MARCH7TH_CONFIG_READONLY", None)
        env.pop(paths.SESSION_ENV, None)
        command = [launcher]
        if start_minimized_to_tray:
            command.append("--start-minimized-to-tray")

        self._log("info", f"[config-snapshot] 启动新版本前用户数据: {self._describe_user_data()}")
        self._log("info", f"启动新版本: {command}")
        try:
            subprocess.Popen(
                command,
                creationflags=getattr(subprocess, "DETACHED_PROCESS", 0),
                env=env,
                close_fds=True,
            )
        except Exception as e:
            self._log("warning", f"启动新版本失败，尝试备用方式: {e}")
            subprocess.Popen(command, env=env, close_fds=True)

        self._cleanup_self_backup()
        self._emit_progress(UpdateStage.DONE, tr("更新完成"), 1, 1)

    # ── 流程编排 ─────────────────────────────────────────────────────

    def prepare_update(self) -> bool:
        """准备更新：检测 → 下载 → 解压。返回 False 表示无需更新。"""
        self._log("info", "开始准备更新")
        self._check_cancelled()

        if not self.download_url or not self.file_name:
            if not self.check_and_set_update():
                return False

        self._require_package()
        self._check_cancelled()
        self.download_with_progress()
        self._check_cancelled()
        self.extract_file()
        return True

    def finalize_update(self, wait_pid: int | None = None, start_minimized_to_tray: bool = False):
        """最终安装：等待退出 → 终止进程 → 覆盖 → 清理 → 启动。"""
        self._log("info", f"开始最终化更新 PID={os.getpid()} 等待退出PID={wait_pid} cwd={os.getcwd()}")
        self._require_package(require_download_url=False)
        self.wait_for_process_exit(wait_pid)
        self.terminate_processes()
        self.cover_folder()
        self.cleanup()
        self.launch_application(start_minimized_to_tray=start_minimized_to_tray)

    def run_full_update(self, wait_pid: int | None = None, start_minimized_to_tray: bool = False) -> bool:
        """完整更新流程。"""
        self._log("info", "开始完整更新流程")
        if not self.prepare_update():
            return False
        self.finalize_update(
            wait_pid=wait_pid,
            start_minimized_to_tray=start_minimized_to_tray,
        )
        return True

    # ── 内部辅助 ─────────────────────────────────────────────────────

    def _require_package(self, require_download_url: bool = True):
        if (require_download_url and not self.download_url) or not self.file_name:
            raise UpdateError(tr("更新包信息不完整"))

    def _get_self_raw_path(self) -> str | None:
        try:
            raw = sys.executable if getattr(sys, "frozen", False) and sys.executable else sys.argv[0]
            if not raw:
                return None
            return _clean_abs_path(raw)
        except Exception:
            return None

    def _get_self_path(self) -> str | None:
        clean_self = self._get_self_raw_path()
        return os.path.normcase(clean_self) if clean_self else None

    def _protected_data(self):
        install = _resolve_clean_path(self.cover_folder_path)
        storage = _resolve_clean_path(paths.layout().storage)
        roots = {_resolve_clean_path(install / paths.USERDATA), _resolve_clean_path(install / paths.LEGACY_GACHA),
                 _resolve_clean_path(install / paths.legacy_name(paths.OLD_GACHA))}
        if storage != install:
            roots.add(storage)
        else:
            roots.update(install / name.split("/")[0] for name in (*paths.CRITICAL, *paths.OPTIONAL))
            roots.update(install / name for name in ("backup", "cache", "external", paths.MIGRATION_RECORD))
        return roots

    def _check_staging_path(self, path):
        candidate = _resolve_clean_path(path)
        cache = _resolve_clean_path(self.temp_path)
        if candidate != cache and candidate.is_relative_to(cache):
            return
        install = _resolve_clean_path(self.cover_folder_path)
        protected = self._protected_data() | {cache}
        if candidate == install or any(p.is_relative_to(candidate) or candidate.is_relative_to(p) for p in protected):
            raise UpdateError(tr("更新临时路径与用户数据目录重叠：{path}").format(path=path))

    def _get_files_to_overwrite(self) -> list[tuple[str, str]]:
        items = []
        if not self.extract_folder_path:
            return items
        walk_root = to_windows_long_path(self.extract_folder_path)
        if not os.path.isdir(walk_root):
            return items
        self._check_staging_path(self.extract_folder_path)
        protected = self._protected_data()
        staging = _resolve_clean_path(self.extract_folder_path)
        for root, directories, files in os.walk(walk_root):
            self._check_cancelled()
            if root == walk_root:
                directories[:] = [d for d in directories if d.casefold() != paths.USERDATA]
            rel_dir = os.path.relpath(root, walk_root) if root != walk_root else ""
            for fname in files:
                src_fs = os.path.join(root, fname)
                if not _resolve_clean_path(src_fs).is_relative_to(staging):
                    continue
                rel = os.path.join(rel_dir, fname)
                src = os.path.join(self.extract_folder_path, rel)
                dest = os.path.join(self.cover_folder_path, rel)
                relative = Path(rel).as_posix().casefold()
                if (any(relative == key or relative.startswith(key + "/") for key in USER_DATA_MARKERS)
                        or paths.is_extra_backup(f"{paths.GACHA}/{relative}")):
                    continue
                resolved = _resolve_clean_path(dest)
                if any(resolved.is_relative_to(directory) for directory in protected):
                    continue
                items.append((src, dest))
        return items

    def _describe_user_data(self) -> str:
        """描述当前用户数据文件（config.yaml 等）的状态，用于更新前后对比"""
        parts = []
        config_name = paths.CONFIG
        config_path = paths.config_path()
        if os.path.exists(to_windows_long_path(config_path)):
            parts.append(f"{config_name}[{describe_path(config_path)}]")
        else:
            parts.append(f"{config_name}[不存在]")
        try:
            leftovers = [
                name for name in os.listdir(to_windows_long_path(os.path.dirname(config_path)))
                if name.startswith(f"{config_name}.")
            ]
            if leftovers:
                parts.append(f"残留文件={sorted(leftovers)}")
        except OSError:
            pass
        return " ".join(parts)

    def _check_target_files_locked(self, files: list[tuple[str, str]]) -> list[str]:
        locked = []
        self_path = self._get_self_path()
        message = tr("正在检测文件占用...")
        total = len(files)
        last_emitted = 0
        self._emit_progress(UpdateStage.COVER, message, 0, total)
        for completed, (_, dest) in enumerate(files, 1):
            self._check_cancelled()
            if (not self_path or _normalize_compare_path(dest) != self_path) and self._is_file_locked(dest):
                locked.append(strip_windows_long_path(str(dest)))
            if self._should_emit_cover_progress(completed, last_emitted, total):
                self._emit_progress(UpdateStage.COVER, message, completed, total)
                last_emitted = completed
        return locked

    def _filter_changed_files(self, files: list[tuple[str, str]]) -> list[tuple[str, str]]:
        if not files:
            return []
        total = len(files)
        message = tr("正在比对文件内容...")
        self._emit_progress(UpdateStage.COVER, message, 0, total)

        def needs_overwrite(pair):
            self._check_cancelled()
            return self._needs_overwrite(*pair)

        # 只并发读取。分批限制排队任务数，按原顺序收集结果，进度回调仍在更新线程执行。
        changed = []
        completed = last_emitted = 0
        with ThreadPoolExecutor(max_workers=FILE_COMPARE_WORKERS) as pool:
            for batch in batched(files, FILE_COMPARE_BATCH_SIZE):
                for pair, needed in zip(batch, pool.map(needs_overwrite, batch)):
                    if needed:
                        changed.append(pair)
                    completed += 1
                    if self._should_emit_cover_progress(completed, last_emitted, total):
                        self._emit_progress(UpdateStage.COVER, message, completed, total)
                        last_emitted = completed
        return changed

    def _needs_overwrite(self, src: str, dest: str) -> bool:
        src_fs = to_windows_long_path(src)
        dest_fs = to_windows_long_path(dest)
        try:
            dest_stat = os.stat(dest_fs)
            src_stat = os.stat(src_fs)
        except OSError:
            return True

        if src_stat.st_size != dest_stat.st_size:
            return True
        if src_stat.st_size == 0:
            return False

        return not self._files_equal(src_fs, dest_fs)

    def _files_equal(
        self,
        src_fs: str,
        dest_fs: str,
        chunk_size: int = FILE_COMPARE_CHUNK_SIZE,
    ) -> bool:
        try:
            with open(src_fs, "rb", buffering=chunk_size) as src_file, open(
                dest_fs, "rb", buffering=chunk_size
            ) as dest_file:
                while True:
                    src_chunk = src_file.read(chunk_size)
                    dest_chunk = dest_file.read(chunk_size)
                    if src_chunk != dest_chunk:
                        return False
                    if not src_chunk:
                        return True
        except OSError:
            return False

    def _overwrite_files(
        self,
        items: list[tuple[str, str]],
        completed: int,
        total: int,
        created_dirs: set[str],
    ) -> int:
        last_emitted = completed
        for src, dest in items:
            self._check_cancelled()
            self._ensure_parent_dir(dest, created_dirs)
            self._replace_or_copy(src, dest)
            completed += 1
            if self._should_emit_cover_progress(completed, last_emitted, total):
                self._emit_progress(UpdateStage.COVER, tr("正在覆盖安装新版本..."), completed, total)
                last_emitted = completed
        return completed

    def _ensure_parent_dir(self, path: str, created_dirs: set[str]):
        parent = os.path.dirname(path)
        if not parent or parent in created_dirs:
            return
        os.makedirs(to_windows_long_path(parent), exist_ok=True)
        created_dirs.add(parent)

    def _replace_or_copy(self, src: str, dest: str):
        src_fs = to_windows_long_path(src)
        dest_fs = to_windows_long_path(dest)
        if self._is_same_drive(src, dest):
            try:
                os.replace(src_fs, dest_fs)
                return
            except OSError as e:
                # 目标被其他进程占用时 os.replace 会失败，退化为 copy2（非原子）。
                # config.yaml 等用户文件若走到这里，写入中途被中断就会截断。
                self._log("warning", f"覆盖文件 os.replace 失败（errno={getattr(e, 'winerror', None) or e.errno}），"
                                     f"退化为复制（非原子）: {os.path.abspath(dest)}\n{traceback.format_exc()}")
        shutil.copy2(src_fs, dest_fs)

    def _is_same_drive(self, src: str, dest: str) -> bool:
        src_clean = _clean_abs_path(src)
        dest_clean = _clean_abs_path(dest)
        src_drive = os.path.normcase(os.path.splitdrive(src_clean)[0])
        dest_drive = os.path.normcase(os.path.splitdrive(dest_clean)[0])
        return src_drive == dest_drive

    def _should_emit_cover_progress(self, completed: int, last_emitted: int, total: int) -> bool:
        if total <= 0 or completed >= total:
            return True
        step = max(1, total // 100)
        return completed == 1 or completed - last_emitted >= step

    def _remove_cleanup_file(self, path: str):
        try:
            os.remove(to_windows_long_path(path))
        except FileNotFoundError:
            return
        except OSError as e:
            if self._is_file_locked(path):
                raise UpdateBlockedError(tr("临时文件被占用，无法清理"), [strip_windows_long_path(path)]) from e
            raise

    def _remove_cleanup_tree(self, folder: str):
        failed_paths: list[str] = []

        def _onexc(func, path, exc):
            del func, exc
            failed_paths.append(strip_windows_long_path(path))

        shutil.rmtree(to_windows_long_path(folder), onexc=_onexc)

        if failed_paths:
            unique_paths = list(dict.fromkeys(failed_paths))
            raise UpdateBlockedError(tr("临时文件被占用，无法清理"), unique_paths)

    def _is_file_locked(self, path: str) -> bool:
        fs_path = to_windows_long_path(path)
        try:
            fd = os.open(fs_path, os.O_RDWR | os.O_EXCL)
            os.close(fd)
            return False
        except FileNotFoundError:
            return False
        except OSError:
            return True

    def _is_folder_locked(self, folder: str) -> tuple[bool, list[str]]:
        walk_root = to_windows_long_path(folder)
        if not os.path.isdir(walk_root):
            return False, []
        locked = []
        for root, _, files in os.walk(walk_root):
            for f in files:
                full = os.path.join(root, f)
                if self._is_file_locked(full):
                    locked.append(strip_windows_long_path(full))
        return bool(locked), locked

    def _ensure_self_renamed(self, files: list[tuple[str, str]]) -> bool:
        self_path = self._get_self_raw_path()
        if not self_path:
            return True
        norm_self = os.path.normcase(self_path)
        targets = {_normalize_compare_path(d) for _, d in files}
        if norm_self not in targets:
            return True

        root, ext = os.path.splitext(self_path)
        backup = f"{root}.old{ext}"
        self_fs = to_windows_long_path(self_path)
        backup_fs = to_windows_long_path(backup)
        if os.path.exists(backup_fs):
            try:
                os.remove(backup_fs)
            except Exception:
                self._log("error", f"无法删除旧的备份文件: {backup}")
                return False
        try:
            os.replace(self_fs, backup_fs)
            self.self_backup_path = backup
            return True
        except Exception as e:
            self._log("error", f"重命名自身失败: {e}")
            return False

    def _cleanup_self_backup(self):
        backup = self.self_backup_path
        if not backup or not os.path.exists(to_windows_long_path(backup)):
            return

        command = self._build_self_cleanup_command(backup)
        if not command:
            self._log("warning", f"未找到备份清理程序，跳过旧备份清理: {backup}")
            return

        try:
            subprocess.Popen(
                command,
                creationflags=self._creationflags(),
                env=build_independent_process_env(),
                close_fds=True,
            )
        except Exception as e:
            self._log("warning", f"启动备份清理程序失败: {e}")

    def _build_self_cleanup_command(self, backup: str) -> list[str] | None:
        args = [
            "--mode",
            "cleanup-backup",
            "--cleanup-backup-path",
            backup,
            "--wait-pid",
            str(os.getpid()),
        ]

        if getattr(sys, "frozen", False):
            helper = self._get_cleanup_helper_path(backup)
            if helper:
                return [helper, *args]
            return None

        project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
        helper_script = os.path.join(project_root, "updater.py")
        if os.path.exists(to_windows_long_path(helper_script)):
            return [sys.executable, helper_script, *args]

        helper = self._get_cleanup_helper_path(backup)
        if helper:
            return [helper, *args]
        return None

    def _get_cleanup_helper_path(self, backup: str) -> str | None:
        clean_backup = _clean_abs_path(backup)
        backup_root, backup_ext = os.path.splitext(clean_backup)
        if backup_root.endswith(".old"):
            candidate = f"{backup_root[:-4]}{backup_ext}"
            if os.path.exists(to_windows_long_path(candidate)):
                return paths.runtime_path(candidate)

        candidate = self._get_self_raw_path()
        if candidate and os.path.exists(to_windows_long_path(candidate)):
            return paths.runtime_path(candidate)
        return None

    def _creationflags(self) -> int:
        return getattr(subprocess, "CREATE_NO_WINDOW", 0)
