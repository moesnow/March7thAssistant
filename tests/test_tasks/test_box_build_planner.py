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
    cfg.bound_account = None
    values = {
        "challenge_auto_team_auto_export_enable": False,
        "challenge_auto_team_refresh_days": 7,
        "build_target_all_box_target_level": 80,
        "build_target_all_box_basic_level": 6,
        "build_target_all_box_skill_level": 10,
        "build_target_all_box_include_bonus_traces": True,
        "build_target_all_box_sync_power_plan": False,
    }
    cfg.get_value.side_effect = lambda key, default=None: values.get(key, default)

    # 先以仅生成报告模式运行，不应写入 power_plan
    report = planner.sync_all_box_build_plan(
        cfg, export_path=export_file, report_path=report_file
    )
    assert report is not None
    assert report_file.is_file()
    cfg.set_value.assert_not_called()

    # 从仅生成报告切到开启同步后，首次同步同一快照必须生效
    values["build_target_all_box_sync_power_plan"] = True
    report2 = planner.sync_all_box_build_plan(
        cfg, export_path=export_file, report_path=report_file
    )
    cfg.set_value.assert_called_once_with("power_plan", report2["power_plan"])

    # 同一快照已应用过后再同步时不得覆盖已刷取递减的 power_plan
    cfg.set_value.reset_mock()
    planner.sync_all_box_build_plan(cfg, export_path=export_file, report_path=report_file)
    cfg.set_value.assert_not_called()


def test_four_star_ascension_calyx_and_weekly_boss_accuracy():
    # 加拉赫（4★ 丰饶）70 级晋阶需要 28 掉落与 128,000 信用点（而非 5★ 的 35 / 160,000）
    drops, credits = planner.estimate_ascension_cost(70, is_four_star=True, target_level=80)
    assert drops == 28
    assert credits == 128_000

    # 加拉赫（4★）战技 5->6 需 6 个蓝材 = 18 绿材等价量（而非 15）
    g_4star, _, _ = planner.estimate_skills_cost(
        [{"type": "战技", "level": 5}],
        target_basic_level=6,
        target_main_level=6,
        include_bonus_traces=False,
        is_four_star=True,
    )
    assert g_4star == 18

    # 流萤战技 9 -> 10 仅需 1 个周本材料，花萼映射到鳞渊境，且不把历战余响自动写入 power_plan
    firefly = _char(
        "流萤",
        "毁灭",
        80,
        80,
        [
            {"type": "普攻", "level": 6},
            {"type": "战技", "level": 9},
            {"type": "终结技", "level": 10},
            {"type": "天赋", "level": 10},
        ],
    )
    report = planner.calculate_box_build_plan([firefly], include_bonus_traces=False)
    assert report["summary"]["total_echo_drops"] == 1
    assert report["characters"][0]["calyx_instance"] == "鳞渊境"
    assert all(row[0] != "历战余响" for row in report["power_plan"])

    # 未映射的新角色在多花萼命途下不猜花萼，且空技能列表不按全 1 级瞎算
    unknown_char = _char("未知毁灭新角色", "毁灭", 70, 70, [])
    rep2 = planner.calculate_box_build_plan([unknown_char], include_bonus_traces=False)
    assert rep2["summary"]["total_trace_green_equiv"] == 0
    assert "未知毁灭新角色" in rep2["incomplete_characters"]


def test_incomplete_export_and_account_isolation(tmp_path, monkeypatch):
    bad_file = tmp_path / "characters.json"
    bad_file.write_text(
        json.dumps({"exported_at": datetime.now(timezone.utc).isoformat(), "complete": False, "characters": [_char("流萤", "毁灭", 60, 60, [{"type": "战技", "level": 6}])]}),
        encoding="utf-8",
    )
    cfg = Mock()
    cfg.bound_account = None
    cfg.get_value.side_effect = lambda key, default=None: {"challenge_auto_team_auto_export_enable": False}.get(key, default)
    assert planner.load_exported_characters(cfg, export_path=bad_file) == []

    # 真实字符串属性 bound_account="10001" 可正常加载自己的完整面板，且与 10002 隔离
    monkeypatch.setattr(planner.paths, "characters_path", lambda: str(tmp_path / "characters.json"))
    acct_a = tmp_path / "characters.10001.json"
    acct_a.write_text(
        json.dumps({
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "complete": True,
            "account_uid": "10001",
            "characters": [_char("流萤", "毁灭", 60, 60, [{"type": "战技", "level": 6}])],
        }),
        encoding="utf-8",
    )
    cfg_a = Mock()
    cfg_a.bound_account = "10001"
    cfg_a.get_value.side_effect = lambda key, default=None: {"challenge_auto_team_auto_export_enable": False}.get(key, default)
    assert len(planner.load_exported_characters(cfg_a)) == 1

    cfg_b = Mock()
    cfg_b.bound_account = "10002"
    cfg_b.get_value.side_effect = lambda key, default=None: {"challenge_auto_team_auto_export_enable": False}.get(key, default)
    assert planner.load_exported_characters(cfg_b) == []

    # 多账号共享体力计划（plan="shared"）只生成个人报告，不写入共享 power_plan 避免串号
    from types import SimpleNamespace
    cfg_shared = Mock()
    cfg_shared.bound_account = "10001"
    cfg_shared._account_layer = SimpleNamespace(row={"plan": "shared"})
    cfg_shared.get_value.side_effect = lambda key, default=None: {
        "challenge_auto_team_auto_export_enable": False,
        "build_target_all_box_sync_power_plan": True,
    }.get(key, default)
    rep_shared = planner.sync_all_box_build_plan(cfg_shared, report_path=tmp_path / "plan.10001.json")
    assert rep_shared is not None
    cfg_shared.set_value.assert_not_called()


def test_box_build_meta_remote_update_and_stale_invalidation(tmp_path):
    cache_file = tmp_path / "box_build_meta.json"
    bundled = json.loads(planner.BUNDLED_BUILD_META_PATH.read_text(encoding="utf-8"))
    remote = dict(bundled)
    remote["updated_at"] = "2099-01-01"
    remote["character_calyx_map"] = dict(bundled["character_calyx_map"], **{"测试新角色": "鳞渊境"})

    cfg = Mock()
    cfg.bound_account = None
    cfg.get_value.side_effect = lambda k, d=None: {
        "build_target_all_box_meta_url": "https://example.invalid/box_build_meta.json",
        "build_target_all_box_meta_refresh_days": 7,
    }.get(k, d)
    loaded = planner.load_box_build_meta(cfg, cache_path=cache_file, fetcher=lambda url: remote)
    assert loaded["character_calyx_map"]["测试新角色"] == "鳞渊境"

    # 标记角色面板缓存待刷新后，下一次 load_exported_payload 会触发自动重新导出
    export_file = tmp_path / "characters.json"
    export_file.write_text(
        json.dumps({"exported_at": datetime.now(timezone.utc).isoformat(), "complete": True, "characters": [_char("流萤", "毁灭", 60, 60, [{"type": "战技", "level": 6}])]}),
        encoding="utf-8",
    )
    assert planner.mark_exported_characters_stale(cfg, export_path=export_file) is True
    exported = {"called": False}

    def _reexport():
        exported["called"] = True
        export_file.write_text(
            json.dumps({"exported_at": datetime.now(timezone.utc).isoformat(), "complete": True, "characters": [_char("流萤", "毁灭", 70, 70, [{"type": "战技", "level": 6}])]}),
            encoding="utf-8",
        )

    cfg_re = Mock()
    cfg_re.bound_account = None
    cfg_re.get_value.side_effect = lambda k, d=None: {"challenge_auto_team_auto_export_enable": True, "challenge_auto_team_refresh_days": 7}.get(k, d)
    chars = planner.load_exported_characters(cfg_re, export_path=export_file, exporter=_reexport)
    assert exported["called"] is True
    assert chars[0]["level"] == 70
