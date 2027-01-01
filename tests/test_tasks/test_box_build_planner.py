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


def test_mihoyo_rpgcalc_dynamic_new_character_and_wiki_fallback(tmp_path):
    """米游社公开 rpgcalc 接口可免登录动态计算 4.8 新角色与未来新花萼，且已满级角色零请求。"""
    import urllib.parse
    from tasks.daily.mihoyo_material_api import MihoyoMaterialClient

    calls = []

    def fake_requester(url, payload=None, timeout=8.0):
        calls.append((url, payload))
        if "/avatar/list" in url:
            return {
                "retcode": 0,
                "data": {
                    "list": [
                        {"item_id": "1515", "item_name": "耀嘉音", "rarity": "5", "avatar_base_type": "4"},
                        {"item_id": "1999", "item_name": "未来新角色", "rarity": "5", "avatar_base_type": "1"},
                        {"item_id": "8009", "item_name": "开拓者", "rarity": "5", "avatar_base_type": "9"},
                    ]
                },
            }
        if "/avatar/detail" in url and "item_id=1515" in url:
            return {
                "retcode": 0,
                "data": {
                    "skills": [
                        {"point_id": "1515001", "anchor": "Point01", "max_level": 6},
                        {"point_id": "1515002", "anchor": "Point02", "max_level": 10},
                        {"point_id": "1515003", "anchor": "Point03", "max_level": 10},
                        {"point_id": "1515004", "anchor": "Point04", "max_level": 10},
                    ],
                    "skills_servant": [],
                    "skills_other": [
                        {"point_id": "1515007", "anchor": "Point05", "max_level": 1, "min_level_limit": 0},
                        {"point_id": "1515101", "anchor": "Point06", "max_level": 1, "min_level_limit": 31},
                    ],
                },
            }
        if "/avatar/detail" in url and "item_id=1999" in url:
            return {
                "retcode": 0,
                "data": {
                    "skills": [{"point_id": "1999002", "anchor": "Point02", "max_level": 10}],
                    "skills_servant": [],
                    "skills_other": [],
                },
            }
        if "/avatar/detail" in url and "item_id=8009" in url:
            return {
                "retcode": 0,
                "data": {
                    "skills": [{"point_id": "8009420", "anchor": "Point22", "max_level": 10}],
                    "skills_servant": [],
                    "skills_other": [],
                },
            }
        if "/compute" in url:
            aid = payload["avatar"]["item_id"]
            if aid == 1515:
                return {
                    "retcode": 0,
                    "data": {
                        "avatar_consume": [
                            {"item_id": "2", "item_name": "信用点", "num": 650000},
                            {"item_id": "213", "item_name": "漫游指南", "num": 205},
                            {"item_id": "110443", "item_name": "嗤笑丑面", "num": 55},
                        ],
                        "skill_consume": [
                            {"item_id": "2", "item_name": "信用点", "num": 3000000},
                            {"item_id": "110163", "item_name": "群星乐章", "num": 10, "rarity": "4"},
                            {"item_id": "110162", "item_name": "家族颂歌", "num": 5, "rarity": "3"},
                            {"item_id": "110161", "item_name": "谐乐小调", "num": 3, "rarity": "2"},
                            {"item_id": "110502", "item_name": "守护者的悲愿", "num": 3, "rarity": "4"},
                        ],
                    },
                }
            if aid == 1999:
                return {
                    "retcode": 0,
                    "data": {
                        "avatar_consume": [],
                        "skill_consume": [
                            {
                                "item_id": "110391",
                                "item_name": "未来花萼绿材",
                                "num": 6,
                                "rarity": "2",
                                "wiki_url": "https://bbs.mihoyo.com/sr/wiki/content/99999/detail",
                            }
                        ],
                    },
                }
            if aid == 8009:
                return {
                    "retcode": 0,
                    "data": {
                        "avatar_consume": [
                            {"item_id": "110400", "item_name": "深邃的星外质", "num": 28},
                            {"item_id": "213", "item_name": "漫游指南", "num": 10},
                        ],
                        "skill_consume": [
                            {"item_id": "110261", "item_name": "手绘分镜稿", "num": 9, "rarity": "2"},
                        ],
                    },
                }
        if "sr_wiki/v1/content/info" in url and "content_id=99999" in url:
            encoded = urllib.parse.quote('{"come_from":"拟造花萼【渡画泉隐】"}')
            return {"retcode": 0, "data": {"content": {"contents": [{"text": f'<div data-data="{encoded}"></div>'}]}}}
        raise AssertionError(f"unexpected url: {url}")

    cache_file = tmp_path / "mhy_cache.json"
    client = MihoyoMaterialClient(cache_path=cache_file, refresh_days=7, requester=fake_requester)

    chars = [
        # 已满级满技能角色不应触发任何 detail/compute 请求
        _char("遐蝶", "记忆", 80, 80, [{"type": "普攻", "level": 6}, {"type": "战技", "level": 10}, {"type": "终结技", "level": 10}, {"type": "天赋", "level": 10}]),
        # 耀嘉音 60/70（已突破 60 档，应扣除 20 个虚影掉落与 80,000 信用点）
        _char("耀嘉音", "同谐", 60, 70, [{"type": "普攻", "level": 1}, {"type": "战技", "level": 1}, {"type": "终结技", "level": 1}, {"type": "天赋", "level": 1}]),
        # 未来未硬编码的新花萼前缀通过 Wiki 动态解析到渡画泉隐
        _char("未来新角色", "毁灭", 80, 80, [{"type": "战技", "level": 8}]),
        # 欢愉开拓者（任意昵称）跳过深邃的星外质，映射欢愉花萼「世界尽头」酒馆
        _char("玩家昵称", "欢愉", 70, 70, [{"type": "欢愉技", "level": 8}], is_trailblazer=True),
    ]
    report = planner.calculate_box_build_plan(chars, mihoyo_client=client)
    assert cache_file.is_file()
    assert report["unfinished_characters"] == 3
    assert report["material_sources"] == {"mihoyo_rpgcalc": 3}

    by_name = {c["name"]: c for c in report["characters"]}
    # 耀嘉音 60/70：55 - 20 = 35 个嗤笑丑面；信用点 650000 - 80000 + 3000000 = 3570000；行迹 10*9 + 5*3 + 3 = 108 绿材
    yao = by_name["耀嘉音"]
    assert yao["shadow_instance"] == "吞噬之形"
    assert yao["shadow_drops_needed"] == 35
    assert yao["credits_needed"] == 3_570_000
    assert yao["calyx_instance"] == "机械聚落"
    assert yao["trace_green_equiv_needed"] == 108
    assert yao["echo_instance"] == "寒潮的落幕"
    assert yao["echo_material"] == "守护者的悲愿"

    # 未来新角色经 Wiki 动态解析到渡画泉隐
    fut = by_name["未来新角色"]
    assert fut["calyx_instance"] == "渡画泉隐"
    assert fut["trace_green_equiv_needed"] == 6

    # 开拓者不刷凝滞虚影（过滤 110400 深邃的星外质）
    tb = by_name["玩家昵称"]
    assert tb["shadow_drops_needed"] == 0
    assert tb["shadow_instance"] is None
    assert tb["calyx_instance"] == "「世界尽头」酒馆"

    # 验证未对已满级角色遐蝶发起任何 detail/compute 请求
    assert all("遐蝶" not in str(p) for _, p in calls)

    # 第二次用新客户端实例加载同一缓存文件：不应重复拉取 avatar/list、avatar/detail 或 wiki
    calls_round2 = []

    def round2_requester(url, payload=None, timeout=8.0):
        calls_round2.append(url)
        if "/compute" in url:
            return fake_requester(url, payload, timeout)
        raise AssertionError(f"should be served from cache: {url}")

    client2 = MihoyoMaterialClient(cache_path=cache_file, refresh_days=7, requester=round2_requester)
    report2 = planner.calculate_box_build_plan(chars, mihoyo_client=client2)
    assert report2["unfinished_characters"] == 3
    assert all("/compute" in u for u in calls_round2)


def test_mihoyo_rpgcalc_network_failure_circuit_breaker_falls_back_to_local(tmp_path):
    """米游社接口断网或超时时触发熔断并无损回退本地估算，不阻塞无人值守流程。"""
    from tasks.daily.mihoyo_material_api import MihoyoMaterialClient

    attempts = {"n": 0}

    def failing_requester(url, payload=None, timeout=8.0):
        attempts["n"] += 1
        raise OSError("network unreachable")

    client = MihoyoMaterialClient(
        cache_path=tmp_path / "mhy_cache.json",
        requester=failing_requester,
        max_consecutive_errors=2,
    )
    chars = [
        _char("流萤", "毁灭", 60, 60, [{"type": "战技", "level": 6}]),
        _char("黄泉", "虚无", 60, 60, [{"type": "战技", "level": 6}]),
        _char("知更鸟", "同谐", 60, 60, [{"type": "战技", "level": 6}]),
        _char("大黑塔", "智识", 60, 60, [{"type": "战技", "level": 6}]),
    ]
    report = planner.calculate_box_build_plan(chars, mihoyo_client=client)
    assert attempts["n"] == 2
    assert report["unfinished_characters"] == 4
    assert report["material_sources"] == {"local": 4}
    assert ["凝滞虚影", "嗔怒之形", 11] in report["power_plan"]


def test_mihoyo_catalog_nonzero_retcode_trips_circuit_breaker_and_tb_70_80_credits(tmp_path):
    """1) 目录接口返回 HTTP 200 + 非零 retcode 计入熔断预算，不重复刷屏请求；2) 开拓者 70/80 信用点按四星表扣减 128,000。"""
    from tasks.daily.mihoyo_material_api import MihoyoMaterialClient

    # 1) HTTP 200 + 非零 retcode 触发熔断上限（max_consecutive_errors=2），4 名未满角色仅请求 2 次
    cat_attempts = {"n": 0}

    def nonzero_catalog_requester(url, payload=None, timeout=8.0):
        cat_attempts["n"] += 1
        return {"retcode": -500001, "message": "busy", "data": None}

    bad_cli = MihoyoMaterialClient(
        cache_path=tmp_path / "bad_cat.json",
        requester=nonzero_catalog_requester,
        max_consecutive_errors=2,
    )
    chars = [
        _char("流萤", "毁灭", 60, 60, [{"type": "战技", "level": 6}]),
        _char("黄泉", "虚无", 60, 60, [{"type": "战技", "level": 6}]),
        _char("知更鸟", "同谐", 60, 60, [{"type": "战技", "level": 6}]),
        _char("大黑塔", "智识", 60, 60, [{"type": "战技", "level": 6}]),
    ]
    rep_bad = planner.calculate_box_build_plan(chars, mihoyo_client=bad_cli)
    assert cat_attempts["n"] == 2
    assert rep_bad["material_sources"] == {"local": 4}

    # 2) 开拓者 70/80 仅剩升级至 80（已支付 70 突破的 128,000 信用点，而非五星的 160,000）
    def tb_requester(url, payload=None, timeout=8.0):
        if "/avatar/list" in url:
            return {"retcode": 0, "data": {"list": [{"item_id": "8001", "item_name": "开拓者", "rarity": "5", "avatar_base_type": "1"}]}}
        if "/avatar/detail" in url:
            return {"retcode": 0, "data": {"skills": [{"point_id": "8001001", "anchor": "Point01", "max_level": 6}], "skills_servant": [], "skills_other": []}}
        if "/compute" in url:
            return {
                "retcode": 0,
                "data": {
                    "avatar_consume": [
                        {"item_id": "2", "item_name": "信用点", "num": 421200},  # 含 70 突破 128,000 + 升级 293,200
                        {"item_id": "213", "item_name": "漫游指南", "num": 147},
                        {"item_id": "110400", "item_name": "深邃的星外质", "num": 12},
                    ],
                    "skill_consume": [],
                },
            }
        raise AssertionError(url)

    tb_cli = MihoyoMaterialClient(cache_path=tmp_path / "tb.json", requester=tb_requester)
    tb_70_80 = _char("玩家名", "毁灭", 70, 80, [{"type": "普攻", "level": 6}], is_trailblazer=True)
    rep_tb = planner.calculate_box_build_plan([tb_70_80], include_bonus_traces=False, mihoyo_client=tb_cli)
    assert rep_tb["characters"][0]["credits_needed"] == 421200 - 128000
    assert rep_tb["characters"][0]["shadow_drops_needed"] == 0


def test_online_offline_online_fallback_does_not_refill_consumed_power_plan(tmp_path):
    """在线精算同步后已刷消耗进度，同快照下临时断网回退本地估算再恢复在线时，不得补回已刷次数。"""
    from tasks.daily.mihoyo_material_api import MihoyoMaterialClient

    export_file = tmp_path / "characters.json"
    report_file = tmp_path / "box_build_plan.json"
    # 80 级毁灭开拓者仅差普攻 5->6（无额外行迹）：在线精算 6 紫 = 54 绿 = 10 波；本地五星表 72 绿 = 14 波
    tb_char = _char(
        "开拓者",
        "毁灭",
        80,
        80,
        [
            {"type": "普攻", "level": 5},
            {"type": "战技", "level": 10},
            {"type": "终结技", "level": 10},
            {"type": "天赋", "level": 10},
        ],
        is_trailblazer=True,
    )
    ts = datetime.now(timezone.utc).isoformat()
    export_file.write_text(json.dumps({"exported_at": ts, "complete": True, "characters": [tb_char]}), encoding="utf-8")

    def online_requester(url, payload=None, timeout=8.0):
        if "/avatar/list" in url:
            return {"retcode": 0, "data": {"list": [{"item_id": "8001", "item_name": "开拓者", "rarity": "5", "avatar_base_type": "1"}]}}
        if "/avatar/detail" in url:
            return {"retcode": 0, "data": {"skills": [{"point_id": "8001001", "anchor": "Point01", "max_level": 6}], "skills_servant": [], "skills_other": []}}
        if "/compute" in url:
            return {
                "retcode": 0,
                "data": {
                    "avatar_consume": [],
                    "skill_consume": [
                        {"item_id": "110113", "item_name": "净世残刃", "num": 6, "rarity": "4"},
                    ],
                },
            }
        raise AssertionError(url)

    def offline_requester(url, payload=None, timeout=8.0):
        raise OSError("network offline")

    stored = {"power_plan": []}
    cfg = Mock()
    cfg.bound_account = None
    cfg.get_value.side_effect = lambda key, default=None: {
        "build_target_all_box_sync_power_plan": True,
        "build_target_all_box_include_bonus_traces": False,
        "power_plan": stored["power_plan"],
    }.get(key, default)
    cfg.set_value.side_effect = lambda key, val: stored.__setitem__(key, val)

    # 1) 在线精算首次同步：收容舱段 10 波
    cli_online1 = MihoyoMaterialClient(cache_path=tmp_path / "c1.json", requester=online_requester)
    rep1 = planner.sync_all_box_build_plan(cfg, export_path=export_file, report_path=report_file, mihoyo_client=cli_online1)
    assert rep1["power_plan"] == [["拟造花萼（赤）", "收容舱段", 10]]
    assert stored["power_plan"] == [["拟造花萼（赤）", "收容舱段", 10]]

    # 2) 已刷掉 8 波，剩余 2 波
    stored["power_plan"] = [["拟造花萼（赤）", "收容舱段", 2]]
    cfg.set_value.reset_mock()

    # 3) 临时断网回退本地估算（算出 14 波）：同一快照下不得覆盖或回填为 6 波
    cli_offline = MihoyoMaterialClient(cache_path=tmp_path / "c_off.json", requester=offline_requester)
    rep_off = planner.sync_all_box_build_plan(cfg, export_path=export_file, report_path=report_file, mihoyo_client=cli_offline)
    assert rep_off["material_sources"] == {"local": 1}
    cfg.set_value.assert_not_called()
    assert stored["power_plan"] == [["拟造花萼（赤）", "收容舱段", 2]]

    # 4) 网络恢复重新在线精算（10 波）：计划与上次已同步在线计划一致，剩余仍保持 2 波
    cli_online2 = MihoyoMaterialClient(cache_path=tmp_path / "c2.json", requester=online_requester)
    planner.sync_all_box_build_plan(cfg, export_path=export_file, report_path=report_file, mihoyo_client=cli_online2)
    cfg.set_value.assert_not_called()
    assert stored["power_plan"] == [["拟造花萼（赤）", "收容舱段", 2]]

    # 5) 重新导出（新 exported_at 快照）仍算出相同 10 波时，同步刷新来源快照；随后该新快照断网降级为 14 波仍不回填
    ts2 = datetime.now(timezone.utc).replace(microsecond=123456).isoformat()
    export_file.write_text(json.dumps({"exported_at": ts2, "complete": True, "characters": [tb_char]}), encoding="utf-8")
    cli_online3 = MihoyoMaterialClient(cache_path=tmp_path / "c3.json", requester=online_requester)
    planner.sync_all_box_build_plan(cfg, export_path=export_file, report_path=report_file, mihoyo_client=cli_online3)
    cfg.set_value.assert_not_called()
    assert stored["power_plan"] == [["拟造花萼（赤）", "收容舱段", 2]]

    cli_offline2 = MihoyoMaterialClient(cache_path=tmp_path / "c_off2.json", requester=offline_requester)
    planner.sync_all_box_build_plan(cfg, export_path=export_file, report_path=report_file, mihoyo_client=cli_offline2)
    cfg.set_value.assert_not_called()
    assert stored["power_plan"] == [["拟造花萼（赤）", "收容舱段", 2]]

    # 6) 仅装备变化导致重新导出（新 exported_at）且新快照**首次**计算即断网降级时，因真实培养数据指纹未变，仍不得回填剩余进度
    ts3 = datetime.now(timezone.utc).replace(microsecond=654321).isoformat()
    tb_char_regeared = dict(tb_char, light_cone={"name": "新光锥", "level": 80})
    export_file.write_text(json.dumps({"exported_at": ts3, "complete": True, "characters": [tb_char_regeared]}), encoding="utf-8")
    cli_offline3 = MihoyoMaterialClient(cache_path=tmp_path / "c_off3.json", requester=offline_requester)
    planner.sync_all_box_build_plan(cfg, export_path=export_file, report_path=report_file, mihoyo_client=cli_offline3)
    cfg.set_value.assert_not_called()
    assert stored["power_plan"] == [["拟造花萼（赤）", "收容舱段", 2]]


def test_mihoyo_catalog_page2_retcode_failure_triggers_circuit_breaker(tmp_path):
    """目录首页成功（100 条）、第二页持续返回非零 retcode 时，不得被首页清零错误计数，必须在预算内熔断；有过期缓存时本轮固定复用旧目录。"""
    from tasks.daily.mihoyo_material_api import MihoyoMaterialClient

    calls = {"page1": 0, "page2": 0}
    full_page1 = [
        {"item_id": str(1000 + i), "item_name": f"占位角色{i}", "rarity": "5", "avatar_base_type": "1"}
        for i in range(100)
    ]

    def paged_fail_requester(url, payload=None, timeout=8.0):
        if "page=1" in url:
            calls["page1"] += 1
            return {"retcode": 0, "data": {"list": full_page1}}
        if "page=2" in url:
            calls["page2"] += 1
            return {"retcode": -500001, "message": "page2 rejected", "data": None}
        raise AssertionError(url)

    cli = MihoyoMaterialClient(cache_path=tmp_path / "paged.json", requester=paged_fail_requester)
    chars = [_char(f"未收录角色{i}", "毁灭", 1, 20, [{"type": "普攻", "level": 1}]) for i in range(10)]
    rep = planner.calculate_box_build_plan(chars, mihoyo_client=cli)
    assert rep["material_sources"] == {"local": 10}
    # 最多尝试 2 轮目录抓取（每次 page1 + page2）即熔断，不得对 10 名角色重复抓取 10 轮
    assert calls["page2"] == 2
    assert calls["page1"] == 2

    # 过期缓存回退场景：目录刷新失败后回退旧目录，即使后续 /compute 成功，本轮剩余角色也不再重复抓目录
    stale_cache = tmp_path / "stale.json"
    stale_cache.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "avatars_fetched_at": "2020-01-01T00:00:00+00:00",
                "avatars": [
                    {"item_id": "1001", "item_name": "角色甲", "norm_name": "角色甲", "path": "毁灭", "rarity": 5},
                    {"item_id": "1002", "item_name": "角色乙", "norm_name": "角色乙", "path": "毁灭", "rarity": 5},
                    {"item_id": "1003", "item_name": "角色丙", "norm_name": "角色丙", "path": "毁灭", "rarity": 5},
                ],
                "details": {},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    stale_calls = {"list": 0, "compute": 0}

    def stale_requester(url, payload=None, timeout=8.0):
        if "/avatar/list" in url:
            stale_calls["list"] += 1
            return {"retcode": -500001, "message": "catalog down", "data": None}
        if "/avatar/detail" in url:
            return {"retcode": 0, "data": {"skills": [{"point_id": "1", "anchor": "Point01", "max_level": 6}], "skills_servant": [], "skills_other": []}}
        if "/compute" in url:
            stale_calls["compute"] += 1
            return {"retcode": 0, "data": {"avatar_consume": [], "skill_consume": [{"item_id": "110113", "item_name": "净世残刃", "num": 2, "rarity": "4"}]}}
        raise AssertionError(url)

    cli_stale = MihoyoMaterialClient(cache_path=stale_cache, refresh_days=7, requester=stale_requester)
    stale_chars = [
        _char("角色甲", "毁灭", 80, 80, [{"type": "普攻", "level": 5}]),
        _char("角色乙", "毁灭", 80, 80, [{"type": "普攻", "level": 5}]),
        _char("角色丙", "毁灭", 80, 80, [{"type": "普攻", "level": 5}]),
    ]
    rep_stale = planner.calculate_box_build_plan(stale_chars, include_bonus_traces=False, mihoyo_client=cli_stale)
    assert rep_stale["material_sources"] == {"mihoyo_rpgcalc": 3}
    assert stale_calls["list"] == 1
    assert stale_calls["compute"] == 3

