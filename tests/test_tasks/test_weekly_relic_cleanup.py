"""Safety checks for the weekly smart discard path."""

import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from unittest.mock import MagicMock, patch

import pytest


def _stub(name, **members):
    module = ModuleType(name)
    for key, value in members.items():
        setattr(module, key, value)
    return module


def _load_cleanup():
    auto = MagicMock()
    cfg = MagicMock()
    cfg.get_value.return_value = False
    screen = MagicMock()
    relicset = MagicMock()
    stubs = {
        "module.automation": _stub("module.automation", auto=auto),
        "module.config": _stub("module.config", cfg=cfg),
        "module.logger": _stub("module.logger", log=MagicMock()),
        "module.screen": _stub("module.screen", screen=screen),
        "tasks.power.relicset": _stub("tasks.power.relicset", Relicset=relicset),
    }
    path = Path(__file__).parents[2] / "tasks" / "power" / "weekly_relic_cleanup.py"
    spec = importlib.util.spec_from_file_location("tasks.power.cleanup_under_test", path)
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, stubs):
        spec.loader.exec_module(module)
    return module, auto, screen, relicset


def _load_relicset():
    auto = MagicMock()
    auto.click_element.return_value = True
    auto.find_element.return_value = True
    stubs = {
        "module.automation": _stub("module.automation", auto=auto),
        "module.logger": _stub("module.logger", log=MagicMock()),
        "module.screen": _stub("module.screen", screen=MagicMock()),
    }
    path = Path(__file__).parents[2] / "tasks" / "power" / "relicset.py"
    spec = importlib.util.spec_from_file_location("tasks.power.relicset_ocr_under_test", path)
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, stubs):
        spec.loader.exec_module(module)
    return module, auto


def _load_power(cleanup_module):
    stubs = {
        "module.automation": _stub("module.automation", auto=cleanup_module.auto),
        "module.config": _stub("module.config", cfg=cleanup_module.cfg),
        "module.logger": _stub("module.logger", log=cleanup_module.log),
        "module.screen": _stub("module.screen", screen=cleanup_module.screen),
        "tasks.base.task_steps": _stub("tasks.base.task_steps", FATAL_GAME_ERRORS=(), GameRecoveryError=RuntimeError, run_steps=MagicMock()),
        "tasks.daily.buildtarget": _stub("tasks.daily.buildtarget", BuildTarget=MagicMock()),
        "tasks.power.instance": _stub(
            "tasks.power.instance",
            Instance=MagicMock(),
            TeamPresetUnavailable=RuntimeError,
            ChallengePageUnavailable=RuntimeError,
        ),
        "tasks.power.supplement": _stub("tasks.power.supplement", supplement=MagicMock()),
        "tasks.power.team": _stub("tasks.power.team", restore_main=MagicMock()),
        "tasks.power.weekly_relic_cleanup": cleanup_module,
    }
    path = Path(__file__).parents[2] / "tasks" / "power" / "power.py"
    spec = importlib.util.spec_from_file_location("weekly_cleanup_power_under_test", path)
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, stubs):
        spec.loader.exec_module(module)
    return module


def test_smart_discard_clears_then_sets_only_the_two_rules():
    module, auto, _, _ = _load_cleanup()
    cleanup = module.WeeklyRelicCleanup
    with patch.object(cleanup, "_click") as click, patch.object(
        cleanup, "_visible", return_value=True
    ), patch.object(cleanup, "_ensure_protection") as protect, patch.object(
        cleanup, "_count", return_value=0
    ):
        assert cleanup._mark_smart_discard() == 0

    assert [call.args[0] for call in click.call_args_list] == [
        "智能弃置", "全部清除", "不匹配任意推荐角色", "0次"
    ]
    protect.assert_called_once()
    auto.press_key.assert_called_once_with("esc")


def test_smart_discard_confirms_mode_without_toggling_its_radio():
    module, auto, _, _ = _load_cleanup()
    cleanup = module.WeeklyRelicCleanup
    with patch.object(cleanup, "_click") as click, patch.object(
        cleanup, "_visible", return_value=True
    ), patch.object(cleanup, "_ensure_protection"), patch.object(
        cleanup, "_count", return_value=2
    ):
        assert cleanup._mark_smart_discard() == 2
    assert [call.args[0] for call in click.call_args_list] == [
        "智能弃置", "全部清除", "不匹配任意推荐角色", "0次", "确认", "确认弃置"
    ]
    auto.press_key.assert_not_called()


def test_protection_must_be_confirmed_before_discard():
    module, auto, _, _ = _load_cleanup()
    cleanup = module.WeeklyRelicCleanup
    auto.click_element.return_value = True
    with patch.object(cleanup, "_protection_on", side_effect=[False, False]), patch.object(
        cleanup, "_visible", return_value=True
    ):
        with pytest.raises(RuntimeError, match="弃置保护已开启"):
            cleanup._ensure_protection()
    auto.click_element.assert_called_once()


def test_quick_select_includes_discarded_and_four_star_but_not_all_five_star():
    module, _, _, _ = _load_cleanup()
    cleanup = module.WeeklyRelicCleanup
    with patch.object(cleanup, "_click") as click, patch.object(
        cleanup, "_visible", return_value=True
    ), patch.object(cleanup, "_count", return_value=2):
        assert cleanup._select_for_salvage(True) == 2
    assert [call.args[0] for call in click.call_args_list] == [
        "快速选择", "全选已弃置", "4星及以下", "确认"
    ]


def test_weekly_cleanup_without_smart_discard_selects_only_four_star():
    module, _, _, relicset = _load_cleanup()
    cleanup = module.WeeklyRelicCleanup

    with patch.object(cleanup, "_click"), patch.object(
        cleanup, "_visible", return_value=True
    ), patch.object(cleanup, "_count", return_value=0), patch.object(
        cleanup, "_mark_smart_discard"
    ) as mark, patch.object(cleanup, "_select_for_salvage", return_value=0) as select:
        assert cleanup.run() is True

    mark.assert_not_called()
    select.assert_called_once_with(False)
    relicset.start_break_down_relicset.assert_not_called()

    with patch.object(cleanup, "_click") as click, patch.object(
        cleanup, "_visible", return_value=True
    ), patch.object(cleanup, "_count", return_value=2):
        assert cleanup._select_for_salvage(False) == 2
    assert [call.args[0] for call in click.call_args_list] == [
        "快速选择", "4星及以下", "确认"
    ]


@pytest.mark.parametrize("marked, selected", [(27, 39), (2, 2)])
def test_cleanup_accepts_selected_count_at_least_marked_count(marked, selected):
    module, _, _, relicset = _load_cleanup()
    cleanup = module.WeeklyRelicCleanup
    module.cfg.get_value.return_value = True
    relicset.start_break_down_relicset.return_value = True
    with patch.object(cleanup, "_click"), patch.object(
        cleanup, "_visible", return_value=True
    ), patch.object(cleanup, "_count", side_effect=[0, selected]), patch.object(
        cleanup, "_mark_smart_discard", return_value=marked
    ):
        assert cleanup.run() is True
    relicset.start_break_down_relicset.assert_called_once_with(use_ocr=True)


@pytest.mark.parametrize("selected", [1, 0])
def test_cleanup_rejects_fewer_selected_than_marked_before_decomposition(selected):
    module, auto, screen, relicset = _load_cleanup()
    cleanup = module.WeeklyRelicCleanup
    module.cfg.get_value.return_value = True
    with patch.object(cleanup, "_click"), patch.object(
        cleanup, "_visible", return_value=True
    ), patch.object(cleanup, "_count", side_effect=[0, selected]), patch.object(
        cleanup, "_mark_smart_discard", return_value=2
    ):
        with pytest.raises(RuntimeError, match=f"少于智能弃置数量：{selected} < 2"):
            cleanup.run()

    relicset.start_break_down_relicset.assert_not_called()
    auto.press_key.assert_called_once_with("esc")
    assert [call.args[0] for call in screen.change_to.call_args_list] == ["bag_relicset", "main"]


@pytest.mark.parametrize("selected", [1, 0])
def test_weekly_cleanup_count_shortfall_never_records_completion(selected):
    module, _, _, relicset = _load_cleanup()
    cleanup = module.WeeklyRelicCleanup
    values = {
        "break_down_level_four_relicset": True,
        "weekly_relic_smart_discard_enable": True,
        "weekly_relic_cleanup_timestamp": 1234567890,
    }
    module.cfg.get_value.side_effect = values.get
    module.cfg.refresh_hour = 4
    power_module = _load_power(module)

    with patch.object(power_module.Date, "is_weekly_day_due", return_value=True) as due, patch.object(
        power_module.Power, "process", side_effect=AssertionError("遗器清理失败后不应继续清体力")
    ) as process, patch.object(cleanup, "_click"), patch.object(
        cleanup, "_visible", return_value=True
    ), patch.object(cleanup, "_count", side_effect=[0, selected]), patch.object(
        cleanup, "_mark_smart_discard", return_value=2
    ):
        with pytest.raises(RuntimeError, match=f"少于智能弃置数量：{selected} < 2"):
            power_module.Power.run()

    due.assert_called_once_with(1234567890, 1, 4)
    relicset.start_break_down_relicset.assert_not_called()
    module.cfg.save_timestamp.assert_not_called()
    process.assert_not_called()


def test_cleanup_only_decomposes_when_selected_and_returns_to_main():
    module, auto, screen, relicset = _load_cleanup()
    cleanup = module.WeeklyRelicCleanup
    module.cfg.get_value.return_value = True
    relicset.start_break_down_relicset.return_value = True
    with patch.object(cleanup, "_click"), patch.object(cleanup, "_visible", return_value=True), patch.object(
        cleanup, "_count", return_value=0
    ), patch.object(cleanup, "_mark_smart_discard", return_value=1), patch.object(
        cleanup, "_select_for_salvage", return_value=2
    ) as select:
        assert cleanup.run() is True
    assert [call.args[0] for call in screen.change_to.call_args_list] == ["bag_relicset", "main"]
    auto.press_key.assert_called_once_with("esc")
    select.assert_called_once_with(True)
    relicset.start_break_down_relicset.assert_called_once_with(use_ocr=True)


@pytest.mark.parametrize("marked", [0, 373])
def test_full_batch_is_followed_by_an_empty_check(marked):
    module, _, _, relicset = _load_cleanup()
    cleanup = module.WeeklyRelicCleanup
    module.cfg.get_value.return_value = True
    relicset.start_break_down_relicset.return_value = True
    with patch.object(cleanup, "_click"), patch.object(cleanup, "_visible", return_value=True), patch.object(
        cleanup, "_count", return_value=0
    ), patch.object(cleanup, "_mark_smart_discard", side_effect=[marked, 0]) as mark, patch.object(
        cleanup, "_select_for_salvage", side_effect=[500, 0]
    ):
        assert cleanup.run() is True
    assert mark.call_count == 2
    relicset.start_break_down_relicset.assert_called_once_with(use_ocr=True)


def test_cleanup_failure_never_decomposes_and_still_exits():
    module, auto, screen, relicset = _load_cleanup()
    cleanup = module.WeeklyRelicCleanup
    with patch.object(cleanup, "_click", side_effect=RuntimeError("OCR失败")):
        with pytest.raises(RuntimeError, match="OCR失败"):
            cleanup.run()
    relicset.start_break_down_relicset.assert_not_called()
    auto.press_key.assert_not_called()
    screen.change_to.assert_any_call("main")


def test_weekly_decomposition_uses_ocr_without_changing_legacy_path():
    module, auto = _load_relicset()
    with patch.object(module.time, "sleep"):
        assert module.Relicset.start_break_down_relicset(use_ocr=True) is True
    assert [call.args[:2] for call in auto.click_element.call_args_list] == [
        ("分解", "text"), ("确认", "text"), ("点击空白处关闭", "text")
    ]
    auto.reset_mock()
    with patch.object(module.time, "sleep"):
        assert module.Relicset.start_break_down_relicset() is True
    assert all(call.args[1] == "image" for call in auto.click_element.call_args_list)


def test_smart_discard_respects_official_rule_options_and_custom_plan():
    module, auto, _, _ = _load_cleanup()
    cleanup = module.WeeklyRelicCleanup
    values = {
        "weekly_relic_smart_discard_mode": "recommended",
        "weekly_relic_smart_discard_match_rule": "not_owned",
        "weekly_relic_smart_discard_substat_rule": "1",
        "weekly_relic_smart_discard_protection": "off",
    }
    module.cfg.get_value.side_effect = lambda key, default=None: values.get(key, default)
    with patch.object(cleanup, "_click") as click, patch.object(
        cleanup, "_visible", return_value=True
    ), patch.object(cleanup, "_ensure_protection") as protect, patch.object(
        cleanup, "_count", return_value=3
    ):
        assert cleanup._mark_smart_discard() == 3

    assert [call.args[0] for call in click.call_args_list] == [
        "智能弃置", "全部清除", "不匹配已拥有角色", "1次", "确认", "确认弃置"
    ]
    protect.assert_called_once_with(enabled=False)

    values["weekly_relic_smart_discard_mode"] = "custom_plan"
    values["weekly_relic_smart_discard_protection"] = "on"
    with patch.object(cleanup, "_click") as click, patch.object(
        cleanup, "_visible", return_value=True
    ), patch.object(cleanup, "_ensure_protection") as protect, patch.object(
        cleanup, "_count", return_value=1
    ):
        assert cleanup._mark_smart_discard() == 1

    assert [call.args[0] for call in click.call_args_list] == [
        "智能弃置", "确认", "确认弃置"
    ]
    protect.assert_called_once_with()


def test_quick_select_switches_five_star_salvage_material_when_exp_selected():
    module, _, _, _ = _load_cleanup()
    cleanup = module.WeeklyRelicCleanup
    module.cfg.get_value.side_effect = (
        lambda key, default=None: "exp" if key == "relic_salvage_five_star_material" else default
    )
    with patch.object(cleanup, "_click") as click, patch.object(
        cleanup, "_visible", return_value=True
    ), patch.object(cleanup, "_count", return_value=5):
        assert cleanup._select_for_salvage(True) == 5

    assert [call.args[0] for call in click.call_args_list] == [
        "快速选择", "全选已弃置", "4星及以下", "确认", "遗失晶块"
    ]
