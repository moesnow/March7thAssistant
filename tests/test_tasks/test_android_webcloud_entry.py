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
        "weekly_relic_cleanup_day_of_week": 1,
        "daily_memory_one_team": [["DanHeng", -1]],
        "activity_gardenofplenty_instance_type": "拟造花萼（金）",
        "currencywars_type": "overclock",
        "currencywars_time_limit": 240,
        "currencywars_rank_difficulty": "lowest",
        "currencywars_unfinished_match": "restart",
        "currencywars_strategy": "default",
        "currencywars_investment_priority": "strategy",
        "currencywars_remembrance_trailblazer_name": "",
        "weekly_divergent_type": "cycle",
        "weekly_divergent_level": 5,
        "divergent_station_priority": {
            "战斗": 1, "精英": 1, "事件": 2, "奖励": 2, "异常": 2,
            "铸造": 2, "空白": 3, "商店": 3, "财富": 3,
        },
        "divergent_station_disabled": [],
        "forgottenhall_level": [10, 12],
        "forgottenhall_team1": [["Asta", -1]],
        "forgottenhall_team2": [["FuXuan", 1]],
        "forgottenhall_team3": [["DanHeng", -1]],
        "purefiction_level": [3, 4],
        "purefiction_team1": [["Asta", -1]],
        "purefiction_team2": [["FuXuan", 1]],
        "purefiction_team3": [["DanHeng", -1]],
        "apocalyptic_level": [3, 4],
        "apocalyptic_team1": [["Asta", -1]],
        "apocalyptic_team2": [["FuXuan", 1]],
        "apocalyptic_team3": [["DanHeng", -1]],
        "unknowable_mode": "分形档案",
        "unknowable_tendency": "终结技",
        "unknowable_difficulty": 0,
        "unknowable_team_number": 1,
        "unknowable_rewrite_limit": 20,
        "unknowable_count": 1,
        "unknowable_time_limit": 240,
        "unknowable_max_restarts": 3,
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
    monkeypatch.setenv("MARCH7TH_NON_INTERACTIVE", "1")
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

    expected = frozenset({
        "main", "routine", "daily", "power", "redemption",
        "currencywars", "currencywarsloop", "divergent", "divergentloop",
        "forgottenhall", "purefiction", "apocalyptic", "unknowable", "dreamland",
    })
    assert ANDROID_WEBCLOUD_TASKS == expected
    for allowed in expected:
        assert task_is_supported(allowed, cloud_cfg) is True
    for blocked in (
        "unknowabletemp", "currencywarstemp", "divergenttemp", "kitchen",
        "app_update", "notify", "adb_check",
        "fight", "universe", "game", "screen_test", "workflow",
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
    assert settings["activity_journey_highlights_notification_enable"] is False
    assert settings["asset_lc3_star_superimpose_enable"] is False
    assert settings["weekly_divergent_stable_mode"] is True
    assert settings["unknowable_debug"] is False
    assert settings["dreamland_skip_story"] is True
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
        str(ROOT), "tok", 34, "14", "Pixel", False, "FIGHT",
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
        str(ROOT), "tok", 34, "14", "Pixel", False, "FIGHT",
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


def test_wait_for_webcloud_game_ready_dismisses_startup_popup(entry, webcloud_env, monkeypatch):
    controller = webcloud_env(FakeWebCloudController())
    bridge = Bridge()
    clock = {"now": 0.0}
    dismissed = {"done": False}
    popup_calls = []

    monkeypatch.setattr(entry.time, "monotonic", lambda: clock["now"])

    def fake_sleep(seconds, _bridge):
        clock["now"] += max(0.0, float(seconds))

    def fake_get_current_screen(*args, **kwargs):
        if dismissed["done"]:
            module.screen.screen.current_screen = "main"
            return True
        if clock["now"] == 0.0:
            module.screen.screen.current_screen = "click_enter"
            return True
        module.screen.screen.current_screen = None
        return False

    def fake_dismiss_startup_popup(*, take_screenshot=True):
        popup_calls.append(take_screenshot)
        dismissed["done"] = True
        return True

    monkeypatch.setattr(module.screen.screen, "get_current_screen", fake_get_current_screen)
    monkeypatch.setattr(module.screen.screen, "dismiss_startup_popup", fake_dismiss_startup_popup)
    monkeypatch.setattr(module.automation.auto, "take_screenshot", Mock(return_value=(controller.frame, (0, 0, 1920, 1080), 1.0)))
    monkeypatch.setattr(
        module.automation.auto,
        "click_element",
        lambda target, *a, **kw: clock["now"] == 0.0 and target.endswith("click_enter.png"),
    )
    monkeypatch.setattr(entry, "_sleep_webcloud_startup", fake_sleep)

    assert entry._wait_for_webcloud_game_ready(
        controller, module.screen.screen, module.automation.auto, bridge, cfg, log,
        timeout_seconds=30.0, poll_interval=1.0,
    ) is True
    assert popup_calls == [False]


# ==================== 5. 第二批电脑版任务编排、循环止损与清理 ====================


def test_webcloud_routine_includes_pc_weekly_relic_activity_and_achievement(entry, webcloud_env, monkeypatch):
    import tasks.activity as pc_activity

    webcloud_env(FakeWebCloudController())
    order = []

    monkeypatch.setattr(Power, "run_weekly_relic_cleanup", staticmethod(lambda: order.append("relic_cleanup")))
    monkeypatch.setattr(Daily, "support_demand", staticmethod(lambda *, full_run=False: order.append(("support", full_run)) or SupportDemand(True)))
    monkeypatch.setattr(pc_activity, "start", lambda *, support=None: order.append(("activity", bool(support and support.pending))) or True)
    monkeypatch.setattr(Power, "run", staticmethod(lambda skip_weekly_cleanup=False, *, support=None, on_summary=None: order.append("power") or True))
    monkeypatch.setattr(pc_reward, "start", lambda: order.append("reward") or True)
    monkeypatch.setattr(Daily, "run", staticmethod(lambda *, full_run=False, on_summary=None: order.append("daily") or True))

    bridge = Bridge()
    payload = make_payload(
        entry,
        power_enable=True,
        break_down_level_four_relicset=True,
        activity_enable=True,
        activity_dailycheckin_enable=True,
        activity_gardenofplenty_enable=True,
        reward_enable=True,
        reward_achievement_enable=True,
        daily_enable=True,
    )
    result = entry.run(
        str(ROOT), "tok", 34, "14", "Pixel", False, "ROUTINE",
        payload, False, True, "zh_CN", bridge,
        run_mode="WEBVIEW_CLOUD", web_host=object(),
    )
    assert result == "success"
    assert order == [
        "relic_cleanup",
        ("support", False),
        ("activity", True),
        "power",
        "reward",
        "daily",
    ]
    assert [(name, state) for name, state, _ in bridge.steps] == [
        ("每周遗器清理", "started"), ("每周遗器清理", "succeeded"),
        ("查询支援实训", "started"), ("查询支援实训", "succeeded"),
        ("活动", "started"), ("活动", "succeeded"),
        ("清体力", "started"), ("清体力", "succeeded"),
        ("日常领奖", "started"), ("日常领奖", "succeeded"),
        ("每日实训", "started"), ("每日实训", "succeeded"),
    ]


def test_webcloud_main_full_run_steps_and_cycle_timestamp_skips(entry, webcloud_env, monkeypatch):
    import time
    import tasks.activity as pc_activity
    import tasks.challenge as pc_challenge
    from tasks.daily.ember_exchange import EmberExchange
    from tasks.daily.synthesis import Synthesis

    webcloud_env(FakeWebCloudController())
    order = []
    now = time.time()

    monkeypatch.setattr(Redemption, "get", staticmethod(lambda: order.append("redemption") or True))
    monkeypatch.setattr(Power, "run_weekly_relic_cleanup", staticmethod(lambda: (
        order.append("relic_cleanup"),
        cfg.set_value("weekly_relic_cleanup_timestamp", now),
    )))
    monkeypatch.setattr(BuildTarget, "init_build_targets", staticmethod(lambda: order.append("build_target") or True))
    monkeypatch.setattr(Daily, "support_demand", staticmethod(lambda *, full_run=False: order.append(("support", full_run)) or SupportDemand(False)))
    monkeypatch.setattr(pc_activity, "start", lambda *, support=None: order.append("activity") or True)
    monkeypatch.setattr(Echoofwar, "start", staticmethod(lambda *, support=None: (
        order.append("echo"),
        cfg.set_value("echo_of_war_timestamp", now),
    ) or True))
    monkeypatch.setattr(Power, "run", staticmethod(lambda skip_weekly_cleanup=False, *, support=None, on_summary=None: order.append("power") or True))
    monkeypatch.setattr(Synthesis, "self_molding_resin", staticmethod(lambda: (
        order.append("resin"),
        cfg.set_value("asset_self_molding_resin_timestamp", now),
    ) or True))
    monkeypatch.setattr(EmberExchange, "start", classmethod(lambda cls: (
        order.append("ember"),
        cfg.set_value("asset_ember_special_pass_timestamp", now),
    ) or True))
    monkeypatch.setattr(Daily, "_run_currency_wars", staticmethod(lambda: (
        order.append("currencywars"),
        cfg.set_value("currencywars_timestamp", now),
    ) or True))
    monkeypatch.setattr(Daily, "_run_weekly_divergent", staticmethod(lambda: (
        order.append("divergent"),
        cfg.set_value("weekly_divergent_timestamp", now),
    ) or True))

    def fake_challenge(mode):
        order.append(mode)
        key = {"memoryofchaos": "forgottenhall_timestamp", "purefiction": "purefiction_timestamp", "apocalyptic": "apocalyptic_timestamp"}[mode]
        cfg.set_value(key, now)
        return None

    monkeypatch.setattr(pc_challenge, "start", fake_challenge)
    monkeypatch.setattr(pc_reward, "start", lambda: order.append("reward") or True)
    monkeypatch.setattr(Daily, "run", staticmethod(lambda *, full_run=False, on_summary=None: order.append(("daily", full_run)) or True))

    # 重置周期时间戳为 0，确保所有周/月常均到期。
    for key in (
        "echo_of_war_timestamp", "weekly_relic_cleanup_timestamp",
        "asset_self_molding_resin_timestamp", "asset_ember_special_pass_timestamp",
        "currencywars_timestamp", "weekly_divergent_timestamp",
        "forgottenhall_timestamp", "purefiction_timestamp", "apocalyptic_timestamp",
    ):
        cfg.set_value(key, 0)

    payload = make_payload(
        entry,
        power_enable=True,
        break_down_level_four_relicset=True,
        build_target_enable=True,
        activity_enable=True,
        activity_dailycheckin_enable=True,
        echo_of_war_enable=True,
        asset_manager_enable=True,
        asset_self_molding_resin_enable=True,
        asset_ember_special_pass_enable=True,
        currencywars_enable=True,
        weekly_divergent_enable=True,
        forgottenhall_enable=True,
        purefiction_enable=True,
        apocalyptic_enable=True,
        reward_enable=True,
        reward_redemption_code_enable=True,
        reward_mail_enable=True,
        daily_enable=True,
    )

    bridge = Bridge()
    result = entry.run(
        str(ROOT), "tok", 34, "14", "Pixel", False, "MAIN",
        payload, False, True, "zh_CN", bridge,
        run_mode="WEBVIEW_CLOUD", web_host=object(),
    )
    assert result == "success"
    assert order == [
        "redemption", "relic_cleanup", "build_target", ("support", True), "activity",
        "echo", "power", "resin", "ember", "currencywars", "divergent",
        "memoryofchaos", "purefiction", "apocalyptic", "reward", ("daily", True),
    ]
    assert bridge.progress["currencywars_timestamp"] == now
    assert bridge.progress["weekly_divergent_timestamp"] == now
    assert bridge.progress["forgottenhall_timestamp"] == now
    assert bridge.progress["asset_self_molding_resin_timestamp"] == now
    assert bridge.progress["asset_ember_special_pass_timestamp"] == now

    # 第二轮执行 MAIN 时，本周/本月已完成的时间戳自动跳过对应周/月常步骤。
    order.clear()
    bridge2 = Bridge()
    result2 = entry.run(
        str(ROOT), "tok", 34, "14", "Pixel", False, "MAIN",
        payload, False, True, "zh_CN", bridge2,
        run_mode="WEBVIEW_CLOUD", web_host=object(),
    )
    assert result2 == "success"
    assert order == [
        "redemption", "relic_cleanup", "build_target", ("support", True), "activity",
        "power", "reward", ("daily", True),
    ]


def test_webcloud_single_pc_tasks_and_yolo_cleanup(entry, webcloud_env, monkeypatch):
    import tasks.challenge as pc_challenge
    from tasks.weekly.currency_wars import CurrencyWars
    from tasks.weekly.divergent_universe import DivergentUniverse
    from tasks.weekly.unknowable import UnknowableDomain

    webcloud_env(FakeWebCloudController())
    clear_spy = Mock(wraps=module.automation.auto.clear_yolo_sessions)
    monkeypatch.setattr(module.automation.auto, "clear_yolo_sessions", clear_spy)

    called = []
    monkeypatch.setattr(Redemption, "start", staticmethod(lambda: called.append("redeem") or True))
    monkeypatch.setattr(CurrencyWars, "start", lambda self, **kw: called.append(("cw", kw)) or True)
    monkeypatch.setattr(DivergentUniverse, "start", lambda self, **kw: called.append(("div", kw)) or True)
    monkeypatch.setattr(pc_challenge, "start", lambda mode: called.append(("ch", mode)) or None)

    def fake_unknowable(self, **kw):
        called.append(("unk", kw))
        self.completed = 2
        return True

    monkeypatch.setattr(UnknowableDomain, "start", fake_unknowable)
    summaries = {"UNKNOWABLE": "通关 2 次"}

    cases = [
        ("REDEEM", "兑换码", "redeem"),
        ("CURRENCY_WARS", "货币战争", ("cw", {})),
        ("DIVERGENT", "差分宇宙", ("div", {})),
        ("FORGOTTEN_HALL", "混沌回忆", ("ch", "memoryofchaos")),
        ("PURE_FICTION", "虚构叙事", ("ch", "purefiction")),
        ("APOCALYPTIC", "末日幻影", ("ch", "apocalyptic")),
        ("UNKNOWABLE", "模拟宇宙·不可知域", ("unk", {})),
    ]
    for task_id, step_name, expected_call in cases:
        called.clear()
        bridge = Bridge()
        res = entry.run(
            str(ROOT), "tok", 34, "14", "Pixel", False, task_id,
            make_payload(entry), False, True, "zh_CN", bridge,
            run_mode="WEBVIEW_CLOUD", web_host=object(),
        )
        assert res == "success", task_id
        assert called == [expected_call]
        summary = summaries.get(task_id)
        assert bridge.steps == [(step_name, "started", None), (step_name, "succeeded", summary)]
        assert bridge.summary == summary
    assert clear_spy.call_count == len(cases)


def run_task(entry, task, bridge, **settings):
    return entry.run(
        str(ROOT), "tok", 34, "14", "Pixel", False, task,
        make_payload(entry, **settings), False, True, "zh_CN", bridge,
        run_mode="WEBVIEW_CLOUD", web_host=object(),
    )


def test_unknowable_summary_tells_endings_without_a_win_apart(entry, monkeypatch):
    from tasks.weekly.unknowable import UnknowableDomain

    endings = [
        ({"mode": "庸众集", "completed": 6}, "六个关卡都已打勾"),
        ({"completed": 3, "defeats": 1}, "通关 3 次"),
        ({"fourth_skipped": True}, "打完第三位面，轮次不够没进第四位面"),
        ({"battle_lost": True}, "战败，没有通关"),
    ]
    for fields, expected in endings:
        def start(self, **kw):
            vars(self).update(fields)
            return True

        monkeypatch.setattr(UnknowableDomain, "start", start)
        summaries = []
        assert entry._run_webcloud_unknowable(summaries.append) is True
        assert summaries == [expected]


def test_webcloud_dreamland_runs_the_desktop_flow_and_skips_story(entry, webcloud_env, monkeypatch):
    import tools.dreamland as dreamland

    controller = webcloud_env(FakeWebCloudController())
    calls = []

    def enter(*, timeout, echo):
        calls.append(("enter", timeout, dreamland.io.should_skip_story()))

    def flow(*, max_minutes, echo):
        calls.append(("flow", max_minutes))
        echo("领取最终限时奖励「名誉传奇绳匠」")
        return completed

    monkeypatch.setattr(dreamland, "enter_dreamland", enter)
    monkeypatch.setattr(dreamland, "run_flow", flow)

    completed = True
    bridge = Bridge()
    assert run_task(entry, "DREAMLAND", bridge) == "success"
    assert calls == [("enter", 90, True), ("flow", 180)]
    assert bridge.steps == [("二相乐园游梦记", "started", None), ("二相乐园游梦记", "succeeded", "奖励全部领完")]
    assert bridge.summary == "奖励全部领完"
    assert ("log", "INFO", "领取最终限时奖励「名誉传奇绳匠」") in bridge.calls
    assert controller.finished is True

    # 三轮后还有限时项没清完，算这一步没完成。
    completed = False
    bridge = Bridge()
    assert run_task(entry, "DREAMLAND", bridge) == "task_failed"
    assert bridge.steps[-1][:2] == ("二相乐园游梦记", "failed")
    assert "限时奖励" in bridge.steps[-1][2]
    assert bridge.summary is None


def test_webcloud_dreamland_errors_are_step_failures_except_known_codes(entry, webcloud_env, monkeypatch):
    from module.game.cloud_errors import WebCloudError
    import tools.dreamland as dreamland

    controller = webcloud_env(FakeWebCloudController())
    monkeypatch.setattr(dreamland, "enter_dreamland", lambda **_: "hub")

    def run(error):
        monkeypatch.setattr(dreamland, "run_flow", Mock(side_effect=error))
        bridge = Bridge()
        return run_task(entry, "DREAMLAND", bridge), bridge

    # 活动脚本自己抛出的说明（含前置失败 PrerequisiteRequired）：写进这一步的失败原因，不当成程序出错。
    for error in (
        RuntimeError("未能回到活动主界面"),
        dreamland.GameUnavailable("无法截取游戏画面"),
        dreamland.PrerequisiteRequired("请先手动完成前置任务「『嗯呢』乐园交响·序奏」"),
    ):
        result, bridge = run(error)
        assert result == "task_failed"
        assert bridge.steps[-1] == ("二相乐园游梦记", "failed", f"二相乐园游梦记未完成：{error}")

    # enter_dreamland 阶段抛出 PrerequisiteRequired 同样按步骤失败回退并展示清晰提示。
    monkeypatch.setattr(
        dreamland,
        "enter_dreamland",
        Mock(side_effect=dreamland.PrerequisiteRequired("请手动完成序奏并解锁深潜探索-二维市区")),
    )
    bridge = Bridge()
    assert run_task(entry, "DREAMLAND", bridge) == "task_failed"
    assert bridge.steps[-1] == (
        "二相乐园游梦记",
        "failed",
        "二相乐园游梦记未完成：请手动完成序奏并解锁深潜探索-二维市区",
    )
    monkeypatch.setattr(dreamland, "enter_dreamland", lambda **_: "hub")

    # 云游戏断开保留错误码，代码错误仍按运行时异常上报。
    assert run(WebCloudError("webview_disconnected"))[0] == "webview_disconnected"
    assert run(KeyError("board"))[0] == "runtime_error"
    assert run(RunStopRequested())[0] == "stopped"
    assert controller.finished is not None


def test_webcloud_handoffs_return_their_reason_instead_of_a_failure(entry, webcloud_env, monkeypatch):
    from tasks.weekly import unknowable
    import tools.dreamland as dreamland

    webcloud_env(FakeWebCloudController())
    monkeypatch.setattr(dreamland, "enter_dreamland", Mock(side_effect=dreamland.EpilogueWalkRequired("请手动跑图")))
    cases = [("DREAMLAND", "二相乐园游梦记", dreamland.EpilogueWalkRequired)] + [
        ("UNKNOWABLE", "模拟宇宙·不可知域", kind)
        for kind in (unknowable.UnknowableTombLocked, unknowable.UnknowableStoryRequired, unknowable.UnknowableTimeout)
    ]
    assert entry.WEBCLOUD_HANDOFFS.keys() == {kind.reason for _, _, kind in cases}
    for task, step, kind in cases:
        monkeypatch.setattr(unknowable.UnknowableDomain, "start", Mock(side_effect=kind("停在这里")))
        bridge = Bridge()
        assert run_task(entry, task, bridge) == kind.reason
        # 这一步停在进行中，由 App 按结果显示为已停止。
        assert bridge.steps == [(step, "started", None)]
        assert ("log", "WARNING", entry.WEBCLOUD_HANDOFFS[kind.reason]) in bridge.calls
        assert not [call for call in bridge.calls if call[:2] == ("log", "ERROR")]


def test_app_special_tasks_match_the_entry_and_desktop_catalog(entry):
    """App 里的交接码、活动结束时间和步骤名，与 Python 入口、电脑版专项任务目录一致。"""
    from module.special_catalog import BY_ID

    source = (ROOT / "Android/app/src/main/kotlin/top/m7a/SpecialTasks.kt").read_text(encoding="utf-8")
    handoffs = re.findall(r'^    [A-Z_]+\("(\w+)", TaskId\.(\w+)\)[,;]$', source, re.M)
    assert dict(handoffs).keys() == entry.WEBCLOUD_HANDOFFS.keys()
    assert {task for _, task in handoffs} == {"DREAMLAND", "UNKNOWABLE"}

    fields = re.search(r"DREAMLAND\(TaskId\.DREAMLAND, ZonedDateTime\.of\(([\d, ]+), SERVER_TIME\)\)", source).group(1)
    year, month, day, hour, minute, *rest = map(int, fields.split(","))
    ends = BY_ID["dreamland"].ends
    assert (year, month, day, hour, minute) == (ends.year, ends.month, ends.day, ends.hour, ends.minute) and rest == [0, 0]

    model = (ROOT / "Android/app/src/main/kotlin/top/m7a/TaskModel.kt").read_text(encoding="utf-8")
    for task in ("DREAMLAND", "UNKNOWABLE"):
        assert f'{task}("{entry.WEBCLOUD_SINGLE_STEPS[task]}")' in model


def test_android_unknowable_messages_leave_out_the_desktop_takeover(monkeypatch):
    from tasks.weekly import unknowable

    def messages():
        domain = unknowable.UnknowableDomain()
        for mode in ("分形档案", "庸众集"):
            domain.mode = mode
            for in_progress in (True, False):
                frame = SimpleNamespace(has=lambda *_, shown=in_progress, **__: shown)
                for resume_only in (True, False):
                    yield str(domain._tomb_locked_error(frame, resume_only=resume_only))
        yield str(unknowable._story_required_error())

    monkeypatch.setattr(sys, "platform", "win32")
    assert any("中途接管" in text for text in messages())
    monkeypatch.setattr(sys, "platform", "android")
    for text in messages():
        assert "中途接管" not in text and "unknowabletemp" not in text
        assert text.endswith(("再运行", "任务"))


def test_webcloud_loop_tasks_cancel_and_consecutive_failure_cutoff(entry, webcloud_env, monkeypatch):
    from tasks.weekly.currency_wars import CurrencyWars
    from tasks.weekly.divergent_universe import DivergentUniverse

    webcloud_env(FakeWebCloudController())

    # 1. CURRENCY_WARS_LOOP：成功两轮 + 中间穿插 1 次失败（不触发 3 连败），第 4 次时收到停止信号
    bridge_cw = Bridge()
    cw_outcomes = iter([True, False, True, True])
    cw_calls = []

    def fake_cw_start(self, loop=False, **kw):
        cw_calls.append(loop)
        outcome = next(cw_outcomes)
        if len(cw_calls) == 4:
            bridge_cw.cancelled = True
        return outcome

    monkeypatch.setattr(CurrencyWars, "start", fake_cw_start)
    res_cw = entry.run(
        str(ROOT), "tok", 34, "14", "Pixel", False, "CURRENCY_WARS_LOOP",
        make_payload(entry), False, True, "zh_CN", bridge_cw,
        run_mode="WEBVIEW_CLOUD", web_host=object(),
    )
    assert res_cw == "stopped"
    assert cw_calls == [True, True, True, True]

    # 2. DIVERGENT_LOOP：连续 3 轮返回 False 时自动止损退出
    bridge_div = Bridge()
    div_calls = []
    monkeypatch.setattr(DivergentUniverse, "start", lambda self, **kw: div_calls.append(True) or False)
    res_div = entry.run(
        str(ROOT), "tok", 34, "14", "Pixel", False, "DIVERGENT_LOOP",
        make_payload(entry), False, True, "zh_CN", bridge_div,
        run_mode="WEBVIEW_CLOUD", web_host=object(),
    )
    assert res_div == "task_failed"
    assert len(div_calls) == entry._WEBCLOUD_LOOP_MAX_CONSECUTIVE_FAILURES
    assert bridge_div.steps[0] == ("差分宇宙", "started", None)
    assert bridge_div.steps[1][0:2] == ("差分宇宙", "failed")
    assert "自动停止循环" in (bridge_div.steps[1][2] or "")


def test_webcloud_single_step_game_recovery_error_handling(entry, webcloud_env, monkeypatch):
    from module.game.cloud_errors import WebCloudError
    from tasks.base.task_steps import GameRecoveryError
    from tasks.weekly.unknowable import UnknowableDomain

    webcloud_env(FakeWebCloudController())

    # 1. 不带错误码的 GameRecoveryError -> 步骤记失败原因并返回 task_failed
    monkeypatch.setattr(
        UnknowableDomain, "start",
        lambda self, **kw: (_ for _ in ()).throw(GameRecoveryError("达到最大重启次数")),
    )
    bridge1 = Bridge()
    res1 = entry.run(
        str(ROOT), "tok", 34, "14", "Pixel", False, "UNKNOWABLE",
        make_payload(entry), False, True, "zh_CN", bridge1,
        run_mode="WEBVIEW_CLOUD", web_host=object(),
    )
    assert res1 == "task_failed"
    assert bridge1.steps[0] == ("模拟宇宙·不可知域", "started", None)
    assert bridge1.steps[1][0:2] == ("模拟宇宙·不可知域", "failed")
    assert "达到最大重启次数" in (bridge1.steps[1][2] or "")

    # 2. 带 code 的 WebCloudError -> 透传原错误码
    monkeypatch.setattr(
        UnknowableDomain, "start",
        lambda self, **kw: (_ for _ in ()).throw(WebCloudError("webview_disconnected", "连接断开")),
    )
    bridge2 = Bridge()
    res2 = entry.run(
        str(ROOT), "tok", 34, "14", "Pixel", False, "UNKNOWABLE",
        make_payload(entry), False, True, "zh_CN", bridge2,
        run_mode="WEBVIEW_CLOUD", web_host=object(),
    )
    assert res2 == "webview_disconnected"


def test_android_yolo_session_options_and_clear_sessions(monkeypatch):
    created = {}

    class FakeSessionOptions:
        def __init__(self):
            self.intra_op_num_threads = 0
            self.inter_op_num_threads = 0

    class FakeInferenceSession:
        def __init__(self, path, sess_options=None, providers=None):
            created["path"] = path
            created["sess_options"] = sess_options
            created["providers"] = providers

    fake_ort = SimpleNamespace(SessionOptions=FakeSessionOptions, InferenceSession=FakeInferenceSession)
    monkeypatch.setitem(sys.modules, "onnxruntime", fake_ort)
    monkeypatch.setattr(sys, "platform", "android")
    module.automation.auto.clear_yolo_sessions()
    try:
        sess = module.automation.auto._get_yolo_session("assets/model/divergent.onnx")
        assert isinstance(sess, FakeInferenceSession)
        assert created["sess_options"] is not None
        assert created["sess_options"].intra_op_num_threads == 2
        assert created["sess_options"].inter_op_num_threads == 1
        assert created["providers"] == ["CPUExecutionProvider"]
        assert "assets/model/divergent.onnx" in module.automation.auto._yolo_sessions
    finally:
        module.automation.auto.clear_yolo_sessions()
        assert module.automation.auto._yolo_sessions == {}


def test_android_step_budgets_and_unknowable_screenshot_privacy_guard(monkeypatch, tmp_path):
    from tasks.weekly import currency_wars as cw_mod
    from tasks.weekly import unknowable as unk_mod

    monkeypatch.setattr(sys, "platform", "win32")
    assert unk_mod._android_operation_budget(15) == 15
    assert cw_mod._android_wait_budget(8) == 8

    monkeypatch.setattr(sys, "platform", "android")
    assert unk_mod._android_operation_budget(15) >= 45
    assert cw_mod._android_wait_budget(8) >= 33

    # 安卓端 _terminal 不得将未脱敏截图落盘。
    err_dir = tmp_path / "err_shots"
    monkeypatch.setattr("utils.paths.error_screenshots_dir", lambda: str(err_dir))
    domain = unk_mod.UnknowableDomain()
    domain.frame = SimpleNamespace(image=Image.new("RGB", (1920, 1080), "white"))
    terminal = domain._terminal("测试中断")
    assert getattr(terminal, "screenshot", None) is None
    assert not err_dir.exists()
