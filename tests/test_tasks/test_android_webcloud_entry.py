"""安卓网页版 WebView 云游戏（pc_1080）Python 入口、白名单、配置、步骤编排与脱敏单测。"""
import importlib.util
import json
from pathlib import Path
import re
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PIL import Image
from ruamel.yaml import YAML

import module.automation
import module.automation.automation as automation_module
import module.game
import module.localization
import module.ocr
import module.screen
from module.config import cfg
from module.logger import log
from tasks.daily.buildtarget import BuildTarget
from tasks.daily.daily import Daily
from tasks.daily.redemption import Redemption
from tasks.power.policy import PowerError, SupportDemand
from tasks.power.power import Power
import tasks.reward as pc_reward
from tasks.weekly.echoofwar import Echoofwar
from utils.pause import RunStopRequested
from utils.privacy import mask_pc_frame
from utils.tasks import ANDROID_WEBCLOUD_TASKS, task_is_supported


ROOT = Path(__file__).resolve().parents[2]
ENTRY = ROOT / "Android" / "app" / "src" / "main" / "python" / "android_task.py"


@pytest.fixture(scope="module")
def entry():
    spec = importlib.util.spec_from_file_location("android_task_webcloud_under_test", ENTRY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def make_payload(entry, **changes):
    values = dict.fromkeys(entry.SETTING_KEYS, False)
    values.update({
        "instance_type": "拟造花萼（金）",
        "instance_names": {
            "拟造花萼（金）": "回忆之蕾",
            "拟造花萼（赤）": "收容舱段",
            "凝滞虚影": "空海之形",
            "侵蚀隧洞": "睿治之径",
            "饰品提取": "永恒笑剧",
            "历战余响": "毁灭的开端",
        },
        "instance_names_challenge_count": {
            "拟造花萼（金）": 6,
            "拟造花萼（赤）": 6,
            "凝滞虚影": 4,
            "侵蚀隧洞": 4,
            "饰品提取": 4,
            "历战余响": 3,
        },
        "power_plan": [],
        "instance_team_number": "6",
        "instance_teams": [],
        "borrow_friends": [],
        "borrow_scroll_times": 10,
        "echo_of_war_start_day_of_week": 1,
        "build_target_scheme": "instance",
        "build_target_ornament_weekly_count": 1,
        "redemption_code": [],
        "already_used_codes": [],
        "adb_game_client": "cn",
        "cloud_game_max_queue_time": 60,
    })
    values.update(changes)
    return json.dumps(values, ensure_ascii=False)


class Bridge:
    """记录 Python 回调到 Kotlin TaskRun 的事件。"""

    def __init__(self, cancelled=False):
        self.cancelled = cancelled
        self.calls = []
        self.steps = []
        self.summary = None
        self.progress = None
        self.progress_history = []

    def isCancelled(self):
        return self.cancelled

    def log(self, time_ms, level, category, message, heading):
        self.calls.append(("log", level, message))

    def reportStep(self, name, state, detail):
        self.steps.append((name, state, detail))

    def reportSummary(self, text):
        self.summary = text

    def reportProgress(self, text):
        parsed = json.loads(text)
        self.progress = parsed
        self.progress_history.append(parsed)
        self.calls.append(("progress", parsed))

    def cleaning(self):
        self.calls.append(("cleaning",))

    def __getattr__(self, name):
        return lambda *args: self.calls.append((name, *args))


class FakeInputHandler:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True

    def __getattr__(self, name):
        return lambda *args, **kwargs: True


class FakeWebCloudController:
    def __init__(self, *, frame=None, passport_rect=None, with_finish_run=True):
        self.frame = frame if frame is not None else Image.new("RGB", (1920, 1080), "white")
        self.passport_rect = passport_rect
        self.attached = None
        self.started = False
        self.entered = False
        self.finished = None
        self.stopped = False
        self.frame_sequence = 7
        self.input_handler = FakeInputHandler()
        if with_finish_run:
            self.finish_run = self._finish_run

    def attach_web_host(self, web_host, bridge):
        self.attached = (web_host, bridge)

    def get_input_handler(self):
        return self.input_handler

    def get_resolution(self):
        return (1920, 1080)

    def capture_frame(self, crop=(0, 0, 1, 1), prefer_frame=True):
        return self.frame, (0, 0, self.frame.width, self.frame.height), 1.0

    def start_game_process(self):
        self.started = True
        return True

    def enter_cloud_game(self):
        self.entered = True
        return True

    def _finish_run(self, graceful=True):
        self.finished = graceful

    def stop_game(self):
        self.stopped = True


@pytest.fixture
def webcloud_env(monkeypatch, tmp_path):
    """隔离 cfg、OCR、auto、screen 与 get_game_controller，供单测用假控制器驱动网页云游戏入口。"""
    saved_config = dict(cfg.config)
    saved_config_path = cfg.config_path
    saved_connection = module.automation.auto.connection
    saved_input_handler = module.automation.auto.input_handler
    monkeypatch.setattr(cfg, "config_path", str(tmp_path / "config.yaml"))
    monkeypatch.setattr(module.localization, "load_language", lambda language: None)
    monkeypatch.setattr(module.ocr.ocr, "instance_ocr", Mock())
    monkeypatch.setattr(module.ocr.ocr, "exit_ocr", Mock())
    monkeypatch.setattr(module.ocr.ocr, "recognize_multi_lines", Mock(return_value=[]))
    monkeypatch.setattr(module.screen.screen, "reload_profile", Mock())

    def _default_get_current_screen(*args, **kwargs):
        module.screen.screen.current_screen = "main"
        return True

    monkeypatch.setattr(module.screen.screen, "get_current_screen", _default_get_current_screen)

    def install(controller):
        def get_controller(backend=None):
            return controller

        monkeypatch.setattr(module.game, "get_game_controller", get_controller)
        monkeypatch.setattr(automation_module, "get_game_controller", get_controller)
        return controller

    yield install

    cfg.config_path = saved_config_path
    cfg.config.clear()
    cfg.config.update(saved_config)
    module.automation.auto.connection = saved_connection
    module.automation.auto.input_handler = saved_input_handler


# ==================== 1. 任务支持白名单 ====================


def test_task_is_supported_android_webcloud_whitelist(monkeypatch):
    monkeypatch.setattr(sys, "platform", "android")
    cloud_cfg = SimpleNamespace(control_backend="cloud", ui_profile="pc_1080", cloud_game_enable=False)

    assert ANDROID_WEBCLOUD_TASKS == frozenset({"routine", "daily", "power"})
    for allowed in ("routine", "daily", "power"):
        assert task_is_supported(allowed, cloud_cfg) is True
    for blocked in (
        "main", "redemption", "unknowable", "unknowabletemp", "kitchen",
        "app_update", "notify", "adb_check", "currencywars", "divergent",
        "fight", "universe", "forgottenhall", "purefiction", "apocalyptic",
        "game", "screen_test", "workflow",
    ):
        assert task_is_supported(blocked, cloud_cfg) is False


def test_task_is_supported_preserves_desktop_and_android_adb(monkeypatch):
    monkeypatch.setattr(sys, "platform", "android")
    adb_cfg = SimpleNamespace(control_backend="adb", ui_profile="touch_720", cloud_game_enable=False)
    for allowed in ("main", "routine", "daily", "power", "redemption", "game"):
        assert task_is_supported(allowed, adb_cfg) is True
    assert task_is_supported("currencywars", adb_cfg) is False

    monkeypatch.setattr(sys, "platform", "win32")
    pc_cloud_cfg = SimpleNamespace(control_backend="cloud", ui_profile="pc_1080", cloud_game_enable=True)
    for allowed in ("main", "routine", "daily", "power", "unknowable", "kitchen", "currencywars", "workflow"):
        assert task_is_supported(allowed, pc_cloud_cfg) is True


# ==================== 2. 配置键与 build_settings 对齐 ====================


def test_webcloud_fixed_settings_align_with_template_and_kotlin_to_settings(entry):
    template = YAML(typ="safe").load((ROOT / "assets/config/config.example.yaml").read_text(encoding="utf-8"))
    assert entry.WEBCLOUD_FIXED_SETTINGS.keys() <= template.keys()
    assert not (entry.SETTING_KEYS & entry.WEBCLOUD_FIXED_SETTINGS.keys())

    kotlin = (ROOT / "Android/app/src/main/kotlin/top/m7a/TaskModel.kt").read_text(encoding="utf-8")
    block = re.search(r"fun TaskConfig\.toSettings\(catalog: Catalog\): Map<String, Any> = linkedMapOf\((.*?)\n\)", kotlin, re.S)
    assert block is not None
    kotlin_keys = set(re.findall(r'^\s+"([a-z0-9_]+)"\s+to\s+', block[1], re.M))
    assert kotlin_keys == set(entry.SETTING_KEYS)

    settings = entry.build_settings(make_payload(entry, power_enable=True), run_mode="WEBVIEW_CLOUD")
    assert settings.keys() == entry.SETTING_KEYS | entry.WEBCLOUD_FIXED_SETTINGS.keys()
    assert settings["control_backend"] == "cloud"
    assert settings["ui_profile"] == "pc_1080"
    assert settings["notification_enable"] is False
    assert settings["game_optimization_enable"] is True
    assert settings["reward_achievement_enable"] is False
    assert settings["daily_memory_one_enable"] is False
    assert settings["activity_enable"] is False
    assert settings["break_down_level_four_relicset"] is False
    assert settings["cloud_game_login_timeout"] == 10

    adb_settings = entry.build_settings(make_payload(entry))
    assert adb_settings["control_backend"] == "adb"
    assert adb_settings["ui_profile"] == "touch_720"

    with pytest.raises(ValueError, match="不支持的运行方式"):
        entry.build_settings(make_payload(entry), run_mode="UNKNOWN")


# ==================== 3. mask_pc_frame 动态 passport_rect ====================


def test_mask_pc_frame_applies_dynamic_passport_rect_and_fallback():
    image = Image.new("RGB", (1920, 1080), "white")
    # 即使 OCR 文本不是大厅关键词，动态 passport_rect 仍必须被涂黑。
    lines = [[[[100, 100], [200, 100], [200, 130], [100, 130]], ("普通画面文字", 0.99)]]
    masked = mask_pc_frame(image, lines, passport_rect={"x": 0.60, "y": 0.40, "w": 0.10, "h": 0.05})
    assert masked
    # 动态 passport_rect 中心 (1248, 459) 已涂黑
    assert image.getpixel((1248, 459)) == (0, 0, 0)
    # 固定 PC UID 左下角已涂黑
    assert image.getpixel((50, 1050)) == (0, 0, 0)
    # 非敏感中心区域未受影响
    assert image.getpixel((960, 200)) == (255, 255, 255)

    # 非法 passport_rect 安全忽略，同时保留兜底遮挡（lines=None 时兜底遮 PC_CLOUD_PASSPORT_REGION）。
    fallback_image = Image.new("RGB", (1920, 1080), "white")
    mask_pc_frame(fallback_image, None, passport_rect={"x": -1, "y": 0, "w": 0, "h": float("nan")})
    assert fallback_image.getpixel((1750, 825)) == (0, 0, 0)


# ==================== 4. 网页版入口运行编排（假控制器） ====================


def test_webcloud_routine_flat_steps_summary_and_progress(entry, webcloud_env, monkeypatch, tmp_path):
    controller = webcloud_env(FakeWebCloudController())
    order = []

    def fake_redeem():
        order.append("redemption")
        cfg.set_value("already_used_codes", ["NEWCODE"])
        return True

    def fake_build_target():
        order.append("build_target")
        return True

    def fake_support(*, full_run=False):
        order.append(("support", full_run))
        return SupportDemand(True)

    def fake_echo(*, support=None):
        order.append(("echo", bool(support and support.pending)))
        cfg.set_value("echo_of_war_timestamp", 1700000100.0)
        return True

    def fake_power(skip_weekly_cleanup=False, *, support=None, on_summary=None):
        order.append(("power", skip_weekly_cleanup, bool(support and support.pending)))
        cfg.set_value("power_plan", [["拟造花萼（金）", "回忆之蕾", 2]])
        if on_summary is not None:
            on_summary("已完成 4 次挑战，剩余开拓力 20/300")
        return True

    def fake_reward():
        order.append("reward")
        return True

    def fake_daily(*, full_run=False, on_summary=None):
        order.append(("daily", full_run))
        cfg.set_value("last_run_timestamp", 1700000200.0)
        if on_summary is not None:
            on_summary("每日实训活跃度 500/500")
        return True

    monkeypatch.setattr(Redemption, "get", staticmethod(fake_redeem))
    monkeypatch.setattr(BuildTarget, "init_build_targets", staticmethod(fake_build_target))
    monkeypatch.setattr(Daily, "support_demand", staticmethod(fake_support))
    monkeypatch.setattr(Echoofwar, "start", staticmethod(fake_echo))
    monkeypatch.setattr(Power, "run", staticmethod(fake_power))
    monkeypatch.setattr(pc_reward, "start", fake_reward)
    monkeypatch.setattr(Daily, "run", staticmethod(fake_daily))

    bridge = Bridge()
    web_host = object()
    payload = make_payload(
        entry,
        power_enable=True,
        build_target_enable=True,
        echo_of_war_enable=True,
        reward_enable=True,
        reward_redemption_code_enable=True,
        reward_mail_enable=True,
        reward_quest_enable=True,
        daily_enable=True,
    )

    result = entry.run(
        str(ROOT), "tok", 34, "14", "Pixel", False, "ROUTINE",
        payload, False, True, "zh_CN", bridge,
        run_mode="WEBVIEW_CLOUD", web_host=web_host,
    )

    assert result == "success"
    assert controller.attached == (web_host, bridge)
    assert controller.started is True and controller.entered is True
    assert controller.finished is True
    call_names = [call[0] for call in bridge.calls]
    assert "webPageReady" in call_names and "gameReady" in call_names
    assert call_names.index("webPageReady") < call_names.index("gameReady")
    assert "cleaning" in call_names and "webExitConfirmed" in call_names
    assert call_names.index("cleaning") < call_names.index("webExitConfirmed")
    assert order == [
        "redemption",
        "build_target",
        ("support", False),
        ("echo", True),
        ("power", True, True),
        "reward",
        ("daily", False),
    ]
    assert bridge.steps == [
        ("兑换码", "started", None),
        ("兑换码", "succeeded", None),
        ("培养目标", "started", None),
        ("培养目标", "succeeded", None),
        ("查询支援实训", "started", None),
        ("查询支援实训", "succeeded", None),
        ("历战余响", "started", None),
        ("历战余响", "succeeded", None),
        ("清体力", "started", None),
        ("清体力", "succeeded", "已完成 4 次挑战，剩余开拓力 20/300"),
        ("日常领奖", "started", None),
        ("日常领奖", "succeeded", None),
        ("每日实训", "started", None),
        ("每日实训", "succeeded", "每日实训活跃度 500/500"),
    ]
    assert bridge.summary == "已完成 4 次挑战，剩余开拓力 20/300；每日实训活跃度 500/500"
    assert bridge.progress["already_used_codes"] == ["NEWCODE"]
    assert bridge.progress["power_plan"] == [["拟造花萼（金）", "回忆之蕾", 2]]
    assert bridge.progress["echo_of_war_timestamp"] == 1700000100.0
    assert bridge.progress["last_run_timestamp"] == 1700000200.0
    # 每批进度更新都即时回写 + 收尾兜底回写
    assert len(bridge.progress_history) >= 5


def test_webcloud_routine_skips_disabled_steps_and_reports_off_table_support_failure(entry, webcloud_env, monkeypatch):
    webcloud_env(FakeWebCloudController())
    monkeypatch.setattr(Daily, "support_demand", staticmethod(Mock(side_effect=RuntimeError("实训页超时"))))
    monkeypatch.setattr(module.screen.screen, "change_to", Mock())
    monkeypatch.setattr(Power, "run", staticmethod(lambda skip_weekly_cleanup=False, *, support=None, on_summary=None: True))
    monkeypatch.setattr(Daily, "run", staticmethod(lambda *, full_run=False, on_summary=None: True))

    bridge = Bridge()
    payload = make_payload(
        entry,
        power_enable=True,
        build_target_enable=False,
        echo_of_war_enable=False,
        reward_enable=False,
        daily_enable=True,
    )

    result = entry.run(
        str(ROOT), "tok", 34, "14", "Pixel", False, "ROUTINE",
        payload, False, True, "zh_CN", bridge,
        run_mode="WEBVIEW_CLOUD", web_host=object(),
    )

    assert result == "task_failed"
    step_names_and_states = [(name, state) for name, state, _ in bridge.steps]
    assert step_names_and_states == [
        ("查询支援实训", "started"),
        ("查询支援实训", "failed"),
        ("清体力", "started"),
        ("清体力", "succeeded"),
        ("每日实训", "started"),
        ("每日实训", "succeeded"),
    ]
    failed_detail = bridge.steps[1][2]
    assert failed_detail and "实训页超时" in failed_detail


def test_webcloud_daily_and_power_single_tasks(entry, webcloud_env, monkeypatch):
    webcloud_env(FakeWebCloudController())

    # DAILY 成功
    monkeypatch.setattr(
        Daily, "run",
        staticmethod(lambda *, full_run=False, on_summary=None: (on_summary("每日实训活跃度 500/500") if on_summary else None) or True),
    )
    bridge = Bridge()
    assert entry.run(
        str(ROOT), "tok", 34, "14", "Pixel", False, "DAILY",
        make_payload(entry, daily_enable=True), False, True, "zh_CN", bridge,
        run_mode="WEBVIEW_CLOUD", web_host=object(),
    ) == "success"
    assert bridge.steps == [
        ("每日实训", "started", None),
        ("每日实训", "succeeded", "每日实训活跃度 500/500"),
    ]
    assert bridge.summary == "每日实训活跃度 500/500"

    # POWER 成功并验证 skip_weekly_cleanup=True
    received_args = []

    def fake_power(skip_weekly_cleanup=False, *, support=None, on_summary=None):
        received_args.append(skip_weekly_cleanup)
        if on_summary:
            on_summary("已完成 2 次挑战，剩余开拓力 60/300")
        return True

    monkeypatch.setattr(Power, "run", staticmethod(fake_power))
    bridge2 = Bridge()
    assert entry.run(
        str(ROOT), "tok", 34, "14", "Pixel", False, "POWER",
        make_payload(entry, power_enable=True), False, True, "zh_CN", bridge2,
        run_mode="WEBVIEW_CLOUD", web_host=object(),
    ) == "success"
    assert received_args == [True]
    assert bridge2.steps == [
        ("清体力", "started", None),
        ("清体力", "succeeded", "已完成 2 次挑战，剩余开拓力 60/300"),
    ]
    assert bridge2.summary == "已完成 2 次挑战，剩余开拓力 60/300"

    # POWER 抛出非致命 PowerError -> 记录失败原因并返回 task_failed
    monkeypatch.setattr(Power, "run", staticmethod(Mock(side_effect=PowerError("未配置有效的副本"))))
    bridge3 = Bridge()
    assert entry.run(
        str(ROOT), "tok", 34, "14", "Pixel", False, "POWER",
        make_payload(entry, power_enable=True), False, True, "zh_CN", bridge3,
        run_mode="WEBVIEW_CLOUD", web_host=object(),
    ) == "task_failed"
    assert bridge3.steps[0] == ("清体力", "started", None)
    assert bridge3.steps[1][0:2] == ("清体力", "failed")
    assert "未配置有效的副本" in (bridge3.steps[1][2] or "")


def test_webcloud_rejects_unsupported_task(entry, webcloud_env):
    controller = webcloud_env(FakeWebCloudController())
    bridge = Bridge()

    result = entry.run(
        str(ROOT), "tok", 34, "14", "Pixel", False, "REDEEM",
        make_payload(entry), False, True, "zh_CN", bridge,
        run_mode="WEBVIEW_CLOUD", web_host=object(),
    )

    assert result == "unsupported_task"
    assert controller.attached is None
    assert controller.started is False


def test_webcloud_cancellation_and_stop_game_fallback(entry, webcloud_env, monkeypatch):
    # 1. 有 finish_run 时，中途取消传 graceful=False
    controller = webcloud_env(FakeWebCloudController(with_finish_run=True))
    bridge = Bridge()

    def cancel_during_daily(*, full_run=False, on_summary=None):
        bridge.cancelled = True
        raise RunStopRequested()

    monkeypatch.setattr(Daily, "run", staticmethod(cancel_during_daily))
    result = entry.run(
        str(ROOT), "tok", 34, "14", "Pixel", False, "DAILY",
        make_payload(entry, daily_enable=True), False, True, "zh_CN", bridge,
        run_mode="WEBVIEW_CLOUD", web_host=object(),
    )
    assert result == "stopped"
    assert controller.finished is False
    assert ("cleaning",) in bridge.calls

    # 2. 没有 finish_run 时回退 stop_game()
    fallback_controller = webcloud_env(FakeWebCloudController(with_finish_run=False))
    bridge2 = Bridge()
    monkeypatch.setattr(Daily, "run", staticmethod(lambda *, full_run=False, on_summary=None: True))
    result2 = entry.run(
        str(ROOT), "tok", 34, "14", "Pixel", False, "DAILY",
        make_payload(entry, daily_enable=True), False, True, "zh_CN", bridge2,
        run_mode="WEBVIEW_CLOUD", web_host=object(),
    )
    assert result2 == "success"
    assert fallback_controller.stopped is True
    assert ("webExitConfirmed",) in bridge2.calls


def test_webcloud_exit_confirmed_skipped_when_cleanup_fails_or_returns_false(entry, webcloud_env, monkeypatch):
    monkeypatch.setattr(Daily, "run", staticmethod(lambda *, full_run=False, on_summary=None: True))

    # 1. finish_run 抛出异常时不报 webExitConfirmed
    raising_controller = webcloud_env(FakeWebCloudController())
    raising_controller.finish_run = Mock(side_effect=RuntimeError("退出串流超时"))
    bridge1 = Bridge()
    assert entry.run(
        str(ROOT), "tok", 34, "14", "Pixel", False, "DAILY",
        make_payload(entry, daily_enable=True), False, True, "zh_CN", bridge1,
        run_mode="WEBVIEW_CLOUD", web_host=object(),
    ) == "success"
    assert ("webPageReady",) in bridge1.calls
    assert ("webExitConfirmed",) not in bridge1.calls

    # 2. finish_run 返回 False 时不报 webExitConfirmed
    false_controller = webcloud_env(FakeWebCloudController())
    false_controller.finish_run = Mock(return_value=False)
    bridge2 = Bridge()
    assert entry.run(
        str(ROOT), "tok", 34, "14", "Pixel", False, "DAILY",
        make_payload(entry, daily_enable=True), False, True, "zh_CN", bridge2,
        run_mode="WEBVIEW_CLOUD", web_host=object(),
    ) == "success"
    assert ("webExitConfirmed",) not in bridge2.calls

    # 3. 任务不被支持（controller 为 None）时不报 webPageReady 也不报 webExitConfirmed
    webcloud_env(FakeWebCloudController())
    bridge3 = Bridge()
    assert entry.run(
        str(ROOT), "tok", 34, "14", "Pixel", False, "REDEEM",
        make_payload(entry), False, True, "zh_CN", bridge3,
        run_mode="WEBVIEW_CLOUD", web_host=object(),
    ) == "unsupported_task"
    assert ("webPageReady",) not in bridge3.calls
    assert ("webExitConfirmed",) not in bridge3.calls


def test_webcloud_propagates_controller_error_code(entry, webcloud_env):
    class FakeWebCloudError(RuntimeError):
        def __init__(self, code, message):
            super().__init__(message)
            self.code = code

    controller = webcloud_env(FakeWebCloudController())
    controller.enter_cloud_game = Mock(side_effect=FakeWebCloudError("cloud_queue_timeout", "排队超时"))
    bridge = Bridge()

    result = entry.run(
        str(ROOT), "tok", 34, "14", "Pixel", False, "DAILY",
        make_payload(entry, daily_enable=True), False, True, "zh_CN", bridge,
        run_mode="WEBVIEW_CLOUD", web_host=object(),
    )

    assert result == "cloud_queue_timeout"
    assert controller.finished is True


def test_webcloud_error_frame_1080p_masked_with_dynamic_passport_rect(entry, webcloud_env, monkeypatch, tmp_path):
    frame = Image.new("RGB", (1920, 1080), (240, 240, 240))
    passport_rect = {"x": 0.70, "y": 0.50, "w": 0.12, "h": 0.04}
    controller = webcloud_env(FakeWebCloudController(frame=frame, passport_rect=passport_rect))
    monkeypatch.setattr(module.ocr.ocr, "recognize_multi_lines", Mock(return_value=[
        [[[400, 300], [600, 300], [600, 340], [400, 340]], ("UID:100123456", 0.99)],
    ]))

    def fail_daily(*, full_run=False, on_summary=None):
        controller.capture_frame()
        log.error("识别副本失败")
        return False

    monkeypatch.setattr(Daily, "run", staticmethod(fail_daily))
    frames_dir = tmp_path / "frames"
    bridge = Bridge()

    result = entry.run(
        str(ROOT), "tok", 34, "14", "Pixel", False, "DAILY",
        make_payload(entry, daily_enable=True), False, True, "zh_CN", bridge,
        frames_dir=str(frames_dir), run_mode="WEBVIEW_CLOUD", web_host=object(),
    )

    assert result == "task_failed"
    assert "capture_frame" not in vars(controller)
    index = json.loads((frames_dir / "frames.json").read_text(encoding="utf-8"))
    assert len(index) == 1
    assert index[0]["file"] == "error-1.png"
    assert index[0]["ocr"] is True
    with Image.open(frames_dir / "error-1.png") as saved:
        assert saved.size == (1920, 1080)
        # 左下固定 PC UID 区域涂黑
        assert saved.getpixel((50, 1050)) == (0, 0, 0)
        # 动态 passport_rect 区域中心 (1459, 561) 涂黑
        assert saved.getpixel((1459, 561)) == (0, 0, 0)
        # OCR 识别到的 UID 文本区域中心 (500, 320) 涂黑
        assert saved.getpixel((500, 320)) == (0, 0, 0)
        # 无敏感内容的区域保持原色
        assert saved.getpixel((960, 200)) == (240, 240, 240)


def test_webcloud_error_frame_ignores_720p_and_skips_sensitive_login_screen(entry, webcloud_env, monkeypatch, tmp_path):
    # 1. 720p 画面在网页版（1920x1080）下不会被缓存为整屏错误帧
    wrong_size_controller = webcloud_env(FakeWebCloudController(frame=Image.new("RGB", (1280, 720), "white")))

    def fail_wrong_size(*, full_run=False, on_summary=None):
        wrong_size_controller.capture_frame()
        log.error("尺寸不匹配")
        return False

    monkeypatch.setattr(Daily, "run", staticmethod(fail_wrong_size))
    wrong_dir = tmp_path / "wrong_size"
    entry.run(
        str(ROOT), "tok", 34, "14", "Pixel", False, "DAILY",
        make_payload(entry, daily_enable=True), False, True, "zh_CN", Bridge(),
        frames_dir=str(wrong_dir), run_mode="WEBVIEW_CLOUD", web_host=object(),
    )
    assert not wrong_dir.exists()

    # 2. 命中登录页关键词（fail-closed）时不得落盘
    class FakeWebCloudError(RuntimeError):
        def __init__(self, code, message):
            super().__init__(message)
            self.code = code

    login_controller = webcloud_env(FakeWebCloudController(frame=Image.new("RGB", (1920, 1080), "white")))
    login_controller.enter_cloud_game = Mock(side_effect=FakeWebCloudError("webview_not_logged_in", "webview_not_logged_in: 尚未登录"))
    monkeypatch.setattr(module.ocr.ocr, "recognize_multi_lines", Mock(side_effect=RuntimeError("ocr unavailable")))
    login_dir = tmp_path / "login_frames"
    bridge = Bridge()

    result = entry.run(
        str(ROOT), "tok", 34, "14", "Pixel", False, "DAILY",
        make_payload(entry, daily_enable=True), False, True, "zh_CN", bridge,
        frames_dir=str(login_dir), run_mode="WEBVIEW_CLOUD", web_host=object(),
    )
    assert result == "webview_not_logged_in"
    assert not login_dir.exists()
    assert any("跳过保存" in call[2] for call in bridge.calls if call[0] == "log")


def test_pc_daily_and_power_on_summary_plumbing(webcloud_env, monkeypatch):
    from tasks.reward.quest import Quest
    from tasks.daily.training import TrainingCards

    cfg.set_values({
        "control_backend": "cloud",
        "ui_profile": "pc_1080",
        "daily_enable": True,
        "daily_material_enable": False,
        "daily_memory_one_enable": False,
        "reward_enable": True,
        "reward_quest_enable": True,
        "power_plan": [],
        "power_plan_continue": True,
        "build_target_enable": False,
        "instance_type": "拟造花萼（金）",
        "instance_names": {"拟造花萼（金）": "回忆之蕾"},
    })

    # 1. Daily.run -> Quest.settle 透传 on_summary
    monkeypatch.setattr(Quest, "scan", staticmethod(lambda collect, *, read_tasks=True: (500, TrainingCards({}), 0)))
    monkeypatch.setattr("tasks.reward.quest.claimable_milestones", lambda *args, **kwargs: ())
    daily_summaries = []
    assert Daily.run(on_summary=daily_summaries.append) is True
    assert daily_summaries == ["每日实训活跃度 500/500"]

    # 2. Power.run -> _run_instance / _run_batches 通过 ContextVar 回传结算次数与剩余开拓力
    def fake_batches(instance_type, name, planned, balance, *, support=None, immersifier_only=False):
        balance.append(60)
        yield 2

    monkeypatch.setattr(Power, "_run_batches", staticmethod(fake_batches))
    power_summaries = []
    assert Power.run(skip_weekly_cleanup=True, support=SupportDemand(), on_summary=power_summaries.append) is True
    assert power_summaries == ["已完成 2 次挑战，剩余开拓力 60/300"]


def test_wait_for_webcloud_game_ready_clicks_title_and_monthly_card(entry, webcloud_env, monkeypatch):
    controller = webcloud_env(FakeWebCloudController())
    bridge = Bridge()
    states = iter([
        (False, None),           # logo / loading
        (True, "click_enter"),   # title screen
        (True, "monthly_card"),  # monthly card popup
        (True, "main"),          # in-game ready
    ])
    clicked = []

    def fake_get_current_screen(*args, **kwargs):
        matched, name = next(states, (True, "main"))
        module.screen.screen.current_screen = name
        return matched

    def fake_click_element(target, *args, **kwargs):
        clicked.append(target)
        return target in (
            "./assets/images/screen/click_enter.png",
            "./assets/images/screen/monthly_card.png",
        )

    monkeypatch.setattr(module.screen.screen, "get_current_screen", fake_get_current_screen)
    monkeypatch.setattr(module.automation.auto, "take_screenshot", Mock(return_value=(controller.frame, (0, 0, 1920, 1080), 1.0)))
    monkeypatch.setattr(module.automation.auto, "click_element", fake_click_element)
    monkeypatch.setattr(entry, "_sleep_webcloud_startup", lambda s, b: None)

    assert entry._wait_for_webcloud_game_ready(
        controller, module.screen.screen, module.automation.auto, bridge, cfg, log,
        timeout_seconds=10.0, poll_interval=0.0,
    ) is True
    assert "./assets/images/screen/click_enter.png" in clicked
    assert "./assets/images/screen/monthly_card.png" in clicked


def test_webcloud_logs_vision_and_frame_stats(entry, webcloud_env, monkeypatch):
    controller = webcloud_env(FakeWebCloudController())
    controller.get_frame_stats = lambda: {"count": 12, "total_s": 1.56, "p50_ms": 122.4, "p95_ms": 141.8}

    def fake_daily(*, full_run=False, on_summary=None):
        module.ocr.ocr.ocr_count = 7
        module.ocr.ocr.ocr_time = 2.34
        module.automation.auto._record_template_match(0.45)
        module.automation.auto._record_template_match(0.55)
        return True

    monkeypatch.setattr(Daily, "run", staticmethod(fake_daily))
    bridge = Bridge()
    result = entry.run(
        str(ROOT), "tok", 34, "14", "Pixel", False, "DAILY",
        make_payload(entry, daily_enable=True), False, True, "zh_CN", bridge,
        run_mode="WEBVIEW_CLOUD", web_host=object(),
    )
    assert result == "success"
    stats_logs = [call[2] for call in bridge.calls if call[0] == "log" and call[1] == "INFO" and "本轮识别与取帧统计" in call[2]]
    assert len(stats_logs) == 1
    assert "OCR 7 次共 2.34 秒" in stats_logs[0]
    assert "模板匹配 2 次共 1.00 秒" in stats_logs[0]
    assert "取帧 12 次共 1.56 秒（P50=122.4ms，P95=141.8ms）" in stats_logs[0]


def test_wait_for_webcloud_game_ready_detects_unresponsive_entry_clicks(entry, webcloud_env, monkeypatch):
    from module.game.cloud_errors import WebCloudError

    controller = webcloud_env(FakeWebCloudController())
    bridge = Bridge()
    static_frame = Image.new("RGB", (1920, 1080), (42, 64, 96))

    def fake_take_screenshot(*args, **kwargs):
        module.automation.auto.screenshot = static_frame
        return (static_frame, (0, 0, 1920, 1080), 1.0)

    def fake_get_current_screen(*args, **kwargs):
        module.screen.screen.current_screen = "click_enter"
        return True

    monkeypatch.setattr(module.automation.auto, "take_screenshot", fake_take_screenshot)
    monkeypatch.setattr(module.screen.screen, "get_current_screen", fake_get_current_screen)
    monkeypatch.setattr(module.automation.auto, "click_element", lambda target, *a, **kw: target.endswith("click_enter.png"))
    monkeypatch.setattr(entry, "_sleep_webcloud_startup", lambda s, b: None)

    with pytest.raises(WebCloudError) as exc_info:
        entry._wait_for_webcloud_game_ready(
            controller, module.screen.screen, module.automation.auto, bridge, cfg, log,
            timeout_seconds=30.0, poll_interval=0.0,
        )
    assert exc_info.value.code == "webview_input_unresponsive"


def test_wait_for_webcloud_game_ready_does_not_false_positive_when_frames_change(entry, webcloud_env, monkeypatch):
    controller = webcloud_env(FakeWebCloudController())
    bridge = Bridge()
    step = {"n": 0}

    def fake_take_screenshot(*args, **kwargs):
        step["n"] += 1
        # 每轮画面都在变化（模拟加载动画/开门），即使连续多次出现 click_enter 也不误报输入无响应。
        color = ((step["n"] * 45) % 255, 80, 120)
        frame = Image.new("RGB", (1920, 1080), color)
        module.automation.auto.screenshot = frame
        return (frame, (0, 0, 1920, 1080), 1.0)

    def fake_get_current_screen(*args, **kwargs):
        module.screen.screen.current_screen = "click_enter" if step["n"] <= 5 else "main"
        return True

    monkeypatch.setattr(module.automation.auto, "take_screenshot", fake_take_screenshot)
    monkeypatch.setattr(module.screen.screen, "get_current_screen", fake_get_current_screen)
    monkeypatch.setattr(module.automation.auto, "click_element", lambda target, *a, **kw: target.endswith("click_enter.png"))
    monkeypatch.setattr(entry, "_sleep_webcloud_startup", lambda s, b: None)

    assert entry._wait_for_webcloud_game_ready(
        controller, module.screen.screen, module.automation.auto, bridge, cfg, log,
        timeout_seconds=30.0, poll_interval=0.0,
    ) is True
