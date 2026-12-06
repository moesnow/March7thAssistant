"""ADB / 安卓云·星穹铁道运行中悬浮球误触检测与报错回归测试。"""
import importlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from PIL import Image
import psutil
import pytest

from module.automation.automation import Automation
from module.game import adb_cloud
from module.game.adb_transport import AdbError
from module.screen.screen import Screen
from tasks.base import task_steps


ROOT = Path(__file__).resolve().parents[2]


def ocr_line(text, x=120, y=200, width=220, height=28):
    return [[[x, y], [x + width, y], [x + width, y + height], [x, y + height]], (text, 0.99)]


REPORT_XJ0R_OCR = [
    ocr_line("返回登录页面", 24, 24),
    ocr_line("节点4", 510, 40),
    ocr_line("状态效果", 1150, 100),
    ocr_line("通行证ID:123456789", 60, 110),
    ocr_line("本次游戏：0小时7分钟", 60, 185),
    ocr_line("免费时长消耗中", 60, 225),
    ocr_line("畅玩卡：", 60, 445),
    ocr_line("开通", 520, 460),
    ocr_line("星云币时长", 60, 560),
    ocr_line("充值", 520, 570),
    ocr_line("免费时长：152分钟", 60, 675),
]


@pytest.mark.parametrize("config, expected", [
    (SimpleNamespace(control_backend="adb", adb_game_client="cloud"), True),
    (SimpleNamespace(control_backend="adb", adb_game_client="cn"), False),
    (SimpleNamespace(control_backend="adb", adb_game_client="bilibili"), False),
    (SimpleNamespace(control_backend="adb", adb_game_client="global"), False),
    (SimpleNamespace(control_backend="adb"), False),
    (SimpleNamespace(control_backend="cloud", adb_game_client="cloud"), False),
    (SimpleNamespace(control_backend="local", adb_game_client="cloud"), False),
    (SimpleNamespace(control_backend=None, cloud_game_enable=True, adb_game_client="cloud"), False),
])
def test_is_adb_cloud_mode_only_enables_for_adb_cloud_client(config, expected):
    assert adb_cloud.is_adb_cloud_mode(config) is expected


@pytest.mark.parametrize("texts", [
    [text for _, (text, _) in REPORT_XJ0R_OCR],
    ["本次游戏：15分钟", "畅玩卡生效中"],
    ["返回登录页面", "节点2"],
    ["星云币时长消耗中", "星云币时长", "充值"],
    ["畅玩卡：", "星云币时长", "免费时长：90分钟"],
    ["节点4", "通行证ID:123456789"],
])
def test_detects_cloud_floating_ball_drawer_variants(texts):
    assert adb_cloud.has_cloud_floating_ball_panel(texts) is True


@pytest.mark.parametrize("texts", [
    [],
    ["状态效果", "绯英", "强化"],
    ["通行证ID:123456789", "云星穹铁道", "开通畅玩卡", "星云币时长", "免费时长", "159分钟", "开始游戏"],
    ["通行证ID:123456789", "云·星穹铁道", "星云币时长", "免费时长"],
    ["计费提示", "本次游戏将使用畅玩卡无限畅玩", "进入游戏(9s)"],
    ["是否使用星云币时长进入游戏", "确认使用", "暂不使用"],
    ["正在排队", "前方还有 12 人", "退出排队", "畅玩卡", "星云币时长"],
    ["请选择排队队列", "普通队列", "星云币时长快速通道队列"],
    ["确认退出游戏", "继续游戏", "退出游戏"],
])
def test_ignores_lobby_dialogs_and_normal_game_screens(texts):
    assert adb_cloud.has_cloud_floating_ball_panel(texts) is False


@pytest.fixture
def screen_env(monkeypatch):
    screen_module = importlib.import_module("module.screen.screen")
    automation_module = importlib.import_module("module.automation.automation")
    monkeypatch.setattr(psutil, "virtual_memory", lambda: SimpleNamespace(available=0))
    monkeypatch.setattr(screen_module, "time", SimpleNamespace(sleep=lambda _: None, monotonic=lambda: 100.0))

    def build(*, backend="adb", client="cloud", ocr_rows=()):
        config = SimpleNamespace(
            control_backend=backend,
            ui_profile="touch_720" if backend == "adb" else "pc_1080",
            adb_game_client=client,
            cloud_game_enable=(backend == "cloud"),
        )
        monkeypatch.setattr(screen_module, "cfg", config)
        monkeypatch.setattr(automation_module, "cfg", config)
        ocr_mock = Mock(return_value=list(ocr_rows))
        monkeypatch.setattr(adb_cloud.ocr, "recognize_multi_lines", ocr_mock)

        auto = object.__new__(Automation)
        auto.logger = Mock()
        auto.img_cache = {}
        auto._is_debug_enabled = lambda: False
        captures = []
        size = (1280, 720) if backend == "adb" else (1920, 1080)

        def capture(crop=(0, 0, 1, 1), *args, **kwargs):
            captures.append(crop)
            frame = Image.new("RGB", size, (35, 35, 35))
            if crop != (0, 0, 1, 1):
                w, h = max(1, int(crop[2] * size[0])), max(1, int(crop[3] * size[1]))
                frame = frame.crop((0, 0, w, h))
            auto.screenshot = frame
            auto.screenshot_pos = (0, 0, frame.width, frame.height)
            auto.screenshot_scale_factor = 1
            return frame, auto.screenshot_pos, 1

        auto.take_screenshot = capture
        auto.mouse_click = Mock(return_value=True)
        auto.press_key = Mock()
        monkeypatch.setattr(screen_module, "auto", auto)

        profile_path = "assets/touch_720/screens.json" if backend == "adb" else "assets/config/screens.json"
        screen = object.__new__(Screen)
        screen.__init__(ROOT / profile_path, Mock())
        screen.screen_map = {key: value for key, value in screen.screen_map.items() if key in ("main", "menu")}
        return screen, auto, captures, ocr_mock

    return build


def test_adb_cloud_unknown_screen_stops_quickly_when_floating_ball_detected(screen_env):
    screen, _, captures, ocr_mock = screen_env(backend="adb", client="cloud", ocr_rows=REPORT_XJ0R_OCR)

    with pytest.raises(AdbError) as error:
        screen.ensure_current_screen_is_clean()

    assert error.value.code == "cloud_floating_ball"
    assert "悬浮球" in str(error.value) and "不遮挡任何按钮" in str(error.value)
    # 连续两帧未识别出游戏界面后即判定，不再空等 10 轮超时。
    assert len(captures) == 2
    ocr_mock.assert_called_once()
    screen.logger.error.assert_called_once_with(str(error.value))


def test_adb_cloud_startup_probe_with_autotry_false_does_not_check_floating_ball(screen_env):
    screen, _, captures, ocr_mock = screen_env(backend="adb", client="cloud", ocr_rows=REPORT_XJ0R_OCR)

    assert screen.get_current_screen(autotry=False, max_retries=1) is False

    assert len(captures) == 1
    ocr_mock.assert_not_called()


def test_adb_cloud_screen_switch_timeout_reports_floating_ball(screen_env):
    screen, auto, captures, ocr_mock = screen_env(backend="adb", client="cloud", ocr_rows=REPORT_XJ0R_OCR)
    # 模拟切换等待期间最后一次截图是局部裁剪图，报错兜底应补截整屏再检测。
    auto.screenshot = Image.new("RGB", (200, 100), (0, 0, 0))

    with pytest.raises(AdbError) as error:
        screen.log_and_raise("无法切换到 手机菜单", "无法切换到指定游戏界面")

    assert error.value.code == "cloud_floating_ball"
    assert captures == [(0, 0, 1, 1)]
    ocr_mock.assert_called_once()


@pytest.mark.parametrize("backend, client", [
    ("adb", "cn"),
    ("cloud", "cloud"),
    ("local", "cloud"),
])
def test_non_adb_cloud_modes_never_run_floating_ball_detection(screen_env, backend, client):
    screen, _, _, ocr_mock = screen_env(backend=backend, client=client, ocr_rows=REPORT_XJ0R_OCR)

    with pytest.raises(RuntimeError, match="无法切换到指定游戏界面"):
        screen.log_and_raise("无法切换到 手机菜单", "无法切换到指定游戏界面")

    ocr_mock.assert_not_called()


def test_optional_reward_escalates_to_cloud_floating_ball_error(monkeypatch):
    config = SimpleNamespace(control_backend="adb", ui_profile="touch_720", adb_game_client="cloud")
    frame = Image.new("RGB", (1280, 720), (20, 20, 20))
    fake_auto = SimpleNamespace(screenshot=frame, take_screenshot=Mock(return_value=(frame, (0, 0, 1280, 720), 1)))
    monkeypatch.setattr(task_steps, "cfg", config)
    monkeypatch.setattr(task_steps, "auto", fake_auto)
    monkeypatch.setattr(adb_cloud.ocr, "recognize_multi_lines", Mock(return_value=REPORT_XJ0R_OCR))
    warning = Mock()
    error_log = Mock()
    monkeypatch.setattr(task_steps.log, "warning", warning)
    monkeypatch.setattr(task_steps.log, "error", error_log)

    with pytest.raises(AdbError) as error:
        with task_steps.optional_reward("委托奖励"):
            raise RuntimeError("未确认委托可领或派遣中的状态")

    assert error.value.code == "cloud_floating_ball"
    warning.assert_not_called()
    error_log.assert_called_once_with(str(error.value))


def test_run_steps_escalates_final_step_false_to_cloud_floating_ball_error(monkeypatch):
    config = SimpleNamespace(control_backend="adb", ui_profile="touch_720", adb_game_client="cloud")
    frame = Image.new("RGB", (1280, 720), (20, 20, 20))
    fake_auto = SimpleNamespace(screenshot=frame, take_screenshot=Mock(return_value=(frame, (0, 0, 1280, 720), 1)))
    monkeypatch.setattr(task_steps, "cfg", config)
    monkeypatch.setattr(task_steps, "auto", fake_auto)
    monkeypatch.setattr(adb_cloud.ocr, "recognize_multi_lines", Mock(return_value=REPORT_XJ0R_OCR))
    monkeypatch.setattr(task_steps.log, "error", Mock())

    with pytest.raises(AdbError) as error:
        task_steps.run_steps([("每日实训", lambda: False)])

    assert error.value.code == "cloud_floating_ball"
