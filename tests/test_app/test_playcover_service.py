"""PlayCover 环境检查、运行方式卡片、切换写入的配置和显示规则。环境用假对象，连接用本机假 MaaTools。"""
from types import SimpleNamespace

import pytest

from app.content import backend
from app.tools import adb_service, playcover_service as service
from app.tools.adb_service import FAIL, PASS, SKIP, WARN
from module.game.playcover_transport import PlayCoverSettings
from tests.test_module.maatools_fakes import BUNDLE, maatools  # noqa: F401

from .adb_fakes import FakeConfig

GLOBAL = "com.HoYoverse.hkrpgoversea"


@pytest.fixture
def mac(monkeypatch):
    """一台 Apple Silicon Mac：装了 PlayCover 和国服，开启 MaaTools，游戏没有运行。"""
    state = SimpleNamespace(apple=True, playcover=True, installed=(BUNDLE,), running={},
                            settings={BUNDLE: PlayCoverSettings(True, 1717)}, onscreen=True)
    monkeypatch.setattr(service, "supported_platform", lambda: state.apple)
    monkeypatch.setattr(service, "playcover_installed", lambda: state.playcover)
    monkeypatch.setattr(service, "installed_game_bundles", lambda: state.installed)
    monkeypatch.setattr(service, "find_game_pid", lambda bundle: state.running.get(bundle))
    monkeypatch.setattr(service, "read_game_settings", lambda bundle: state.settings.get(bundle))
    monkeypatch.setattr(service, "game_window_onscreen", lambda _pid: state.onscreen)
    from module.game import playcover
    monkeypatch.setattr(playcover, "installed_game_bundles", lambda: state.installed)
    monkeypatch.setattr(playcover, "find_game_pid", lambda bundle: state.running.get(bundle))
    monkeypatch.setattr(playcover, "read_game_settings", lambda bundle: state.settings.get(bundle))
    return state


def run():
    results = []
    service.run_environment_checks(results.append)
    assert [r.key for r in results] == list(service.CHECK_KEYS)
    return {r.key: r for r in results}


def statuses(results):
    return {key: r.status for key, r in results.items()}


# ---------- 环境检查 ----------

def test_intel_mac_fails_on_chip_and_skips_the_rest(mac):
    mac.apple = False
    results = run()
    assert statuses(results) == {"chip": FAIL, "playcover": SKIP, "game": SKIP, "maatools": SKIP, "connection": SKIP}
    assert "Apple Silicon" in results["chip"].guide


def test_missing_playcover_and_missing_game(mac):
    mac.playcover = False
    assert statuses(run())["playcover"] == FAIL
    mac.playcover, mac.installed = True, ()
    results = run()
    assert results["game"].status == FAIL and "没有安装星穹铁道" in results["game"].detail
    assert results["maatools"].status == results["connection"].status == SKIP


def test_game_not_running_passes_without_connecting(mac):
    results = run()
    assert statuses(results) == {"chip": PASS, "playcover": PASS, "game": PASS, "maatools": PASS, "connection": SKIP}
    assert "国服" in results["game"].detail and "1717" in results["maatools"].detail
    assert "自动在后台启动" in results["connection"].detail


def test_maatools_disabled_or_unreadable(mac):
    mac.settings = {BUNDLE: PlayCoverSettings(False, 1717)}
    results = run()
    assert results["maatools"].status == FAIL and "MaaTools" in results["maatools"].guide
    assert results["connection"].status == SKIP
    mac.settings = {}
    assert statuses(run())["maatools"] == WARN


def test_both_clients_installed_warns_and_checks_each(mac):
    mac.installed = (BUNDLE, GLOBAL)
    mac.settings = {BUNDLE: PlayCoverSettings(True, 1717), GLOBAL: PlayCoverSettings(False, 1717)}
    results = run()
    assert results["game"].status == WARN and "打开要运行的那一个" in results["game"].guide
    assert results["maatools"].status == FAIL
    assert "国服" in results["maatools"].detail and "国际服" in results["maatools"].detail
    assert results["connection"].status == SKIP


def test_running_game_is_checked_over_maatools(mac, maatools):  # noqa: F811
    server = maatools()
    mac.running = {BUNDLE: 4321}
    mac.settings = {BUNDLE: PlayCoverSettings(True, server.port)}
    results = run()
    assert statuses(results)["connection"] == PASS
    assert "1280×720" in results["connection"].detail and "v4" in results["connection"].detail
    assert "正在运行" in results["game"].detail
    assert server.touches == []

    mac.onscreen = False
    results = run()
    assert results["connection"].status == WARN and "最小化" in results["connection"].guide


@pytest.mark.parametrize(("options", "expected"), [
    ({"size": (1920, 1080)}, WARN),          # 16:9 但不是 1280×720：可以运行，建议改分辨率
    ({"size": (1280, 800)}, FAIL),           # 不是 16:9
    ({"bundle": "com.example.other"}, FAIL),  # 端口被其他 PlayCover 应用占用
])
def test_running_game_with_wrong_setup(mac, maatools, options, expected):  # noqa: F811
    server = maatools(**options)
    mac.running = {BUNDLE: 4321}
    mac.settings = {BUNDLE: PlayCoverSettings(True, server.port)}
    assert run()["connection"].status == expected


def test_running_game_without_maatools_port(mac, maatools):  # noqa: F811
    server = maatools()
    port = server.port
    server.close()
    mac.running = {BUNDLE: 4321}
    mac.settings = {BUNDLE: PlayCoverSettings(True, port)}
    result = run()["connection"]
    assert result.status == FAIL and "重新打开" in result.guide


def test_client_text_for_wizard_summary(mac):
    assert service.client_text() == "国服"
    mac.installed = (BUNDLE, GLOBAL)
    assert service.client_text() == "国服、国际服"
    mac.installed = ()
    assert "没有安装" in service.client_text()
    mac.apple = False
    assert "Apple Silicon" in service.client_text()


# ---------- 运行方式卡片 ----------

def values(platform):
    return [option.value for option in backend.options(platform)]


def test_windows_and_linux_offer_netease_alongside_existing_backends():
    assert values("win32") == values("linux") == ["local", "cloud", "adb", "netease"]
    assert [o.available for o in backend.options("win32")] == [True, True, True, True]
    assert [o.available for o in backend.options("linux")] == [False, True, True, True]
    for platform in ("win32", "linux"):
        assert [o.value for o in backend.options(platform) if o.experimental] == ["netease"]


@pytest.mark.parametrize("apple", [True, False])
def test_mac_replaces_local_client_with_playcover(monkeypatch, apple):
    monkeypatch.setattr(backend, "supported_platform", lambda: apple)
    playcover, cloud, adb, netease = backend.options("darwin")
    assert netease.value == "netease" and netease.available and netease.experimental
    assert (playcover.value, cloud.value, adb.value) == ("playcover", "cloud", "adb")
    assert playcover.experimental and playcover.available is apple
    assert "Apple Silicon" in playcover.unavailable_reason
    assert backend.names()["local"] == "本地客户端" and backend.names()["playcover"] == "PlayCover"


def test_switching_to_and_from_playcover():
    assert adb_service.backend_changes("playcover", FakeConfig()) == {
        "control_backend": "playcover", "ui_profile": "touch_720"}
    config = FakeConfig(control_backend="playcover", ui_profile="touch_720")
    assert adb_service.backend_changes("cloud", config) == {
        "control_backend": None, "cloud_game_enable": True, "ui_profile": "pc_1080"}
    assert adb_service.backend_changes("adb", config) == {"control_backend": "adb", "ui_profile": "touch_720"}


def test_display_connection_reads_playcover_as_touch_device():
    connection = adb_service.display_connection(FakeConfig(control_backend="playcover", ui_profile="touch_720"))
    assert (connection.control_backend, connection.ui_profile, connection.error) == ("playcover", "touch_720", None)
    connection = adb_service.display_connection(FakeConfig(control_backend="playcover", ui_profile="bogus"))
    assert connection.ui_profile == "touch_720" and connection.error


def test_switch_backend_refuses_playcover_where_it_is_not_offered(monkeypatch):
    original, switched = backend.options, []
    monkeypatch.setattr(backend, "in_desktop_twin", lambda: False)
    monkeypatch.setattr(backend, "cfg", SimpleNamespace(set_values=switched.append))
    monkeypatch.setattr(backend, "supported_platform", lambda: False)
    monkeypatch.setattr(backend, "options", lambda: original("darwin"))
    assert backend.switch_backend(SimpleNamespace(), "playcover") is False  # Intel Mac 上置灰
    monkeypatch.setattr(backend, "options", lambda: original("win32"))
    assert backend.switch_backend(SimpleNamespace(), "playcover") is False  # Windows 不显示
    assert switched == []


def test_both_clients_running_is_ambiguous(mac):
    mac.installed = (BUNDLE, GLOBAL)
    mac.running = {BUNDLE: 1, GLOBAL: 2}
    results = run()
    assert results["game"].status == FAIL and "同时运行" in results["game"].detail and "关闭" in results["game"].guide
    assert results["connection"].status == SKIP and "同时运行" in results["connection"].detail
