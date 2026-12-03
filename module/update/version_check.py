"""统一的版本检测模块。

所有更新入口（主循环通知、图形界面、命令行、独立更新程序）共用此模块，
避免重复实现 GitHub / Mirror酱 的 API 调用和版本比较逻辑。
"""
from __future__ import annotations

import concurrent.futures
import json
import os
import re
import time
import threading
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import quote, unquote, urljoin, urlsplit

import requests

from module.logger import log
from module.localization import tr
from module.update.download_proxy import (
    get_update_download_requests_proxies,
    get_update_requests_proxy_description,
)
from utils.version import Version


UPDATE_SOURCE_GITHUB = "GitHub"
UPDATE_SOURCE_GHFAST = "GhFast"
UPDATE_SOURCE_MIRRORCHYAN = "MirrorChyan"
UPDATE_SOURCE_CUSTOM = "Custom"
GHFAST_MIRROR_BASE = "https://ghfast.top"


@dataclass
class UpdateInfo:
    """标准化的更新信息，供所有消费方使用。"""
    source: str          # "GitHub" | "GhFast" | "MirrorChyan" | "Custom"
    url: str             # 下载链接
    file_name: str       # 文件名
    version: str         # 远程版本号（tag_name）
    sha256: str = ""      # 下载文件 SHA-256（如果更新源提供）
    release_note: str = ""   # 更新日志（Markdown）
    html_url: str = ""       # 发布页面 URL（仅 GitHub 系列来源有值）
    api_base: str | None = ""  # GitHub API 地址（含镜像前缀），None 表示来自 Releases 页面
    mirror_base: str = ""      # 镜像前缀（如 https://ghfast.top）


@dataclass(frozen=True)
class SourceTestResult:
    """自定义更新源连通性测试结果。"""
    ok: bool
    message: str
    version: str = ""
    latency_ms: int = 0
    download_url: str = ""


class VersionCheckError(RuntimeError):
    """版本检测流程基础异常。"""


# ── GitHub API 镜像列表 ──────────────────────────────────────────────

GITHUB_REPO = "moesnow/March7thAssistant"
GITHUB_API_BASE = f"https://api.github.com/repos/{GITHUB_REPO}"
GITHUB_API_BASES = (GITHUB_API_BASE, f"https://github.kotori.top/{GITHUB_API_BASE}")

_GITHUB_API_URLS = [base + "/releases/latest" for base in GITHUB_API_BASES]

_GITHUB_API_PRERELEASE_URLS = [base + "/releases?per_page=1" for base in GITHUB_API_BASES]
_GITHUB_RELEASES_PATH = f"/{GITHUB_REPO}/releases"
_GITHUB_RELEASES_URL = f"https://github.com{_GITHUB_RELEASES_PATH}"


# ── 底层工具函数 ─────────────────────────────────────────────────────

def get_local_version() -> str:
    """读取本地版本号。"""
    try:
        with open("./assets/config/version.txt", "r", encoding="utf-8") as f:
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
) -> str:
    """并发测速，返回最快的镜像 URL；全部失败时回退到第一个。"""

    stop_event = threading.Event()

    def _ping(url: str) -> tuple[str, float | None]:
        if stop_event.is_set():
            return url, None
        try:
            start = time.monotonic()
            resp = requests.head(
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

_CDK_ERROR_MESSAGES = {
    7001: "Mirror酱 CDK 已过期",
    7002: "Mirror酱 CDK 错误",
    7003: "Mirror酱 CDK 今日下载次数已达上限",
    7004: "Mirror酱 CDK 类型和待下载的资源不匹配",
    7005: "Mirror酱 CDK 已被封禁",
}


def _check_mirrorchyan(
    cdk: str,
    prerelease: bool,
    current_version: str,
    proxies: dict[str, str] | None = None,
) -> UpdateInfo | None:
    """通过 Mirror酱 API 检测更新。

    返回 UpdateInfo 如果有新版本；返回 None 如果已是最新。
    """
    api_url = (
        "https://mirrorchyan.com/api/resources/March7thAssistant/latest"
        f"?current_version={current_version}&cdk={cdk}&user_agent=m7a_app"
    )
    if prerelease:
        api_url += "&channel=beta"

    masked_url = api_url.replace(f"cdk={cdk}", f"cdk=***" if cdk else f"cdk={cdk}")
    log.debug(f"Mirror酱 API: {masked_url}")

    try:
        resp = requests.get(api_url, timeout=10, proxies=proxies)
        data = resp.json()
    except Exception as e:
        raise VersionCheckError(f"{tr('Mirror酱 API 请求失败')}: {e}") from e

    if resp.status_code != 200 or data.get("code") != 0:
        code = data.get("code", resp.status_code)
        msg = data.get("msg", "unknown error")
        # CDK 相关错误优先使用预定义的本地化消息
        if code in _CDK_ERROR_MESSAGES:
            msg = tr(_CDK_ERROR_MESSAGES[code])
        raise VersionCheckError(f"{tr('Mirror酱 API 请求失败')} (code={code}): {msg}")

    version_name = data["data"]["version_name"]

    if not is_update_available(version_name, current_version):
        log.info(f"Mirror酱 确认已是最新版本: {current_version}")
        return None

    # 有新版本时才访问 url 字段（最新版本时 API 不返回该字段）
    dl_url = data["data"]["url"]
    sha256 = normalize_sha256(data["data"].get("sha256"))
    release_note = data["data"].get("release_note", "")
    file_name = f"March7thAssistant-{version_name}.zip"
    log.info(f"Mirror酱 发现新版本: {version_name}")
    return UpdateInfo(
        source="MirrorChyan",
        url=dl_url,
        file_name=file_name,
        version=version_name,
        sha256=sha256,
        release_note=release_note,
    )


def validate_mirrorchyan_cdk(
    cdk: str,
    proxies: dict[str, str] | None = None,
) -> int | float:
    """验证 Mirror酱 CDK 有效性，返回 cdk_expired_time 时间戳。"""
    current_version = get_local_version()
    api_url = (
        "https://mirrorchyan.com/api/resources/March7thAssistant/latest"
        f"?current_version={current_version}&cdk={cdk}&user_agent=m7a_app"
    )
    masked_url = api_url.replace(f"cdk={cdk}", f"cdk=***" if cdk else f"cdk={cdk}")
    log.debug(f"Mirror酱 CDK 验证: {masked_url}")

    try:
        resp = requests.get(api_url, timeout=10, proxies=proxies)
        data = resp.json()
    except Exception as e:
        raise VersionCheckError(f"{tr('Mirror酱 API 请求失败')}: {e}") from e

    if resp.status_code != 200 or data.get("code") != 0:
        code = data.get("code", resp.status_code)
        msg = data.get("msg", "unknown error")
        if code in _CDK_ERROR_MESSAGES:
            msg = tr(_CDK_ERROR_MESSAGES[code])
        raise VersionCheckError(f"{tr('Mirror酱 API 请求失败')} (code={code}): {msg}")

    return data["data"]["cdk_expired_time"]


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
) -> UpdateInfo | None:
    """通过 GitHub API 检测更新。

    返回 UpdateInfo 如果有新版本；返回 None 如果已是最新。
    """
    urls = _GITHUB_API_PRERELEASE_URLS if prerelease else _GITHUB_API_URLS
    auth_headers = get_github_api_auth_headers()
    first_api = urls[0] if auth_headers else _find_fastest_api(urls, proxies=proxies)
    last_error = None
    http_error = ""
    # 测速成功只代表 HTTP 可达；响应内容异常时依次尝试其他接口，每个地址只请求一次。
    for api_url in dict.fromkeys([first_api, *urls]):
        log.debug(f"GitHub API: {api_url}")
        try:
            auth = {}
            if auth_headers and api_url == urls[0]:
                auth = {"headers": auth_headers, "allow_redirects": False}
            resp = requests.get(api_url, timeout=10, proxies=proxies, **auth)
            if resp.status_code == 403:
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
        except Exception as error:
            last_error = error
            log.warning(f"GitHub 更新接口失败: {api_url}: {type(error).__name__}: {error}")
            continue
        if not is_update_available(version, current_version):
            log.info(f"GitHub 确认已是最新版本: {current_version}")
            return None

        return _github_update_info(
            version, release.get("assets", []), full,
            release_note=release.get("body", ""), html_url=release.get("html_url", ""),
            api_base=api_url.rsplit("/releases", 1)[0],
        )
    else:
        detail = f" ({http_error})" if http_error else ""
        raise VersionCheckError(
            f"{tr('检测更新失败')}: {tr('更新接口未返回有效版本信息，请稍后重试')}{detail}"
        ) from last_error

    log.warning(f"GitHub 更新接口返回 HTTP 403，改用 GitHub Releases 页面: {api_url}")
    try:
        return _check_github_releases_page(prerelease, current_version, full, proxies)
    except Exception as error:
        message = tr("读取 GitHub Releases 页面失败（GitHub API 返回 HTTP 403）")
        raise VersionCheckError(f"{message} · {error}") from error


def _github_update_info(version: str, assets: list[dict], full: bool, *,
                        html_url: str, release_note: str = "", api_base: str | None = None,
                        source: str = UPDATE_SOURCE_GITHUB, mirror_base: str = "") -> UpdateInfo:
    asset = pick_asset(assets, full=full)
    if not asset:
        raise VersionCheckError(tr("没有找到合适的下载URL"))

    download_url = asset.get("browser_download_url", "")
    if mirror_base:
        download_url = _rewrite_download_url(download_url, mirror_base)
    file_name = os.path.basename(asset.get("name") or urlsplit(download_url).path.rsplit("/", 1)[-1])
    sha256 = normalize_sha256(asset.get("digest") or asset.get("sha256"))
    log.info(f"{source} 发现新版本: {version}，下载地址: {download_url}")
    return UpdateInfo(
        source=source,
        url=download_url,
        file_name=file_name,
        version=version,
        sha256=sha256,
        release_note=release_note,
        html_url=html_url,
        api_base=api_base,
        mirror_base=mirror_base,
    )


# ── GitHub 镜像与自定义更新源辅助 ───────────────────────────────────

def normalize_custom_update_source(url: str | None) -> str:
    """规范化并严格校验自定义源 URL 前缀。"""
    if url is None:
        return ""
    value = str(url).strip()
    if not value:
        return ""
    if any(ch.isspace() for ch in value):
        raise VersionCheckError(tr("自定义源地址不能包含空白字符，例如 https://ghfast.top/"))
    if "{" in value or "}" in value:
        raise VersionCheckError(tr("自定义源地址只需填写镜像 URL 前缀，无需占位符，例如 https://ghfast.top/"))

    lowered = value.lower()
    if not (lowered.startswith("http://") or lowered.startswith("https://")):
        raise VersionCheckError(tr("自定义源地址必须以 http:// 或 https:// 开头，例如 https://ghfast.top/"))

    if "?" in value:
        raise VersionCheckError(tr("自定义源地址只需填写 URL 前缀，不能包含查询参数（?），例如 https://ghfast.top/"))
    if "#" in value:
        raise VersionCheckError(tr("自定义源地址只需填写 URL 前缀，不能包含锚点（#），例如 https://ghfast.top/"))

    parts = urlsplit(value)
    if parts.username is not None or parts.password is not None:
        raise VersionCheckError(tr("自定义源地址不能包含用户名或密码"))
    if not parts.hostname:
        raise VersionCheckError(tr("自定义源地址缺少有效域名，例如 https://ghfast.top/"))

    path_lower = parts.path.lower()
    if (
        "github.com/" in lowered
        or "api.github.com" in lowered
        or path_lower.endswith((".zip", ".7z", ".exe", ".tar.gz", ".json"))
    ):
        raise VersionCheckError(tr("自定义源地址只需填写镜像 URL 前缀，而不是具体文件或发布链接，例如 https://ghfast.top/"))

    clean_path = parts.path.rstrip("/")
    return f"{parts.scheme.lower()}://{parts.netloc}{clean_path}/"


def _build_mirror_url(mirror_base: str, target_url: str) -> str:
    base = mirror_base.strip()
    if "{url}" in base:
        return base.replace("{url}", target_url)
    return f"{base.rstrip('/')}/{target_url}"


def _rewrite_download_url(download_url: str, mirror_base: str) -> str:
    if not download_url or not mirror_base:
        return download_url
    clean_base = mirror_base.rstrip("/")
    if "{url}" not in mirror_base and download_url.startswith(clean_base + "/"):
        return download_url
    parts = urlsplit(download_url)
    if parts.scheme in ("http", "https") and parts.netloc.lower() in ("github.com", "objects.githubusercontent.com"):
        return _build_mirror_url(mirror_base, download_url)
    if not parts.scheme and not parts.netloc and download_url.startswith(f"/{GITHUB_REPO}/"):
        return _build_mirror_url(mirror_base, f"https://github.com{download_url}")
    return download_url


def _extract_mirrored_github_path(link: str, mirror_base: str = "") -> str:
    if not link:
        return ""
    text = link.strip()
    if not mirror_base:
        return _github_release_path(text)

    if "{url}" in mirror_base:
        template_prefix = mirror_base.split("{url}", 1)[0]
        template_parts = urlsplit(template_prefix)
        joined = urljoin(f"{template_parts.scheme}://{template_parts.netloc}/", text)
        parts = urlsplit(joined)
        if parts.query or parts.fragment:
            return ""
        if parts.scheme == "https" and parts.netloc == "github.com":
            path = unquote(parts.path)
            return path if path.startswith(_GITHUB_RELEASES_PATH) else ""
        if parts.scheme == template_parts.scheme and parts.netloc == template_parts.netloc:
            path = unquote(parts.path)
            for gh_prefix in ("/https://github.com", "/http://github.com", "https://github.com", "http://github.com"):
                if path.startswith(gh_prefix):
                    path = path[len(gh_prefix):]
                    break
            return path if path.startswith(_GITHUB_RELEASES_PATH) else ""
        return ""

    mirror_parts = urlsplit(mirror_base)
    joined = urljoin(f"{mirror_base.rstrip('/')}/", text)
    parts = urlsplit(joined)
    if parts.query or parts.fragment:
        return ""
    if parts.scheme in ("http", "https") and parts.netloc == mirror_parts.netloc:
        path = unquote(parts.path)
        base_path = mirror_parts.path.rstrip("/")
        if base_path and path.startswith(base_path + "/"):
            path = path[len(base_path):]
        for gh_prefix in ("/https://github.com", "/http://github.com", "https://github.com", "http://github.com"):
            if path.startswith(gh_prefix):
                path = path[len(gh_prefix):]
                break
        if path.startswith(_GITHUB_RELEASES_PATH):
            return path
    elif parts.scheme == "https" and parts.netloc == "github.com":
        path = unquote(parts.path)
        if path.startswith(_GITHUB_RELEASES_PATH):
            return path
    return ""


# ── GitHub Releases 页面 ─────────────────────────────────────────────

def _github_release_path(link: str) -> str:
    parts = urlsplit(urljoin(_GITHUB_RELEASES_URL, link))
    if parts.scheme == "https" and parts.netloc == "github.com" and not (parts.query or parts.fragment):
        return unquote(parts.path)
    return ""


def _release_tag(link: str, endpoint: str, mirror_base: str = "") -> str:
    prefix = f"{_GITHUB_RELEASES_PATH}/{endpoint}/"
    path = _extract_mirrored_github_path(link, mirror_base)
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

    def __init__(self, version: str = "", mirror_base: str = ""):
        super().__init__()
        self.version = version
        self.mirror_base = mirror_base
        self.assets: list[dict] = []
        self._download_prefix = f"{_GITHUB_RELEASES_PATH}/download/{version}/" if version else ""
        self._asset = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "include-fragment" and not self.version:
            self.version = _release_tag(attrs.get("src") or "", "expanded_assets", self.mirror_base)
        elif tag == "a" and self._download_prefix:
            path = _extract_mirrored_github_path(attrs.get("href") or "", self.mirror_base)
            if not path.startswith(self._download_prefix):
                return
            name = path.removeprefix(self._download_prefix)
            if name and "/" not in name and "\\" not in name:
                url = f"{_GITHUB_RELEASES_URL}/download/{quote(self.version, safe='')}/{quote(name, safe='')}"
                if self.mirror_base:
                    url = _build_mirror_url(self.mirror_base, url)
                self._asset = {"name": name, "browser_download_url": url}
                self.assets.append(self._asset)
        elif tag == "clipboard-copy" and self._asset is not None:
            digest = normalize_sha256(attrs.get("value"))
            if digest:
                self._asset["digest"] = digest

    def handle_endtag(self, tag):
        if tag == "li":
            self._asset = None


def _check_github_releases_page(prerelease: bool, current_version: str, full: bool,
                                proxies: dict[str, str] | None, *,
                                mirror_base: str = "", source_name: str = UPDATE_SOURCE_GITHUB) -> UpdateInfo | None:
    def _wrap(target: str) -> str:
        return _build_mirror_url(mirror_base, target) if mirror_base else target

    # 正式版由 /latest 重定向指定，公测频道取发布列表的第一项（可能是正式版）。
    url = _wrap(_GITHUB_RELEASES_URL if prerelease else _GITHUB_RELEASES_URL + "/latest")
    page = requests.get(url, timeout=10, proxies=proxies, allow_redirects=False)
    # 部分镜像（如 ghfast.top）屏蔽 /releases 列表页但允许 /releases/latest 重定向，公测频道退回 /releases/latest
    if prerelease and mirror_base and page.status_code in (403, 404):
        log.warning(f"镜像 {mirror_base} 不支持 /releases 列表（HTTP {page.status_code}），改用 /releases/latest")
        url = _wrap(_GITHUB_RELEASES_URL + "/latest")
        page = requests.get(url, timeout=10, proxies=proxies, allow_redirects=False)
        if page.status_code in (301, 302, 303, 307, 308):
            version = _release_tag(page.headers.get("Location", ""), "tag", mirror_base)
        elif page.status_code == 200:
            parser = _GitHubReleasesParser(mirror_base=mirror_base)
            parser.feed(page.text)
            version = parser.version
        else:
            raise VersionCheckError(f"HTTP {page.status_code}")
    elif not prerelease and page.status_code in (301, 302, 303, 307, 308):
        version = _release_tag(page.headers.get("Location", ""), "tag", mirror_base)
    elif page.status_code == 200:
        parser = _GitHubReleasesParser(mirror_base=mirror_base)
        parser.feed(page.text)
        version = parser.version
    else:
        raise VersionCheckError(f"HTTP {page.status_code}")
    if not version:
        raise VersionCheckError(tr("更新接口未返回有效版本信息，请稍后重试"))

    if not is_update_available(version, current_version):
        log.info(f"{source_name} 确认已是最新版本: {current_version}")
        return None

    tag = quote(version, safe="")
    assets = requests.get(_wrap(f"{_GITHUB_RELEASES_URL}/expanded_assets/{tag}"), timeout=10,
                          proxies=proxies, allow_redirects=False)
    if assets.status_code != 200:
        raise VersionCheckError(f"HTTP {assets.status_code}")
    parser = _GitHubReleasesParser(version, mirror_base=mirror_base)
    parser.feed(assets.text)
    return _github_update_info(
        version,
        parser.assets,
        full,
        html_url=f"{_GITHUB_RELEASES_URL}/tag/{tag}",
        api_base=None,
        source=source_name,
        mirror_base=mirror_base,
    )


def _check_github_mirror(
    mirror_base: str,
    prerelease: bool,
    current_version: str,
    full: bool,
    proxies: dict[str, str] | None,
    *,
    source_name: str,
) -> UpdateInfo | None:
    """仅通过指定 GitHub 镜像源检测更新，不携带认证头也不回落直连 GitHub。"""
    api_base = _build_mirror_url(mirror_base, GITHUB_API_BASE)
    api_url = api_base + ("/releases?per_page=1" if prerelease else "/releases/latest")
    log.debug(f"{source_name} 镜像 API: {api_url}")

    api_error: Exception | None = None
    try:
        resp = requests.get(api_url, timeout=10, proxies=proxies)
        if resp.status_code == 200:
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
            Version(version.lstrip("v"))
            if not is_update_available(version, current_version):
                log.info(f"{source_name} 确认已是最新版本: {current_version}")
                return None
            return _github_update_info(
                version,
                release.get("assets", []),
                full,
                release_note=release.get("body", ""),
                html_url=release.get("html_url", "") or f"{_GITHUB_RELEASES_URL}/tag/{quote(version, safe='')}",
                api_base=api_base,
                source=source_name,
                mirror_base=mirror_base,
            )
        api_error = VersionCheckError(f"HTTP {resp.status_code}")
        log.warning(f"{source_name} 镜像 API 返回 HTTP {resp.status_code}，改用同镜像 Releases 页面")
    except Exception as error:
        api_error = error
        log.warning(f"{source_name} 镜像 API 不可用（{error}），改用同镜像 Releases 页面")

    try:
        return _check_github_releases_page(
            prerelease,
            current_version,
            full,
            proxies,
            mirror_base=mirror_base,
            source_name=source_name,
        )
    except Exception as page_error:
        if str(page_error).strip() == "HTTP 404":
            raise VersionCheckError(
                f"{tr('检测更新失败')}: HTTP 404（{tr('该站点可能不支持 GitHub Releases 前缀代理，请使用如 https://ghfast.top/、https://gh-proxy.com/ 等 GitHub 加速镜像')}）"
            ) from (page_error or api_error)
        raise VersionCheckError(f"{tr('检测更新失败')}: {page_error}") from (page_error or api_error)


def _check_custom_source(
    custom_url: str,
    prerelease: bool,
    current_version: str,
    full: bool,
    proxies: dict[str, str] | None,
) -> UpdateInfo | None:
    normalized = normalize_custom_update_source(custom_url)
    if not normalized:
        raise VersionCheckError(tr("尚未配置自定义源地址，请先在设置中填写镜像 URL 前缀"))

    return _check_github_mirror(
        normalized,
        prerelease,
        current_version,
        full,
        proxies,
        source_name=UPDATE_SOURCE_CUSTOM,
    )


def test_custom_update_source(
    custom_url: str,
    *,
    prerelease: bool = False,
    full: bool = True,
    timeout: int = 10,
) -> SourceTestResult:
    """测试自定义更新源是否可用：验证版本检测与下载链接可达性。"""
    started = time.monotonic()
    try:
        normalized = normalize_custom_update_source(custom_url)
        if not normalized:
            return SourceTestResult(ok=False, message=tr("请先填写自定义更新源地址"))

        proxies = get_update_download_requests_proxies()
        info = _check_custom_source(normalized, prerelease, "0.0.0", full, proxies)
        if info is None or not info.url:
            return SourceTestResult(ok=False, message=tr("更新源未返回有效的版本或下载地址"))

        resp = requests.head(info.url, timeout=timeout, allow_redirects=True, proxies=proxies)
        if resp.status_code in (405, 501):
            with requests.get(
                info.url,
                headers={"Range": "bytes=0-0"},
                stream=True,
                timeout=timeout,
                allow_redirects=True,
                proxies=proxies,
            ) as range_resp:
                status_code = range_resp.status_code
        else:
            status_code = resp.status_code

        if status_code not in (200, 206):
            elapsed_ms = int((time.monotonic() - started) * 1000)
            return SourceTestResult(
                ok=False,
                message=tr("下载地址不可用（HTTP {code}）").format(code=status_code),
                version=info.version,
                latency_ms=elapsed_ms,
                download_url=info.url,
            )

        elapsed_ms = int((time.monotonic() - started) * 1000)
        return SourceTestResult(
            ok=True,
            message=tr("可用：检测到版本 {version}（{ms} ms）").format(version=info.version, ms=elapsed_ms),
            version=info.version,
            latency_ms=elapsed_ms,
            download_url=info.url,
        )
    except Exception as error:
        elapsed_ms = int((time.monotonic() - started) * 1000)
        return SourceTestResult(
            ok=False,
            message=str(error) or tr("测试自定义更新源失败"),
            latency_ms=elapsed_ms,
        )


# ── 统一入口 ─────────────────────────────────────────────────────────

def check_for_update(
    source: str = UPDATE_SOURCE_GITHUB,
    cdk: str = "",
    prerelease: bool = False,
    full: bool = True,
    mirrorchyan_fallback: bool = False,
    custom_url: str = "",
) -> UpdateInfo | None:
    """检测更新的统一入口，严格使用用户指定的更新源进行检查。"""
    current_version = get_local_version()
    request_proxies = get_update_download_requests_proxies()
    proxy_desc = get_update_requests_proxy_description()
    log.debug(f"版本检测: source={source}, prerelease={prerelease}, "
              f"current={current_version}, cdk={'***' if cdk else 'empty'}")
    if proxy_desc:
        log.info(f"更新检测使用代理: {proxy_desc}")

    if source == UPDATE_SOURCE_MIRRORCHYAN:
        if not cdk:
            if not mirrorchyan_fallback:
                raise VersionCheckError(tr("尚未配置 Mirror 酱 CDK，请先在设置中填写有效 CDK"))
            log.warning("Mirror酱 CDK 为空，回退到 GitHub")
            return _check_github(prerelease, current_version, full, request_proxies)
        try:
            result = _check_mirrorchyan(cdk, prerelease, current_version, request_proxies)
            if result is not None:
                log.debug(f"Mirror酱 检测结果: {result}")
                return result
            return None
        except Exception as e:
            if not mirrorchyan_fallback:
                log.warning(f"Mirror酱 检测失败: {e}")
                raise
            log.warning(f"Mirror酱 检测失败，回退到 GitHub: {e}")
            return _check_github(prerelease, current_version, full, request_proxies)

    if source == UPDATE_SOURCE_GHFAST:
        result = _check_github_mirror(
            GHFAST_MIRROR_BASE,
            prerelease,
            current_version,
            full,
            request_proxies,
            source_name=UPDATE_SOURCE_GHFAST,
        )
        log.debug(f"GhFast 检测结果: {result}")
        return result

    if source == UPDATE_SOURCE_CUSTOM:
        result = _check_custom_source(custom_url, prerelease, current_version, full, request_proxies)
        log.debug(f"Custom 检测结果: {result}")
        return result

    if source == UPDATE_SOURCE_GITHUB:
        result = _check_github(prerelease, current_version, full, request_proxies)
        log.debug(f"GitHub 检测结果: {result}")
        return result

    raise VersionCheckError(tr("无效的更新源：{source}").format(source=source))


def check_for_configured_update(config=None, *, mirrorchyan_fallback: bool = False) -> UpdateInfo | None:
    """根据配置对象执行版本检测，确保所有入口参数一致。"""
    if config is None:
        from module.config import cfg
        config = cfg
    return check_for_update(
        source=getattr(config, "update_source", UPDATE_SOURCE_GITHUB),
        cdk=getattr(config, "mirrorchyan_cdk", ""),
        prerelease=bool(getattr(config, "update_prerelease_enable", False)),
        full=bool(getattr(config, "update_full_enable", True)),
        mirrorchyan_fallback=mirrorchyan_fallback,
        custom_url=getattr(config, "custom_update_source", ""),
    )
