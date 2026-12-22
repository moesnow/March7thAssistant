"""不启动游戏：从实际 CLI 分派入口验证已完成的单项重试。"""
import ast
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from module.config.platform import InvalidGameConnection
from module.overview import plan


class Config(SimpleNamespace):
    def get_value(self, key, default=None):
        return getattr(self, key, default)


@pytest.fixture
def entry():
    file = Path(__file__).resolve().parents[2] / "main.py"
    tree = ast.parse(file.read_text(encoding="utf-8-sig"))
    main = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main")
    now = datetime.now()
    cfg = Config(refresh_hour=4, currencywars_enable=True, universe_category="universe",
                 currencywars_timestamp=now.timestamp(),
                 power_enable=True, echo_of_war_enable=True, echo_of_war_timestamp=now.timestamp())
    scope = dict(cfg=cfg, task_is_supported=Mock(return_value=True), tr=lambda text: text,
                 run_session=Mock(record={"retry_step": "weekly_currencywars"}), log=Mock(),
                 get_ui_profile=Mock(return_value=SimpleNamespace(name="pc_1080")),
                 game=Mock(), task_power_request=Mock(), _run_action=Mock(return_value=False),
                 InvalidGameConnection=InvalidGameConnection)
    connection = Mock()

    @contextmanager
    def game_connection(task_id):
        connection(task_id)
        yield

    scope["_game_connection"] = game_connection
    exec(compile(ast.Module(body=[main], type_ignores=[]), str(file), "exec"), scope)
    return SimpleNamespace(**scope, connection=connection, scope=scope)


def test_completed_retry_is_blocked_before_connection(entry):
    assert entry.main(action="routine") is False
    entry.run_session.note.assert_called_once_with(
        status="blocked", reason="retry_already_completed", error="未执行「货币战争积分奖励」：本周已完成")
    entry.connection.assert_not_called()
    entry._run_action.assert_not_called()
    assert not entry.game.mock_calls


def test_touch_can_skip_an_already_completed_touch_step(entry):
    entry.get_ui_profile.return_value.name = "touch_720"
    entry.run_session.record["retry_step"] = "echo"
    assert entry.main(action="routine") is False
    assert entry.run_session.note.call_args.kwargs["reason"] == "retry_already_completed"
    entry.connection.assert_not_called()


@pytest.mark.parametrize("case", ["due", "disabled", "unknown", "touch_unsupported", "normal", "page", "bad_connection"])
def test_no_change_to_other_routine_dispatch(entry, case):
    if case == "due":
        entry.cfg.currencywars_timestamp = (datetime.now() - timedelta(days=8)).timestamp()
    elif case == "disabled":
        entry.cfg.currencywars_enable = False
    elif case == "unknown":
        entry.run_session.record["retry_step"] = "missing_step"
    elif case == "touch_unsupported":
        entry.get_ui_profile.return_value.name = "touch_720"
    elif case == "normal":
        entry.run_session.record.clear()
    elif case == "page":
        entry.run_session.record["page_task"] = "some_page_task"
    elif case == "bad_connection":
        entry.get_ui_profile.side_effect = InvalidGameConnection("bad profile")
    assert entry.main(action="routine") is False
    entry.connection.assert_called_once_with("routine")
    entry._run_action.assert_called_once()
    entry.run_session.note.assert_not_called()


def test_retry_state_uses_same_plan_and_timestamp_gate(entry):
    assert plan.completed_retry_state("weekly_currencywars", entry.cfg) == "done_week"
    assert plan.completed_retry_state("weekly_currencywars", entry.cfg, touch=True) is None


@pytest.mark.parametrize(("key", "boundary", "expected"), [
    ("fight", datetime(2026, 12, 9, 4), "done_day"),
    ("weekly_currencywars", datetime(2026, 12, 7, 4), "done_week"),
    ("resin", datetime(2027, 1, 1, 4), "done_month"),
])
def test_retry_state_expires_at_game_reset(key, boundary, expected):
    step = plan.STEPS[key]
    prior = boundary - timedelta(seconds=1)
    cfg = Config(refresh_hour=4, **{switch: True for switch in step.switches},
                 **{step.timestamp: (boundary - timedelta(hours=5)).timestamp()})
    assert plan.completed_retry_state(key, cfg, now=prior) == expected
    assert plan.completed_retry_state(key, cfg, now=boundary) is None


def test_completed_desktop_preparation_step_keeps_specific_record(entry, isolated_layout):
    from utils.runs import EXIT_FAILED, RunSession, load_run, new_run_id

    record = {"run_id": new_run_id(), "retry_step": "echo"}
    session = RunSession(record)
    entry.scope["run_session"] = session
    assert entry.main(action="routine") is False
    entry.connection.assert_not_called()
    entry._run_action.assert_not_called()
    session.last_error = "日常准备未完成"
    session.finish(EXIT_FAILED)
    saved = load_run(session.run_id)
    assert saved["status"] == "blocked"
    assert saved["reason"] == "retry_already_completed"
    assert saved["error"] == "未执行「历战余响」：本周已完成"
    assert saved["exit_code"] == EXIT_FAILED


def _configure_detail_retry(entry, key):
    stamp = datetime.now().timestamp()
    entry.run_session.record["retry_step"] = key
    entry.cfg.asset_manager_enable = True
    entry.cfg.asset_ember_special_pass_enable = True
    entry.cfg.asset_ember_special_pass_timestamp = stamp
    entry.cfg.break_down_level_four_relicset = True
    entry.cfg.weekly_relic_cleanup_timestamp = stamp
    entry.cfg.weekly_relic_cleanup_day_of_week = 1


@pytest.mark.parametrize(("key", "label", "period"), [
    ("ember", "余烬兑换", "本月已完成"),
    ("relic_cleanup", "每周遗器清理", "本周已完成"),
])
def test_completed_detail_retry_does_not_connect(entry, key, label, period):
    _configure_detail_retry(entry, key)
    assert entry.main(action="routine") is False
    entry.connection.assert_not_called()
    entry._run_action.assert_not_called()
    entry.run_session.note.assert_called_once_with(
        status="blocked", reason="retry_already_completed", error=f"未执行「{label}」：{period}")


@pytest.mark.parametrize("key", ["resin", "ember", "relic_cleanup"])
def test_completed_asset_page_retry_skips_connection_with_full_run_disabled(entry, key):
    from module.config.config import Config as RuntimeConfig

    _configure_detail_retry(entry, key)
    cfg = RuntimeConfig.__new__(RuntimeConfig)
    cfg.config = dict(vars(entry.cfg), control_backend="local", after_finish="Exit", asset_manager_enable=False,
                      asset_self_molding_resin_enable=True, asset_self_molding_resin_timestamp=datetime.now().timestamp())
    entry.scope["cfg"] = cfg
    entry.run_session.record["page_task"] = "assets"

    assert entry.main(action="routine") is False
    entry.connection.assert_not_called()
    entry._run_action.assert_not_called()
    assert entry.run_session.note.call_args.kwargs["reason"] == "retry_already_completed"
    assert not cfg.asset_manager_enable


@pytest.mark.parametrize("case", ["ember_one_pending", "ember_all_disabled", "relic_not_due",
                                  "relic_due", "relic_disabled", "touch"])
def test_detail_retry_keeps_dispatch_when_not_proven_complete(entry, case, monkeypatch):
    key = "ember" if case.startswith("ember") else "relic_cleanup"
    _configure_detail_retry(entry, key)
    if case == "ember_one_pending":
        entry.cfg.asset_ember_regular_pass_enable = True
        entry.cfg.asset_ember_regular_pass_timestamp = 0
    elif case == "ember_all_disabled":
        entry.cfg.asset_ember_special_pass_enable = False
    elif case in ("relic_not_due", "relic_due"):
        now = datetime(2026, 12, 7, 5)
        entry.cfg.weekly_relic_cleanup_timestamp = (now - timedelta(days=1)).timestamp()
        entry.cfg.weekly_relic_cleanup_day_of_week = 3 if case == "relic_not_due" else 1
        original = plan.completed_retry_state
        monkeypatch.setattr(plan, "completed_retry_state",
                            lambda *args, **kwargs: original(*args, **kwargs, now=now))
        assert plan.detail_state(key, entry.cfg, now=now) == ("not_due" if case == "relic_not_due" else "pending")
    elif case == "relic_disabled":
        entry.cfg.break_down_level_four_relicset = False
    elif case == "touch":
        entry.get_ui_profile.return_value.name = "touch_720"
    assert entry.main(action="routine") is False
    entry.connection.assert_called_once_with("routine")
    entry._run_action.assert_called_once()
    entry.run_session.note.assert_not_called()


@pytest.mark.parametrize(("key", "boundary", "expected"), [
    ("ember", datetime(2027, 1, 1, 4), "done_month"),
    ("relic_cleanup", datetime(2026, 12, 7, 4), "done_week"),
])
def test_detail_retry_respects_the_reset_hour(entry, key, boundary, expected):
    _configure_detail_retry(entry, key)
    stamp = (boundary - timedelta(days=1)).timestamp()
    entry.cfg.asset_ember_special_pass_timestamp = stamp
    entry.cfg.weekly_relic_cleanup_timestamp = stamp
    assert plan.completed_retry_state(key, entry.cfg, now=boundary - timedelta(seconds=1)) == expected
    assert plan.completed_retry_state(key, entry.cfg, now=boundary) is None
