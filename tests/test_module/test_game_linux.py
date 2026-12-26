"""module.game.linux 的 Linux 后端测试：进程匹配、窗口截图、控制器与截图接入。

全部使用替身，不访问真实游戏与窗口管理器。
"""
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import module.game.linux as linux


class FakeProc:
    """psutil.Process 替身。"""

    def __init__(self, pid, name=None, cmdline=(), exe=None, username="Player"):
        self.pid = pid
        self.info = {"pid": pid, "name": name, "username": username}
        self._cmdline = list(cmdline)
        self._exe = exe
        self.terminated = 0
        self.killed = 0

    def cmdline(self):
        return list(self._cmdline)

    def exe(self):
        if self._exe is None:
            raise OSError("no exe")
        return self._exe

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
])
def test_process_matches(proc, expected):
    assert linux.process_matches(proc, linux.stems_of("StarRail")) is expected


def test_find_game_processes_matches_any_source(monkeypatch):
    import psutil
    procs = [
        FakeProc(1, name="starrail"),
        FakeProc(2, name="other"),
        FakeProc(3, name=None, cmdline=("wine", "x/StarRail.exe")),
    ]
    monkeypatch.setattr(psutil, "process_iter", lambda attrs=None: iter(procs))
    assert [proc.pid for proc in linux.find_game_processes("StarRail")] == [1, 3]
    assert linux.process_running("StarRail") is True
    assert linux.process_running("") is False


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


def test_terminate_reports_no_match(monkeypatch):
    import psutil
    monkeypatch.setattr(psutil, "process_iter", lambda attrs=None: iter([]))
    assert linux.terminate_game_processes("StarRail") is False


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
    import utils.temporary_graphics as temporary_graphics
    monkeypatch.setattr(temporary_graphics, "recover_temporary_graphics", lambda logger: None)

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


def test_start_game_process_flatpak_failure(monkeypatch, tmp_path):
    import utils.temporary_graphics as temporary_graphics
    monkeypatch.setattr(temporary_graphics, "recover_temporary_graphics", lambda logger: None)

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