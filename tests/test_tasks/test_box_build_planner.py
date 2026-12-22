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


def test_power_plan_reconciles_by_effective_entries_not_just_timestamp(tmp_path, monkeypatch):
    export_file = tmp_path / "characters.json"
    report_file = tmp_path / "box_build_plan.json"
    chars = [
        _char(
            "流萤",
            "毁灭",
            80,
            80,
            [{"type": "普攻", "level": 6}, {"type": "战技", "level": 8}, {"type": "终结技", "level": 10}, {"type": "天赋", "level": 10}],
        ),
        _char(
            "未映射毁灭角色",
            "毁灭",
            80,
            80,
            [{"type": "普攻", "level": 6}, {"type": "战技", "level": 8}, {"type": "终结技", "level": 10}, {"type": "天赋", "level": 10}],
        ),
    ]
    ts1 = datetime.now(timezone.utc).isoformat()
    export_file.write_text(json.dumps({"exported_at": ts1, "complete": True, "characters": chars}), encoding="utf-8")

    bundled = json.loads(planner.BUNDLED_BUILD_META_PATH.read_text(encoding="utf-8"))
    meta_state = {"meta": dict(bundled)}
    monkeypatch.setattr(planner, "load_box_build_meta", lambda *a, **kw: meta_state["meta"])

    stored = {"power_plan": []}
    cfg = Mock()
    cfg.bound_account = None
    cfg.get_value.side_effect = lambda key, default=None: {
        "build_target_all_box_sync_power_plan": True,
        "build_target_all_box_include_bonus_traces": False,
        "power_plan": stored["power_plan"],
    }.get(key, default)
    cfg.set_value.side_effect = lambda key, val: stored.__setitem__(key, val)

    # 1. 首次同步写入鳞渊境计划
    rep1 = planner.sync_all_box_build_plan(cfg, export_path=export_file, report_path=report_file)
    assert rep1 is not None
    initial_runs = {row[1]: row[2] for row in stored["power_plan"]}
    assert "鳞渊境" in initial_runs and initial_runs["鳞渊境"] > 2

    # 模拟已刷完一部分：鳞渊境剩余 2 次
    stored["power_plan"] = [["拟造花萼（赤）", "鳞渊境", 2]]
    cfg.set_value.reset_mock()

    # 2. 仅装配触发重导导致 exported_at 变化，但有效材料计划未变：不得把鳞渊境回填
    export_file.write_text(
        json.dumps({"exported_at": "2099-02-02T00:00:00+00:00", "complete": True, "characters": chars}),
        encoding="utf-8",
    )
    planner.sync_all_box_build_plan(cfg, export_path=export_file, report_path=report_file)
    cfg.set_value.assert_not_called()
    assert stored["power_plan"] == [["拟造花萼（赤）", "鳞渊境", 2]]

    # 3. 同一 exported_at 下元数据热更新：为「未映射毁灭角色」补上另一毁灭花萼「收容舱段」
    updated_meta = dict(bundled)
    updated_meta["character_calyx_map"] = dict(bundled["character_calyx_map"], **{"未映射毁灭角色": "收容舱段"})
    meta_state["meta"] = updated_meta
    planner.sync_all_box_build_plan(cfg, export_path=export_file, report_path=report_file)
    by_name = {row[1]: row[2] for row in stored["power_plan"]}
    # 既有未变项保留已刷剩余进度（2 次），新增副本按新缺口加入
    assert by_name["鳞渊境"] == 2
    assert by_name["收容舱段"] > 0


def test_independent_account_reconcile_preserves_settled_remaining_runs(tmp_path, monkeypatch):
    from types import SimpleNamespace

    export_file = tmp_path / "characters.10001.json"
    report_file = tmp_path / "box_build_plan.10001.json"
    chars = [
        _char(
            "流萤",
            "毁灭",
            80,
            80,
            [{"type": "普攻", "level": 6}, {"type": "战技", "level": 8}, {"type": "终结技", "level": 10}, {"type": "天赋", "level": 10}],
        ),
        _char(
            "未映射毁灭角色",
            "毁灭",
            80,
            80,
            [{"type": "普攻", "level": 6}, {"type": "战技", "level": 8}, {"type": "终结技", "level": 10}, {"type": "天赋", "level": 10}],
        ),
    ]
    ts = datetime.now(timezone.utc).isoformat()
    export_file.write_text(
        json.dumps({"exported_at": ts, "complete": True, "account_uid": "10001", "characters": chars}),
        encoding="utf-8",
    )

    bundled = json.loads(planner.BUNDLED_BUILD_META_PATH.read_text(encoding="utf-8"))
    meta_state = {"meta": dict(bundled)}
    monkeypatch.setattr(planner, "load_box_build_meta", lambda *a, **kw: meta_state["meta"])

    # 模拟真实独立账号 Config：power_plan 保留 base，已刷进度另存在 power_progress（经 remaining_power_plan 读取）
    class IndependentAccountConfig:
        def __init__(self):
            self.bound_account = "10001"
            self._account_layer = SimpleNamespace(row={"plan": "independent"})
            self._base_plan = []
            self._progress = None

        def get_value(self, key, default=None):
            if key == "power_plan":
                return [list(row) for row in self._base_plan]
            return {
                "build_target_all_box_sync_power_plan": True,
                "build_target_all_box_include_bonus_traces": False,
            }.get(key, default)

        def set_value(self, key, value):
            if key == "power_plan":
                self._base_plan = [list(row) for row in value]

        def remaining_power_plan(self):
            if isinstance(self._progress, dict) and self._progress.get("base") == self._base_plan:
                return [list(row) for row in self._progress["remaining"]]
            return [list(row) for row in self._base_plan]

        def consume_power_plan(self, remaining, *, base):
            self._progress = {
                "base": [list(row) for row in base],
                "remaining": [list(row) for row in remaining],
            }

    cfg = IndependentAccountConfig()
    rep1 = planner.sync_all_box_build_plan(cfg, export_path=export_file, report_path=report_file)
    assert rep1 is not None
    orig_runs = {row[1]: row[2] for row in cfg.remaining_power_plan()}["鳞渊境"]
    assert orig_runs > 3

    # 模拟该独立账号已刷掉 3 次鳞渊境：get_value("power_plan") 仍是 orig_runs，但 remaining_power_plan() 少 3 次
    cfg.consume_power_plan([["拟造花萼（赤）", "鳞渊境", orig_runs - 3]], base=cfg.get_value("power_plan"))
    assert cfg.get_value("power_plan")[0][2] == orig_runs
    assert cfg.remaining_power_plan()[0][2] == orig_runs - 3

    # 元数据热更新新增另一项「收容舱段」：对账必须读取实际剩余次数（orig_runs - 3），不得回退到 orig_runs 导致超刷
    updated_meta = dict(bundled)
    updated_meta["character_calyx_map"] = dict(bundled["character_calyx_map"], **{"未映射毁灭角色": "收容舱段"})
    meta_state["meta"] = updated_meta
    planner.sync_all_box_build_plan(cfg, export_path=export_file, report_path=report_file)

    rem_after = {row[1]: row[2] for row in cfg.remaining_power_plan()}
    assert rem_after["鳞渊境"] == orig_runs - 3
    assert rem_after["收容舱段"] > 0


def test_independent_account_progress_migration_failure_rolls_back_and_retries_cleanly(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import pytest

    export_file = tmp_path / "characters.10002.json"
    report_file = tmp_path / "box_build_plan.10002.json"
    char_v1 = [
        _char(
            "流萤",
            "毁灭",
            80,
            80,
            [{"type": "普攻", "level": 6}, {"type": "战技", "level": 8}, {"type": "终结技", "level": 10}, {"type": "天赋", "level": 10}],
        )
    ]
    # 第二版需求提升：额外多出终结技 8->10，同副本「鳞渊境」总需求增加
    char_v2 = [
        _char(
            "流萤",
            "毁灭",
            80,
            80,
            [{"type": "普攻", "level": 6}, {"type": "战技", "level": 8}, {"type": "终结技", "level": 8}, {"type": "天赋", "level": 10}],
        )
    ]
    ts = datetime.now(timezone.utc).isoformat()
    export_file.write_text(
        json.dumps({"exported_at": ts, "complete": True, "account_uid": "10002", "characters": char_v1}),
        encoding="utf-8",
    )

    class FlakyProgressConfig:
        def __init__(self):
            self.bound_account = "10002"
            self._account_layer = SimpleNamespace(row={"plan": "independent"})
            self._base_plan = []
            self._progress = None
            self.fail_next_consume = False

        def get_value(self, key, default=None):
            if key == "power_plan":
                return [list(row) for row in self._base_plan]
            return {
                "build_target_all_box_sync_power_plan": True,
                "build_target_all_box_include_bonus_traces": False,
            }.get(key, default)

        def set_value(self, key, value):
            if key == "power_plan":
                self._base_plan = [list(row) for row in value]

        def remaining_power_plan(self):
            if isinstance(self._progress, dict) and self._progress.get("base") == self._base_plan:
                return [list(row) for row in self._progress["remaining"]]
            return [list(row) for row in self._base_plan]

        def consume_power_plan(self, remaining, *, base):
            if self.fail_next_consume:
                self.fail_next_consume = False
                raise OSError("state.yaml 写入失败")
            self._progress = {
                "base": [list(row) for row in base],
                "remaining": [list(row) for row in remaining],
            }

    cfg = FlakyProgressConfig()
    rep1 = planner.sync_all_box_build_plan(cfg, export_path=export_file, report_path=report_file)
    assert rep1 is not None
    orig_runs = {row[1]: row[2] for row in cfg.remaining_power_plan()}["鳞渊境"]
    assert orig_runs > 3

    # 已刷 3 次，剩余 orig_runs - 3
    cfg.consume_power_plan([["拟造花萼（赤）", "鳞渊境", orig_runs - 3]], base=cfg.get_value("power_plan"))

    # 需求增加，但首次同步时 state.yaml 进度迁移写入失败
    export_file.write_text(
        json.dumps({"exported_at": "2099-03-03T00:00:00+00:00", "complete": True, "account_uid": "10002", "characters": char_v2}),
        encoding="utf-8",
    )
    cfg.fail_next_consume = True
    with pytest.raises(OSError, match="state.yaml"):
        planner.sync_all_box_build_plan(cfg, export_path=export_file, report_path=report_file)

    # 失败后已回滚 base plan，旧进度仍匹配，剩余仍为 orig_runs - 3
    assert cfg.get_value("power_plan")[0][2] == orig_runs
    assert cfg.remaining_power_plan()[0][2] == orig_runs - 3

    # 再次重试成功：剩余应精确等于 new_runs - 3，不得重复叠加差额
    rep2 = planner.sync_all_box_build_plan(cfg, export_path=export_file, report_path=report_file)
    assert rep2 is not None
    new_runs = {row[1]: row[2] for row in rep2["power_plan"]}["鳞渊境"]
    assert new_runs > orig_runs
    assert {row[1]: row[2] for row in cfg.remaining_power_plan()}["鳞渊境"] == new_runs - 3


def test_same_name_trailblazer_and_march7th_path_specific_calyx_and_skill_costs():
    # 1) 毁灭开拓者昵称「流萤」不得错配流萤的「鳞渊境」，应映射开拓者毁灭花萼「收容舱段」
    tb_ff = _char("流萤", "毁灭", 80, 80, [{"type": "战技", "level": 8}], is_trailblazer=True)
    # 2) 三月七·巡猎映射「苏乐达™热砂海选会场」，三月七·存护映射「支援舱段」
    m7_hunt = _char("三月七", "巡猎", 80, 80, [{"type": "战技", "level": 8}])
    m7_pres = _char("三月七", "存护", 80, 80, [{"type": "战技", "level": 8}])

    rep = planner.calculate_box_build_plan([tb_ff, m7_hunt, m7_pres], include_bonus_traces=False)
    by_key = {(c["name"], c["path"]): c["calyx_instance"] for c in rep["characters"]}
    assert by_key[("流萤", "毁灭")] == "收容舱段"
    assert by_key[("三月七", "巡猎")] == "苏乐达™热砂海选会场"
    assert by_key[("三月七", "存护")] == "支援舱段"

    # 3) 1->2 级主技能仅耗小怪材料（0 花萼材料），5★ 普攻 3->4 为 15 绿材等价量
    g5_lv2, _, _ = planner.estimate_skills_cost([{"type": "战技", "level": 1}], target_main_level=2, include_bonus_traces=False, is_four_star=False)
    g4_lv2, _, _ = planner.estimate_skills_cost([{"type": "战技", "level": 1}], target_main_level=2, include_bonus_traces=False, is_four_star=True)
    g5_basic4, _, _ = planner.estimate_skills_cost([{"type": "普攻", "level": 3}], target_basic_level=4, include_bonus_traces=False, is_four_star=False)
    assert g5_lv2 == 0
    assert g4_lv2 == 0
    assert g5_basic4 == 15

    # 4) 仅缺信用点的角色（如 80/80 加拉赫仅战技 1->2，花萼/经验/周本缺口均为 0 但需 2,000 信用点）必须保留在报告与信用点计划中
    gallagher_credits_only = _char(
        "加拉赫",
        "丰饶",
        80,
        80,
        [
            {"type": "普攻", "level": 6},
            {"type": "战技", "level": 1},
            {"type": "终结技", "level": 10},
            {"type": "天赋", "level": 10},
        ],
    )
    rep_credits = planner.calculate_box_build_plan(
        [gallagher_credits_only],
        target_basic_level=6,
        target_main_level=2,
        include_bonus_traces=False,
    )
    assert rep_credits["unfinished_characters"] == 1
    assert [c["name"] for c in rep_credits["characters"]] == ["加拉赫"]
    assert rep_credits["characters"][0]["credits_needed"] == 2_000
    assert rep_credits["summary"]["total_credits"] == 2_000
    assert rep_credits["summary"]["total_trace_green_equiv"] == 0
    assert ["拟造花萼（金）", "藏珍之蕾", 1] in rep_credits["power_plan"]

    # 5) 即使加载缺少「三月七::*」组合键的旧远程元数据，三月七·巡猎/存护仍应正确映射而不误落入 1.x 旧花萼
    bundled = json.loads(planner.BUNDLED_BUILD_META_PATH.read_text(encoding="utf-8"))
    legacy_remote_meta = dict(bundled)
    legacy_remote_meta["character_calyx_map"] = {
        k: v for k, v in bundled["character_calyx_map"].items() if not k.startswith("三月七::")
    }
    rep_old_meta = planner.calculate_box_build_plan(
        [m7_hunt, m7_pres], include_bonus_traces=False, meta=legacy_remote_meta
    )
    by_key_old = {(c["name"], c["path"]): c["calyx_instance"] for c in rep_old_meta["characters"]}
    assert by_key_old[("三月七", "巡猎")] == "苏乐达™热砂海选会场"
    assert by_key_old[("三月七", "存护")] == "支援舱段"
