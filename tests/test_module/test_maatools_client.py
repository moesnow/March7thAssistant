"""MaaTools 协议客户端：握手、请求编解码、共用截止时间与 PlayCover 设置读取。"""
import socket
import time
from types import SimpleNamespace

import pytest

from module.game import playcover_transport as transport
from module.game.playcover_transport import MaaToolsClient, PlayCoverError, PlayCoverSettings
from tests.test_module.maatools_fakes import BUNDLE, maatools, rgbx  # noqa: F401  maatools 是 fixture


def test_client_speaks_maatools_protocol(maatools):
    server = maatools(size=(1920, 1080), frames=[rgbx((1, 2, 3), (1920, 1080))])
    client = MaaToolsClient(server.port, timeout=2)
    client.connect()

    assert (client.version(), client.bundle_id(), client.size()) == (4, BUNDLE, (1920, 1080))
    assert bytes(client.screencap(1920, 1080)[:4]) == b"\x01\x02\x03\xff"
    client.touch(transport.TOUCH_DOWN, 959.6, 1080.2)
    client.terminate()

    assert not client.connected
    deadline = time.monotonic() + 2
    while not server.terminated and time.monotonic() < deadline:
        time.sleep(0.01)
    assert server.touches == [(0, 960, 1080, 0)] and server.terminated


def test_client_rejects_other_services_and_bad_frames(maatools):
    with pytest.raises(PlayCoverError) as failed:
        MaaToolsClient(maatools(reply=b"HTTP").port, timeout=1).connect()
    assert failed.value.code == "handshake"

    client = MaaToolsClient(maatools(frames=[b"\x00" * 16]).port, timeout=1)
    client.connect()
    with pytest.raises(PlayCoverError) as failed:
        client.screencap(1280, 720)
    assert failed.value.code == "invalid_response" and not client.connected

    client = MaaToolsClient(maatools(frames=[b""]).port, timeout=1)
    client.connect()
    assert client.screencap(1280, 720) is None and client.connected


def test_client_times_out_instead_of_waiting_forever(maatools):
    client = MaaToolsClient(maatools(hang_on={b"SCRN"}).port, timeout=0.2)
    client.connect()
    started = time.monotonic()

    with pytest.raises(PlayCoverError) as failed:
        client.screencap(1280, 720)

    assert failed.value.code == "timeout" and not client.connected
    assert time.monotonic() - started < 1.5


def test_slow_handshake_is_a_timeout_not_another_service(maatools):
    # 游戏加载或卡顿时端口已开但暂时不应答，不能误报成端口被其他程序占用。
    server = maatools(reply_delay=0.5)
    started = time.monotonic()

    with pytest.raises(PlayCoverError) as failed:
        MaaToolsClient(server.port, timeout=0.1).connect()

    assert failed.value.code == "timeout"
    assert time.monotonic() - started < 0.4
    with pytest.raises(PlayCoverError) as expired:
        MaaToolsClient(server.port).connect(deadline=time.monotonic() - 1)
    assert expired.value.code == "timeout"


def test_peer_closing_mid_request_is_a_disconnect_not_a_timeout(maatools):
    client = MaaToolsClient(maatools(drop_on={b"SIZE"}).port, timeout=1)
    client.connect()

    with pytest.raises(PlayCoverError) as failed:
        client.size()

    assert failed.value.code == "disconnected" and not client.connected


def test_closed_port_is_reported_as_not_listening():
    probe = socket.create_server(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()

    # Windows 连接本机未监听端口时会重试 SYN 约 2 秒才返回 ConnectionRefusedError，超时需大于该时间。
    with pytest.raises(PlayCoverError) as failed:
        MaaToolsClient(port, timeout=5).connect()
    assert failed.value.code == "not_listening"


def test_read_game_settings_uses_playcover_port(tmp_path):
    import plistlib

    (tmp_path / f"{BUNDLE}.plist").write_bytes(plistlib.dumps({"maaTools": True, "maaToolsPort": 1818}))
    (tmp_path / "bad.plist").write_bytes(plistlib.dumps({"maaTools": False, "maaToolsPort": "x"}))

    assert transport.read_game_settings(BUNDLE, tmp_path) == PlayCoverSettings(True, 1818)
    assert transport.read_game_settings("bad", tmp_path) == PlayCoverSettings(False, transport.DEFAULT_PORT)
    assert transport.read_game_settings("missing", tmp_path) is None


def test_one_screenshot_request_shares_a_single_deadline(maatools):
    client = MaaToolsClient(maatools(scrn_delays=(0.075, 0.075)).port, timeout=1)
    client.connect()
    started = time.monotonic()

    with pytest.raises(PlayCoverError) as failed:
        client.screencap(1280, 720, deadline=started + 0.1)

    assert failed.value.code == "timeout" and not client.connected
    assert time.monotonic() - started < 0.14


def test_platform_guard_rejects_intel_and_other_systems(monkeypatch):
    monkeypatch.setattr(transport, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(transport, "platform", SimpleNamespace(machine=lambda: "x86_64"))
    with pytest.raises(PlayCoverError) as failed:
        transport.ensure_supported_platform()
    assert failed.value.code == "platform_unsupported"

    monkeypatch.setattr(transport, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(transport, "platform", SimpleNamespace(machine=lambda: "arm64"))
    with pytest.raises(PlayCoverError):
        transport.ensure_supported_platform()
    assert transport.game_window_onscreen(123) is None


def test_peer_closed_reports_server_exit_without_blocking(maatools):
    server = maatools()
    client = MaaToolsClient(server.port, timeout=1)
    client.connect()
    assert client.peer_closed() is False and client.connected

    server.close()
    deadline = time.monotonic() + 2
    while not client.peer_closed() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not client.connected


def test_sync_confirms_the_server_read_earlier_touches(maatools):
    server = maatools()
    client = MaaToolsClient(server.port, timeout=1)
    client.connect()

    client.touch(transport.TOUCH_DOWN, 1, 2)
    client.touch(transport.TOUCH_UP, 1, 2)
    client.sync()

    assert server.touches == [(0, 1, 2, 0), (3, 1, 2, 0)]


def test_installed_game_bundles_lists_star_rail_apps_in_playcover(tmp_path):
    (tmp_path / "com.HoYoverse.hkrpgoversea.app").mkdir()
    (tmp_path / "com.example.other.app").mkdir()
    assert transport.installed_game_bundles(tmp_path) == ("com.HoYoverse.hkrpgoversea",)

    (tmp_path / f"{BUNDLE}.app").mkdir()
    assert transport.installed_game_bundles(tmp_path) == (BUNDLE, "com.HoYoverse.hkrpgoversea")
    assert transport.installed_game_bundles(tmp_path / "missing") == ()
