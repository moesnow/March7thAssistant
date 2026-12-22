"""总览「调整顺序」的草稿：只有保存写入设置，和默认顺序相同时存空列表。"""
import pytest

from module.overview import order as od, plan
from tests.test_module.test_overview_shortcuts import Config


def test_daily_stays_after_preparation_and_suspended_step_keeps_its_place():
    cfg = Config()
    editor = od.OrderEditor(cfg)
    assert "lc3" not in editor.items and editor.is_default()
    assert not editor.can_move(editor.items.index("prepare"), -1)
    assert not editor.can_move(editor.items.index("daily"), 1)
    while editor.can_move(editor.items.index("daily"), -1):
        editor.move(editor.items.index("daily"), -1)
    assert editor.items[:2] == ["prepare", "daily"] and not editor.can_move(0, 1)
    with pytest.raises(IndexError):
        editor.move(1, -1)
    assert cfg.writes == []
    editor.save()
    saved = cfg.values[plan.ORDER_KEY]
    assert saved[:2] == ["prepare", "daily"] and saved.index("lc3") == saved.index("apocalyptic") + 1
    assert plan.unit_order(cfg) == tuple(saved) and cfg.writes == [plan.ORDER_KEY]


def test_restoring_the_default_order_saves_an_empty_list():
    custom = ["prepare", "reward", "daily", *(key for key in plan.ORDER_UNITS if key not in ("prepare", "reward", "daily"))]
    cfg = Config(**{plan.ORDER_KEY: custom})
    editor = od.OrderEditor(cfg)
    assert not editor.is_default()
    editor.reset()
    assert editor.is_default()
    editor.save()
    assert cfg.values[plan.ORDER_KEY] == []


def test_changes_from_another_window_and_paused_writes_are_rejected():
    cfg = Config()
    editor, other = od.OrderEditor(cfg), od.OrderEditor(cfg)
    other.move(other.items.index("reward"), -1)
    other.save()
    editor.move(editor.items.index("fight"), -1)
    with pytest.raises(ValueError):
        editor.save()
    assert cfg.writes == [plan.ORDER_KEY]
    paused = Config()
    paused.writes_suspended = True
    with pytest.raises(ValueError):
        od.OrderEditor(paused).save()
    assert paused.writes == []
