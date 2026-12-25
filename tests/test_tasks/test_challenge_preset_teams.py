"""逐光捡金「预设编队」的数据校验、管理器解析与运行时选队测试。"""

import importlib.util
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from tasks.challenge.presets import (
    PresetTeam,
    build_preset_team,
    collect_existing_challenge_teams,
    compact_preset_members,
    next_default_preset_name,
    validate_preset_entry,
    validate_preset_library,
    validate_preset_selection,
    validate_runtime_preset_teams,
)
from tests.test_tasks.test_purefiction_settlement import challenge
from tests.test_tasks.test_stellar_challenge import stellar


def test_compact_preset_members_preserves_intermediate_blank_slot_indices():
    raw = [["", 0], ["", 0], ["", 0], ["Acheron", -1]]
    assert compact_preset_members(raw) == [["", 0], ["", 0], ["", 0], ["Acheron", -1]]
    assert compact_preset_members([["Acheron", -1], ["", 0], ["", 0], ["", 0]]) == [["Acheron", -1]]
    assert compact_preset_members([["", 0], ["", 0], ["", 0], ["", 0]]) == [["", 0]]


def test_validate_preset_library_rules():
    valid = [
        {"name": "队伍1", "members": [["Acheron", -1], ["Jiaoqiu", 1], ["", 0], ["新角色", 1]]},
        {"name": "队伍2", "members": [["", 0], ["", 1], ["", -1]]},
    ]
    assert validate_preset_library(valid) is None
    assert validate_preset_entry({"name": "", "members": [["Acheron", -1]]}) is not None
    assert validate_preset_entry({"name": "队伍1", "members": [["Acheron", -1], ["Pela", -1]]}) is not None
    assert validate_preset_entry({"name": "队伍1", "members": [["Acheron", -1], ["Acheron", 1]]}) is not None
    assert validate_preset_library([
        {"name": "队伍1", "members": [["Acheron", -1]]},
        {"name": "队伍1", "members": [["Firefly", -1]]},
    ]) is not None


def test_validate_preset_selection_detects_missing_duplicate_and_cross_team_character_conflict():
    library = [
        {"name": "黄泉队", "members": [["Acheron", -1], ["Pela", 1]]},
        {"name": "流萤队", "members": [["Firefly", -1], ["RuanMei", 1]]},
        {"name": "冲突队", "members": [["Pela", 0], ["Gallagher", -1]]},
        {"name": "纯站位队", "members": [["", 1], ["", -1]]},
    ]
    assert validate_preset_selection(library, ["黄泉队", "流萤队", "纯站位队"], active_count=3) is None
    assert validate_preset_selection(library, ["黄泉队", ""], active_count=2) is not None
    assert validate_preset_selection(library, ["黄泉队", "不存在"], active_count=2) is not None
    assert validate_preset_selection(library, ["黄泉队", "黄泉队"], active_count=2) is not None
    assert validate_preset_selection(library, ["黄泉队", "冲突队"], active_count=2) is not None
    # 第三队未激活时不阻塞校验
    assert validate_preset_selection(library, ["黄泉队", "流萤队", "不存在"], active_count=2) is None


def test_collect_existing_challenge_teams_deduplicates_across_modes():
    data = {
        "forgottenhall_team1": [["Asta", -1], ["JingYuan", 1]],
        "forgottenhall_team2": [["FuXuan", 1], ["Bronya", -1]],
        "forgottenhall_team3": [["DanHeng", -1]],
        "purefiction_team1": [["Asta", -1], ["JingYuan", 1]],  # 重复
        "purefiction_team2": [["Herta", 1], ["Himeko", -1]],
        "apocalyptic_team1": [],
    }
    config = Mock()
    config.get_value.side_effect = lambda key, default=None: data.get(key, default)
    collected = collect_existing_challenge_teams(config)
    assert collected == [
        [["Asta", -1], ["JingYuan", 1]],
        [["FuXuan", 1], ["Bronya", -1]],
        [["DanHeng", -1]],
        [["Herta", 1], ["Himeko", -1]],
    ]
    assert next_default_preset_name(["队伍1", "队伍3"]) == "队伍2"


def test_challenge_manager_resolves_preset_teams_when_enabled():
    package = "_challenge_manager_preset_test"
    constructors = {}
    stubs = {}
    for name, class_name in {
        "memoryofchaos": "MemoryOfChaos",
        "memoryone": "MemoryOne",
        "purefiction": "PureFiction",
        "apocalyptic": "Apocalyptic",
    }.items():
        stub = ModuleType(f"{package}.{name}")
        constructor = Mock()
        setattr(stub, class_name, constructor)
        constructors[name] = constructor
        stubs[stub.__name__] = stub

    library = [
        {"name": "黄泉队", "members": [["Acheron", -1], ["Jiaoqiu", 1]]},
        {"name": "流萤队", "members": [["Firefly", -1], ["RuanMei", 1]]},
        {"name": "飞霄队", "members": [["Feixiao", -1]]},
    ]
    values = {
        "challenge_preset_teams": library,
        "forgottenhall_preset_enable": True,
        "forgottenhall_preset_team1": "黄泉队",
        "forgottenhall_preset_team2": "流萤队",
        "forgottenhall_preset_team3": "飞霄队",
        "forgottenhall_stellar_enable": True,
        "purefiction_preset_enable": False,
        "purefiction_team3": [["DanHeng", -1]],
        "purefiction_stellar_enable": False,
        "apocalyptic_preset_enable": True,
        "apocalyptic_preset_team1": "黄泉队",
        "apocalyptic_preset_team2": "不存在的编队",
        "apocalyptic_preset_team3": "",
        "apocalyptic_stellar_enable": False,
    }
    config_module = ModuleType("module.config")
    config = Mock()
    config.get_value.side_effect = lambda key, default=None: values.get(key, default)
    config.get_game_hotkey.return_value = "e"
    config.purefiction_team1 = [["Herta", -1]]
    config.purefiction_team2 = [["Himeko", -1]]
    config_module.cfg = config
    stubs["module.config"] = config_module

    path = Path(__file__).parents[2] / "tasks/challenge/__init__.py"
    spec = importlib.util.spec_from_file_location(package, path, submodule_search_locations=[str(path.parent)])
    module = importlib.util.module_from_spec(spec)
    stubs[package] = module
    with patch.dict(sys.modules, stubs):
        spec.loader.exec_module(module)
        module.ChallengeManager()

    fh_args = constructors["memoryofchaos"].call_args.args
    fh_kwargs = constructors["memoryofchaos"].call_args.kwargs
    assert isinstance(fh_args[0], PresetTeam) and fh_args[0].name == "黄泉队" and list(fh_args[0]) == [["Acheron", -1], ["Jiaoqiu", 1]]
    assert isinstance(fh_args[1], PresetTeam) and fh_args[1].name == "流萤队"
    assert isinstance(fh_kwargs["team3"], PresetTeam) and fh_kwargs["team3"].name == "飞霄队"

    # 未启用预设模式时保持原有角色列表
    pf_args = constructors["purefiction"].call_args.args
    assert pf_args[0] == [["Herta", -1]]
    assert not isinstance(pf_args[0], PresetTeam)

    # 缺失的预设仍构造为 missing=True，交由运行时 validate_teams 在启动前报错
    ap_args = constructors["apocalyptic"].call_args.args
    assert isinstance(ap_args[1], PresetTeam) and ap_args[1].missing is True

    # ChallengeManager.run() 与 start() 应原样传播底层布尔结果
    constructors["memoryofchaos"].return_value.run.return_value = False
    with patch.dict(sys.modules, stubs):
        assert module.start("memoryofchaos") is False
    constructors["memoryofchaos"].return_value.run.return_value = True
    with patch.dict(sys.modules, stubs):
        assert module.start("memoryofchaos") is True


def test_select_preset_team_scrolls_bidirectionally_and_handles_center_confirm(challenge, monkeypatch):
    owner = challenge.instance
    base_globals = owner.select_preset_team.__func__.__globals__
    monkeypatch.setitem(base_globals, "time", SimpleNamespace(sleep=Mock()))

    scroll_pos = {"index": 3}  # 模拟游戏记住了底部位置，向下到底后向上找回顶部编队
    drags = []

    def fake_drag(auto_obj, start, end, *, crop, duration=0.8, **kwargs):
        drags.append((start[1], end[1]))
        if start[1] > end[1]:
            scroll_pos["index"] = min(4, scroll_pos["index"] + 1)
        else:
            scroll_pos["index"] = max(0, scroll_pos["index"] - 1)
        return True

    monkeypatch.setitem(base_globals, "drag_list", fake_drag)

    clicked = []
    def fake_click(target, kind, *args, **kwargs):
        clicked.append((target, kind, kwargs.get("crop")))
        if target == "./assets/images/forgottenhall/team1.png":
            return True
        if target == "预设编队":
            return True
        if target == "队伍1":
            return scroll_pos["index"] == 1
        if target == "确认" and kwargs.get("crop") == (0.48, 0.56, 0.28, 0.22):
            return True
        return False

    def fake_find(target, kind, *args, **kwargs):
        return target in ("取消", "确认") and kwargs.get("crop") in (
            (0.24, 0.56, 0.28, 0.22),
            (0.48, 0.56, 0.28, 0.22),
        )

    challenge.automation.click_element.side_effect = fake_click
    challenge.automation.find_element.side_effect = fake_find
    challenge.automation.screenshot = None

    preset = PresetTeam("队伍1", [["", 0], ["", 1], ["", 0], ["Acheron", -1]])
    assert owner.select_characters(preset, "./assets/images/forgottenhall/team1.png") is True
    assert any(target == "预设编队" for target, _, _ in clicked)
    assert any(target == "队伍1" for target, _, _ in clicked)
    assert any(target == "确认" and crop == (0.48, 0.56, 0.28, 0.22) for target, _, crop in clicked)
    assert len(drags) > 0

    # 验证 4 号位秘技/开怪按键索引未被压缩
    owner.use_technique_and_attack_monster(preset)
    pressed = [c.args[0] for c in challenge.automation.press_key.call_args_list]
    assert pressed == ["w", "2", "e", "4", "e"]


def test_select_preset_team_never_clicks_bottom_right_confirm_without_cancel(challenge, monkeypatch):
    owner = challenge.instance
    base_globals = owner.select_preset_team.__func__.__globals__
    monkeypatch.setitem(base_globals, "time", SimpleNamespace(sleep=Mock()))

    clicked_targets = []
    def fake_click(target, kind, *args, **kwargs):
        clicked_targets.append((target, kwargs.get("crop")))
        return target in ("预设编队", "队伍1")

    # 仅存在确认而没有居中取消按钮（例如普通页面元素）
    challenge.automation.click_element.side_effect = fake_click
    challenge.automation.find_element.side_effect = lambda target, *a, **kw: target == "确认"

    assert owner.select_preset_team("队伍1", None, switch_team=False) is True
    assert all(target != "确认" for target, _ in clicked_targets)


def test_select_preset_team_fails_after_finite_scrolls_when_missing(challenge, monkeypatch):
    owner = challenge.instance
    base_globals = owner.select_preset_team.__func__.__globals__
    monkeypatch.setitem(base_globals, "time", SimpleNamespace(sleep=Mock()))
    drag_mock = Mock(return_value=True)
    monkeypatch.setitem(base_globals, "drag_list", drag_mock)
    challenge.automation.screenshot = None
    challenge.automation.ocr_result = []
    challenge.automation.click_element.side_effect = lambda target, *a, **kw: target == "预设编队"

    assert owner.select_preset_team("不存在的编队", None, switch_team=False) is False
    assert drag_mock.call_count == 16  # 向下 8 次 + 向上 8 次有限上限


def test_select_preset_team_reuses_sync_name_normalization_for_punctuation_and_middle_dot(challenge, monkeypatch):
    owner = challenge.instance
    base_globals = owner.select_preset_team.__func__.__globals__
    monkeypatch.setitem(base_globals, "time", SimpleNamespace(sleep=Mock()))

    box_punct = ((20, 120), (180, 120), (180, 150), (20, 150))
    box_dot = ((20, 220), (180, 220), (180, 250), (20, 250))
    box_other = ((20, 320), (180, 320), (180, 350), (20, 350))

    challenge.automation.screenshot = None
    challenge.automation.find_element.return_value = False
    challenge.automation.click_element_with_pos.reset_mock()
    clicked_targets = []

    def fake_click(target, *a, **kw):
        clicked_targets.append(target)
        if target in ("预设编队", "黄泉队！", "阮?梅队"):
            challenge.automation.last_click_status = "clicked"
            return True
        # 精确匹配未命中（not_found）时，使用识别到的原始文本重新走带新帧核验的 click_element
        challenge.automation.last_click_status = "not_found"
        challenge.automation.ocr_result = [
            (box_other, ("黄泉队2", 0.99)),
            (box_punct, ("黄泉队！", 0.98)),
            (box_dot, ("阮?梅队", 0.97)),
        ]
        return False

    challenge.automation.click_element.side_effect = fake_click

    assert owner.select_preset_team("黄泉队", None, switch_team=False) is True
    assert "黄泉队！" in clicked_targets
    challenge.automation.click_element_with_pos.assert_not_called()

    clicked_targets.clear()
    assert owner.select_preset_team("阮·梅队", None, switch_team=False) is True
    assert "阮?梅队" in clicked_targets
    challenge.automation.click_element_with_pos.assert_not_called()


def test_click_preset_name_does_not_click_old_coordinates_on_stale_screenshot(challenge):
    owner = challenge.instance
    box_stale = ((20, 120), (180, 120), (180, 150), (20, 150))
    challenge.automation.click_element_with_pos.reset_mock()
    calls = []

    def fake_stale_click(target, *a, **kw):
        calls.append(target)
        challenge.automation.last_click_status = "stale_screenshot"
        challenge.automation.ocr_result = [(box_stale, ("黄泉队！", 0.99))]
        return False

    challenge.automation.click_element.side_effect = fake_stale_click
    assert owner._click_preset_name("黄泉队", (0, 0, 1, 1)) is False
    assert calls == ["黄泉队"]
    challenge.automation.click_element_with_pos.assert_not_called()


def test_stellar_preset_mode_accepts_preset_tab_on_subsequent_nodes_and_validates(stellar, monkeypatch):
    runner = stellar.runner
    owner = runner.challenge
    owner.name = "末日幻影"
    owner.team1 = PresetTeam("队伍1", [["Acheron", -1]])
    owner.team2 = PresetTeam("队伍2", [["Firefly", -1]])
    runner.team3 = PresetTeam("队伍3", [["", 1], ["", -1]])
    runner.validate_teams()

    # 模拟节点 1 之后左侧停留在「预设编队」标签页而非「角色列表」
    stellar.auto.find_element.side_effect = lambda target, *a, **kw: (
        target in ("预设编队", "星启模式") or (isinstance(target, list) and "预设编队" in target)
    )
    stellar.auto.click_element.side_effect = None
    stellar.auto.click_element.return_value = True
    monkeypatch.setattr(runner, "_window_region", lambda: (0, 0, 1920, 1080))
    stellar.auto.click_element_with_pos.return_value = True
    select_mock = Mock(return_value=True)
    monkeypatch.setattr(stellar.globals["BaseChallenge"], "select_characters", select_mock)
    owner.select_buff_effect = Mock(return_value=True)

    assert runner._apocalyptic_team_screen() is True
    runner._prepare_teams()
    assert select_mock.call_count == 3


def test_regular_mode_validates_missing_preset_before_game_actions(stellar):
    runner = stellar.runner
    runner.enabled = False
    runner.challenge.team1 = PresetTeam("队伍1", [["Acheron", -1]])
    runner.challenge.team2 = build_preset_team([], "未录入编队")
    with pytest.raises(ValueError, match="不存在"):
        runner.validate_teams()
    stellar.auto.find_element.assert_not_called()
    stellar.auto.click_element.assert_not_called()


def test_challenge_run_propagates_soft_failure_and_keeps_full_star_skip_as_success(stellar):
    owner = stellar.runner.challenge
    owner.stellar.enabled = False
    owner.stellar.ensure_mode = Mock()
    owner.collect_rewards = Mock()

    # 1) prepare() 识别入口失败 -> 返回 False
    owner.prepare = Mock(return_value=False)
    assert owner.run() is False

    # 2) prepare() 判定已满星未刷新（设置 _prepare_skipped=True 后返回 False）-> 返回 True
    def skip_full_star():
        owner._prepare_skipped = True
        return False

    owner.prepare = Mock(side_effect=skip_full_star)
    assert owner.run() is True

    # 3) start_challenges() 返回 False -> 仍收尾领奖，但 run() 返回 False
    owner.prepare = Mock(return_value=True)
    owner.start_challenges = Mock(return_value=False)
    owner.collect_rewards.reset_mock()
    assert owner.run() is False
    owner.collect_rewards.assert_called_once()

    # 4) start_challenges() 返回 True -> 返回 True
    owner.start_challenges = Mock(return_value=True)
    assert owner.run() is True

    # 5) 星启模式 run_selected_levels() 返回 False -> 返回 False
    owner.stellar.enabled = True
    owner.stellar.run_selected_levels = Mock(return_value=False)
    assert owner.run() is False
    owner.stellar.run_selected_levels = Mock(return_value=None)
    assert owner.run() is True
