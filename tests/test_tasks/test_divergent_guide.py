"""局内攻略只在新开局应用一次；两种编队选项不能互相兜底。"""

from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from tasks.weekly import divergent_guide as guide
from tasks.weekly import divergent_universe as task


@pytest.mark.parametrize("text, expected", [
    ("363", 363), ("16.2K", 16200), ("3.6k", 3600), ("１.２ 万", 12000),
    ("1,234", 1234), ("0", 0), ("", None), ("1.2", None), ("1..3K", None), ("推荐1", None),
])
def test_favorite_counts(text, expected):
    assert guide.parse_favorites(text) == expected


def test_read_only_four_complete_rows(monkeypatch):
    from module.ocr import ocr

    frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
    for y, count in zip([227, 416, 605, 793, 982], [3, 16, 4, 8, 88]):
        frame[y, 1780] = count

    def recognize(region, *, recognition_only):
        assert recognition_only
        return [(None, (str(region.max()), 1))]

    monkeypatch.setattr(ocr, "recognize_multi_lines", recognize)
    assert guide.read_favorites(frame) == [3, 16, 4, 8]


@pytest.fixture
def game(monkeypatch):
    auto = Mock()
    clock = SimpleNamespace(sleep=Mock(), monotonic=Mock(side_effect=[0, 7201]))
    monkeypatch.setattr(guide, "time", clock)
    monkeypatch.setattr(task, "time", clock)
    monkeypatch.setattr(task, "auto", auto)
    monkeypatch.setattr(task, "cfg", SimpleNamespace(divergent_guide_enable=True, divergent_guide_use_team=True))
    return task.DivergentUniverse(), auto


@pytest.mark.parametrize("use_team, label, center", [(True, "使用此队", 480), (False, "不更换编队", 350)])
def test_apply_once_and_return_to_equation(game, monkeypatch, use_team, label, center):
    obj, auto = game
    obj._guide_pending = True
    task.cfg.divergent_guide_use_team = use_team
    monkeypatch.setattr(guide, "read_favorites", Mock(return_value=[363, 16200, 16200, 800]))
    auto.find_element.side_effect = [True, True, True, False, False, True, True]
    # 进入攻略、快速应用、编队选择，之后两次方程都沿用原有的未收集优先判断。
    obj.process_equation()
    obj.process_equation()
    entrance, apply, team, *rest = auto.click_element.call_args_list
    assert entrance.args[1] == "crop"
    assert apply.args[0] == "快速应用" and round(apply.kwargs["crop"][1] * 1080) == 479
    assert team.args[0] == label
    _, y, _, h = team.kwargs["crop"]
    assert abs((y + h / 2) * 1080 - center) <= 2
    assert [call.args[0].split("/")[-1] for call in rest] == ["new_equation.png", "确认"] * 2
    auto.press_key.assert_called_once_with("esc")


def test_missing_count_skips_apply_and_exits_guide(game, monkeypatch):
    _, auto = game
    counts = Mock(return_value=[120, None, 500, 1000])
    monkeypatch.setattr(guide, "read_favorites", counts)
    auto.find_element.side_effect = [True, True, False, False, True, True]
    guide.apply_guide(auto, use_team=True)
    assert counts.call_count == 3
    assert auto.click_element.call_count == 1
    auto.press_key.assert_called_once_with("esc")


@pytest.mark.parametrize("use_team", [True, False])
def test_missing_team_button_exits_without_clicking_other_row(game, monkeypatch, use_team):
    _, auto = game
    monkeypatch.setattr(guide, "read_favorites", Mock(return_value=[0, 12, 8, 90]))
    auto.click_element.side_effect = [True, True, False]
    auto.find_element.side_effect = [True, True, True, False, True, False, False, True, True]
    guide.apply_guide(auto, use_team=use_team)
    assert auto.click_element.call_args.args[0] == ("使用此队" if use_team else "不更换编队")
    assert auto.press_key.call_count == 2


def test_no_entrance_stays_on_equation_without_pressing_escape(game):
    _, auto = game
    auto.find_element.side_effect = [False, True]
    guide.apply_guide(auto, use_team=True)
    auto.press_key.assert_not_called()
    auto.click_element.assert_not_called()


def test_unknown_screen_after_guide_stops_before_equation_click(game):
    obj, auto = game
    obj._guide_pending = True
    auto.find_element.return_value = False
    with pytest.raises(RuntimeError, match="返回选择方程"):
        obj.process_equation()
    assert not obj._guide_pending
    auto.press_key.assert_not_called()
    auto.click_element.assert_not_called()


@pytest.mark.parametrize("new_run, enabled, pending", [(True, True, True), (True, False, False), (False, True, False)])
def test_only_new_runs_enable_guide(game, new_run, enabled, pending):
    obj, _ = game
    obj._guide_pending = True
    task.cfg.divergent_guide_enable = enabled
    obj.start_war = Mock(return_value=True)
    if new_run:
        assert not obj.run("normal")
    else:
        assert not obj.loop()
    assert obj._guide_pending is pending


def test_reaching_a_stage_cancels_a_missed_opening_guide(game):
    obj, auto = game
    obj._guide_pending = True
    obj.process_battle_stage = Mock()
    auto.find_element.side_effect = [True, False]
    auto.get_single_line_text.return_value = "（1/13）第一位面-战斗"
    obj.check_stage()
    obj.process_battle_stage.assert_called_once()
    assert not obj._guide_pending
