from dataclasses import replace
from datetime import datetime, timedelta
import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from ruamel.yaml import YAML

from module.navigation import parse_link
from module.task_catalog import step_page
from module.overview import cards, history, readings
from module.overview.samples import sample_snapshot, _Config
from module.overview.snapshot import build_snapshot, make_greeting, time_greeting
from module.overview.types import LiveRun, PowerReading
from module.settings_registry import Scope, find_setting
from utils import runs


@pytest.mark.parametrize("state,pose", [("ready", "full"), ("running", "typing"), ("completed", "wave"),
                                        ("failed", "lost"), ("setup", "ok"), ("stopped", "full")])
def test_every_sample_is_complete(state, pose):
    sample = sample_snapshot(state)
    assert sample.unavailable == ()
    assert sample.greeting.state == state and sample.greeting.mascot == "chibi_" + pose
    assert len(sample.shortcuts) == 4
    for row in sample.plan:
        assert len(row.summary) <= 16 and parse_link(row.link) == ("task", step_page(row.id), "")
    for check in sample.checks:
        assert find_setting(parse_link(check.link)[1])
    if state == "running":
        assert sample.greeting.phase == "execute" and len(sample.schedule.names[0]) > 16
    if state == "setup":
        assert sample.schedule is None and sample.power.value is None


@pytest.mark.parametrize("status,before,after", [("failed", "failed", "ready"), ("stopped", "stopped", "ready"),
                                                ("success", "ready", "ready")])
def test_refresh_priority_and_later_success(status, before, after):
    sample = sample_snapshot("ready")
    now = datetime(2026, 11, 24, 3, 59, 59)
    last = replace(sample.last_run, ended_at=now, status=status)
    hist = history.History(last)
    def state(at, live=None, setup=None, records=hist):
        return make_greeting(at, live, setup, records, sample.plan, sample.daily).state
    assert state(now) == before and state(now + timedelta(seconds=1)) == after
    setup = sample_snapshot("setup").checks[0]
    assert state(now, setup=setup) == "setup"
    assert state(now, LiveRun("power", "清体力"), setup) == "running"
    assert state(now, records=history.History(replace(last, status="success"))) == "ready"


@pytest.mark.parametrize("used,offered", [(False, True), (True, False)])
def test_theme_button_is_offered_until_used(used, offered):
    from module.accounts import layers
    from module.overview.snapshot import THEME_BUTTON_USED
    cfg = _Config(**YAML(typ="safe").load(Path("assets/config/config.example.yaml")))
    assert getattr(cfg, THEME_BUTTON_USED) is False
    assert layers.SCOPES[THEME_BUTTON_USED] == Scope.GLOBAL  # 多账号时也只记一次
    setattr(cfg, THEME_BUTTON_USED, used)
    snapshot = build_snapshot(cfg, history_reader=lambda now: None, shortcuts_reader=lambda config: (),
                              connection=("local", False, None), is_file=lambda path: False)
    assert snapshot.theme_button is offered


@pytest.mark.parametrize("hour,prefix", [(4, "晚上"), (5, "早上"), (10, "早上"), (11, "中午"), (13, "中午"),
                                         (14, "下午"), (17, "下午"), (18, "晚上"), (23, "晚上")])
def test_greeting_hours(hour, prefix):
    assert time_greeting(hour).startswith(prefix)


def test_readings_are_observed_values_and_survive_save_failure(monkeypatch):
    now = datetime(2026, 11, 23, 8)
    cfg = _Config(**YAML(typ="safe").load(Path("assets/config/config.example.yaml")))
    cfg.set_value = lambda k, v: setattr(cfg, k, v)
    monkeypatch.setattr(readings.time, "time", lambda: now.timestamp())
    readings.save_reading(cfg, "overview_power", 186)
    assert readings.power_reading(cfg).value == 186
    assert readings.power_reading(cfg).full_at == now + timedelta(minutes=684)
    for full in (300, 302):
        readings.save_reading(cfg, "overview_power", full)
        assert readings.power_reading(cfg).full_at == now
    readings.save_reading(cfg, "overview_daily_activity", 340)
    assert readings.daily_training(cfg, now).activity == 340
    assert readings.daily_training(cfg, now + timedelta(days=1)).activity is None
    assert all(find_setting(k).key_scope(k) == Scope.STATE for k in ("overview_power", "overview_daily_activity"))
    cfg.set_value = Mock(side_effect=OSError("磁盘已满"))
    from tasks.power import power
    monkeypatch.setattr(power, "cfg", cfg)
    monkeypatch.setattr(power, "screen", Mock())
    monkeypatch.setattr(power, "read_number", Mock(return_value=92))
    assert power.Power.get() == 92


@pytest.mark.parametrize("value", [0, 186, 300, 302])
def test_power_reading_survives_round_trip_yaml_reload(value):
    now = datetime(2026, 11, 27, 15, 45)
    cfg = _Config(**YAML(typ="safe").load(Path("assets/config/config.example.yaml")))
    cfg.overview_power = YAML().load(f"value: {value}\ntimestamp: {now.timestamp()}\n")
    reading = readings.power_reading(cfg)
    assert reading.value == value
    assert type(reading.value) is int
    assert reading.read_at == now
    assert reading.full_at == now + timedelta(seconds=readings.seconds_until_full(value))


def test_daily_activity_survives_round_trip_yaml_reload():
    now = datetime(2026, 11, 27, 15, 45)
    cfg = _Config(**YAML(typ="safe").load(Path("assets/config/config.example.yaml")))
    cfg.overview_daily_activity = YAML().load(f"value: 0\ntimestamp: {now.timestamp()}\n")
    assert readings.daily_training(cfg, now).activity == 0


@pytest.mark.parametrize("value", [True, False, -1, 1.5, "0"])
def test_invalid_power_values_are_not_treated_as_integers(value):
    cfg = _Config(overview_power={"value": value, "timestamp": datetime(2026, 11, 27).timestamp()})
    with pytest.raises(ValueError, match="开拓力读数无效"):
        readings.power_reading(cfg)


@pytest.mark.parametrize("value,minutes,expected,left", [
    (186, 0, 186, 360), (186, 5.5, 186, 30), (186, 6, 187, 360), (186, 17, 188, 60), (186, -10, 186, 360),
    (299, 5, 299, 60), (299, 6, 300, None), (0, 3 * 24 * 60, 300, None), (300, 1, 300, None), (302, 60, 302, None),
])
def test_power_recovers_every_six_minutes_up_to_the_cap(value, minutes, expected, left):
    read_at = datetime(2026, 11, 23, 8)
    reading = PowerReading(value, read_at, read_at + timedelta(seconds=readings.seconds_until_full(value)))
    now = read_at + timedelta(minutes=minutes)
    assert (readings.power_now(reading, now), readings.next_power_in(reading, now)) == (expected, left)


def test_power_summary_follows_the_order_of_use():
    cfg = _Config(**YAML(typ="safe").load(Path("assets/config/config.example.yaml")))
    cfg.instance_type, cfg.instance_names = "侵蚀隧洞", {"侵蚀隧洞": "睿治之径"}
    assert cards.summary("power", cfg) == "睿治之径"
    cfg.build_target_enable = True
    assert (cards.summary("power", cfg), cards.summary("power", cfg, touch=True)) == ("培养目标", "睿治之径")
    cfg.control_backend, cfg.ui_profile = "adb", "touch_720"
    assert cards.summary("power", cfg, touch=True) == "培养目标"
    cfg.power_plan = [["侵蚀隧洞", "睿治之径", 1]]
    assert cards.summary("power", cfg) == "体力计划 · 1 项"


def test_echo_summary_names_the_instance_it_will_fight():
    cfg = _Config(**YAML(typ="safe").load(Path("assets/config/config.example.yaml")))
    cfg.echo_of_war_start_day_of_week, cfg.instance_names = 4, {"历战余响": "寒潮的落幕"}
    assert cards.summary("echo", cfg) == "寒潮的落幕 · 周4起执行"
    cfg.instance_names = {"历战余响": "无"}
    assert cards.summary("echo", cfg) == "未选择 · 周4起执行"
    cfg.build_target_enable = True
    assert cards.summary("echo", cfg) == "培养目标 · 周4起执行"
    cfg.control_backend, cfg.ui_profile = "cloud", "touch_720"
    assert cards.summary("echo", cfg, touch=True) == "未选择 · 周4起执行"
    assert cards.summary("relic_cleanup", cfg) == "周1起执行"


def test_currency_wars_summary_shows_mode_and_rank_difficulty():
    cfg = _Config(**YAML(typ="safe").load(Path("assets/config/config.example.yaml")))
    assert cards.summary("weekly_currencywars", cfg) == "超频博弈 · 最低职级"
    cfg.currencywars_type, cfg.currencywars_rank_difficulty = "normal", "promotion_cap"
    assert cards.summary("weekly_currencywars", cfg) == "标准博弈 · 晋升点封顶档"
    cfg.currencywars_rank_difficulty = "unknown"
    assert cards.summary("weekly_currencywars", cfg) == "标准博弈"


@pytest.mark.parametrize("material,memory,expected", [
    (False, False, "检查实训活跃度"),
    (True, False, "合成材料"),
    (False, True, "回忆一"),
    (True, True, "合成材料 · 回忆一"),
])
def test_daily_summary_ignores_removed_trial_option(material, memory, expected):
    cfg = _Config(**YAML(typ="safe").load(Path("assets/config/config.example.yaml")))
    cfg.daily_himeko_try_enable = True
    cfg.daily_material_enable, cfg.daily_memory_one_enable = material, memory

    row = next(row for row in cards.preview(cfg, datetime(2026, 11, 27, 12)) if row.id == "daily")
    assert row.summary == expected


def test_corrupt_missing_and_old_history(tmp_path, monkeypatch):
    monkeypatch.setattr(runs, "runs_dir", lambda: str(tmp_path))
    now = datetime(2026, 11, 23, 13)
    assert history.read_history(now) == history.History()
    def put(run_id, obj):
        (tmp_path / (run_id + ".json")).write_text(json.dumps(obj), encoding="utf-8")
    old = "20261123-100000-abcd"
    run = dict(task="power", status="success", started_at="2026-11-23T10:00:00",
               ended_at="2026-11-23T10:02:00", invoker="gui")
    put(old, run)
    put("20261123-110000-abcd", {"started_at": "bad"})
    (tmp_path / "20261123-110010-abcd.json").write_text("{", encoding="utf-8")
    last = history.read_history(now).last
    assert (last.id, last.steps, last.seconds, last.trigger) == (old, (), 120, "gui")
    put(old, {**run, "trigger": "scheduled", "steps": [False, {"id":"power", "status":"failed", "seconds":4}]})
    assert history.read_history(now).last.trigger == "scheduled"
    assert history.read_history(now).last.steps[0].status == "failed"


def test_each_check_and_isolated_failure():
    cfg = _Config(**YAML(typ="safe").load(Path("assets/config/config.example.yaml")))
    now = datetime(2026, 11, 23, 13)
    def get(backend="local", error=None):
        return build_snapshot(cfg, now=now, is_file=lambda _: False, connection=(backend, False, error),
                              history_reader=lambda _: history.History())
    assert {i.id for i in get().checks} == {"game_path", "schedule", "push"}
    assert get().checks[0].level == "warning"
    connection = get(error="invalid").checks[0]
    assert (connection.id, connection.level) == ("connection", "warning")
    cfg.notify_telegram_enable = True
    cfg.scheduled_tasks = [{"time": "14:30", "name": "A"}, {"trigger_mode": "chain", "name": "B", "post_action": "Sleep"}]
    assert get("cloud").checks == ()
    assert get("cloud").schedule.names == ("A", "B") and get("cloud").schedule.post_action == "Sleep"
    cfg.overview_power = {"value": "?"}
    snapshot = get("cloud")
    assert snapshot.unavailable == ("power",) and snapshot.power is None
    assert snapshot.daily and snapshot.weekly and snapshot.greeting


def test_repeatable_steps_use_the_accounts_game_day_and_observed_results(tmp_path, monkeypatch):
    monkeypatch.setattr(runs, "runs_dir", lambda: str(tmp_path))
    cfg = _Config(**YAML(typ="safe").load(Path("assets/config/config.example.yaml")))
    cfg.bound_account, cfg.account_inherited, cfg.refresh_hour = "A", "A", 6
    cfg.activity_enable = cfg.reward_enable = cfg.power_enable = True
    cfg.reward_redemption_code_enable = cfg.asset_manager_enable = cfg.asset_lc3_star_superimpose_enable = True
    now = datetime(2026, 11, 23, 8)

    def save(serial, task, status, start, end, **fields):
        record = dict(task=task, status=status, started_at=f"2026-11-23T{start}:00",
                      ended_at=f"2026-11-23T{end}:00", **fields)
        (tmp_path / f"20261123-050000-{serial:04d}.json").write_text(json.dumps(record), encoding="utf-8")

    save(1, "main", "failed", "05:55", "06:12", steps=[
        {"id": "redemption", "status": "success", "ended_at": "2026-11-23T05:59:59"},
        {"id": "activity", "status": "success", "ended_at": "2026-11-23T06:00:00"},
        {"id": "support", "status": "success"},  # 跨刷新点的旧记录无法归属到今天
        {"id": "reward", "status": "failed"},
    ])
    save(2, "power", "success", "06:20", "06:22")  # 只有整次结果的旧单项记录
    save(3, "routine", "stopped", "06:30", "06:32", steps=[{"id": "reward", "status": "skipped"}])
    save(4, "redemption", "success", "06:40", "06:41", account={"uid": "B"})
    save(5, "main", "success", "07:00", "07:01")  # 缺少明细，不能推断所有项目成功

    hist = history.read_history(now, cfg)
    assert hist.completed_steps == {"activity", "power"}
    snapshot = build_snapshot(cfg, now=now, connection=("local", False, None), is_file=lambda _: True)
    states = {row.id: row.status for row in snapshot.plan}
    assert states["activity"] == states["power"] == "done_repeat"
    assert states["reward"] == states["redemption"] == "pending"
    assert states["lc3"] == "suspended"
    cfg.activity_enable = False
    rows = cards.preview(cfg, now, current_step="power", completed_steps=hist.completed_steps)
    assert {r.id: r.status for r in rows if r.id in ("power", "activity")} == {"power": "running", "activity": "disabled"}
    assert not history.read_history(now + timedelta(days=1), cfg).completed_steps
    cfg.bound_account = cfg.account_inherited = None
    assert "redemption" not in history.read_history(now, cfg).completed_steps


@pytest.mark.parametrize("backend,saved,shown,hidden", [
    ("local", None, 4, False), ("adb", None, 2, False), ("nonsense", None, 0, True),
    ("adb", [{"id": "currencywars"}], 0, True), ("local", [{"id": "currencywars"}], 1, False),
    ("nonsense", [], 0, False), ("nonsense", [{"id": "menu", "name": "空菜单", "menu": []}], 0, False),
])
def test_shortcuts_hidden_by_the_connection_are_not_reported_as_missing(backend, saved, shown, hidden):
    cfg = _Config(**YAML(typ="safe").load(Path("assets/config/config.example.yaml")))
    cfg.control_backend, cfg.overview_shortcuts = backend, saved
    snapshot = build_snapshot(cfg, now=datetime(2026, 11, 23, 13), is_file=lambda _: False,
                              connection=("local", False, None), history_reader=lambda _: history.History())
    assert (len(snapshot.shortcuts), snapshot.shortcuts_hidden, snapshot.unavailable) == (shown, hidden, ())


@pytest.mark.parametrize("extra, expected", [
    ({}, "partial"),
    ({"frames": [{"kind": "step"}]}, "partial"),
    ({"frames": [{"kind": "exception"}]}, "failed"),
    ({"reason": "cloud_game_paid_time_exhausted"}, "failed"),
])
def test_legacy_mixed_steps_respect_terminal_failures(extra, expected):
    record = dict(task="main", started_at="2026-12-08T12:00:00", status="failed",
                  steps=[{"id": "activity", "status": "success"}, {"id": "power", "status": "failed"}], **extra)
    assert history.read_record("run", record).status == expected


@pytest.mark.parametrize("reason, expected", [(None, "partial"), ("rotation_finish_failed", "failed")])
def test_rotation_failure_takes_priority_over_completed_accounts(reason, expected):
    from module.overview.run_data import history_entry

    record = dict(task="main", started_at="2026-12-08T12:00:00", status="failed", reason=reason,
                  rotation={"accounts": [{"uid": "1", "status": "success"}, {"uid": "2", "status": "failed"}]})
    assert history_entry("run", record, {}).status == expected


@pytest.mark.parametrize("raw,details,expected,current", [
    ("running", {"pid": -1}, "aborted", "aborted"),
    ("stopped", {}, "stopped", "interrupted"),
    ("stopped", {"stop_reason": "skipped"}, "skipped", "skipped"),
    ("stopped", {"reason": "forced_stop"}, "aborted", "aborted"),
    ("stopped", {"stop_reason": "timeout"}, "timeout", "timeout"),
    ("failed", {"steps_finished": False}, "failed", "aborted"),
])
def test_end_of_run_separates_interrupted_steps_from_steps_never_started(raw, details, expected, current):
    from module.overview.run_data import history_entry
    from module.overview.labels import result_label

    record = dict(task="routine", started_at="2026-12-08T12:00:00", status=raw, plan=["power", "reward", "daily"],
                  steps=[{"id": "power", "status": "success"}, {"id": "reward", "status": "running"}], **details)
    run = history_entry("run", record, {})
    assert run.status == expected
    assert [s.status for s in run.steps] == ["success", current, "not_run"]
    assert result_label(run.steps[-1].status) == "未执行"


@pytest.mark.parametrize("other", ["success", "running", "waiting"])
def test_abnormal_rotation_is_not_partial_just_because_one_account_succeeded(other):
    from module.overview.run_data import history_entry

    record = dict(task="main", started_at="2026-12-08T12:00:00", status="failed",
                  rotation={"accounts": [{"uid": "1", "status": "success"}, {"uid": "2", "status": other}]})
    assert history_entry("run", record, {}).status == "failed"


def test_blocked_run_shows_why_it_never_started():
    from module.overview.run_data import history_entry
    raw = dict(task="main", started_at="2026-12-08T12:00:00", status="blocked", reason="busy")
    info = history.read_record("run", raw)
    greeting = make_greeting(info.started_at, None, None, history.History(info), (), None)
    assert greeting.title == info.name
    assert info.error == history_entry("run", raw, {}).reason == "已有任务在运行"


@pytest.mark.parametrize("status,first,expected", [
    ("stopped", {"status": "stopped", "child_status": "aborted"}, "aborted"),
    ("failed", {"status": "skipped", "child_status": "aborted"}, "aborted"),
    ("running", {"status": "running"}, "aborted"),
    ("stopped", {"status": "running"}, "timeout"),
])
def test_interrupted_rotation_separates_exited_and_unstarted_accounts(status, first, expected):
    from module.overview.run_data import history_entry

    raw = dict(task="main", started_at="2026-12-08T12:00:00", status=status, pid=-1,
               rotation={"accounts": [dict(uid="1", run_id="child", **first), dict(uid="2", status="waiting")]})
    if expected == "timeout":
        raw["stop_reason"] = "timeout"
    entry = history_entry("parent", raw, {})
    assert [a.status for a in entry.accounts] == [expected, "not_run"]
    assert entry.status == ("failed" if status == "failed" else expected)


def test_recording_does_not_change_action_result(monkeypatch):
    from utils import screenshot_util

    monkeypatch.setattr(screenshot_util, "save_error_screenshot", Mock())
    session = runs.RunSession({"run_id": "20261123-100000-abcd"})
    monkeypatch.setattr(runs, "_current_session", session)
    monkeypatch.setattr(session, "_save", lambda: None)
    assert runs.observe_step("daily", lambda: False)() is False
    assert session.record["steps"][0]["status"] == "failed"
    with pytest.raises(ValueError):
        runs.observe_step("power", Mock(side_effect=ValueError("read")))()
    assert session.record["steps"][-1]["status"] == "failed"
    monkeypatch.setattr(session, "update_record", Mock(side_effect=OSError))
    assert runs.observe_step("daily", lambda: 123)() == 123


@pytest.mark.parametrize("backend", ["cloud", "local"])
def test_login_check_only_with_observed_evidence_for_this_backend_and_game_day(backend):
    sample = sample_snapshot("failed")
    cfg = _Config(**YAML(typ="safe").load(Path("assets/config/config.example.yaml")))
    def login_checks(last, backend):
        return [c for c in cards.checks(cfg, sample.now, None, backend, last, None) if c.id == "login"]
    last = replace(sample.last_run, login_required=backend)
    check, = login_checks(last, backend)
    assert find_setting(parse_link(check.link)[1])
    assert not login_checks(last, "adb")
    assert not login_checks(replace(last, login_required=None), backend)
    assert not login_checks(replace(last, status="success"), backend)
    assert not login_checks(replace(last, ended_at=sample.now - timedelta(days=1)), backend)


def test_history_orders_by_finish_and_marks_all_corrupt(tmp_path, monkeypatch):
    monkeypatch.setattr(runs, "runs_dir", lambda: str(tmp_path))
    now = datetime(2026, 11, 23, 12)
    def save(run_id, data):
        (tmp_path / (run_id + ".json")).write_text(json.dumps(data), encoding="utf-8")
    save("20261123-095900-abcd", {"status": "success"})
    assert history.read_history(now).unreadable
    save("20261123-100000-abcd", {"task":"main", "started_at":"2026-11-23T10:00:00",
                                  "ended_at":"2026-11-23T11:40:00", "status":"success"})
    save("20261123-110000-abcd", {"task":"power", "started_at":"2026-11-23T11:00:00",
                                  "ended_at":"2026-11-23T11:01:00", "status":"failed"})
    hist = history.read_history(now)
    assert not hist.unreadable and hist.last == hist.full and hist.last.task == "main"


def test_display_labels_and_single_task_retry():
    from module.overview.labels import trigger_label, result_label, post_action_label
    sample = sample_snapshot("failed")
    last = replace(sample.last_run, task="power", steps=(sample.last_run.steps[1],))
    g = make_greeting(sample.now, None, None, history.History(last), sample.plan, sample.daily)
    assert g.buttons[-1].id == "start_task" and g.buttons[-1].target == "power"
    assert result_label("partial") == "部分完成"
    assert trigger_label("scheduled") == "定时" and post_action_label("Shutdown") == "关机"


def test_weeklies_keep_completion_when_disabled_and_respect_refresh_hour():
    cfg = _Config(**YAML(typ="safe").load(Path("assets/config/config.example.yaml")))
    cfg.currencywars_enable = False
    cfg.refresh_hour = 9
    cfg.currencywars_timestamp = datetime(2026, 11, 22, 18).timestamp()
    def weekly(at):
        return {item.id: item for item in cards.weekly_items(cfg, at, False)}
    before = weekly(datetime(2026, 11, 23, 8, 59, 59))["weekly_currencywars"]
    after = weekly(datetime(2026, 11, 23, 9))["weekly_currencywars"]
    assert before.completed and not before.enabled and not after.completed
    assert [i.id for i in cards.weekly_items(cfg, datetime(2026, 11, 23, 9), True)] == ["echo"]


@pytest.mark.parametrize("touch", [False, True])
def test_only_the_desktop_full_run_order_can_be_adjusted(touch):
    cfg = _Config(**YAML(typ="safe").load(Path("assets/config/config.example.yaml")))
    snapshot = build_snapshot(cfg, history_reader=lambda now: None, shortcuts_reader=lambda config: (),
                              connection=("adb" if touch else "local", touch, None), is_file=lambda path: False)
    assert snapshot.plan_orderable is not touch


def test_single_currency_wars_run_and_the_full_run_step_are_named_and_retried_separately():
    from module.overview.run_data import run_steps, task_name
    # 单独运行货币战争记作 currencywars，完整运行里领每周积分奖励的一步记作 weekly_currencywars。
    assert task_name("currencywars", step="currencywars") == "货币战争"
    assert task_name("routine", step="weekly_currencywars") == "货币战争积分奖励"
    record = {"task": "currencywars", "started_at": "2026-11-23T10:00:00", "ended_at": "2026-11-23T10:40:00",
              "status": "failed", "steps": [{"id": "currencywars", "status": "failed", "seconds": 2400}]}
    single = history.read_record("20261123-100000-abcd", record)
    full = history.read_record("20261123-100000-abce", {**record, "task": "main", "steps": [
        {"id": "weekly_currencywars", "status": "failed", "seconds": 2400}]})
    assert [step.name for step in single.steps] == ["货币战争"]
    assert [step.name for step in full.steps] == ["货币战争积分奖励"]
    now = datetime(2026, 11, 23, 11)
    greeting = make_greeting(now, None, None, history.History(single), (), None)
    assert greeting.title == "货币战争没有完成"
    assert (greeting.buttons[-1].id, greeting.buttons[-1].target) == ("start_task", "currencywars")
    greeting = make_greeting(now, None, None, history.History(full), (), None)
    assert greeting.title == "货币战争积分奖励没有完成"
    assert (greeting.buttons[-1].id, greeting.buttons[-1].target) == ("retry_run", full.id)
    # 升级前的完整运行记录里，这一步还叫 currencywars，按任务名显示。
    assert [step.name for step in run_steps({**record, "task": "main"}, "main", "failed")] == ["货币战争"]
    assert task_name("routine", step="currencywars") == "货币战争"
    live = LiveRun("currencywars", "货币战争", "execute", "currencywars")
    assert make_greeting(now, live, None, None, (), None).title == "正在运行：货币战争"
    live = replace(live, task="main", name="完整运行", step="weekly_currencywars")
    assert make_greeting(now, live, None, None, (), None).title == "正在运行：货币战争积分奖励"
