
"""ADB 后端协议测试。只使用本地 TCP 和假的 adb，不启动 Android。"""
from io import BytesIO
import json
from pathlib import Path
import re
import socketserver
import struct
from subprocess import CompletedProcess
import sys
from threading import Thread
import traceback
from types import SimpleNamespace
from unittest.mock import Mock

from PIL import Image, ImageDraw
import pytest

from module.automation.input_base import observe_input_dispatch
from module.game import adb as backend
from module.game import adb_ready
from module.game import adb_transport as transport
from tasks.game import adb_check
from utils import paths
from utils.pause import RunStopRequested, pause_ctl
from tests.touch_screen import install_touch_screen


def _png_bytes(image):
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


@pytest.mark.parametrize("badge", [(56, 9, 6), (55, 5, 10), (52, 9, 10)])
def test_touch_menu_recognizes_the_button_with_a_notification_badge(badge, monkeypatch):
    with Image.open("assets/touch_720/images/screen/menu_alert.png") as image:
        button = image.convert("RGB")
    x, y, radius = badge
    draw = ImageDraw.Draw(button)
    draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=(244, 37, 63))
    draw.ellipse((x - 1, y - 1, x + 1, y + 1), fill="white")
    frame = Image.new("RGB", transport.RESOLUTION)
    frame.paste(button, (1110, 55))

    screen, auto = install_touch_screen(monkeypatch)
    auto.screenshot = frame
    assert screen.check_screen("menu", take_screenshot=False)


class FakeS1(socketserver.ThreadingTCPServer):
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.token = "test-token-for-device-service"
        self.protocol = 1
        self.version = "0.1.1"
        self.features = ["frame_after_ns"]
        self.keep_awake_error = None
        self.display_error = None
        self.display_id = 42
        self.task_visible = True
        self.target_mismatch = False
        self.top_activity = f"{transport.GAME_PACKAGE}/com.mihoyo.combosdk.ComboSDKActivity"
        self.launch_display_id = None
        self.sequence = 8
        self.image_ns = 400
        self.events = []
        self.requests = []
        self.drop_command = None
        self.ignore_boundary = False
        self.hello_versions = []
        self.interactive = True
        self.keyguard_locked = False
        self.wake_succeeds = True
        self.wake_tripped = False
        self.tap_asleep_once = False
        self.launch_interactive = []
        self.exit_diagnostics = {"status": "ok", "assessment": {"category": "unknown"}}
        self.exit_diagnostics_error = None
        self.exit_diagnostics_hook = None

    def event(self, name, **details):
        self.events.append(dict(event=name, event_seq=len(self.events) + 1, **details))

    def reply(self, header):
        cmd = header["cmd"]
        if cmd == "hello":
            if header["token"] != self.token:
                return None
            if header["protocol"] != self.protocol:
                return {"error": {"code": "protocol_mismatch"}}, b""
            version = self.hello_versions.pop(0) if self.hello_versions else self.version
            return dict(protocol=self.protocol, version=version, features=self.features, default_tap_ms=50), b""
        if cmd == "keep_awake":
            return ({"error": self.keep_awake_error} if self.keep_awake_error else {}), b""
        if cmd == "create_display":
            return ({"error": self.display_error} if self.display_error else dict(display_id=self.display_id)), b""
        if cmd == "watchdog":
            self.display_id = header["display_id"]
            return {}, b""
        if cmd == "launch":
            self.launch_interactive.append(self.interactive)
            target = self.display_id if self.launch_display_id is None else self.launch_display_id
            self.event("task_display_changed", to=target)
            return {}, b""
        if cmd == "events":
            return dict(events=self.events[header["after"]:], event_seq=len(self.events)), b""
        if cmd == "game_exit_diagnostics":
            if self.exit_diagnostics_hook is not None:
                self.exit_diagnostics_hook()
            return ({"error": self.exit_diagnostics_error} if self.exit_diagnostics_error
                    else {"diagnostics": self.exit_diagnostics}), b""
        if cmd == "status":
            return dict(power=dict(interactive=self.interactive, keyguard_locked=False), watchdog=dict(pid=12, task={
                "display_id": self.display_id, "visible": self.task_visible, "top_activity": self.top_activity,
            })), b""
        if cmd in ("tap", "swipe", "touch", "clipboard"):
            if self.tap_asleep_once:
                self.tap_asleep_once = False
                self.interactive = False
                return {"error": {"code": "device_asleep", "message": "the device is asleep"}}, b""
            if self.target_mismatch:
                return {"error": {"code": "inject_failed", "message": "target UID mismatch"}}, b""
            return dict(delivered=True, seq=self.sequence + 1, input_ns=500), b""
        if cmd == "wake":
            if self.wake_tripped:
                return dict(interactive=False, keyguard_locked=self.keyguard_locked, woke=False,
                            method="none", panel_off=False, tripped=True, frame_seq=self.sequence), b""
            if self.wake_succeeds:
                self.interactive = True
                return dict(interactive=True, keyguard_locked=self.keyguard_locked, woke=True,
                            method="power_manager", panel_off=False, tripped=False, frame_seq=self.sequence), b""
            return dict(interactive=False, keyguard_locked=self.keyguard_locked, woke=False,
                        method="power_manager", panel_off=False, tripped=False, frame_seq=self.sequence), b""
        if cmd == "frame":
            x, y, width, height = header["crop"]
            if not self.ignore_boundary and (
                self.sequence < header["min_seq"] or self.image_ns <= header.get("after_ns", 0)
            ):
                return {"error": {"code": "timeout"}}, b""
            return dict(seq=self.sequence, display_id=self.display_id, crop=[x, y, width, height],
                        encoding="rgb", timestamp_comparable=True, image_ns=self.image_ns), b"\x12\x34\x56" * (width * height)
        assert cmd in ("shutdown", "stop_app")
        return {}, b""


class Handler(socketserver.BaseRequestHandler):
    def handle(self):
        with self.request.makefile("rb") as reader:
            while prefix := reader.read(8):
                header_len, payload_len = struct.unpack(">II", prefix)
                assert payload_len == 0
                request = json.loads(reader.read(header_len))
                self.server.requests.append(request)
                if request["cmd"] == self.server.drop_command:
                    return
                result = self.server.reply(request)
                if result is None:
                    return
                fields, payload = result
                header = json.dumps(dict(id=request["id"], ok="error" not in fields, **fields)).encode()
                # 将长度与头、负载分开写，和真实 TCP 的分段一样。
                self.request.sendall(struct.pack(">II", len(header), len(payload)))
                self.request.sendall(header + payload)


class FakeAdb(transport.Adb):
    def __init__(self, service):
        super().__init__(Path("adb"))
        self.service = service
        self.name = None
        self.pushes = 0
        self.forwarding = False
        self.devices_found = [transport.AdbDevice("usb-serial", "device", "Redmi Note 7")]
        self.display_size = "1080x2340"
        self.sdk = 29
        self.abis = "arm64-v8a"
        self.calls = []
        self.image = None
        self.focus_output = (
            f"  Display: mDisplayId=0 rootTasks=1\n"
            f"  mCurrentFocus=Window{{123abc u0 {service.top_activity}}}"
        )
        self.exit_probes = 0
        self.exit_checks_remaining = 0
        self.start_busy = False
        self.busy_launches_remaining = 0
        self.launch_attempts = 0
        self.wake_inputs = []
        self.wake_effective = True
        self.packages = {transport.GAME_PACKAGE}

    def devices(self):
        return self.devices_found

    def run(self, *args, **kwargs):
        self.calls.append(args)
        if args[0] == "push":
            self.pushes += 1
            return ""
        if args[0] == "connect":
            self.devices_found = [transport.AdbDevice(args[1], "device", "M2007J17C")]
            return "connected"
        if args[:2] == ("forward", "tcp:0"):
            self.forwarding = True
            return str(self.service.server_address[1])
        if args[:2] == ("forward", "--remove"):
            self.forwarding = False
            return ""
        if args[:2] == ("exec-out", "screencap"):
            return _png_bytes(self.image)
        raise AssertionError(args)

    def shell(self, command, **kwargs):
        if command == "input keyevent KEYCODE_WAKEUP":
            self.wake_inputs.append(command)
            if self.wake_effective:
                self.service.interactive = True
            return ""
        if command.startswith("echo "):
            return "\n".join((f"ro.build.version.sdk={self.sdk}", f"ro.build.version.release={self.sdk - 19}",
                              f"ro.product.cpu.abilist={self.abis}", "ro.kernel.qemu=", "ro.boot.qemu="))
        if command == "wm size":
            return f"Physical size: {self.display_size}"
        if command.startswith("pm list packages"):
            return "\n".join(f"package:{name}" for name in self.packages if command.split()[-1] in name)
        if command.startswith(("if [ -f ", "mv ", "rm -f ", "pidof ")):
            return ""
        if command == "dumpsys -t 2 window displays":
            return self.focus_output
        if command.startswith("cat /proc/"):
            assert command == "cat /proc/128/stat 2>/dev/null || true"
            self.exit_probes += 1
            if self.exit_checks_remaining > 0:
                self.exit_checks_remaining -= 1
                return "128 (m7a-device-service) S 1 128 128"
            return ""
        if command.startswith(": > ") and "CLASSPATH=" in command:
            self.launch_attempts += 1
            self.start_busy = self.busy_launches_remaining > 0 or (
                self.name is not None and self.exit_checks_remaining > 0
            )
            if self.busy_launches_remaining > 0:
                self.busy_launches_remaining -= 1
            self.service.token = re.search(r"--token ([\w-]+)", command)[1]
            self.name = re.search(r"--socket ([\w-]+)", command)[1]
            assert "--no-replace" in command
            return ""
        if command.startswith("cat "):
            if self.start_busy:
                return "another instance or its cleanup is still running"
            return f"M7A_DEVICE_SERVICE_READY protocol=1 version={self.service.version} socket={self.name} pid=128"
        raise AssertionError(command)


@pytest.fixture
def s1():
    with FakeS1() as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()


@pytest.fixture
def adb(s1, monkeypatch, tmp_path):
    jar = tmp_path / "service.jar"
    jar.write_bytes(b"dummy dex")
    config = SimpleNamespace(ui_profile="touch_720", adb_path=None, adb_serial=None,
                             adb_device_type="auto", adb_service_jar=jar, adb_tap_ms=None)
    fake_adb = FakeAdb(s1)
    monkeypatch.setattr(backend, "resolve_adb_path", lambda path: fake_adb.path)
    monkeypatch.setattr(backend, "Adb", lambda path: fake_adb)
    controller = backend.AdbGameController(config)
    try:
        yield controller, fake_adb
    finally:
        controller.close()


@pytest.mark.parametrize("diagnostic_failure", [None, "denied", "disconnected", "invalid_response", "timeout"])
def test_game_exit_collects_evidence_before_raising_without_replacing_the_original_failure(adb, s1, diagnostic_failure):
    controller, _ = adb
    s1.features.append("game_exit_diagnostics")
    if diagnostic_failure in {"denied", "invalid_response", "timeout"}:
        s1.exit_diagnostics_error = {"code": diagnostic_failure, "message": "diagnostic unavailable"}
    elif diagnostic_failure == "disconnected":
        s1.drop_command = "game_exit_diagnostics"
    else:
        # 本次只补诊断；即使复核表明误报，也保留现有停止行为，不再向游戏发送点击。
        s1.exit_diagnostics = {"status": "ok", "assessment": {"category": "detection_false_positive"}}
    controller.start_game_process()
    observed = []
    controller._on_event = observed.append
    s1.event("game_exited", pid=12, observation={"pid": 12})
    controller._last_event_poll = 0

    with pytest.raises(transport.AdbError) as failure:
        controller.send_input("tap", x=100, y=100)

    assert failure.value.code == "game_exited"
    event = next(event for event in observed if event["event"] == "game_exited")
    if diagnostic_failure:
        assert event["diagnostics"]["status"] == "unavailable"
    else:
        assert event["diagnostics"] == s1.exit_diagnostics
    requests = [request for request in s1.requests if request["cmd"] == "game_exit_diagnostics"]
    assert len(requests) == 1 and requests[0]["event_seq"] == 2 and requests[0]["timeout_ms"] == 1500
    assert not any(request["cmd"] == "tap" for request in s1.requests)


def test_old_services_keep_the_original_game_exit_behavior(adb, s1):
    controller, _ = adb
    controller.start_game_process()
    s1.event("game_exited", pid=12)
    controller._last_event_poll = 0
    with pytest.raises(transport.AdbError) as failure:
        controller.send_input("tap", x=100, y=100)
    assert failure.value.code == "game_exited"
    assert not any(request["cmd"] == "game_exit_diagnostics" for request in s1.requests)


def test_game_exit_diagnostics_honor_user_stop_before_request(adb, s1, monkeypatch):
    controller, _ = adb
    s1.features.append("game_exit_diagnostics")
    controller.start_game_process()
    s1.event("game_exited", pid=12)
    controller._last_event_poll = 0
    monkeypatch.setattr(pause_ctl, "_enabled", True)
    monkeypatch.setattr(pause_ctl, "_stop_requested", True)
    with pytest.raises(RunStopRequested):
        controller.send_input("tap", x=100, y=100)
    assert not any(request["cmd"] in {"game_exit_diagnostics", "tap"} for request in s1.requests)


def test_stop_arriving_during_game_exit_diagnostics_remains_a_user_stop(adb, s1, monkeypatch):
    controller, _ = adb
    s1.features.append("game_exit_diagnostics")
    controller.start_game_process()
    s1.event("game_exited", pid=12)
    controller._last_event_poll = 0
    monkeypatch.setattr(pause_ctl, "_enabled", True)
    s1.exit_diagnostics_hook = lambda: monkeypatch.setattr(pause_ctl, "_stop_requested", True)
    with pytest.raises(RunStopRequested):
        controller.send_input("tap", x=100, y=100)
    assert sum(request["cmd"] == "game_exit_diagnostics" for request in s1.requests) == 1
    assert not any(request["cmd"] == "tap" for request in s1.requests)


@pytest.mark.parametrize("client_name", ["cn", "cloud", "bilibili", "global"])
def test_selected_android_app_owns_probe_launch_status_and_stop(adb, s1, monkeypatch, client_name):
    controller, fake = adb
    controller.cfg.adb_game_client = client_name
    client = transport.get_adb_game_client(controller.cfg)
    fake.packages = {client.package}
    s1.top_activity = client.component
    s1.features.append("multiple_main_activities")
    shell = Mock(wraps=fake.shell)
    monkeypatch.setattr(fake, "shell", shell)

    controller.start_game_process()
    assert controller._environment.game_installed
    dog = next(request for request in s1.requests if request["cmd"] == "watchdog")
    assert dog["package"] == client.package
    assert dog["main_activity"] == client.main_activities[0]
    if client.cloud:
        assert dog["main_activities"] == list(client.main_activities)
    else:
        assert "main_activities" not in dog
    assert next(request for request in s1.requests if request["cmd"] == "launch")["component"] == client.component
    controller.cfg.adb_game_client = "cn" if client.cloud else "cloud"
    assert controller.game_client is client
    controller.is_game_running()
    shell.assert_called_with(f"pidof {client.package} || true")
    controller.stop_game()
    assert next(request for request in s1.requests if request["cmd"] == "stop_app")["package"] == client.package


@pytest.mark.parametrize(("client_name", "installed", "expected", "others"), [
    ("cn", {"com.miHoYo.hkrpg.bilibili"}, False, ("bilibili",)),
    ("bilibili", {"com.miHoYo.hkrpg"}, False, ("cn",)),
    ("bilibili", {"com.miHoYo.hkrpg.bilibili"}, True, ()),
    ("global", {"com.miHoYo.hkrpg"}, False, ("cn",)),
    ("global", {"com.HoYoverse.hkrpgoversea"}, True, ()),
])
def test_official_and_bilibili_installations_are_distinct(adb, client_name, installed, expected, others):
    controller, fake = adb
    controller.cfg.adb_game_client = client_name
    fake.packages = installed

    environment = transport._probe_environment(fake, controller.cfg)

    assert environment.game_installed is expected
    assert environment.other_clients == others
    if not expected:
        with pytest.raises(transport.AdbError) as error:
            controller.start_game_process()
        assert error.value.code == "game_not_installed"
        assert all(request["cmd"] != "launch" for request in fake.service.requests)


@pytest.mark.parametrize("name", ["bili", "unknown", 7, ["cn"]])
def test_unsupported_android_clients_are_rejected_before_service_launch(adb, s1, name):
    controller, _ = adb
    controller.cfg.adb_game_client = name
    with pytest.raises(transport.AdbError) as error:
        controller.start_game_process()
    assert error.value.code == "game_client"
    assert not s1.requests


def test_cloud_app_checks_the_selected_package_and_service_capability(adb, s1):
    controller, fake = adb
    controller.cfg.adb_game_client = "cloud"
    with pytest.raises(transport.AdbError, match="云·星穹铁道") as error:
        controller.start_game_process()
    assert error.value.code == "game_not_installed"
    assert all(request["cmd"] != "launch" for request in s1.requests)
    controller.close()
    fake.packages = {"com.miHoYo.cloudgames.hkrpg"}
    with pytest.raises(transport.AdbError) as error:
        controller.start_game_process()
    assert error.value.code == "service_version"
    assert all(request["cmd"] != "launch" for request in s1.requests)


@pytest.mark.parametrize(("client_name", "activity"), [
    ("cloud", "com.mihoyo.cloudgame.main.MiHoYoCloudMainActivity"),
    ("cloud", "com.mihoyo.gamecloud.playcenter.main.MainActivity"),
    ("bilibili", "com.mihoyo.combosdk.ComboSDKActivity"),
    ("global", "com.mihoyo.combosdk.ComboSDKActivity"),
])
def test_android_emulator_focus_accepts_selected_app_and_rejects_other_windows(adb, s1, client_name, activity):
    controller, fake = adb
    controller.cfg.adb_device_type = "emulator"
    controller.cfg.adb_game_client = client_name
    client = transport.get_adb_game_client(controller.cfg)
    fake.packages = {client.package}
    fake.sdk = 34
    fake.display_size = "1280x720"
    fake.image = Image.new("RGB", transport.RESOLUTION, "white")
    s1.features.append("multiple_main_activities")
    s1.top_activity = f"{client.package}/{activity}"
    fake.focus_output = f"  Display: mDisplayId=0\n  mCurrentFocus=Window{{123abc u0 {s1.top_activity}}}"
    controller.start_game_process()
    assert controller.capture_frame()
    assert controller.get_input_handler().mouse_click(20, 30)
    s1.top_activity = f"com.miHoYo.hkrpg/{activity}"
    assert not controller.get_input_handler().mouse_click(20, 30)
    s1.top_activity = f"{client.package}/com.miHoYo.sdk.platform.SdkActivity"
    assert not controller.get_input_handler().mouse_click(20, 30)


def test_authentication_and_protocol(s1):
    port = s1.server_address[1]
    with pytest.raises(transport.AdbError) as error:
        transport.ServiceClient(port, "incorrect")
    assert error.value.code == "disconnected"
    assert "hello/receive" in str(error.value)
    s1.protocol += 1
    with pytest.raises(transport.AdbError) as error:
        transport.ServiceClient(port, s1.token)
    assert error.value.code == "protocol_mismatch"
    s1.protocol -= 1
    client = transport.ServiceClient(port, s1.token)
    try:
        assert client.hello["version"] == s1.version
        assert s1.requests[-1]["cmd"] == "hello"
    finally:
        client.close()


@pytest.mark.parametrize("code,diagnostic", [
    ("shell_context_init_failed", "ShellContext sdk=36 base=false\nCaused by: java.lang.NoSuchMethodException"),
    ("display_failed", "DisplayManager.createVirtualDisplay sdk=36 base=true\njava.lang.SecurityException"),
    ("display_failed", None),  # 旧版设备服务只返回 code/message。
])
def test_prepare_display_preserves_java_trace_and_short_error(adb, s1, code, diagnostic):
    controller, _ = adb
    s1.display_error = {"code": code, "message": "failed stage"}
    if diagnostic:
        s1.display_error["diagnostic"] = diagnostic
    with pytest.raises(transport.AdbError, match="failed stage") as failure:
        controller.prepare_display()
    assert failure.value.code == code
    if diagnostic:
        assert diagnostic in "".join(traceback.format_exception(failure.value))
        assert diagnostic not in str(failure.value)
    else:
        assert not getattr(failure.value, "__notes__", [])
    assert all(request["cmd"] != "launch" for request in s1.requests)


@pytest.mark.parametrize("miui, switch, granted, expected", [
    ("V125", "1", "true", (True, True)),
    ("V125", "0", "true", (False, False)),
    ("V125", "1", "false", (False, True)),
    ("V125", "1", None, (True, True)),
    ("", "", "true", (True, None)),
    ("", "", "false", (False, None)),
    ("", "", None, (None, None)),
])
def test_environment_checks_touch_injection(monkeypatch, miui, switch, granted, expected):
    adb_path = Path("adb")
    device = transport.AdbDevice("selected-serial", "device", None)
    environment = transport.AdbEnvironment(adb_path, device, 32, "12", "physical", (720, 1280), True)

    def shell(adb, command, *, timeout):
        assert (adb.path, adb.serial) == (adb_path, device.serial)
        assert "getprop persist.security.adbinput" in command
        assert "dumpsys package com.android.shell" in command
        assert timeout == 8
        grant = f"\n      android.permission.INJECT_EVENTS: granted={granted}" if granted else ""
        return f"miui={miui}\nadbinput={switch}{grant}"

    monkeypatch.setattr(transport.Adb, "shell", shell)
    assert environment.check_touch_injection() == transport.AdbTouchInjectionStatus(*expected)


@pytest.mark.parametrize("adb_path", [None, Path("adb")])
def test_environment_reports_unknown_if_permission_cannot_be_read(monkeypatch, adb_path):
    def disconnected(*args, **kwargs):
        raise transport.AdbError("disconnected", "设备已断开")

    device = transport.AdbDevice("selected-serial", "device", None)
    environment = transport.AdbEnvironment(adb_path, device, 32, "12", "physical", (720, 1280), True)
    monkeypatch.setattr(transport.Adb, "shell", disconnected)
    assert environment.check_touch_injection() == transport.AdbTouchInjectionStatus(None)


@pytest.mark.parametrize("bundled, override, expected", [
    (True, True, "service.jar"),
    (True, False, "assets/binary/m7a-device-service.jar"),
    (False, False, "Android/device-service/build/outputs/m7a-device-service.jar"),
])
def test_connect_selects_service_jar(adb, tmp_path, monkeypatch, bundled, override, expected):
    controller, fake = adb
    monkeypatch.chdir(tmp_path)
    development = tmp_path / "Android/device-service/build/outputs/m7a-device-service.jar"
    development.parent.mkdir(parents=True)
    development.write_bytes(b"development")
    if bundled:
        installed = tmp_path / "assets/binary/m7a-device-service.jar"
        installed.parent.mkdir(parents=True)
        installed.write_bytes(b"bundled")
    if not override:
        controller.cfg.adb_service_jar = None

    controller.connect()
    assert [Path(args[1]) for args in fake.calls if args[0] == "push"] == [(tmp_path / expected).resolve()]


def test_missing_configured_service_jar_does_not_fall_back(adb, tmp_path, monkeypatch):
    controller, fake = adb
    monkeypatch.chdir(tmp_path)
    bundled = tmp_path / "assets/binary/m7a-device-service.jar"
    bundled.parent.mkdir(parents=True)
    bundled.write_bytes(b"bundled")
    controller.cfg.adb_service_jar = "missing.jar"

    with pytest.raises(transport.AdbError) as raised:
        controller.connect()
    assert raised.value.code == "jar_not_found"
    assert str((tmp_path / "missing.jar").resolve()) in str(raised.value)
    assert fake.pushes == 0


def test_version_mismatch_repushes_and_reconnects(adb, s1):
    controller, fake = adb
    s1.hello_versions = ["0.1.0", "0.1.1"]
    controller.connect()
    assert fake.pushes == 2
    tokens = [request["token"] for request in s1.requests if request["cmd"] == "hello"]
    assert len(set(tokens)) == 2
    controller.close()
    assert not fake.forwarding
    assert [request["cmd"] for request in s1.requests].count("shutdown") == 2


@pytest.mark.parametrize("scenario", ["supported", "old_jar", "rejected", "disconnected"])
def test_connect_negotiates_keep_awake_before_launch(adb, s1, monkeypatch, scenario):
    controller, fake = adb
    log = Mock()
    monkeypatch.setattr(transport, "log", log)
    if scenario != "old_jar":
        s1.features.append("keep_awake")
    if scenario == "rejected":
        s1.keep_awake_error = {"code": "unsupported", "message": "保活不可用"}
    if scenario == "disconnected":
        s1.drop_command = "keep_awake"
        with pytest.raises(transport.AdbError) as error:
            controller.start_game_process()
        assert error.value.code == "disconnected"
        assert not fake.forwarding
        assert all(r["cmd"] != "create_display" for r in s1.requests)
        log.warning.assert_not_called()
        return

    assert controller.start_game_process()
    assert controller.start_game_process()
    requests = [r["cmd"] for r in s1.requests]
    assert requests[:2] == ["hello", "status" if scenario == "old_jar" else "keep_awake"]
    assert requests.count("keep_awake") == (0 if scenario == "old_jar" else 1)
    if scenario != "old_jar":
        assert s1.requests[1]["on"] is True
        assert requests.index("keep_awake") < requests.index("create_display") < requests.index("launch")
    assert log.warning.call_count == (0 if scenario == "supported" else 1)


@pytest.mark.parametrize("asleep", [False, True])
def test_desktop_adb_wakes_sleeping_device_before_display_and_launch(adb, s1, asleep):
    controller, fake = adb
    s1.interactive = not asleep
    assert controller.start_game_process()
    assert s1.launch_interactive == [True]
    assert len(fake.wake_inputs) == int(asleep)
    requests = [r["cmd"] for r in s1.requests]
    assert requests.index("status") < requests.index("create_display") < requests.index("launch")


def test_desktop_adb_waits_for_late_wake_receipt_without_repeating_wake(adb, s1, monkeypatch):
    controller, fake = adb
    s1.interactive = False
    reply = s1.reply
    late = 2

    def delayed(request):
        nonlocal late
        header, data = reply(request)
        if request["cmd"] == "status" and fake.wake_inputs and late:
            late -= 1
            header["power"]["interactive"] = False
        return header, data

    monkeypatch.setattr(s1, "reply", delayed)
    assert controller.start_game_process()
    assert late == 0 and len(fake.wake_inputs) == 1
    assert s1.launch_interactive == [True]


def test_desktop_adb_reports_persistent_sleep_without_launching_game(adb, s1, monkeypatch):
    controller, fake = adb
    s1.interactive = False
    fake.wake_effective = False
    monkeypatch.setattr(transport, "_WAKE_TIMEOUT_SECONDS", 0.05, raising=False)
    with pytest.raises(transport.AdbError) as error:
        controller.start_game_process()
    assert error.value.code == "wake_timeout"
    assert len(fake.wake_inputs) == 1
    assert not s1.launch_interactive and not fake.forwarding


@pytest.mark.parametrize("after_status", [False, True])
def test_desktop_adb_stop_before_wake_does_not_send_input_or_launch(adb, s1, monkeypatch, after_status):
    controller, fake = adb
    s1.interactive = False
    monkeypatch.setattr(pause_ctl, "check_stop", Mock(side_effect=[None, RunStopRequested] if after_status else RunStopRequested))
    with pytest.raises(RunStopRequested):
        controller.start_game_process()
    assert not fake.wake_inputs and not s1.launch_interactive
    assert not fake.forwarding


def test_desktop_adb_wake_budget_expiring_during_status_lookup_sends_no_input(monkeypatch):
    service = transport.AdbService(Mock())
    now = 100.0

    def status(*args, **kwargs):
        nonlocal now
        now += 6
        return {"power": {"interactive": False}}, b""

    service.request = Mock(side_effect=status)
    monkeypatch.setattr(transport, "time", SimpleNamespace(monotonic=lambda: now))
    with pytest.raises(transport.AdbError) as error:
        service._wake_device()
    assert error.value.code == "wake_timeout"
    service.adb.shell.assert_not_called()


def test_desktop_adb_unknown_power_state_requests_wake_once_and_uses_game_confirmation(adb, s1, monkeypatch):
    controller, fake = adb
    reply = s1.reply

    def unavailable(request):
        header, data = reply(request)
        if request["cmd"] == "status":
            header["power"] = {"error": "not available"}
        return header, data

    monkeypatch.setattr(s1, "reply", unavailable)
    assert controller.start_game_process()
    assert len(fake.wake_inputs) == 1


def test_crop_and_strict_sequence_after_input(adb, s1):
    controller, _ = adb
    controller.start_game_process()
    crop = (0.25, 0.25, 0.5, 0.5)
    image, position, scale = controller.capture_frame(crop)
    assert image.mode == "RGB"
    assert image.size == (640, 360)
    assert image.getpixel((0, 0)) == (0x12, 0x34, 0x56)
    assert position == (320, 180, 640, 360)
    assert scale == 1
    assert controller.get_input_handler().mouse_click(38, 59)

    assert controller.capture_frame(crop) is False
    assert s1.requests[-1]["min_seq"] == 9
    assert s1.requests[-1]["after_ns"] == 500
    s1.sequence, s1.image_ns = 9, 499
    assert controller.capture_frame(crop) is False
    s1.image_ns = 501
    assert controller.capture_frame(crop)
    assert controller.capture_frame(crop, fresh=True) is False
    assert s1.requests[-1]["min_seq"] == 10

    s1.ignore_boundary = True
    s1.image_ns = 490
    with pytest.raises(transport.AdbError, match="输入前"):
        controller.capture_frame(crop)


@pytest.mark.parametrize("field, value, frame_only", [
    ("seq", "8", False), ("encoding", "unrecognized", False), ("stale", True, True),
])
def test_virtual_capture_distinguishes_bad_frame_metadata_from_a_stale_frame(adb, s1, monkeypatch,
                                                                            field, value, frame_only):
    controller, _ = adb
    controller.start_game_process()
    reply = s1.reply

    def modified_reply(request):
        header, data = reply(request)
        if request["cmd"] == "frame":
            header[field] = value
        return header, data

    monkeypatch.setattr(s1, "reply", modified_reply)
    with pytest.raises(transport.AdbError) as error:
        controller.capture_frame()

    assert error.value.code == "invalid_response"
    assert error.value.frame_only is frame_only


def test_touch_mapping_and_release(adb, s1):
    controller, _ = adb
    controller.cfg.adb_tap_ms = 65
    controller.start_game_process()
    inputs = controller.get_input_handler()
    assert inputs.mouse_click(38, 59)
    assert inputs.mouse_down(10, 20)
    assert inputs.mouse_move(30, 40)
    inputs.release_all()
    inputs.release_all()
    assert inputs.mouse_drag(15, 25, 200, 400, duration=0.6, end_pause=0.2, repeats=2)
    with pytest.raises(transport.AdbError) as error:
        inputs.secretly_write("ignored")
    assert error.value.code == "text_unsupported"

    commands = [r for r in s1.requests if r["cmd"] in ("tap", "touch", "swipe")]
    assert [r["cmd"] for r in commands] == ["tap", "touch", "touch", "touch", "swipe", "swipe"]
    assert all(r["display_id"] == 42 for r in commands)
    assert (commands[0]["x"], commands[0]["y"], commands[0]["duration_ms"]) == (38, 59, 65)
    assert [r["action"] for r in commands[1:4]] == ["down", "move", "up"]
    assert commands[-1]["points"] == [[15, 25], [200, 400]]
    assert commands[-1]["duration_ms"] == 600
    assert [r["hold_end_ms"] for r in commands[-2:]] == [0, 200]


def test_device_clipboard_preserves_unicode_and_input_boundaries(adb, s1):
    controller, _ = adb
    controller.start_game_process()
    sent = []
    with observe_input_dispatch(sent.append, deadline=0):
        assert controller.copy("SR8888") is False
    assert not sent
    assert not any(r["cmd"] == "clipboard" for r in s1.requests)
    with observe_input_dispatch(sent.append):
        assert controller.copy("兑换码SR8888")
    assert len(sent) == 1
    request = next(r for r in s1.requests if r["cmd"] == "clipboard")
    assert request["display_id"] == 42
    assert request["text"] == "兑换码SR8888"
    assert controller._input_ns == 500


def test_device_clipboard_honors_user_stop(adb, s1, monkeypatch):
    controller, _ = adb
    controller.start_game_process()
    monkeypatch.setattr(pause_ctl, "check_stop", Mock(side_effect=RunStopRequested))
    with pytest.raises(RunStopRequested):
        controller.copy("SR8888")
    assert not any(r["cmd"] == "clipboard" for r in s1.requests)


def test_disconnect_aborts_without_replaying_input_and_next_run_reconnects(adb, s1):
    controller, fake = adb
    controller.start_game_process()
    s1.drop_command = "tap"
    with pytest.raises(transport.AdbError) as error:
        controller.get_input_handler().mouse_click(38, 59)
    assert error.value.code == "disconnected"
    with pytest.raises(transport.AdbError):
        controller.capture_frame()
    assert not controller.get_runtime_status().connected

    controller.close()
    assert not fake.forwarding
    s1.drop_command = None
    controller.start_game_process()
    assert controller.capture_frame()
    assert sum(request["cmd"] == "tap" for request in s1.requests) == 1


@pytest.mark.parametrize("state", ["blocked", "delivered", "reply-lost"])
def test_input_observer_distinguishes_rejected_and_dispatched_taps(adb, s1, state):
    controller, _ = adb
    controller.start_game_process()
    inputs = controller.get_input_handler()
    assert inputs.reports_dispatch is True
    if state == "blocked":
        s1.event("task_display_changed", to=0)
        s1.event("sdk_window_shown", display_id=0)
        controller.get_runtime_status()
    elif state == "reply-lost":
        s1.drop_command = "tap"
    dispatched = []
    with observe_input_dispatch(dispatched.append):
        if state == "reply-lost":
            with pytest.raises(transport.AdbError):
                inputs.mouse_click(38, 59)
        else:
            assert inputs.mouse_click(38, 59) is (state == "delivered")
    assert len(dispatched) == int(state != "blocked")
    assert sum(request["cmd"] == "tap" for request in s1.requests) == int(state != "blocked")


def test_move_back_retry_is_visible_without_failing_the_task(adb, s1):
    controller, _ = adb
    controller.start_game_process()
    s1.event("task_display_changed", to=0)
    s1.event("move_back_started", attempt=1)
    assert not controller.get_runtime_status().move_back_retrying

    s1.event("move_back_failed", final=False)
    s1.event("move_back_started", attempt=2)
    retry = controller.get_runtime_status()
    assert retry.move_back_retrying and retry.error_code is None

    s1.event("task_display_changed", to=42)
    s1.event("move_back_succeeded", first_frame_seq=10)
    assert not controller.get_runtime_status().move_back_retrying

    s1.event("move_back_failed", final=False)
    s1.event("move_back_failed", final=True)
    failed = controller.get_runtime_status()
    assert not failed.move_back_retrying and failed.error_code == "move_back_failed"


def test_watchdog_blocks_input_until_recovered_and_stops_on_manual_login(adb, s1):
    controller, _ = adb
    controller.start_game_process()
    s1.event("task_display_changed", to=0)
    s1.event("sdk_window_shown", display_id=0)
    assert controller.get_runtime_status().sdk_window
    assert controller.capture_frame() is False
    assert controller.get_input_handler().mouse_click(38, 59) is False
    assert all(request["cmd"] != "tap" for request in s1.requests)

    s1.event("sdk_window_gone")
    s1.event("task_display_changed", to=42)
    s1.event("move_back_succeeded", first_frame_seq=10)
    controller.get_runtime_status()
    assert controller.capture_frame() is False
    assert s1.requests[-1]["min_seq"] == 10

    s1.event("manual_action_required", display_id=0)
    assert controller.get_runtime_status().error_code == "manual_action_required"
    with pytest.raises(transport.AdbError) as error:
        controller.capture_frame()
    assert error.value.code == "manual_action_required"


def test_watchdog_manual_login_does_not_interrupt_account_switching(adb, s1):
    controller, _ = adb
    controller.start_game_process()
    s1.event("task_display_changed", to=42)
    controller.account_switching = True
    s1.event("manual_action_required", display_id=0, waited_ms=60348)
    assert controller.get_runtime_status().error_code is None
    controller.account_switching = False
    s1.event("manual_action_required", display_id=0)
    assert controller.get_runtime_status().error_code == "manual_action_required"


def test_emulator_network_address_uses_display_zero_and_checks_actual_orientation(adb, s1):
    controller, fake = adb
    controller.cfg.adb_serial = "127.0.0.1:16384"
    fake.sdk = 34
    fake.display_size = "720x1280"
    environment = controller.connect()
    assert environment.device_type == "emulator"
    assert ("connect", controller.cfg.adb_serial) in fake.calls
    s1.launch_display_id = 8
    controller.start_game_process()
    assert controller.capture_frame() is False
    watchdog = next(request for request in s1.requests if request["cmd"] == "watchdog")
    assert watchdog["display_id"] == 0
    assert watchdog.get("auto_move_back", True) is True
    s1.event("task_display_changed", to=0)
    s1.event("move_back_succeeded", first_frame_seq=-1)
    controller.get_runtime_status()
    fake.image = Image.new("RGB", (720, 1280))
    assert controller.capture_frame() is False
    assert not controller.get_input_handler().mouse_click(38, 59)
    fake.image = Image.new("RGB", (1280, 720), (12, 34, 56))
    assert controller.capture_frame()[0].getpixel((0, 0)) == (12, 34, 56)
    assert controller.get_input_handler().mouse_click(38, 59)
    assert s1.requests[-1]["display_id"] == 0
    assert not {"create_display", "frame"}.intersection(r["cmd"] for r in s1.requests)


_SCREEN_CAP = ("exec-out", "screencap", "-p")
_DISPLAY_LIST = ("shell", "cmd display get-displays")
_MULTI_DISPLAY_OUTPUT = (
    b"[Warning] Multiple displays were found, but no display id was specified! "
    b"Defaulting to the first display found.\n"
)


@pytest.fixture
def emulator_screencap(adb, monkeypatch):
    controller, fake = adb
    controller.cfg.adb_serial = "127.0.0.1:16384"
    controller.cfg.start_game_timeout = 1
    fake.sdk = 35
    fake.display_size = "1280x720"
    adb_output = Mock()
    fake_run, fake_shell = fake.run, fake.shell

    def run(*args, **kwargs):
        if args[:3] == _SCREEN_CAP or args == _DISPLAY_LIST:
            return transport.Adb.run(fake, *args, **kwargs)
        return fake_run(*args, **kwargs)

    def shell(command, **kwargs):
        if command == _DISPLAY_LIST[1]:
            return transport.Adb.shell(fake, command, **kwargs)
        return fake_shell(command, **kwargs)

    def subprocess_run(command, **kwargs):
        assert command[:3] == [str(fake.path), "-s", controller.cfg.adb_serial]
        return CompletedProcess(command, 0, adb_output(tuple(command[3:])), b"")

    monkeypatch.setattr(fake, "run", run)
    monkeypatch.setattr(fake, "shell", shell)
    monkeypatch.setattr(transport.subprocess, "run", subprocess_run)
    monkeypatch.setattr(adb_check, "resolve_adb_path", backend.resolve_adb_path)
    return controller, adb_output


def test_auto_selected_device_serial_is_not_printed_in_error(adb):
    controller, fake = adb
    controller.cfg.adb_serial = None
    fake.devices_found = [transport.AdbDevice("PrivateUsb123", "unauthorized", "Test")]
    with pytest.raises(transport.AdbError) as error:
        transport._probe_environment(fake, controller.cfg)
    assert error.value.code == "device_not_ready"
    assert "PrivateUsb123" not in str(error.value) and "unauthorized" in str(error.value)


def test_adb_check_uses_display_zero_physical_id_after_move_back(emulator_screencap, s1, monkeypatch, isolated_layout, capsys):
    controller, adb_output = emulator_screencap
    primary_id = "4619827259835644673"
    explicit_capture = (*_SCREEN_CAP, "-d", primary_id)
    main_color, menu_color = (12, 34, 56), (23, 45, 67)
    main_screen = _png_bytes(Image.new("RGB", transport.RESOLUTION, main_color))
    menu = _png_bytes(Image.new("RGB", transport.RESOLUTION, menu_color))
    other_screen = _png_bytes(Image.new("RGB", transport.RESOLUTION, (55, 66, 77)))
    s1.launch_display_id = 2
    original_reply = s1.reply

    def reply(request):
        result = original_reply(request)
        if request["cmd"] == "launch":
            s1.event("task_display_changed", to=0)
            s1.event("move_back_succeeded", display_id=0, first_frame_seq=-1)
        return result

    def output(command):
        if command == _SCREEN_CAP:
            return _MULTI_DISPLAY_OUTPUT + other_screen
        if command == _DISPLAY_LIST:
            return (b'Displays:\r\n  Display id 2: DisplayInfo{"Other", uniqueId "local:4619827259835644672"}\r\n'
                    + f'  Display id 0: DisplayInfo{{"Built-in Screen", uniqueId "local:{primary_id}"}}'.encode())
        assert command == explicit_capture
        return menu if any(request["cmd"] == "tap" for request in s1.requests) else main_screen

    auto = SimpleNamespace()

    def ready(**kwargs):
        screen.current_screen = "main" if auto.screenshot.getpixel((0, 0)) == main_color else "menu"
        return True

    def check_screen(name, **kwargs):
        if name == "monthly_card":
            return False
        auto.screenshot = controller.capture_frame()[0]
        return auto.screenshot.getpixel((0, 0)) == menu_color

    screen = SimpleNamespace(get_current_screen=ready, check_screen=check_screen,
                             change_to=lambda name: controller.get_input_handler().mouse_click(38, 59))

    def measure(controller):
        assert controller.capture_frame()[0].getpixel((0, 0)) == main_color
        return 1, 1, 0.01

    adb_output.side_effect = output
    monkeypatch.setattr(s1, "reply", reply)
    monkeypatch.setattr(adb_check, "_measure_frames", measure)
    monkeypatch.setattr(adb_ready, "_load_template", lambda name: name)
    monkeypatch.setattr(adb_ready, "_match", lambda *args: None)
    for module in (adb_ready, adb_check):
        monkeypatch.setattr(module, "auto", auto)
        monkeypatch.setattr(module, "screen", screen)
    assert adb_check.run(controller) is True
    assert controller.cfg.adb_serial not in capsys.readouterr().out
    assert [call.args[0] for call in adb_output.call_args_list] == [_SCREEN_CAP, _DISPLAY_LIST] + [explicit_capture] * 3
    touch_targets = [request["display_id"] for request in s1.requests if request["cmd"] == "tap"]
    assert touch_targets == [0]
    screenshot, = Path(paths.error_screenshots_dir()).glob("adb-check-*.png")
    with Image.open(screenshot) as frame:
        assert frame.getpixel((0, 0)) == menu_color


def test_emulator_reprobes_cached_physical_id_after_bad_frame(emulator_screencap):
    controller, adb_output = emulator_screencap
    first_id, next_id = "4619827259835644672", "4619827259835644673"
    png = _png_bytes(Image.new("RGB", transport.RESOLUTION, (12, 34, 56)))
    adb_output.side_effect = [
        _MULTI_DISPLAY_OUTPUT,
        f'Display id 0: DisplayInfo{{uniqueId "local:{first_id}"}}'.encode(),
        png,
        b"Capturing failed.\n",
        f'Display id 0: DisplayInfo{{uniqueId "local:{next_id}"}}'.encode(),
        png,
    ]

    controller.start_game_process()
    assert controller.capture_frame()
    assert controller.capture_frame()[0].getpixel((0, 0)) == (12, 34, 56)
    assert controller.frame_sequence == 2
    assert [call.args[0] for call in adb_output.call_args_list] == [
        _SCREEN_CAP, _DISPLAY_LIST, (*_SCREEN_CAP, "-d", first_id),
        (*_SCREEN_CAP, "-d", first_id), _DISPLAY_LIST, (*_SCREEN_CAP, "-d", next_id),
    ]


@pytest.mark.parametrize(("data", "message", "display_list"), [
    (b"", "截图输出为空", None),
    (b"Capturing failed.\n", "截图输出不符合 PNG 格式", None),
    (b"\x89PNG\r\n\x1a\n", "无法解码模拟器 display 0 的截图", None),
    (_MULTI_DISPLAY_OUTPUT, "无法确定模拟器 display 0 对应的 SurfaceFlinger ID",
     b'Display id 0: DisplayInfo{uniqueId "virtual:default"}\nDisplay id 2: DisplayInfo{uniqueId "local:42"}'),
])
def test_adb_check_reports_persistent_screencap_failure(emulator_screencap, s1, data, message, display_list):
    controller, adb_output = emulator_screencap
    adb_output.side_effect = lambda command: display_list if command == _DISPLAY_LIST else data

    with pytest.raises(transport.AdbError, match=message) as error:
        adb_check.run(controller)

    assert error.value.code == "invalid_response"
    expected = [_SCREEN_CAP] if display_list is None else [_SCREEN_CAP, _DISPLAY_LIST]
    assert [call.args[0] for call in adb_output.call_args_list] == expected * 2
    assert all(request["cmd"] != "tap" for request in s1.requests)


def test_adb_check_keeps_startup_deadline_after_screencap_retry(emulator_screencap, s1, monkeypatch):
    controller, adb_output = emulator_screencap
    controller.cfg.start_game_timeout = 0.1 / 60
    now = 100.0

    def sleep(seconds):
        nonlocal now
        now += seconds

    monkeypatch.setattr(adb_ready, "time", SimpleNamespace(monotonic=lambda: now, sleep=sleep))
    adb_output.side_effect = [b"", _png_bytes(Image.new("RGB", transport.RESOLUTION))]

    with pytest.raises(transport.AdbError) as error:
        adb_check.run(controller)

    assert error.value.code == "game_start_timeout"
    assert [call.args[0] for call in adb_output.call_args_list] == [_SCREEN_CAP, _SCREEN_CAP]
    assert all(request["cmd"] != "tap" for request in s1.requests)


def test_adb_check_stop_skips_screencap_recovery(emulator_screencap, s1, monkeypatch):
    controller, adb_output = emulator_screencap

    def stop_during_capture(command):
        monkeypatch.setattr(pause_ctl, "_enabled", True)
        monkeypatch.setattr(pause_ctl, "_stop_requested", True)
        return _MULTI_DISPLAY_OUTPUT

    adb_output.side_effect = stop_during_capture

    with pytest.raises(RunStopRequested):
        adb_check.run(controller)

    adb_output.assert_called_once_with(_SCREEN_CAP)
    assert not {"tap", "touch", "swipe"}.intersection(request["cmd"] for request in s1.requests)


def test_emulator_rejects_wrong_size_before_launch(adb, s1):
    controller, fake = adb
    controller.cfg.adb_device_type = "emulator"
    fake.sdk = 34
    with pytest.raises(transport.AdbError) as error:
        controller.start_game_process()
    assert error.value.code == "emulator_resolution"
    assert "launch" not in [request["cmd"] for request in s1.requests]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Platform-Tools 下载目录")
def test_windows_adb_resolution_prefers_existing_tools(monkeypatch, tmp_path):
    local_data = tmp_path / "Local"
    monkeypatch.setenv("LOCALAPPDATA", str(local_data))
    monkeypatch.delenv("ANDROID_HOME", raising=False)
    monkeypatch.delenv("ANDROID_SDK_ROOT", raising=False)
    monkeypatch.delenv("ProgramFiles", raising=False)
    monkeypatch.delenv("ProgramFiles(x86)", raising=False)
    monkeypatch.setattr(transport.shutil, "which", lambda _name: None)

    cached = transport.managed_adb_directory() / "platform-tools-37.0.1-test" / "adb.exe"
    pending = transport.managed_adb_directory() / ".download-test" / "platform-tools" / "adb.exe"
    pending.parent.mkdir(parents=True)
    pending.touch()
    with pytest.raises(transport.AdbError) as error:
        transport.resolve_adb_path()
    assert error.value.code == "adb_not_found"

    cached.parent.mkdir()
    cached.touch()
    assert transport.resolve_adb_path() == cached
    assert transport.resolve_adb_path(tmp_path / "missing" / "adb.exe") == cached

    sdk = local_data / "Android" / "Sdk" / "platform-tools" / "adb.exe"
    sdk.parent.mkdir(parents=True)
    sdk.touch()
    assert transport.resolve_adb_path() == sdk
    monkeypatch.setattr(transport.shutil, "which", lambda _name: str(tmp_path / "system" / "adb.exe"))
    assert transport.resolve_adb_path() == tmp_path / "system" / "adb.exe"
    assert transport.resolve_adb_path(cached) == cached


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS Platform-Tools 查找顺序与托管目录")
def test_macos_adb_resolution_prefers_existing_tools(monkeypatch, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    homebrew = tmp_path / "homebrew" / "bin" / "adb"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("ANDROID_HOME", raising=False)
    monkeypatch.delenv("ANDROID_SDK_ROOT", raising=False)
    monkeypatch.setattr(transport, "_MACOS_HOMEBREW_CANDIDATES", (homebrew,))
    monkeypatch.setattr(transport.shutil, "which", lambda _name: None)

    assert transport.managed_adb_directory() == home / "Library" / "Application Support" / "March7thAssistant" / "PlatformTools"

    cached = transport.managed_adb_directory() / "platform-tools-37.0.1-test" / "adb"
    pending = transport.managed_adb_directory() / ".download-test" / "platform-tools" / "adb"
    pending.parent.mkdir(parents=True)
    pending.touch()
    pending.chmod(0o755)
    with pytest.raises(transport.AdbError) as error:
        transport.resolve_adb_path()
    assert error.value.code == "adb_not_found"

    cached.parent.mkdir()
    cached.touch()
    # 未赋予可执行权限的托管文件不应被选中。
    with pytest.raises(transport.AdbError) as error:
        transport.resolve_adb_path()
    assert error.value.code == "adb_not_found"

    cached.chmod(0o755)
    assert transport.resolve_adb_path() == cached
    assert transport.resolve_adb_path(tmp_path / "missing" / "adb") == cached

    sdk = home / "Library" / "Android" / "sdk" / "platform-tools" / "adb"
    sdk.parent.mkdir(parents=True)
    sdk.touch()
    sdk.chmod(0o755)
    assert transport.resolve_adb_path() == sdk

    homebrew.parent.mkdir(parents=True)
    homebrew.touch()
    homebrew.chmod(0o755)
    assert transport.resolve_adb_path() == homebrew

    system_adb = tmp_path / "system" / "adb"
    monkeypatch.setattr(transport.shutil, "which", lambda _name: str(system_adb))
    assert transport.resolve_adb_path() == system_adb
    assert transport.resolve_adb_path(cached) == cached


def test_adb_uses_selected_executable_and_reports_server_restart(monkeypatch, tmp_path):
    executable = tmp_path / "custom-adb"
    executable.touch()
    monkeypatch.setattr(transport.shutil, "which", lambda *_: pytest.fail("PATH lookup"))
    assert transport.resolve_adb_path(executable) == executable
    commands = []

    def run(command, **options):
        commands.append(command)
        return CompletedProcess(command, 0, b"List of devices attached\n",
                                b"adb server version (41) doesn't match this client (40); killing...\n")

    monkeypatch.setattr(transport.subprocess, "run", run)
    with pytest.raises(transport.AdbError) as error:
        transport.list_adb_devices(executable)
    assert error.value.code == "adb_server_restarted"
    assert commands == [[str(executable), "devices", "-l"]]



@pytest.mark.parametrize("condition", ["hidden", "sdk_activity", "other_app", "other_display", "unknown_focus"])
def test_review_emulator_refuses_touch_without_game_foreground(adb, s1, condition):
    controller, fake = adb
    controller.cfg.adb_device_type = "emulator"
    fake.sdk = 34
    fake.display_size = "720x1280"
    fake.image = Image.new("RGB", (1280, 720))
    controller.start_game_process()
    assert controller.capture_frame()
    inputs = controller.get_input_handler()

    if condition == "hidden":
        s1.task_visible = False
    elif condition == "sdk_activity":
        s1.top_activity = f"{transport.GAME_PACKAGE}/com.miHoYo.sdk.platform.SdkActivity"
    elif condition == "other_app":
        fake.focus_output = ("Display: mDisplayId=0 rootTasks=3\n"
                             "mCurrentFocus=Window{abcdef u0 com.mumu.launcher/.Launcher}")
    elif condition == "other_display":
        fake.focus_output = (f"Display: mDisplayId=8 rootTasks=1\n"
                             f"mCurrentFocus=Window{{abcdef u0 {s1.top_activity}}}\n"
                             "Display: mDisplayId=0 rootTasks=3\nmCurrentFocus=null")
    else:
        fake.focus_output = ""

    assert inputs.mouse_click(38, 59) is False
    assert inputs.mouse_down(38, 59) is False
    assert inputs.mouse_drag(38, 59, 80, 110) is False
    assert controller.copy("SR8888") is False
    assert not {"tap", "touch", "swipe", "clipboard"}.intersection(request["cmd"] for request in s1.requests)


def test_review_emulator_releases_held_touch_after_backgrounding(adb, s1):
    controller, fake = adb
    controller.cfg.adb_device_type = "emulator"
    fake.sdk = 34
    fake.display_size = "720x1280"
    fake.image = Image.new("RGB", (1280, 720))
    controller.start_game_process()
    assert controller.capture_frame()
    inputs = controller.get_input_handler()
    assert inputs.mouse_down(38, 59)
    s1.task_visible = False
    assert inputs.mouse_move(100, 120) is False
    assert inputs.mouse_up()
    assert [request["action"] for request in s1.requests if request["cmd"] == "touch"] == ["down", "up"]


def test_review_adb_close_waits_for_owned_instance_before_reopening(adb):
    controller, fake = adb
    controller.connect()
    fake.exit_checks_remaining = 2

    controller.close()
    assert not fake.forwarding
    controller.connect()
    assert fake.exit_probes == 3
    assert fake.forwarding



@pytest.mark.parametrize("acknowledged", [True, False])
def test_review_adb_close_clears_forward_when_exit_cannot_be_confirmed(adb, s1, monkeypatch, acknowledged):
    from unittest.mock import Mock

    controller, fake = adb
    controller.connect()
    fake.exit_checks_remaining = 10
    if not acknowledged:
        s1.drop_command = "shutdown"
    monkeypatch.setattr(transport, "_SHUTDOWN_TIMEOUT_SECONDS", 0.05)
    warning = Mock()
    monkeypatch.setattr(transport.log, "warning", warning)

    controller.close()

    assert not fake.forwarding
    assert bool(fake.exit_probes) is acknowledged
    assert warning.called is acknowledged



@pytest.mark.parametrize(("sdk", "abis", "auto_focus"), [
    (32, "x86_64,arm64-v8a", True),
    (33, "x86_64", True),
    (32, "arm64-v8a", False),
])
def test_auto_uses_virtual_display_on_older_android(adb, s1, sdk, abis, auto_focus):
    controller, fake = adb
    controller.cfg.adb_serial = "127.0.0.1:16384"
    fake.sdk = sdk
    fake.abis = abis
    fake.display_size = "720x1280"

    assert controller.connect().device_type == "emulator"
    controller.start_game_process()

    assert controller.cfg.adb_device_type == "auto"
    assert controller.display_id == 42
    watchdog = next(r for r in s1.requests if r["cmd"] == "watchdog")
    assert watchdog["display_id"] == 42
    assert watchdog["auto_focus"] is auto_focus
    assert controller.capture_frame()
    assert controller.get_input_handler().mouse_click(38, 59)
    assert s1.requests[-1]["display_id"] == 42


@pytest.mark.parametrize("sdk", [32, 33])
def test_emulator_display_zero_requires_strict_android_dispatch(adb, s1, sdk):
    controller, fake = adb
    controller.cfg.adb_device_type = "emulator"
    fake.display_size = "720x1280"
    fake.sdk = sdk

    with pytest.raises(transport.AdbError) as raised:
        controller.start_game_process()

    assert raised.value.code == "emulator_input_unsupported"
    assert "adb_device_type: physical" in str(raised.value)
    assert not {"watchdog", "launch", "tap"}.intersection(r["cmd"] for r in s1.requests)


def test_older_s1_version_is_rejected_before_launch(adb, s1):
    controller, fake = adb
    controller.cfg.adb_device_type = "emulator"
    fake.sdk = 34
    fake.display_size = "720x1280"
    s1.version = "0.1.0"

    with pytest.raises(transport.AdbError) as raised:
        controller.start_game_process()

    assert raised.value.code == "service_version"
    assert fake.pushes == 2
    assert not fake.forwarding
    assert "launch" not in [r["cmd"] for r in s1.requests]


def test_target_mismatch_after_focus_check_does_not_replay_tap(adb, s1, monkeypatch):
    controller, fake = adb
    controller.cfg.adb_device_type = "emulator"
    fake.sdk = 34
    fake.display_size = "720x1280"
    fake.image = Image.new("RGB", (1280, 720))
    controller.start_game_process()
    assert controller.capture_frame()

    focused_window = fake.focused_window

    def switch_after_read(display_id):
        window = focused_window(display_id)
        s1.target_mismatch = True
        return window

    monkeypatch.setattr(fake, "focused_window", switch_after_read)
    with pytest.raises(transport.AdbError) as raised:
        controller.get_input_handler().mouse_click(38, 59)

    assert raised.value.code == "inject_failed"
    assert sum(r["cmd"] == "tap" for r in s1.requests) == 1


def test_fast_reconnect_retries_until_old_service_releases_lock(adb, s1, monkeypatch):
    controller, fake = adb
    controller.start_game_process()
    s1.drop_command = "frame"
    with pytest.raises(transport.AdbError) as raised:
        controller.capture_frame()
    assert raised.value.code == "disconnected"
    s1.drop_command = "shutdown"
    controller.close()
    assert not fake.forwarding

    s1.drop_command = None
    fake.busy_launches_remaining = 2
    monkeypatch.setattr(transport, "_BUSY_RETRY_SECONDS", 0.01)
    controller.start_game_process()

    assert fake.launch_attempts == 4
    assert fake.forwarding
    assert controller.capture_frame()


def test_busy_retry_is_bounded_and_never_takes_over_active_service(adb, s1, monkeypatch):
    controller, fake = adb
    fake.busy_launches_remaining = 100
    clock = SimpleNamespace(now=0.0)

    def sleep(seconds):
        clock.now += seconds

    monkeypatch.setattr(transport, "time", SimpleNamespace(monotonic=lambda: clock.now, sleep=sleep))

    with pytest.raises(transport.AdbError) as raised:
        controller.connect()

    assert raised.value.code == "service_busy"
    assert clock.now == pytest.approx(transport._BUSY_TIMEOUT_SECONDS)
    assert 1 < fake.launch_attempts < 100
    assert fake.pushes == 1
    assert not fake.forwarding
    assert s1.requests == []



@pytest.mark.parametrize(("abis", "auto_focus"), [("x86_64,arm64-v8a", True), ("arm64-v8a", False)])
def test_virtual_display_focus_distinguishes_mumu_from_forwarded_phone(adb, s1, abis, auto_focus):
    controller, fake = adb
    controller.cfg.adb_serial = "127.0.0.1:16384"
    controller.cfg.adb_device_type = "physical"
    fake.sdk = 32
    fake.abis = abis

    controller.start_game_process()

    watchdog = next(r for r in s1.requests if r["cmd"] == "watchdog")
    assert watchdog["display_id"] == 42
    assert watchdog["auto_focus"] is auto_focus


def test_send_input_wakes_asleep_device_and_discards_stale_coordinates(adb, s1):
    controller, fake = adb
    fake.sdk = 34
    s1.features = ["frame_after_ns", "auto_wake"]
    controller.start_game_process()
    assert controller.capture_frame()
    old_seq = controller.frame_sequence

    # 息屏事件到达后调用 send_input：应先唤醒，且不把旧坐标发给游戏，并推进 _min_seq
    s1.interactive = False
    s1.event("device_state", interactive=False, keyguard_locked=True)
    controller._last_event_poll = 0.0
    assert controller.send_input("tap", x=100, y=200) is False
    assert [r["cmd"] for r in s1.requests if r["cmd"] in ("wake", "tap")] == ["wake"]
    assert controller._min_seq >= old_seq + 1
    assert controller._interactive is True

    # 竞态场景：send_input 期间刚熄屏返回 device_asleep，应唤醒并同样返回 False 不复用旧坐标
    s1.tap_asleep_once = True
    assert controller.send_input("tap", x=100, y=200) is False
    assert [r["cmd"] for r in s1.requests if r["cmd"] == "wake"].__len__() == 2
    assert sum(r["cmd"] == "tap" for r in s1.requests) == 1


def test_capture_frame_wakes_asleep_device_before_capturing_fresh_frame(adb, s1):
    controller, fake = adb
    fake.sdk = 34
    s1.features = ["frame_after_ns", "auto_wake"]
    controller.start_game_process()
    assert controller.capture_frame()
    old_seq = controller.frame_sequence

    s1.interactive = False
    s1.event("device_state", interactive=False, keyguard_locked=True)
    controller._last_event_poll = 0.0

    # 唤醒后未产出新帧时不复用旧黑帧
    assert controller.capture_frame() is False
    assert any(r["cmd"] == "wake" for r in s1.requests)
    assert controller._min_seq >= old_seq + 1

    # 唤醒后产出新帧，取到新帧
    s1.sequence = old_seq + 1
    s1.image_ns += 100
    assert controller.capture_frame()
    assert controller.frame_sequence == old_seq + 1


def test_auto_wake_failure_tripped_and_stop_exit_immediately(adb, s1, monkeypatch):
    controller, fake = adb
    fake.sdk = 34
    s1.features = ["frame_after_ns", "auto_wake"]
    controller.start_game_process()

    # 唤醒失败立即抛 device_asleep
    s1.interactive = False
    s1.wake_succeeds = False
    s1.event("device_state", interactive=False, keyguard_locked=False)
    controller._last_event_poll = 0.0
    with pytest.raises(transport.AdbError) as raised:
        controller.capture_frame()
    assert raised.value.code == "device_asleep"

    # 收到 device_wake(tripped=True) 后直接熔断不再发 wake 命令
    s1.wake_succeeds = True
    s1.event("device_wake", tripped=True, interactive_after=False)
    controller._last_event_poll = 0.0
    wake_count = sum(r["cmd"] == "wake" for r in s1.requests)
    with pytest.raises(transport.AdbError) as raised2:
        controller.send_input("tap", x=10, y=20)
    assert raised2.value.code == "device_asleep"
    assert sum(r["cmd"] == "wake" for r in s1.requests) == wake_count

    # 用户停止（RunStopRequested）在唤醒前立即中断
    controller._wake_tripped = False
    controller._interactive = False
    monkeypatch.setattr(backend.pause_ctl, "check_stop", Mock(side_effect=RunStopRequested("stop")))
    with pytest.raises(RunStopRequested):
        controller.capture_frame()


def test_auto_wake_reports_keyguard_locked_on_older_android(adb, s1):
    controller, fake = adb
    fake.sdk = 31  # Android 12 虚拟屏无法绕过锁屏
    s1.features = ["frame_after_ns", "auto_wake"]
    s1.keyguard_locked = True
    controller.start_game_process()

    s1.interactive = False
    s1.event("device_state", interactive=False, keyguard_locked=True)
    controller._last_event_poll = 0.0
    with pytest.raises(transport.AdbError) as raised:
        controller.capture_frame()
    assert raised.value.code == "keyguard_locked"


def test_legacy_service_without_auto_wake_feature_never_sends_wake(adb, s1):
    controller, fake = adb
    fake.sdk = 34
    s1.features = ["frame_after_ns"]  # 不含 auto_wake
    controller.start_game_process()

    s1.interactive = False
    s1.event("device_state", interactive=False, keyguard_locked=False)
    controller._last_event_poll = 0.0
    assert controller.capture_frame()
    assert not any(r["cmd"] == "wake" for r in s1.requests)

    s1.tap_asleep_once = True
    with pytest.raises(transport.AdbError) as raised:
        controller.send_input("tap", x=10, y=20)
    assert raised.value.code == "device_asleep"
    assert not any(r["cmd"] == "wake" for r in s1.requests)


def test_service_client_drains_buffered_reply_after_freeze_without_closing(monkeypatch):
    from threading import Event

    replied = Event()

    class SignalingHandler(Handler):
        def handle(self):
            with self.request.makefile("rb") as reader:
                while prefix := reader.read(8):
                    header_len, payload_len = struct.unpack(">II", prefix)
                    request = json.loads(reader.read(header_len))
                    self.server.requests.append(request)
                    fields, payload = self.server.reply(request)
                    header = json.dumps(dict(id=request["id"], ok="error" not in fields, **fields)).encode()
                    self.request.sendall(struct.pack(">II", len(header), len(payload)) + header + payload)
                    if request["cmd"] == "status":
                        replied.set()

    with FakeS1() as server:
        server.RequestHandlerClass = SignalingHandler
        thread = Thread(target=lambda: server.serve_forever(poll_interval=0.01), daemon=True)
        thread.start()
        client = None
        try:
            client = transport.ServiceClient(server.server_address[1], server.token)
            # 模拟客户端在等待 status 回包时被系统冻结 288 秒，期间服务端已把完整响应写入回环缓冲。
            mono = 100.0
            wall = 1000.0
            real_recv_into = client._socket.recv_into
            jumped = False

            class JumpingSocket:
                def __init__(self, inner):
                    self._inner = inner

                def __getattr__(self, name):
                    return getattr(self._inner, name)

                def recv_into(self, buffer, *args, **kwargs):
                    nonlocal mono, wall, jumped
                    if not jumped:
                        assert replied.wait(timeout=2)
                        count = real_recv_into(buffer, *args, **kwargs)
                        jumped = True
                        mono += 288.0
                        wall += 288.0
                        return count
                    return real_recv_into(buffer, *args, **kwargs)

            client._socket = JumpingSocket(client._socket)
            monkeypatch.setattr(transport.time, "monotonic", lambda: mono)
            monkeypatch.setattr(transport.time, "time", lambda: wall)

            response, payload = client.request("status", timeout=7)
            assert response["ok"] is True
            assert payload == b""
            assert not client.closed

            # 连接仍保持健康，可继续完成后续请求。
            replied.clear()
            again, _ = client.request("status", timeout=7)
            assert again["ok"] is True
        finally:
            if client is not None:
                client.close()
            server.shutdown()
            thread.join(timeout=2)


def test_service_client_timeout_includes_dual_clock_timing_and_closed_reason(s1, monkeypatch):
    import socket

    s1_sock, peer_sock = socket.socketpair()
    try:
        client = object.__new__(transport.ServiceClient)
        client._id = 0
        client._disconnect_reason = None
        client._socket = s1_sock

        # 场景 1：超过 deadline 且内核缓冲区无数据 -> 立即非阻塞超时，并附带双时钟耗时。
        mono_values = iter([10.0, 298.0, 298.0])
        wall_values = iter([1000.0, 1288.0])
        monkeypatch.setattr(transport.time, "monotonic", lambda: next(mono_values))
        monkeypatch.setattr(transport.time, "time", lambda: next(wall_values))

        with pytest.raises(transport.AdbError) as first_error:
            client.request("mute", timeout=7, package="com.miHoYo.hkrpg", on=True)
        assert first_error.value.code == "disconnected"
        message = str(first_error.value)
        assert "mute/receive" in message
        assert "deadline exceeded" in message
        assert "timeout=7.0s, mono=288.0s, wall=288.0s" in message
        assert client.closed

        # 场景 2：连接已关闭后再次请求不再报 Bad file descriptor，而是保留原始断连原因。
        with pytest.raises(transport.AdbError) as second_error:
            client.request("watchdog", package="com.miHoYo.hkrpg")
        assert second_error.value.code == "disconnected"
        second_message = str(second_error.value)
        assert "watchdog/closed" in second_message
        assert "mute/receive" in second_message
        assert "Bad file descriptor" not in second_message
    finally:
        s1_sock.close()
        peer_sock.close()


def test_service_client_recv_timeout_reports_dual_clock_timing(monkeypatch):
    import socket

    s1_sock, peer_sock = socket.socketpair()
    try:
        client = object.__new__(transport.ServiceClient)
        client._id = 0
        client._disconnect_reason = None
        client._socket = s1_sock

        mono_values = iter([10.0, 10.0, 10.1])
        wall_values = iter([1000.0, 1288.0])
        monkeypatch.setattr(transport.time, "monotonic", lambda: next(mono_values))
        monkeypatch.setattr(transport.time, "time", lambda: next(wall_values))

        with pytest.raises(transport.AdbError) as raised:
            client.request("mute", timeout=0.05)
        assert raised.value.code == "disconnected"
        message = str(raised.value)
        assert "mute/receive" in message
        assert "timed out" in message
        assert "timeout=0.1s, mono=0.1s, wall=288.0s" in message
    finally:
        s1_sock.close()
        peer_sock.close()


def _reply_late(sock, *, prefix_delay, rest_delay):
    """读一个请求，按给定的延迟分两段写回：先 8 字节长度前缀，再头和负载。"""
    import time

    with sock.makefile("rb") as reader:
        header_len, _ = struct.unpack(">II", reader.read(8))
        request = json.loads(reader.read(header_len))
    header = json.dumps({"id": request["id"], "ok": True}).encode()
    payload = b"frame"
    time.sleep(prefix_delay)
    sock.sendall(struct.pack(">II", len(header), len(payload)))
    time.sleep(rest_delay)
    sock.sendall(header + payload)


def _bare_service_client(sock, grace):
    client = object.__new__(transport.ServiceClient)
    client._id = 0
    client._disconnect_reason = None
    client._socket = sock
    client.late_reply_grace = grace
    return client


@pytest.mark.parametrize("prefix_delay, rest_delay", [(0.5, 0.0), (0.0, 0.5)])
def test_service_client_reads_a_late_reply_within_the_grace(monkeypatch, prefix_delay, rest_delay):
    import socket

    client_sock, service_sock = socket.socketpair()
    warnings = []
    monkeypatch.setattr(transport.log, "warning", warnings.append)
    responder = Thread(target=_reply_late, args=(service_sock,),
                       kwargs={"prefix_delay": prefix_delay, "rest_delay": rest_delay}, daemon=True)
    try:
        responder.start()
        # 整个回包或回了一半之后，过了 0.2 秒的时限才到：同一个请求接着读完，不拆连接、不重发。
        client = _bare_service_client(client_sock, grace=3.0)
        header, payload = client.request("frame", timeout=0.2)
        assert header["ok"] is True
        assert payload == b"frame"
        assert not client.closed
        assert len(warnings) == 1
        assert "frame 超过时限才回包" in warnings[0]
        assert "timeout=0.2s+3.0s" in warnings[0]
    finally:
        responder.join(timeout=3)
        client_sock.close()
        service_sock.close()


def test_service_client_gives_up_when_the_grace_runs_out():
    import socket
    import time

    client_sock, service_sock = socket.socketpair()
    try:
        client = _bare_service_client(client_sock, grace=0.3)
        started = time.monotonic()
        with pytest.raises(transport.AdbError) as raised:
            client.request("events", timeout=0.1)
        elapsed = time.monotonic() - started
        assert raised.value.code == "disconnected"
        message = str(raised.value)
        assert "events/receive" in message
        assert "timeout=0.1s+0.3s" in message
        assert client.closed
        # 多等的时间有上限。
        assert 0.3 <= elapsed < 2.5
    finally:
        client_sock.close()
        service_sock.close()


def test_service_client_does_not_wait_past_the_deadline_by_default(monkeypatch):
    import socket

    client_sock, service_sock = socket.socketpair()
    try:
        client = object.__new__(transport.ServiceClient)
        client._id = 0
        client._disconnect_reason = None
        client._socket = client_sock
        assert client.late_reply_grace == 0
        with pytest.raises(transport.AdbError) as raised:
            client.request("events", timeout=0.1)
        assert "timeout=0.1s," in str(raised.value)
    finally:
        client_sock.close()
        service_sock.close()


def test_capture_virtual_discards_stale_frame_after_overdue_freeze(adb, s1, monkeypatch):
    controller, _ = adb
    controller.start_game_process()
    now = 50.0
    monkeypatch.setattr(backend.time, "monotonic", lambda: now)
    original_call = controller._call
    stalled_once = True

    def call_with_freeze(cmd, **params):
        nonlocal now, stalled_once
        result = original_call(cmd, **params)
        if cmd == "frame" and stalled_once:
            stalled_once = False
            now += 12.0
        return result

    monkeypatch.setattr(controller, "_call", call_with_freeze)
    # 首次取帧跨越 rpc_timeout（冻结后排空读回旧帧）：丢弃旧帧，连接保持可用。
    assert controller.capture_frame() is False
    assert controller.frame_sequence == 0

    # 下一轮恢复正常时取到最新帧。
    captured = controller.capture_frame()
    assert captured
    assert controller.frame_sequence == s1.sequence


@pytest.mark.parametrize("with_new_pid", [True, False])
def test_startup_old_pid_exit_does_not_fail_when_same_batch_reaches_target_display(adb, s1, with_new_pid):
    """还原 Y2PM-BKRF（含新 PID）与 73DY-SHEB（无新 PID 但目标虚拟屏已有任务）。"""
    controller, _ = adb
    controller.prepare_display()
    s1.events.clear()
    s1.event("watchdog_started", pid=11389, task=None, interactive=True, keyguard_locked=False)
    s1.event("game_exited", pid=11389)
    if with_new_pid:
        s1.event("game_started", pid=20028)
    s1.event("task_display_changed", **{"from": None, "to": s1.display_id, "task_id": 687})

    controller._startup = backend._GameStartup()
    controller._watching = True
    controller._poll_events(force=True)

    assert controller._failure is None
    assert controller._game_display_id == s1.display_id
    assert controller._startup.saw_task is True
    assert controller._startup.saw_target_task is True
    if with_new_pid:
        assert controller._game_pid == 20028


def test_startup_initial_pid_exit_split_across_batches_recovers_on_next_poll_or_relaunches(adb, s1):
    """初始预存旧进程退后与新进程/任务分属相邻两批事件时，不立即误杀，继续或按有界补启处理。"""
    controller, _ = adb
    controller.prepare_display()
    s1.events.clear()
    s1.event("watchdog_started", pid=5655, task=None, interactive=True, keyguard_locked=False)
    s1.event("game_exited", pid=5655)

    controller._startup = backend._GameStartup()
    controller._watching = True
    controller._poll_events(force=True)
    assert controller._failure is None
    assert controller._startup.pending_initial_exit is True

    # 下一批事件到达新 PID 与目标屏任务：恢复继续。
    s1.event("game_started", pid=9001)
    s1.event("task_display_changed", **{"from": None, "to": s1.display_id, "task_id": 700})
    controller._poll_events(force=True)
    assert controller._failure is None
    assert controller._startup.pending_initial_exit is False
    assert controller._startup.saw_target_task is True
    assert controller._game_pid == 9001


def test_startup_fresh_pid_exit_without_task_or_replacement_fails_fast(adb, s1):
    """冷启动新进程在建出任何任务前就真实退出且无替代进程时，必须立即失败。"""
    controller, _ = adb
    controller.prepare_display()
    s1.events.clear()
    s1.event("watchdog_started", pid=-1, task=None, interactive=True, keyguard_locked=False)
    s1.event("game_started", pid=30001)
    s1.event("game_exited", pid=30001)

    controller._startup = backend._GameStartup()
    controller._watching = True
    with pytest.raises(transport.AdbError) as raised:
        controller._poll_events(force=True)
    assert raised.value.code == "game_exited"


def test_runtime_game_pid_rebound_updates_pid_without_failing(adb, s1):
    """看门狗确认跟错后台同名进程并平滑重绑时，运行期不中断任务。"""
    controller, _ = adb
    controller.start_game_process()
    s1.event("game_pid_rebound", from_pid=21553, to_pid=25178, reason="window_session_active")
    controller._last_event_poll = 0
    controller._poll_events(force=True)
    assert controller._failure is None
    assert controller._game_pid == 25178


def test_move_back_crash_breaker_reports_game_exited_with_primary_pull_message(adb, s1):
    """回迁触发游戏跨屏重启后，熔断事件以 game_exited 与明确文案中止，不继续死循环。"""
    controller, _ = adb
    controller.start_game_process()
    s1.event("move_back_failed", reason="game_exited_after_move_back", final=True, pulled_to_primary=True)
    controller._last_event_poll = 0
    with pytest.raises(transport.AdbError) as raised:
        controller._poll_events(force=True)
    assert raised.value.code == "game_exited"
    assert "主屏" in str(raised.value)


@pytest.mark.parametrize("relaunch_recovers", [True, False])
def test_stale_hidden_off_display_task_relaunches_once_then_fails_clearly(monkeypatch, relaunch_recovers):
    """复现 MWH0-Z1G9：错误屏幕不可见且无 top_activity 的空壳任务，补启一次；仍异常则明确报 game_stuck_off_display。"""
    from module.game import adb_frame_health

    now = [100.0]
    clock = SimpleNamespace(monotonic=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s))
    monkeypatch.setattr(backend, "time", clock)
    monkeypatch.setattr(adb_frame_health, "time", clock)

    relaunch_calls = []
    evidence_calls = []
    state = {"display_id": 0, "visible": False, "top_activity": None, "black": True, "seq": 6}

    class FakeHiddenSession:
        def __init__(self):
            self.client = SimpleNamespace(hello={
                "version": "0.1.1",
                "features": ["frame_after_ns", "startup_snapshot", "display_focus_recovery", "stale_hidden_task_recovery"],
            })

        def request(self, cmd, **params):
            if cmd == "events":
                device_ms = int(now[0] * 1000)
                return {
                    "events": [],
                    "event_seq": 1,
                    "startup": {
                        "device_ms": device_ms,
                        "display_id": 6,
                        "frame": {"seq": state["seq"], "age_ms": 2000, "capturing": True, "black": state["black"]},
                        "watchdog": {
                            "target_display_id": 6,
                            "pid": 11586,
                            "interactive": True,
                            "keyguard_locked": False,
                            "sdk_window": None,
                            "task_checked_ms": device_ms - 100,
                            "task": {
                                "stack_id": 39,
                                "task_id": 39,
                                "display_id": state["display_id"],
                                "visible": state["visible"],
                                "top_activity": state["top_activity"],
                            },
                        },
                    },
                }, b""
            if cmd == "launch_if_missing":
                relaunch_calls.append(params)
                assert params.get("allow_stale_hidden_task") is True
                if relaunch_recovers:
                    state.update(display_id=6, visible=True, top_activity=f"{transport.GAME_PACKAGE}/.Main", black=False, seq=20)
                return {"launched": True, "seq": 10}, b""
            if cmd == "startup_evidence":
                evidence_calls.append(params)
                return {"game_layers": {}}, b""
            raise AssertionError((cmd, params))

    cfg = SimpleNamespace(control_backend="adb", ui_profile="touch_720", adb_tap_ms=50, adb_game_client="cn")
    controller = backend.AdbGameController(cfg)
    controller.attach_virtual_session(
        transport.AdbEnvironment(None, transport.AdbDevice("test", "device", "MatePad"), 31, "12", "physical", (1600, 2560), True),
        FakeHiddenSession(),
    )
    controller._display_id = 6
    controller._game_display_id = 0
    controller._watching = True
    controller._startup = backend._GameStartup(saw_task=True)
    health = adb_frame_health.VirtualFrameHealth()

    deadline = now[0] + 120.0
    if relaunch_recovers:
        for _ in range(10):
            health.check(controller, False, now[0], deadline, startup=True)
            now[0] += 3.5
        assert len(relaunch_calls) == 1
        assert evidence_calls == []
        assert health.stale_hidden_since is None
    else:
        with pytest.raises(transport.AdbError) as raised:
            for _ in range(30):
                health.check(controller, False, now[0], deadline, startup=True)
                now[0] += 3.5
        assert raised.value.code == "game_stuck_off_display"
        assert len(relaunch_calls) == 1
        assert len(evidence_calls) == 1


def test_detach_virtual_session_allows_next_account_to_attach_same_display():
    """多账号沿用会话：松开旧会话引用后，控制器能重新接管下一轮的虚拟屏连接。"""
    from module.game import adb as backend, adb_transport as transport

    cfg = SimpleNamespace(control_backend="adb", ui_profile="touch_720", adb_tap_ms=50, adb_game_client="cn")
    controller = backend.AdbGameController(cfg)
    environment = transport.AdbEnvironment(
        None, transport.AdbDevice("test", "device", "Redmi"), 31, "12", "physical", (1600, 2560), True)
    first, second = SimpleNamespace(name="first"), SimpleNamespace(name="second")

    controller.attach_virtual_session(environment, first)
    with pytest.raises(RuntimeError, match="无法接管 Android 虚拟屏会话"):
        controller.attach_virtual_session(environment, second)
    controller.detach_virtual_session()
    controller.attach_virtual_session(environment, second)

    assert controller._service is second
    assert controller._display_id is None and controller._watching is False


def test_detach_virtual_session_keeps_device_event_cursors():
    """设备端 eventLog/帧序号跨会话保留，松开控制器时不能把游标归零，否则下一轮重放历史事件。"""
    from module.game import adb as backend, adb_transport as transport

    sent = []

    class FakeSession:
        client = SimpleNamespace(hello={"version": "0.1.1", "features": []})

        def request(self, cmd, **params):
            sent.append((cmd, params))
            if cmd == "events":
                return {"events": [], "event_seq": 42}, b""
            return {"seq": 1, "launched": True}, b""

    cfg = SimpleNamespace(control_backend="adb", ui_profile="touch_720", adb_tap_ms=50, adb_game_client="cn")
    controller = backend.AdbGameController(cfg)
    environment = transport.AdbEnvironment(
        None, transport.AdbDevice("test", "device", "Redmi"), 31, "12", "physical", (1600, 2560), True)
    session, next_session = FakeSession(), FakeSession()

    controller.attach_virtual_session(environment, session)
    controller._event_seq = 42
    controller._frame_seq = 99
    controller._min_seq = 100
    controller._watching = True
    controller._poll_events(force=True)
    controller.detach_virtual_session()

    assert controller._event_seq == 42
    assert controller._frame_seq == 99
    assert controller._min_seq == 100
    controller.attach_virtual_session(environment, next_session)
    controller._watching = True
    controller._poll_events(force=True)
    assert [p for c, p in sent if c == "events"][-1]["after"] == 42


def test_capture_error_frame_bypasses_business_failure_with_allow_stale():
    from module.game import adb as backend, adb_transport as transport

    frame_requests = []
    live_pixels = Image.new("RGB", (1280, 720), (12, 34, 56)).tobytes()

    class LiveSession:
        client = SimpleNamespace(hello={"version": "0.1.1", "features": ["sdk_virtual_manual_timeout"]})

        def request(self, cmd, **params):
            frame_requests.append((cmd, params))
            assert cmd == "frame"
            assert params.get("allow_stale") is True
            assert params.get("min_seq") == 0
            assert "after_ns" not in params
            return {
                "seq": 5, "display_id": 6, "crop": params["crop"],
                "encoding": "rgb", "stale": True,
            }, live_pixels

    cfg = SimpleNamespace(control_backend="adb", ui_profile="touch_720", adb_tap_ms=50, adb_game_client="cn")
    controller = backend.AdbGameController(cfg)
    controller.attach_virtual_session(
        transport.AdbEnvironment(None, transport.AdbDevice("test", "device", "Redmi"), 35, "15", "physical", (1080, 2400), True),
        LiveSession(),
    )
    controller._display_id = 6
    controller._frame_seq = 5
    controller._input_ns = 999999
    controller._failure = transport.AdbError("manual_action_required", "游戏需要手动登录")

    captured = controller.capture_error_frame(timeout=2.0)
    assert captured and captured[0].size == (1280, 720)
    assert captured[0].getpixel((10, 10)) == (12, 34, 56)
    assert len(frame_requests) == 1

    # 传输已断连时仍直接返回 False，不强行发包。
    controller._failure = transport.AdbError("disconnected", "连接已断开")
    assert controller.capture_error_frame(timeout=2.0) is False
    assert len(frame_requests) == 1


def test_start_game_process_passes_virtual_manual_timeout_when_supported():
    from module.game import adb as backend, adb_transport as transport

    sent = []

    class FakeSession:
        client = SimpleNamespace(hello={
            "version": "0.1.1",
            "features": ["display_focus_recovery", "sdk_virtual_manual_timeout"],
        })

        def request(self, cmd, **params):
            sent.append((cmd, params))
            if cmd == "create_display":
                return {"display_id": 7}, b""
            if cmd == "events":
                return {"events": [], "event_seq": 1}, b""
            return {"seq": 1, "launched": True}, b""

    cfg = SimpleNamespace(control_backend="adb", ui_profile="touch_720", adb_tap_ms=50, adb_game_client="cn")
    controller = backend.AdbGameController(cfg)
    controller.attach_virtual_session(
        transport.AdbEnvironment(None, transport.AdbDevice("test", "device", "OnePlus"), 35, "15", "physical", (1080, 2400), True),
        FakeSession(),
    )
    assert controller.start_game_process(recover_startup=True) is True
    watchdog_calls = [p for c, p in sent if c == "watchdog"]
    assert len(watchdog_calls) == 1
    assert watchdog_calls[0]["virtual_manual_timeout_ms"] == 60000


def test_stop_game_keep_session_relaunch_without_adb_binary(monkeypatch):
    from module.game import adb as backend, adb_transport as transport

    sent = []

    class FakeSession:
        client = SimpleNamespace(hello={"version": "0.1.1", "features": ["display_focus_recovery"]})

        def request(self, cmd, **params):
            sent.append((cmd, params))
            if cmd == "events":
                return {"events": [], "event_seq": 1}, b""
            return {"seq": 1, "launched": True}, b""

    cfg = SimpleNamespace(control_backend="adb", ui_profile="touch_720", adb_tap_ms=50, adb_game_client="cn")
    controller = backend.AdbGameController(cfg)
    controller.attach_virtual_session(
        transport.AdbEnvironment(None, transport.AdbDevice("test", "device", "Redmi"), 37, "17", "physical", (1220, 2712), True),
        FakeSession(),
    )
    controller._display_id = 102
    controller._watching = True
    controller._startup = backend._GameStartup(saw_task=True)
    # Android 上没有桌面 adb 可执行文件；一旦触发重连就会报 adb_not_found。
    def no_adb(_path=None):
        raise transport.AdbError("adb_not_found", "未找到 adb")

    monkeypatch.setattr(backend, "resolve_adb_path", no_adb)

    assert controller.stop_game(keep_session=True) is True
    assert controller._service is not None
    assert controller._display_id == 102
    assert controller._watching is False
    assert controller._startup is None
    assert controller.start_game_process(recover_startup=True) is True
    commands = [cmd for cmd, _ in sent]
    assert commands.count("stop_app") == 1
    assert commands.count("watchdog") == 1
    assert commands.count("launch") == 1
