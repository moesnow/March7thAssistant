"""在瓦特加速（Watt Toolkit / Steam++）启用时使用 Windows 系统根证书。

Watt Toolkit 会在本机 443 端口启动 HTTPS 反向代理，并使用自签根证书
``SteamTools Certificate`` 拦截 GitHub 等域名。requests 默认使用 certifi，
不读取 Windows 根证书库，因此会报证书校验失败。

本模块只在 Windows 且确认瓦特加速生效时，把 truststore 注入标准库 ssl；
未检测到瓦特、truststore 缺失或注入失败时都安全降级，不改变默认证书校验。
"""
from __future__ import annotations

import logging
import os
from pathlib import Path
import ssl
import sys

logger = logging.getLogger(__name__)

_WATT_PROCESS_NAME = "steam++.accelerator.exe"
_WATT_CERTIFICATE_NAME = "SteamTools Certificate"
_WATT_CERTIFICATE_FILE = ("Steam++", "SteamTools.Certificate.cer")
_WATT_PROXY_IPV4 = ("127.0.0.1", "0.0.0.0")
_WATT_PROXY_PORT = 443


def _is_windows() -> bool:
    return sys.platform == "win32"


def _hosts_file_path() -> Path:
    system_root = os.environ.get("SystemRoot") or os.environ.get("WINDIR") or r"C:\Windows"
    return Path(system_root) / "System32" / "drivers" / "etc" / "hosts"


def _hosts_points_github_to_loopback() -> bool:
    """hosts 中存在未注释的 ``127.0.0.1 github.com`` 精确条目。"""
    text = _hosts_file_path().read_text(encoding="utf-8-sig", errors="replace")
    for raw_line in text.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) < 2 or parts[0] != "127.0.0.1":
            continue
        if any(host.rstrip(".").lower() == "github.com" for host in parts[1:]):
            return True
    return False


def _watt_proxy_listening() -> bool:
    """本机 443 监听且监听进程是 Steam++.Accelerator.exe。"""
    import psutil

    for conn in psutil.net_connections(kind="inet"):
        if conn.status != psutil.CONN_LISTEN:
            continue
        if not conn.laddr:
            continue
        ip, port = conn.laddr[0], conn.laddr[1]
        if port != _WATT_PROXY_PORT or ip not in _WATT_PROXY_IPV4:
            continue
        pid = conn.pid
        if not pid:
            continue
        try:
            if psutil.Process(pid).name().lower() == _WATT_PROCESS_NAME:
                return True
        except Exception:
            continue
    return False


def _certificate_has_name(cert_bytes: bytes) -> bool:
    for encoding in ("utf-8", "utf-16-be"):
        if _WATT_CERTIFICATE_NAME.encode(encoding) in cert_bytes:
            return True
    return False


def _watt_certificate_present() -> bool:
    """瓦特证书文件存在，或 Windows ROOT 证书库中存在 SteamTools Certificate。"""
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        certificate_file = Path(local_app_data).joinpath(*_WATT_CERTIFICATE_FILE)
        try:
            if certificate_file.is_file():
                return True
        except OSError:
            pass

    try:
        certificates = ssl.enum_certificates("ROOT")
    except (AttributeError, OSError, ValueError):
        return False
    for cert_bytes, _encoding, _trust in certificates:
        if _certificate_has_name(cert_bytes):
            return True
    return False


def detect_watt_acceleration() -> bool:
    """检测瓦特加速是否生效；任何异常都按未检测到处理。"""
    try:
        if not _is_windows():
            return False
        if not _hosts_points_github_to_loopback():
            return False
        if not _watt_proxy_listening():
            return False
        return _watt_certificate_present()
    except Exception:
        logger.debug("检测瓦特加速失败，按未启用处理", exc_info=True)
        return False


def enable_system_trust_if_needed() -> bool:
    """仅在瓦特加速生效时把系统根证书信任注入标准库 ssl。"""
    try:
        if not detect_watt_acceleration():
            return False
    except Exception:
        logger.debug("检测瓦特加速失败，跳过系统根证书注入", exc_info=True)
        return False

    try:
        import truststore
    except ImportError:
        logger.warning("检测到瓦特加速，但未安装 truststore，无法使用系统根证书")
        return False
    except Exception:
        logger.warning("加载 truststore 失败，无法使用系统根证书", exc_info=True)
        return False

    original_ssl_context = ssl.SSLContext
    original_urllib3_context = getattr(
        sys.modules.get("urllib3.util.ssl_"), "SSLContext", original_ssl_context
    )
    try:
        truststore.inject_into_ssl()
    except Exception:
        # 失败前 truststore 可能已写过全局 ssl 引用，直接用 sys.modules 恢复，不重新导入。
        ssl.SSLContext = original_ssl_context
        loaded_urllib3_ssl = sys.modules.get("urllib3.util.ssl_")
        if loaded_urllib3_ssl is not None:
            loaded_urllib3_ssl.SSLContext = original_urllib3_context
        logger.warning("注入系统根证书失败，继续使用默认证书校验", exc_info=True)
        return False

    logger.debug("已为瓦特加速启用系统根证书信任")
    return True
