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
    auto.find_element.side_effect = lambda text, *args, **kwargs: (
        text == "快速刷取" or (isinstance(text, (tuple, list)) and "快速刷取" in text)
    )
    monkeypatch.setattr(character_level, "auto", auto)
    monkeypatch.setattr(character_level, "time", SimpleNamespace(sleep=Mock()))

    result = character_level.upgrade_selected_character_level(target_level=80)
    assert result["stopped_reason"] == "insufficient_materials"
    assert result["ascensions"] == 0
    assert auto.find_element.call_count == 1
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


def test_basic_skill_with_eidolon_cap_seven_is_not_upgraded_past_six(monkeypatch):
    auto = Mock()
    auto.screenshot_pos = (280, 120, 1000, 800)
    auto.ocr_result = [
        (((100, 200), (140, 200), (140, 220), (100, 220)), ("6/7", 0.99)),
    ]
    monkeypatch.setattr(character_traces, "auto", auto)
    skills = [{"type": "普攻", "level": 6, "max_level": 7}]
    assert character_traces._needs_trace_upgrade({"skills": skills}, target_basic=6, target_main=10) is False
    assert character_traces._find_unmaxed_trace_nodes(target_basic=6, target_main=10, char_skills=skills) == []


def test_cultivate_cli_is_in_exclusive_actions_and_reports_failures(monkeypatch):
    import ast
    from pathlib import Path
    import tasks.cultivation as cult_mod

    main_src = Path("main.py").read_text(encoding="utf-8")
    tree = ast.parse(main_src)
    found_exclusive = False
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name) and t.id == "EXCLUSIVE_ACTIONS":
                    found_exclusive = '"cultivate"' in ast.get_source_segment(main_src, node) or "'cultivate'" in ast.get_source_segment(main_src, node)
    assert found_exclusive is True

    monkeypatch.setattr(cult_mod.Cultivation, "run", staticmethod(lambda only=None: {"plan": None}))
    assert cult_mod.run(only="plan") is False

    monkeypatch.setattr(cult_mod.Cultivation, "run", staticmethod(lambda only=None: {"level": {"error": "boom"}}))
    assert cult_mod.run(only="level") is False

    monkeypatch.setattr(cult_mod.Cultivation, "run", staticmethod(lambda only=None: {"equip": [{"name": "流萤", "equipped": False, "reason": "equip_not_confirmed"}]}))
    assert cult_mod.run(only="equip") is False

    monkeypatch.setattr(cult_mod.Cultivation, "run", staticmethod(lambda only=None: {"relic": {"scanned": 1, "enhanced_steps": 1, "stopped_loss": 0, "unverified_ocr_stops": 1}}))
    assert cult_mod.run(only="relic") is False


def test_character_identity_matches_real_export_and_distinguishes_trailblazer():
    # 真实导出含 element，而 finish_summary() 不含 element，二者身份键必须一致
    exported_ff = {"name": "流萤", "is_trailblazer": False, "path": "毁灭", "element": "火"}
    live_summary_ff = {"name": "流萤", "is_trailblazer": False, "path": "毁灭", "switchable": False}
    live_summary_tb = {"name": "流萤", "is_trailblazer": True, "path": "毁灭", "switchable": True}
    assert character_level._character_identity(exported_ff) == character_level._character_identity(live_summary_ff)
    assert character_level._character_identity(exported_ff) != character_level._character_identity(live_summary_tb)

    # 通过 iter_matching_characters 端到端验证：先遇到同昵称开拓者跳过，再遇到真实流萤成功匹配
    reader = Mock()
    reader.avatar_slots.return_value = [100, 200]
    reader.next_avatars.return_value = False
    reader.finish_summary.side_effect = [live_summary_tb, live_summary_ff]
    matched = list(character_level.iter_matching_characters(reader, [exported_ff]))
    assert len(matched) == 1
    assert matched[0][0] == "流萤"
    assert matched[0][1]["is_trailblazer"] is False


def test_energy_regen_rope_preserves_all_four_substats():
    rope_lines = [
        "生命的翁瓦克",
        "+6",
        "能量恢复效率 10.6%",
        "暴击率 5.8%",
        "暴击伤害 11.7%",
        "速度 4",
        "效果抵抗 3.4%",
    ]
    res = relic_enhance.score_relic_substats(rope_lines)
    assert res["level"] == 6
    assert len(res["substats"]) == 4
    assert res["good_substats"] == 3


def test_relic_empty_ocr_returns_none_level():
    res = relic_enhance.score_relic_substats([])
    assert res["level"] is None
    assert res["has_ocr"] is False


def test_unified_pass_grabs_full_frame_before_tab_switch_and_isolates_recoverable_errors(monkeypatch):
    import tasks.cultivation as cult_mod

    events: list[str] = []

    class FakeReader:
        def __init__(self):
            self.tab = "detail"

        def grab(self):
            events.append("grab")

        def open_traces(self):
            events.append("open_traces")
            raise RuntimeError("行迹页内容未稳定")

        def open_tab(self, tab):
            events.append(f"open_tab:{tab}")
            self.tab = tab

        def close(self):
            pass

    char_a = {
        "name": "流萤",
        "path": "毁灭",
        "is_trailblazer": False,
        "level": 60,
        "skills": [{"type": "战技", "level": 6, "max_level": 10}],
        "relics": {"pieces": []},
    }
    char_b = {
        "name": "阮·梅",
        "path": "同谐",
        "is_trailblazer": False,
        "level": 80,
        "skills": [{"type": "战技", "level": 10, "max_level": 10}],
        "relics": {"pieces": []},
    }

    monkeypatch.setattr(cult_mod.screen, "change_to", lambda *a, **kw: None)
    monkeypatch.setattr(cult_mod, "_is_on_detail_tab", lambda: False)
    monkeypatch.setattr(
        cult_mod,
        "iter_matching_characters",
        lambda reader, targets: [
            ("流萤", {"name": "流萤", "path": "毁灭", "is_trailblazer": False}),
            ("阮·梅", {"name": "阮·梅", "path": "同谐", "is_trailblazer": False}),
        ],
    )
    monkeypatch.setattr(
        cult_mod,
        "upgrade_selected_character_level",
        lambda target_level=80: (events.append("level"), {"upgrades": 1, "ascensions": 0, "stopped_reason": "reached_target"})[1],
    )
    monkeypatch.setattr(
        cult_mod,
        "smart_equip_selected_character",
        lambda: (events.append("equip"), {"equipped": True, "reason": "ok"})[1],
    )

    out = cult_mod._run_unified_character_pass(
        [char_a, char_b],
        run_level=True,
        run_traces=True,
        run_equip=True,
        target_level=80,
        target_basic=6,
        target_main=10,
        max_characters=5,
        reader=FakeReader(),
    )

    # 1. 升级结束后必须先 grab() 恢复全屏帧，再切到行迹页
    assert events.index("level") < events.index("grab") < events.index("open_traces")
    # 2. 流萤的行迹可恢复异常不丢弃已完成的升级结果，且恢复详情页后继续完成流萤与阮·梅的智能装配
    assert out["level"] == [{"upgrades": 1, "ascensions": 0, "stopped_reason": "reached_target", "name": "流萤", "found": True}]
    assert len(out["traces"]) == 1 and "error" in out["traces"][0]
    assert [item["name"] for item in out["equip"]] == ["流萤", "阮·梅"]
    assert cult_mod._made_character_progress(out) is True
    # 3. 存在子项错误时 run() 仍保守返回 False
    monkeypatch.setattr(cult_mod.Cultivation, "run", staticmethod(lambda only=None: out))
    assert cult_mod.run() is False


def test_detail_ocr_miss_retries_without_reclicking_detail_tab(monkeypatch):
    # 模拟真实 Reader：已在 detail 页时，若 tab 被清空后再 open_tab("detail") 会因标题无变化而抛错
    class StrictDetailReader:
        def __init__(self):
            self.tab = "detail"
            self.grabs = 0
            self.detail_clicks = 0
            self.idx = -1

        def reset(self):
            self.tab = "detail"

        def avatar_slots(self):
            return [100, 200]

        def next_avatars(self):
            return False

        def grab(self):
            self.grabs += 1

        def select_avatar(self, x, required=False):
            self.idx = 0 if x == 100 else 1

        def open_tab(self, tab):
            if self.tab != tab:
                if tab == "detail":
                    self.detail_clicks += 1
                    raise RuntimeError("切换到详情页：界面没有响应或未稳定")
                self.tab = tab

        def begin_summary(self):
            return self.idx

        def finish_summary(self, pending):
            if pending == 0:
                raise ValueError("详情页 OCR 漏读等级")
            return {"name": "流萤", "path": "毁灭", "is_trailblazer": False, "switchable": False}

    monkeypatch.setattr(character_level, "_is_on_detail_tab", lambda: True)
    reader = StrictDetailReader()
    target = {"name": "流萤", "path": "毁灭", "is_trailblazer": False}
    matched = list(character_level.iter_matching_characters(reader, [target]))
    assert len(matched) == 1
    assert matched[0][0] == "流萤"
    assert reader.detail_clicks == 0
    assert reader.tab == "detail"
    assert reader.grabs >= 1


def test_post_level_grab_error_preserves_progress_and_marks_failure(monkeypatch):
    import tasks.cultivation as cult_mod

    class GrabFailReader:
        def __init__(self):
            self.tab = "detail"
            self.grab_calls = 0

        def grab(self):
            self.grab_calls += 1
            if self.grab_calls == 1:
                raise RuntimeError("截图超时")

        def open_tab(self, tab):
            self.tab = tab

        def close(self):
            pass

    char_a = {
        "name": "流萤",
        "path": "毁灭",
        "is_trailblazer": False,
        "level": 60,
        "skills": [{"type": "战技", "level": 10, "max_level": 10}],
        "relics": {"pieces": [{"level": 15}] * 6},
    }

    monkeypatch.setattr(cult_mod.screen, "change_to", lambda *a, **kw: None)
    monkeypatch.setattr(cult_mod, "_is_on_detail_tab", lambda: True)
    monkeypatch.setattr(
        cult_mod,
        "iter_matching_characters",
        lambda reader, targets: [("流萤", {"name": "流萤", "path": "毁灭", "is_trailblazer": False})],
    )
    monkeypatch.setattr(
        cult_mod,
        "upgrade_selected_character_level",
        lambda target_level=80: {"upgrades": 2, "ascensions": 0, "stopped_reason": "reached_target"},
    )

    out = cult_mod._run_unified_character_pass(
        [char_a],
        run_level=True,
        run_traces=False,
        run_equip=False,
        target_level=80,
        target_basic=6,
        target_main=10,
        max_characters=5,
        reader=GrabFailReader(),
    )

    assert out["level"] == [{"upgrades": 2, "ascensions": 0, "stopped_reason": "reached_target", "name": "流萤", "found": True}]
    assert cult_mod._made_character_progress(out) is True
    assert out.get("_errors")
    monkeypatch.setattr(cult_mod.Cultivation, "run", staticmethod(lambda only=None: out))
    assert cult_mod.run() is False


def test_trailblazer_nicknamed_march7th_uses_intro_before_name_heuristic(monkeypatch):
    import tasks.cultivation as cult_mod

    target_m7 = {"name": "三月七", "path": "存护", "is_trailblazer": False}

    # 1) 存护开拓者昵称为「三月七」且头像未识别（is_trailblazer=None）：先调用 read_trailblazer_intro() 确认为开拓者，不误选
    reader1 = Mock()
    reader1.avatar_slots.return_value = [100]
    reader1.next_avatars.return_value = False
    reader1.finish_summary.return_value = {
        "name": "三月七",
        "path": "存护",
        "switchable": True,
        "is_trailblazer": None,
    }
    reader1.read_trailblazer_intro.return_value = True
    assert list(character_level.iter_matching_characters(reader1, [target_m7])) == []
    reader1.read_trailblazer_intro.assert_called_once()

    # 2) 若简介页也未读到（None），因可切换且名字在 SWITCHABLE_CHARACTERS 中，仍保守跳过不误选
    reader2 = Mock()
    reader2.avatar_slots.return_value = [100]
    reader2.next_avatars.return_value = False
    reader2.finish_summary.return_value = {
        "name": "三月七",
        "path": "存护",
        "switchable": True,
        "is_trailblazer": None,
    }
    reader2.read_trailblazer_intro.return_value = None
    assert list(character_level.iter_matching_characters(reader2, [target_m7])) == []
    reader2.read_trailblazer_intro.assert_called_once()

    # 3) entry_not_found 在 CLI run() 中判定为未完成（False）
    monkeypatch.setattr(
        cult_mod.Cultivation,
        "run",
        staticmethod(lambda only=None: {"equip": [{"name": "三月七", "equipped": False, "reason": "entry_not_found"}]}),
    )
    assert cult_mod.run(only="equip") is False

    # 4) 仅识得开拓者简介首句（缺少「星核带来的危机」）时返回 None，不得误判为非开拓者三月七
    from tasks.character_export.parser import Line

    partial_tb_lines = [Line("角色简介", 1538, 394), Line("登上星穹列车的少女。", 1605, 430)]
    assert character_level._parse_trailblazer_intro_strict(partial_tb_lines) is None

    # 真实三月七简介无开拓者关键句，仍返回 False
    real_m7_lines = [Line("角色简介", 1538, 394), Line("精灵古怪的少女，随身携带着照相机。", 1605, 430)]
    assert character_level._parse_trailblazer_intro_strict(real_m7_lines) is False

    # 5) 可切换命途且昵称「流萤」不在 SWITCHABLE_CHARACTERS 中，即便简介页返回 False 也不得误匹配为普通流萤
    reader3 = Mock()
    reader3.avatar_slots.return_value = [100]
    reader3.next_avatars.return_value = False
    reader3.finish_summary.return_value = {
        "name": "流萤",
        "path": "毁灭",
        "switchable": True,
        "is_trailblazer": None,
    }
    reader3.read_trailblazer_intro.return_value = False
    target_ff = {"name": "流萤", "path": "毁灭", "is_trailblazer": False}
    assert list(character_level.iter_matching_characters(reader3, [target_ff])) == []


def test_smart_equip_rejects_unreadable_post_confirm_frame(monkeypatch):
    from tasks.cultivation import relic_equip

    monkeypatch.setattr(relic_equip.time, "sleep", lambda *a: None)
    monkeypatch.setattr(relic_equip.auto, "click_element", lambda *a, **kw: True)
    monkeypatch.setattr(relic_equip.auto, "take_screenshot", lambda *a, **kw: None)
    monkeypatch.setattr(relic_equip.auto, "perform_ocr", lambda *a, **kw: None)
    monkeypatch.setattr(relic_equip.auto, "press_key", lambda *a, **kw: True)
    monkeypatch.setattr(relic_equip.auto, "ocr_result", [(None, ("确认装配推荐遗器方案", 0.99))], raising=False)
    # 1) 确认弹窗点击后，画面 OCR 全部读空：不得把 still_waiting=False 误判为已装配成功
    monkeypatch.setattr(relic_equip.auto, "find_element", lambda *a, **kw: None)

    res = relic_equip.smart_equip_selected_character()
    assert res == {"equipped": False, "reason": "equip_not_confirmed"}

    # 2) 点击确认按钮本身失败（返回 False）：即便预览区仍可读「方案」，也不得判成功
    monkeypatch.setattr(
        relic_equip.auto,
        "click_element",
        lambda target, *a, **kw: target != "确认",
    )
    monkeypatch.setattr(
        relic_equip.auto,
        "find_element",
        lambda target, *a, **kw: True if isinstance(target, tuple) and "方案" in target else None,
    )
    res_click_fail = relic_equip.smart_equip_selected_character()
    assert res_click_fail == {"equipped": False, "reason": "equip_not_confirmed"}

    # 3) 点击确认后弹窗仍未关闭（「取消」按钮仍在画面上）：不得把未关闭弹窗视为装配成功
    monkeypatch.setattr(relic_equip.auto, "click_element", lambda *a, **kw: True)
    monkeypatch.setattr(
        relic_equip.auto,
        "find_element",
        lambda target, *a, **kw: True if (target == "取消" or (isinstance(target, tuple) and "方案" in target)) else None,
    )
    res_still_open = relic_equip.smart_equip_selected_character()
    assert res_still_open == {"equipped": False, "reason": "equip_not_confirmed"}


def test_ascend_material_synthesis_and_smart_equip_apply_plan(monkeypatch):
    from tasks.cultivation import relic_equip

    # 1) 晋阶界面缺材料时显示「材料合成」按钮，应识别为 insufficient_materials 而非未确认失败
    monkeypatch.setattr(character_level.time, "sleep", lambda *a: None)
    monkeypatch.setattr(character_level, "_read_current_level_pair", lambda: (60, 60))
    monkeypatch.setattr(character_level.auto, "click_element", lambda target, *a, **kw: target == "晋阶")
    monkeypatch.setattr(
        character_level.auto,
        "find_element",
        lambda target, *a, **kw: target == "材料合成" or (isinstance(target, (tuple, list)) and "材料合成" in target),
    )
    monkeypatch.setattr(character_level.auto, "press_key", lambda *a, **kw: True)
    res_lv = character_level.upgrade_selected_character_level(target_level=80, max_steps=2)
    assert res_lv["stopped_reason"] == "insufficient_materials"

    # 2) 官方智能装配「高使用率方案」页按钮为「应用方案」，确认弹窗后正向识别完成
    monkeypatch.setattr(relic_equip.time, "sleep", lambda *a: None)
    clicked_targets = []

    def _click(target, *a, **kw):
        clicked_targets.append(target)
        return True

    monkeypatch.setattr(relic_equip.auto, "click_element", _click)
    monkeypatch.setattr(relic_equip.auto, "take_screenshot", lambda *a, **kw: None)
    monkeypatch.setattr(relic_equip.auto, "perform_ocr", lambda *a, **kw: None)
    monkeypatch.setattr(relic_equip.auto, "press_key", lambda *a, **kw: True)
    monkeypatch.setattr(relic_equip.auto, "ocr_result", [(None, ("遗器替换 确认 替换方案", 0.99))], raising=False)
    monkeypatch.setattr(
        relic_equip.auto,
        "find_element",
        lambda target, *a, **kw: True if isinstance(target, tuple) and "方案" in target else None,
    )
    res_eq = relic_equip.smart_equip_selected_character()
    assert res_eq == {"equipped": True, "reason": "ok"}
    assert any(isinstance(t, tuple) and "应用方案" in t for t in clicked_targets)
