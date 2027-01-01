"""module.game.linux 的 Linux 后端测试：进程匹配、窗口截图、控制器与截图接入。

全部使用替身，不访问真实游戏与窗口管理器。
"""
import os
import socket
import struct
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import module.game.linux as linux
from utils import x11


class FakeProc:
    """psutil.Process 替身。"""

    def __init__(self, pid, name=None, cmdline=(), exe=None, username="Player", display=None):
        self.pid = pid
        self.info = {"pid": pid, "name": name, "username": username}
        self._cmdline = list(cmdline)
        self._exe = exe
        self._display = display
        self.terminated = 0
        self.killed = 0

    def cmdline(self):
        return list(self._cmdline)

    def exe(self):
        if self._exe is None:
            raise OSError("no exe")
        return self._exe

    def environ(self):
        if self._display is None:
            raise OSError("no environ")
        return {"DISPLAY": self._display}

    def terminate(self):
        self.terminated += 1

    def wait(self, timeout=None):
        return 0

    def kill(self):
        self.killed += 1


class FakeImageResult:
    def __init__(self, data):
        self.data = data


def make_game_window(xid=99, client_width=1920, client_height=1080, **kwargs):
    return linux.GameWindow(
        xid=xid,
        pid=kwargs.pop("pid", None),
        title=kwargs.pop("title", "崩坏：星穹铁道"),
        left=kwargs.pop("left", 0),
        top=kwargs.pop("top", 0),
        width=kwargs.pop("width", client_width),
        height=kwargs.pop("height", client_height),
        client_width=client_width,
        client_height=client_height,
    )


def _make_xauthority(entries):
    chunks = []
    for family, addr, number, name, data in entries:
        chunks.append(struct.pack(">H", family))
        for value in (addr, number, name, data):
            chunks.append(struct.pack(">H", len(value)))
            chunks.append(value)
    return b"".join(chunks)


def _local_auth(number, cookie=b"cookie"):
    return (256, socket.gethostname().encode(), number, b"MIT-MAGIC-COOKIE-1", cookie)


def test_xauthority_fallback_creates_runtime_file(tmp_path, monkeypatch):
    home = tmp_path / "home"
    runtime = tmp_path / "run"
    home.mkdir()
    runtime.mkdir()
    monkeypatch.delenv("XAUTHORITY", raising=False)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))

    x11.ensure_xauthority_file()

    path = os.environ["XAUTHORITY"]
    assert os.path.isfile(path)
    assert os.path.getsize(path) == 0


def test_xauthority_uses_home_file_when_env_is_stale(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    default = home / ".Xauthority"
    default.write_bytes(_make_xauthority([_local_auth(b"1")]))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XAUTHORITY", str(tmp_path / "missing"))
    monkeypatch.setenv("DISPLAY", ":1")

    x11.ensure_xauthority_file()

    assert os.environ["XAUTHORITY"] == str(default)


def test_xauthority_normalizes_gnome_empty_display_number(tmp_path, monkeypatch):
    source = tmp_path / ".mutter-Xwaylandauth.test"
    host = socket.gethostname().encode()
    source.write_bytes(_make_xauthority([
        _local_auth(b""),
        (65535, host, b"", b"MIT-MAGIC-COOKIE-1", b"cookie"),
    ]))
    home = tmp_path / "home"
    runtime = tmp_path / "run"
    home.mkdir()
    runtime.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
    monkeypatch.setenv("XAUTHORITY", str(source))
    monkeypatch.setenv("DISPLAY", ":3")

    x11.ensure_xauthority_file()

    path = os.environ["XAUTHORITY"]
    assert path != str(source)
    assert _local_auth(b"3") in x11._read_auth_entries(path)


def test_xauthority_discovers_gnome_mutter_file(tmp_path, monkeypatch):
    runtime = tmp_path / "run"
    runtime.mkdir()
    source = runtime / ".mutter-Xwaylandauth.test"
    source.write_bytes(_make_xauthority([_local_auth(b"")]))
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.delenv("XAUTHORITY", raising=False)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
    monkeypatch.setenv("DISPLAY", ":4")

    x11.ensure_xauthority_file()

    path = os.environ["XAUTHORITY"]
    assert path != str(source)
    assert _local_auth(b"4") in x11._read_auth_entries(path)


# ---------------------------------------------------------------------------
# 进程识别
# ---------------------------------------------------------------------------

def test_stems_of_variants():
    assert linux.stems_of("StarRail") == frozenset({"starrail", "starrail.exe"})
    assert linux.stems_of("StarRail.exe") == frozenset({"starrail"})
    assert linux.stems_of("  Starrail.EXE  ") == frozenset({"starrail"})
    assert linux.stems_of("") == frozenset()
    assert linux.stems_of(None) == frozenset()


def test_basename_stem_handles_wine_and_flatpak_paths():
    assert linux._basename_stem("C:\\Program Files\\Star Rail\\StarRail.exe") == "starrail"
    assert linux._basename_stem("/home/u/.flatpak/app/StarRail.exe") == "starrail"
    assert linux._basename_stem("YuanShen") == "yuanshen"
    assert linux._basename_stem(None) == ""


@pytest.mark.parametrize("proc,expected", [
    (FakeProc(1, name="starrail"), True),                          # comm 截断命中
    (FakeProc(2, name=None, cmdline=("wine", "C:\\StarRail.exe")), True),   # 命令行命中
    (FakeProc(3, exe="/opt/game/StarRail.exe"), True),             # 可执行文件命中
    (FakeProc(4, name="starrailx"), False),                        # 不误伤子串
    (FakeProc(5, name=None, cmdline=("wine", "other.exe")), False),
    (FakeProc(6, name=None, cmdline=("python", "StarRail")), False),
    (FakeProc(7, name="cp", cmdline=("cp", "/games/StarRail.exe", "/tmp/check")), False),
    (FakeProc(8, name="sha256sum", cmdline=("sha256sum", "/games/StarRail.exe")), False),
    (FakeProc(9, name=None, cmdline=("wine", "notepad.exe", "StarRail.exe")), False),
    (FakeProc(10, name=None, cmdline=("wine", "cmd.exe", "/c", "certutil", "-hashfile", "StarRail.exe")), False),
    (FakeProc(11, name=None, cmdline=("wine", "--debugmsg", "warn", "C:\\StarRail.exe")), True),
    (FakeProc(12, name=None, cmdline=("wine", "--", "StarRail.exe")), True),
    (FakeProc(13, name="wine", exe="/usr/bin/wine", cmdline=("helper.exe", "StarRail.exe")), False),
    (FakeProc(14, name="wine", exe="/usr/bin/wine", cmdline=(r"C:\Games\StarRail.exe", "-screen")), True),
])
def test_process_matches(proc, expected):
    assert linux.process_matches(proc, linux.stems_of("StarRail")) is expected


def test_find_game_processes_matches_any_source(monkeypatch):
    import getpass
    import psutil
    procs = [
        FakeProc(1, name="starrail"),
        FakeProc(2, name="other"),
        FakeProc(3, name=None, cmdline=("wine", "x/StarRail.exe")),
    ]
    monkeypatch.setattr(getpass, "getuser", lambda: "Player")
    monkeypatch.setattr(psutil, "process_iter", lambda attrs=None: iter(procs))
    assert [proc.pid for proc in linux.find_game_processes("StarRail")] == [1, 3]
    assert linux.process_running("StarRail") is True
    assert linux.process_running("") is False


def test_find_game_processes_ignores_other_users(monkeypatch):
    import getpass
    import psutil
    procs = [
        FakeProc(1, name="starrail", username="Player"),
        FakeProc(2, name="starrail", username="Other"),
        FakeProc(3, name="starrail", username="PC\\Player"),     # 域格式仍属当前用户
    ]
    monkeypatch.setattr(getpass, "getuser", lambda: "Player")
    monkeypatch.setattr(psutil, "process_iter", lambda attrs=None: iter(procs))
    assert [proc.pid for proc in linux.find_game_processes("StarRail")] == [1, 3]


def test_find_game_processes_ignores_other_display(monkeypatch):
    import getpass
    import psutil
    monkeypatch.setenv("DISPLAY", ":0")
    procs = [
        FakeProc(1, name="starrail", display=":0"),
        FakeProc(2, name="starrail", display=":1"),
    ]
    monkeypatch.setattr(getpass, "getuser", lambda: "Player")
    monkeypatch.setattr(psutil, "process_iter", lambda attrs=None: iter(procs))
    assert [proc.pid for proc in linux.find_game_processes("StarRail")] == [1]


def test_find_game_processes_normalizes_display_screen(monkeypatch):
    import getpass
    import psutil
    monkeypatch.setenv("DISPLAY", ":0")
    procs = [
        FakeProc(1, name="starrail", display=":0.0"),
        FakeProc(2, name="starrail", display=":0.1"),
    ]
    monkeypatch.setattr(getpass, "getuser", lambda: "Player")
    monkeypatch.setattr(psutil, "process_iter", lambda attrs=None: iter(procs))
    assert [proc.pid for proc in linux.find_game_processes("StarRail")] == [1]


def test_terminate_ignores_process_that_only_mentions_game(monkeypatch, tmp_path):
    import getpass
    import psutil
    game = str(tmp_path / "StarRail.exe")
    proc = FakeProc(1, name="cp", cmdline=("cp", game, "/tmp/backup"), username="Player")
    tool = FakeProc(2, name="helper.exe", exe="/usr/bin/wine64", cmdline=("helper.exe", game))
    monkeypatch.setattr(getpass, "getuser", lambda: "Player")
    monkeypatch.setattr(psutil, "process_iter", lambda attrs=None: iter([proc, tool]))
    assert linux.terminate_game_processes("StarRail") is True
    assert proc.terminated == tool.terminated == 0


def test_terminate_ignores_wine_tool_with_game_file_argument(monkeypatch, tmp_path):
    import getpass
    import psutil
    game = str(tmp_path / "StarRail.exe")
    proc = FakeProc(1, name=None, username="Player",
                    cmdline=("wine", "cmd.exe", "/c", "certutil", "-hashfile", game))
    monkeypatch.setattr(getpass, "getuser", lambda: "Player")
    monkeypatch.setattr(psutil, "process_iter", lambda attrs=None: iter([proc]))
    assert linux.terminate_game_processes("StarRail") is True
    assert proc.terminated == 0


def test_terminate_only_current_user_and_matching_executable(monkeypatch, tmp_path):
    import getpass
    import psutil
    game = str(tmp_path / "StarRail.exe")
    other = str(tmp_path / "other" / "StarRail.exe")
    procs = [
        FakeProc(10, name="starrail", exe=game, username="PC\\Player"),
        FakeProc(11, name="starrail", exe=other),                          # 路径不符
        FakeProc(12, name="starrail", exe=game, username="OTHER\\User"),   # 用户不符
        FakeProc(13, name=None, cmdline=("wine", game), exe=game),         # 命令行命中
    ]
    monkeypatch.setattr(getpass, "getuser", lambda: "Player")
    monkeypatch.setattr(psutil, "process_iter", lambda attrs=None: iter(procs))
    assert linux.terminate_game_processes("StarRail", executable=game) is True
    assert procs[0].terminated == 1
    assert procs[1].terminated == 0
    assert procs[2].terminated == 0
    assert procs[3].terminated == 1


def test_terminate_kills_after_timeout(monkeypatch):
    import getpass
    import psutil
    proc = FakeProc(1, name="starrail", exe="/g/StarRail.exe")
    # 第一次 wait 超时，kill 之后的 wait 正常返回。
    proc.wait = Mock(side_effect=[psutil.TimeoutExpired(pid=1, seconds=10), 0])
    monkeypatch.setattr(getpass, "getuser", lambda: "Player")
    monkeypatch.setattr(psutil, "process_iter", lambda attrs=None: iter([proc]))
    assert linux.terminate_game_processes("StarRail") is True
    assert proc.terminated == 1
    assert proc.killed == 1


def test_terminate_reports_success_when_game_already_exited(monkeypatch):
    import psutil
    monkeypatch.setattr(psutil, "process_iter", lambda attrs=None: iter([]))
    # 没有游戏进程说明游戏已退出，停止算成功；终止失败才算失败。
    assert linux.terminate_game_processes("StarRail") is True


# ---------------------------------------------------------------------------
# 系统操作
# ---------------------------------------------------------------------------

def test_system_action_tries_candidates_in_order(monkeypatch):
    calls = []

    def fake_call(command, **kwargs):
        calls.append(command)
        return 0 if command[:2] == ["xset", "dpms"] else 1

    monkeypatch.setattr(linux.subprocess, "call", fake_call)
    assert linux.system_action("TurnOffDisplay") is True
    assert calls == [["xset", "dpms", "force", "off"]]

    # 第一个候选失败时尝试下一个。
    calls.clear()

    def fake_call(command, **kwargs):
        calls.append(command)
        return 1 if command[0] == "systemctl" else 0

    monkeypatch.setattr(linux.subprocess, "call", fake_call)
    assert linux.system_action("Shutdown") is True
    assert [call[0] for call in calls] == ["systemctl", "shutdown"]


def test_system_action_unknown_returns_false():
    assert linux.system_action("NoSuchAction") is False


# ---------------------------------------------------------------------------
# 截图
# ---------------------------------------------------------------------------

def test_capture_window_image_converts_bgra_to_rgb(monkeypatch):
    pytest.importorskip("Xlib")
    geometry = {
        "left": 100, "top": 50, "width": 2, "height": 1,
        "client_left": 100, "client_top": 50, "client_width": 2, "client_height": 1,
    }
    red = bytes([0x00, 0x00, 0xFF, 0xFF])    # B=0 G=0 R=255 A=255
    blue = bytes([0xFF, 0x00, 0x00, 0xFF])
    window = SimpleNamespace(
        get_image=lambda x, y, w, h, plane, mask: FakeImageResult(red + blue),
    )
    monkeypatch.setattr(linux, "window_geometry", lambda xid: geometry)
    monkeypatch.setattr(linux, "_xwindow", lambda xid: window)

    image, pos = linux.capture_window_image(7)
    assert pos == (100, 50, 2, 1)
    assert image.getpixel((0, 0)) == (255, 0, 0)
    assert image.getpixel((1, 0)) == (0, 0, 255)


def test_capture_window_image_applies_crop(monkeypatch):
    pytest.importorskip("Xlib")
    geometry = {
        "left": 0, "top": 0, "width": 4, "height": 4,
        "client_left": 10, "client_top": 20, "client_width": 4, "client_height": 4,
    }
    captured = []

    def get_image(x, y, w, h, plane, mask):
        captured.append((x, y, w, h))
        return FakeImageResult(bytes([0, 0, 0, 255]) * (w * h))

    monkeypatch.setattr(linux, "window_geometry", lambda xid: geometry)
    monkeypatch.setattr(linux, "_xwindow", lambda xid: SimpleNamespace(get_image=get_image))

    image, pos = linux.capture_window_image(7, crop=(0.5, 0.25, 0.5, 0.5))
    # 客户区 4x4 的 (2,1) 起 2x2 区域。
    assert captured == [(2, 1, 2, 2)]
    assert pos == (12, 21, 2, 2)


def test_capture_window_image_falls_back_to_strips(monkeypatch):
    pytest.importorskip("Xlib")
    height = linux._CAPTURE_STRIP_HEIGHT * 2 + 10
    geometry = {
        "left": 0, "top": 0, "width": 1, "height": height,
        "client_left": 0, "client_top": 0, "client_width": 1, "client_height": height,
    }
    captured = []

    def get_image(x, y, w, h, plane, mask):
        captured.append((y, h))
        if h > linux._CAPTURE_STRIP_HEIGHT:
            raise OSError("BadMatch")
        return FakeImageResult(bytes([0, 0, 0, 255]) * (w * h))

    monkeypatch.setattr(linux, "window_geometry", lambda xid: geometry)
    monkeypatch.setattr(linux, "_xwindow", lambda xid: SimpleNamespace(get_image=get_image))

    image, pos = linux.capture_window_image(7)
    assert captured[0] == (0, height)                      # 首次整幅请求失败
    assert captured[1:] == [(0, 512), (512, 512), (1024, height - 1024)]
    assert pos == (0, 0, 1, height)
    assert image.size == (1, height)


@pytest.mark.parametrize("geometry", [None, {"client_width": 0, "client_height": 10, "client_left": 0, "client_top": 0}])
def test_capture_window_image_returns_none(monkeypatch, geometry):
    monkeypatch.setattr(linux, "window_geometry", lambda xid: geometry)
    monkeypatch.setattr(linux, "_xwindow", lambda xid: SimpleNamespace(
        get_image=lambda *args: FakeImageResult(b"")))
    assert linux.capture_window_image(7) is None


@pytest.fixture
def x11_session(monkeypatch):
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")


def test_capture_visible_image_composites_overlay(monkeypatch, x11_session):
    geometries = {
        1: {"client_left": 0, "client_top": 0, "client_width": 4, "client_height": 4},
        2: {"client_left": 1, "client_top": 1, "client_width": 2, "client_height": 2},
    }
    game, popup = SimpleNamespace(id=1), SimpleNamespace(id=2)
    monkeypatch.setattr(linux, "_stacked_windows", lambda: [game, popup])
    monkeypatch.setattr(linux, "window_geometry", lambda xid: geometries[xid])
    monkeypatch.setattr(linux, "_window_title",
                        lambda window: "popup" if window.id == 2 else "game")
    captured = []

    def fake_capture(window, x, y, width, height):
        captured.append((window.id, x, y, width, height))
        fill = 0xFF if window.id == 2 else 0x00      # BGRA：弹层蓝、游戏黑
        return bytes([fill, 0x00, 0x00, 0xFF]) * (width * height)

    monkeypatch.setattr(linux, "_capture_pixels", fake_capture)

    image = linux.capture_visible_image(0, 0, 4, 4)
    assert image is not None
    # 取图坐标为窗口内相对坐标：弹层客户区从 (1,1) 开始，取其 (0,0) 起 2x2。
    assert captured == [(1, 0, 0, 4, 4), (2, 0, 0, 2, 2)]
    assert image.getpixel((0, 0)) == (0, 0, 0)
    assert image.getpixel((1, 1)) == (0, 0, 255)
    assert image.getpixel((3, 3)) == (0, 0, 0)


def test_capture_visible_image_fails_when_named_window_capture_fails(monkeypatch, x11_session):
    geometries = {1: {"client_left": 0, "client_top": 0, "client_width": 2, "client_height": 2}}
    monkeypatch.setattr(linux, "_stacked_windows", lambda: [SimpleNamespace(id=1)])
    monkeypatch.setattr(linux, "window_geometry", lambda xid: geometries[xid])
    monkeypatch.setattr(linux, "_window_title", lambda window: "game")
    monkeypatch.setattr(linux, "_capture_pixels",
                        lambda window, x, y, width, height: None)
    assert linux.capture_visible_image(0, 0, 2, 2) is None


def test_capture_visible_image_skips_unnamed_internal_windows(monkeypatch, x11_session):
    # XWayland 无名内部窗口没有 pixmap：跳过，不影响其余窗口的合成。
    geometries = {
        1: {"client_left": 0, "client_top": 0, "client_width": 2, "client_height": 2},
        2: {"client_left": 0, "client_top": 0, "client_width": 2, "client_height": 2},
    }
    internal, game = SimpleNamespace(id=2), SimpleNamespace(id=1)
    monkeypatch.setattr(linux, "_stacked_windows", lambda: [internal, game])
    monkeypatch.setattr(linux, "window_geometry", lambda xid: geometries[xid])
    titles = {1: "game", 2: ""}
    monkeypatch.setattr(linux, "_window_title", lambda window: titles[window.id])
    calls = []

    def fake_capture(window, x, y, width, height):
        calls.append(window.id)
        if window.id == 2:
            return None
        return bytes([0x00, 0x00, 0x00, 0xFF]) * (width * height)

    monkeypatch.setattr(linux, "_capture_pixels", fake_capture)
    image = linux.capture_visible_image(0, 0, 2, 2)
    assert image is not None
    assert calls == [2, 1]


def test_capture_visible_image_fails_in_wayland_session(monkeypatch):
    monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    stacked = []
    monkeypatch.setattr(linux, "_stacked_windows", lambda: stacked.append(True) or [])
    assert linux.capture_visible_image(0, 0, 2, 2) is None
    assert stacked == []


def test_take_screenshot_linux_foreground_uses_visible_composite(monkeypatch):
    # 前台截图请求（use_background_screenshot=False）必须合成可见画面，
    # 而不是直接取被遮挡的游戏窗口 pixmap。
    import module.automation.screenshot as screenshot_module
    from module.automation.screenshot import Screenshot
    from PIL import Image

    monkeypatch.setattr(screenshot_module.sys, "platform", "linux")
    monkeypatch.setattr(screenshot_module, "get_control_backend", lambda cfg: "local")
    monkeypatch.setattr(screenshot_module, "get_ui_profile",
                        lambda cfg: SimpleNamespace(name="pc_1080"))
    import module.automation.input_base as input_base
    monkeypatch.setattr(input_base, "background_enabled", lambda cfg: False)
    window = SimpleNamespace(xid=7, minimized=False, client_width=1920, client_height=1080)
    monkeypatch.setattr(Screenshot, "get_window", lambda title: window)

    geometry = {"client_left": 10, "client_top": 20,
                "client_width": 1920, "client_height": 1080}
    monkeypatch.setattr(linux, "window_geometry", lambda xid: geometry)
    regions = []
    monkeypatch.setattr(linux, "capture_visible_image",
                        lambda left, top, width, height:
                        regions.append((left, top, width, height))
                        or Image.new("RGB", (width, height)))
    background = []
    monkeypatch.setattr(linux, "capture_window_image",
                        lambda xid, crop: background.append((xid, crop)))

    image, pos, scale = Screenshot.take_screenshot(
        "game", crop=(0, 0, 1, 1), use_background_screenshot=False)
    assert regions == [(10, 20, 1920, 1080)]
    assert background == []
    assert pos == (10, 20, 1920, 1080) and scale == 1

    # 合成失败时按失败处理，不回退到被遮挡画面。
    monkeypatch.setattr(linux, "capture_visible_image",
                        lambda left, top, width, height: None)
    assert Screenshot.take_screenshot("game", use_background_screenshot=False) is False

    monkeypatch.setattr(linux, "capture_window_image",
                        lambda xid, crop: background.append((xid, crop))
                        or (Image.new("RGB", (1920, 1080)), (10, 20, 1920, 1080)))
    image, pos, scale = Screenshot.take_screenshot("game", use_background_screenshot=True)
    assert background[-1] == (7, (0, 0, 1, 1))
    assert pos == (10, 20, 1920, 1080) and scale == 1


# ---------------------------------------------------------------------------
# 窗口几何与 EWMH 消息
# ---------------------------------------------------------------------------

def test_window_geometry_translates_client_origin_to_root(monkeypatch):
    # translate_coords 的对象自身是目标窗口、传参是源窗口：
    # 客户区在屏幕 (100, 50) 时，root.translate_coords(window, 0, 0) 才得到 (100, 50)。
    calls = []

    class FakePoint:
        def __init__(self, x, y):
            self.x, self.y = x, y

    def translate(src, x, y):
        calls.append((src, x, y))
        return FakePoint(100, 50)

    window = SimpleNamespace(
        get_full_property=lambda *args: SimpleNamespace(value=[8, 4, 4, 8]),  # _NET_FRAME_EXTENTS
        get_geometry=lambda: SimpleNamespace(width=1920, height=1080),
    )
    root = SimpleNamespace(translate_coords=translate)
    display = SimpleNamespace(screen=lambda: SimpleNamespace(root=root),
                              intern_atom=lambda name: name)
    monkeypatch.setattr(linux, "_display", lambda: display)
    monkeypatch.setattr(linux, "_xwindow", lambda xid: window)
    monkeypatch.setattr(linux, "_ATOMS", {})

    geometry = linux.window_geometry(123)
    assert calls == [(window, 0, 0)]          # 游戏窗口作为源窗口传入，root 为接收方
    assert geometry["client_left"] == 100
    assert geometry["client_top"] == 50
    assert geometry["left"] == 92
    assert geometry["top"] == 46
    assert geometry["width"] == 1932
    assert geometry["height"] == 1092


class FakeClient:
    def __init__(self, xid, override=False, children=()):
        self.id = xid
        self._override = override
        self._children = list(children)

    def get_attributes(self):
        return SimpleNamespace(override_redirect=self._override)

    def query_tree(self):
        return SimpleNamespace(children=list(self._children))


class FakeFrame:
    """重父化窗口管理器的装饰框：直接子窗口才是客户窗。"""

    def __init__(self, children):
        self.id = id(self)
        self._children = children

    def get_attributes(self):
        return SimpleNamespace(override_redirect=False)

    def query_tree(self):
        return SimpleNamespace(children=list(self._children))


def _fake_display(monkeypatch, client_list, root_children):
    root = SimpleNamespace(
        get_full_property=lambda *args: (SimpleNamespace(value=list(client_list))
                                         if client_list else None),
        query_tree=lambda: SimpleNamespace(children=list(root_children)),
    )
    display = SimpleNamespace(
        screen=lambda: SimpleNamespace(root=root),
        intern_atom=lambda name: name,
    )
    monkeypatch.setattr(linux, "_display", lambda: display)
    monkeypatch.setattr(linux, "_ATOMS", {})


def test_top_level_windows_prefers_ewmh_client_list(monkeypatch):
    client_a, client_b = FakeClient(10), FakeClient(11)
    popup = FakeClient(12, override=True)
    # 根窗口下只有装饰框；EWMH 客户列表直接给出客户窗（override-redirect 弹出层除外）。
    _fake_display(monkeypatch, [10, 11, 12], [FakeFrame([client_a, client_b])])
    monkeypatch.setattr(linux, "_xwindow", lambda xid: {10: client_a, 11: client_b, 12: popup}[xid])

    windows = linux._top_level_windows()
    assert [window.id for window in windows] == [10, 11]


def test_top_level_windows_falls_back_to_frame_children(monkeypatch):
    client_a, client_b = FakeClient(20), FakeClient(21)
    frame = FakeFrame([client_a, client_b])
    _fake_display(monkeypatch, [], [frame])

    windows = linux._top_level_windows()
    assert [window.id for window in windows] == [frame.id, 20, 21]


def test_top_level_windows_keeps_root_window_with_children(monkeypatch):
    game = FakeClient(30, children=[FakeClient(31), FakeClient(32)])
    _fake_display(monkeypatch, [], [game])

    windows = linux._top_level_windows()
    assert [window.id for window in windows] == [30, 31, 32]


def test_send_root_message_targets_client_window(monkeypatch):
    pytest.importorskip("Xlib")
    import struct
    from Xlib import X
    from Xlib.protocol import event, request

    captured = {}
    root = SimpleNamespace(id=7)
    display = SimpleNamespace(screen=lambda: SimpleNamespace(root=root), display=12345)
    monkeypatch.setattr(linux, "_display", lambda: display)
    monkeypatch.setattr(event, "ClientMessage",
                        lambda **kwargs: captured.update(kwargs) or "msg")
    sent = {}
    monkeypatch.setattr(request, "SendEvent", lambda **kwargs: sent.update(kwargs))

    linux._send_root_message(42, [2, X.CurrentTime, 0, 0, 0], window=99)
    # ClientMessage 事件头：<BBHII> = 类型、格式、序号、window、message_type。
    wire = captured["binarydata"]
    assert struct.unpack_from("<I", wire, 4)[0] == 99    # window 字段是待激活的客户窗
    assert struct.unpack_from("<I", wire, 8)[0] == 42    # message_type 是 _NET_ACTIVE_WINDOW
    assert sent["destination"] == 7                      # 发送目的地才是根窗口
    assert sent["event_mask"] == X.SubstructureRedirectMask

    linux._send_root_message(43, [1, 0, 0, 0, 0])
    assert struct.unpack_from("<I", captured["binarydata"], 4)[0] == 7


def test_resize_window_configures_client_size(monkeypatch):
    # ConfigureWindow 对客户窗口的宽高即客户区尺寸，不再叠加外框尺寸。
    geometry = {"left": 10, "top": 20, "width": 1928, "height": 1088,
                "client_left": 14, "client_top": 24,
                "client_width": 1920, "client_height": 1080}
    configured = {}
    window = SimpleNamespace(configure=lambda **kwargs: configured.update(kwargs))
    monkeypatch.setattr(linux, "window_geometry", lambda xid: geometry)
    monkeypatch.setattr(linux, "_xwindow", lambda xid: window)
    monkeypatch.setattr(linux, "_display", lambda: SimpleNamespace(sync=lambda: None))

    assert linux.resize_window(5, 1920, 1080) is True
    assert configured == {"x": 10, "y": 20, "width": 1920, "height": 1080}

    assert linux.resize_window(5, 800, 600, x=30, y=40) is True
    assert configured == {"x": 30, "y": 40, "width": 800, "height": 600}


# ---------------------------------------------------------------------------
# 控制器
# ---------------------------------------------------------------------------

def make_controller(**overrides):
    values = dict(
        script_path=None,
        game_path="/games/StarRail.exe",
        game_process_name="StarRail",
        game_title_name="崩坏：星穹铁道",
    )
    values.update(overrides)
    cfg = SimpleNamespace(**values, get_value=lambda key, default=None: values.get(key, default))
    return linux.LinuxGameController(cfg=cfg, logger=Mock())


def test_get_window_handle_caches_and_refinds(monkeypatch):
    controller = make_controller()
    window = make_game_window(xid=99)
    find = Mock(return_value=window)
    alive = Mock(return_value=True)
    monkeypatch.setattr(linux, "find_window", find)
    monkeypatch.setattr(linux, "window_alive", alive)

    assert controller.get_window_handle() == 99
    assert controller.get_window_handle() == 99
    assert find.call_count == 1                # 句柄存活时复用缓存
    assert alive.call_count == 1

    alive.return_value = False                 # 窗口失效（游戏重启）后重新查找
    assert controller.get_window_handle() == 99
    assert find.call_count == 2
    assert alive.call_count == 2


def test_get_window_handle_zero_when_absent(monkeypatch):
    controller = make_controller()
    monkeypatch.setattr(linux, "find_window", lambda title, process=None: None)
    monkeypatch.setattr(linux, "window_alive", lambda xid: bool(xid))
    assert controller.get_window_handle() == 0
    assert controller.is_game_running() is False


def test_is_foreground_window(monkeypatch):
    monkeypatch.setattr(linux, "is_focused", lambda xid: True)
    monkeypatch.setattr(linux, "is_minimized", lambda xid: False)
    assert linux.LinuxGameController.is_foreground_window(5) is True
    monkeypatch.setattr(linux, "is_minimized", lambda xid: True)
    assert linux.LinuxGameController.is_foreground_window(5) is False
    assert linux.LinuxGameController.is_foreground_window(0) is False


def test_switch_to_game_activates_only_when_needed(monkeypatch):
    controller = make_controller()
    monkeypatch.setattr(linux, "find_window", lambda title, process=None: make_game_window(xid=9))
    monkeypatch.setattr(linux, "window_alive", lambda xid: True)

    focused = {"value": True}
    monkeypatch.setattr(linux, "is_focused", lambda xid: focused["value"])
    monkeypatch.setattr(linux, "is_minimized", lambda xid: False)
    activate = Mock(return_value=True)
    monkeypatch.setattr(linux, "activate", activate)

    assert controller.switch_to_game() is True
    activate.assert_not_called()               # 已在前台

    focused["value"] = False
    assert controller.switch_to_game() is True
    activate.assert_called_once_with(9)

    activate.return_value = False
    assert controller.switch_to_game() is False


def test_switch_to_game_without_window(monkeypatch):
    controller = make_controller()
    monkeypatch.setattr(linux, "find_window", lambda title, process=None: None)
    monkeypatch.setattr(linux, "window_alive", lambda xid: False)
    assert controller.switch_to_game() is False


def test_get_resolution_uses_client_size(monkeypatch):
    controller = make_controller()
    monkeypatch.setattr(linux, "find_window", lambda title, process=None: make_game_window(xid=9))
    monkeypatch.setattr(linux, "window_alive", lambda xid: True)
    monkeypatch.setattr(linux, "client_size", lambda xid: (1920, 1080))
    assert controller.get_resolution() == (1920, 1080)

    monkeypatch.setattr(linux, "find_window", lambda title, process=None: None)
    monkeypatch.setattr(linux, "window_alive", lambda xid: False)
    assert controller.get_resolution() is None


def test_get_input_handler_is_local_input(monkeypatch):
    controller = make_controller()
    import module.automation.local_input as local_input
    monkeypatch.setattr(local_input, "LocalInput", lambda logger: ("input", logger))
    assert controller.get_input_handler() == ("input", controller.logger)


def test_get_input_handler_warns_without_display(monkeypatch):
    import module.automation.local_input as local_input
    monkeypatch.setattr(local_input, "LocalInput", lambda logger: ("input", logger))

    monkeypatch.delenv("DISPLAY", raising=False)
    controller = make_controller()
    assert controller.get_input_handler() == ("input", controller.logger)
    controller.logger.warning.assert_called_once()

    monkeypatch.setenv("DISPLAY", ":0")
    controller = make_controller()
    assert controller.get_input_handler() == ("input", controller.logger)
    controller.logger.warning.assert_not_called()


def test_stop_game_reports_termination_failure(monkeypatch):
    import utils.temporary_graphics as temporary_graphics
    monkeypatch.setattr(temporary_graphics, "restore_temporary_graphics", lambda final=False: None)
    monkeypatch.setattr(linux, "terminate_game_processes", lambda name: False)

    controller = make_controller()
    assert controller.stop_game() is False
    controller.logger.error.assert_called_once()


def test_stop_game_reports_success(monkeypatch):
    import utils.temporary_graphics as temporary_graphics
    monkeypatch.setattr(temporary_graphics, "restore_temporary_graphics", lambda final=False: None)
    monkeypatch.setattr(linux, "terminate_game_processes", lambda name: True)

    controller = make_controller()
    assert controller.stop_game() is True
    controller.logger.error.assert_not_called()


def test_shutdown_aborts_when_stop_game_fails(monkeypatch):
    # 游戏进程终止失败时不再执行关机/注销等后续系统操作。
    controller = make_controller()
    monkeypatch.setattr(controller, "stop_game", lambda: False)
    stopped = []
    assert controller.shutdown("Shutdown", delay=0, on_stopped=lambda: stopped.append(1)) is False
    assert stopped == []

    monkeypatch.setattr(controller, "stop_game", lambda: True)
    actions = []
    monkeypatch.setattr(linux, "system_action", lambda action: actions.append(action) or True)
    assert controller.shutdown("Shutdown", delay=0, on_stopped=lambda: stopped.append(2)) is True
    assert stopped == [2] and actions == ["Shutdown"]


@pytest.mark.parametrize("scenario,expected", [
    ("window_running", (False, True)),     # 复用已运行窗口
    ("process_running", (False, True)),   # 进程在但窗口未就绪
    ("fresh_launch", (True, True)),       # 直启新进程
    ("missing_path", (None, False)),      # 路径不存在
    ("no_wine", (None, False)),           # wine 缺失，启动失败时归属未定
])
def test_start_game_process(monkeypatch, tmp_path, scenario, expected):
    import utils.temporary_graphics as temporary_graphics
    monkeypatch.setattr(temporary_graphics, "recover_temporary_graphics", lambda logger: None)

    controller = make_controller()
    game_file = tmp_path / "StarRail.exe"
    game_file.write_bytes(b"")
    controller.game_path = str(game_file)
    if scenario == "missing_path":
        controller.game_path = "/nowhere/StarRail.exe"

    window_running = scenario == "window_running"
    process_running = scenario in ("window_running", "process_running")
    monkeypatch.setattr(
        linux, "find_window",
        lambda title, process=None: make_game_window(xid=9) if window_running else None,
    )
    monkeypatch.setattr(linux, "window_alive", lambda xid: bool(xid))
    monkeypatch.setattr(linux, "process_running", lambda name: process_running)

    launched = []

    def launch_game(game_path):
        launched.append(game_path)
        if scenario == "no_wine":
            raise FileNotFoundError("未找到 wine")
        return Mock()

    monkeypatch.setattr(linux, "launch_game", launch_game)

    assert controller.start_game_process() is expected[1]
    assert controller.launched_new_process == expected[0]
    assert (len(launched) == 1) is (scenario in ("fresh_launch", "no_wine"))


def test_find_flatpak(monkeypatch):
    monkeypatch.setattr(linux.shutil, "which", lambda name: "/usr/bin/flatpak" if name == "flatpak" else None)
    assert linux.find_flatpak() == "/usr/bin/flatpak"
    monkeypatch.setattr(linux.shutil, "which", lambda name: None)
    assert linux.find_flatpak() is None


def test_launch_via_flatpak(monkeypatch):
    monkeypatch.setattr(linux.shutil, "which", lambda name: None)
    with pytest.raises(FileNotFoundError):
        linux.launch_via_flatpak()

    monkeypatch.setattr(linux.shutil, "which", lambda name: "/usr/bin/flatpak")
    monkeypatch.setattr(linux.subprocess, "run", lambda *args, **kwargs: SimpleNamespace(returncode=1))
    with pytest.raises(FileNotFoundError):
        linux.launch_via_flatpak()

    monkeypatch.setattr(linux.subprocess, "run", lambda *args, **kwargs: SimpleNamespace(returncode=0))
    popped = []
    monkeypatch.setattr(linux.subprocess, "Popen", lambda command: popped.append(command) or "popen")
    assert linux.launch_via_flatpak() == "popen"
    assert popped == [["/usr/bin/flatpak", "run", linux.FLATPAK_APP_ID, "--just-run-game"]]


def test_start_game_process_flatpak_method(monkeypatch, tmp_path):
    import utils.game_search as game_search
    import utils.temporary_graphics as temporary_graphics
    monkeypatch.setattr(temporary_graphics, "recover_temporary_graphics", lambda logger: None)
    # 区服一致（无提示）时才继续启动；不受本机启动器配置影响。
    monkeypatch.setattr(game_search, "flatpak_launch_mismatch", lambda path: None)

    controller = make_controller(game_launch_method="flatpak")
    game_file = tmp_path / "StarRail.exe"
    game_file.write_bytes(b"")
    controller.game_path = str(game_file)
    monkeypatch.setattr(linux, "find_window", lambda title, process=None: None)
    monkeypatch.setattr(linux, "window_alive", lambda xid: False)
    monkeypatch.setattr(linux, "process_running", lambda name: False)

    launched = []
    monkeypatch.setattr(linux, "launch_via_flatpak", lambda: launched.append("flatpak"))
    monkeypatch.setattr(linux, "launch_game", lambda path: launched.append(("wine", path)))

    assert controller.start_game_process() is True
    assert launched == ["flatpak"]
    assert controller.launched_new_process is True
    controller.logger.warning.assert_not_called()


def test_start_game_process_flatpak_edition_mismatch(monkeypatch, tmp_path):
    import utils.game_search as game_search
    import utils.temporary_graphics as temporary_graphics
    monkeypatch.setattr(temporary_graphics, "recover_temporary_graphics", lambda logger: None)
    monkeypatch.setattr(game_search, "flatpak_launch_mismatch",
                        lambda path: "启动器当前选择的区服安装在别处，与助手配置不一致")

    controller = make_controller(game_launch_method="flatpak")
    game_file = tmp_path / "StarRail.exe"
    game_file.write_bytes(b"")
    controller.game_path = str(game_file)
    monkeypatch.setattr(linux, "find_window", lambda title, process=None: None)
    monkeypatch.setattr(linux, "window_alive", lambda xid: False)
    monkeypatch.setattr(linux, "process_running", lambda name: False)

    launched = []
    monkeypatch.setattr(linux, "launch_via_flatpak", lambda: launched.append("flatpak"))

    # 区服不一致时不启动，避免把启动器实际拉起的区服记成助手配置的那个。
    assert controller.start_game_process() is False
    assert launched == []
    assert controller.launched_new_process is None
    assert "不一致" in controller.logger.error.call_args[0][0]


def test_start_game_process_flatpak_failure(monkeypatch, tmp_path):
    import utils.game_search as game_search
    import utils.temporary_graphics as temporary_graphics
    monkeypatch.setattr(temporary_graphics, "recover_temporary_graphics", lambda logger: None)
    monkeypatch.setattr(game_search, "flatpak_launch_mismatch", lambda path: None)

    controller = make_controller(game_launch_method="flatpak")
    game_file = tmp_path / "StarRail.exe"
    game_file.write_bytes(b"")
    controller.game_path = str(game_file)
    monkeypatch.setattr(linux, "find_window", lambda title, process=None: None)
    monkeypatch.setattr(linux, "window_alive", lambda xid: False)
    monkeypatch.setattr(linux, "process_running", lambda name: False)

    def launch_via_flatpak():
        raise FileNotFoundError("未找到 flatpak")

    monkeypatch.setattr(linux, "launch_via_flatpak", launch_via_flatpak)
    monkeypatch.setattr(linux, "launch_game", lambda path: pytest.fail("不应回退到 wine 直启"))

    assert controller.start_game_process() is False
    assert controller.launched_new_process is None
    controller.logger.error.assert_called_once()


def test_start_game_process_unknown_method_falls_back_to_wine(monkeypatch, tmp_path):
    import utils.temporary_graphics as temporary_graphics
    monkeypatch.setattr(temporary_graphics, "recover_temporary_graphics", lambda logger: None)

    controller = make_controller(game_launch_method="epic")
    game_file = tmp_path / "StarRail.exe"
    game_file.write_bytes(b"")
    controller.game_path = str(game_file)
    monkeypatch.setattr(linux, "find_window", lambda title, process=None: None)
    monkeypatch.setattr(linux, "window_alive", lambda xid: False)
    monkeypatch.setattr(linux, "process_running", lambda name: False)

    launched = []
    monkeypatch.setattr(linux, "launch_via_flatpak", lambda: launched.append("flatpak"))
    monkeypatch.setattr(linux, "launch_game", lambda path: launched.append(("wine", path)))

    assert controller.start_game_process() is True
    assert launched == [("wine", str(game_file))]
    controller.logger.warning.assert_called_once()


def test_stop_game_terminates_and_restores(monkeypatch):
    import utils.temporary_graphics as temporary_graphics
    restored = []
    monkeypatch.setattr(temporary_graphics, "restore_temporary_graphics",
                        lambda **kwargs: restored.append(kwargs))
    terminated = []
    monkeypatch.setattr(linux, "terminate_game_processes",
                        lambda name: terminated.append(name) or True)
    controller = make_controller()
    assert controller.stop_game() is True
    assert terminated == ["StarRail"]
    assert restored == [{"final": True}]

    monkeypatch.setattr(linux, "terminate_game_processes",
                        lambda name: (_ for _ in ()).throw(OSError("boom")))
    assert controller.stop_game() is False


def test_shutdown_skips_stop_failure(monkeypatch):
    controller = make_controller()
    monkeypatch.setattr(controller, "stop_game", lambda: False)
    assert controller.shutdown("Shutdown", delay=0) is False


def test_shutdown_runs_system_action(monkeypatch):
    controller = make_controller()
    monkeypatch.setattr(controller, "stop_game", lambda: True)
    actions = []
    monkeypatch.setattr(linux, "system_action", lambda action: actions.append(action) or True)
    stopped = []
    assert controller.shutdown("Sleep", delay=0, on_stopped=lambda: stopped.append(True)) is True
    assert stopped == [True]
    assert actions == ["Sleep"]

    monkeypatch.setattr(linux, "system_action", lambda action: False)
    assert controller.shutdown("Sleep", delay=0) is False


def test_copy_uses_clipboard(monkeypatch):
    from utils import clipboard
    copied = []
    monkeypatch.setattr(clipboard, "copy", lambda text: copied.append(text))
    controller = make_controller()
    controller.copy("hello")
    assert copied == ["hello"]


# ---------------------------------------------------------------------------
# 截图接入：Screenshot 的 Linux 分支
# ---------------------------------------------------------------------------

@pytest.fixture
def linux_screenshot(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    import module.automation.screenshot as screenshot_module
    cfg = SimpleNamespace(
        control_backend="local",
        game_title_name="崩坏：星穹铁道",
        game_process_name="StarRail",
        ui_profile="pc_1080",
        use_background_screenshot=True,
    )
    monkeypatch.setattr(screenshot_module, "cfg", cfg)
    return SimpleNamespace(module=screenshot_module, cfg=cfg)


def test_get_window_uses_linux_finder(linux_screenshot, monkeypatch):
    window = make_game_window(xid=3)
    monkeypatch.setattr(linux, "find_window", lambda title, process=None: window)
    assert linux_screenshot.module.Screenshot.get_window("崩坏：星穹铁道") is window

    monkeypatch.setattr(linux, "find_window", lambda title, process=None: None)
    assert linux_screenshot.module.Screenshot.get_window("崩坏：星穹铁道") is False


def test_get_window_real_resolution_uses_client_size(linux_screenshot, monkeypatch):
    monkeypatch.setattr(linux, "client_size", lambda xid: (1920, 1080))
    window = make_game_window(xid=3)
    assert linux_screenshot.module.Screenshot.get_window_real_resolution(window) == (1920, 1080)

    monkeypatch.setattr(linux, "client_size", lambda xid: None)
    assert linux_screenshot.module.Screenshot.get_window_real_resolution(window) == (0, 0)


def test_take_screenshot_linux_captures_window(linux_screenshot, monkeypatch):
    from PIL import Image
    window = make_game_window(xid=3, client_width=1920, client_height=1080)
    image = Image.new("RGB", (1920, 1080))
    monkeypatch.setattr(linux, "find_window", lambda title, process=None: window)
    monkeypatch.setattr(linux, "is_minimized", lambda xid: False)
    monkeypatch.setattr(linux, "capture_window_image",
                        lambda xid, crop: (image, (0, 70, 1920, 1010)))

    result = linux_screenshot.module.Screenshot.take_screenshot("崩坏：星穹铁道")
    captured_image, pos, scale = result
    assert captured_image is image
    assert pos == (0, 70, 1920, 1010)
    assert scale == 1


def test_take_screenshot_linux_downscales_large_window(linux_screenshot, monkeypatch):
    from PIL import Image
    window = make_game_window(xid=3, client_width=2560, client_height=1440)
    image = Image.new("RGB", (2560, 1440))
    monkeypatch.setattr(linux, "find_window", lambda title, process=None: window)
    monkeypatch.setattr(linux, "is_minimized", lambda xid: False)
    monkeypatch.setattr(linux, "capture_window_image",
                        lambda xid, crop: (image, (0, 0, 2560, 1440)))

    captured_image, pos, scale = linux_screenshot.module.Screenshot.take_screenshot("崩坏：星穹铁道")
    assert scale == pytest.approx(1920 / 2560)
    assert pos == (0, 0, int(2560 * scale), int(1440 * scale))
    assert captured_image.size == (1920, 1080)


def test_take_screenshot_linux_minimized_window(linux_screenshot, monkeypatch):
    window = make_game_window(xid=3)
    monkeypatch.setattr(linux, "find_window", lambda title, process=None: window)
    monkeypatch.setattr(linux, "is_minimized", lambda xid: True)
    captured = []
    monkeypatch.setattr(linux, "capture_window_image", lambda xid, crop: captured.append(xid))
    assert linux_screenshot.module.Screenshot.take_screenshot("崩坏：星穹铁道") is False
    assert captured == []


def test_take_screenshot_linux_raises_when_process_exited(linux_screenshot, monkeypatch):
    from module.automation.background_input import GameWindowLost
    monkeypatch.setattr(linux, "find_window", lambda title, process=None: None)
    monkeypatch.setattr(linux, "process_running", lambda name: False)
    with pytest.raises(GameWindowLost):
        linux_screenshot.module.Screenshot.take_screenshot("崩坏：星穹铁道")


def test_take_screenshot_linux_window_missing_but_running(linux_screenshot, monkeypatch):
    monkeypatch.setattr(linux, "find_window", lambda title, process=None: None)
    monkeypatch.setattr(linux, "process_running", lambda name: True)
    assert linux_screenshot.module.Screenshot.take_screenshot("崩坏：星穹铁道") is False


# ---------------------------------------------------------------------------
# StarRailController 的 Linux 分支
# ---------------------------------------------------------------------------

def make_starrail(monkeypatch):
    # 统一在 Linux 平台语义下测试 StarRailController 的跨平台分支。
    monkeypatch.setattr(sys, "platform", "linux")
    from tasks.game.starrailcontroller import StarRailController
    controller = object.__new__(StarRailController)
    controller.logger = Mock()
    controller.log_debug = controller.logger.debug
    controller.log_info = controller.logger.info
    controller.log_warning = controller.logger.warning
    controller.log_error = controller.logger.error
    controller.game_path = "/games/StarRail.exe"
    controller.process_name = "StarRail"
    controller.window_name = "崩坏：星穹铁道"
    controller._config = None
    controller.game_resolution = None
    controller.game_auto_hdr = None
    controller.get_window_handle = lambda: 9
    return controller


def test_resize_game_window_linux_uses_work_area(monkeypatch):
    import utils.pause as pause_module
    controller = make_starrail(monkeypatch)
    monkeypatch.setattr(pause_module.pause_ctl, "check_stop", lambda: None)

    geometry = {
        "left": 100, "top": 50, "width": 2000, "height": 1150,
        "client_left": 100, "client_top": 50, "client_width": 1920, "client_height": 1080,
    }
    monkeypatch.setattr(linux, "window_geometry", lambda xid: geometry)
    monkeypatch.setattr(linux, "is_minimized", lambda xid: False)
    monkeypatch.setattr(linux, "work_area", lambda: (0, 0, 1920, 1080))
    resized = []
    monkeypatch.setattr(linux, "resize_window",
                        lambda xid, width, height, x=None, y=None: resized.append((xid, width, height, x, y)) or True)

    # 工作区 1920x1080 容不下 1920x1080 客户区加边框（外框 2000x1150）。
    assert controller.resize_game_window(1920, 1080) is False
    assert resized == []

    # 更大的工作区：按边框换算外框尺寸并钳制位置。
    monkeypatch.setattr(linux, "work_area", lambda: (0, 0, 2560, 1440))
    assert controller.resize_game_window(1280, 720) is True
    xid, width, height, x, y = resized[0]
    assert (xid, width, height) == (9, 1280, 720)
    assert (x, y) == (100, 50)


def test_resize_game_window_linux_minimized(monkeypatch):
    controller = make_starrail(monkeypatch)
    monkeypatch.setattr(linux, "is_minimized", lambda xid: True)
    monkeypatch.setattr(linux, "window_geometry", lambda xid: None)
    assert controller.resize_game_window(1280, 720) is False


def test_registry_features_skip_on_linux(monkeypatch):
    controller = make_starrail(monkeypatch)
    # Linux 下注册表相关方法直接跳过，不抛错。
    assert controller.change_resolution(1920, 1080) is None
    assert controller.restore_resolution() is None
    assert controller.change_auto_hdr("disable") is None
    assert controller.restore_auto_hdr() is None
    assert controller.change_auto_battle(True) is None


def test_foreground_capture_supported_tracks_wayland_environment(monkeypatch):
    monkeypatch.delenv("XDG_SESSION_TYPE", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    assert linux.foreground_capture_supported()
    monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
    assert not linux.foreground_capture_supported()
