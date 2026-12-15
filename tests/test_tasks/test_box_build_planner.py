"""全角色满级 + 满技能培养目标与材料计算测试。"""

import json
from datetime import datetime, timezone
from unittest.mock import Mock

from tasks.daily import box_build_planner as planner


def _char(name, path, level, max_level, skills, is_trailblazer=False):
    return {
        "name": name,
        "is_trailblazer": is_trailblazer,
        "path": path,
        "level": level,
        "max_level": max_level,
        "skills": skills,
    }


def test_maxed_character_requires_zero_materials():
    maxed = _char(
        "黄泉",
        "虚无",
        80,
        80,
        [
            {"type": "普攻", "level": 6},
            {"type": "战技", "level": 10},
            {"type": "终结技", "level": 10},
            {"type": "天赋", "level": 10},
        ],
    )
    report = planner.calculate_box_build_plan([maxed])
    assert report["unfinished_characters"] == 0
    assert report["power_plan"] == []
    assert report["summary"]["total_exp"] == 0
    assert report["summary"]["total_credits"] == 0
    assert report["summary"]["total_shadow_drops"] == 0
    assert report["summary"]["total_trace_green_equiv"] == 0


def test_unmaxed_characters_calculate_shadow_calyx_exp_and_credits():
    characters = [
        _char(
            "流萤",
            "毁灭",
            60,
            60,
            [
                {"type": "普攻", "level": 1},
                {"type": "战技", "level": 6},
                {"type": "终结技", "level": 6},
                {"type": "天赋", "level": 6},
            ],
        ),
        _char(
            "开拓者",
            "同谐",
            70,
            70,
            [
                {"type": "普攻", "level": 4},
                {"type": "战技", "level": 8},
                {"type": "终结技", "level": 8},
                {"type": "天赋", "level": 8},
            ],
            is_trailblazer=True,
        ),
    ]
    report = planner.calculate_box_build_plan(characters)
    assert report["unfinished_characters"] == 2
    assert report["summary"]["total_exp"] > 0
    assert report["summary"]["total_credits"] > 0
    # 流萤 60/60 -> 80 需要 20 + 35 = 55 个凝滞虚影掉落；开拓者不需要凝滞虚影
    assert report["summary"]["total_shadow_drops"] == 55
    assert report["summary"]["total_trace_green_equiv"] > 0
    assert report["summary"]["estimated_stamina"] > 0

    plan_types = [item[0] for item in report["power_plan"]]
    assert plan_types[0] == "凝滞虚影"
    assert ["凝滞虚影", "嗔怒之形", 11] in report["power_plan"]
    assert "拟造花萼（金）" in plan_types
    assert "拟造花萼（赤）" in plan_types


def test_sync_all_box_build_plan_writes_report_and_power_plan(tmp_path):
    export_file = tmp_path / "characters.json"
    report_file = tmp_path / "box_build_plan.json"
    export_file.write_text(
        json.dumps(
            {
                "exported_at": datetime.now(timezone.utc).isoformat(),
                "characters": [
                    _char(
                        "黄泉",
                        "虚无",
                        70,
                        70,
                        [
                            {"type": "普攻", "level": 5},
                            {"type": "战技", "level": 8},
                            {"type": "终结技", "level": 9},
                            {"type": "天赋", "level": 8},
                        ],
                    )
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    cfg = Mock()
    values = {
        "challenge_auto_team_auto_export_enable": False,
        "challenge_auto_team_refresh_days": 7,
        "build_target_all_box_target_level": 80,
        "build_target_all_box_basic_level": 6,
        "build_target_all_box_skill_level": 10,
        "build_target_all_box_include_bonus_traces": True,
        "build_target_all_box_sync_power_plan": True,
    }
    cfg.get_value.side_effect = lambda key, default=None: values.get(key, default)

    report = planner.sync_all_box_build_plan(
        cfg, export_path=export_file, report_path=report_file
    )
    assert report is not None
    assert report_file.is_file()
    cfg.set_value.assert_called_once_with("power_plan", report["power_plan"])
