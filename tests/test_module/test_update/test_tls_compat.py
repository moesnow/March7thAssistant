import logging
import ssl
import sys
from types import ModuleType, SimpleNamespace

import pytest

from module import tls_compat


def _patch_windows(monkeypatch, value=True):
    monkeypatch.setattr(tls_compat, "_is_windows", lambda: value)


def test_detect_returns_false_on_non_windows(monkeypatch):
    _patch_windows(monkeypatch, False)
    monkeypatch.setattr(
        tls_compat,
        "_hosts_points_github_to_loopback",
        lambda: pytest.fail("非 Windows 不应读取 hosts"),
    )
    assert tls_compat.detect_watt_acceleration() is False


def test_detect_true_when_all_signals_present(monkeypatch):
    _patch_windows(monkeypatch)
    monkeypatch.setattr(tls_compat, "_hosts_points_github_to_loopback", lambda: True)
    monkeypatch.setattr(tls_compat, "_watt_proxy_listening", lambda: True)
    monkeypatch.setattr(tls_compat, "_watt_certificate_present", lambda: True)
    assert tls_compat.detect_watt_acceleration() is True


@pytest.mark.parametrize(
    "hosts,proxy,certificate",
    [
        (False, True, True),
        (True, False, True),
        (True, True, False),
    ],
)
def test_detect_requires_each_signal(monkeypatch, hosts, proxy, certificate):
    _patch_windows(monkeypatch)
    monkeypatch.setattr(tls_compat, "_hosts_points_github_to_loopback", lambda: hosts)
    monkeypatch.setattr(tls_compat, "_watt_proxy_listening", lambda: proxy)
    monkeypatch.setattr(tls_compat, "_watt_certificate_present", lambda: certificate)
    assert tls_compat.detect_watt_acceleration() is False


def test_detect_short_circuits_before_proxy_when_hosts_missing(monkeypatch):
    _patch_windows(monkeypatch)
    monkeypatch.setattr(tls_compat, "_hosts_points_github_to_loopback", lambda: False)
    monkeypatch.setattr(
        tls_compat,
        "_watt_proxy_listening",
        lambda: pytest.fail("hosts 未命中时不应检查监听"),
    )
    assert tls_compat.detect_watt_acceleration() is False


def test_detect_returns_false_when_check_raises(monkeypatch):
    _patch_windows(monkeypatch)

    def boom():
        raise OSError("hosts 不可读")

    monkeypatch.setattr(tls_compat, "_hosts_points_github_to_loopback", boom)
    assert tls_compat.detect_watt_acceleration() is False


def test_hosts_requires_uncommented_loopback_github_entry(tmp_path, monkeypatch):
    hosts = tmp_path / "hosts"
    hosts.write_text(
        "\n".join(
            [
                "# 127.0.0.1 github.com",
                "127.0.0.1 api.github.com",
                "127.0.0.1 github.com.example",
                "127.0.0.2 github.com",
                "127.0.0.1 github.com  # 瓦特加速",
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(tls_compat, "_hosts_file_path", lambda: hosts)
    assert tls_compat._hosts_points_github_to_loopback() is True


@pytest.mark.parametrize(
    "line",
    [
        "# 127.0.0.1 github.com",
        "127.0.0.1 api.github.com",
        "127.0.0.1 github.com.example",
        "127.0.0.2 github.com",
        "127.0.0.1 github.com.cn",
    ],
)
def test_hosts_rejects_non_exact_or_commented_entries(tmp_path, monkeypatch, line):
    hosts = tmp_path / "hosts"
    hosts.write_text(line + "\n", encoding="utf-8")
    monkeypatch.setattr(tls_compat, "_hosts_file_path", lambda: hosts)
    assert tls_compat._hosts_points_github_to_loopback() is False


def _fake_psutil(connections, processes):
    class FakePsutil:
        CONN_LISTEN = "LISTEN"

        @staticmethod
        def net_connections(kind="inet"):
            return connections

        @staticmethod
        def Process(pid):
            return SimpleNamespace(name=lambda: processes[pid])

    return FakePsutil


def _conn(ip, port, pid):
    return SimpleNamespace(status="LISTEN", laddr=(ip, port), pid=pid)


def test_proxy_listener_requires_steam_accelerator_process(monkeypatch):
    fake = _fake_psutil(
        [_conn("127.0.0.1", 443, 100)],
        {100: "Steam++.Accelerator.exe"},
    )
    monkeypatch.setitem(sys.modules, "psutil", fake)
    assert tls_compat._watt_proxy_listening() is True


@pytest.mark.parametrize(
    "ip,pid,process_name",
    [
        ("192.168.1.2", 100, "Steam++.Accelerator.exe"),
        ("127.0.0.1", 100, "other.exe"),
        ("127.0.0.1", None, "Steam++.Accelerator.exe"),
    ],
)
def test_proxy_listener_rejects_unrelated_connections(
    monkeypatch, ip, pid, process_name
):
    fake = _fake_psutil([_conn(ip, 443, pid)], {100: process_name})
    monkeypatch.setitem(sys.modules, "psutil", fake)
    assert tls_compat._watt_proxy_listening() is False


def test_proxy_listener_accepts_any_interface(monkeypatch):
    fake = _fake_psutil(
        [_conn("0.0.0.0", 443, 100)],
        {100: "Steam++.Accelerator.exe"},
    )
    monkeypatch.setitem(sys.modules, "psutil", fake)
    assert tls_compat._watt_proxy_listening() is True


def test_certificate_file_signal(tmp_path, monkeypatch):
    cert_dir = tmp_path / "Steam++"
    cert_dir.mkdir()
    (cert_dir / "SteamTools.Certificate.cer").write_bytes(b"cert")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(ssl, "enum_certificates", lambda store: [], raising=False)
    assert tls_compat._watt_certificate_present() is True


def test_root_store_certificate_signal(monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", "")
    certs = [
        (
            b"prefix" + "SteamTools Certificate".encode("utf-8") + b"suffix",
            "x509_asn",
            True,
        )
    ]
    monkeypatch.setattr(ssl, "enum_certificates", lambda store: certs, raising=False)
    assert tls_compat._watt_certificate_present() is True


def test_root_store_certificate_signal_utf16(monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", "")
    certs = [
        (
            b"prefix" + "SteamTools Certificate".encode("utf-16-be") + b"suffix",
            "x509_asn",
            True,
        )
    ]
    monkeypatch.setattr(ssl, "enum_certificates", lambda store: certs, raising=False)
    assert tls_compat._watt_certificate_present() is True


def test_certificate_signal_absent(monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", "")
    monkeypatch.setattr(
        ssl,
        "enum_certificates",
        lambda store: [(b"other", "x509_asn", True)],
        raising=False,
    )
    assert tls_compat._watt_certificate_present() is False


def test_enable_injects_when_detected(monkeypatch):
    calls = []
    fake = SimpleNamespace(inject_into_ssl=lambda: calls.append("inject"))
    monkeypatch.setattr(tls_compat, "detect_watt_acceleration", lambda: True)
    monkeypatch.setitem(sys.modules, "truststore", fake)
    assert tls_compat.enable_system_trust_if_needed() is True
    assert calls == ["inject"]


def test_enable_skips_when_not_detected(monkeypatch):
    calls = []
    fake = SimpleNamespace(inject_into_ssl=lambda: calls.append("inject"))
    monkeypatch.setattr(tls_compat, "detect_watt_acceleration", lambda: False)
    monkeypatch.setitem(sys.modules, "truststore", fake)
    assert tls_compat.enable_system_trust_if_needed() is False
    assert calls == []


def test_enable_degrades_when_truststore_missing(monkeypatch, caplog):
    monkeypatch.setattr(tls_compat, "detect_watt_acceleration", lambda: True)
    monkeypatch.setitem(sys.modules, "truststore", None)
    caplog.set_level(logging.WARNING, logger="module.tls_compat")
    assert tls_compat.enable_system_trust_if_needed() is False
    assert any("truststore" in record.getMessage() for record in caplog.records)


def test_enable_degrades_when_inject_fails(monkeypatch, caplog):
    def fail():
        raise RuntimeError("inject failed")

    fake = SimpleNamespace(inject_into_ssl=fail)
    monkeypatch.setattr(tls_compat, "detect_watt_acceleration", lambda: True)
    monkeypatch.setitem(sys.modules, "truststore", fake)
    caplog.set_level(logging.WARNING, logger="module.tls_compat")
    assert tls_compat.enable_system_trust_if_needed() is False
    assert any("系统根证书" in record.getMessage() for record in caplog.records)


def test_enable_degrades_when_detection_raises(monkeypatch):
    def boom():
        raise RuntimeError("detect failed")

    monkeypatch.setattr(tls_compat, "detect_watt_acceleration", boom)
    assert tls_compat.enable_system_trust_if_needed() is False


class _FakeTruststoreContext:
    pass


def _fail_injection_with_truststore(monkeypatch, inject):
    fake = SimpleNamespace(inject_into_ssl=inject)
    monkeypatch.setattr(tls_compat, "detect_watt_acceleration", lambda: True)
    monkeypatch.setitem(sys.modules, "truststore", fake)


def test_enable_restores_ssl_when_injection_fails_before_urllib3_import(monkeypatch, caplog):
    monkeypatch.delitem(sys.modules, "urllib3.util.ssl_", raising=False)
    original = ssl.SSLContext

    def inject():
        monkeypatch.setattr(ssl, "SSLContext", _FakeTruststoreContext)
        raise RuntimeError("urllib3 import failed")

    _fail_injection_with_truststore(monkeypatch, inject)
    caplog.set_level(logging.WARNING, logger="module.tls_compat")
    assert tls_compat.enable_system_trust_if_needed() is False
    assert ssl.SSLContext is original
    assert "urllib3.util.ssl_" not in sys.modules
    assert any("系统根证书" in record.getMessage() for record in caplog.records)


def test_enable_restores_newly_loaded_urllib3_context_when_injection_fails(monkeypatch):
    monkeypatch.delitem(sys.modules, "urllib3.util.ssl_", raising=False)
    original = ssl.SSLContext
    loaded = {}

    def inject():
        monkeypatch.setattr(ssl, "SSLContext", _FakeTruststoreContext)
        module = ModuleType("urllib3.util.ssl_")
        module.SSLContext = _FakeTruststoreContext
        monkeypatch.setitem(sys.modules, "urllib3.util.ssl_", module)
        loaded["module"] = module
        raise RuntimeError("requests import failed")

    _fail_injection_with_truststore(monkeypatch, inject)
    assert tls_compat.enable_system_trust_if_needed() is False
    assert ssl.SSLContext is original
    assert loaded["module"].SSLContext is original


def test_enable_restores_preloaded_urllib3_context_when_injection_fails(monkeypatch):
    preloaded_context = type("PreloadedSSLContext", (), {})
    module = ModuleType("urllib3.util.ssl_")
    module.SSLContext = preloaded_context
    monkeypatch.setitem(sys.modules, "urllib3.util.ssl_", module)
    original = ssl.SSLContext

    def inject():
        monkeypatch.setattr(ssl, "SSLContext", _FakeTruststoreContext)
        monkeypatch.setattr(module, "SSLContext", _FakeTruststoreContext)
        raise RuntimeError("requests import failed")

    _fail_injection_with_truststore(monkeypatch, inject)
    assert tls_compat.enable_system_trust_if_needed() is False
    assert ssl.SSLContext is original
    assert module.SSLContext is preloaded_context
