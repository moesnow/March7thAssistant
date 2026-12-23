"""云游戏浏览器与驱动的国内镜像直链下载模块。

Selenium Manager 传入 ``--browser-mirror-url`` / ``--driver-mirror-url`` 时存在两处已知缺陷：
1. 读取 npmmirror 同步的 Chrome for Testing 清单后，不会将清单内的 ``storage.googleapis.com``
   下载地址改写为镜像地址，导致中国大陆环境仍然直连 Google 域名而失败。
2. 查询 Edge 驱动时请求 ``LATEST_RELEASE_<主版本>_<OS>`` 文本文件，但 npmmirror 未同步该文件
   （返回 404），导致镜像模式必然报 ``Wrong browser/driver version``。

本模块在启用 ``browser_download_use_mirror`` 时，直接按版本和平台从镜像源下载并原子解压
浏览器与驱动到既定缓存目录；若镜像不可用或当前平台不在直链清单内，由调用方安全回退到
Selenium Manager 官方源。
"""

from __future__ import annotations

import os
from pathlib import Path
import platform
import plistlib
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from typing import Any, Iterable
from urllib.parse import urlparse
import zipfile

import requests

from utils.pause import RunStopRequested, pause_ctl


DEFAULT_MIRROR_URLS: dict[str, str] = {
    "chrome": "https://registry.npmmirror.com/-/binary/chrome-for-testing/",
    "chromedriver": "https://registry.npmmirror.com/-/binary/chrome-for-testing/",
    "edgedriver": "https://registry.npmmirror.com/-/binary/edgedriver/",
}

CFT_SUPPORTED_PLATFORMS = frozenset({"win64", "win32", "mac-arm64", "mac-x64", "linux64"})

EDGEDRIVER_ASSET_NAMES: dict[str, str] = {
    "mac-arm64": "edgedriver_mac64_m1.zip",
    "mac64": "edgedriver_mac64.zip",
    "mac-x64": "edgedriver_mac64.zip",
    "win64": "edgedriver_win64.zip",
    "win32": "edgedriver_win32.zip",
    "win-arm64": "edgedriver_arm64.zip",
    "linux64": "edgedriver_linux64.zip",
}

_VERSION_RE = re.compile(r"(\d+\.\d+\.\d+\.\d+)")
_DOWNLOAD_STAGING_PREFIX = ".download-"
_STALE_STAGING_SECONDS = 3600
_CHUNK_SIZE = 256 * 1024
_DEFAULT_JSON_TIMEOUT = (15, 30)
_DEFAULT_DOWNLOAD_TIMEOUT = (15, 60)
_DEFAULT_RETRIES = 2


class MirrorDownloadError(RuntimeError):
    """镜像直链下载、校验或解压失败。"""


class MirrorNotFoundError(MirrorDownloadError):
    """镜像源返回 404（指定版本或索引文件不存在）。"""


def _log(logger: Any, level: str, message: str) -> None:
    if logger is None:
        return
    method = getattr(logger, level, None)
    if callable(method):
        method(message)


def normalize_mirror_url(mirror_urls: dict[str, Any] | None, key: str) -> str | None:
    """规范化指定镜像源基址；缺省回退至内置 npmmirror 地址。"""
    raw = None
    if isinstance(mirror_urls, dict):
        raw = mirror_urls.get(key)
    if not raw:
        raw = DEFAULT_MIRROR_URLS.get(key)
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip().rstrip("/")
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None
    return cleaned


def cft_platform_name(platform_dir: str) -> str | None:
    """将本地目录平台名映射为 Chrome for Testing 资产平台名。"""
    mapped = "mac-x64" if platform_dir == "mac64" else platform_dir
    return mapped if mapped in CFT_SUPPORTED_PLATFORMS else None


def edgedriver_asset_name(platform_dir: str) -> str | None:
    """将本地目录平台名映射为 EdgeDriver 压缩包文件名。"""
    return EDGEDRIVER_ASSET_NAMES.get(platform_dir)


def executable_relpath(kind: str, system: str | None = None) -> str:
    """返回解压目录内核心可执行文件的相对路径。"""
    target_system = system or platform.system()
    if kind == "chrome":
        if target_system == "Darwin":
            return os.path.join(
                "Google Chrome for Testing.app",
                "Contents",
                "MacOS",
                "Google Chrome for Testing",
            )
        if target_system == "Windows":
            return "chrome.exe"
        return "chrome"
    if kind == "chromedriver":
        return "chromedriver.exe" if target_system == "Windows" else "chromedriver"
    if kind == "msedgedriver":
        return "msedgedriver.exe" if target_system == "Windows" else "msedgedriver"
    raise ValueError(f"未知的浏览器组件类型：{kind}")


def parse_version_tuple(version: str) -> tuple[int, ...] | None:
    """解析纯数字点分版本号（如 ``159.0.8154.59``）。"""
    text = (version or "").strip().strip("/")
    if not text:
        return None
    parts = text.split(".")
    if not 2 <= len(parts) <= 4 or not all(part.isdigit() for part in parts):
        return None
    return tuple(int(part) for part in parts)


def pick_matching_version(
    target_version: str,
    candidates: Iterable[str],
    *,
    allow_major_fallback: bool = True,
) -> str | None:
    """按精确版本 -> 同构建段（前 3 段）最高版本 -> 同主版本最高版本的顺序挑选兼容版本。"""
    target = parse_version_tuple(target_version)
    if target is None:
        return None

    parsed: list[tuple[tuple[int, ...], str]] = []
    for raw in candidates:
        cleaned = (raw or "").strip().strip("/")
        tup = parse_version_tuple(cleaned)
        if tup is not None:
            parsed.append((tup, cleaned))

    for tup, cleaned in parsed:
        if tup == target:
            return cleaned

    if len(target) >= 3:
        same_build = [(tup, cleaned) for tup, cleaned in parsed if len(tup) >= 3 and tup[:3] == target[:3]]
        if same_build:
            return max(same_build, key=lambda item: item[0])[1]

    if allow_major_fallback:
        same_major = [(tup, cleaned) for tup, cleaned in parsed if tup[0] == target[0]]
        if same_major:
            return max(same_major, key=lambda item: item[0])[1]

    return None


def find_cached_driver(
    browser_root: str | os.PathLike[str],
    driver_dir_name: str,
    platform_dir: str,
    target_version: str,
    driver_relpath: str,
) -> str | None:
    """在本地缓存中查找精确匹配或同构建段（前 3 段一致）的已下载驱动。"""
    platform_root = Path(browser_root) / driver_dir_name / platform_dir
    if not platform_root.is_dir():
        return None

    exact_candidate = platform_root / target_version / driver_relpath
    if exact_candidate.is_file():
        return str(exact_candidate)

    available_versions: list[str] = []
    try:
        for entry in platform_root.iterdir():
            if entry.is_dir() and (entry / driver_relpath).is_file():
                available_versions.append(entry.name)
    except OSError:
        return None

    matched = pick_matching_version(target_version, available_versions, allow_major_fallback=False)
    if matched:
        return str(platform_root / matched / driver_relpath)
    return None


def _sleep_cancellable(seconds: float) -> None:
    deadline = time.monotonic() + max(0.0, seconds)
    while True:
        pause_ctl.checkpoint()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        time.sleep(min(0.2, remaining))


def _request_json(
    url: str,
    *,
    session: Any = None,
    timeout: tuple[int, int] = _DEFAULT_JSON_TIMEOUT,
    retries: int = _DEFAULT_RETRIES,
    logger: Any = None,
) -> Any:
    http = session or requests
    last_error: Exception | None = None
    for attempt in range(retries + 1):
        pause_ctl.checkpoint()
        try:
            resp = http.get(url, timeout=timeout, allow_redirects=True)
            if resp.status_code == 404:
                raise MirrorNotFoundError(f"镜像源不存在目标资源（HTTP 404）：{url}")
            if resp.status_code >= 500 or resp.status_code == 429:
                raise MirrorDownloadError(f"镜像源暂时不可用（HTTP {resp.status_code}）：{url}")
            resp.raise_for_status()
            return resp.json()
        except (RunStopRequested, MirrorNotFoundError):
            raise
        except Exception as exc:
            last_error = exc
            if attempt >= retries:
                break
            _log(logger, "warning", f"读取镜像索引失败，正在重试（{attempt + 1}/{retries}）：{exc}")
            _sleep_cancellable(1.0 * (attempt + 1))
    raise MirrorDownloadError(f"读取镜像索引失败：{last_error}") from last_error


def _download_file(
    url: str,
    dest_path: Path,
    *,
    label: str,
    session: Any = None,
    timeout: tuple[int, int] = _DEFAULT_DOWNLOAD_TIMEOUT,
    retries: int = _DEFAULT_RETRIES,
    logger: Any = None,
) -> None:
    http = session or requests
    last_error: Exception | None = None
    host = urlparse(url).netloc or url

    for attempt in range(retries + 1):
        pause_ctl.checkpoint()
        if dest_path.exists():
            try:
                dest_path.unlink()
            except OSError:
                pass
        try:
            with http.get(url, stream=True, timeout=timeout, allow_redirects=True) as resp:
                if resp.status_code == 404:
                    raise MirrorNotFoundError(f"镜像源不存在目标文件（HTTP 404）：{url}")
                if resp.status_code >= 500 or resp.status_code == 429:
                    raise MirrorDownloadError(f"镜像源暂时不可用（HTTP {resp.status_code}）：{url}")
                resp.raise_for_status()

                content_length_raw = resp.headers.get("Content-Length") if hasattr(resp, "headers") else None
                expected_size: int | None = None
                if content_length_raw and str(content_length_raw).strip().isdigit():
                    parsed_size = int(str(content_length_raw).strip())
                    if parsed_size > 0:
                        expected_size = parsed_size

                if expected_size:
                    size_mb = expected_size / (1024 * 1024)
                    _log(logger, "info", f"正在从镜像源（{host}）下载{label}（{size_mb:.1f} MB）...")
                else:
                    _log(logger, "info", f"正在从镜像源（{host}）下载{label}...")

                downloaded = 0
                last_log_percent = 0
                last_log_ts = time.monotonic()

                with open(dest_path, "wb") as fh:
                    for chunk in resp.iter_content(chunk_size=_CHUNK_SIZE):
                        pause_ctl.checkpoint()
                        if not chunk:
                            continue
                        fh.write(chunk)
                        downloaded += len(chunk)

                        if expected_size and expected_size >= 20 * 1024 * 1024:
                            percent = int(downloaded * 100 / expected_size)
                            now = time.monotonic()
                            if (percent >= last_log_percent + 20 and percent < 100) or (now - last_log_ts >= 10.0 and percent > last_log_percent):
                                last_log_percent = percent
                                last_log_ts = now
                                _log(
                                    logger,
                                    "info",
                                    f"{label}下载进度：{percent}%（{downloaded / (1024 * 1024):.1f} / {expected_size / (1024 * 1024):.1f} MB）",
                                )

                if downloaded <= 0:
                    raise MirrorDownloadError(f"镜像源返回空文件：{url}")
                if expected_size is not None and downloaded != expected_size:
                    raise MirrorDownloadError(
                        f"下载不完整（期望 {expected_size} 字节，实际 {downloaded} 字节）：{url}"
                    )
                return
        except (RunStopRequested, MirrorNotFoundError):
            if dest_path.exists():
                try:
                    dest_path.unlink()
                except OSError:
                    pass
            raise
        except Exception as exc:
            last_error = exc
            if dest_path.exists():
                try:
                    dest_path.unlink()
                except OSError:
                    pass
            if attempt >= retries:
                break
            _log(logger, "warning", f"{label}下载中断，正在重试（{attempt + 1}/{retries}）：{exc}")
            _sleep_cancellable(1.0 * (attempt + 1))

    raise MirrorDownloadError(f"{label}下载失败：{last_error}") from last_error


def _normalize_zip_member_parts(raw_name: str, strip_prefix: str | None) -> list[str] | None:
    """校验并拆分 ZIP 条目路径；返回 ``None`` 表示跳过该前缀根目录条目。"""
    normalized = raw_name.replace("\\", "/")
    if "\x00" in normalized:
        raise MirrorDownloadError(f"压缩包包含非法空字符路径：{raw_name!r}")
    if normalized.startswith("/") or normalized.startswith("~"):
        raise MirrorDownloadError(f"压缩包包含非法绝对路径：{raw_name!r}")

    while normalized.startswith("./"):
        normalized = normalized[2:]

    if strip_prefix:
        prefix = strip_prefix.strip("/") + "/"
        if normalized == prefix or normalized == prefix.rstrip("/"):
            return None
        if normalized.startswith(prefix):
            normalized = normalized[len(prefix):]

    parts = [part for part in normalized.split("/") if part and part != "."]
    if not parts:
        return None
    if ":" in parts[0] or any(part == ".." for part in parts):
        raise MirrorDownloadError(f"压缩包包含越界路径：{raw_name!r}")
    return parts


def _assert_no_symlink_ancestors(dest_root: str, target_path: str) -> None:
    """禁止通过压缩包内已创建的符号链接向目录外或意外位置写文件。"""
    rel = os.path.relpath(target_path, dest_root)
    if rel == "." or rel.startswith(".."):
        return
    current = dest_root
    for part in Path(rel).parts[:-1]:
        current = os.path.join(current, part)
        if os.path.islink(current):
            raise MirrorDownloadError(f"压缩包尝试穿过符号链接写入文件：{rel}")


def extract_zip_safely(
    zip_path: Path,
    dest_dir: Path,
    *,
    strip_prefix: str | None = None,
    expected_relpath: str | None = None,
) -> Path:
    """安全解压 ZIP，保留 POSIX 符号链接与可执行权限，并防御 Zip Slip。"""
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_root = os.path.realpath(str(dest_dir))

    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            infos = zf.infolist()
            effective_prefix = None
            if strip_prefix:
                wanted = strip_prefix.strip("/") + "/"
                if any(info.filename.replace("\\", "/").startswith(wanted) for info in infos):
                    effective_prefix = wanted

            for info in infos:
                pause_ctl.checkpoint()
                parts = _normalize_zip_member_parts(info.filename, effective_prefix)
                if not parts:
                    continue

                target_path = os.path.join(dest_root, *parts)
                if os.path.commonpath([dest_root, os.path.abspath(target_path)]) != dest_root:
                    raise MirrorDownloadError(f"压缩包路径越界：{info.filename!r}")

                unix_mode = info.external_attr >> 16
                is_symlink = stat.S_ISLNK(unix_mode)
                is_dir = info.is_dir() or stat.S_ISDIR(unix_mode)

                if is_symlink:
                    link_target = zf.read(info).decode("utf-8")
                    if (
                        not link_target
                        or "\x00" in link_target
                        or link_target.startswith(("/", "\\"))
                        or os.path.isabs(link_target)
                    ):
                        raise MirrorDownloadError(f"压缩包包含非法符号链接目标：{link_target!r}")
                    resolved_link = os.path.normpath(os.path.join(os.path.dirname(target_path), link_target))
                    if os.path.commonpath([dest_root, resolved_link]) != dest_root:
                        raise MirrorDownloadError(f"压缩包符号链接越界：{info.filename!r} -> {link_target!r}")
                    _assert_no_symlink_ancestors(dest_root, target_path)
                    os.makedirs(os.path.dirname(target_path), exist_ok=True)
                    if os.path.lexists(target_path):
                        if os.path.isdir(target_path) and not os.path.islink(target_path):
                            shutil.rmtree(target_path)
                        else:
                            os.unlink(target_path)
                    if os.name != "nt":
                        os.symlink(link_target, target_path)
                    continue

                if is_dir:
                    _assert_no_symlink_ancestors(dest_root, target_path)
                    os.makedirs(target_path, exist_ok=True)
                    continue

                _assert_no_symlink_ancestors(dest_root, target_path)
                os.makedirs(os.path.dirname(target_path), exist_ok=True)
                with zf.open(info, "r") as src, open(target_path, "wb") as dst:
                    shutil.copyfileobj(src, dst, _CHUNK_SIZE)
                if os.name != "nt":
                    perm = unix_mode & 0o777
                    if perm:
                        os.chmod(target_path, perm | 0o600)
    except (RunStopRequested, MirrorDownloadError):
        raise
    except zipfile.BadZipFile as exc:
        raise MirrorDownloadError(f"下载的压缩包已损坏：{exc}") from exc
    except OSError as exc:
        raise MirrorDownloadError(f"解压压缩包失败：{exc}") from exc

    if expected_relpath:
        expected_binary = dest_dir / expected_relpath
        if not expected_binary.is_file():
            raise MirrorDownloadError(f"解压完成但未找到预期可执行文件：{expected_relpath}")
        if os.name != "nt":
            try:
                current_mode = expected_binary.stat().st_mode & 0o777
                os.chmod(expected_binary, current_mode | 0o755)
            except OSError:
                pass
        return expected_binary

    return dest_dir


def _clear_macos_quarantine(target: Path) -> None:
    """在 macOS 上最佳努力移除隔离属性，避免系统拦截下载的浏览器或驱动。"""
    if sys.platform != "darwin":
        return
    try:
        subprocess.run(
            ["/usr/bin/xattr", "-dr", "com.apple.quarantine", str(target)],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        pass


def _cleanup_stale_staging_dirs(browser_root: Path) -> None:
    """清理超过 1 小时且疑似异常中断残留的临时下载目录。"""
    now = time.time()
    try:
        for entry in browser_root.iterdir():
            if not entry.is_dir() or not entry.name.startswith(_DOWNLOAD_STAGING_PREFIX):
                continue
            try:
                if now - entry.stat().st_mtime > _STALE_STAGING_SECONDS:
                    shutil.rmtree(entry, ignore_errors=True)
            except OSError:
                continue
    except OSError:
        pass


def _download_and_stage_zip(
    *,
    url: str,
    browser_root: Path,
    dest_dir: Path,
    expected_relpath: str,
    label: str,
    strip_prefix: str | None = None,
    session: Any = None,
    logger: Any = None,
) -> str:
    """下载压缩包至临时目录并原子安装到目标缓存目录。"""
    browser_root.mkdir(parents=True, exist_ok=True)
    _cleanup_stale_staging_dirs(browser_root)

    staging_dir = Path(tempfile.mkdtemp(prefix=_DOWNLOAD_STAGING_PREFIX, dir=str(browser_root)))
    try:
        archive_path = staging_dir / "archive.zip"
        unpacked_dir = staging_dir / "unpacked"

        _download_file(url, archive_path, label=label, session=session, logger=logger)
        _log(logger, "info", f"正在解压{label}...")
        extract_zip_safely(
            archive_path,
            unpacked_dir,
            strip_prefix=strip_prefix,
            expected_relpath=expected_relpath,
        )
        _clear_macos_quarantine(unpacked_dir)

        expected_final = dest_dir / expected_relpath
        if expected_final.is_file():
            return str(expected_final)

        try:
            dest_dir.parent.mkdir(parents=True, exist_ok=True)
            replaced_dir = staging_dir / "replaced"
            moved_old = False
            if dest_dir.exists():
                shutil.move(str(dest_dir), str(replaced_dir))
                moved_old = True

            try:
                try:
                    os.replace(str(unpacked_dir), str(dest_dir))
                except OSError:
                    shutil.move(str(unpacked_dir), str(dest_dir))
            except Exception:
                if moved_old and replaced_dir.exists() and not dest_dir.exists():
                    try:
                        shutil.move(str(replaced_dir), str(dest_dir))
                    except OSError:
                        pass
                raise
        except OSError as exc:
            raise MirrorDownloadError(f"写入{label}缓存目录失败：{exc}") from exc

        _log(logger, "info", f"{label}已就绪")
        return str(expected_final)
    finally:
        shutil.rmtree(staging_dir, ignore_errors=True)


def ensure_integrated_browser_and_driver(
    *,
    browser_root: str | os.PathLike[str],
    version: str,
    platform_dir: str,
    mirror_urls: dict[str, Any] | None,
    logger: Any = None,
    session: Any = None,
    system: str | None = None,
) -> tuple[str, str]:
    """从镜像源直链补齐集成 Chrome for Testing 浏览器与对应 chromedriver。"""
    cft_platform = cft_platform_name(platform_dir)
    if cft_platform is None:
        raise MirrorDownloadError(f"当前平台 {platform_dir} 暂无 Chrome for Testing 镜像资产")

    chrome_mirror = normalize_mirror_url(mirror_urls, "chrome")
    driver_mirror = normalize_mirror_url(mirror_urls, "chromedriver")
    if not chrome_mirror or not driver_mirror:
        raise MirrorDownloadError("浏览器或驱动镜像源地址配置无效")

    root = Path(os.path.abspath(os.fspath(browser_root)))
    browser_rel = executable_relpath("chrome", system=system)
    driver_rel = executable_relpath("chromedriver", system=system)

    browser_dir = root / "chrome" / platform_dir / version
    driver_dir = root / "chromedriver" / platform_dir / version
    browser_path = browser_dir / browser_rel
    driver_path = driver_dir / driver_rel

    if not browser_path.is_file():
        browser_url = f"{chrome_mirror}/{version}/{cft_platform}/chrome-{cft_platform}.zip"
        _download_and_stage_zip(
            url=browser_url,
            browser_root=root,
            dest_dir=browser_dir,
            expected_relpath=browser_rel,
            label=f"集成浏览器（{version}）",
            strip_prefix=f"chrome-{cft_platform}",
            session=session,
            logger=logger,
        )

    if not driver_path.is_file():
        driver_url = f"{driver_mirror}/{version}/{cft_platform}/chromedriver-{cft_platform}.zip"
        _download_and_stage_zip(
            url=driver_url,
            browser_root=root,
            dest_dir=driver_dir,
            expected_relpath=driver_rel,
            label=f"集成浏览器驱动（{version}）",
            strip_prefix=f"chromedriver-{cft_platform}",
            session=session,
            logger=logger,
        )

    return str(browser_path), str(driver_path)


def _read_macos_bundle_version(browser_path: Path) -> str | None:
    """从 macOS .app 包内的 Info.plist 快速读取版本号，避免启动浏览器进程。"""
    if browser_path.parent.name != "MacOS" or browser_path.parent.parent.name != "Contents":
        return None
    plist_path = browser_path.parent.parent / "Info.plist"
    if not plist_path.is_file():
        return None
    try:
        with open(plist_path, "rb") as fh:
            info = plistlib.load(fh)
        for key in ("CFBundleShortVersionString", "CFBundleVersion"):
            value = info.get(key)
            if isinstance(value, str):
                match = _VERSION_RE.search(value)
                if match:
                    return match.group(1)
    except (OSError, plistlib.InvalidFileException, ValueError):
        return None
    return None


def _read_windows_browser_version(browser_type: str, browser_path: Path) -> str | None:
    """从 Windows 注册表或浏览器目录内版本号子目录读取本地浏览器版本。"""
    try:
        import winreg
    except ImportError:
        winreg = None

    if winreg is not None:
        reg_candidates = (
            (
                (winreg.HKEY_CURRENT_USER, r"Software\Google\Chrome\BLBeacon", "version"),
                (winreg.HKEY_LOCAL_MACHINE, r"Software\Google\Chrome\BLBeacon", "version"),
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Google\Update\Clients\{8A69D345-D564-463c-AFF1-A69D9E530F96}", "pv"),
            )
            if browser_type == "chrome"
            else (
                (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Edge\BLBeacon", "version"),
                (winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Edge\BLBeacon", "version"),
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}", "pv"),
            )
        )
        for root_key, subkey, value_name in reg_candidates:
            try:
                with winreg.OpenKey(root_key, subkey) as handle:
                    val, _ = winreg.QueryValueEx(handle, value_name)
                if isinstance(val, str):
                    match = _VERSION_RE.search(val)
                    if match:
                        return match.group(1)
            except OSError:
                continue

    # 回退：Chromium 系浏览器在可执行文件同级存在 <版本号>/chrome.dll 或 msedge.dll。
    dll_name = "chrome.dll" if browser_type == "chrome" else "msedge.dll"
    versions: list[tuple[tuple[int, ...], str]] = []
    try:
        for entry in browser_path.parent.iterdir():
            if not entry.is_dir():
                continue
            tup = parse_version_tuple(entry.name)
            if tup is not None and (entry / dll_name).is_file():
                versions.append((tup, entry.name))
    except OSError:
        return None
    if versions:
        return max(versions, key=lambda item: item[0])[1]
    return None


def _read_cli_browser_version(browser_path: Path) -> str | None:
    try:
        proc = subprocess.run(
            [str(browser_path), "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    output = f"{proc.stdout or ''}\n{proc.stderr or ''}"
    match = _VERSION_RE.search(output)
    return match.group(1) if match else None


def _candidate_local_browsers(browser_type: str, system: str) -> list[Path]:
    candidates: list[Path] = []
    if system == "Darwin":
        if browser_type == "chrome":
            candidates.extend([
                Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
                Path.home() / "Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            ])
            found = shutil.which("google-chrome")
            if found:
                candidates.append(Path(found))
        elif browser_type == "edge":
            candidates.extend([
                Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
                Path.home() / "Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            ])
            found = shutil.which("microsoft-edge")
            if found:
                candidates.append(Path(found))
    elif system == "Windows":
        exe_name = "chrome.exe" if browser_type == "chrome" else "msedge.exe"
        try:
            import winreg
        except ImportError:
            winreg = None
        if winreg is not None:
            subkey = rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe_name}"
            for root_key in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
                try:
                    with winreg.OpenKey(root_key, subkey) as handle:
                        val, _ = winreg.QueryValueEx(handle, None)
                    if isinstance(val, str) and val.strip():
                        candidates.append(Path(val.strip().strip('"')))
                except OSError:
                    continue
        env_roots = [
            os.environ.get("PROGRAMFILES"),
            os.environ.get("PROGRAMFILES(X86)"),
            os.environ.get("LOCALAPPDATA"),
        ]
        rel = Path("Google/Chrome/Application/chrome.exe") if browser_type == "chrome" else Path("Microsoft/Edge/Application/msedge.exe")
        for env_root in env_roots:
            if env_root:
                candidates.append(Path(env_root) / rel)
    else:
        names = ("google-chrome", "google-chrome-stable") if browser_type == "chrome" else ("microsoft-edge", "microsoft-edge-stable")
        for name in names:
            found = shutil.which(name)
            if found:
                candidates.append(Path(found))
    return candidates


def discover_local_browser(browser_type: str, *, system: str | None = None) -> tuple[str, str] | None:
    """查找本地已安装的 Chrome / Edge 可执行文件与版本号。"""
    if browser_type not in ("chrome", "edge"):
        return None
    target_system = system or platform.system()

    for candidate in _candidate_local_browsers(browser_type, target_system):
        if not candidate.is_file():
            continue
        version: str | None = None
        if target_system == "Darwin":
            version = _read_macos_bundle_version(candidate) or _read_cli_browser_version(candidate)
        elif target_system == "Windows":
            version = _read_windows_browser_version(browser_type, candidate)
        else:
            version = _read_cli_browser_version(candidate)
        if version:
            return str(candidate), version
    return None


def _resolve_cft_driver_version_from_mirror(
    driver_mirror: str,
    target_version: str,
    cft_platform: str,
    *,
    session: Any = None,
    logger: Any = None,
) -> str | None:
    """在精确版本 404 时，从镜像索引解析与本地 Chrome 最匹配的 CfT 驱动版本。"""
    # 优先读取轻量索引 latest-patch-versions-per-build.json（~128 KB）
    try:
        build_index = _request_json(
            f"{driver_mirror}/latest-patch-versions-per-build.json",
            session=session,
            logger=logger,
        )
        builds = build_index.get("builds") if isinstance(build_index, dict) else None
        if isinstance(builds, dict):
            candidates = [
                item["version"]
                for item in builds.values()
                if isinstance(item, dict) and isinstance(item.get("version"), str)
            ]
            matched = pick_matching_version(target_version, candidates, allow_major_fallback=True)
            if matched:
                return matched
    except MirrorNotFoundError:
        pass
    except MirrorDownloadError as exc:
        _log(logger, "debug", f"读取 latest-patch-versions-per-build.json 失败，尝试全量索引：{exc}")

    # 回退至完整清单 known-good-versions-with-downloads.json
    full_index = _request_json(
        f"{driver_mirror}/known-good-versions-with-downloads.json",
        session=session,
        logger=logger,
    )
    versions_list = full_index.get("versions") if isinstance(full_index, dict) else None
    if not isinstance(versions_list, list):
        return None

    candidates = []
    for item in versions_list:
        if not isinstance(item, dict):
            continue
        ver = item.get("version")
        downloads = item.get("downloads")
        driver_items = downloads.get("chromedriver") if isinstance(downloads, dict) else None
        if not isinstance(ver, str) or not isinstance(driver_items, list):
            continue
        if any(isinstance(entry, dict) and entry.get("platform") == cft_platform for entry in driver_items):
            candidates.append(ver)
    return pick_matching_version(target_version, candidates, allow_major_fallback=True)


def _resolve_edgedriver_version_from_mirror(
    driver_mirror: str,
    target_version: str,
    *,
    session: Any = None,
    logger: Any = None,
) -> str | None:
    """在精确版本 404 时，从 npmmirror 目录列表解析与本地 Edge 最匹配的驱动版本。"""
    listing = _request_json(f"{driver_mirror}/", session=session, logger=logger)
    if not isinstance(listing, list):
        return None
    candidates = [
        item["name"].rstrip("/")
        for item in listing
        if isinstance(item, dict) and item.get("type") == "dir" and isinstance(item.get("name"), str)
    ]
    return pick_matching_version(target_version, candidates, allow_major_fallback=True)


def ensure_local_browser_driver(
    *,
    browser_type: str,
    browser_root: str | os.PathLike[str],
    platform_dir: str,
    mirror_urls: dict[str, Any] | None,
    logger: Any = None,
    session: Any = None,
    system: str | None = None,
) -> tuple[str, str] | None:
    """查找本地 Chrome / Edge，并从镜像源直链准备匹配的浏览器驱动。

    未找到本地浏览器时返回 ``None``，交由调用方回退至 Selenium Manager。
    """
    discovered = discover_local_browser(browser_type, system=system)
    if discovered is None:
        return None
    browser_path, browser_version = discovered
    _log(logger, "debug", f"检测到本地 {browser_type} 浏览器：{browser_path}（版本 {browser_version}）")

    root = Path(os.path.abspath(os.fspath(browser_root)))

    if browser_type == "chrome":
        cft_platform = cft_platform_name(platform_dir)
        if cft_platform is None:
            raise MirrorDownloadError(f"当前平台 {platform_dir} 暂无 ChromeDriver 镜像资产")
        driver_mirror = normalize_mirror_url(mirror_urls, "chromedriver")
        if not driver_mirror:
            raise MirrorDownloadError("ChromeDriver 镜像源地址配置无效")

        driver_rel = executable_relpath("chromedriver", system=system)
        cached = find_cached_driver(root, "chromedriver", platform_dir, browser_version, driver_rel)
        if cached:
            _log(logger, "debug", f"复用本地缓存的 ChromeDriver：{cached}")
            return browser_path, cached

        exact_url = f"{driver_mirror}/{browser_version}/{cft_platform}/chromedriver-{cft_platform}.zip"
        try:
            driver_path = _download_and_stage_zip(
                url=exact_url,
                browser_root=root,
                dest_dir=root / "chromedriver" / platform_dir / browser_version,
                expected_relpath=driver_rel,
                label=f"ChromeDriver（{browser_version}）",
                strip_prefix=f"chromedriver-{cft_platform}",
                session=session,
                logger=logger,
            )
            return browser_path, driver_path
        except MirrorNotFoundError:
            _log(logger, "info", f"镜像源暂无精确版本 {browser_version} 的 ChromeDriver，正在查找兼容版本...")

        matched_version = _resolve_cft_driver_version_from_mirror(
            driver_mirror,
            browser_version,
            cft_platform,
            session=session,
            logger=logger,
        )
        if not matched_version:
            raise MirrorDownloadError(f"镜像源中未找到与 Chrome {browser_version} 兼容的 ChromeDriver")

        cached_matched = root / "chromedriver" / platform_dir / matched_version / driver_rel
        if cached_matched.is_file():
            return browser_path, str(cached_matched)

        matched_url = f"{driver_mirror}/{matched_version}/{cft_platform}/chromedriver-{cft_platform}.zip"
        driver_path = _download_and_stage_zip(
            url=matched_url,
            browser_root=root,
            dest_dir=root / "chromedriver" / platform_dir / matched_version,
            expected_relpath=driver_rel,
            label=f"ChromeDriver（{matched_version}）",
            strip_prefix=f"chromedriver-{cft_platform}",
            session=session,
            logger=logger,
        )
        return browser_path, driver_path

    if browser_type == "edge":
        asset_name = edgedriver_asset_name(platform_dir)
        if asset_name is None:
            raise MirrorDownloadError(f"当前平台 {platform_dir} 暂无 EdgeDriver 镜像资产")
        driver_mirror = normalize_mirror_url(mirror_urls, "edgedriver")
        if not driver_mirror:
            raise MirrorDownloadError("EdgeDriver 镜像源地址配置无效")

        driver_rel = executable_relpath("msedgedriver", system=system)
        cached = find_cached_driver(root, "msedgedriver", platform_dir, browser_version, driver_rel)
        if cached:
            _log(logger, "debug", f"复用本地缓存的 EdgeDriver：{cached}")
            return browser_path, cached

        exact_url = f"{driver_mirror}/{browser_version}/{asset_name}"
        try:
            driver_path = _download_and_stage_zip(
                url=exact_url,
                browser_root=root,
                dest_dir=root / "msedgedriver" / platform_dir / browser_version,
                expected_relpath=driver_rel,
                label=f"EdgeDriver（{browser_version}）",
                strip_prefix=None,
                session=session,
                logger=logger,
            )
            return browser_path, driver_path
        except MirrorNotFoundError:
            _log(logger, "info", f"镜像源暂无精确版本 {browser_version} 的 EdgeDriver，正在查找兼容版本...")

        matched_version = _resolve_edgedriver_version_from_mirror(
            driver_mirror,
            browser_version,
            session=session,
            logger=logger,
        )
        if not matched_version:
            raise MirrorDownloadError(f"镜像源中未找到与 Edge {browser_version} 兼容的 EdgeDriver")

        cached_matched = root / "msedgedriver" / platform_dir / matched_version / driver_rel
        if cached_matched.is_file():
            return browser_path, str(cached_matched)

        matched_url = f"{driver_mirror}/{matched_version}/{asset_name}"
        driver_path = _download_and_stage_zip(
            url=matched_url,
            browser_root=root,
            dest_dir=root / "msedgedriver" / platform_dir / matched_version,
            expected_relpath=driver_rel,
            label=f"EdgeDriver（{matched_version}）",
            strip_prefix=None,
            session=session,
            logger=logger,
        )
        return browser_path, driver_path

    return None
