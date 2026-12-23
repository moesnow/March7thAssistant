"""YaaGL 控制器：Retina 抓图比例判定、失焦时带回前台。macOS 接口全部用假对象。"""
import io
from types import SimpleNamespace

import pytest
from PIL import Image

from module.game import yaagl, yaagl_transport as transport
from module.game.yaagl_transport import GameWindow


def png(size, color=(200, 10, 20)):
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, format="PNG")
    return buffer.getvalue()


def window(number=101, pid=4321, width=1282, height=720):
    return GameWindow(number, pid, "wine64-preloader", "崩坏：星穹铁道", 300, 120, width, height)


class FakeGraphics:
    def __init__(self, frame=None, front=None, windows=None):
        self.frame = frame if frame is not None else png((2564, 1440))
        self.front = front
        self.windows = windows if windows is not None else [{"num": 101, "layer": 0}]
        self.region_calls = []

    def onscreen_windows(self):
        return self.windows

    def frontmost_number(self, windows):
        return self.front if self.front is not None else (windows[0]["num"] if windows else 0)

    def capture_window_png(self, number):
        return self.frame

    def capture_region_png(self, region):
        self.region_calls.append(region)
        return self.frame


@pytest.fixture
def controller_for(monkeypatch):
    focused = []
    monkeypatch.setattr(yaagl, "focus_game_window", lambda window: focused.append(window.pid) or True)

    def build(graphics, cfg=None):
        logs = []
        logger = SimpleNamespace(**{level: (lambda message, level=level: logs.append((level, message)))
                                    for level in ("debug", "info", "warning", "error")})
        controller = yaagl.YaaGLGameController(cfg or SimpleNamespace(start_game_timeout=1), logger=logger)
        controller.logs = logs
        controller._window = window()
        monkeypatch.setattr(yaagl, "core", lambda: graphics)
        monkeypatch.setattr(yaagl, "find_game_window", lambda: window())
        controller.status = focused
        return controller
    return build


def warnings(controller):
    return [message for level, message in controller.logs if level == "warning"]


def test_retina_frame_is_accepted_as_1920x1080(controller_for):
    """Retina 抓图是物理像素，边框还会多出几像素，不能因此要求用户改分辨率。"""
    controller = controller_for(FakeGraphics(frame=png((2564, 1440))))

    image, position, scale = controller.capture_frame()

    assert image.size == (1920, 1080) and scale == pytest.approx(1920 / 1282)
    assert position == (300, 120, 1920, 1080)
    assert warnings(controller) == []


def test_macos_title_bar_frame_is_cropped_to_16_9(controller_for):
    """游戏按 1920×1080 运行、窗口因 macOS 标题栏变成 1920×1112：裁掉标题栏后不该要求改分辨率。"""
    controller = controller_for(FakeGraphics(frame=png((1920, 1112))))
    controller._window = window(width=1920, height=1112)

    image, position, scale = controller.capture_frame()

    assert image.size == (1920, 1080) and scale == pytest.approx(1.0)
    assert position == (300, 152, 1920, 1080)
    assert warnings(controller) == []


def test_repeated_off_ratio_frames_warn_only_once(controller_for):
    controller = controller_for(FakeGraphics(frame=png((1280, 1024))))

    controller.capture_frame()
    controller.capture_frame()

    assert len(warnings(controller)) == 1
    assert "1920×1080" in warnings(controller)[0]


def test_capture_brings_the_game_window_back_to_front(controller_for):
    """Wine 会丢弃非聚焦窗口的键鼠事件，截图时顺手把游戏带回前台。"""
    controller = controller_for(FakeGraphics(front=777, windows=[{"num": 777, "layer": 0}, {"num": 101, "layer": 0}]))
    controller._focus_at = -10

    controller.capture_frame()

    assert controller.status == [4321]


def test_error_frame_does_not_steal_focus(controller_for):
    controller = controller_for(FakeGraphics(front=777, windows=[{"num": 777, "layer": 0}, {"num": 101, "layer": 0}]))
    controller._focus_at = -10

    assert controller.capture_error_frame()

    assert controller.status == []


def test_start_refuses_without_screen_recording(monkeypatch, controller_for):
    """没有屏幕录制权限时立即报错，而不是等一整轮启动超时。"""
    monkeypatch.setattr(yaagl, "ensure_supported_platform", lambda: None)
    monkeypatch.setattr(yaagl, "get_ui_profile", lambda _cfg: SimpleNamespace(name="pc_1080"))
    monkeypatch.setattr(yaagl, "screen_recording_allowed", lambda: False)
    controller = controller_for(FakeGraphics())

    with pytest.raises(yaagl.YaaGLError) as failed:
        controller.start_game_process()

    assert failed.value.code == "screen_capture_denied"
    assert "屏幕录制" in str(failed.value)


def test_start_refuses_without_accessibility(monkeypatch, controller_for):
    """没有辅助功能权限时键鼠事件不会生效，启动前就明确报错。"""
    monkeypatch.setattr(yaagl, "ensure_supported_platform", lambda: None)
    monkeypatch.setattr(yaagl, "get_ui_profile", lambda _cfg: SimpleNamespace(name="pc_1080"))
    monkeypatch.setattr(yaagl, "screen_recording_allowed", lambda: True)
    monkeypatch.setattr(yaagl, "accessibility_allowed", lambda: False)
    controller = controller_for(FakeGraphics())

    with pytest.raises(yaagl.YaaGLError) as failed:
        controller.start_game_process()

    assert failed.value.code == "accessibility_denied"
    assert "辅助功能" in str(failed.value)


def test_launcher_app_path_matches_the_installed_name(tmp_path, monkeypatch):
    """实际安装的可能是 "Yaagl HSR.app" 这类带后缀的名字。"""
    (tmp_path / "Safari.app").mkdir()
    (tmp_path / "Yaagl HSR.app").mkdir()
    monkeypatch.setattr(transport, "LAUNCHER_APP_DIRS", (str(tmp_path),))

    assert transport.launcher_app_path("").endswith("Yaagl HSR.app")
    assert transport.launcher_app_path(str(tmp_path / "Missing.app")) == ""


def test_find_game_pids_matches_starrail_in_wine_cmdline(monkeypatch):
    """YaaGL 的 Wine 进程名统一是 wine，只有命令行里带 StarRail.exe。"""
    import psutil

    class FakeProcess:
        def __init__(self, **info):
            self.pid = info["pid"]
            self.info = info

    monkeypatch.setattr(psutil, "process_iter", lambda attrs=None: [
        FakeProcess(pid=25494, name="wine", exe="/x/wine", cmdline=["StarRail.exe"]),
        FakeProcess(pid=25714, name="wine", exe="/x/wine", cmdline=["ZFGameBrowser.exe"]),
        FakeProcess(pid=11143, name="Yaagl", exe="/Applications/Yaagl HSR.app/Contents/MacOS/Yaagl",
                    cmdline=["Yaagl", "--path=/tmp"]),
    ])

    assert transport.find_game_pids() == [25494]


def test_capture_window_png_asks_for_the_window_itself(monkeypatch):
    """选项必须是 kCGWindowListOptionIncludingWindow(8)，否则会抓到整块屏幕。"""
    graphics = transport._CoreGraphics.__new__(transport._CoreGraphics)
    calls = {}

    class FakeCG:
        def CGWindowListCreateImage(self, rect, options, window_id, image_options):
            calls.update(options=options, window_id=window_id, image_options=image_options)
            return object()

    graphics.cg = FakeCG()
    monkeypatch.setattr(graphics, "image_to_png_bytes", lambda image: b"png")

    assert graphics.capture_window_png(3017) == b"png"
    assert calls == {"options": 1 << 3, "window_id": 3017, "image_options": 1}


def test_focus_game_window_needs_the_window_actually_in_front(monkeypatch):
    """Wine 进程无法靠 NSRunningApplication 激活，未真正到前台时不能算成功。"""
    monkeypatch.setattr(transport, "accessibility_allowed", lambda: False)
    monkeypatch.setattr(transport, "activate_app", lambda pid: True)
    monkeypatch.setattr(transport, "_window_is_front", lambda w: False)

    assert transport.focus_game_window(window(), verify_timeout=0) is False
