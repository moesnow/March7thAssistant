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


class _FatalTestError(RuntimeError):
    pass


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
        "tasks.base.task_steps": _stub("tasks.base.task_steps", FATAL_GAME_ERRORS=(_FatalTestError,)),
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
    select.assert_called_once_with(False, marked_count=0)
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
    select.assert_called_once_with(True, marked_count=1)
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
    protect.assert_called_once_with()

    values["weekly_relic_smart_discard_mode"] = "custom_plan"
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


def test_quick_select_zero_count_skips_five_star_material_selection():
    module, _, _, _ = _load_cleanup()
    cleanup = module.WeeklyRelicCleanup
    module.cfg.get_value.side_effect = (
        lambda key, default=None: "exp" if key == "relic_salvage_five_star_material" else default
    )
    with patch.object(cleanup, "_click") as click, patch.object(
        cleanup, "_visible", return_value=True
    ), patch.object(cleanup, "_count", return_value=0):
        assert cleanup._select_for_salvage(True) == 0

    assert [call.args[0] for call in click.call_args_list] == [
        "快速选择", "全选已弃置", "4星及以下", "确认"
    ]


def test_five_star_material_raises_when_unreadable_and_skips_only_when_low_star_confirmed():
    module, _, _, _ = _load_cleanup()
    cleanup = module.WeeklyRelicCleanup
    module.cfg.get_value.side_effect = (
        lambda key, default=None: "exp" if key == "relic_salvage_five_star_material" else default
    )

    # 1) Unreadable bottom material area -> must raise, never silently salvage to remains
    with patch.object(cleanup, "_click") as click, patch.object(
        cleanup, "_visible", side_effect=lambda text, *a, **k: text in {"遗器分解", "快速选择"}
    ), patch.object(cleanup, "_count", return_value=5):
        with pytest.raises(RuntimeError, match="无法确认五星分解产物选项"):
            cleanup._select_for_salvage(True, marked_count=0)

    # 2) Confirmed pure low-star batch (shows 遗失碎金, no 遗器残骸/遗失晶块) -> skips safely
    with patch.object(cleanup, "_click") as click, patch.object(
        cleanup, "_visible", side_effect=lambda text, *a, **k: text in {"遗器分解", "快速选择", "遗失碎金"}
    ), patch.object(cleanup, "_count", return_value=5):
        assert cleanup._select_for_salvage(True, marked_count=0) == 5
    assert [call.args[0] for call in click.call_args_list] == [
        "快速选择", "全选已弃置", "4星及以下", "确认"
    ]

    # 3) Known 5-star batch (marked_count > 0) -> always requires clicking target material and confirming
    with patch.object(cleanup, "_click") as click, patch.object(
        cleanup, "_visible", side_effect=lambda text, *a, **k: text in {"遗器分解", "快速选择", "遗失晶块"}
    ), patch.object(cleanup, "_count", return_value=5):
        assert cleanup._select_for_salvage(True, marked_count=2) == 5
    assert [call.args[0] for call in click.call_args_list] == [
        "快速选择", "全选已弃置", "4星及以下", "确认", "遗失晶块"
    ]

    # 4) Mixed batch where initial 5-star check misses transiently but recovers after low-star check -> still switches
    seen = {"remains_calls": 0}

    def mixed_visible(text, *a, **k):
        if text in {"遗器分解", "快速选择", "遗失碎金"}:
            return True
        if text == "遗器残骸":
            seen["remains_calls"] += 1
            return seen["remains_calls"] >= 2
        if text == "遗失晶块":
            return seen["remains_calls"] >= 2
        return False

    with patch.object(cleanup, "_click") as click, patch.object(
        cleanup, "_visible", side_effect=mixed_visible
    ), patch.object(cleanup, "_count", return_value=5):
        assert cleanup._select_for_salvage(True, marked_count=0) == 5
    assert [call.args[0] for call in click.call_args_list] == [
        "快速选择", "全选已弃置", "4星及以下", "确认", "遗失晶块"
    ]

    # 5) Clicking target material but failing post-click confirmation -> must raise
    with patch.object(cleanup, "_click"), patch.object(
        cleanup, "_visible", side_effect=lambda text, *a, **k: text in {"遗器分解", "快速选择", "遗器残骸"}
    ), patch.object(cleanup, "_count", return_value=5):
        with pytest.raises(RuntimeError, match="无法确认已选中"):
            cleanup._select_for_salvage(True, marked_count=2)


def test_require_salvage_returns_false_when_zero_items_salvaged():
    module, _, _, relicset = _load_cleanup()
    cleanup = module.WeeklyRelicCleanup
    with patch.object(cleanup, "_click"), patch.object(
        cleanup, "_visible", return_value=True
    ), patch.object(cleanup, "_count", return_value=0), patch.object(
        cleanup, "_mark_smart_discard", return_value=0
    ), patch.object(cleanup, "_select_for_salvage", return_value=0):
        assert cleanup.run(smart_discard=True, require_salvage=True) is False
        assert cleanup.run(smart_discard=True, require_salvage=False) is True
    relicset.start_break_down_relicset.assert_not_called()


def test_clean_full_bag_handles_toast_strict_bool_and_fatal_errors():
    from tasks.base.task_steps import GameRecoveryError
    from tasks.power import instance as instance_mod

    with patch.object(instance_mod, "cfg") as mock_cfg, patch.object(
        instance_mod, "auto"
    ) as mock_auto, patch.object(instance_mod, "screen") as mock_screen, patch.object(
        instance_mod, "find_current_team_start"
    ) as mock_team, patch.object(instance_mod, "Relicset") as mock_relicset:
        mock_cfg.relic_bag_cleanup_enable = True
        mock_relicset.run.return_value = True

        # 1) No confirm dialog and unknown screen -> refuses cleanup
        mock_auto.click_element.return_value = False
        mock_team.return_value = None
        mock_screen.check_screen.return_value = False
        assert instance_mod.Instance.clean_full_bag() is False
        mock_relicset.run.assert_not_called()

        # 2) Short toast on known team screen + string "false" -> does NOT trigger 5-star smart discard
        mock_team.return_value = ((100, 100), (200, 140))
        mock_cfg.get_value.return_value = "false"
        assert instance_mod.Instance.clean_full_bag() is True
        mock_relicset.run.assert_called_once()

        # 3) Smart discard enabled (bool True) + fatal error -> re-raises without fallback
        mock_relicset.run.reset_mock()
        mock_cfg.get_value.return_value = True
        with patch("tasks.power.weekly_relic_cleanup.WeeklyRelicCleanup.run", side_effect=GameRecoveryError("lost")):
            with pytest.raises(GameRecoveryError):
                instance_mod.Instance.clean_full_bag()
        mock_relicset.run.assert_not_called()

        # 4) Recoverable error while not confirmed on main -> returns False without fallback
        mock_screen.check_screen.return_value = False
        with patch("tasks.power.weekly_relic_cleanup.WeeklyRelicCleanup.run", side_effect=RuntimeError("ocr")):
            assert instance_mod.Instance.clean_full_bag() is False
        mock_relicset.run.assert_not_called()

        # 5) Recoverable error while confirmed on main -> degrades to low-star cleanup
        mock_screen.check_screen.return_value = True
        with patch("tasks.power.weekly_relic_cleanup.WeeklyRelicCleanup.run", side_effect=RuntimeError("ocr")):
            assert instance_mod.Instance.clean_full_bag() is True
        mock_relicset.run.assert_called_once()


def test_assets_relic_bag_cleanup_description_reflects_smart_discard():
    from app.content.tasks import assets as assets_mod

    with patch.object(assets_mod, "cfg") as mock_cfg:
        mock_cfg.get_value.return_value = False
        assert "四星及以下" in assets_mod._relic_bag_cleanup_description()
        assert "五星" not in assets_mod._relic_bag_cleanup_description()

        mock_cfg.get_value.return_value = "false"
        assert "五星" not in assets_mod._relic_bag_cleanup_description()

        mock_cfg.get_value.return_value = True
        assert "五星" in assets_mod._relic_bag_cleanup_description()
