"""Android 入口脚本里不需要设备的部分：入口对照、设置校验、步骤和进度回报。"""
import ast
from functools import reduce
import importlib
import importlib.util
import inspect
import json
import logging
from pathlib import Path
import re
import time
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

import pytest
from PIL import Image
from ruamel.yaml import YAML

import module.game
import module.game.adb_ready
import module.game.adb_frame_health
import module.game.adb_transport
import module.localization
import module.ocr
from module.config import cfg
from module.game.adb import AdbGameController
from module.game.adb_ready import wait_for_game as wait_for_game_frames
from module.game.adb_transport import ServiceClient as DeviceServiceClient
from module.logger import log
from tasks.daily.redemption import Redemption
from tasks.touch import power, rewards
from utils.color import green, red, yellow
from tests.touch_screen import install_touch_screen


ROOT = Path(__file__).resolve().parents[2]
ENTRY = ROOT / "Android" / "app" / "src" / "main" / "python" / "android_task.py"

# 与 test_cloud_task_mode.py 断言的 Windows 触屏入口相同。
WINDOWS_TARGETS = {
    "daily": "tasks.touch.rewards.run_daily_training",
    "routine": "tasks.touch.rewards.routine",
    "power": "tasks.touch.power.run_standalone",
}
# 兑换码沿用 Windows 的 main.py redemption 子任务。
WINDOWS_REDEEM = "tasks.daily.redemption.Redemption.start"
APP_TASKS = {"ROUTINE": "routine", "DAILY": "daily", "POWER": "power", "REDEEM": "redemption"}
# 界面契约里设置对照表的 116 个键（ADB 与网页版共用同一份校验集合）。
SETTING_KEYS = {
    "power_enable", "power_plan", "power_plan_keep", "power_plan_continue", "instance_type", "instance_names",
    "use_reserved_trailblaze_power", "use_fuel", "prefer_fuel_tickets", "build_target_enable", "build_target_scheme",
    "build_target_ornament_weekly_count", "build_target_use_user_instance_when_only_erosion_and_ornament",
    "instance_team_enable", "instance_team_number", "instance_teams",
    "borrow_enable", "borrow_character_enable", "borrow_friends", "borrow_scroll_times", "echo_of_war_enable",
    "echo_of_war_start_day_of_week", "tp_before_instance", "relic_bag_cleanup_enable",
    "break_down_level_four_relicset", "weekly_relic_smart_discard_enable", "weekly_relic_cleanup_day_of_week",
    "instance_names_challenge_count", "auto_battle_detect_enable", "reward_enable", "reward_dispatch_enable",
    "reward_mail_enable", "reward_assist_enable", "reward_quest_enable", "reward_srpass_enable",
    "reward_redemption_code_enable", "reward_message_enable", "reward_achievement_enable",
    "redemption_code", "already_used_codes", "daily_enable", "daily_material_enable",
    "daily_memory_one_enable", "daily_memory_one_team",
    "adb_game_client", "cloud_game_use_paid_time", "cloud_game_max_queue_time", "cloud_game_use_mobile_data",
    "cloud_game_compatible_mode",
    "activity_enable", "activity_dailycheckin_enable", "activity_gardenofplenty_enable",
    "activity_gardenofplenty_instance_type", "activity_realmofthestrange_enable", "activity_planarfissure_enable",
    "asset_manager_enable", "asset_self_molding_resin_enable",
    "asset_ember_special_pass_enable", "asset_ember_regular_pass_enable", "asset_ember_tracks_of_destiny_enable",
    "currencywars_enable", "currencywars_type", "currencywars_time_limit",
    "currencywars_rank_difficulty", "currencywars_unfinished_match",
    "currencywars_bonus_enable", "currencywars_fast_mode", "currencywars_inmatch_guide",
    "currencywars_strategy", "currencywars_investment_priority", "currencywars_remembrance_trailblazer_name",
    "weekly_divergent_enable", "weekly_divergent_type", "weekly_divergent_level",
    "weekly_divergent_bonus_enable", "divergent_auto_save_enable",
    "divergent_station_priority_enable", "divergent_station_priority", "divergent_station_disabled",
    "forgottenhall_enable", "forgottenhall_stellar_enable", "forgottenhall_level",
    "forgottenhall_team1", "forgottenhall_team2", "forgottenhall_team3",
    "purefiction_enable", "purefiction_stellar_enable", "purefiction_level",
    "purefiction_team1", "purefiction_team2", "purefiction_team3",
    "apocalyptic_enable", "apocalyptic_stellar_enable", "apocalyptic_level",
    "apocalyptic_team1", "apocalyptic_team2", "apocalyptic_team3",
    "unknowable_mode", "unknowable_tendency", "unknowable_difficulty",
    "unknowable_team_number", "unknowable_fourth_plane", "unknowable_workbench",
    "unknowable_rewrite_limit", "unknowable_count", "unknowable_retry_defeat",
    "unknowable_time_limit", "unknowable_max_restarts",
    "notification_enable", "notify_level", "notify_send_images",
    "notify_qqbot_enable", "notify_qqbot_appid", "notify_qqbot_client_secret",
    "notify_qqbot_openid", "notify_qqbot_group_openid",
}


@pytest.fixture(scope="module")
def entry():
    # 入口脚本的模块级只导入标准库，按路径加载即可。
    spec = importlib.util.spec_from_file_location("android_task_under_test", ENTRY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(autouse=True)
def _reset_notification_guard(entry):
    """每个用例前清空出站守卫状态，避免投递记录跨用例残留。"""
    import module.notification as notification_pkg

    entry._NOTIFICATION_STATE.update({
        "frames_dir": None,
        "verified_frames": frozenset(),
        "delivered": [],
        "pc": False,
        "cloud": True,
        "passport_rect": None,
    })
    notification_pkg.notif.__dict__.pop("_m7a_guard", None)
    notification_pkg.notif.__dict__.pop("notify", None)
    yield
    notification_pkg.notif.__dict__.pop("_m7a_guard", None)
    notification_pkg.notif.__dict__.pop("notify", None)


def main_touch_actions():
    """读出 main.py 里 touch_actions 的写法，例如 {"daily": "rewards.run_daily_training"}。"""
    tree = ast.parse((ROOT / "main.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(getattr(target, "id", None) == "touch_actions" for target in node.targets):
            return {key.value: f"{value.value.id}.{value.attr}" for key, value in zip(node.value.keys, node.value.values)}
    raise AssertionError("main.py 里没有 touch_actions")


def main_sub_task(action):
    """读出 main.py 里 sub_tasks 对某个子任务的写法，例如 "Redemption.start"。"""
    tree = ast.parse((ROOT / "main.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(getattr(target, "id", None) == "sub_tasks" for target in node.targets):
            for key, value in zip(node.value.keys, node.value.values):
                if getattr(key, "value", None) == action:
                    return ast.unparse(value)
    raise AssertionError(f"main.py 的 sub_tasks 里没有 {action}")


def payload(**changes):
    values = dict.fromkeys(SETTING_KEYS, False)
    values.update(changes)
    return json.dumps(values, ensure_ascii=False)


def test_targets_are_the_windows_entries(entry):
    targets = {APP_TASKS[task]: ".".join(target) for task, target in entry.TASK_TARGETS.items()}
    assert targets.pop("redemption") == WINDOWS_REDEEM
    assert WINDOWS_REDEEM.endswith("." + main_sub_task("redemption"))
    assert targets == WINDOWS_TARGETS
    assert {task: path.removeprefix("tasks.touch.") for task, path in targets.items()} == main_touch_actions()
    for module_name, name in entry.TASK_TARGETS.values():
        target = reduce(getattr, name.split("."), importlib.import_module(module_name))
        assert "on_summary" in inspect.signature(target).parameters
    assert "on_step" in inspect.signature(rewards.routine).parameters


def test_single_steps_use_the_routine_step_names(entry):
    from module.overview.plan import STEP_NAMES

    assert entry.SINGLE_STEPS.keys() == entry.TASK_TARGETS.keys() - {"ROUTINE"}
    assert set(entry.SINGLE_STEPS.values()) <= set(STEP_NAMES.values())


def test_setting_keys_match_the_contract_and_exist_in_the_template(entry):
    assert entry.SETTING_KEYS == SETTING_KEYS
    assert len(SETTING_KEYS) == 116
    template = YAML(typ="safe").load((ROOT / "assets" / "config" / "config.example.yaml").read_text(encoding="utf-8"))
    assert SETTING_KEYS <= template.keys()
    assert entry.FIXED_SETTINGS.keys() <= template.keys()
    assert not SETTING_KEYS & entry.FIXED_SETTINGS.keys()
    # 消息推送由用户设置决定，不能再被固定配置强制关闭。
    assert "notification_enable" not in entry.FIXED_SETTINGS


def test_build_settings_adds_the_fixed_values(entry):
    plan = [["拟造花萼（金）", "回忆之蕾", 1]]
    settings = entry.build_settings(payload(power_plan=plan, instance_team_number="6"))

    assert settings.keys() == SETTING_KEYS | entry.FIXED_SETTINGS.keys()
    assert settings["power_plan"] == plan
    assert settings["instance_team_number"] == "6"
    assert {key: settings[key] for key in entry.FIXED_SETTINGS} == entry.FIXED_SETTINGS


@pytest.mark.parametrize(("change", "key"), [("drop", "use_fuel"), ("add", "control_backend"), ("add", "power_waves")])
def test_build_settings_rejects_missing_or_extra_keys(entry, change, key):
    values = dict.fromkeys(SETTING_KEYS, False)
    if change == "drop":
        del values[key]
    else:
        values[key] = "local"
    with pytest.raises(ValueError, match=key):
        entry.build_settings(json.dumps(values))
    with pytest.raises(ValueError):
        entry.build_settings("[]")


class Bridge:
    """记下 Python 调到 Kotlin 的方法。"""

    def __init__(self, cancelled=False):
        self.cancelled = cancelled
        self.calls = []
        self.steps = []
        self.summary = None
        self.progress = None

    def isCancelled(self):
        return self.cancelled

    def log(self, time_ms, level, category, message, heading):
        self.calls.append(("log", level, message))

    def reportStep(self, name, state, detail):
        self.steps.append((name, state, detail))

    def reportSummary(self, text):
        self.summary = text

    def reportProgress(self, text):
        self.calls.append(("progress",))
        self.progress = json.loads(text)

    def openDevice(self):
        return 23333

    def cleaning(self):
        self.calls.append(("cleaning",))

    def __getattr__(self, name):
        # displayReady、gameEvent、gameReady、panelChanged 只记调用。
        return lambda *args: self.calls.append((name, *args))


def test_game_clients_match_the_app_and_its_manifest():
    """App 的 GameClient、Manifest 的 queries 和 module/game_clients.py 是同一份清单。"""
    from module.game_clients import GAME_CLIENTS

    source = (ROOT / "Android" / "app" / "src" / "main" / "kotlin" / "top" / "m7a" / "GameClient.kt").read_text(encoding="utf-8")
    entries = re.findall(r'^\s+([A-Z]+)\("(\w+)", (null|"[^"]*")(, cloud = true)?\)', source, re.M)
    app = {name: (None if package == "null" else package.strip('"'), bool(cloud)) for _, name, package, cloud in entries}
    assert app == {client.id: (client.package, client.cloud) for client in GAME_CLIENTS}
    assert all(client.available == (client.package is not None) for client in GAME_CLIENTS)
    global_enums = {enum_name for enum_name, name, _, _ in entries if name in {c.id for c in GAME_CLIENTS if c.server == "global"}}
    assert global_enums == {"GLOBAL"} and "if (this == GLOBAL) \"global\" else \"cn\"" in source
    manifest = (ROOT / "Android" / "app" / "src" / "main" / "AndroidManifest.xml").read_text(encoding="utf-8")
    for client in GAME_CLIENTS:
        if client.package:
            assert f'<package android:name="{client.package}" />' in manifest


def test_cloud_progress_goes_to_the_app_without_a_watchdog_log(entry):
    bridge = Bridge()
    session = entry._AppSession(Mock(closed=False), bridge)

    session.record_event({"event": "cloud_state", "state": "queue", "progress": "预计等待时间，10～20分钟"})

    assert bridge.calls == [("cloudState", "queue", "预计等待时间，10～20分钟")]


@pytest.mark.parametrize("final", [False, True])
def test_move_back_notice_distinguishes_retry_from_final_failure(entry, final):
    bridge = Bridge()
    session = entry._AppSession(Mock(closed=False), bridge)
    event = {"event": "move_back_failed", "final": final, "attempt": 2}
    session.record_event(event)

    expected = "move_back_failed" if final else "move_back_retrying"
    assert ("gameEvent", expected, -1) in bridge.calls
    assert event["event"] == "move_back_failed"
    assert bridge.calls[0][:2] == ("log", "ERROR" if final else "WARNING")
    assert "move_back_failed" in bridge.calls[0][2]


@pytest.mark.parametrize("exhausted", [False, True])
def test_login_retry_notice_preserves_result(entry, device, monkeypatch, exhausted):
    bridge = Bridge()

    def retry(*args, on_login_retry, **kwargs):
        on_login_retry()
        if exhausted:
            raise module.game.adb_transport.AdbError("login_network_error", "network")

    monkeypatch.setattr(module.game.adb_ready, "wait_for_game", retry)
    monkeypatch.setattr(rewards, "run_daily_training", Mock(return_value=True))
    assert start(entry, "DAILY", bridge) == ("login_network_error" if exhausted else "success")
    assert bridge.calls.count(("gameEvent", "login_network_retrying", -1)) == 1


@pytest.mark.parametrize("action", ["login", "exit_dialog", None])
def test_manual_action_uses_structured_reason_and_keeps_original_result(entry, device, action):
    bridge = Bridge()
    # 同一条文案在三种情况下不能影响 UI 判定。
    error = module.game.adb_transport.AdbError("manual_action_required", "请手动登录", manual_action=action)
    module.game.get_game_controller.return_value.start_game_process.side_effect = error
    assert start(entry, "DAILY", bridge) == "manual_action_required"
    details = [c[1] for c in bridge.calls if c[0] == "gameEvent" and c[1].startswith("manual_")]
    assert details == (["manual_" + action] if action else [])
    assert any(c[0] == "log" and "请手动登录" in c[2] for c in bridge.calls)


def test_startup_display_degraded_event_forwards_compact_json_to_app(entry):
    bridge = Bridge()
    session = entry._AppSession(Mock(closed=False), bridge)

    session.record_event({
        "event": "startup_display_degraded",
        "details": {"template": "click_enter", "score": 0.676, "buffer_size": "960x540"},
    })

    assert len(bridge.calls) == 1
    assert bridge.calls[0][0] == "startupDisplayDegraded"
    assert json.loads(bridge.calls[0][1]) == {"template": "click_enter", "score": 0.676, "buffer_size": "960x540"}


def test_game_exit_evidence_is_written_to_report_diagnostics_and_keeps_the_error_event(entry):
    bridge = Bridge()
    session = entry._AppSession(Mock(closed=False), bridge)
    evidence = {
        "status": "ok", "assessment": {"category": "crash"},
        "exit_history_checks": [{"records": [{"pid": 123, "reason": 5, "description": "native crash detail"}]}],
        "process_checks": [{"proc": {"status": "unavailable", "error": "not found"}}],
    }
    session.record_event({"event": "game_exited", "pid": 123, "diagnostics": evidence})

    visible = [call[2] for call in bridge.calls if call[:2] == ("log", "ERROR")]
    diagnostics = [call[2] for call in bridge.calls if call[:2] == ("log", "DEBUG")]
    assert len(visible) == 1 and "game_exited" in visible[0] and "native crash detail" not in visible[0]
    assert any("native crash detail" in line for line in diagnostics)
    assert any("process_checks" in line and "not found" in line for line in diagnostics)
    assert ("gameEvent", "game_exited", -1) in bridge.calls
    exit_details = [json.loads(call[1]) for call in bridge.calls if call[0] == "gameExitDetails"]
    assert exit_details == [{"category": "crash"}]


def test_game_exit_and_move_back_breaker_forward_structured_summary_to_app(entry):
    bridge = Bridge()
    session = entry._AppSession(Mock(closed=False), bridge)

    session.record_event({
        "event": "game_exited",
        "pid": 14131,
        "observation": {"exit_context": "pulled_to_primary_display", "pulled_to_primary_without_sdk": True},
        "diagnostics": {
            "status": "ok",
            "assessment": {
                "category": "system_force_stop",
                "basis": "near_last_seen_exit_record",
                "reason": 10,
                "status": 0,
                "caller_hint": "vivo_abe",
            },
        },
    })
    session.record_event({
        "event": "move_back_failed",
        "reason": "game_exited_after_move_back",
        "final": True,
        "pulled_to_primary": True,
    })

    summaries = [json.loads(call[1]) for call in bridge.calls if call[0] == "gameExitDetails"]
    assert summaries == [
        {
            "category": "system_force_stop",
            "basis": "near_last_seen_exit_record",
            "caller_hint": "vivo_abe",
            "reason": 10,
            "status": 0,
            "exit_context": "pulled_to_primary_display",
            "pulled_to_primary": True,
        },
        {
            "exit_context": "after_move_back",
            "pulled_to_primary": True,
        },
    ]


def record(level, message, **extra):
    item = logging.LogRecord("test", level, __file__, 0, message, None, None)
    item.__dict__.update(extra)
    return item


def test_task_log_keeps_the_reason_instead_of_the_generic_step_line(entry):
    bridge = Bridge()
    handler = entry._TaskLog(bridge)

    handler.begin_step("日常领奖")
    handler.emit(record(logging.ERROR, f"邮件失败：{red('未确认邮箱附件状态')}"))
    handler.emit(record(logging.ERROR, "日常领奖未完成"))
    assert handler.last_error == "邮件失败：未确认邮箱附件状态"
    handler.begin_step("每日实训")
    assert handler.last_error is None
    handler.emit(record(logging.INFO, "=== 开始 ===", section_title=green("开始触屏每日实训")))
    assert handler.last_error is None
    assert bridge.calls[-1] == ("log", "INFO", "开始触屏每日实训")


@pytest.fixture
def device(monkeypatch, entry):
    """替换设备、OCR 和配置文件，只跑入口脚本自己的流程。"""
    values = {"start_game_timeout": 3, "power_plan": [], "last_run_timestamp": 0, "echo_of_war_timestamp": 0}
    monkeypatch.setattr(cfg, "config", values)
    monkeypatch.setattr(cfg, "set_values", values.update)
    # 替换过的配置绝不能落盘，否则会覆盖开发者自己的 config.yaml。
    monkeypatch.setattr(cfg, "save_config", Mock(side_effect=AssertionError("测试不应写入配置文件")))
    monkeypatch.setattr(module.localization, "load_language", Mock())
    monkeypatch.setattr(module.ocr, "ocr", Mock())
    monkeypatch.setattr(entry, "_ocr_parameters", Mock(return_value={}))
    monkeypatch.setattr(entry, "_ncnn_ocr_parameters", Mock(return_value=None))
    controller = Mock()
    controller.prepare_display.return_value = 65
    monkeypatch.setattr(module.game, "get_game_controller", Mock(return_value=controller))
    monkeypatch.setattr(module.game.adb_ready, "wait_for_game", Mock())
    client = Mock(closed=True)
    client.hello = {"features": ["keep_awake"]}
    client.request.return_value = ({"original_mode": "allowed"}, None)
    monkeypatch.setattr(module.game.adb_transport, "ServiceClient", Mock(return_value=client))
    monkeypatch.setattr(module.game.adb_transport, "check_service_hello", Mock())
    monkeypatch.setenv("MARCH7TH_NON_INTERACTIVE", "1")
    monkeypatch.chdir(ROOT)
    install_touch_screen(monkeypatch)
    return values


def start(entry, task, bridge, **settings):
    return entry.run(str(ROOT), "token", 29, "10", "Redmi", False, task, payload(**settings),
                     False, True, "zh_CN", bridge)


@pytest.mark.parametrize("scenario", ["supported", "unsupported", "cleanup_unavailable", "disconnected", "restore_failed", "stopped"])
def test_optional_panel_off_continues_only_with_a_working_service(entry, device, monkeypatch, scenario):
    client = module.game.adb_transport.ServiceClient.return_value
    bridge = Bridge()
    task = Mock(return_value=True)
    monkeypatch.setattr(rewards, "run_daily_training", task)

    def respond(command, **params):
        if command == "screen_power":
            assert params == {"on": False}
            if scenario in {"unsupported", "cleanup_unavailable"}:
                raise module.game.adb_transport.AdbError(scenario, "no safe panel API")
            if scenario == "disconnected":
                client.closed = True
                raise module.game.adb_transport.disconnected("screen_power/receive, EOFError")
            if scenario == "restore_failed":
                raise module.game.adb_transport.AdbError("internal", "panel restoration unconfirmed")
            return {"panel_off": True}, None
        return {"original_mode": "allowed"}, None

    client.request.side_effect = respond
    if scenario == "stopped":
        def stop_at_ready(elapsed):
            bridge.cancelled = True
        bridge.gameReady = stop_at_ready

    result = entry.run(str(ROOT), "token", 35, "15", "HONOR", False, "DAILY", payload(),
                       True, True, "zh_CN", bridge)

    assert result == {"supported": "success", "unsupported": "success", "cleanup_unavailable": "success", "disconnected": "disconnected",
                      "restore_failed": "internal", "stopped": "stopped"}[scenario]
    assert task.call_count == (scenario in {"supported", "unsupported", "cleanup_unavailable"})
    assert sum(call.args[0] == "screen_power" for call in client.request.call_args_list) == (scenario != "stopped")
    panel_states = [call[1] for call in bridge.calls if call[0] == "panelChanged"]
    assert panel_states == {"supported": [True], "unsupported": [False], "cleanup_unavailable": [False]}.get(scenario, [])
    if scenario in {"unsupported", "cleanup_unavailable"}:
        assert any(call[:2] == ("log", "WARNING") and "保持亮屏继续任务" in call[2] for call in bridge.calls)
    if scenario == "disconnected":
        reports = [call for call in bridge.calls if call[0] == "deviceDisconnected"]
        assert len(reports) == 1 and "screen_power/receive, EOFError" in reports[0][1]


@pytest.mark.parametrize("diagnostics_fail", [False, True])
def test_app_session_reports_the_first_disconnect_without_hiding_it(entry, diagnostics_fail):
    error = module.game.adb_transport.disconnected("events/receive, EOFError")
    bridge = Bridge()
    report = Mock(side_effect=RuntimeError("diagnostics unavailable") if diagnostics_fail else None)
    bridge.deviceDisconnected = report
    client = Mock()
    client.request.side_effect = error
    session = entry._AppSession(client, bridge)

    for command in ("events", "mute"):
        with pytest.raises(module.game.adb_transport.AdbError) as caught:
            session.request(command)
        assert caught.value is error
    report.assert_called_once_with(str(error))


@pytest.mark.parametrize("disconnect", [False, True])
def test_panel_fallback_and_disconnect_through_the_real_socket(entry, device, monkeypatch, disconnect):
    from threading import Thread
    from tests.test_module.test_adb_backend import FakeS1

    class PanelService(FakeS1):
        def reply(self, header):
            if header["cmd"] == "screen_power":
                return {"error": {"code": "unsupported", "message": "no safe panel API"}}, b""
            if header["cmd"] == "mute":
                return {"original_mode": "allowed"}, b""
            return super().reply(header)

    with PanelService() as server:
        server.token = "token"
        if disconnect:
            server.drop_command = "screen_power"
        thread = Thread(target=lambda: server.serve_forever(poll_interval=0.01), daemon=True)
        thread.start()
        bridge = Bridge()
        bridge.openDevice = lambda: server.server_address[1]
        clients = []

        def connect(*args, **kwargs):
            client = DeviceServiceClient(*args, **kwargs)
            clients.append(client)
            return client

        monkeypatch.setattr(module.game.adb_transport, "ServiceClient", connect)

        def task(**kwargs):
            # 不支持熄屏的应答之后，原连接仍能完成后续请求。
            status, _ = clients[0].request("status")
            assert status["watchdog"]["pid"] > 0
            return True

        run_task = Mock(side_effect=task)
        monkeypatch.setattr(rewards, "run_daily_training", run_task)
        try:
            result = entry.run(str(ROOT), "token", 35, "15", "HONOR", False, "DAILY", payload(),
                               True, True, "zh_CN", bridge)
            assert result == ("disconnected" if disconnect else "success")
            assert run_task.call_count == (not disconnect)
            commands = [request["cmd"] for request in server.requests]
            assert commands.count("screen_power") == 1
            reports = [call for call in bridge.calls if call[0] == "deviceDisconnected"]
            assert len(reports) == int(disconnect)
            if disconnect:
                assert "screen_power/receive, EOFError" in reports[0][1]
        finally:
            for client in clients:
                client.close()
            server.shutdown()
            thread.join(timeout=2)
            assert not thread.is_alive()


@pytest.mark.parametrize("support", ["supported", "missing", "failed"])
def test_keep_awake_is_requested_before_launch_only_if_supported(entry, device, monkeypatch, support):
    client = module.game.adb_transport.ServiceClient.return_value
    controller = module.game.get_game_controller.return_value
    client.hello = {"features": []} if support == "missing" else {"features": ["keep_awake"]}
    request = Mock()

    def respond(command, **params):
        request(command, **params)
        if command == "keep_awake":
            controller.prepare_display.assert_called_once_with()
            if support == "failed":
                raise module.game.adb_transport.AdbError("unsupported", "无法保持唤醒")
        return {"original_mode": "allowed"}, None

    client.request.side_effect = respond

    def check_before_launch(*, recover_startup):
        assert recover_startup
        calls = [call for call in request.call_args_list if call.args == ("keep_awake",)]
        assert [call.kwargs for call in calls] == ([] if support == "missing" else [{"on": True}])

    controller.start_game_process.side_effect = check_before_launch
    monkeypatch.setattr(rewards, "run_daily_training", Mock(return_value=True))
    bridge = Bridge()

    assert start(entry, "DAILY", bridge) == "success"
    controller.start_game_process.assert_called_once_with(recover_startup=True)
    warnings = [call[2] for call in bridge.calls if call[:2] == ("log", "WARNING")]
    assert (("gameEvent", "keep_awake_unavailable", -1) in bridge.calls) == (support != "supported")
    assert warnings == {
        "supported": [],
        "missing": ["设备端服务不支持保持系统唤醒"],
        "failed": ["未能保持系统唤醒：无法保持唤醒"],
    }[support]


@pytest.mark.parametrize("disconnect", [False, True])
def test_mute_warning_allows_start_and_cleans_up_when_the_socket_survives(entry, device, monkeypatch, disconnect):
    client = module.game.adb_transport.ServiceClient.return_value
    controller = module.game.get_game_controller.return_value
    bridge = Bridge()
    client.closed = False
    client.close.side_effect = lambda: setattr(client, "closed", True)
    controller.close.side_effect = lambda: controller.attach_virtual_session.call_args.args[1].close()

    def respond(command, **params):
        if command == "mute" and params["on"]:
            raise module.game.adb_transport.AdbError("unsupported", "device rejected mute")
        return {"original_mode": "allow"}, None

    client.request.side_effect = respond

    def launch(*, recover_startup):
        assert recover_startup
        if disconnect:
            client.closed = True
            raise module.game.adb_transport.disconnected("watchdog/receive, EOFError")

    controller.start_game_process.side_effect = launch
    run_task = Mock(return_value=True)
    monkeypatch.setattr(rewards, "run_daily_training", run_task)

    assert start(entry, "DAILY", bridge) == ("disconnected" if disconnect else "success")
    assert ("log", "WARNING", "未能设置游戏静音：device rejected mute") in bridge.calls
    assert ("gameEvent", "mute_unavailable", -1) in bridge.calls
    assert run_task.call_count == (0 if disconnect else 1)
    recovery_states = [args[1] for args in bridge.calls if args[0] == "audioRecoveryPending"]
    assert recovery_states == ([True] if disconnect else [True, False])
    if disconnect:
        assert any(call[:2] == ("log", "ERROR") and "watchdog/receive, EOFError" in call[2]
                   for call in bridge.calls)
    else:
        assert [call.args[0] for call in client.request.call_args_list][-2:] == ["mute", "shutdown"]


@pytest.mark.parametrize(("scenario", "outcome", "retry_requests"), [
    ("recovers", "success", 1),
    ("task_reappears", "success", 1),
    ("dies_again", "game_exited", 1),
    ("stale_observation", "game_start_timeout", 0),
    ("stopped", "stopped", 0),
    ("cold", "success", 0),
])
def test_app_startup_recovers_only_after_confirmed_task_loss(entry, device, monkeypatch, scenario, outcome, retry_requests):
    from module.game import adb as adb_backend
    from module.game import adb_ready

    now = 200.0

    def sleep(seconds):
        nonlocal now
        now += seconds

    clock = SimpleNamespace(monotonic=lambda: now, sleep=sleep)
    monkeypatch.setattr(adb_backend, "time", clock)
    monkeypatch.setattr(adb_ready, "time", clock)
    monkeypatch.setattr(entry, "time", SimpleNamespace(monotonic=clock.monotonic, time=lambda: now))
    monkeypatch.setattr(adb_ready, "wait_for_game", wait_for_game_frames)
    monkeypatch.setattr(adb_ready, "_load_template", lambda name: name)
    monkeypatch.setattr(adb_ready, "_match", lambda image, name, template: None)
    monkeypatch.setattr(adb_ready.screen, "check_screen", lambda *args, **kwargs: False)

    def ready(**kwargs):
        adb_ready.screen.current_screen = "main"
        return True

    monkeypatch.setattr(adb_ready.screen, "get_current_screen", ready)
    controller = AdbGameController(SimpleNamespace(ui_profile="touch_720", adb_tap_ms=None), logger=log)
    monkeypatch.setattr(controller, "_capture_virtual", lambda pixels, fresh: (9, object()))
    monkeypatch.setattr(module.game, "get_game_controller", lambda backend: controller)

    bridge = Bridge()
    client = module.game.adb_transport.ServiceClient.return_value
    client.closed = False
    client.close.side_effect = lambda: setattr(client, "closed", True)
    events = []
    missing_since = None

    def event(name, **fields):
        events.append(dict(event=name, event_seq=len(events) + 1, **fields))

    def respond(command, **params):
        nonlocal missing_since
        if command == "create_display":
            return {"display_id": 65}, None
        if command == "watchdog":
            event("watchdog_started", task=None if scenario == "cold" else {"display_id": 0})
        if command == "launch":
            sleep(2)
            if scenario == "cold":
                event("task_display_changed", to=65)
            else:
                if scenario == "dies_again":
                    event("game_exited", pid=17)
                event("task_display_changed", to=None)
        if command == "status":
            if missing_since is None:
                missing_since = now
            if scenario == "stopped" and now - missing_since >= 1:
                bridge.cancelled = True
            checked = 200000 if scenario == "stale_observation" else round(now * 1000)
            return {"watchdog": {"task": None, "task_checked_ms": checked,
                                 "interactive": True, "keyguard_locked": False}}, None
        if command == "launch_if_missing":
            assert now - missing_since >= 1
            assert params["display_id"] == 65 and not params["wait"]
            event("task_display_changed", to=65)
            if scenario == "dies_again":
                missing_since = None
                event("task_display_changed", to=None)
            return {"launched": scenario != "task_reappears", "seq": 8}, None
        if command == "events":
            return {"events": events[params["after"]:], "event_seq": len(events)}, None
        return {"original_mode": "allowed"}, None

    client.request.side_effect = respond
    task = Mock(return_value=True)
    monkeypatch.setattr(rewards, "run_daily_training", task)
    assert start(entry, "DAILY", bridge) == outcome
    commands = [call.args[0] for call in client.request.call_args_list]
    assert commands.count("launch") == 1
    assert commands.count("launch_if_missing") == retry_requests
    assert commands[-1] == "shutdown" and commands.count("shutdown") == 1
    assert task.call_count == (outcome == "success")
    assert ("cleaning",) in bridge.calls
    if scenario == "stale_observation":
        assert 380 <= now < 381
    elif scenario == "dies_again":
        assert now < 210


@pytest.fixture(scope="module")
def monthly_startup_frames():
    root = ROOT / "assets" / "touch_720" / "images" / "screen"
    positions = {
        "monthly_card": (575, 48),
        "monthly_card_claim": (691, 338),
        "monthly_card_reward": (606, 316),
        "monthly_card_prompt": (561, 673),
        "main": (14, 48),
    }
    with_title = ("monthly_card", "monthly_card_prompt")
    scenes = {
        "unrelated": ("monthly_card_reward",),
        "claim": (*with_title, "monthly_card_claim"),
        "animation": with_title,
        "reward": (*with_title, "monthly_card_reward"),
        "main": ("main",),
    }
    frames = {}
    for scene, templates in scenes.items():
        frame = Image.new("RGB", (1280, 720))
        for name in templates:
            with Image.open(root / f"{name}.png") as template:
                frame.paste(template, positions[name])
        frames[scene] = frame.tobytes()
    return frames


def main_only_startup(monkeypatch):
    """取帧健康用例只准备主界面和异常帧；列车补给的完整状态机另行注入。"""
    adb_ready = module.game.adb_ready
    screen = adb_ready.screen
    monkeypatch.setattr(screen, "screen_map", {"main": screen.screen_map["main"]})
    monkeypatch.setattr(adb_ready._MonthlyCard, "handle", lambda *args: False)


@pytest.mark.parametrize(("scenario", "expected"), [
    ("black", "virtual_display_black"), ("no_first_frame", "frame_timeout"),
    ("cached_black", "frame_timeout"), ("issue_stall", "frame_timeout"),
    ("slow_new_frames", "virtual_display_black"), ("missing_evidence", "virtual_display_black"),
    ("short_black", "success"), ("late_receipt", "success"), ("sdk_loading", "success"),
    ("content_between_black", "success"), ("snapshot_error", "success"), ("sample_error", "success"),
    ("unavailable_capture", "game_start_timeout"),
    ("manual_login", "manual_action_required"), ("locked_then_ready", "success"),
    ("task_moved", "success"), ("stale_watchdog", "game_start_timeout"),
    ("static_text", "game_start_timeout"), ("no_snapshot", "game_start_timeout"),
    ("old_service", "game_start_timeout"), ("old_service_ready", "success"),
    ("game_exited", "game_exited"), ("stop", "stopped"),
])
def test_virtual_display_startup_health(
    entry, device, monkeypatch, monthly_startup_frames, tmp_path, record_property, scenario, expected,
):
    from module.game import adb, adb_ready
    main_only_startup(monkeypatch)

    started = 200.0
    now = started

    def sleep(seconds):
        nonlocal now
        now += seconds
        assert now - started < 185, "模拟启动必须在本轮时限内结束"

    clock = SimpleNamespace(monotonic=lambda: now, sleep=sleep, time=lambda: now)
    for owner in (adb, adb_ready, module.game.adb_frame_health, entry):
        monkeypatch.setattr(owner, "time", clock)
    monkeypatch.setattr(adb_ready, "wait_for_game", wait_for_game_frames)
    controller = AdbGameController(SimpleNamespace(ui_profile="touch_720", adb_tap_ms=None), logger=log)
    monkeypatch.setattr(module.game, "get_game_controller", lambda backend: controller)
    module.ocr.ocr.recognize_multi_lines.return_value = []
    bridge = Bridge()
    task = Mock(return_value=True)
    monkeypatch.setattr(rewards, "run_daily_training", task)
    client = module.game.adb_transport.ServiceClient.return_value
    legacy = scenario in ("old_service", "old_service_ready")
    client.hello = {"features": ["keep_awake"] + ([] if legacy else ["startup_snapshot"])}
    client.closed = False
    client.close.side_effect = lambda: setattr(client, "closed", True)
    events = []
    commands = []
    last_seq = 0
    last_image_at = None
    black = bytes(1280 * 720 * 3)
    # 一个极小的亮点也可能是静止 SDK 页的文字。缩略图可能完全漏掉它。
    static = bytearray(black)
    static[3:6] = b'\xff\xff\xff'
    main = monthly_startup_frames["main"]
    watch_task = dict(task_id=355, stack_id=355, display_id=65, visible=True,
                      top_activity="com.miHoYo.hkrpg/com.mihoyo.combosdk.ComboSDKActivity")

    def emit(name, **fields):
        events.append(dict(event=name, event_seq=len(events) + 1, **fields))

    def respond(command, **params):
        nonlocal last_seq, last_image_at
        elapsed = now - started
        commands.append(command)
        if command == "create_display":
            return {"display_id": 65}, None
        if command == "launch":
            emit("task_display_changed", to=65)
        off_target = scenario == "task_moved" and 25 <= elapsed < 55
        locked = scenario == "locked_then_ready" and 25 <= elapsed < 55
        sdk = scenario in ("sdk_loading", "manual_login") and 5 <= elapsed < 20
        if command == "events":
            if len(events) == 1 and (off_target or sdk):
                emit("task_display_changed" if off_target else "sdk_window_shown", to=0)
            if len(events) == 2 and scenario == "manual_login" and elapsed >= 15:
                emit("manual_action_required")
            if len(events) == 2 and scenario in ("task_moved", "sdk_loading") and not (off_target or sdk):
                emit("task_display_changed" if scenario == "task_moved" else "sdk_window_gone", to=65)
            if scenario == "game_exited" and elapsed >= 15 and len(events) == 1:
                emit("task_display_changed", to=None)
                emit("game_exited", pid=123)
            result = {"events": events[params["after"]:], "event_seq": len(events)}
            if params.get("startup") and not legacy and scenario != "no_snapshot":
                if scenario == "snapshot_error":
                    raise module.game.adb_transport.AdbError("internal", "设备诊断不可用")
                checked = int(now * 1000) if scenario != "stale_watchdog" else int(started * 1000)
                result["startup"] = {
                    "device_ms": int(now * 1000), "display_id": 65,
                    "watchdog": {"task": dict(watch_task, display_id=0 if off_target else 65),
                                 "pid": 123, "target_display_id": 65, "task_checked_ms": checked,
                                 "interactive": not locked, "keyguard_locked": locked,
                                 "sdk_window": "sdk/Login" if sdk else None},
                    "frame": {"seq": last_seq, "capturing": True,
                              "age_ms": -1 if last_image_at is None else round((now - last_image_at) * 1000)},
                }
            return result, None
        if command == "startup_evidence" and scenario == "missing_evidence":
            raise module.game.adb_transport.AdbError("unsupported", "ROM 无此诊断")
        if command == "status":
            return {"watchdog": {"task": None, "task_checked_ms": int(now * 1000),
                                 "interactive": True, "keyguard_locked": False}}, None
        if command == "launch_if_missing":
            if scenario == "game_exited":
                emit("game_exited", pid=124)
            return {"launched": True, "seq": last_seq}, None
        if command == "frame":
            sleep(.65)
            if scenario == "stop" and elapsed >= 15:
                bridge.cancelled = True
            if scenario == "no_first_frame" or (scenario == "late_receipt" and 12 <= elapsed < 24):
                raise module.game.adb_transport.AdbError("timeout", "暂时无新帧")
            frozen = scenario in ("cached_black", "static_text") or (scenario == "issue_stall" and 10 <= elapsed < 113)
            if scenario == "slow_new_frames" and last_image_at is not None:
                frozen = now - last_image_at < 8
            if not frozen or last_image_at is None:
                last_seq += 1
                last_image_at = now
            if scenario == "unavailable_capture":
                raise module.game.adb_transport.AdbError("timeout", "输入后的截图不可用，生产端仍在出帧")
            ready_at = {"short_black": 22, "late_receipt": 32, "sdk_loading": 25, "old_service_ready": 25,
                        "content_between_black": 64, "snapshot_error": 59, "sample_error": 59,
                        "task_moved": 62, "locked_then_ready": 62}.get(scenario, 999)
            visible = scenario == "static_text" or (scenario == "content_between_black" and 26 <= elapsed <= 36)
            pixels = main if elapsed >= ready_at else static if visible else black
            return {"seq": last_seq, "display_id": 65, "crop": params["crop"], "encoding": "rgb"}, pixels
        return {"original_mode": "allowed"}, None

    if scenario == "sample_error":
        monkeypatch.setattr(Image.Image, "getextrema", Mock(side_effect=ValueError("像素统计不可用")))
    client.request.side_effect = respond
    result = entry.run(str(ROOT), "token", 29, "10", "Redmi", False, "DAILY", payload(), False, True, "zh_CN",
                       bridge, str(tmp_path / "frames"))
    index = tmp_path / "frames" / "frames.json"
    saved = json.loads(index.read_text(encoding="utf-8")) if index.exists() else []
    record_property("observation", json.dumps({
        "result": result, "elapsed": round(now - started, 6),
        "commands": {command: commands.count(command) for command in sorted(set(commands))},
        "frames": len(saved),
    }))
    assert result == expected
    assert task.call_count == int(expected == "success")
    assert not {"tap", "focus", "touch", "swipe"}.intersection(commands)
    assert commands.count("launch") == 1 and commands.count("shutdown") == 1
    if expected in {"frame_timeout", "virtual_display_black"}:
        assert 30 <= now - started < 80
        assert commands.count("startup_evidence") == 1
    elif expected == "game_start_timeout":
        assert 180 <= now - started < 182
    if legacy:
        assert all(not call.kwargs.get("startup") for call in client.request.call_args_list)
    assert "capture_frame" not in vars(controller)
    if expected in {"success", "stopped"}:
        assert not saved
    elif scenario in {"no_first_frame", "unavailable_capture"}:
        assert not saved
        assert any(call[:2] == ("log", "WARNING") and "未取得可用的整屏游戏画面" in call[2]
                   for call in bridge.calls)
    else:
        assert len(saved) == 1
        assert 0 < saved[0]["frame_time"] <= saved[0]["error_time"]
        with Image.open(tmp_path / "frames" / saved[0]["file"]) as image:
            assert image.size == (1280, 720)
            assert image.getpixel((40, 700)) == (0, 0, 0)


@pytest.mark.parametrize(("scenario", "outcome", "requests", "gestures"), [
    ("normal", "success", 0, 0), ("short_black", "success", 0, 0),
    ("short_stall", "success", 0, 0), ("sdk_loading", "success", 0, 0),
    ("locked", "success", 0, 0), ("frame_read_error", "success", 0, 0),
    ("snapshot_read_error", "success", 0, 0),
    ("black_recovers", "success", 1, 1), ("stalled_recovers", "success", 1, 1),
    ("api32_black_recovers", "success", 1, 1),
    ("api32_stalled_recovers", "success", 1, 1),
    ("no_first_recovers", "success", 1, 1), ("late_receipt", "success", 1, 1),
    ("injection_denied", "inject_denied", 1, 1),
    ("cancel_denied", "inject_denied", 1, 1),
    ("persistent_black", "virtual_display_black", 1, 1), ("persistent_stall", "frame_timeout", 1, 1),
    ("picture_resumed_during_evidence", "success", 1, 0),
    ("recovery_unavailable", "virtual_display_black", 1, 0),
    ("focus_game", "virtual_display_black", 1, 0), ("focus_other", "virtual_display_black", 1, 0),
    ("focus_unknown", "virtual_display_black", 1, 0),
    ("stop_before_request", "stopped", 0, 0), ("stop_during_recovery", "stopped", 1, 0),
    ("deadline_before_recovery", "game_start_timeout", 0, 0),
    ("deadline_during_recovery", "game_start_timeout", 1, 0),
    ("old_service", "virtual_display_black", 0, 0),
    ("service_unsupported", "virtual_display_black", 1, 0),
    ("api30", "success", 1, 1), ("api33", "success", 1, 1),
    ("api34", "success", 1, 1), ("api36", "success", 1, 1),
    ("emulator31", "success", 1, 1),
    ("emulator32", "success", 1, 1),
    ("emulator_cached_loading", "success", 1, 1),
    ("process_unknown", "game_start_timeout", 0, 0),
    ("valid_dark_loading", "game_start_timeout", 0, 0), ("stale_watchdog", "game_start_timeout", 0, 0),
])
def test_app_automatically_recovers_startup_frames_once(
    entry, device, monkeypatch, monthly_startup_frames, record_property, scenario, outcome, requests, gestures,
):
    from module.game import adb, adb_ready, adb_frame_health
    main_only_startup(monkeypatch)

    started = now = 200.0
    recovered_at = None
    last_seq = 0
    last_image_at = None

    def sleep(seconds):
        nonlocal now
        now += seconds
        assert now - started < 200, "模拟启动必须在本轮时限内结束"

    clock = SimpleNamespace(monotonic=lambda: now, sleep=sleep, time=lambda: now)
    for owner in (adb, adb_ready, adb_frame_health, entry):
        monkeypatch.setattr(owner, "time", clock)
    monkeypatch.setattr(adb_ready, "wait_for_game", wait_for_game_frames)
    controller = AdbGameController(SimpleNamespace(ui_profile="touch_720", adb_tap_ms=None), logger=log)
    monkeypatch.setattr(module.game, "get_game_controller", lambda backend: controller)
    task = Mock(return_value=True)
    monkeypatch.setattr(rewards, "run_daily_training", task)
    if scenario == "deadline_before_recovery":
        device["start_game_timeout"] = 14 / 60
    elif scenario == "deadline_during_recovery":
        device["start_game_timeout"] = 55 / 60
    bridge = Bridge()
    client = module.game.adb_transport.ServiceClient.return_value
    client.hello = {"features": ["keep_awake", "startup_snapshot"]
                    + ([] if scenario == "old_service" else ["display_focus_recovery"])}
    client.closed = False
    client.close.side_effect = lambda: setattr(client, "closed", True)
    commands, actions, events, recovery_params = [], [], [], []
    black = bytes(1280 * 720 * 3)
    static = bytearray(black)
    static[3:6] = b'\xff\xff\xff'
    main = monthly_startup_frames["main"]
    watch_task = dict(task_id=355, stack_id=355, display_id=65, visible=True,
                      top_activity="com.miHoYo.hkrpg/com.mihoyo.combosdk.ComboSDKActivity")

    def emit(name, **fields):
        events.append(dict(event=name, event_seq=len(events) + 1, **fields))

    def respond(command, **params):
        nonlocal last_seq, last_image_at, recovered_at
        elapsed = now - started
        commands.append(command)
        if command == "create_display":
            return {"display_id": 65}, None
        if command == "launch":
            emit("task_display_changed", to=65)
        sdk = scenario == "sdk_loading" and 5 <= elapsed < 25
        locked = scenario == "locked" and 5 <= elapsed < 30
        if command == "events":
            result = {"events": events[params["after"]:], "event_seq": len(events)}
            if params.get("startup"):
                if scenario == "snapshot_read_error" and elapsed < 28:
                    raise module.game.adb_transport.AdbError("internal", "暂时无法读取启动快照")
                if scenario == "stop_before_request" and elapsed >= 45:
                    bridge.cancelled = True
                result["startup"] = {
                    "device_ms": round(now * 1000), "display_id": 65,
                    "watchdog": {"task": watch_task, "pid": -1 if scenario == "process_unknown" else 123,
                                 "auto_focus": scenario in {"emulator31", "emulator32", "emulator_cached_loading"},
                                 "target_display_id": 65,
                                 "task_checked_ms": round((started if scenario == "stale_watchdog" else now) * 1000),
                                 "interactive": not locked, "keyguard_locked": locked,
                                 "sdk_window": "sdk/Login" if sdk else None},
                    "frame": {"seq": last_seq, "capturing": True,
                              "age_ms": -1 if last_image_at is None else round((now - last_image_at) * 1000)},
                }
            return result, None
        if command == "recover_display_focus":
            if params["phase"] == "apply":
                actions.extend(["DOWN@65", "CANCEL@65"])
                recovered_at = now
                injection = {"down_accepted": None if scenario == "late_receipt" else True, "cancel_accepted": True}
                if scenario == "injection_denied":
                    injection.update(down_accepted=None, down_error="inject_denied: permission denied")
                if scenario == "cancel_denied":
                    injection.update(cancel_accepted=None, cancel_error="inject_denied: permission denied")
                return {"recovery": {"status": "requested", "attempted": True, "injection": injection}}, None
            assert params["phase"] == "prepare"
            recovery_params.append(params)
            assert params["display_id"] == 65 and params["task_id"] == 355
            assert params["reason"] in {"frame_timeout", "virtual_display_black"}
            assert 0 < params["timeout_ms"] <= 15000
            assert params["deadline_ms"] <= round(now * 1000) + params["timeout_ms"]
            if scenario == "recovery_unavailable":
                raise module.game.adb_transport.AdbError("unsupported", "恢复接口不可用")
            if scenario == "service_unsupported":
                return {"recovery": {"status": "unsupported", "attempted": False}}, None
            if scenario.startswith("focus_"):
                return {"recovery": {"status": scenario, "attempted": False}}, None
            if scenario == "stop_during_recovery":
                bridge.cancelled = True
                return {"recovery": {"status": "prepared", "attempted": False, "attempt_id": 1}}, None
            if scenario == "deadline_during_recovery":
                sleep(params["timeout_ms"] / 1000 + 1.1)
                return {"recovery": {"status": "deadline", "attempted": False}}, None
            if scenario == "picture_resumed_during_evidence":
                recovered_at = now
                return {"recovery": {"status": "picture_resumed", "attempted": False}}, None
            return {"recovery": {"status": "prepared", "attempted": False, "attempt_id": 1}}, None
        if command == "frame":
            sleep(.65)
            frozen = scenario in {"stalled_recovers", "api32_stalled_recovers", "no_first_recovers", "persistent_stall", "valid_dark_loading", "emulator_cached_loading"}
            if scenario == "short_stall":
                frozen = 4 <= elapsed < 10
            if sdk or locked:
                frozen = True
            if recovered_at is not None and scenario != "persistent_stall":
                frozen = False
            if not frozen or last_image_at is None:
                last_seq += 1
                last_image_at = now
            if scenario == "no_first_recovers" and recovered_at is None:
                last_seq, last_image_at = 0, None
                raise module.game.adb_transport.AdbError("timeout", "暂时无首帧")
            if frozen and last_seq < params.get("min_seq", 0):
                raise module.game.adb_transport.AdbError("timeout", "输入后暂时没有新帧")
            if scenario == "frame_read_error" and 10 <= elapsed < 23:
                raise module.game.adb_transport.AdbError("timeout", "截图暂时不可用")
            ready_at = {"normal": 3, "short_black": 22, "short_stall": 20, "sdk_loading": 30,
                        "locked": 33, "frame_read_error": 30, "snapshot_read_error": 30}.get(scenario, 999)
            if recovered_at is not None and scenario not in {"persistent_black", "persistent_stall"}:
                ready_at = recovered_at - started + (9 if scenario == "late_receipt" else 3)
            pixels = main if elapsed >= ready_at else static if scenario in {"valid_dark_loading", "emulator_cached_loading"} else black
            return {"seq": last_seq, "display_id": 65, "crop": params["crop"], "encoding": "rgb"}, pixels
        return {"original_mode": "allowed"}, None

    client.request.side_effect = respond
    sdk = {"api30": 30, "api33": 33, "api34": 34, "api36": 36, "service_unsupported": 36,
           "api32_black_recovers": 32, "api32_stalled_recovers": 32, "emulator32": 32}.get(scenario, 31)
    result = entry.run(str(ROOT), "token", sdk, str(sdk), "startup-test", scenario in {"emulator31", "emulator32", "emulator_cached_loading"}, "DAILY",
                       payload(), False, False, "zh_CN", bridge)
    record_property("scenario_result", json.dumps(dict(scenario=scenario, outcome=result, actions=actions,
                                                       recovery_requests=len(recovery_params), elapsed=round(now - started, 2))))
    assert result == outcome
    assert len(recovery_params) == requests
    assert actions == ["DOWN@65", "CANCEL@65"] * gestures
    assert task.call_count == int(outcome == "success")
    assert commands.count("launch") == 1 and commands.count("shutdown") == 1
    assert not {"tap", "touch", "focus", "swipe"}.intersection(commands)
    if requests:
        expected_reason = "frame_timeout" if scenario in {"stalled_recovers", "api32_stalled_recovers", "no_first_recovers", "persistent_stall", "emulator_cached_loading"} else "virtual_display_black"
        assert recovery_params[0]["reason"] == expected_reason
    if outcome == "game_start_timeout":
        assert 14 <= now - started < 182


@pytest.mark.parametrize(("scenario", "outcome", "gestures"), [
    ("healthy", "success", 0), ("crop_is_black", "success", 0),
    ("runtime_black", "success", 1), ("runtime_stall", "success", 1),
    ("idle_then_stall", "success", 1), ("late_apply_receipt", "success", 1),
    ("runtime_cached_game", "success", 1), ("two_black_episodes", "success", 2),
    ("two_stall_episodes", "success", 2), ("startup_and_runtime", "success", 2),
    ("permanent_black", "virtual_display_black", 1), ("permanent_stall", "frame_timeout", 1),
    ("isolated_black_buffers", "frame_timeout", 3),
    ("brief_healthy_flash", "virtual_display_black", 1),
    ("locked", "success", 0), ("sdk", "success", 0), ("snapshot_error", "success", 0),
    ("lock_before_input_then_resume", "success", 1),
    ("other_window", "virtual_display_black", 0), ("unknown_focus", "virtual_display_black", 0),
    ("stop_during_prepare", "stopped", 0),
    ("deadline_before", "operation_timeout", 0), ("deadline_during", "operation_timeout", 0),
    ("emulator_move_back", "success", 1), ("emulator_runtime_black", "success", 1),
    ("emulator34_runtime_black", "success", 1),
    ("api34_physical", "success", 1), ("api36_physical_stall", "success", 1),
])
def test_shared_focus_recovery_through_startup_and_runtime_capture(
    entry, device, monkeypatch, monthly_startup_frames, record_property, scenario, outcome, gestures,
):
    from module.automation.input_base import limit_input_deadline
    from module.game import adb, adb_ready, adb_frame_health
    main_only_startup(monkeypatch)

    started = now = 200.0
    runtime_at = None
    seq = 0
    image_at = None
    temporary_lock_until = 0
    events, commands, actions, prepares, applied = [], [], [], [], []
    watch_task = dict(task_id=355, stack_id=355, display_id=65, visible=True,
                      top_activity="com.miHoYo.hkrpg/com.mihoyo.combosdk.ComboSDKActivity")
    black = bytes(1280 * 720 * 3)
    main = monthly_startup_frames["main"]
    bridge = Bridge()
    client = module.game.adb_transport.ServiceClient.return_value
    client.hello = {"features": ["keep_awake", "startup_snapshot", "display_focus_recovery"]}
    client.closed = False
    client.close.side_effect = lambda: setattr(client, "closed", True)
    controller = AdbGameController(SimpleNamespace(ui_profile="touch_720", adb_tap_ms=None), logger=log)
    monkeypatch.setattr(module.game, "get_game_controller", lambda backend: controller)
    monkeypatch.setattr(adb_ready, "wait_for_game", wait_for_game_frames)

    def sleep(seconds):
        nonlocal now
        now += seconds
        assert now - started < 300, "故障注入必须在固定轮次内结束"

    clock = SimpleNamespace(monotonic=lambda: now, sleep=sleep, time=lambda: now)
    for owner in (adb, adb_ready, adb_frame_health, entry):
        monkeypatch.setattr(owner, "time", clock)

    def emit(name, **fields):
        events.append(dict(event=name, event_seq=len(events) + 1, **fields))

    def picture():
        if runtime_at is None:
            return scenario == "startup_and_runtime" and not applied
        elapsed = now - runtime_at
        if scenario in {"healthy", "crop_is_black", "snapshot_error", "emulator_move_back"}:
            return False
        if elapsed < 6 or (scenario in {"locked", "sdk"} and elapsed >= 64):
            return False
        runtime_applies = [when for stage, when in applied if stage == "runtime"]
        if not runtime_applies:
            return True
        if scenario in {"permanent_black", "permanent_stall", "isolated_black_buffers"}:
            return True
        if scenario == "brief_healthy_flash":
            return not 4 <= now - runtime_applies[0] < 5
        if scenario in {"two_black_episodes", "two_stall_episodes"} and len(runtime_applies) == 1:
            return now - runtime_applies[0] >= 20
        return now - runtime_applies[-1] < 2

    def respond(command, **params):
        nonlocal seq, image_at, temporary_lock_until
        commands.append((command, params))
        bad = picture()
        elapsed = 0 if runtime_at is None else now - runtime_at
        if command == "create_display":
            return {"display_id": 65}, None
        if command == "launch":
            emit("task_display_changed", to=65)
        if command == "events":
            if scenario == "emulator_move_back" and runtime_at is not None and elapsed >= 6 and len(events) == 1:
                emit("move_back_started", to=65)
                emit("task_display_changed", to=65)
                emit("focus_recovery_needed", reason="move_back", display_id=65, task_id=355, move_generation=1)
            out = {"events": events[params["after"]:], "event_seq": len(events)}
            if params.get("startup"):
                if scenario == "snapshot_error" and elapsed < 14:
                    raise adb.AdbError("internal", "状态查询暂时不可用")
                locked = (scenario == "locked" and 6 <= elapsed < 64) or now < temporary_lock_until
                sdk = scenario == "sdk" and 6 <= elapsed < 64
                full_black = bad and scenario != "runtime_cached_game"
                out["startup"] = {
                    "device_ms": round(now * 1000), "display_id": 65,
                    "watchdog": {"task": watch_task, "pid": 123, "target_display_id": 65,
                                 "task_checked_ms": round(now * 1000), "interactive": not locked,
                                 "keyguard_locked": locked, "sdk_window": "sdk/Login" if sdk else None,
                                 "frames_stalled": scenario == "idle_then_stall" and bad and elapsed >= 16},
                    "frame": {"seq": seq, "age_ms": -1 if image_at is None else round((now - image_at) * 1000),
                              "capturing": True, "black": full_black},
                }
            return out, None
        if command == "recover_display_focus":
            if params["phase"] == "prepare":
                prepares.append((runtime_at is not None, params.copy(), now))
                if scenario == "lock_before_input_then_resume" and len(prepares) == 1:
                    temporary_lock_until = now + 8
                    return {"recovery": {"status": "device_unavailable", "attempted": False}}, None
                if scenario == "stop_during_prepare":
                    bridge.cancelled = True
                if scenario == "deadline_during":
                    sleep(params["timeout_ms"] / 1000 + 1)
                if scenario in {"other_window", "unknown_focus"}:
                    return {"recovery": {"status": "focus_other" if scenario == "other_window" else "focus_unknown"}}, None
                return {"recovery": {"status": "prepared", "attempt_id": len(prepares)}}, None
            assert params["attempt_id"] == len(prepares)
            applied.append(("startup" if runtime_at is None else "runtime", now))
            actions.extend(["DOWN@65", "CANCEL@65"])
            if scenario == "emulator_move_back":
                seq += 1
                image_at = now
                emit("move_back_succeeded", first_frame_seq=seq)
            if scenario == "late_apply_receipt":
                sleep(3)
                raise adb.AdbError("timeout", "恢复回执迟到，操作可能已经生效")
            return {"recovery": {"status": "requested", "attempted": True,
                                 "injection": {"down_accepted": True, "cancel_accepted": True}}}, None
        if command == "frame":
            sleep(.5)
            frozen = bad and scenario in {"runtime_stall", "runtime_cached_game", "two_stall_episodes", "permanent_stall", "startup_and_runtime", "idle_then_stall", "isolated_black_buffers", "api36_physical_stall"}
            if scenario == "isolated_black_buffers" and applied and image_at < applied[-1][1] <= now - 1:
                frozen = False
            if not frozen or image_at is None:
                seq += 1
                image_at = now
            if scenario == "emulator_move_back" and applied and not any(event["event"] == "move_back_succeeded" for event in events):
                emit("move_back_succeeded", first_frame_seq=seq)
            if frozen and seq < params.get("min_seq", 0):
                raise adb.AdbError("timeout", "恢复输入后暂时还没有新帧")
            source = black if bad and scenario != "runtime_cached_game" else main
            x, y, width, height = params["crop"]
            if (x, y, width, height) != (0, 0, 1280, 720):
                # 无论局部裁剪是全黑还是没有拿到完整图，健康检测必须依据原帧。
                source = bytes(width * height * 3)
            return {"seq": seq, "display_id": 65, "crop": params["crop"], "encoding": "rgb"}, source
        return {"original_mode": "allowed"}, None

    def task(**kwargs):
        nonlocal runtime_at
        runtime_at = now
        assert controller._startup is None  # 真正通过入口结束启动检查后才注入运行期故障。
        finish = runtime_at + (21 if scenario == "deadline_before" else 26 if scenario == "deadline_during" else 220)
        with limit_input_deadline(finish):
            if scenario == "idle_then_stall":
                sleep(20)
            for _ in range(280):
                frame = controller.capture_frame(crop=(0, 0, .1, .1))
                if now >= finish:
                    raise adb.AdbError("operation_timeout", "操作超过本轮等待时限")
                runtime_applies = [when for stage, when in applied if stage == "runtime"]
                done = len(runtime_applies) >= (2 if scenario.startswith("two_") else 1)
                if scenario in {"healthy", "crop_is_black", "snapshot_error"}:
                    done = now - runtime_at >= 30
                elif scenario in {"locked", "sdk"}:
                    done = now - runtime_at >= 70
                elif scenario == "brief_healthy_flash":
                    done = False
                if done and not picture():
                    fresh = controller.capture_frame(fresh=True)
                    if fresh:
                        adb_ready.auto.screenshot, adb_ready.auto.screenshot_pos, adb_ready.auto.screenshot_scale_factor = fresh
                        if adb_ready.screen.check_screen("main", take_screenshot=False):
                            return True
                sleep(.5)
        raise AssertionError("设备恢复模拟未在固定轮次内结束")

    monkeypatch.setattr(rewards, "run_daily_training", task)
    client.request.side_effect = respond
    emulator = scenario in {"emulator_move_back", "emulator_runtime_black", "emulator34_runtime_black"}
    sdk = 36 if scenario == "api36_physical_stall" else 34 if scenario in {"api34_physical", "emulator34_runtime_black"} else 32 if emulator else 31
    result = entry.run(str(ROOT), "token", sdk, str(sdk), "runtime-test", emulator, "DAILY",
                       payload(), False, False, "zh_CN", bridge)
    record_property("scenario_result", json.dumps(dict(scenario="unified_" + scenario, outcome=result,
        actions=actions, prepares=len(prepares), elapsed=round(now - started, 2),
        recovery=[dict(reason=params["reason"], elapsed=round(at - started, 2)) for _, params, at in prepares])))
    assert result == outcome
    assert actions == ["DOWN@65", "CANCEL@65"] * gestures
    assert all(when_runtime for when_runtime, _, _ in prepares) or scenario == "startup_and_runtime"
    assert sum(command == "shutdown" for command, _ in commands) == 1
    dog = next(params for command, params in commands if command == "watchdog")
    assert dog["focus_recovery"] and dog["auto_focus"] == emulator
    if scenario == "emulator_move_back":
        assert prepares[0][1]["reason"] == "move_back"
        assert prepares[0][2] - runtime_at < 8
    if scenario == "lock_before_input_then_resume":
        assert len(prepares) == 2
    if scenario in {"healthy", "crop_is_black"}:
        assert sum(command == "events" and params.get("frame_health", False) for command, params in commands) <= 12


@pytest.mark.parametrize(("scenario", "outcome", "expected"), [
    ("animated", "success", ["claim", "reward"]),
    ("late_receipt", "success", ["claim", "reward"]),
    ("retry", "success", ["claim", "claim", "reward"]),
    ("already_claimed", "success", ["reward"]),
    ("blocked", "game_start_timeout", ["claim", "claim"]),
    ("deadline", "game_start_timeout", []),
    ("stopped", "stopped", []),
])
def test_app_handles_monthly_card_before_running(
    entry, device, monkeypatch, monthly_startup_frames, scenario, outcome, expected,
):
    from module.game import adb, adb_ready

    now = 200.0

    def sleep(seconds):
        nonlocal now
        now += seconds

    clock = SimpleNamespace(monotonic=lambda: now, sleep=sleep, time=lambda: now)
    for clock_owner in (adb, adb_ready, entry):
        monkeypatch.setattr(clock_owner, "time", clock)
    monkeypatch.setattr(adb_ready, "wait_for_game", wait_for_game_frames)
    device["start_game_timeout"] = 12 / 60
    controller = AdbGameController(SimpleNamespace(ui_profile="touch_720", adb_tap_ms=None), logger=log)
    monkeypatch.setattr(module.game, "get_game_controller", lambda backend: controller)
    bridge = Bridge()
    client = module.game.adb_transport.ServiceClient.return_value
    client.closed = False
    client.close.side_effect = lambda: setattr(client, "closed", True)

    if scenario in {"deadline", "stopped"}:
        inputs = controller.get_input_handler()
        click = inputs.mouse_click
        display_available = controller._display_available

        def check_display():
            if scenario == "deadline":
                sleep(12)
            else:
                bridge.cancelled = True
            return display_available()

        def click_after_check(x, y):
            with monkeypatch.context() as patch:
                patch.setattr(controller, "_display_available", check_display)
                return click(x, y)

        monkeypatch.setattr(inputs, "mouse_click", click_after_check)

    taps = []
    events = []
    seq = 0
    claimed_at = None
    receipt_delay = 6.0 if scenario == "late_receipt" else 3.5
    scene = None
    closed = False

    def respond(command, **params):
        nonlocal seq, scene, claimed_at, closed
        if command == "create_display":
            return {"display_id": 65}, None
        if command == "launch":
            events.append({"event": "task_display_changed", "to": 65, "event_seq": 1})
        if command == "events":
            return {"events": events[params["after"]:], "event_seq": len(events)}, None
        if command == "frame":
            seq += 1
            if seq == 1:
                scene = "unrelated"
            elif closed:
                scene = "main"
            elif scenario == "already_claimed" or (claimed_at is not None and now - claimed_at >= receipt_delay):
                scene = "reward"
            elif claimed_at is None or now - claimed_at < 1.5:
                scene = "claim"
            else:
                scene = "animation"
                if seq % 2 == 0:
                    raise module.game.adb_transport.AdbError("timeout", "测试漏帧")
            return {
                "seq": seq, "display_id": 65, "crop": params["crop"], "encoding": "rgb",
                "timestamp_comparable": True, "image_ns": round(now * 1e9) + 1,
            }, monthly_startup_frames[scene]
        if command == "tap":
            assert (params["x"], params["y"]) == (641, 687)
            taps.append(scene)
            if scene == "claim":
                if scenario == "blocked" or (scenario == "retry" and len(taps) == 1):
                    return {"delivered": False}, None
                claimed_at = now
            elif scene == "reward":
                closed = True
            return {"delivered": True, "input_ns": round(now * 1e9)}, None
        return {"original_mode": "allowed"}, None

    client.request.side_effect = respond
    task = Mock(return_value=True)
    monkeypatch.setattr(rewards, "run_daily_training", task)
    assert start(entry, "DAILY", bridge) == outcome
    assert taps == expected
    assert task.call_count == (outcome == "success")
    assert any(call[0] == "gameReady" for call in bridge.calls) == (outcome == "success")


@pytest.mark.parametrize("instance_override", [False, True])
def test_progress_is_reported_at_each_write_and_the_setter_is_restored(entry, device, monkeypatch, instance_override):
    def set_value(key, value):
        device[key] = value

    if instance_override:
        monkeypatch.setitem(vars(cfg), "set_value", set_value)
    else:
        monkeypatch.delitem(vars(cfg), "set_value", raising=False)
        monkeypatch.setattr(type(cfg), "set_value", lambda self, key, value: set_value(key, value))
    original = cfg.set_value
    bridge = Bridge()
    remaining = [["拟造花萼（金）", "以太之蕾", 1]]

    def run(*, on_summary):
        assert bridge.progress is None
        cfg.set_value("unrelated", True)
        assert bridge.progress is None
        for key, value in (
            ("power_plan", remaining), ("last_run_timestamp", 1762900000.5), ("echo_of_war_timestamp", 1762900100),
            ("already_used_codes", ["ABC123"]),
        ):
            cfg.set_value(key, value)
            assert bridge.progress[key] == value
        assert bridge.calls.count(("progress",)) == 4
        return True

    monkeypatch.setattr(power, "run_standalone", run)

    assert start(entry, "POWER", bridge, power_plan=[["拟造花萼（金）", "回忆之蕾", 1], *remaining]) == "success"
    assert bridge.calls.count(("progress",)) == 5
    assert cfg.set_value == original
    assert ("set_value" in vars(cfg)) == instance_override


def test_routine_reports_each_step_with_its_reason_and_returns_the_progress(entry, device, monkeypatch):
    def routine(*, on_summary, on_step):
        on_step("清体力", "started", None)
        device["power_plan"] = []
        device["last_run_timestamp"] = 1762900000.5
        on_step("清体力", "succeeded", "已完成 1 次挑战")
        on_step("日常领奖", "started", None)
        log.error("邮件失败：未确认邮箱附件状态")
        log.error("日常领奖未完成")
        on_step("日常领奖", "failed", None)
        on_summary("已完成 1 次挑战")
        return False

    monkeypatch.setattr(rewards, "routine", routine)
    bridge = Bridge()

    assert start(entry, "ROUTINE", bridge, power_plan=[["拟造花萼（金）", "回忆之蕾", 1]], already_used_codes=["OLD1"]) == "task_failed"
    assert bridge.steps == [
        ("清体力", "started", None), ("清体力", "succeeded", "已完成 1 次挑战"),
        ("日常领奖", "started", None), ("日常领奖", "failed", "邮件失败：未确认邮箱附件状态"),
    ]
    assert bridge.summary is None
    assert bridge.progress == {
        "power_plan": [], "last_run_timestamp": 1762900000.5, "echo_of_war_timestamp": 0, "already_used_codes": ["OLD1"],
    }
    # 进度在清理之前交回，固定配置也已写入。
    assert bridge.calls.index(("progress",)) < bridge.calls.index(("cleaning",))
    assert device["control_backend"] == "adb" and device["power_enable"] is False


@pytest.mark.parametrize(("task", "target", "result"), [
    ("DAILY", (rewards, "run_daily_training"), True),
    ("POWER", (power, "run_standalone"), True),
    ("POWER", (power, "run_standalone"), False),
    ("REDEEM", (Redemption, "start"), True),
    ("REDEEM", (Redemption, "start"), False),
])
def test_single_tasks_report_one_step_around_the_windows_entry(entry, device, monkeypatch, task, target, result):
    def run(*, on_summary):
        if result:
            on_summary("每日实训活跃度 500/500")
        else:
            log.error("触屏清体力：未能确认当前开拓力")
        return result

    monkeypatch.setattr(*target, run)
    bridge = Bridge()

    assert start(entry, task, bridge) == ("success" if result else "task_failed")
    name = entry.SINGLE_STEPS[task]
    detail = "每日实训活跃度 500/500" if result else "触屏清体力：未能确认当前开拓力"
    assert bridge.steps == [(name, "started", None), (name, "succeeded" if result else "failed", detail)]
    assert bridge.summary == (detail if result else None)


def test_redeem_uses_the_codes_from_the_app(entry, device, monkeypatch):
    seen = []

    def run(*, on_summary):
        seen.append(cfg.redemption_code)
        log.hr("准备使用兑换码", 0)
        log.info(f"开始使用兑换码: {green('ABC123')} (1/2)")
        log.info(f"当前界面: {green('主界面')}")
        log.info(f"兑换码已被使用: {yellow('永远不会抛弃你')} (2/2)")
        on_summary("兑换成功 1 个，兑换码已被使用 1 个")
        return True

    monkeypatch.setattr(Redemption, "start", run)
    bridge = Bridge()

    assert start(entry, "REDEEM", bridge, redemption_code=["ABC123", "永远不会抛弃你"]) == "success"
    assert seen == [["ABC123", "永远不会抛弃你"]]
    assert [call[2] for call in bridge.calls if call[:2] == ("log", "INFO")][-4:] == [
        "准备使用兑换码", "开始使用兑换码: ABC123 (1/2)", "当前界面: 主界面",
        "兑换码已被使用: 永远不会抛弃你 (2/2)",
    ]
    assert bridge.steps == [("兑换码", "started", None), ("兑换码", "succeeded", "兑换成功 1 个，兑换码已被使用 1 个")]


def test_each_run_reads_the_build_target_again(entry, device, monkeypatch):
    # App 进程会连续执行多轮，上一轮读到的培养目标不能留给单独运行的清体力。
    from tasks.daily.buildtarget import BuildTarget

    monkeypatch.setattr(BuildTarget, "_initialized", True)
    monkeypatch.setattr(BuildTarget, "_target_instances", {"侵蚀隧洞": ["睿治之径"]})

    def run(*, on_summary):
        assert not BuildTarget._initialized
        assert BuildTarget._target_instances == {}
        return True

    monkeypatch.setattr(power, "run_standalone", run)
    assert start(entry, "POWER", Bridge()) == "success"


def test_android_entry_exports_debug_and_traceback_and_restores_log_levels(entry, device, monkeypatch):
    from PIL import Image
    from module.game import adb_ready
    from module.ocr.ocr import OCR
    from tasks.base.task_steps import GameRecoveryError

    original_level = log.logger.level
    original_handlers = tuple(log.logger.handlers)
    handler_levels = [handler.level for handler in original_handlers]

    monkeypatch.setattr(adb_ready.ImageUtils, "scale_and_match_template", lambda *_: (0.45, (0, 0)))

    def fail(*, on_summary):
        adb_ready._match(Image.new("RGB", (1280, 720)), "click_enter", None)
        OCR.log_results(SimpleNamespace(logger=log), [{"txt": "委托"}])
        log.debug(f"识别目标: {green('委托')}")
        raise GameRecoveryError(red("委托失败后无法回到可操作界面"))

    monkeypatch.setattr(rewards, "run_daily_training", fail)
    bridge = Bridge()

    assert start(entry, "DAILY", bridge) == "runtime_error"
    diagnostics = [call[2] for call in bridge.calls if call[:2] == ("log", "DEBUG")]
    assert len(diagnostics) == 1
    assert "ADB 启动模板 click_enter" in diagnostics[0] and "相似度=0.450 阈值=0.90" in diagnostics[0]
    assert "OCR识别结果: ['委托']" in diagnostics[0]
    assert "识别目标: 委托" in diagnostics[0]
    assert all("\033[" not in call[2] for call in bridge.calls if call[0] == "log")
    assert any(call[:2] == ("log", "ERROR") and "Traceback (most recent call last):" in call[2]
               for call in bridge.calls)
    assert log.logger.level == original_level
    assert tuple(log.logger.handlers) == original_handlers
    assert [handler.level for handler in log.logger.handlers] == handler_levels


def test_config_write_warning_reaches_the_app_and_allows_the_task_to_continue(entry, device, monkeypatch):
    from module.overview.readings import save_reading

    continued = Mock()

    def task(*, on_summary):
        config = SimpleNamespace(set_value=Mock(side_effect=OSError("配置暂时不可写")))
        save_reading(config, "overview_power", 120)
        continued()
        return True

    monkeypatch.setattr(rewards, "run_daily_training", task)
    bridge = Bridge()

    assert start(entry, "DAILY", bridge) == "success"
    continued.assert_called_once_with()
    assert bridge.steps == [("每日实训", "started", None), ("每日实训", "succeeded", None)]
    warnings = [call[2] for call in bridge.calls if call[:2] == ("log", "WARNING")]
    assert len(warnings) == 1
    assert "无法保存总览读数 overview_power，本次任务继续" in warnings[0]
    assert "OSError: 配置暂时不可写" in warnings[0]
    assert not any(call[:2] == ("log", "ERROR") for call in bridge.calls)


def test_settings_that_do_not_match_report_no_progress(entry, device):
    bridge = Bridge()
    assert entry.run(str(ROOT), "token", 29, "10", "Redmi", False, "DAILY", "{}", False, True, "zh_CN", bridge) == "runtime_error"
    assert bridge.progress is None
    assert ("cleaning",) in bridge.calls


def test_stop_before_the_task_keeps_the_progress_report(entry, device, monkeypatch):
    from utils.pause import RunStopRequested

    def stopped(*, on_summary):
        raise RunStopRequested()

    monkeypatch.setattr(rewards, "run_daily_training", stopped)
    bridge = Bridge()
    assert start(entry, "DAILY", bridge) == "stopped"
    assert bridge.steps == [("每日实训", "started", None)]
    assert bridge.progress is not None


@pytest.mark.parametrize("cancelled", [False, True])
def test_cleanup_closes_the_cloud_app_even_after_stop(entry, device, monkeypatch, cancelled):
    client = module.game.adb_transport.ServiceClient.return_value
    controller = module.game.get_game_controller.return_value
    client.closed = False
    client.close.side_effect = lambda: setattr(client, "closed", True)
    bridge = Bridge()
    cleanup = []

    def finish_run(*, graceful):
        session = controller.attach_virtual_session.call_args.args[1]
        cleanup.append((graceful, session.cleaning))
        # 按了停止之后，收尾仍要能把 stop_app 发到设备端。
        session.request("stop_app", package="com.miHoYo.cloudgames.hkrpg")

    def run_task(**_):
        bridge.cancelled = cancelled
        return True

    controller.finish_run.side_effect = finish_run
    monkeypatch.setattr(rewards, "run_daily_training", run_task)

    assert start(entry, "DAILY", bridge, adb_game_client="cloud") == ("stopped" if cancelled else "success")
    assert cleanup == [(not cancelled, True)]
    commands = [call.args[0] for call in client.request.call_args_list]
    assert "stop_app" in commands
    mutes = [call.kwargs["package"] for call in client.request.call_args_list if call.args[0] == "mute"]
    assert mutes and set(mutes) == {"com.miHoYo.cloudgames.hkrpg"}
    controller.close.assert_not_called()


def test_session_waits_for_late_replies_during_the_task_but_not_in_cleanup(entry, device, monkeypatch):
    client = module.game.adb_transport.ServiceClient.return_value
    controller = module.game.get_game_controller.return_value
    graces = []

    def run_task(**_):
        graces.append(("task", client.late_reply_grace))
        return True

    controller.finish_run.side_effect = lambda *, graceful: graces.append(("cleanup", client.late_reply_grace))
    monkeypatch.setattr(rewards, "run_daily_training", run_task)

    assert start(entry, "DAILY", Bridge()) == "success"
    # 运行中设备端晚几秒回包也接着等，收尾只按原时限尽力而为。
    assert graces == [("task", entry._AppSession._LATE_REPLY_GRACE), ("cleanup", 0.0)]
    assert entry._AppSession._LATE_REPLY_GRACE >= 8



def test_task_log_hides_uid_before_it_reaches_the_app(entry):
    bridge = Bridge()
    handler = entry._TaskLog(bridge)

    handler.emit(record(logging.INFO, "当前账号 UID:100937547"))
    handler.emit(record(logging.DEBUG, "OCR识别结果: ['100937547', '开拓等级 70']"))
    handler.flush_diagnostics()

    assert bridge.calls[0] == ("log", "INFO", "当前账号 UID:***")
    assert bridge.calls[1][:2] == ("log", "DEBUG")
    assert bridge.calls[1][2].endswith("OCR识别结果: ['*********', '开拓等级 70']")


def full_screen(color="white"):
    return Image.new("RGB", (1280, 720), color)


def test_repeated_production_sequence_keeps_first_arrival_time_and_is_saved(entry, monkeypatch, tmp_path):
    now = 100.0
    monkeypatch.setattr(entry, "time", SimpleNamespace(time=lambda: now, monotonic=lambda: now))
    bridge = Bridge()
    handler = entry._TaskLog(bridge)
    controller = SimpleNamespace(frame_sequence=1, capture_frame=Mock(side_effect=lambda: (full_screen(), (), 1)))
    original = controller.capture_frame
    restore = entry._remember_screens(handler, controller)
    try:
        controller.capture_frame()
        assert handler.screen_time == 100000
        now += 76.2
        controller.capture_frame()
        assert handler.screen_time == 100000
        assert handler.screen_seq == 1
        handler.capture_error_screen = Mock(return_value=False)
        handler.keep_frame(int(now * 1000), "生产端停帧")
    finally:
        restore()
    assert controller.capture_frame is original
    assert any(call[:2] == ("log", "WARNING") and "76.2 秒" in call[2] and "seq=1" in call[2]
               for call in bridge.calls)
    saved = handler.save_frames(tmp_path)
    assert saved[0]["frame_time"] == 100000
    assert saved[0]["frame_seq"] == 1
    assert json.loads((tmp_path / "frames.json").read_text(encoding="utf-8")) == saved


def test_new_sequence_and_legacy_calls_refresh_cached_time(entry, monkeypatch):
    now = 100.0
    monkeypatch.setattr(entry, "time", SimpleNamespace(time=lambda: now, monotonic=lambda: now))
    handler = entry._TaskLog(Bridge())
    image = full_screen()
    handler.remember_screen(image, seq=1)
    now += 10
    handler.remember_screen(image, seq=2)
    assert handler.screen_time == 110000 and handler.screen_seq == 2
    now += 10
    handler.remember_screen(image)
    assert handler.screen_time == 120000 and handler.screen_seq is None
    now += 10
    handler.remember_screen(image)
    assert handler.screen_time == 130000


@pytest.mark.parametrize("seq", [None, 0, -1, True, "1"])
def test_invalid_sequence_preserves_legacy_cache_timestamp_behavior(entry, monkeypatch, tmp_path, seq):
    now = 100.0
    monkeypatch.setattr(entry, "time", SimpleNamespace(time=lambda: now, monotonic=lambda: now))
    handler = entry._TaskLog(Bridge())
    image = full_screen()
    handler.remember_screen(image, seq=seq)
    now += 10
    handler.remember_screen(image, seq=seq)
    assert handler.screen_time == 110000 and handler.screen_seq is None
    handler.keep_frame(111000, "缓存截图")
    assert "frame_seq" not in handler.save_frames(tmp_path)[0]


@pytest.mark.parametrize("scenario", ["fresh", "timeout", "exception", "bad_frame", "late", "stopped",
                                     "stop_during_capture", "outer_error_stop", "nested_error"])
def test_error_frame_refreshes_after_only_cropped_screens(entry, device, monkeypatch, tmp_path, scenario):
    """局部识别继续推进后，错误附件应是现场的新整屏，而非之前的导航页。"""
    device["adb_tap_ms"] = 50
    controller = AdbGameController(cfg, logger=log)
    monkeypatch.setattr(module.game, "get_game_controller", lambda backend: controller)
    client = module.game.adb_transport.ServiceClient.return_value
    client.hello = {"features": []}
    current = full_screen("red")
    requests = []
    bridge = Bridge()
    clock = SimpleNamespace(now=time.time() - 100, elapsed=0.0)
    test_time = SimpleNamespace(
        time=lambda: clock.now, monotonic=lambda: clock.elapsed,
        strftime=time.strftime, localtime=time.localtime,
    )
    monkeypatch.setattr(entry, "time", test_time)
    monkeypatch.setattr(importlib.import_module("module.game.adb"), "time", test_time)
    original_error = "触屏清体力：编队页开始挑战按钮无法点击"

    def respond(command, **params):
        if command == "create_display":
            return {"display_id": 65}, None
        if command == "events":
            events = [{"event": "task_display_changed", "event_seq": 1, "to": 65}]
            return {"events": events if params["after"] == 0 else [], "event_seq": 1}, None
        if command == "frame":
            requests.append(params)
            if len(requests) == 3:
                assert params["crop"] == [0, 0, 1280, 720]
                assert params["min_seq"] == 3
                assert 0 < params["timeout"] <= 2 and params["timeout_ms"] <= 1000
                if scenario == "timeout":
                    raise module.game.adb_transport.AdbError("timeout", "暂时无新帧")
                if scenario == "exception":
                    raise OSError("截图读取失败 UID:100937547")
                if scenario == "bad_frame":
                    return {"seq": 1, "display_id": 65, "crop": params["crop"], "encoding": "rgb"}, current.tobytes()
                if scenario == "late":
                    clock.elapsed += 3
                if scenario in {"stop_during_capture", "outer_error_stop"}:
                    from utils.pause import RunStopRequested
                    bridge.cancelled = True
                    raise RunStopRequested()
                if scenario == "nested_error":
                    log.error("诊断取帧期间的附加错误")
            x, y, width, height = params["crop"]
            image = current.crop((x, y, x + width, y + height))
            return {"seq": len(requests), "display_id": 65, "crop": params["crop"], "encoding": "rgb"}, image.tobytes()
        return {"original_mode": "allowed"}, None

    client.request.side_effect = respond
    module.ocr.ocr.recognize_multi_lines.return_value = []

    def daily(on_summary):
        nonlocal current
        controller.capture_frame()
        current = full_screen("blue")
        controller.capture_frame(crop=(0, 0, .1, .1))
        clock.now += 100
        if scenario == "stopped":
            bridge.cancelled = True
        if scenario == "outer_error_stop":
            raise RuntimeError(original_error)
        log.error(original_error)
        # 步骤收尾的概括错误不应再次取帧，也不能挤掉现场。
        log.error("每日实训未完成")
        return False

    monkeypatch.setattr(rewards, "run_daily_training", daily)
    result = entry.run(str(ROOT), "token", 29, "10", "Redmi", False, "DAILY", payload(), False, False, "zh_CN",
                       bridge, str(tmp_path / "frames"))

    assert result == ("stopped" if scenario in {"stopped", "stop_during_capture", "outer_error_stop"} else "task_failed")
    if scenario in {"stop_during_capture", "outer_error_stop"}:
        assert not (tmp_path / "frames").exists()
        assert len(requests) == 3
        return
    fresh = scenario in {"fresh", "nested_error"}
    with Image.open(tmp_path / "frames" / "error-1.png") as image:
        assert image.getpixel((10, 10)) == ((0, 0, 255) if fresh else (255, 0, 0))
        assert image.getpixel((40, 700)) == (0, 0, 0)
    saved = json.loads((tmp_path / "frames" / "frames.json").read_text(encoding="utf-8"))
    assert len(saved) == 1 and saved[0]["message"] == original_error
    assert saved[0]["cached"] is not fresh
    assert saved[0]["frame_time"] == int((clock.now if fresh else clock.now - 100) * 1000)
    if scenario != "stopped":
        assert bridge.steps[-1] == ("每日实训", "failed", original_error)
    if not fresh and scenario != "stopped":
        stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime((clock.now - 100)))
        assert any(call[:2] == ("log", "WARNING") and f"使用 {stamp} 的缓存画面（距报错 " in call[2]
                   for call in bridge.calls)
    assert "100937547" not in str(bridge.calls)
    assert len(requests) == (2 if scenario == "stopped" else 3)
    assert not any(call.args[0] in {"tap", "swipe", "touch", "wake", "recover_display_focus"}
                   for call in client.request.call_args_list)


def test_error_frames_keep_the_first_and_the_latest_two(entry, tmp_path):
    handler = entry._TaskLog(Bridge())
    for number in range(1, 6):
        handler.remember_screen(full_screen((number * 40, 255, 255)))
        handler.emit(record(logging.ERROR, f"第 {number} 次出错"))
        # 同一张画面上的后续错误不再多存一张。
        handler.emit(record(logging.ERROR, f"第 {number} 次出错的补充"))

    saved = handler.save_frames(tmp_path)

    assert [item["message"] for item in saved] == ["第 1 次出错", "第 4 次出错", "第 5 次出错"]
    assert [item["file"] for item in saved] == ["error-1.png", "error-2.png", "error-3.png"]
    assert json.loads((tmp_path / "frames.json").read_text(encoding="utf-8")) == saved
    assert sorted(path.name for path in tmp_path.iterdir()) == ["error-1.png", "error-2.png", "error-3.png", "frames.json"]
    assert handler.frames == []
    assert handler.save_frames(tmp_path / "again") == []
    assert not (tmp_path / "again").exists()


def test_errors_before_the_first_full_screen_keep_no_frame(entry, tmp_path):
    handler = entry._TaskLog(Bridge())
    handler.emit(record(logging.ERROR, "OCR 模型校验失败"))
    assert handler.save_frames(tmp_path) == []


def test_saved_frames_hide_uid_and_keep_the_screen_in_memory_unchanged(entry, tmp_path):
    handler = entry._TaskLog(Bridge())
    screen = full_screen()
    handler.remember_screen(screen)
    handler.emit(record(logging.ERROR, "Traceback (most recent call last):\n  File \"adb_ready.py\", line 61\n"
                                       "module.game.adb_transport.AdbError: 等待游戏就绪超时"))
    ocr = Mock()
    ocr.recognize_multi_lines.return_value = [
        [[[600, 300], [760, 300], [760, 330], [600, 330]], ("UID:100937547", 0.99)],
        [[[100, 300], [300, 300], [300, 330], [100, 330]], ("开拓等级 70", 0.99)],
    ]

    saved = handler.save_frames(tmp_path, ocr)

    assert saved[0]["message"] == "module.game.adb_transport.AdbError: 等待游戏就绪超时"
    assert saved[0]["ocr"] is True and saved[0]["frame_time"] > 0
    with Image.open(tmp_path / "error-1.png") as image:
        assert image.getpixel((40, 700)) == (0, 0, 0)
        assert image.getpixel((800, 30)) == (0, 0, 0)
        assert image.getpixel((680, 315)) == (0, 0, 0)
        assert image.getpixel((200, 315)) == (255, 255, 255)
        assert image.getpixel((10, 10)) == (255, 255, 255)
    assert screen.getpixel((40, 700)) == (255, 255, 255)


def test_cloud_frames_cover_the_passport_corner_when_ocr_fails(entry, tmp_path):
    handler = entry._TaskLog(Bridge())
    handler.remember_screen(full_screen())
    handler.emit(record(logging.ERROR, "云·星穹铁道启动超时"))
    ocr = Mock()
    ocr.recognize_multi_lines.side_effect = TypeError("string indices must be integers")

    saved = handler.save_frames(tmp_path, ocr, cloud=True)

    assert saved[0]["ocr"] is False
    with Image.open(tmp_path / "error-1.png") as image:
        assert image.getpixel((10, 10)) == (0, 0, 0)


@pytest.mark.parametrize("save_fails", [False, True])
def test_run_saves_masked_error_frames_before_ocr_exits(entry, device, monkeypatch, tmp_path, save_fails):
    import module.automation

    automation = module.automation.auto
    screen = full_screen()
    controller = module.game.get_game_controller.return_value
    capture = Mock(side_effect=[(full_screen("red"), (0, 0, 1280, 720), 1),
                                (screen, (0, 0, 1280, 720), 1)])
    monkeypatch.setattr(controller, "capture_frame", capture)
    monkeypatch.setattr(module.game.adb_ready, "wait_for_game", lambda *args, **kwargs: controller.capture_frame())
    monkeypatch.setattr(automation, "_is_debug_enabled", lambda: False)
    original_screenshot = automation.take_screenshot
    if save_fails:
        monkeypatch.setattr(Image.Image, "save", Mock(side_effect=OSError("写入截图失败")))
    module.ocr.ocr.recognize_multi_lines.return_value = []
    exits = []
    module.ocr.ocr.exit_ocr.side_effect = lambda: exits.append((tmp_path / "frames" / "frames.json").exists())

    def daily(on_summary):
        automation.take_screenshot()
        log.error("每日实训页：400 档礼盒点击后仍显示可领取")
        return False

    monkeypatch.setattr(rewards, "run_daily_training", daily)
    bridge = Bridge()

    result = entry.run(str(ROOT), "token", 29, "10", "Redmi", False, "DAILY", payload(), False, True, "zh_CN",
                       bridge, str(tmp_path / "frames"))

    assert result == "task_failed"
    assert exits == [not save_fails]
    if save_fails:
        assert any(call[:2] == ("log", "WARNING") and "出错时的游戏画面未能保存：写入截图失败" in call[2]
                   for call in bridge.calls)
    else:
        saved = json.loads((tmp_path / "frames" / "frames.json").read_text(encoding="utf-8"))
        assert [item["message"] for item in saved] == ["每日实训页：400 档礼盒点击后仍显示可领取"]
        with Image.open(tmp_path / "frames" / saved[0]["file"]) as image:
            assert image.getpixel((10, 10)) == (255, 255, 255)
        assert any(call[:2] == ("log", "INFO") and "已保存出错时的游戏画面 1 张" in call[2] for call in bridge.calls)
    assert capture.call_count == 2
    # 收尾后撤掉截图包装，App 进程里的下一轮重新装。
    assert vars(controller)["capture_frame"] is capture
    assert automation.take_screenshot == original_screenshot


def test_error_frames_keep_last_full_screen_and_do_not_leak_into_the_next_run(entry, device, monkeypatch, tmp_path):
    controller = module.game.get_game_controller.return_value
    image = full_screen("white")
    capture = Mock(side_effect=[
        (image, (0, 0, 1280, 720), 1),
        (image.crop((0, 0, 80, 80)), (0, 0, 80, 80), 1), False,
        module.game.adb_transport.AdbError("frame_timeout", "暂时无新帧"), False,
    ])
    monkeypatch.setattr(controller, "capture_frame", capture)
    module.ocr.ocr.recognize_multi_lines.return_value = []

    def daily(on_summary):
        controller.capture_frame()
        controller.capture_frame(crop=(0, 0, .0625, 1 / 9))
        controller.capture_frame()
        controller.capture_frame()

    monkeypatch.setattr(rewards, "run_daily_training", daily)
    bridge = Bridge()
    result = entry.run(str(ROOT), "token", 29, "10", "Redmi", False, "DAILY", payload(), False, True, "zh_CN",
                       bridge, str(tmp_path / "first"))
    assert result == "frame_timeout"
    saved = json.loads((tmp_path / "first" / "frames.json").read_text(encoding="utf-8"))
    assert len(saved) == 1 and "暂时无新帧" in saved[0]["message"]
    with Image.open(tmp_path / "first" / saved[0]["file"]) as frame:
        assert frame.size == (1280, 720)
        assert frame.getpixel((10, 10)) == (255, 255, 255)
        assert frame.getpixel((40, 700)) == (0, 0, 0)
    assert image.getpixel((40, 700)) == (255, 255, 255)
    assert vars(controller)["capture_frame"] is capture

    def no_frame(on_summary):
        assert not controller.capture_frame()
        log.error("本轮任务未完成")
        return False

    monkeypatch.setattr(rewards, "run_daily_training", no_frame)
    bridge = Bridge()
    result = entry.run(str(ROOT), "token", 29, "10", "Redmi", False, "DAILY", payload(), False, True, "zh_CN",
                       bridge, str(tmp_path / "second"))
    assert result == "task_failed"
    assert not (tmp_path / "second").exists()
    assert any(call[:2] == ("log", "WARNING") and "未取得可用的整屏游戏画面" in call[2] for call in bridge.calls)
    assert capture.call_count == 5
    assert vars(controller)["capture_frame"] is capture


def test_cloud_queue_failure_saves_the_selection_screen(entry, device, monkeypatch, tmp_path):
    from module.game import adb, adb_cloud, adb_cloud_progress, adb_ready
    from tests.test_module.test_adb_cloud import Clock, CloudSession, row

    device["adb_tap_ms"] = 50
    clock = Clock()
    clock.time = lambda: clock.now
    for owner in (adb, adb_cloud, adb_cloud_progress, adb_ready, entry):
        monkeypatch.setattr(owner, "time", clock)
    main_only_startup(monkeypatch)
    monkeypatch.setattr(adb_ready, "wait_for_game", wait_for_game_frames)
    monkeypatch.setattr(adb_ready.screen, "get_current_screen", lambda **kwargs: False)
    monkeypatch.setattr(adb_cloud, "ocr", module.ocr.ocr)
    controller = AdbGameController(cfg, logger=log)
    monkeypatch.setattr(module.game, "get_game_controller", lambda backend: controller)
    session = CloudSession(clock)
    session.add_scene("select", [row("请选择排队队列"), row("普通队列", 750, 400),
                                 row("预计等待>30分钟", 750, 450)])
    session.scene = "select"
    client = module.game.adb_transport.ServiceClient.return_value
    client.hello = session.client.hello
    client.closed = False
    client.close.side_effect = lambda: setattr(client, "closed", True)

    def respond(command, **params):
        if command in {"mute", "shutdown"}:
            return {"original_mode": "allowed"}, None
        return session.request(command, **params)

    client.request.side_effect = respond
    module.ocr.ocr.recognize_multi_lines.side_effect = session.recognize
    task = Mock(return_value=True)
    monkeypatch.setattr(rewards, "run_daily_training", task)
    bridge = Bridge()
    result = entry.run(str(ROOT), "token", 34, "14", "iQOO", False, "DAILY",
                       payload(adb_game_client="cloud"), False, True, "zh_CN", bridge, str(tmp_path / "frames"))

    assert result == "cloud_app_input_unconfirmed"
    assert task.call_count == 0
    assert len(session.taps) == 3
    assert all(b[1] - a[1] >= 5 for a, b in zip(session.taps, session.taps[1:]))
    saved = json.loads((tmp_path / "frames" / "frames.json").read_text(encoding="utf-8"))
    assert len(saved) == 1 and "云 App 页面持续未响应" in saved[0]["message"]
    assert 0 < saved[0]["frame_time"] <= saved[0]["error_time"]
    with Image.open(tmp_path / "frames" / saved[0]["file"]) as frame:
        assert frame.size == (1280, 720)
        assert frame.getpixel((400, 500)) == session.images["select"].getpixel((400, 500))
        assert frame.getpixel((10, 10)) == (0, 0, 0)
        assert frame.getpixel((40, 700)) == (0, 0, 0)
    assert any(call[:2] == ("log", "INFO") and "已保存出错时的游戏画面 1 张" in call[2] for call in bridge.calls)
    assert "capture_frame" not in vars(controller)


def test_run_without_a_frame_folder_saves_nothing(entry, device, monkeypatch, tmp_path):
    import module.automation

    automation = module.automation.auto
    monkeypatch.setattr(automation, "take_screenshot", Mock(return_value=None))
    monkeypatch.setattr(rewards, "run_daily_training", Mock(side_effect=RuntimeError("意外错误")))
    bridge = Bridge()

    assert start(entry, "DAILY", bridge) == "runtime_error"
    assert not any("出错时的游戏画面" in str(call) for call in bridge.calls)


def test_close_still_shuts_down_when_restoring_audio_fails(entry, monkeypatch):
    bridge = Bridge()
    client = Mock(closed=False)

    def respond(command, **params):
        if command == "mute":
            raise module.game.adb_transport.AdbError("timeout", "设备端服务没有回应")
        return {}, None

    client.request.side_effect = respond
    warning = Mock()
    monkeypatch.setattr(log, "warning", warning)
    session = entry._AppSession(client, bridge)
    session._muted_package = "com.miHoYo.hkrpg"

    session.close()

    warning.assert_called_once_with("游戏音频恢复仍待确认：设备端服务没有回应")
    assert [call.args[0] for call in client.request.call_args_list] == ["mute", "shutdown"]
    client.close.assert_called_once_with()
    # 恢复没有确认，下次打开 App 时还要再检查一遍音频。
    assert ("audioRecoveryPending", False) not in bridge.calls


def test_proguard_keeps_every_bridge_method_called_from_python():
    source = (ROOT / "Android/app/src/main/python/android_task.py").read_text(encoding="utf-8")
    proguard = (ROOT / "Android/app/proguard-rules.pro").read_text(encoding="utf-8")
    called = set(re.findall(r"\bbridge\.([A-Za-z_][A-Za-z0-9_]*)\s*\(", source))
    assert "cloudState" in called
    kept = set(re.findall(r"\bpublic\s+\S+\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(", proguard))
    missing = sorted(called - kept)
    assert not missing, f"proguard-rules.pro 缺少 TaskRun 成员保留规则：{missing}"


@pytest.mark.parametrize("outcome", ["false", "raise"])
def test_single_cloud_task_failure_reports_cloud_floating_ball(entry, device, monkeypatch, outcome):
    import module.automation
    from module.game import adb_cloud

    automation = module.automation.auto
    frame = full_screen()

    def capture(*args, **kwargs):
        automation.screenshot = frame
        return frame, (0, 0, 1280, 720), 1

    monkeypatch.setattr(automation, "take_screenshot", capture)
    monkeypatch.setattr(
        adb_cloud.ocr,
        "recognize_multi_lines",
        Mock(return_value=[[[[20, 20], [200, 20], [200, 50], [20, 50]], ("本次游戏：0小时7分钟", 0.99)]]),
    )

    def daily(on_summary):
        if outcome == "raise":
            raise RuntimeError("未识别到左上角徽标中的当前活跃度")
        return False

    monkeypatch.setattr(rewards, "run_daily_training", daily)
    bridge = Bridge()

    assert start(entry, "DAILY", bridge, adb_game_client="cloud") == "cloud_floating_ball"
    assert any(call[:2] == ("log", "ERROR") and "悬浮球" in call[2] for call in bridge.calls)


def test_device_wake_event_logs_level_and_syncs_panel_degradation(entry):
    bridge = Bridge()
    session = entry._AppSession(Mock(closed=False), bridge)

    # 正常自动唤醒走 INFO，不改 panelOff
    session.record_event({
        "event": "device_wake", "trigger": "watchdog", "method": "power_manager",
        "attempt": 1, "interactive_after": True, "panel_off": False, "tripped": False,
    })
    assert any(call[:2] == ("log", "INFO") and "device_wake" in call[2] for call in bridge.calls)
    assert ("panelChanged", False) not in bridge.calls

    # 唤醒后重关面板失败走 WARNING 并同步 bridge.panelChanged(False)
    bridge.calls.clear()
    session.record_event({
        "event": "device_wake", "trigger": "watchdog", "method": "power_manager",
        "attempt": 2, "interactive_after": True, "panel_reapplied": False, "panel_off": False, "tripped": False,
    })
    warnings = [call[2] for call in bridge.calls if call[:2] == ("log", "WARNING")]
    assert any("device_wake" in line for line in warnings)
    assert any("保持亮屏" in line for line in warnings)
    assert ("panelChanged", False) in bridge.calls

    # 触发熔断走 WARNING
    bridge.calls.clear()
    session.record_event({
        "event": "device_wake", "trigger": "watchdog", "method": "none",
        "attempt": 5, "interactive_after": False, "panel_off": False, "tripped": True,
        "trip_reason": "too_many_wakes_in_window",
    })
    assert any(call[:2] == ("log", "WARNING") and "too_many_wakes_in_window" in call[2] for call in bridge.calls)


@pytest.mark.parametrize("status_fails", [False, True])
def test_device_asleep_records_power_status_snapshot_without_masking_error(entry, device, monkeypatch, status_fails):
    client = module.game.adb_transport.ServiceClient.return_value
    client.closed = False
    power_snapshot = {
        "interactive": False, "keyguard_locked": True, "panel_off": False,
        "keep_awake": {"enabled": True, "ok": False, "wake_tripped": True},
    }

    def respond(command, **params):
        if command == "status":
            if status_fails:
                raise module.game.adb_transport.AdbError("timeout", "status timed out")
            return {"power": power_snapshot}, None
        return {"original_mode": "allowed"}, None

    client.request.side_effect = respond
    monkeypatch.setattr(
        rewards, "run_daily_training",
        Mock(side_effect=module.game.adb_transport.AdbError("device_asleep", "the device is asleep")),
    )
    bridge = Bridge()

    assert start(entry, "DAILY", bridge) == "device_asleep"
    debug_lines = [call[2] for call in bridge.calls if call[:2] == ("log", "DEBUG")]
    if status_fails:
        assert any("息屏中止时读取设备电源快照失败" in line for line in debug_lines)
    else:
        assert any("息屏中止时设备电源快照" in line and "wake_tripped" in line for line in debug_lines)
    commands = [call.args[0] for call in client.request.call_args_list]
    assert "status" in commands
    assert any(call.args == ("keep_awake",) and call.kwargs.get("on") is False for call in client.request.call_args_list)


@pytest.mark.parametrize("failing_command", ["keep_awake", "mute"])
@pytest.mark.parametrize("error_code", ["disconnected", "invalid_response"])
def test_keep_awake_and_mute_transport_failure_aborts_before_launch(
    entry, device, monkeypatch, failing_command, error_code,
):
    client = module.game.adb_transport.ServiceClient.return_value
    controller = module.game.get_game_controller.return_value
    bridge = Bridge()
    client.closed = False
    client.hello = {"features": ["keep_awake"]}

    def respond(command, **params):
        if command == failing_command:
            client.closed = True
            if error_code == "disconnected":
                raise module.game.adb_transport.disconnected(f"{command}/receive, TimeoutError")
            raise module.game.adb_transport.AdbError("invalid_response", "ADB 设备端服务返回了无效的响应")
        return {"original_mode": "allow"}, None

    client.request.side_effect = respond
    run_task = Mock(return_value=True)
    monkeypatch.setattr(rewards, "run_daily_training", run_task)

    result = start(entry, "DAILY", bridge)

    assert result == error_code
    assert ("gameEvent", "keep_awake_unavailable", -1) not in bridge.calls
    assert ("gameEvent", "mute_unavailable", -1) not in bridge.calls
    controller.start_game_process.assert_not_called()
    run_task.assert_not_called()
    if error_code == "disconnected":
        reports = [call for call in bridge.calls if call[0] == "deviceDisconnected"]
        assert len(reports) == 1 and f"{failing_command}/receive, TimeoutError" in reports[0][1]
    if failing_command == "mute":
        recovery_states = [args[1] for args in bridge.calls if args[0] == "audioRecoveryPending"]
        assert recovery_states == [True]


def test_mute_disconnect_through_real_socket_preserves_first_failure_without_bad_fd(entry, device, monkeypatch):
    from threading import Thread
    from tests.test_module.test_adb_backend import FakeS1

    with FakeS1() as server:
        server.token = "token"
        server.features = ["frame_after_ns", "keep_awake"]
        server.drop_command = "mute"
        thread = Thread(target=lambda: server.serve_forever(poll_interval=0.01), daemon=True)
        thread.start()
        bridge = Bridge()
        bridge.openDevice = lambda: server.server_address[1]
        clients = []

        def connect(*args, **kwargs):
            client = DeviceServiceClient(*args, **kwargs)
            clients.append(client)
            return client

        monkeypatch.setattr(module.game.adb_transport, "ServiceClient", connect)
        controller = module.game.get_game_controller.return_value
        run_task = Mock(return_value=True)
        monkeypatch.setattr(rewards, "run_daily_training", run_task)
        try:
            result = start(entry, "DAILY", bridge)
            assert result == "disconnected"
            controller.start_game_process.assert_not_called()
            run_task.assert_not_called()
            commands = [request["cmd"] for request in server.requests]
            assert "mute" in commands and "watchdog" not in commands
            reports = [call for call in bridge.calls if call[0] == "deviceDisconnected"]
            assert len(reports) == 1 and "mute/receive, EOFError" in reports[0][1]
            error_logs = [call[2] for call in bridge.calls if call[:2] == ("log", "ERROR")]
            assert any("mute/receive, EOFError" in line for line in error_logs)
            assert all("Bad file descriptor" not in line for line in error_logs)
        finally:
            for client in clients:
                client.close()
            server.shutdown()
            thread.join(timeout=2)
            assert not thread.is_alive()


def test_startup_input_unresponsive_event_forwards_to_bridge_without_watchdog_log(entry):
    bridge = Bridge()
    session = entry._AppSession(Mock(closed=False), bridge)

    session.record_event({"event": "startup_input_unresponsive", "taps": 6, "elapsed_seconds": 30.2})

    assert bridge.calls == [("startupInputUnresponsive",)]


def test_touch_unresponsive_returns_code_and_saves_error_frame(entry, device, monkeypatch, tmp_path):
    controller = module.game.get_game_controller.return_value
    frame = Image.new("RGB", (1280, 720), (30, 40, 50))
    controller.capture_frame.return_value = (frame, (0, 0, 1280, 720), 1)
    module.ocr.ocr.recognize_multi_lines.return_value = []

    def unresponsive_wait(ctrl, *_args, **_kwargs):
        ctrl.capture_frame()
        raise module.game.adb_transport.AdbError("touch_unresponsive", "标题界面连续点按无响应")

    monkeypatch.setattr(module.game.adb_ready, "wait_for_game", unresponsive_wait)
    bridge = Bridge()
    frames_dir = tmp_path / "run-frames"

    result = entry.run(
        str(ROOT), "token", 36, "16", "PJX110", False, "DAILY", payload(),
        False, True, "zh_CN", bridge, str(frames_dir),
    )

    assert result == "touch_unresponsive"
    assert (frames_dir / "error-1.png").is_file()
    index = json.loads((frames_dir / "frames.json").read_text(encoding="utf-8"))
    assert len(index) == 1 and "标题界面连续点按无响应" in index[0]["message"]


@pytest.mark.parametrize("already_collected", [False, True])
def test_runtime_frame_timeout_collects_evidence_once_on_exit(entry, device, monkeypatch, already_collected):
    from module.game import adb, adb_ready

    now = 300.0
    clock = SimpleNamespace(monotonic=lambda: now, sleep=lambda s: None, time=lambda: now)
    monkeypatch.setattr(adb, "time", clock)
    monkeypatch.setattr(adb_ready, "wait_for_game", lambda *args, **kwargs: None)

    controller = AdbGameController(SimpleNamespace(ui_profile="touch_720", adb_tap_ms=None), logger=log)
    monkeypatch.setattr(module.game, "get_game_controller", lambda backend: controller)

    bridge = Bridge()
    client = module.game.adb_transport.ServiceClient.return_value
    client.hello = {"features": ["keep_awake", "startup_snapshot", "display_focus_recovery"]}
    client.closed = False
    client.close.side_effect = lambda: setattr(client, "closed", True)
    evidence_calls = []

    def respond(command, **params):
        if command == "create_display":
            return {"display_id": 32}, None
        if command == "events":
            return {"events": [], "event_seq": 0}, None
        if command == "startup_evidence":
            evidence_calls.append(params)
            return {
                "game_layers": {"Layer(com.miHoYo.hkrpg)": ["frame=2585"]},
                "target_window_focus": "game",
                "process_state": {"pid": 21696, "status": "ok", "state": "D", "wchan": "do_freezer_trap", "cgroup_frozen": 1},
            }, None
        return {"original_mode": "allowed"}, None

    client.request.side_effect = respond

    def failing_task(**kwargs):
        if already_collected:
            controller.log_startup_evidence(now + 10)
        raise module.game.adb_transport.AdbError("frame_timeout", "ADB 截图超时，未取得可用的游戏画面")

    monkeypatch.setattr(rewards, "run_daily_training", failing_task)
    result = entry.run(str(ROOT), "token", 36, "16", "TB323FU", False, "DAILY", payload(), False, True, "zh_CN", bridge)

    assert result == "frame_timeout"
    assert len(evidence_calls) == 1
    if not already_collected:
        assert evidence_calls[0].get("timeout_ms") == 5000
    assert any(
        call[:2] == ("log", "DEBUG") and "process_state" in call[2] and "do_freezer_trap" in call[2]
        for call in bridge.calls
    )


def test_privacy_scrubs_email_and_skips_saving_sensitive_login_frames(entry, tmp_path):
    from utils.privacy import is_sensitive_login_screen, scrub_text

    assert scrub_text("account user.name@example.com phone 13800138000 UID:100937547") == (
        "account ***@*** phone *********** UID:***"
    )
    login_lines = [
        [[[300, 200], [600, 200], [600, 240], [300, 240]], ("账号密码登录", 0.99)],
        [[[300, 260], [600, 260], [600, 290], [300, 290]], ("请输入短信验证码", 0.98)],
    ]
    assert is_sensitive_login_screen(login_lines) is True
    assert is_sensitive_login_screen([[[[10, 10], [80, 10], [80, 30], [10, 30]], ("自动登录中", 0.99)]]) is False

    handler = entry._TaskLog(Bridge())
    handler.remember_screen(full_screen("white"))
    handler.emit(record(logging.ERROR, "检测到游戏弹出登录或安全验证页面，需要手动处理"))
    ocr = Mock()
    ocr.recognize_multi_lines.return_value = login_lines

    saved = handler.save_frames(tmp_path / "sensitive", ocr)
    assert saved == []
    assert handler.skipped_sensitive_frames == 1
    assert not (tmp_path / "sensitive").exists()

    # OCR 不可用但错误信息明确指向手动登录时同样 fail-closed 跳过落盘。
    handler2 = entry._TaskLog(Bridge())
    handler2.remember_screen(full_screen("white"))
    handler2.emit(record(logging.ERROR, "游戏需要手动登录，请在设备上完成后重试"))
    saved2 = handler2.save_frames(tmp_path / "fail_closed", ocr=None)
    assert saved2 == []
    assert handler2.skipped_sensitive_frames == 1
    assert not (tmp_path / "fail_closed").exists()


@pytest.mark.parametrize("wrapped", [False, True])
def test_init_android_ocr_reports_apk_corrupted_on_bad_zip_without_ort_fallback(entry, monkeypatch, wrapped):
    import zipfile

    def broken_ncnn(_root):
        cause = zipfile.BadZipFile("Bad magic number for file header")
        if wrapped:
            raise ImportError("failed importing omegaconf") from cause
        raise cause

    monkeypatch.setattr(entry, "_ncnn_ocr_parameters", broken_ncnn)
    ocr = Mock()
    bridge = Bridge()
    messages = []
    logger = SimpleNamespace(
        info=lambda msg: messages.append(("INFO", msg)),
        warning=lambda msg: messages.append(("WARNING", msg)),
        error=lambda msg: messages.append(("ERROR", msg)),
        debug=lambda msg: messages.append(("DEBUG", msg)),
    )

    with pytest.raises(entry._ApkCorruptedError) as caught:
        entry._init_android_ocr(ocr, bridge, logger, workdir=str(ROOT))

    assert caught.value.code == "apk_corrupted"
    ocr.instance_ocr.assert_not_called()
    assert not any("未启用 NCNN OCR" in msg for _, msg in messages)
    assert any(level == "ERROR" and "安装包内置运行库损坏" in msg for level, msg in messages)


def test_init_android_ocr_reports_apk_corrupted_on_chained_bad_zip_from_instance_ocr(entry, monkeypatch):
    import zipfile

    monkeypatch.setattr(entry, "_ncnn_ocr_parameters", Mock(return_value=None))

    def broken_instance(**_kwargs):
        cause = zipfile.BadZipFile("Bad CRC-32 for file 'omegaconf/vendor/antlr4/BufferedTokenStream.pyc'")
        raise RuntimeError(f"初始化OCR失败: {cause}") from cause

    ocr = Mock()
    ocr.instance_ocr.side_effect = broken_instance
    bridge = Bridge()
    messages = []
    logger = SimpleNamespace(
        info=lambda msg: messages.append(("INFO", msg)),
        warning=lambda msg: messages.append(("WARNING", msg)),
        error=lambda msg: messages.append(("ERROR", msg)),
        debug=lambda msg: messages.append(("DEBUG", msg)),
    )

    with pytest.raises(entry._ApkCorruptedError) as caught:
        entry._init_android_ocr(ocr, bridge, logger, workdir=str(ROOT))

    assert caught.value.code == "apk_corrupted"
    assert any(level == "ERROR" and "Bad CRC-32" in msg for level, msg in messages)


@pytest.mark.parametrize("run_mode", ["ADB", "WEBVIEW_CLOUD"])
def test_bad_zip_during_ocr_init_returns_apk_corrupted(entry, device, monkeypatch, run_mode):
    import zipfile

    monkeypatch.setattr(
        entry,
        "_ncnn_ocr_parameters",
        Mock(side_effect=zipfile.BadZipFile("Bad magic number for file header")),
    )
    bridge = Bridge()
    result = entry.run(
        str(ROOT), "token", 35, "15", "Redmi", False, "DAILY", payload(),
        False, True, "zh_CN", bridge, run_mode=run_mode,
    )

    assert result == "apk_corrupted"
    module.ocr.ocr.instance_ocr.assert_not_called()
    module.game.get_game_controller.return_value.start_game_process.assert_not_called()
    assert any(call[:2] == ("log", "ERROR") and "安装包内置运行库损坏" in call[2] for call in bridge.calls)


def test_uncaught_bad_zip_during_task_returns_apk_corrupted(entry, device, monkeypatch):
    import zipfile

    monkeypatch.setattr(
        rewards,
        "run_daily_training",
        Mock(side_effect=zipfile.BadZipFile("Bad CRC-32 for file 'omegaconf/omegaconf.pyc'")),
    )
    bridge = Bridge()

    assert start(entry, "DAILY", bridge) == "apk_corrupted"
    assert any(call[:2] == ("log", "ERROR") and "安装包内置运行库损坏" in call[2] for call in bridge.calls)





# ==================== 消息推送（QQ 官方机器人） ====================

QQBOT_DRAFT = {
    "notify_qqbot_appid": "102000001",
    "notify_qqbot_client_secret": "secret-value",
    "notify_qqbot_openid": "user-openid",
    "notify_qqbot_group_openid": "",
}


def test_qqbot_test_message_uses_the_desktop_channel_test(entry, monkeypatch):
    from module.notification.results import Delivery

    seen = {}

    def fake_send_test(config, channel_id, draft):
        seen.update(channel=channel_id, draft=draft)
        return Delivery("2026-12-21T00:00:00+00:00", True, "")

    monkeypatch.setattr("module.notification.channels.send_test", fake_send_test)
    result = json.loads(entry.test_qqbot_notification(".", json.dumps(QQBOT_DRAFT, ensure_ascii=False)))

    assert result["ok"] is True and result["code"] == ""
    assert seen["channel"] == "qqbot"
    assert seen["draft"] == {**QQBOT_DRAFT, "notify_qqbot_appid": "102000001"}
    assert seen["draft"]["notify_qqbot_client_secret"] == "secret-value"


def test_qqbot_test_message_reports_delivery_failure_code(entry, monkeypatch):
    from module.notification.results import Delivery

    monkeypatch.setattr(
        "module.notification.channels.send_test",
        lambda config, channel_id, draft: Delivery("2026-12-21T00:00:00+00:00", False, "auth"),
    )
    result = json.loads(entry.test_qqbot_notification(".", json.dumps(QQBOT_DRAFT, ensure_ascii=False)))

    assert result == {"ok": False, "code": "auth", "detail": ""}


def test_qqbot_test_message_rejects_incomplete_or_bad_draft(entry):
    missing_receiver = {**QQBOT_DRAFT, "notify_qqbot_openid": "", "notify_qqbot_group_openid": ""}
    assert json.loads(entry.test_qqbot_notification(".", json.dumps(missing_receiver)))["code"] == "config"
    missing_secret = {**QQBOT_DRAFT, "notify_qqbot_client_secret": ""}
    assert json.loads(entry.test_qqbot_notification(".", json.dumps(missing_secret)))["code"] == "config"
    assert json.loads(entry.test_qqbot_notification(".", "[]"))["code"] == "config"
    assert json.loads(entry.test_qqbot_notification(".", "not json"))["code"] == "config"


def test_bind_qqbot_openid_validates_mode_and_credentials(entry):
    draft = {**QQBOT_DRAFT, "mode": "unknown"}
    assert json.loads(entry.bind_qqbot_openid(".", json.dumps(draft)))["code"] == "config"
    draft = {**QQBOT_DRAFT, "notify_qqbot_appid": "", "mode": "user"}
    assert json.loads(entry.bind_qqbot_openid(".", json.dumps(draft)))["code"] == "config"


def test_bind_qqbot_openid_returns_the_matching_setting_key(entry, monkeypatch):
    from module.notification.qqbot import QqBotOpenIdBinder

    seen = {}

    def fake_capture(self, mode, verify_code=None, timeout=60, on_ready=None):
        seen.update(mode=mode, verify_code=verify_code, timeout=timeout, appid=self._notifier.appid)
        return "group-open-id"

    monkeypatch.setattr(QqBotOpenIdBinder, "capture", fake_capture)
    draft = {**QQBOT_DRAFT, "mode": "group", "verify_code": "123456", "timeout": 30}
    result = json.loads(entry.bind_qqbot_openid(".", json.dumps(draft)))

    assert result == {
        "ok": True, "code": "", "detail": "",
        "target": "notify_qqbot_group_openid", "value": "group-open-id",
    }
    assert seen == {"mode": "group", "verify_code": "123456", "timeout": 30.0, "appid": "102000001"}

    monkeypatch.setattr(
        QqBotOpenIdBinder, "capture",
        lambda self, mode, verify_code=None, timeout=60, on_ready=None: "user-open-id",
    )
    user = json.loads(entry.bind_qqbot_openid(".", json.dumps({**QQBOT_DRAFT, "mode": "user"})))
    assert user["target"] == "notify_qqbot_openid"
    assert user["value"] == "user-open-id"


def test_bind_qqbot_openid_reports_timeout_and_capture_errors(entry, monkeypatch):
    from module.notification.qqbot import QqBotOpenIdBinder

    def timeout(self, mode, verify_code=None, timeout=60, on_ready=None):
        raise TimeoutError("绑定超时，请在 60 秒内用 QQ 私聊机器人并发送验证码")

    monkeypatch.setattr(QqBotOpenIdBinder, "capture", timeout)
    result = json.loads(entry.bind_qqbot_openid(".", json.dumps({**QQBOT_DRAFT, "mode": "user"})))
    assert result["ok"] is False and result["code"] == "timeout"
    assert "60 秒" in result["detail"]

    def missing_dependency(self, mode, verify_code=None, timeout=60, on_ready=None):
        raise RuntimeError("缺少 websocket-client 依赖，无法自动绑定，请先安装后重试")

    monkeypatch.setattr(QqBotOpenIdBinder, "capture", missing_dependency)
    result = json.loads(entry.bind_qqbot_openid(".", json.dumps({**QQBOT_DRAFT, "mode": "group"})))
    assert result["ok"] is False and result["code"] == "failed"
    assert "websocket-client" in result["detail"]


def test_bind_qqbot_openid_forwards_ready_callback(entry, monkeypatch):
    """Android 绑定把 Java Runnable 透传给 capture，网关 READY 时触发一次。"""
    from module.notification.qqbot import QqBotOpenIdBinder

    ready = Mock()

    def fake_capture(self, mode, verify_code=None, timeout=60, on_ready=None):
        # capture 内部负责去重；这里按 Java Runnable 的 .run() 约定触发一次即可。
        runner = getattr(on_ready, "run", None)
        if callable(runner):
            runner()
        return "user-open-id"

    monkeypatch.setattr(QqBotOpenIdBinder, "capture", fake_capture)
    result = json.loads(entry.bind_qqbot_openid(".", json.dumps({**QQBOT_DRAFT, "mode": "user"}), ready))
    assert result["ok"] is True and result["value"] == "user-open-id"
    ready.run.assert_called_once()


def test_capture_notifies_ready_once_on_gateway_ready(monkeypatch):
    """READY 事件到达时回调 on_ready，后续 READY 或心跳不重复回调。"""
    import json as _json
    import threading as _threading
    from module.notification import qqbot as qqbot_module
    from module.notification.qqbot import QqBotOpenIdBinder

    ready = Mock()

    class FakeWSApp:
        def __init__(self, url, on_open=None, on_message=None, on_error=None):
            self.on_open = on_open
            self.on_message = on_message
            self.closed = _threading.Event()

        def send(self, raw):
            pass

        def close(self):
            self.closed.set()

        def run_forever(self):
            self.on_open(self)
            self.on_message(self, _json.dumps({"op": 10, "d": {"heartbeat_interval": 60000}}))
            self.on_message(self, _json.dumps({"op": 0, "s": 1, "t": "READY", "d": {}}))
            self.on_message(self, _json.dumps({"op": 0, "s": 2, "t": "READY", "d": {}}))
            self.on_message(self, _json.dumps({"op": 11, "d": {}}))
            self.on_message(self, _json.dumps({"op": 0, "s": 3, "t": "C2C_MESSAGE_CREATE",
                                               "d": {"author": {"user_openid": "u9"}, "content": "1234"}}))
            self.closed.wait(5)

    def _resp(payload):
        resp = MagicMock()
        resp.json.return_value = payload
        resp.text = str(payload)
        return resp

    fake_websocket = MagicMock()
    fake_websocket.WebSocketApp = FakeWSApp
    monkeypatch.setattr(qqbot_module, "websocket", fake_websocket)

    with patch("module.notification.qqbot.requests.post",
               return_value=_resp({"access_token": "tok", "expires_in": "7200"})), \
            patch("module.notification.qqbot.requests.get",
                  return_value=_resp({"url": "wss://gateway.example/ws"})):
        value = QqBotOpenIdBinder({"appid": "app11", "client_secret": "sec"}, MagicMock()).capture(
            "user", "1234", timeout=5, on_ready=ready
        )

    assert value == "u9"
    ready.run.assert_called_once()


def test_qqbot_result_detail_is_truncated(entry):
    reply = json.loads(entry._qqbot_reply(False, "failed", "x" * 500))
    assert len(reply["detail"]) == entry._NOTIFIER_DETAIL_LIMIT + 1
    assert reply["detail"].endswith("…")


def test_notifier_init_failure_does_not_break_the_task(entry, monkeypatch):
    import module.notification.manager as manager

    calls = []
    monkeypatch.setattr(manager, "init_notifiers", lambda: calls.append("init"))
    logger = Mock()
    entry._init_notifiers(logger)
    assert calls == ["init"]
    assert not logger.warning.called

    def boom():
        raise RuntimeError("broken channel")

    monkeypatch.setattr(manager, "init_notifiers", boom)
    entry._init_notifiers(logger)
    logger.warning.assert_called_once()
    assert "broken channel" in logger.warning.call_args.args[0]


def test_android_task_uses_user_notification_setting_without_a_fixed_override(entry):
    assert "notification_enable" not in entry.FIXED_SETTINGS
    assert "notification_enable" not in entry.WEBCLOUD_FIXED_SETTINGS


# ==================== 任务失败时的消息推送补发 ====================

def test_notify_task_result_flushes_even_without_a_failure_message(entry, monkeypatch):
    """成功或取消时只冲刷已收集的通知，不发多余的消息。"""
    import module.notification as notification_pkg
    from module.notification.notification import NotificationLevel

    sent = []
    flushed = []
    monkeypatch.setattr(notification_pkg.notif, "flush_batch", lambda: flushed.append("flush"))
    monkeypatch.setattr(
        notification_pkg.notif, "notify",
        lambda **kwargs: sent.append(kwargs),
    )
    logger = Mock()

    entry._notify_task_result(logger, None, [], None)

    assert flushed == ["flush"]
    assert sent == []
    assert not logger.warning.called


def test_notify_task_result_sends_error_with_masked_screenshot(entry, monkeypatch, tmp_path):
    """失败时发一条 ERROR 通知，并附上已遮挡 UID 的出错截图。"""
    import module.notification as notification_pkg
    from module.notification.notification import NotificationLevel

    frames_dir = tmp_path / "frames"
    frames_dir.mkdir()
    image = Image.new("RGB", (16, 16), "white")
    image.save(frames_dir / "error-1.png")

    sent = []
    monkeypatch.setattr(notification_pkg.notif, "flush_batch", lambda: None)
    monkeypatch.setattr(
        notification_pkg.notif, "notify",
        lambda **kwargs: sent.append(kwargs),
    )
    logger = Mock()

    saved = [{"file": "error-1.png", "message": "清体力失败"}]
    entry._notify_task_result(logger, "发生错误 清体力失败", saved, str(frames_dir))

    assert len(sent) == 1
    assert sent[0]["content"] == "发生错误 清体力失败"
    assert sent[0]["level"] == NotificationLevel.ERROR
    assert sent[0]["image"] == str(frames_dir / "error-1.png")
    assert not logger.warning.called


def test_notify_task_result_swallows_delivery_errors(entry, monkeypatch, tmp_path):
    """通知渠道异常只记警告，不影响已经确定的任务结果。"""
    import module.notification as notification_pkg

    def boom(**kwargs):
        raise RuntimeError("channel down")

    monkeypatch.setattr(notification_pkg.notif, "flush_batch", boom)
    logger = Mock()
    entry._notify_task_result(logger, "发生错误 测试", [], str(tmp_path))
    logger.warning.assert_called_once()
    assert "channel down" in logger.warning.call_args.args[0]


def test_failed_run_sends_error_notification_to_qqbot(entry, device, monkeypatch, tmp_path):
    """回归：清体力失败后要通过 notif 发出 ERROR 通知（桌面端由 main.py 负责，安卓端曾漏掉）。"""
    import module.automation
    import module.notification as notification_pkg
    from module.notification.notification import NotificationLevel

    automation = module.automation.auto
    controller = module.game.get_game_controller.return_value
    capture = Mock(side_effect=[(full_screen("red"), (0, 0, 1280, 720), 1),
                                (full_screen(), (0, 0, 1280, 720), 1)])
    monkeypatch.setattr(controller, "capture_frame", capture)
    monkeypatch.setattr(module.game.adb_ready, "wait_for_game", lambda *args, **kwargs: controller.capture_frame())
    monkeypatch.setattr(automation, "_is_debug_enabled", lambda: False)
    # 提供可核验的 OCR 行，让脱敏后的出错截图通过出站保护；空结果会改发纯文字。
    module.ocr.ocr.recognize_multi_lines.return_value = [
        [[[0, 0], [16, 0], [16, 16], [0, 16]], ("开拓等级 70", 0.99)],
    ]

    def daily(on_summary):
        automation.take_screenshot()
        log.error("每日实训页：领取失败")
        return False

    monkeypatch.setattr(rewards, "run_daily_training", daily)

    sent = []
    flushed = []
    monkeypatch.setattr(notification_pkg.notif, "flush_batch", lambda: flushed.append("flush"))
    monkeypatch.setattr(
        notification_pkg.notif, "notify",
        lambda **kwargs: sent.append(kwargs),
    )
    monkeypatch.setattr(notification_pkg.notif, "_has_image_notifier", lambda: True)
    bridge = Bridge()

    result = entry.run(str(ROOT), "token", 29, "10", "Redmi", False, "DAILY", payload(), False, True, "zh_CN",
                       bridge, str(tmp_path / "frames"))

    assert result == "task_failed"
    assert flushed  # 冲刷已收集的通知
    assert len(sent) == 1
    assert sent[0]["level"] == NotificationLevel.ERROR
    assert "每日实训页：领取失败" in sent[0]["content"]
    assert sent[0]["image"] and Path(sent[0]["image"]).is_file()


def test_cancelled_run_does_not_send_notification(entry, device, monkeypatch, tmp_path):
    """用户主动取消时不发结果通知，但仍会冲刷已收集的通知。"""
    import module.notification as notification_pkg

    sent = []
    monkeypatch.setattr(notification_pkg.notif, "flush_batch", lambda: None)
    monkeypatch.setattr(notification_pkg.notif, "notify", lambda **kwargs: sent.append(kwargs))

    bridge = Bridge(cancelled=True)
    result = entry.run(str(ROOT), "token", 29, "10", "Redmi", False, "DAILY", payload(), False, True, "zh_CN",
                       bridge, str(tmp_path / "frames"))
    assert result == "stopped"
    assert sent == []


# ==================== AI 前置审查 P2 修复回归 ====================

def test_first_failure_is_kept_across_steps(entry):
    """组合任务后续步骤清空 last_error 时，first_failure 仍留住首次失败原因。"""
    handler = entry._TaskLog(Mock())
    handler.begin_step("清体力")
    record = Mock(levelno=logging.ERROR, created=time.time(), section_title=None)
    handler.formatter = Mock()
    handler.formatter.color_pattern.sub.return_value = "清体力失败：未进入首领场地"
    handler.formatter.format.return_value = "清体力失败：未进入首领场地"
    handler.scrub = lambda text: text
    handler.bridge = Mock()
    handler.capture_error_screen = None
    handler.emit(record)
    assert handler.last_error == "清体力失败：未进入首领场地"
    assert handler.first_failure == "清体力失败：未进入首领场地"

    handler.begin_step("每日实训")
    assert handler.last_error is None
    assert handler.first_failure == "清体力失败：未进入首领场地"


def test_notification_guard_blocks_unverified_image(entry, monkeypatch):
    """出站守卫：未列入已核验白名单的路径改发文字；OCR 无法确认的内存图片同样改发文字。"""
    import io
    import module.notification as notification_pkg
    import module.ocr

    sent = []
    monkeypatch.setattr(notification_pkg.notif, "flush_batch", lambda: None)
    monkeypatch.setattr(notification_pkg.notif, "notify", lambda **kwargs: sent.append(kwargs))
    monkeypatch.setattr(notification_pkg.notif, "_has_image_notifier", lambda: True)
    # 让 OCR 不可用，验证「无法确认已脱敏 → 改发文字」分支。
    monkeypatch.setattr(module.ocr.ocr, "recognize_multi_lines", lambda image: None)
    entry._install_notification_guard()

    frames_dir = "/tmp/m7a-guard-frames"
    image = Image.new("RGB", (16, 16), "white")
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    buf.seek(0)

    # 未核验的内存图片与路径都不得发送图片
    notification_pkg.notif.notify(content="未核验", image=buf)
    notification_pkg.notif.notify(content="未核验路径", image=f"{frames_dir}/error-1.png")
    assert sent[0]["image"] is None
    assert sent[1]["image"] is None

    # 列白名单后放行
    entry._NOTIFICATION_STATE["frames_dir"] = frames_dir
    entry._NOTIFICATION_STATE["verified_frames"] = frozenset({"error-1.png"})
    monkeypatch.setattr(Path, "is_file", lambda self: True)
    notification_pkg.notif.notify(content="已核验", image=f"{frames_dir}/error-1.png")
    assert Path(sent[2]["image"]) == Path(frames_dir) / "error-1.png"


def test_notification_guard_masks_image_with_ocr(entry, monkeypatch):
    """出站守卫：内存图片（含 PIL.Image.Image）经 OCR 复查后生成脱敏副本；空结果或敏感界面改发文字。"""
    import io
    import module.notification as notification_pkg
    import module.ocr

    sent = []
    monkeypatch.setattr(notification_pkg.notif, "flush_batch", lambda: None)
    monkeypatch.setattr(notification_pkg.notif, "notify", lambda **kwargs: sent.append(kwargs))
    monkeypatch.setattr(notification_pkg.notif, "_has_image_notifier", lambda: True)
    entry._install_notification_guard()

    lines = [[[[0, 0], [16, 0], [16, 16], [0, 16]], ("开拓等级 70", 0.99)]]
    monkeypatch.setattr(module.ocr.ocr, "recognize_multi_lines", lambda image: lines)

    # 直接传入 PIL.Image.Image 实例（如 WebView 差分宇宙成功结算截图）不再被降级为文字。
    notification_pkg.notif.notify(content="PIL 内存图片", image=Image.new("RGB", (16, 16), "white"))
    assert isinstance(sent[0]["image"], io.BytesIO)
    assert sent[0]["image"].getvalue().startswith(b"\x89PNG")

    buf = io.BytesIO()
    Image.new("RGB", (16, 16), "white").save(buf, format="PNG")
    buf.seek(0)
    notification_pkg.notif.notify(content="普通", image=buf)
    assert isinstance(sent[1]["image"], io.BytesIO)
    assert sent[1]["image"].getvalue().startswith(b"\x89PNG")

    for label, result in (("OCR失败", None), ("空结果", []), ("False", False)):
        buf.seek(0)
        monkeypatch.setattr(module.ocr.ocr, "recognize_multi_lines", lambda image, r=result: r)
        notification_pkg.notif.notify(content=label, image=buf)
        assert sent[-1]["image"] is None


def test_notification_guard_skips_ocr_without_image_channel(entry, monkeypatch):
    """没有图片出站渠道时直接丢弃图片，不执行整屏 OCR 与编码。"""
    import io
    import module.notification as notification_pkg
    import module.ocr

    sent = []
    monkeypatch.setattr(notification_pkg.notif, "flush_batch", lambda: None)
    monkeypatch.setattr(notification_pkg.notif, "notify", lambda **kwargs: sent.append(kwargs))
    monkeypatch.setattr(notification_pkg.notif, "notifiers", {})
    monkeypatch.setattr(notification_pkg.notif, "image_enable", True)
    ocr_calls = []
    monkeypatch.setattr(
        module.ocr.ocr, "recognize_multi_lines",
        lambda image: ocr_calls.append(image) or [],
    )
    entry._install_notification_guard()

    buf = io.BytesIO()
    Image.new("RGB", (16, 16), "white").save(buf, format="PNG")
    buf.seek(0)
    notification_pkg.notif.notify(content="无图片渠道", image=buf)

    assert sent[0]["image"] is None
    assert ocr_calls == []


def test_notify_task_result_deduplicates_error(entry, monkeypatch):
    """同一轮已发过 ERROR 时，收尾不再重复补发。"""
    import module.notification as notification_pkg
    from module.notification.notification import NotificationLevel

    sent = []
    monkeypatch.setattr(notification_pkg.notif, "flush_batch", lambda: None)
    monkeypatch.setattr(notification_pkg.notif, "notify", lambda **kwargs: sent.append(kwargs))
    entry._install_notification_guard()

    notification_pkg.notif.notify(content="差分宇宙未完成", level=NotificationLevel.ERROR)
    entry._notify_task_result(Mock(), "发生错误 差分宇宙未完成", [], None)
    assert len(sent) == 1


def test_notify_task_result_reports_success_summary(entry, monkeypatch):
    """全部通知模式下，正常结束且本轮尚无投递时补发一条 ALL 摘要。"""
    import module.notification as notification_pkg
    from module.notification.notification import NotificationLevel

    sent = []
    monkeypatch.setattr(notification_pkg.notif, "flush_batch", lambda: None)
    monkeypatch.setattr(notification_pkg.notif, "notify", lambda **kwargs: sent.append(kwargs))
    entry._install_notification_guard()

    entry._notify_task_result(Mock(), "每日实训 500/500", [], None, level=NotificationLevel.ALL)
    assert len(sent) == 1
    assert sent[0]["level"] == NotificationLevel.ALL
    assert sent[0]["content"] == "每日实训 500/500"


def test_notify_task_result_success_without_summary_still_sends(entry, monkeypatch):
    """正常结束但没有摘要时也能补发完成通知；本轮已投递过则不重复。"""
    import module.notification as notification_pkg
    from module.notification.notification import NotificationLevel

    sent = []
    monkeypatch.setattr(notification_pkg.notif, "flush_batch", lambda: None)
    monkeypatch.setattr(notification_pkg.notif, "notify", lambda **kwargs: sent.append(kwargs))
    entry._install_notification_guard()

    entry._notify_task_result(Mock(), "任务已完成", [], None, level=NotificationLevel.ALL)
    assert len(sent) == 1
    assert sent[0]["content"] == "任务已完成"

    entry._notify_task_result(Mock(), "任务已完成", [], None, level=NotificationLevel.ALL)
    assert len(sent) == 1


def test_save_frames_empty_ocr_is_not_verified(entry, tmp_path):
    """OCR 返回空列表时不算完成文字复查，也不列入出站白名单。"""
    handler = entry._TaskLog(Bridge())
    handler.remember_screen(full_screen())
    handler.emit(record(logging.ERROR, "清体力失败"))
    ocr = Mock()
    ocr.recognize_multi_lines.return_value = []

    saved = handler.save_frames(tmp_path, ocr)

    assert saved[0]["ocr"] is False


def test_report_step_failed_branch_ignores_success_summary(entry):
    """失败步骤只有 WARNING 时，first_failure 用步骤名兜底，不采用传入的成功摘要。"""
    handler = entry._TaskLog(Mock())
    handler.bridge = Mock()
    handler.begin_step("兑换码")
    handler.emit(record(logging.WARNING, "兑换码已提交，未收到明确回执"))
    step_summary = "兑换成功 1 个"

    # 复刻 run/_run_webcloud 的 report_step 失败分支
    detail = handler.last_error
    if handler.first_failure is None:
        handler.first_failure = detail or "兑换码未完成"

    assert detail is None
    assert handler.first_failure == "兑换码未完成"
    assert step_summary not in handler.first_failure


def test_partial_redemption_failure_notification_distinguishes_success_from_unfinished(entry, device, monkeypatch, tmp_path):
    """兑换码部分成功但返回 False 时，失败通知不把成功数量当失败原因。"""
    import module.notification as notification_pkg
    from module.notification.notification import NotificationLevel
    from tasks.daily import redemption

    def redeem(on_summary):
        log.warning("仍有1个兑换码未确认结果，留待下次重试")
        on_summary("兑换成功 1 个")
        return False

    monkeypatch.setattr(redemption.Redemption, "start", staticmethod(redeem))
    sent = []
    monkeypatch.setattr(notification_pkg.notif, "flush_batch", lambda: None)
    monkeypatch.setattr(notification_pkg.notif, "notify", lambda **kwargs: sent.append(kwargs))
    bridge = Bridge()

    result = entry.run(str(ROOT), "token", 29, "10", "Redmi", False, "REDEEM", payload(), False, True, "zh_CN",
                       bridge, str(tmp_path / "frames"))

    assert result == "task_failed"
    assert sent
    assert sent[0]["level"] == NotificationLevel.ERROR
    assert "兑换码未完成" in sent[0]["content"]
    assert "兑换成功 1 个" not in sent[0]["content"]


def test_reset_notifiers_clears_previous_recipients(entry, monkeypatch):
    """每轮开始清空上一轮渠道，配置写入失败时不再沿用旧收件人。"""
    import module.notification as notification_pkg

    notification_pkg.notif.notifiers = {"qqbot": Mock()}
    entry._reset_notifiers()
    assert notification_pkg.notif.notifiers == {}


def test_is_user_stopped_distinguishes_forced_failure(entry):
    """只有用户主动取消才静默；WebView 故障强制结束仍算真实故障。"""
    bridge = Mock()
    bridge.isCancelled.return_value = True
    bridge.isUserStopped.return_value = False
    assert not entry._is_user_stopped(bridge)
    bridge.isUserStopped.return_value = True
    assert entry._is_user_stopped(bridge)
    del bridge.isUserStopped
    assert entry._is_user_stopped(bridge)


@pytest.mark.parametrize("code", ["webview_render_gone", "cloud_mobile_data_disabled"])
def test_notify_host_failure_sends_once(entry, monkeypatch, code):
    """宿主强制中止（含移动数据中止）按故障码补发一次，重复调用去重跳过。"""
    import module.notification as notification_pkg
    from module.notification.notification import NotificationLevel

    sent = []
    monkeypatch.setattr(notification_pkg.notif, "flush_batch", lambda: None)
    monkeypatch.setattr(notification_pkg.notif, "notify", lambda **kwargs: sent.append(kwargs))
    entry._install_notification_guard()

    entry.notify_host_failure(str(ROOT), code)
    assert len(sent) == 1
    assert sent[0]["level"] == NotificationLevel.ERROR
    assert code in sent[0]["content"]

    entry.notify_host_failure(str(ROOT), code)
    assert len(sent) == 1


def test_python_detected_webview_disconnected_notifies_once(entry, monkeypatch):
    """Python 自身检测到重复登录断线时只发一次具体 ERROR，宿主不重复补发。"""
    import module.notification as notification_pkg
    from module.notification.notification import NotificationLevel

    sent = []
    monkeypatch.setattr(notification_pkg.notif, "flush_batch", lambda: None)
    monkeypatch.setattr(notification_pkg.notif, "notify", lambda **kwargs: sent.append(kwargs))
    entry._begin_notification_round()

    # Python 侧异常收尾发出具体错误，已记入本轮 delivered；
    # 宿主侧按来源判定不补发（Kotlin isHostRaisedFailure 为 false），总计只发一条。
    entry._notify_task_result(
        Mock(), entry._error_notification_message("webview_disconnected"), [], None,
    )
    assert len(sent) == 1
    assert sent[0]["level"] == NotificationLevel.ERROR
    assert "webview_disconnected" in sent[0]["content"]


def test_host_mobile_data_abort_notifies_once(entry, monkeypatch):
    """移动数据中止由宿主设立 forcedErrorCode，Python 静默时宿主补发一次。"""
    import module.notification as notification_pkg
    from module.notification.notification import NotificationLevel

    sent = []
    monkeypatch.setattr(notification_pkg.notif, "flush_batch", lambda: None)
    monkeypatch.setattr(notification_pkg.notif, "notify", lambda **kwargs: sent.append(kwargs))
    entry._begin_notification_round()

    # Python 按取消收尾，result_message 为空，不发送任何正文。
    entry._notify_task_result(Mock(), None, [], None)
    assert sent == []
    # 宿主依据 forcedErrorCode（Kotlin isHostRaisedFailure 为 true）补发一次。
    code = "cloud_mobile_data_disabled"
    entry.notify_host_failure(str(ROOT), code)
    assert len(sent) == 1
    assert sent[0]["level"] == NotificationLevel.ERROR
    assert code in sent[0]["content"]
