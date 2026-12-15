"""角色自动升级/突破、行迹加点与遗器自动强化模块测试。"""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from tasks.cultivation import character_level, character_traces, relic_enhance


def test_score_relic_substats_identifies_good_and_bad_relics():
    good_lines = [
        "哀歌覆国的诗人",
        "+6",
        "生命值 352",
        "暴击率 6.4%",
        "暴击伤害 12.9%",
        "速度 4",
        "防御力 19",
    ]
    good = relic_enhance.score_relic_substats(good_lines)
    assert good["level"] == 6
    assert good["good_substats"] == 3
    assert good["weighted_score"] > 3.0

    bad_lines = [
        "哀歌覆国的诗人",
        "+6",
        "攻击力 352",
        "防御力 21",
        "生命值 42",
        "攻击力 19",
        "效果抵抗 3.4%",
    ]
    bad = relic_enhance.score_relic_substats(bad_lines)
    assert bad["level"] == 6
    assert bad["good_substats"] == 0


def test_upgrade_selected_character_level_stops_at_target(monkeypatch):
    auto = Mock()
    auto.ocr_result = [(((0, 0), (10, 0), (10, 10), (0, 10)), ("等级 80/80", 0.99))]
    monkeypatch.setattr(character_level, "auto", auto)
    monkeypatch.setattr(character_level, "time", SimpleNamespace(sleep=Mock()))

    result = character_level.upgrade_selected_character_level(target_level=80)
    assert result["stopped_reason"] == "reached_target"
    assert result["upgrades"] == 0
    assert result["ascensions"] == 0


def test_upgrade_selected_character_level_handles_insufficient_materials(monkeypatch):
    auto = Mock()
    auto.ocr_result = [(((0, 0), (10, 0), (10, 10), (0, 10)), ("等级 60/60", 0.99))]
    auto.click_element.side_effect = lambda text, *args, **kwargs: text == "晋阶"
    auto.find_element.side_effect = lambda text, *args, **kwargs: text == "材料不足"
    monkeypatch.setattr(character_level, "auto", auto)
    monkeypatch.setattr(character_level, "time", SimpleNamespace(sleep=Mock()))

    result = character_level.upgrade_selected_character_level(target_level=80)
    assert result["stopped_reason"] == "insufficient_materials"
    assert result["ascensions"] == 0
    auto.press_key.assert_called_with("esc")


def test_find_unmaxed_trace_nodes_prioritizes_main_skills(monkeypatch):
    auto = Mock()
    auto.screenshot_pos = (280, 120, 1000, 800)
    auto.ocr_result = [
        (((100, 200), (140, 200), (140, 220), (100, 220)), ("4/6", 0.99)),
        (((300, 200), (340, 200), (340, 220), (300, 220)), ("8/10", 0.99)),
        (((500, 200), (540, 200), (540, 220), (500, 220)), ("10/10", 0.99)),
    ]
    monkeypatch.setattr(character_traces, "auto", auto)

    nodes = character_traces._find_unmaxed_trace_nodes(target_basic=6, target_main=10)
    assert len(nodes) == 2
    # 高上限核心技能（8/10）排在普攻（4/6）之前
    assert nodes[0][1:] == (8, 10)
    assert nodes[1][1:] == (4, 6)
