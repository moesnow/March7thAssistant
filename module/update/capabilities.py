"""平台应用内自动更新能力判断。

仅依赖标准库与 `utils.paths`，供 `module.content_visibility`、`module.update.version_check`
等模块共用，避免在无配置上下文（如搜索索引、示例配置预览）中触发 `module.config` 或日志初始化。
"""
from __future__ import annotations

import platform
import sys

from utils import paths


def is_compatible_macos_dmg_host(
    *,
    platform_name: str | None = None,
    machine: str | None = None,
    mac_ver: str | None = None,
) -> bool:
    """判断当前宿主机是否满足 macOS arm64 DMG 安装包运行条件（Apple Silicon 且 macOS 15+）。"""
    plat = sys.platform if platform_name is None else platform_name
    if plat != "darwin":
        return False
    arch = (platform.machine() if machine is None else machine).strip().lower()
    if arch not in ("arm64", "aarch64"):
        return False
    ver_str = (platform.mac_ver()[0] if mac_ver is None else mac_ver).strip()
    if ver_str:
        try:
            major = int(ver_str.split(".", 1)[0])
        except ValueError:
            return False
        if major < 15:
            return False
    return True


def is_macos_bundle_update_supported(
    *,
    platform_name: str | None = None,
    machine: str | None = None,
    mac_ver: str | None = None,
    is_bundle: bool | None = None,
) -> bool:
    """判断当前是否运行在支持应用内自动更新的 macOS .app 打包环境（Apple Silicon 且 macOS 15+）。"""
    plat = sys.platform if platform_name is None else platform_name
    if plat != "darwin":
        return False
    bundle_mode = paths.is_macos_app_bundle() if is_bundle is None else bool(is_bundle)
    if not bundle_mode:
        return False
    return is_compatible_macos_dmg_host(
        platform_name=plat,
        machine=machine,
        mac_ver=mac_ver,
    )


def supports_in_app_update(platform_name: str | None = None) -> bool:
    """Windows 与 Apple Silicon macOS 15+ 打包版（.app）支持应用内自动下载并更新。"""
    plat = sys.platform if platform_name is None else platform_name
    if plat == "win32":
        return True
    if plat == "darwin":
        return is_macos_bundle_update_supported(platform_name=plat)
    return False
