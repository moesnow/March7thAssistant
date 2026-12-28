"""根据配置排列 GitHub 下载候选地址，不探测或下载文件。"""
from __future__ import annotations

import logging
from dataclasses import dataclass

from module.update.mirror import DOWNLOAD_PREFIXES, build_mirror_urls

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DownloadPlan:
    urls: tuple[str, ...]
    slice_enabled: bool
    parallel_connections: int
    slice_min_size_mb: int


def _enabled(config, name: str) -> bool:
    value = getattr(config, name, True)
    if isinstance(value, str):
        return value.strip().lower() not in {"0", "false", "no", "off"}
    return bool(value) if isinstance(value, (bool, int)) else True


def _positive_int(config, name: str, default: int) -> int:
    value = getattr(config, name, default)
    if isinstance(value, bool):
        return default
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return number if number > 0 else default


def build_download_plan(original_url: str, config=None) -> DownloadPlan:
    """update_mirror_urls 是有序镜像前缀；空配置使用内置列表。"""
    direct = _enabled(config, "update_github_direct_enable")
    mirrors = _enabled(config, "update_mirror_enable")
    if not direct and not mirrors:
        logger.warning("GitHub 直连与镜像下载均已关闭，本次仅使用直连")
        direct = True

    direct_urls = (original_url,) if direct and original_url else ()
    mirror_urls = ()
    if mirrors:
        prefixes = getattr(config, "update_mirror_urls", ())
        if isinstance(prefixes, str):
            prefixes = (prefixes,)
        if not isinstance(prefixes, (list, tuple)):
            prefixes = ()
        prefixes = tuple(p.strip() for p in prefixes if isinstance(p, str) and p.strip())
        mirror_urls = build_mirror_urls(original_url, prefixes or DOWNLOAD_PREFIXES)

    priority = getattr(config, "update_download_priority", "github_first")
    mirror_first = isinstance(priority, str) and priority.strip().lower() == "mirror_first"
    return DownloadPlan(
        urls=mirror_urls + direct_urls if mirror_first else direct_urls + mirror_urls,
        slice_enabled=_enabled(config, "update_slice_enable"),
        parallel_connections=_positive_int(config, "update_parallel_connections", 8),
        slice_min_size_mb=_positive_int(config, "update_slice_min_size_mb", 8),
    )
