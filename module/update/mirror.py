"""GitHub 下载源与 API 探测。只依赖标准库和 requests。"""
from __future__ import annotations

import re
import threading
import time
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, nullcontext
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

import requests

DOWNLOAD_PREFIXES = (None, "https://gh-proxy.com/", "https://ghfast.top/", "https://ghproxy.net/")
API_PREFIXES = (None, "https://github.kotori.top/")
_MAX_DOWNLOAD_REDIRECTS = 5


@dataclass(frozen=True)
class ProbeResult:
    ok: bool
    latency: float  # 秒
    total_size: int | None = None
    error: str | None = None


def _source_url(prefix: str | None, url: str) -> str:
    return prefix.strip().rstrip("/") + "/" + url if prefix else url


def build_mirror_urls(original_url: str, prefixes: Iterable[str | None] = DOWNLOAD_PREFIXES) -> tuple[str, ...]:
    """按前缀顺序生成完整镜像地址，直连由调用方单独处理。"""
    if not original_url:
        return ()
    return tuple(dict.fromkeys(_source_url(p, original_url) for p in prefixes if p and p.strip()))


def anonymous_auth(request):
    """覆盖 requests.Session 的默认认证，并移除合并进来的认证头。"""
    request.headers.pop("Authorization", None)
    return request


def _get_download_probe(http, url: str, timeout: float):
    # requests 自动跳转会重新匹配 .netrc；只取目标地址，每一跳都重新匿名请求。
    for _ in range(_MAX_DOWNLOAD_REDIRECTS + 1):
        response = http.get(
            url, timeout=timeout, stream=True, auth=anonymous_auth, allow_redirects=False,
            headers={"Range": "bytes=0-1023", "Accept-Encoding": "identity"},
        )
        if response.status_code not in (301, 302, 303, 307, 308):
            return response
        with closing(response):
            # 只复用 requests 已解码并规范化的 URL，不发送可能带认证头的预备请求。
            next_request = getattr(response, "next", None)
            if isinstance(next_request, requests.PreparedRequest) and next_request.url:
                url = next_request.url
                continue
            # 兼容只提供响应头的注入客户端。
            location = response.headers.get("Location", "").strip()
            if not location:
                raise requests.RequestException("重定向缺少 Location")
            url = urljoin(url, location)
    raise requests.TooManyRedirects("下载源探测重定向次数过多")


def probe_download(prefix: str | None, original_url: str, expected_size: int | None = None,
                   timeout: float = 5, *, http=requests) -> ProbeResult:
    """只检查 Range 响应头。即使服务端忽略 Range，也不读取整包。"""
    started = time.monotonic()
    try:
        # 默认会话只在本次探测的跳转链内复用 Cookie；注入的客户端由调用方管理。
        with (
            (requests.Session() if http is requests else nullcontext(http)) as client,
            closing(_get_download_probe(client, _source_url(prefix, original_url), timeout)) as response,
        ):
            latency = time.monotonic() - started
            if response.status_code != 206:
                return ProbeResult(False, latency, error=f"HTTP {response.status_code}，需要 206")
            mime = response.headers.get("Content-Type", "").partition(";")[0].strip().lower()
            if mime == "text/html":
                return ProbeResult(False, latency, error="返回了 HTML 页面")
            value = response.headers.get("Content-Range", "").strip()
            match = re.fullmatch(r"bytes 0-([0-9]+)/([0-9]+)", value, re.IGNORECASE)
            if not match:
                return ProbeResult(False, latency, error="缺少有效的 Content-Range")
            end, total = map(int, match.groups())
            if total <= 0 or end != min(1023, total - 1):
                return ProbeResult(False, latency, total, "Content-Range 区间不匹配")
            if expected_size not in (None, 0) and total != expected_size:
                return ProbeResult(False, latency, total, "文件大小不匹配")
            return ProbeResult(True, latency, total)
    except (requests.RequestException, ValueError) as error:
        return ProbeResult(False, time.monotonic() - started, error=type(error).__name__)


def probe_api(prefix: str | None, api_url: str, timeout: float = 5, *,
              http=requests, proxies: dict[str, str] | None = None) -> ProbeResult:
    """匿名 GET 探测稳定版或预发布 API，不跟随重定向。"""
    started = time.monotonic()
    try:
        with closing(http.get(
            _source_url(prefix, api_url), timeout=timeout, proxies=proxies,
            allow_redirects=False, auth=anonymous_auth,
        )) as response:
            latency = time.monotonic() - started
            if response.status_code != 200:
                return ProbeResult(False, latency, error=f"HTTP {response.status_code}")
            release = response.json()
            if urlsplit(api_url).path.rstrip("/").endswith("/releases"):
                release = release[0] if isinstance(release, list) and release else None
            tag = release.get("tag_name") if isinstance(release, dict) else None
            if not isinstance(tag, str) or not tag.strip():
                return ProbeResult(False, latency, error="缺少有效的 tag_name")
            return ProbeResult(True, latency)
    except (requests.RequestException, ValueError) as error:
        return ProbeResult(False, time.monotonic() - started, error=type(error).__name__)


class MirrorHealth:
    """由调用方跨轮次复用的冷却记录，None 表示直连。"""

    def __init__(self, cooldown: float = 600, *, clock=time.monotonic):
        self._cooldown = cooldown
        self._clock = clock
        self._until: dict[str | None, float] = {}
        self._lock = threading.Lock()

    def mark_failure(self, prefix: str | None) -> None:
        with self._lock:
            self._until[prefix] = self._clock() + self._cooldown

    def mark_success(self, prefix: str | None) -> None:
        with self._lock:
            self._until.pop(prefix, None)

    def is_available(self, prefix: str | None) -> bool:
        with self._lock:
            until = self._until.get(prefix)
            if until is not None and self._clock() < until:
                return False
            self._until.pop(prefix, None)
            return True


def rank_download_mirrors(original_url: str, prefixes: Iterable[str | None] = DOWNLOAD_PREFIXES,
                          expected_size: int | None = None, timeout: float = 5, *,
                          http=requests, health: MirrorHealth | None = None) -> list[str | None]:
    """按延迟返回可用前缀，等速时保留输入顺序；传入 health 启用跨次冷却。"""
    candidates = [p for p in dict.fromkeys(prefixes) if health is None or health.is_available(p)]
    if not candidates or not original_url:
        return []

    def probe(prefix):
        result = probe_download(prefix, original_url, expected_size, timeout, http=http)
        if health is not None:
            if result.ok:
                health.mark_success(prefix)
            else:
                health.mark_failure(prefix)
        return result

    with ThreadPoolExecutor(max_workers=min(8, len(candidates))) as executor:
        results = zip(candidates, executor.map(probe, candidates))
        ranked = sorted(results, key=lambda pair: pair[1].latency)
    return [prefix for prefix, result in ranked if result.ok]
