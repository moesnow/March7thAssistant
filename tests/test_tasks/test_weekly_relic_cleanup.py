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
    module, auto, _, _ = _load_cleanup()
    cleanup = module.WeeklyRelicCleanup
    radio_state = {"selected": "remains", "crops": cleanup.FIVE_STAR_RADIO_CROPS}
    auto.take_screenshot.side_effect = _radio_screenshot_handler(radio_state)
    with patch.object(cleanup, "_click") as click, patch.object(
        cleanup, "_visible", return_value=True
    ), patch.object(cleanup, "_count", return_value=2):
        assert cleanup._select_for_salvage(False) == 2
        assert cleanup._select_for_salvage(True) == 2
    assert [call.args[0] for call in click.call_args_list] == [
        "快速选择", "4星及以下", "确认",
        "快速选择", "全选已弃置", "确认",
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
    module, auto, _, relicset = _load_cleanup()
    cleanup = module.WeeklyRelicCleanup
    module.cfg.get_value.return_value = True
    relicset.start_break_down_relicset.return_value = True
    radio_state = {"selected": "remains", "crops": cleanup.FIVE_STAR_RADIO_CROPS}
    auto.take_screenshot.side_effect = _radio_screenshot_handler(radio_state)
    with patch.object(cleanup, "_click"), patch.object(
        cleanup, "_visible", return_value=True
    ), patch.object(cleanup, "_count", side_effect=[0, 0, selected]), patch.object(
        cleanup, "_mark_smart_discard", return_value=marked
    ):
        assert cleanup.run() is True
    relicset.start_break_down_relicset.assert_called_once_with(use_ocr=True)


@pytest.mark.parametrize("selected", [1, 0])
def test_cleanup_rejects_fewer_selected_than_marked_before_decomposition(selected):
    module, auto, screen, relicset = _load_cleanup()
    cleanup = module.WeeklyRelicCleanup
    module.cfg.get_value.return_value = True
    radio_state = {"selected": "remains", "crops": cleanup.FIVE_STAR_RADIO_CROPS}
    auto.take_screenshot.side_effect = _radio_screenshot_handler(radio_state)
    with patch.object(cleanup, "_click"), patch.object(
        cleanup, "_visible", return_value=True
    ), patch.object(cleanup, "_count", side_effect=[0, 0, selected]), patch.object(
        cleanup, "_mark_smart_discard", return_value=2
    ):
        with pytest.raises(RuntimeError, match=f"少于智能弃置数量：{selected} < 2"):
            cleanup.run()

    relicset.start_break_down_relicset.assert_not_called()
    auto.press_key.assert_called_once_with("esc")
    assert [call.args[0] for call in screen.change_to.call_args_list] == ["bag_relicset", "main"]


@pytest.mark.parametrize("selected", [1, 0])
def test_weekly_cleanup_count_shortfall_never_records_completion(selected):
    module, auto, _, relicset = _load_cleanup()
    cleanup = module.WeeklyRelicCleanup
    values = {
        "break_down_level_four_relicset": True,
        "weekly_relic_smart_discard_enable": True,
        "weekly_relic_cleanup_timestamp": 1234567890,
    }
    module.cfg.get_value.side_effect = values.get
    module.cfg.refresh_hour = 4
    radio_state = {"selected": "remains", "crops": cleanup.FIVE_STAR_RADIO_CROPS}
    auto.take_screenshot.side_effect = _radio_screenshot_handler(radio_state)
    power_module = _load_power(module)

    with patch.object(power_module.Date, "is_weekly_day_due", return_value=True) as due, patch.object(
        power_module.Power, "process", side_effect=AssertionError("遗器清理失败后不应继续清体力")
    ) as process, patch.object(cleanup, "_click"), patch.object(
        cleanup, "_visible", return_value=True
    ), patch.object(cleanup, "_count", side_effect=[0, 0, selected]), patch.object(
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
        cleanup, "_select_for_salvage", side_effect=[0, 2]
    ) as select:
        assert cleanup.run() is True
    assert [call.args[0] for call in screen.change_to.call_args_list] == ["bag_relicset", "main"]
    auto.press_key.assert_called_once_with("esc")
    assert select.call_args_list == [
        ((False,), {}),
        ((True,), {"marked_count": 1}),
    ]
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
        cleanup, "_select_for_salvage", side_effect=[0, 500, 0]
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


def _radio_screenshot_handler(selected_ref):
    from PIL import Image

    gold_img = Image.new("RGB", (42, 40), color=(235, 175, 85))
    dark_img = Image.new("RGB", (42, 40), color=(35, 35, 38))

    def take_shot(*args, **kwargs):
        crop = kwargs.get("crop")
        target = selected_ref["selected"]
        for name, radio_crop in selected_ref["crops"].items():
            if crop == radio_crop:
                return (gold_img if name == target else dark_img, (0, 0), 1.0)
        return (dark_img, (0, 0), 1.0)

    return take_shot


def test_quick_select_switches_five_star_salvage_material_when_exp_selected():
    module, auto, _, _ = _load_cleanup()
    cleanup = module.WeeklyRelicCleanup
    module.cfg.get_value.side_effect = (
        lambda key, default=None: "exp" if key == "relic_salvage_five_star_material" else default
    )
    radio_state = {"selected": "remains", "crops": cleanup.FIVE_STAR_RADIO_CROPS}
    auto.take_screenshot.side_effect = _radio_screenshot_handler(radio_state)

    def on_click(text, *a, **k):
        if text == "遗器经验材料":
            radio_state["selected"] = "exp"

    # 配置经验产物时，先单选「全选已弃置」（不与 4星及以下 混批），选中非零时切换并正向确认「遗器经验材料」单选圆点
    with patch.object(cleanup, "_click", side_effect=on_click) as click, patch.object(
        cleanup, "_visible", return_value=True
    ), patch.object(cleanup, "_count", return_value=5):
        assert cleanup._select_for_salvage(True) == 5

    assert [call.args[0] for call in click.call_args_list] == [
        "快速选择", "全选已弃置", "确认", "遗器经验材料"
    ]


def test_quick_select_zero_count_skips_five_star_material_selection():
    module, _, _, _ = _load_cleanup()
    cleanup = module.WeeklyRelicCleanup
    module.cfg.get_value.side_effect = (
        lambda key, default=None: "exp" if key == "relic_salvage_five_star_material" else default
    )
    # 经验产物模式下「全选已弃置」为 0 时直接返回 0 且不点击五星产物
    with patch.object(cleanup, "_click") as click, patch.object(
        cleanup, "_visible", return_value=True
    ), patch.object(cleanup, "_count", return_value=0):
        assert cleanup._select_for_salvage(True) == 0

    assert [call.args[0] for call in click.call_args_list] == [
        "快速选择", "全选已弃置", "确认"
    ]


def test_exp_mode_splits_historical_discarded_five_star_and_low_star_batches():
    module, auto, _, relicset = _load_cleanup()
    cleanup = module.WeeklyRelicCleanup
    values = {
        "weekly_relic_smart_discard_enable": True,
        "relic_salvage_five_star_material": "exp",
    }
    module.cfg.get_value.side_effect = lambda key, default=None: values.get(key, default)
    relicset.start_break_down_relicset.return_value = True

    # 1) 同时存在低星（12 件）与历史已弃置五星（marked_count=0，剩余已弃置 3 件）：
    #    阶段 1 先单独清完「4星及以下」，阶段 2 再单选「全选已弃置」并切换确认「遗器经验材料」
    radio_state = {"selected": "remains", "crops": cleanup.FIVE_STAR_RADIO_CROPS}
    auto.take_screenshot.side_effect = _radio_screenshot_handler(radio_state)

    def on_click(text, *a, **k):
        if text == "遗器经验材料":
            radio_state["selected"] = "exp"

    with patch.object(cleanup, "_click", side_effect=on_click) as click, patch.object(
        cleanup, "_visible", side_effect=lambda text, *a, **k: text in {"遗器分解", "快速选择", "遗器经验材料"}
    ), patch.object(cleanup, "_mark_smart_discard", return_value=0), patch.object(
        cleanup, "_count", side_effect=[0, 12, 0, 3]
    ):
        assert cleanup.run() is True
    assert relicset.start_break_down_relicset.call_count == 2
    assert [call.args[0] for call in click.call_args_list] == [
        "分解",
        "快速选择", "4星及以下", "确认",
        "快速选择", "全选已弃置", "确认", "遗器经验材料",
    ]

    # 2) 仅存在历史手动标弃的四星遗器（无任何五星，marked_count=0，界面不显示五星产物栏）：
    #    阶段 1「4星及以下」先将其清完，阶段 2「全选已弃置」为 0 并正常结束，不会因缺少五星产物按钮报错
    relicset.start_break_down_relicset.reset_mock()
    with patch.object(cleanup, "_click") as click, patch.object(
        cleanup, "_visible", side_effect=lambda text, *a, **k: text in {"遗器分解", "快速选择"}
    ), patch.object(cleanup, "_mark_smart_discard", return_value=0), patch.object(
        cleanup, "_count", side_effect=[0, 5, 0, 0]
    ):
        assert cleanup.run() is True
    assert relicset.start_break_down_relicset.call_count == 1
    assert [call.args[0] for call in click.call_args_list] == [
        "分解",
        "快速选择", "4星及以下", "确认",
        "快速选择", "全选已弃置", "确认",
    ]

    # 3) 低星清空后剩余历史已弃置五星非零，但点击「遗器经验材料」后单选圆点未切过去 -> 必须抛错阻止按原产物分解
    relicset.start_break_down_relicset.reset_mock()
    radio_stuck = {"selected": "remains", "crops": cleanup.FIVE_STAR_RADIO_CROPS}
    auto.take_screenshot.side_effect = _radio_screenshot_handler(radio_stuck)
    with patch.object(module.time, "sleep"), patch.object(cleanup, "_click"), patch.object(
        cleanup, "_visible", side_effect=lambda text, *a, **k: text in {"遗器分解", "快速选择", "遗器经验材料"}
    ), patch.object(cleanup, "_mark_smart_discard", return_value=0), patch.object(
        cleanup, "_count", side_effect=[0, 0, 3]
    ):
        with pytest.raises(RuntimeError, match="无法确认已选中"):
            cleanup.run()
    relicset.start_break_down_relicset.assert_not_called()

    # 4) 默认残骸模式下，若游戏记住了上次的「遗器经验材料」，应自动切回并正向确认「遗器残骸」
    values["relic_salvage_five_star_material"] = "remains"
    radio_remembered = {"selected": "exp", "crops": cleanup.FIVE_STAR_RADIO_CROPS}
    auto.take_screenshot.side_effect = _radio_screenshot_handler(radio_remembered)

    def on_click_remains(text, *a, **k):
        if text == "遗器残骸":
            radio_remembered["selected"] = "remains"

    with patch.object(module.time, "sleep"), patch.object(cleanup, "_click", side_effect=on_click_remains) as click, patch.object(
        cleanup, "_visible", return_value=True
    ), patch.object(cleanup, "_count", return_value=4):
        assert cleanup._select_for_salvage(True) == 4
    assert [call.args[0] for call in click.call_args_list] == [
        "快速选择", "全选已弃置", "确认", "遗器残骸"
    ]

    # 5) 残骸模式含 1 件五星且 OCR 漏识「遗器残骸」-> 必须阻止分解，绝不按游戏残留的经验材料提交
    relicset.start_break_down_relicset.reset_mock()
    with patch.object(module.time, "sleep"), patch.object(cleanup, "_click"), patch.object(
        cleanup, "_visible", side_effect=lambda text, *a, **k: text in {"遗器分解", "快速选择"}
    ), patch.object(cleanup, "_mark_smart_discard", return_value=0), patch.object(
        cleanup, "_count", side_effect=[0, 0, 1]
    ):
        with pytest.raises(RuntimeError, match="未找到五星分解产物选项：遗器残骸"):
            cleanup.run(smart_discard=True)
    relicset.start_break_down_relicset.assert_not_called()

    # 6) 残骸模式含 1 件五星且单选圆点取样失败（截图返回 None）-> 必须阻止分解，绝不误提交
    relicset.start_break_down_relicset.reset_mock()
    auto.take_screenshot.side_effect = lambda *a, **k: None
    with patch.object(module.time, "sleep"), patch.object(cleanup, "_click"), patch.object(
        cleanup, "_visible", return_value=True
    ), patch.object(cleanup, "_mark_smart_discard", return_value=0), patch.object(
        cleanup, "_count", side_effect=[0, 0, 1]
    ):
        with pytest.raises(RuntimeError, match="无法确认已选中：遗器残骸"):
            cleanup.run(smart_discard=True)
    relicset.start_break_down_relicset.assert_not_called()

    # 7) 残骸模式纯低星批次（阶段 1 清完 5 件低星，阶段 2 已弃置五星为 0）-> 跳过五星产物栏且正常完成
    relicset.start_break_down_relicset.reset_mock()
    with patch.object(cleanup, "_click") as click, patch.object(
        cleanup, "_visible", side_effect=lambda text, *a, **k: text in {"遗器分解", "快速选择"}
    ), patch.object(cleanup, "_mark_smart_discard", return_value=0), patch.object(
        cleanup, "_count", side_effect=[0, 5, 0, 0]
    ):
        assert cleanup.run(smart_discard=True) is True
    assert relicset.start_break_down_relicset.call_count == 1
    assert [call.args[0] for call in click.call_args_list] == [
        "分解",
        "快速选择", "4星及以下", "确认",
        "快速选择", "全选已弃置", "确认",
    ]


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


def test_full_bag_recovery_preserves_freed_low_star_space_when_five_star_stage_fails():
    module, auto, screen, relicset = _load_cleanup()
    cleanup = module.WeeklyRelicCleanup
    values = {
        "weekly_relic_smart_discard_enable": True,
        "relic_salvage_five_star_material": "exp",
    }
    module.cfg.get_value.side_effect = lambda key, default=None: values.get(key, default)
    relicset.start_break_down_relicset.return_value = True
    radio_stuck = {"selected": "remains", "crops": cleanup.FIVE_STAR_RADIO_CROPS}
    auto.take_screenshot.side_effect = _radio_screenshot_handler(radio_stuck)

    # 1) 满包恢复（require_salvage=True）：第一阶段已确认分解 12 件低星，第二阶段五星产物确认失败，
    #    但成功回到主界面 -> 保留已释放空间返回 True，允许副本继续重进
    screen.check_screen.return_value = True
    with patch.object(module.time, "sleep"), patch.object(cleanup, "_click"), patch.object(
        cleanup, "_visible", side_effect=lambda text, *a, **k: text in {"遗器分解", "快速选择", "遗器经验材料"}
    ), patch.object(cleanup, "_mark_smart_discard", return_value=0), patch.object(
        cleanup, "_count", side_effect=[0, 12, 0, 3]
    ):
        assert cleanup.run(smart_discard=True, require_salvage=True) is True
    assert relicset.start_break_down_relicset.call_count == 1
    assert [call.args[0] for call in screen.change_to.call_args_list] == ["bag_relicset", "main"]
    screen.check_screen.assert_called_with("main")

    # 2) 同样场景但无法确认回到主界面 -> 返回 False，不盲目继续副本
    screen.reset_mock()
    screen.check_screen.return_value = False
    with patch.object(module.time, "sleep"), patch.object(cleanup, "_click"), patch.object(
        cleanup, "_visible", side_effect=lambda text, *a, **k: text in {"遗器分解", "快速选择", "遗器经验材料"}
    ), patch.object(cleanup, "_mark_smart_discard", return_value=0), patch.object(
        cleanup, "_count", side_effect=[0, 12, 0, 3]
    ):
        assert cleanup.run(smart_discard=True, require_salvage=True) is False

    # 3) 周清理路径（require_salvage=False）：次阶段失败仍抛异常，绝不误记周清理完成
    screen.check_screen.return_value = True
    with patch.object(module.time, "sleep"), patch.object(cleanup, "_click"), patch.object(
        cleanup, "_visible", side_effect=lambda text, *a, **k: text in {"遗器分解", "快速选择", "遗器经验材料"}
    ), patch.object(cleanup, "_mark_smart_discard", return_value=0), patch.object(
        cleanup, "_count", side_effect=[0, 12, 0, 3]
    ):
        with pytest.raises(RuntimeError, match="无法确认已选中"):
            cleanup.run(smart_discard=True, require_salvage=False)

    # 4) 致命异常即使已释放低星空间仍必须透传
    with patch.object(cleanup, "_click"), patch.object(
        cleanup, "_visible", side_effect=lambda text, *a, **k: text in {"遗器分解", "快速选择"}
    ), patch.object(cleanup, "_mark_smart_discard", side_effect=_FatalTestError("lost")), patch.object(
        cleanup, "_count", side_effect=[0, 12, 0]
    ):
        with pytest.raises(_FatalTestError):
            cleanup.run(smart_discard=True, require_salvage=True)

    # 5) 端到端验证 Instance.clean_full_bag()：首批释放空间、次阶段失败且回到主界面时直接恢复，不再降级调用空低星清理
    from tasks.power import instance as instance_mod

    screen.check_screen.return_value = True
    with patch.object(module.time, "sleep"), patch.object(instance_mod, "cfg") as mock_cfg, patch.object(
        instance_mod, "auto"
    ) as mock_auto, patch.object(instance_mod, "Relicset") as mock_relicset, patch.object(
        cleanup, "_click"
    ), patch.object(
        cleanup, "_visible", side_effect=lambda text, *a, **k: text in {"遗器分解", "快速选择", "遗器经验材料"}
    ), patch.object(
        cleanup, "_mark_smart_discard", return_value=0
    ), patch.object(
        cleanup, "_count", side_effect=[0, 12, 0, 3]
    ), patch.dict(sys.modules, {"tasks.power.weekly_relic_cleanup": module}):
        mock_cfg.relic_bag_cleanup_enable = True
        mock_cfg.get_value.return_value = True
        mock_auto.click_element.return_value = True
        assert instance_mod.Instance.clean_full_bag() is True
        mock_relicset.run.assert_not_called()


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


def test_five_star_material_tolerates_truncated_ocr_while_requiring_exclusive_radio_confirmation():
    module, auto, _, _ = _load_cleanup()
    cleanup = module.WeeklyRelicCleanup
    module.cfg.get_value.side_effect = (
        lambda key, default=None: "remains" if key == "relic_salvage_five_star_material" else default
    )
    radio_state = {"selected": "remains", "crops": cleanup.FIVE_STAR_RADIO_CROPS}
    auto.take_screenshot.side_effect = _radio_screenshot_handler(radio_state)

    # 实机中亮橙图标紧邻「遗器残骸」时，OCR 可能截断尾字识为「为遗器残」；
    # 别名匹配到「遗器残」且单选圆点正向确认选中 remains 时应正常放行
    def ocr_truncated(target, *a, **k):
        if isinstance(target, tuple):
            return any(t in "为遗器残" for t in target)
        return target in "为遗器残"

    auto.find_element.side_effect = ocr_truncated
    cleanup._select_five_star_material(has_five_star=True)

    # 若此时单选圆点实际仍在 exp，则点击别名切到 remains 后必须正向确认单选圆点切换成功
    radio_state["selected"] = "exp"

    def click_truncated(target, *a, **k):
        if isinstance(target, tuple) and "遗器残" in target:
            radio_state["selected"] = "remains"
            return True
        return False

    auto.click_element.side_effect = click_truncated
    cleanup._select_five_star_material(has_five_star=True)
    assert radio_state["selected"] == "remains"

