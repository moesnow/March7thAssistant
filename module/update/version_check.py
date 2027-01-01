"""统一的版本检测模块。

所有更新入口（主循环通知、图形界面、命令行、独立更新程序）共用此模块，
避免重复实现 GitHub / Mirror酱 的 API 调用和版本比较逻辑。
"""
from __future__ import annotations

import concurrent.futures
import json
import os
import platform
import re
import sys
import time
import threading
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import quote, unquote, urljoin, urlsplit

import requests

from module.logger import log
from module.localization import tr
from module.update.capabilities import (
    is_compatible_macos_dmg_host,
    is_macos_bundle_update_supported,
    supports_in_app_update,
)
from module.update.download_proxy import (
    get_update_download_requests_proxies,
    get_update_requests_proxy_description,
)
from module.update.extractor import to_windows_long_path
from module.update.release_manifest import parse_release_manifest
from utils.version import Version


@dataclass
class UpdateInfo:
    """标准化的更新信息，供所有消费方使用。"""
    source: str          # "GitHub" | "MirrorChyan"
    url: str             # 下载链接
    file_name: str       # 文件名
    version: str         # 远程版本号（tag_name）
    sha256: str = ""      # 下载文件 SHA-256（如果更新源提供）
    release_note: str = ""   # 更新日志（Markdown）
    html_url: str = ""       # 发布页面 URL（仅 GitHub 来源有值）
    api_base: str | None = ""  # GitHub API 地址（含镜像前缀），None 表示来自 Releases 页面
    has_compatible_macos_dmg: bool | None = None  # 目标发布页是否包含兼容当前 macOS 的 .dmg；None 表示未查询资产列表（未知）


class VersionCheckError(RuntimeError):
    """版本检测流程基础异常。"""

    def __init__(self, message: str, *, reason: str | None = None, error_code: int | None = None):
        super().__init__(message)
        # 界面已有失败标题和重试提示，日志与独立更新器仍使用完整消息。
        self.reason = reason or message
        self.error_code = error_code


# ── GitHub API 地址 ──────────────────────────────────────────────────

GITHUB_REPO = "moesnow/March7thAssistant"
GITHUB_API_BASE = f"https://api.github.com/repos/{GITHUB_REPO}"
GITHUB_API_BASES = (GITHUB_API_BASE,)
OFFICIAL_DOWNLOAD_URL = "https://m7a.top"

_GITHUB_API_URLS = [base + "/releases/latest" for base in GITHUB_API_BASES]

_GITHUB_API_PRERELEASE_URLS = [base + "/releases?per_page=1" for base in GITHUB_API_BASES]
_GITHUB_RELEASES_PATH = f"/{GITHUB_REPO}/releases"
_GITHUB_RELEASES_URL = f"https://github.com{_GITHUB_RELEASES_PATH}"


def _github_release_html_url(version: str) -> str:
    return f"{_GITHUB_RELEASES_URL}/tag/{quote(version, safe='')}"


def pick_macos_dmg_asset(
    assets: list[dict],
    *,
    platform_name: str | None = None,
    machine: str | None = None,
    mac_ver: str | None = None,
) -> dict | None:
    """从 GitHub Release 附件列表中匹配兼容当前 macOS 宿主的 DMG 安装包。"""
    if not assets or not is_compatible_macos_dmg_host(
        platform_name=platform_name,
        machine=machine,
        mac_ver=mac_ver,
    ):
        return None
    for asset in assets:
        if not isinstance(asset, dict):
            continue
        name = (asset.get("name") or "").strip().lower()
        if not name:
            url = (asset.get("browser_download_url") or "").strip()
            name = url.rsplit("/", 1)[-1].lower()
        if name.endswith(".dmg") and "macos" in name and "arm64" in name:
            return asset
    return None


# ── 底层工具函数 ─────────────────────────────────────────────────────

def get_local_version() -> str:
    """读取本地版本号。"""
    try:
        with open(to_windows_long_path("./assets/config/version.txt"), "r", encoding="utf-8") as f:
            return f.read().strip()
    except Exception:
        return ""


def is_update_available(remote_version: str, local_version: str) -> bool:
    """比较版本号，判断是否有可用更新。"""
    if not local_version:
        return True
    try:
        return Version(remote_version.lstrip("v")) > Version(local_version.lstrip("v"))
    except Exception:
        return True


def normalize_sha256(value: str | None) -> str:
    """将更新源返回的摘要规范化为纯 SHA-256 十六进制字符串。"""
    if not value:
        return ""

    normalized = value.strip().lower()
    if not normalized:
        return ""

    if ":" in normalized:
        algorithm, digest = normalized.split(":", 1)
        if algorithm != "sha256":
            return ""
        normalized = digest.strip()

    return normalized if re.fullmatch(r"[0-9a-f]{64}", normalized) else ""


def _find_fastest_api(
    urls: list[str],
    proxies: dict[str, str] | None = None,
    timeout: int = 5,
    *, http=requests,
) -> str:
    """并发测速，返回最快的镜像 URL；全部失败时回退到第一个。"""

    stop_event = threading.Event()

    def _ping(url: str) -> tuple[str, float | None]:
        if stop_event.is_set():
            return url, None
        try:
            start = time.monotonic()
            resp = http.head(
                url,
                timeout=timeout,
                allow_redirects=True,
                proxies=proxies,
            )
            if stop_event.is_set():
                return url, None
            elapsed = time.monotonic() - start
            if resp.status_code == 200:
                return url, elapsed
        except Exception:
            pass
        return url, None

    executor = concurrent.futures.ThreadPoolExecutor(max_workers=max(1, min(5, len(urls))))
    futures = {executor.submit(_ping, url): url for url in urls}

    try:
        for future in concurrent.futures.as_completed(futures):
            url, elapsed = future.result()
            if elapsed is not None:
                stop_event.set()
                executor.shutdown(wait=False, cancel_futures=True)
                return url
    except Exception:
        stop_event.set()
        executor.shutdown(wait=False, cancel_futures=True)
        raise

    executor.shutdown(wait=False)
    return urls[0]


def pick_asset(assets: list[dict], full: bool = True) -> dict | None:
    """从 release assets 中挑选匹配的资源对象。"""
    for asset in assets:
        url = asset.get("browser_download_url", "")
        if not url:
            continue
        filename = asset.get("name") or urlsplit(url).path.rsplit("/", 1)[-1]
        if filename.lower().endswith((".7z", ".zip")) and ("full" in filename) == full:
            return asset
    return None


# ── 从 HTTP 响应推断文件扩展名 ───────────────────────────────────────

_CONTENT_TYPE_EXT_MAP = {
    "application/zip": ".zip",
    "application/x-7z-compressed": ".7z",
    "application/x-apple-diskimage": ".dmg",
    "application/x-tar": ".tar",
    "application/gzip": ".tar.gz",
    "application/x-bzip2": ".tar.bz2",
    "application/x-xz": ".tar.xz",
    "application/x-msdownload": ".exe",
    "application/octet-stream": ".bin",
    "application/x-executable": ".bin",
}


def guess_extension_from_content_type(content_type: str | None) -> str | None:
    """从 Content-Type 推断文件扩展名。"""
    if not content_type:
        return None
    mime = content_type.split(";")[0].strip().lower()
    return _CONTENT_TYPE_EXT_MAP.get(mime)


def detect_extension_from_url(url: str) -> str | None:
    """发送 HEAD 请求，从 Content-Type 推断文件扩展名。"""
    try:
        resp = requests.head(
            url,
            timeout=10,
            allow_redirects=True,
            proxies=get_update_download_requests_proxies(),
        )
        ct = resp.headers.get("Content-Type")
        return guess_extension_from_content_type(ct)
    except Exception:
        return None


# ── Mirror酱 API ─────────────────────────────────────────────────────

MIRRORCHYAN_ERROR_RESOURCE_NOT_FOUND = 8001

_CDK_ERROR_MESSAGES = {
    7001: "Mirror酱 CDK 已过期",
    7002: "Mirror酱 CDK 错误",
    7003: "Mirror酱 CDK 今日下载次数已达上限",
    7004: "Mirror酱 CDK 类型和待下载的资源不匹配",
    7005: "Mirror酱 CDK 已被封禁",
    8001: "Mirror酱 暂未提供当前平台或通道的更新包",
    8002: "Mirror酱 系统参数不受支持",
    8003: "Mirror酱 架构参数不受支持",
    8004: "Mirror酱 更新通道参数不受支持",
    8009: "当前 Mirror酱 CDK 不支持实际下载，请使用正式 CDK",
}


def _mirrorchyan_user_agent(*, macos_bundle: bool | None = None) -> str:
    is_macos = is_macos_bundle_update_supported() if macos_bundle is None else macos_bundle
    return "m7a_app_macos" if is_macos else "m7a_app"


def _resolve_mirrorchyan_dmg_filename(dl_url: str, version_name: str) -> str:
    candidate = os.path.basename(unquote(urlsplit(dl_url).path)).strip()
    if candidate and candidate.lower().endswith(".dmg") and "/" not in candidate and "\\" not in candidate:
        return candidate
    return f"March7thAssistant-{version_name}_macos_arm64.dmg"


def _parse_mirrorchyan_response(resp) -> dict:
    try:
        data = resp.json()
    except Exception as exc:
        raise VersionCheckError(
            f"{tr('Mirror酱 API 请求失败')} (HTTP {resp.status_code}): {exc}",
            error_code=resp.status_code if isinstance(resp.status_code, int) else None,
        ) from exc

    if not isinstance(data, dict):
        raise VersionCheckError(
            f"{tr('Mirror酱 API 请求失败')} (HTTP {resp.status_code}): invalid response",
            error_code=resp.status_code if isinstance(resp.status_code, int) else None,
        )

    if resp.status_code != 200 or data.get("code") != 0:
        code = data.get("code", resp.status_code)
        msg = data.get("msg", "unknown error")
        if code in _CDK_ERROR_MESSAGES:
            msg = tr(_CDK_ERROR_MESSAGES[code])
        raise VersionCheckError(
            f"{tr('Mirror酱 API 请求失败')} (code={code}): {msg}",
            error_code=code if isinstance(code, int) else None,
        )

    payload = data.get("data")
    if not isinstance(payload, dict):
        raise VersionCheckError(f"{tr('Mirror酱 API 请求失败')}: missing data")
    return payload


def _check_mirrorchyan(
    cdk: str,
    prerelease: bool,
    current_version: str,
    proxies: dict[str, str] | None = None,
    *, http=requests,
) -> UpdateInfo | None:
    """通过 Mirror酱 API 检测更新。

    返回 UpdateInfo 如果有新版本；返回 None 如果已是最新。
    """
    macos_bundle = is_macos_bundle_update_supported()
    encoded_version = quote(current_version, safe="")
    encoded_cdk = quote(cdk, safe="")
    user_agent = _mirrorchyan_user_agent(macos_bundle=macos_bundle)
    api_url = (
        "https://mirrorchyan.com/api/resources/March7thAssistant/latest"
        f"?current_version={encoded_version}&cdk={encoded_cdk}"
    )
    if macos_bundle:
        # 与 16.upload_mirrorchyan_macos.yml 上传参数（darwin / arm64）保持一致
        api_url += "&os=darwin&arch=arm64"
    api_url += f"&user_agent={user_agent}"
    if prerelease:
        api_url += "&channel=beta"

    masked_url = api_url.replace(f"cdk={encoded_cdk}", "cdk=***" if cdk else "cdk=")
    log.debug(f"Mirror酱 API: {masked_url}")

    try:
        resp = http.get(api_url, timeout=10, proxies=proxies)
    except concurrent.futures.CancelledError:
        raise
    except Exception as e:
        raise VersionCheckError(f"{tr('Mirror酱 API 请求失败')}: {e}") from e

    payload = _parse_mirrorchyan_response(resp)
    version_name = str(payload.get("version_name") or "").strip()
    if not version_name:
        raise VersionCheckError(f"{tr('Mirror酱 API 请求失败')}: missing version_name")
    try:
        parsed_version = Version(version_name.lstrip("v"))
    except Exception as exc:
        raise VersionCheckError(f"{tr('Mirror酱 API 请求失败')}: invalid version_name") from exc
    if not prerelease and parsed_version.is_prerelease:
        raise VersionCheckError(f"{tr('Mirror酱 API 请求失败')}: unexpected prerelease version")

    if not is_update_available(version_name, current_version):
        log.info(f"Mirror酱 确认已是最新版本: {current_version}")
        return None

    # 有新版本时才访问 url 字段（最新版本或未带有效 CDK 时 API 不返回该字段）
    dl_url = str(payload.get("url") or "").strip()
    if not dl_url:
        raise VersionCheckError(tr("Mirror酱 未返回下载地址，请检查 CDK 是否有效"))
    sha256 = normalize_sha256(payload.get("sha256"))
    raw_note = payload.get("release_note")
    release_note = raw_note if isinstance(raw_note, str) else ""
    update_type = str(payload.get("update_type") or "").strip().lower()
    html_url = _github_release_html_url(version_name)

    if macos_bundle:
        if update_type and update_type != "full":
            raise VersionCheckError(tr("Mirror酱 返回了不受支持的 macOS 更新包类型"))
        file_name = _resolve_mirrorchyan_dmg_filename(dl_url, version_name)
        log.info(f"Mirror酱 发现新版本 (macOS): {version_name}")
        return UpdateInfo(
            source="MirrorChyan",
            url=dl_url,
            file_name=file_name,
            version=version_name,
            sha256=sha256,
            release_note=release_note,
            html_url=html_url,
            api_base=None,
            has_compatible_macos_dmg=True,
        )

    file_name = f"March7thAssistant-{version_name}.zip"
    log.info(f"Mirror酱 发现新版本: {version_name}")
    return UpdateInfo(
        source="MirrorChyan",
        url=dl_url,
        file_name=file_name,
        version=version_name,
        sha256=sha256,
        release_note=release_note,
        html_url=html_url,
        api_base=None,
    )


def recover_github_info_from_manifest(
    version: str,
    release_note: str,
    full: bool = True,
    *,
    require_asset: bool = True,
    allow_missing_asset: bool = False,
) -> UpdateInfo | None:
    """从更新日志隐藏清单注释中恢复 GitHub 下载信息。

    当 ``require_asset=True`` 且日志中缺少与 ``version`` 匹配的合法清单时返回 ``None``；
    当清单存在但缺少当前平台兼容安装包且 ``allow_missing_asset=False`` 时，
    按与 GitHub API 一致的语义抛出 ``VersionCheckError``。
    """
    manifest = parse_release_manifest(release_note, expected_tag=version)
    if manifest is None:
        if not require_asset:
            return _github_update_info(
                version,
                None,
                full,
                html_url=_github_release_html_url(version),
                release_note=release_note,
                api_base=None,
                require_asset=False,
            )
        return None

    return _github_update_info(
        manifest.tag,
        manifest.to_github_assets(),
        full,
        html_url=manifest.html_url(),
        release_note=release_note,
        api_base=None,
        require_asset=require_asset,
        allow_missing_asset=allow_missing_asset,
    )


def _fetch_mirrorchyan_release_note(
    prerelease: bool,
    current_version: str,
    proxies: dict[str, str] | None = None,
    *,
    http=requests,
) -> tuple[str, str] | None:
    """无 CDK 请求 Mirror酱 公开接口，返回 ``(version_name, release_note)``；已是最新时返回 ``None``。"""
    user_agent = _mirrorchyan_user_agent()
    # 不传 cdk、os/arch 与 current_version：与 GitHub /releases/latest 语义对齐，
    # 且避免服务端因同版本返回 placeholder 而丢失更新日志内容。
    api_url = (
        "https://mirrorchyan.com/api/resources/March7thAssistant/latest"
        f"?user_agent={user_agent}"
    )
    if prerelease:
        api_url += "&channel=beta"

    log.debug(f"Mirror酱 无 CDK 备选 API: {api_url}")
    try:
        resp = http.get(api_url, timeout=10, proxies=proxies)
    except concurrent.futures.CancelledError:
        raise
    except Exception as exc:
        raise VersionCheckError(f"{tr('Mirror酱 API 请求失败')}: {exc}") from exc

    payload = _parse_mirrorchyan_response(resp)
    version_name = str(payload.get("version_name") or "").strip()
    if not version_name:
        raise VersionCheckError(f"{tr('Mirror酱 API 请求失败')}: missing version_name")
    try:
        parsed_version = Version(version_name.lstrip("v"))
    except Exception as exc:
        raise VersionCheckError(f"{tr('Mirror酱 API 请求失败')}: invalid version_name") from exc
    if not prerelease and parsed_version.is_prerelease:
        raise VersionCheckError(f"{tr('Mirror酱 API 请求失败')}: unexpected prerelease version")

    if not is_update_available(version_name, current_version):
        log.info(f"Mirror酱（无 CDK 备选）确认已是最新版本: {current_version}")
        return None

    raw_note = payload.get("release_note")
    release_note = raw_note if isinstance(raw_note, str) else ""
    return version_name, release_note


def validate_mirrorchyan_cdk(
    cdk: str,
    proxies: dict[str, str] | None = None,
) -> int | float:
    """验证 Mirror酱 CDK 有效性，返回 cdk_expired_time 时间戳。"""
    current_version = get_local_version()
    request_proxies = get_update_download_requests_proxies() if proxies is None else proxies
    encoded_version = quote(current_version, safe="")
    encoded_cdk = quote(cdk, safe="")
    user_agent = _mirrorchyan_user_agent()
    # CDK 按项目（March7thAssistant）全局校验，不附加 os/arch，避免单端同步前误报 8001。
    api_url = (
        "https://mirrorchyan.com/api/resources/March7thAssistant/latest"
        f"?current_version={encoded_version}&cdk={encoded_cdk}&user_agent={user_agent}"
    )
    masked_url = api_url.replace(f"cdk={encoded_cdk}", "cdk=***" if cdk else "cdk=")
    log.debug(f"Mirror酱 CDK 验证: {masked_url}")

    try:
        resp = requests.get(api_url, timeout=10, proxies=request_proxies)
    except Exception as e:
        raise VersionCheckError(f"{tr('Mirror酱 API 请求失败')}: {e}") from e

    payload = _parse_mirrorchyan_response(resp)
    expired_time = payload.get("cdk_expired_time")
    if not isinstance(expired_time, (int, float)) or expired_time <= 0:
        raise VersionCheckError(f"{tr('Mirror酱 API 请求失败')}: missing cdk_expired_time")
    return expired_time


# ── GitHub API ───────────────────────────────────────────────────────

def get_github_api_auth_headers() -> dict[str, str]:
    """读取仅供 api.github.com 使用的认证头。"""
    from module.config import cfg

    configured = cfg.get_value("github_token")
    token = configured.strip() if isinstance(configured, str) else ""
    token = token or os.environ.get("GITHUB_TOKEN", "").strip()
    if not token:
        return {}
    if not (token.isascii() and token.isprintable()):
        log.warning("GitHub Token 包含无效字符")
        return {}
    return {"Authorization": f"Bearer {token}"}


def _check_github(
    prerelease: bool,
    current_version: str,
    full: bool = True,
    proxies: dict[str, str] | None = None,
    *, http=requests,
    require_asset: bool = True,
    allow_missing_asset: bool = False,
    mirrorchyan_manifest_fallback: bool = True,
) -> UpdateInfo | None:
    """通过 GitHub API 检测更新；访问失败时可选回退至 Mirror酱 无 CDK 更新日志清单。

    返回 UpdateInfo 如果有新版本；返回 None 如果已是最新。
    """
    urls = _GITHUB_API_PRERELEASE_URLS if prerelease else _GITHUB_API_URLS
    auth_headers = get_github_api_auth_headers()
    first_api = urls[0] if (auth_headers or len(urls) <= 1) else _find_fastest_api(urls, proxies=proxies, http=http)
    last_error = None
    http_error = ""
    rate_limited_api = ""
    # 测速成功只代表 HTTP 可达；响应内容异常时依次尝试其他接口，每个地址只请求一次。
    for api_url in dict.fromkeys([first_api, *urls]):
        log.debug(f"GitHub API: {api_url}")
        try:
            auth = {}
            if auth_headers and api_url == urls[0]:
                auth = {"headers": auth_headers, "allow_redirects": False}
            resp = http.get(api_url, timeout=10, proxies=proxies, **auth)
            if resp.status_code == 403:
                rate_limited_api = api_url
                break
            if resp.status_code != 200:
                http_error = f"HTTP {resp.status_code}"
                raise VersionCheckError(http_error)
            raw = resp.json()
            if prerelease:
                if not isinstance(raw, list) or not raw:
                    raise ValueError("发布列表为空或类型错误")
                release = raw[0]
            else:
                release = raw
            if not isinstance(release, dict):
                raise ValueError("发布信息不是对象")
            version = release.get("tag_name")
            if not isinstance(version, str) or not version.strip():
                raise ValueError("发布信息缺少有效版本号")
            # 保持历史版本号的宽松解析规则，但拒绝完全无法识别的版本号。
            Version(version.lstrip("v"))
        except concurrent.futures.CancelledError:
            raise
        except Exception as error:
            last_error = error
            log.warning(f"GitHub 更新接口失败: {api_url}: {type(error).__name__}: {error}")
            continue
        if not is_update_available(version, current_version):
            log.info(f"GitHub 确认已是最新版本: {current_version}")
            return None

        raw_assets = release.get("assets")
        assets = raw_assets if isinstance(raw_assets, list) else None
        return _github_update_info(
            version, assets, full,
            release_note=release.get("body", ""), html_url=release.get("html_url", ""),
            api_base=api_url.rsplit("/releases", 1)[0],
            require_asset=require_asset,
            allow_missing_asset=allow_missing_asset,
        )

    github_error: VersionCheckError
    if rate_limited_api:
        log.warning(f"GitHub 更新接口返回 HTTP 403，改用 GitHub Releases 页面: {rate_limited_api}")
        try:
            page_result = _fetch_github_releases_page(
                prerelease, current_version, proxies, http=http, require_asset=require_asset,
            )
        except concurrent.futures.CancelledError:
            raise
        except Exception as error:
            message = tr("读取 GitHub Releases 页面失败（GitHub API 返回 HTTP 403）")
            reason = error.reason if isinstance(error, VersionCheckError) else str(error)
            github_error = VersionCheckError(f"{message} · {error}", reason=f"{message} · {reason}")
            github_error.__cause__ = error
        else:
            if page_result is None:
                return None
            page_version, page_assets, page_html_url = page_result
            return _github_update_info(
                page_version, page_assets, full, html_url=page_html_url,
                require_asset=require_asset, allow_missing_asset=allow_missing_asset,
            )
    else:
        detail = f" ({http_error})" if http_error else ""
        github_error = VersionCheckError(
            f"{tr('检测更新失败')}: {tr('更新接口未返回有效版本信息，请稍后重试')}{detail}",
            reason=tr("更新接口未返回有效版本信息") + detail,
        )
        github_error.__cause__ = last_error

    if not mirrorchyan_manifest_fallback:
        raise github_error

    log.warning(f"GitHub 检测更新失败，尝试通过 Mirror酱 无 CDK 获取更新日志清单: {github_error}")
    try:
        fetched = _fetch_mirrorchyan_release_note(
            prerelease, current_version, proxies, http=http,
        )
    except concurrent.futures.CancelledError:
        raise
    except Exception as fallback_error:
        log.warning(f"Mirror酱 无 CDK 备选检测失败: {fallback_error}")
        raise github_error

    if fetched is None:
        return None
    fallback_version, fallback_note = fetched
    manifest = parse_release_manifest(fallback_note, expected_tag=fallback_version)
    if manifest is None and require_asset:
        log.warning(f"Mirror酱 无 CDK 备选返回的更新日志缺少有效清单（版本 {fallback_version}）")
        raise github_error

    html_url = manifest.html_url() if manifest is not None else _github_release_html_url(fallback_version)
    assets = manifest.to_github_assets() if manifest is not None else None
    info = _github_update_info(
        fallback_version,
        assets,
        full,
        html_url=html_url,
        release_note=fallback_note,
        api_base=None,
        require_asset=require_asset,
        allow_missing_asset=allow_missing_asset,
    )
    log.info(f"Mirror酱（无 CDK 备选）已从更新日志清单恢复 GitHub 更新信息: {info.version}")
    return info


def _github_update_info(version: str, assets: list[dict] | None, full: bool, *,
                        html_url: str, release_note: str = "", api_base: str | None = None,
                        require_asset: bool = True, allow_missing_asset: bool = False) -> UpdateInfo:
    if not require_asset:
        has_macos_dmg = None if assets is None else (pick_macos_dmg_asset(assets) is not None)
        log.info(f"GitHub 发现新版本: {version}")
        return UpdateInfo(
            source="GitHub",
            url="",
            file_name="",
            version=version,
            sha256="",
            release_note=release_note,
            html_url=html_url,
            api_base=api_base,
            has_compatible_macos_dmg=has_macos_dmg,
        )

    if is_macos_bundle_update_supported():
        asset = pick_macos_dmg_asset(assets or [])
        if not asset:
            if allow_missing_asset:
                log.info(f"GitHub 发现新版本 {version}，但当前发布暂未包含兼容的 macOS 安装包")
                return UpdateInfo(
                    source="GitHub",
                    url="",
                    file_name="",
                    version=version,
                    sha256="",
                    release_note=release_note,
                    html_url=html_url,
                    api_base=api_base,
                    has_compatible_macos_dmg=False,
                )
            raise VersionCheckError(tr("当前新版本暂未提供兼容的 macOS 安装包"))
        download_url = asset.get("browser_download_url", "")
        file_name = asset.get("name") or download_url.rsplit("/", 1)[-1]
        sha256 = normalize_sha256(asset.get("digest") or asset.get("sha256"))
        log.info(f"GitHub 发现新版本 (macOS): {version}")
        return UpdateInfo(
            source="GitHub",
            url=download_url,
            file_name=file_name,
            version=version,
            sha256=sha256,
            release_note=release_note,
            html_url=html_url,
            api_base=api_base,
            has_compatible_macos_dmg=True,
        )

    asset = pick_asset(assets or [], full=full)
    if not asset:
        raise VersionCheckError(tr("没有找到合适的下载URL"))

    download_url = asset.get("browser_download_url", "")
    file_name = asset.get("name") or download_url.rsplit("/", 1)[-1]
    sha256 = normalize_sha256(asset.get("digest") or asset.get("sha256"))
    log.info(f"GitHub 发现新版本: {version}")
    return UpdateInfo(
        source="GitHub",
        url=download_url,
        file_name=file_name,
        version=version,
        sha256=sha256,
        release_note=release_note,
        html_url=html_url,
        api_base=api_base,
    )


# ── GitHub Releases 页面 ─────────────────────────────────────────────

def _github_release_path(link: str) -> str:
    parts = urlsplit(urljoin(_GITHUB_RELEASES_URL, link))
    if parts.scheme == "https" and parts.netloc == "github.com" and not (parts.query or parts.fragment):
        return unquote(parts.path)
    return ""


def _release_tag(link: str, endpoint: str) -> str:
    prefix = f"{_GITHUB_RELEASES_PATH}/{endpoint}/"
    path = _github_release_path(link)
    if not path.startswith(prefix):
        return ""
    tag = path.removeprefix(prefix)
    try:
        Version(tag, strict=True)
    except ValueError:
        return ""
    return tag


class _GitHubReleasesParser(HTMLParser):
    """读取发布列表的资源片段地址，或读取指定版本的资源片段。"""

    def __init__(self, version: str = ""):
        super().__init__()
        self.version = version
        self.assets: list[dict] = []
        self._download_prefix = f"{_GITHUB_RELEASES_PATH}/download/{version}/" if version else ""
        self._asset = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "include-fragment" and not self.version:
            self.version = _release_tag(attrs.get("src") or "", "expanded_assets")
        elif tag == "a" and self._download_prefix:
            path = _github_release_path(attrs.get("href") or "")
            if not path.startswith(self._download_prefix):
                return
            name = path.removeprefix(self._download_prefix)
            if name and "/" not in name and "\\" not in name:
                url = f"{_GITHUB_RELEASES_URL}/download/{quote(self.version, safe='')}/{quote(name, safe='')}"
                self._asset = {"name": name, "browser_download_url": url}
                self.assets.append(self._asset)
        elif tag == "clipboard-copy" and self._asset is not None:
            digest = normalize_sha256(attrs.get("value"))
            if digest:
                self._asset["digest"] = digest

    def handle_endtag(self, tag):
        if tag == "li":
            self._asset = None


def _fetch_github_releases_page(
    prerelease: bool,
    current_version: str,
    proxies: dict[str, str] | None,
    *,
    http=requests,
    require_asset: bool = True,
) -> tuple[str, list[dict] | None, str] | None:
    # 正式版由 /latest 重定向指定，公测频道取发布列表的第一项（可能是正式版）。
    url = _GITHUB_RELEASES_URL if prerelease else _GITHUB_RELEASES_URL + "/latest"
    page = http.get(url, timeout=10, proxies=proxies, allow_redirects=False)
    if not prerelease and page.status_code in (301, 302, 303, 307, 308):
        version = _release_tag(page.headers.get("Location", ""), "tag")
    elif page.status_code == 200:
        parser = _GitHubReleasesParser()
        parser.feed(page.text)
        version = parser.version
    else:
        raise VersionCheckError(f"HTTP {page.status_code}")
    if not version:
        raise VersionCheckError(
            tr("更新接口未返回有效版本信息，请稍后重试"), reason=tr("更新接口未返回有效版本信息"),
        )

    if not is_update_available(version, current_version):
        log.info(f"GitHub 确认已是最新版本: {current_version}")
        return None

    tag = quote(version, safe="")
    html_url = f"{_GITHUB_RELEASES_URL}/tag/{tag}"
    if not require_asset:
        return version, None, html_url

    assets = http.get(f"{_GITHUB_RELEASES_URL}/expanded_assets/{tag}", timeout=10,
                      proxies=proxies, allow_redirects=False)
    if assets.status_code != 200:
        raise VersionCheckError(f"HTTP {assets.status_code}")
    parser = _GitHubReleasesParser(version)
    parser.feed(assets.text)
    return version, parser.assets, html_url


def _check_github_releases_page(prerelease: bool, current_version: str, full: bool,
                                proxies: dict[str, str] | None, *, http=requests,
                                require_asset: bool = True,
                                allow_missing_asset: bool = False) -> UpdateInfo | None:
    fetched = _fetch_github_releases_page(
        prerelease, current_version, proxies, http=http, require_asset=require_asset,
    )
    if fetched is None:
        return None
    version, assets, html_url = fetched
    return _github_update_info(
        version, assets, full, html_url=html_url,
        require_asset=require_asset, allow_missing_asset=allow_missing_asset,
    )


# ── 统一入口 ─────────────────────────────────────────────────────────

def check_for_update(
    source: str = "GitHub",
    cdk: str = "",
    prerelease: bool = False,
    full: bool = True,
    mirrorchyan_fallback: bool = True,
    *, http=requests,
    require_asset: bool | None = None,
    allow_missing_asset: bool = False,
) -> UpdateInfo | None:
    """检测更新的统一入口。

    根据 source 参数选择更新源。mirrorchyan_fallback 控制 Mirror酱 失败时是否回退到 GitHub。

    Args:
        source: "GitHub" 或 "MirrorChyan"
        cdk: Mirror酱 CDK 密钥
        prerelease: 是否检测公测版
        full: 是否优先下载完整包
        mirrorchyan_fallback: Mirror酱 失败时是否回退到 GitHub（默认 True）
        http: 提供 get/head 的 HTTP 客户端，图形界面用它取消退出时的网络等待
        require_asset: 是否要求返回可下载的安装包附件；None 表示按平台能力自动决定
        allow_missing_asset: macOS 打包版下当目标发布暂缺 DMG 时是否允许返回无下载链接的版本信息

    Returns:
        UpdateInfo 如果有新版本；None 如果已是最新。

    Raises:
        VersionCheckError: 检测失败。mirrorchyan_fallback=False 时 Mirror酱 错误会直接抛出。
    """
    need_asset = supports_in_app_update() if require_asset is None else bool(require_asset)
    clean_cdk = (cdk or "").strip()
    current_version = get_local_version()
    request_proxies = get_update_download_requests_proxies()
    proxy_desc = get_update_requests_proxy_description()
    log.debug(f"版本检测: source={source}, prerelease={prerelease}, "
              f"current={current_version}, cdk={'***' if clean_cdk else 'empty'}, require_asset={need_asset}")
    if proxy_desc:
        log.info(f"更新检测使用代理: {proxy_desc}")

    # 当更新源选择 Mirror酱 且 CDK 非空（且平台支持应用内更新）时，直接通过 Mirror酱 检查更新。
    if need_asset and source == "MirrorChyan" and clean_cdk:
        try:
            result = _check_mirrorchyan(clean_cdk, prerelease, current_version, request_proxies, http=http)
            if result is not None:
                log.debug(f"Mirror酱 检测结果: {result}")
                return result
            return None  # Mirror酱 确认已是最新
        except concurrent.futures.CancelledError:
            raise
        except Exception as e:
            if not mirrorchyan_fallback:
                log.warning(f"Mirror酱 检测失败: {e}")
                raise
            log.warning(f"Mirror酱 检测失败，回退到 GitHub: {e}")

    # 其他情况优先访问 GitHub API，失败后再尝试通过 Mirror酱 无 CDK 请求更新并从更新日志清单恢复信息。
    result = _check_github(
        prerelease, current_version, full, request_proxies, http=http,
        require_asset=need_asset, allow_missing_asset=allow_missing_asset,
    )
    log.debug(f"GitHub 检测结果: {result}")
    return result
