"""ADB 界面的服务层：后端切换写入的配置、设备发现和环境检查。全部使用模拟数据。"""
from dataclasses import replace
from types import SimpleNamespace

import pytest

from app.tools import adb_service as service
from module.game.adb_transport import AdbError, AdbTouchInjectionStatus

from .adb_fakes import EMULATOR, PHONE, UNAUTHORIZED, FakeAdb, FakeConfig, environment


def run_checks(config):
    results = {}
    service.run_environment_checks(lambda result: results.__setitem__(result.key, result), config)
    return results


@pytest.fixture
def adb(monkeypatch):
    return FakeAdb().install(monkeypatch, service)


# ---------- 设备后端 ----------

@pytest.mark.parametrize("values, backend", [
    ({}, "local"),
    ({"cloud_game_enable": True}, "cloud"),
    ({"control_backend": "adb", "cloud_game_enable": True}, "adb"),
])
def test_current_backend_follows_legacy_switch_until_explicit(values, backend):
    assert service.current_backend(FakeConfig(**values)) == backend


@pytest.mark.parametrize("platform, backend", [("win32", "local"), ("linux", "cloud"), ("darwin", "cloud")])
def test_display_connection_falls_back_on_invalid_backend(monkeypatch, platform, backend):
    monkeypatch.setattr(service, "sys", SimpleNamespace(platform=platform))
    config = FakeConfig(control_backend="bogus")

    connection = service.display_connection(config)

    assert (connection.control_backend, connection.ui_profile) == (backend, "pc_1080")
    assert "control_backend" in connection.error and "bogus" in connection.error
    assert config.control_backend == "bogus"
    assert not config.writes


def test_untouched_config_needs_no_write():
    """没用过 ADB 的配置重新选中当前后端时一个键都不写。"""
    assert service.backend_changes("local", FakeConfig()) == {}
    assert service.backend_changes("cloud", FakeConfig(cloud_game_enable=True)) == {}


def test_local_and_cloud_only_touch_legacy_switch():
    assert service.backend_changes("cloud", FakeConfig()) == {"cloud_game_enable": True}
    assert service.backend_changes("local", FakeConfig(cloud_game_enable=True)) == {"cloud_game_enable": False}


@pytest.mark.parametrize("backend", ["adb", "netease"])
def test_touch_backend_sets_explicit_backend_and_profile(backend):
    config = FakeConfig(cloud_game_enable=True)
    assert service.backend_changes(backend, config) == {"control_backend": backend, "ui_profile": "touch_720"}


@pytest.mark.parametrize("backend, legacy", [("local", True), ("cloud", False)])
@pytest.mark.parametrize("before", ["adb", "netease"])
def test_leaving_touch_backend_restores_legacy_switch_and_pc_profile(backend, legacy, before):
    """旧开关在 YAML 里的值可能与目标相反，离开 ADB 时必须写明。"""
    config = FakeConfig(control_backend=before, ui_profile="touch_720", cloud_game_enable=legacy)
    changes = service.backend_changes(backend, config)
    assert changes == {"control_backend": None, "cloud_game_enable": backend == "cloud", "ui_profile": "pc_1080"}
    config.set_values(changes)
    assert service.current_backend(config) == backend


@pytest.mark.parametrize("backend", [None, "local"])
def test_switching_local_touch_to_cloud_and_back_preserves_local_profile(backend):
    from module.config.platform import get_ui_profile
    from utils.tasks import task_is_supported

    config = FakeConfig(control_backend=backend, ui_profile="touch_720")
    assert get_ui_profile(config).name == "touch_720"
    assert not task_is_supported("currencywars", config)

    changes = service.backend_changes("cloud", config)
    assert "ui_profile" not in changes
    config.set_values(changes)
    assert config.ui_profile == "touch_720"
    assert get_ui_profile(config).name == service.display_connection(config).ui_profile == "pc_1080"
    assert task_is_supported("currencywars", config)

    config.set_values(service.backend_changes("local", config))
    assert config.ui_profile == get_ui_profile(config).name == service.display_connection(config).ui_profile == "touch_720"
    assert not task_is_supported("currencywars", config)


# ---------- 设备发现 ----------

@pytest.mark.parametrize("text, address", [
    ("127.0.0.1:16384", "127.0.0.1:16384"),
    (" 127.0.0.1：16384 ", "127.0.0.1:16384"),
    ("192.168.1.8", "192.168.1.8:5555"),
    ("[::1]:5555", "[::1]:5555"),
    ("", None),
    ("127.0.0.1:abc", None),
    ("127.0.0.1:70000", None),
    ("emu lator", None),
])
def test_normalize_address(text, address):
    assert service.normalize_address(text) == address


def test_list_devices_keeps_unauthorized_and_fills_details(adb):
    adb.devices = [PHONE, EMULATOR, UNAUTHORIZED]
    devices = service.list_devices(FakeConfig(adb_serial="does-not-matter", adb_device_type="emulator"))
    assert [(device.serial, device.android_version, device.device_type, device.ready) for device in devices] == [
        (PHONE.serial, "10", "physical", True),
        (EMULATOR.serial, "12", "emulator", True),
        (UNAUTHORIZED.serial, None, None, False),
    ]
    assert devices[2].state == "unauthorized"


def test_list_devices_reports_per_device_error(adb):
    adb.errors[PHONE.serial] = AdbError("android_version", "ADB 后端需要 Android 10 或更高版本")
    device = service.list_devices(FakeConfig())[0]
    assert (device.error_code, device.ready) == ("android_version", False)


def test_connect_device_uses_network_address(adb):
    adb.devices = []
    device = service.connect_device(EMULATOR.serial, FakeConfig())
    assert adb.connected == [EMULATOR.serial]
    assert (device.serial, device.device_type, device.android_version) == (EMULATOR.serial, "emulator", "12")


# ---------- 环境检查 ----------

def test_checks_pass_on_phone_and_release_session(adb):
    results = run_checks(FakeConfig(adb_serial=PHONE.serial))
    assert list(results) == ["adb", "server", "device", "android", "inject", "game", "service", "display"]
    assert {result.status for result in results.values()} == {service.PASS}
    assert "44" in results["display"].detail
    controller, = adb.controllers
    assert controller.closed
    # 环境检查不要求先切换后端：传给控制器的配置固定为触屏形态。
    assert (controller.config.ui_profile, controller.config.adb_serial) == ("touch_720", PHONE.serial)


def test_missing_adb_skips_everything_else(adb):
    adb.errors["resolve"] = AdbError("adb_not_found", "未找到 adb")
    results = run_checks(FakeConfig())
    assert results["adb"].status == service.FAIL and results["adb"].guide
    assert {results[key].status for key in results if key != "adb"} == {service.SKIP}
    assert not adb.controllers


def test_server_restart_is_reported_then_checks_continue(adb):
    adb.errors["list"] = [AdbError("adb_server_restarted", "ADB 服务端被其他版本重启")]
    results = run_checks(FakeConfig())
    assert results["server"].status == service.WARN and results["server"].guide
    assert results["display"].status == service.PASS


def test_unauthorized_device_gets_authorization_guide(adb):
    adb.devices = [UNAUTHORIZED]
    results = run_checks(FakeConfig())
    assert results["device"].status == service.FAIL
    assert results["device"].guide == service.error_guide("device_not_ready", "unauthorized")
    assert results["service"].status == service.SKIP


def test_multiple_devices_ask_user_to_choose(adb):
    adb.devices = [PHONE, EMULATOR]
    results = run_checks(FakeConfig())
    assert results["device"].guide == service.error_guide("multiple_devices")


def test_old_android_fails_version_but_device_is_connected(adb):
    adb.errors[PHONE.serial] = AdbError("android_version", "ADB 后端需要 Android 10 或更高版本")
    results = run_checks(FakeConfig())
    assert (results["device"].status, results["android"].status) == (service.PASS, service.FAIL)
    assert results["inject"].status == service.SKIP


def test_miui_without_security_setting_fails_injection(adb):
    adb.injection = AdbTouchInjectionStatus(False, False)
    result = run_checks(FakeConfig())["inject"]
    assert result.status == service.FAIL and "USB 调试（安全设置）" in result.guide


def test_security_setting_enabled_but_injection_denied(adb):
    adb.injection = AdbTouchInjectionStatus(False, True)
    result = run_checks(FakeConfig())["inject"]
    assert result.status == service.FAIL and "系统没有允许" in result.detail


def test_unknown_injection_state_is_a_warning(adb):
    adb.injection = AdbTouchInjectionStatus(None)
    assert run_checks(FakeConfig())["inject"].status == service.WARN


def test_missing_game_fails_but_service_is_still_checked(adb):
    adb.environments[PHONE.serial] = environment(installed=False)
    results = run_checks(FakeConfig())
    assert results["game"].status == service.FAIL
    assert results["service"].status == service.PASS


def test_busy_service_is_reported_and_session_released(adb):
    adb.errors["connect"] = AdbError("service_busy", "设备端服务已被占用或仍在清理，请稍后重试")
    results = run_checks(FakeConfig())
    assert results["service"].status == service.FAIL
    assert results["service"].guide == service.error_guide("service_busy")
    assert results["display"].status == service.SKIP
    assert adb.controllers[0].closed


def test_display_failure_keeps_error_text(adb):
    adb.errors["display"] = AdbError("emulator_input_unsupported", "display 0 的触摸目标校验需要 Android 14")
    results = run_checks(FakeConfig())
    assert results["display"].status == service.FAIL
    assert results["display"].guide == service.error_guide("emulator_input_unsupported")
    assert adb.controllers[0].closed


def test_emulator_reports_resolution_only_for_emulators(adb):
    adb.devices = [EMULATOR]
    assert run_checks(FakeConfig())["resolution"].status == service.PASS
    adb.devices = [PHONE]
    assert "resolution" not in run_checks(FakeConfig())


def test_game_check_names_the_selected_client_and_suggests_the_installed_one(adb):
    adb.environments[PHONE.serial] = replace(environment(installed=False), other_clients=("cloud",))
    game = run_checks(FakeConfig())["game"]
    assert game.status == service.FAIL
    assert "官服" in game.detail
    assert "云·星穹铁道" in game.guide and "游戏客户端" in game.guide


def test_cloud_client_needs_the_newer_device_service(adb):
    results = run_checks(FakeConfig(adb_game_client="cloud"))
    assert results["game"].status == service.PASS and "云·星穹铁道" in results["game"].detail
    assert results["service"].status == service.PASS
    adb.features = ()
    results = run_checks(FakeConfig(adb_game_client="cloud"))
    assert results["service"].status == service.FAIL
    assert results["display"].status == service.SKIP


@pytest.mark.parametrize("client", ["bili", "not-a-client"])
def test_unusable_client_only_fails_the_game_check(adb, client):
    results = run_checks(FakeConfig(adb_game_client=client))
    assert results["game"].status == service.FAIL
    assert results["device"].status == results["service"].status == service.PASS


def test_global_client_passes_game_check_when_installed(adb):
    results = run_checks(FakeConfig(adb_game_client="global"))
    assert results["game"].status == service.PASS
    assert "国际服" in results["game"].detail


def test_emulator_resolution_mismatch_depends_on_display_path(adb):
    adb.devices = [EMULATOR]
    adb.environments[EMULATOR.serial] = environment(EMULATOR, sdk=32, version="12", device_type="emulator",
                                                    size=(1600, 900))
    # Android 14 以下的模拟器走虚拟屏，分辨率不影响运行。
    assert run_checks(FakeConfig())["resolution"].status == service.WARN
    assert run_checks(FakeConfig(adb_device_type="emulator"))["resolution"].status == service.FAIL
    adb.environments[EMULATOR.serial] = environment(EMULATOR, sdk=34, version="14", device_type="emulator",
                                                    size=(1600, 900))
    assert run_checks(FakeConfig())["resolution"].status == service.FAIL


@pytest.mark.parametrize("code", [
    "adb_not_found", "adb_server_restarted", "device_not_found", "multiple_devices", "device_not_ready",
    "android_version", "emulator_resolution", "game_not_installed", "jar_not_found", "service_busy",
    "service_version", "protocol_mismatch", "emulator_input_unsupported", "desktop_task_unsupported",
    "inject_denied", "manual_action_required", "disconnected", "game_client", "cloud_time_exhausted",
    "cloud_paid_time_disabled", "cloud_time_unreadable", "cloud_queue_timeout", "cloud_queue_time_config",
    "cloud_app_start_timeout", "cloud_app_input_unconfirmed", "cloud_mobile_data_disabled", "cloud_floating_ball",
])
def test_every_documented_error_code_has_its_own_guide(code):
    assert service.error_guide(code) != service.error_guide("not-a-known-code")


# ---------- 工具下载 ----------

@pytest.mark.parametrize("platform, expected", [("win32", True), ("darwin", True), ("linux", False)])
def test_adb_download_support_and_not_found_guide(monkeypatch, platform, expected):
    monkeypatch.setattr(service.sys, "platform", platform)
    assert service.supports_adb_download() is expected
    guide = service.error_guide("adb_not_found")
    assert ("下载 adb" in guide) is expected


def _build_platform_tools_zip(files):
    from hashlib import sha256
    from io import BytesIO
    from zipfile import ZipFile

    buffer = BytesIO()
    with ZipFile(buffer, "w") as archive:
        for name, content in files.items():
            archive.writestr(f"platform-tools/{name}", content)
    payload = buffer.getvalue()
    return payload, len(payload), sha256(payload).hexdigest()


class _FakeResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def raise_for_status(self):
        if self.status_code >= 400:
            raise service.requests.HTTPError(f"HTTP {self.status_code}")

    def iter_content(self, chunk_size=256 * 1024):
        for offset in range(0, len(self._payload), chunk_size):
            yield self._payload[offset:offset + chunk_size]


def test_download_adb_on_darwin_sets_executable_and_installs_atomically(monkeypatch, tmp_path):
    import os
    from module.game import adb_transport as transport

    payload, size, digest = _build_platform_tools_zip({
        "adb": b"#!/bin/sh\necho version\n",
        "NOTICE.txt": b"notice",
        "source.properties": b"Pkg.Revision=37.0.1\n",
    })
    spec = service._PlatformToolsPackage(
        url="https://example.test/platform-tools-darwin.zip",
        size=size,
        sha256=digest,
        executable="adb",
        files=("adb", "NOTICE.txt", "source.properties"),
    )
    root = tmp_path / "PlatformTools"
    checked = []

    class FakeAdbRunner:
        def __init__(self, path):
            self.path = path

        def run(self, *args):
            checked.append((self.path, args, os.access(self.path, os.X_OK)))
            return "Android Debug Bridge version 1.0.41"

    monkeypatch.setattr(service.sys, "platform", "darwin")
    monkeypatch.setattr(transport.sys, "platform", "darwin")
    monkeypatch.setattr(service, "_PLATFORM_TOOLS_PACKAGES", {"darwin": spec})
    monkeypatch.setattr(service, "managed_adb_directory", lambda: root)
    monkeypatch.setattr(transport, "managed_adb_directory", lambda: root)
    monkeypatch.setattr(service, "resolve_adb_path", lambda _p=None: (_ for _ in ()).throw(AdbError("adb_not_found", "未找到 adb")))
    monkeypatch.setattr(service, "Adb", FakeAdbRunner)
    monkeypatch.setattr(service, "get_update_download_requests_proxies", lambda: None)
    monkeypatch.setattr(service.requests, "get", lambda url, **_kw: _FakeResponse(payload))

    installed = service.download_adb(None, cancelled=lambda: False)

    assert installed is not None
    assert installed.parent.parent == root.resolve()
    assert installed.name == "adb"
    assert installed.is_file()
    assert transport.find_managed_adb() == installed
    if os.name != "nt":
        assert os.access(installed, os.X_OK)
        assert checked and checked[0][2] is True
    assert checked[0][1] == ("version",)
    assert list(root.glob(".download-*")) == []


def test_download_adb_rejects_checksum_mismatch_without_leaving_files(monkeypatch, tmp_path):
    payload, size, _digest = _build_platform_tools_zip({"adb": b"bad"})
    spec = service._PlatformToolsPackage(
        url="https://example.test/platform-tools-darwin.zip",
        size=size,
        sha256="0" * 64,
        executable="adb",
        files=("adb",),
    )
    root = tmp_path / "PlatformTools"

    monkeypatch.setattr(service.sys, "platform", "darwin")
    monkeypatch.setattr(service, "_PLATFORM_TOOLS_PACKAGES", {"darwin": spec})
    monkeypatch.setattr(service, "managed_adb_directory", lambda: root)
    monkeypatch.setattr(service, "resolve_adb_path", lambda _p=None: (_ for _ in ()).throw(AdbError("adb_not_found", "未找到 adb")))
    monkeypatch.setattr(service, "get_update_download_requests_proxies", lambda: None)
    monkeypatch.setattr(service.requests, "get", lambda url, **_kw: _FakeResponse(payload))

    with pytest.raises(AdbError) as error:
        service.download_adb(None, cancelled=lambda: False)

    assert error.value.code == "adb_download_failed"
    assert list(root.iterdir()) == []


def test_download_adb_unsupported_platform_raises_not_found(monkeypatch):
    monkeypatch.setattr(service.sys, "platform", "linux")
    monkeypatch.setattr(service, "resolve_adb_path", lambda _p=None: (_ for _ in ()).throw(AdbError("adb_not_found", "未找到 adb")))

    with pytest.raises(AdbError) as error:
        service.download_adb(None, cancelled=lambda: False)

    assert error.value.code == "adb_not_found"
