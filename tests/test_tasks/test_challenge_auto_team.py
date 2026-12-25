"""三深渊基于 Box 自动配队测试。"""

import json
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest

from tasks.challenge import auto_team


def _char(
    name,
    path,
    element="物理",
    level=80,
    max_level=80,
    eidolon=0,
    lc_level=80,
    skill_level=10,
    relic_level=15,
    is_trailblazer=False,
):
    return {
        "name": name,
        "is_trailblazer": is_trailblazer,
        "path": path,
        "element": element,
        "level": level,
        "max_level": max_level,
        "eidolon": eidolon,
        "light_cone": {"name": "光锥", "level": lc_level, "superimposition": 1} if lc_level else None,
        "skills": [
            {"type": "普攻", "level": min(skill_level, 6)},
            {"type": "战技", "level": skill_level},
            {"type": "终结技", "level": skill_level},
            {"type": "天赋", "level": skill_level},
        ],
        "relics": {
            "sets": [],
            "pieces": [{"slot": str(i), "level": relic_level} for i in range(6)],
        },
        "warnings": [],
    }


SAMPLE_BOX = [
    _char("流萤", "毁灭", "火"),
    _char("阮·梅", "同谐", "冰"),
    _char("开拓者", "同谐", "虚数", is_trailblazer=True),
    _char("开拓者", "记忆", "冰", is_trailblazer=True),
    _char("灵砂", "丰饶", "火"),
    _char("黄泉", "虚无", "雷"),
    _char("椒丘", "虚无", "火"),
    _char("佩拉", "虚无", "冰"),
    _char("砂金", "存护", "虚数"),
    _char("大黑塔", "智识", "冰"),
    _char("翡翠", "智识", "量子"),
    _char("知更鸟", "同谐", "物理"),
    _char("藿藿", "丰饶", "风"),
    _char("星期日", "同谐", "虚数"),
    _char("遐蝶", "记忆", "量子"),
    _char("风堇", "记忆", "风"),
]


def test_build_two_teams_for_each_endgame_mode_without_duplicates():
    for mode in ("memoryofchaos", "purefiction", "apocalyptic"):
        teams = auto_team.build_teams_for_mode(SAMPLE_BOX, mode, team_count=2, assets_dir=None)
        assert len(teams) == 2
        all_keys = [member[0] for team in teams for member in team]
        assert len(all_keys) == len(set(all_keys)) == 8
        # 不允许两个不同命途的开拓者同时上场
        tb_count = sum(1 for key in all_keys if key.startswith(("Stelle", "Caelum")))
        assert tb_count <= 1
        # 每队恰好有 1 名 -1 入战角色
        for team in teams:
            assert sum(1 for _, count in team if count == -1) == 1


def test_build_three_teams_for_stellar_mode():
    teams = auto_team.build_teams_for_mode(SAMPLE_BOX, "memoryofchaos", team_count=3, assets_dir=None)
    assert len(teams) == 3
    all_keys = [member[0] for team in teams for member in team]
    assert len(all_keys) == len(set(all_keys)) == 12
    assert sum(1 for key in all_keys if key.startswith(("Stelle", "Caelum"))) <= 1


def test_purefiction_prefers_erudition_and_aoe_carries():
    teams = auto_team.build_teams_for_mode(SAMPLE_BOX, "purefiction", team_count=2, assets_dir=None)
    keys = {member[0] for team in teams for member in team}
    assert "TheHerta" in keys


def test_resolve_teams_falls_back_when_disabled_or_missing_data(tmp_path):
    cfg = Mock()
    values = {
        "challenge_auto_team_enable": False,
        "challenge_auto_team_auto_export_enable": False,
    }
    cfg.get_value.side_effect = lambda key, default=None: values.get(key, default)

    fallback = ([["Asta", -1]], [["Pela", -1]], [["DanHeng", -1]])
    result = auto_team.resolve_teams_for_mode(
        "memoryofchaos",
        cfg,
        fallback_team1=fallback[0],
        fallback_team2=fallback[1],
        fallback_team3=fallback[2],
        export_path=tmp_path / "missing.json",
    )
    assert result == fallback

    values["challenge_auto_team_enable"] = True
    result = auto_team.resolve_teams_for_mode(
        "memoryofchaos",
        cfg,
        fallback_team1=fallback[0],
        fallback_team2=fallback[1],
        fallback_team3=fallback[2],
        export_path=tmp_path / "missing.json",
    )
    assert result == fallback


def test_resolve_teams_triggers_auto_export_when_stale(tmp_path):
    cache = tmp_path / "characters.json"
    old_time = (datetime.now(timezone.utc) - timedelta(days=10)).isoformat()
    cache.write_text(json.dumps({"exported_at": old_time, "characters": SAMPLE_BOX}), encoding="utf-8")

    exported = Mock()

    def refresh():
        cache.write_text(
            json.dumps({"exported_at": datetime.now(timezone.utc).isoformat(), "characters": SAMPLE_BOX}),
            encoding="utf-8",
        )
        exported()

    cfg = Mock()
    values = {
        "challenge_auto_team_enable": True,
        "challenge_auto_team_auto_export_enable": True,
        "challenge_auto_team_refresh_days": 7,
        "challenge_auto_team_trailblazer_gender": "stelle",
    }
    cfg.get_value.side_effect = lambda key, default=None: values.get(key, default)

    team1, team2, _ = auto_team.resolve_teams_for_mode(
        "apocalyptic",
        cfg,
        fallback_team1=[["Asta", -1]],
        fallback_team2=[["Pela", -1]],
        fallback_team3=[["DanHeng", -1]],
        export_path=cache,
        exporter=refresh,
    )
    exported.assert_called_once()
    assert len(team1) == 4 and len(team2) == 4


def test_meta_auto_update_fetches_caches_and_falls_back(tmp_path):
    cache = tmp_path / "challenge_meta.json"
    cfg = Mock()
    values = {
        "challenge_auto_team_meta_url": "https://example.invalid/challenge_meta.json",
        "challenge_auto_team_meta_refresh_days": 7,
    }
    cfg.get_value.side_effect = lambda key, default=None: values.get(key, default)

    base = json.loads(auto_team.BUNDLED_META_PATH.read_text(encoding="utf-8"))
    remote = dict(base, updated_at="2027-01-01")
    fetcher = Mock(return_value=remote)

    loaded = auto_team.load_challenge_meta(cfg, cache_path=cache, fetcher=fetcher)
    assert loaded["updated_at"] == "2027-01-01"
    assert cache.is_file()
    fetcher.assert_called_once()

    # 缓存未过期时不再重复请求网络
    loaded2 = auto_team.load_challenge_meta(cfg, cache_path=cache, fetcher=fetcher)
    assert loaded2["updated_at"] == "2027-01-01"
    fetcher.assert_called_once()

    # 远程拉取失败时安全回退内置数据
    cache.unlink()
    bad_fetcher = Mock(side_effect=OSError("offline"))
    fallback = auto_team.load_challenge_meta(cfg, cache_path=cache, fetcher=bad_fetcher)
    assert fallback["schema_version"] == 1


def test_unknown_future_character_is_scored_and_slotted_dynamically():
    future_char = {
        "name": "未来新角色",
        "is_trailblazer": False,
        "path": "记忆",
        "element": "量子",
        "level": 80,
        "max_level": 80,
        "eidolon": 2,
        "stats": {
            "base": {
                "hp": {"total": 8500},
                "atk": {"total": 1600},
                "def": {"total": 1100},
                "spd": {"total": 145},
            },
            "advanced": {"crit_rate": 85.0, "crit_dmg": 210.0, "break_effect": 0.0},
            "damage": {"quantum_dmg": 60.0},
        },
        "light_cone": {"name": "未来专武", "path": "记忆", "level": 80, "superimposition": 1, "stats": {"hp": 1270, "atk": 529, "def": 396}},
        "skills": [{"type": "战技", "level": 10}, {"type": "终结技", "level": 10}, {"type": "天赋", "level": 10}],
        "relics": {"sets": [{"name": "新套装", "pieces": 4}, {"name": "新内圈", "pieces": 2}], "pieces": [{"level": 15} for _ in range(6)]},
    }
    box = SAMPLE_BOX + [future_char]
    teams = auto_team.build_teams_for_mode(box, "memoryofchaos", team_count=2, assets_dir=None)
    keys = {member[0] for team in teams for member in team}
    assert "未来新角色" in keys


def test_stage_weaknesses_assign_matching_teams_to_correct_nodes():
    ctx_fire_first = auto_team.StageContext(
        buff_text="击破与记忆伤害提高",
        node_weaknesses=[{"火", "虚数"}, {"量子", "冰"}],
    )
    ctx_quantum_first = auto_team.StageContext(
        buff_text="击破与记忆伤害提高",
        node_weaknesses=[{"量子", "冰"}, {"火", "虚数"}],
    )
    t_fire = auto_team.build_teams_for_mode(
        SAMPLE_BOX, "apocalyptic", team_count=2, assets_dir=None, stage_context=ctx_fire_first
    )
    t_quantum = auto_team.build_teams_for_mode(
        SAMPLE_BOX, "apocalyptic", team_count=2, assets_dir=None, stage_context=ctx_quantum_first
    )
    # 上下半弱点互换后，对应一队/二队顺序也随之自动互换
    assert {m[0] for m in t_fire[0]} == {m[0] for m in t_quantum[1]}
    assert {m[0] for m in t_fire[1]} == {m[0] for m in t_quantum[0]}


def test_ranked_plans_returns_multiple_distinct_balanced_lineups():
    plans = auto_team.build_ranked_plans_for_mode(
        SAMPLE_BOX, "memoryofchaos", team_count=2, top_k=3, assets_dir=None
    )
    assert len(plans) == 3
    sigs = {
        tuple(frozenset(m[0] for m in team) for team in plan)
        for plan in plans
    }
    assert len(sigs) == 3

    # 验证木桶均衡目标函数：均衡的 (1200, 1180) 严格优于 1 队溢出 + 1 队拖后腿的 (1400, 980)
    balanced = [{"members": [], "score": 1200.0}, {"members": [], "score": 1180.0}]
    unbalanced = [{"members": [], "score": 1400.0}, {"members": [], "score": 980.0}]
    b_score, _ = auto_team._best_node_ordering(balanced, "memoryofchaos", None)
    u_score, _ = auto_team._best_node_ordering(unbalanced, "memoryofchaos", None)
    assert b_score > u_score


def test_load_exported_characters_rejects_incomplete_and_propagates_fatal(tmp_path):
    from module.automation.background_input import GameWindowLost

    export_file = tmp_path / "characters.json"
    export_file.write_text(
        json.dumps({"exported_at": datetime.now(timezone.utc).isoformat(), "complete": False, "characters": SAMPLE_BOX}),
        encoding="utf-8",
    )

    cfg = Mock()
    cfg.bound_account.return_value = None
    cfg.get_value.side_effect = lambda key, default=None: {
        "challenge_auto_team_auto_export_enable": False,
        "challenge_auto_team_refresh_days": 7,
    }.get(key, default)

    assert auto_team.load_exported_characters(cfg, export_path=export_file) == []

    # 致命游戏异常必须向上透传，不可被吞掉
    cfg_fatal = Mock()
    cfg_fatal.bound_account.return_value = None
    cfg_fatal.get_value.side_effect = lambda key, default=None: {
        "challenge_auto_team_enable": True,
        "challenge_auto_team_auto_export_enable": True,
        "challenge_auto_team_refresh_days": 7,
    }.get(key, default)

    def _boom():
        raise GameWindowLost("lost")

    import pytest
    with pytest.raises(GameWindowLost):
        auto_team.resolve_teams_for_mode(
            "memoryofchaos",
            cfg_fatal,
            fallback_team1=[["Asta", -1]],
            fallback_team2=[["DanHeng", -1]],
            fallback_team3=[["March7th", -1]],
            export_path=tmp_path / "missing.json",
            exporter=_boom,
        )


def test_load_exported_characters_isolates_accounts(tmp_path, monkeypatch):
    base = tmp_path / "characters.json"
    monkeypatch.setattr(auto_team.paths, "characters_path", lambda: str(base))
    acct_a = tmp_path / "characters.10001.json"
    acct_a.write_text(
        json.dumps({
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "complete": True,
            "account_uid": "10001",
            "characters": SAMPLE_BOX,
        }),
        encoding="utf-8",
    )

    # 账号 A 以真实字符串属性 bound_account="10001" 可正常加载自己的完整面板
    cfg_a = Mock()
    cfg_a.bound_account = "10001"
    cfg_a.get_value.side_effect = lambda key, default=None: {
        "challenge_auto_team_auto_export_enable": False,
        "challenge_auto_team_refresh_days": 7,
    }.get(key, default)
    assert len(auto_team.load_exported_characters(cfg_a)) == len(SAMPLE_BOX)

    cfg_b = Mock()
    cfg_b.bound_account = "10002"
    cfg_b.get_value.side_effect = lambda key, default=None: {
        "challenge_auto_team_auto_export_enable": False,
        "challenge_auto_team_refresh_days": 7,
    }.get(key, default)

    # 账号 B 不得复用账号 A 的缓存
    assert auto_team.load_exported_characters(cfg_b) == []


def test_meta_cache_binds_source_url_and_validates_nested_schema(tmp_path):
    cache_file = tmp_path / "meta_cache.json"
    valid_remote = json.loads(auto_team.BUNDLED_META_PATH.read_text(encoding="utf-8"))
    valid_remote["updated_at"] = "2099-01-01"

    cfg_a = Mock()
    cfg_a.get_value.side_effect = lambda k, d=None: {
        "challenge_auto_team_meta_url": "https://example.invalid/a.json",
        "challenge_auto_team_meta_refresh_days": 7,
    }.get(k, d)
    m_a = auto_team.load_challenge_meta(cfg_a, cache_path=cache_file, fetcher=lambda url: valid_remote)
    assert m_a["updated_at"] == "2099-01-01"

    # 清空 URL 后必须直接使用内置数据而非旧来源 A 的缓存
    cfg_empty = Mock()
    cfg_empty.get_value.side_effect = lambda k, d=None: {
        "challenge_auto_team_meta_url": "",
        "challenge_auto_team_meta_refresh_days": 7,
    }.get(k, d)
    m_empty = auto_team.load_challenge_meta(cfg_empty, cache_path=cache_file)
    assert m_empty["updated_at"] != "2099-01-01"

    # 嵌套字段非法时不覆盖已有缓存
    bad_remote = dict(valid_remote)
    bad_remote["archetype_packages"] = [{"name": 123, "pair_bonus": "bad"}]
    assert auto_team._validate_meta(bad_remote) is False


def test_single_sustain_box_solves_disjoint_teams_without_dps_clumping():
    # 2 DPS + 5 Support + 1 Sustain：应由全局求解分配 1 队带生存、1 队无生存，且两名主 C 分开
    one_sustain_box = [
        _char("遐蝶", "记忆", element="量子"),
        _char("流萤", "毁灭", element="火"),
        _char("风堇", "记忆", element="风"),  # 唯一生存位
        _char("昔涟", "记忆", element="冰"),
        _char("缇宝", "同谐", element="量子"),
        _char("阮•梅", "同谐", element="冰"),
        _char("忘归人", "虚无", element="火"),
        _char("知更鸟", "同谐", element="物理"),
    ]
    teams = auto_team.build_teams_for_mode(one_sustain_box, "memoryofchaos", team_count=2, assets_dir=None)
    assert len(teams) == 2
    t1 = {m[0] for m in teams[0]}
    t2 = {m[0] for m in teams[1]}
    assert t1.isdisjoint(t2)
    assert len(t1) == 4 and len(t2) == 4
    # 两名主 C（Castorice 与 Firefly）不应被挤在同一队
    assert ("Castorice" in t1) != ("Firefly" in t1)


def test_challenge_manager_stellar_chase_gates_and_restores(monkeypatch):
    from types import SimpleNamespace
    import tasks.challenge as challenge_mod

    calls = []

    class FakeMode:
        def __init__(self, full_stars=True, level_range=(1, 4)):
            self.team1 = [["ManualA", -1]]
            self.team2 = [["ManualB", -1]]
            self.level_range = list(level_range)
            self.stellar = SimpleNamespace(enabled=False, highest_level=4, team3=[["ManualC", -1]])
            self.regular_full_stars = False
            self._full_stars = full_stars

        def run(self):
            calls.append((self.stellar.enabled, list(self.level_range), [m[0] for m in self.team1]))
            if not self.stellar.enabled:
                self.regular_full_stars = self._full_stars

    mgr = object.__new__(challenge_mod.ChallengeManager)
    mode_not_full = FakeMode(full_stars=False, level_range=(1, 4))
    mgr.game_modes = {"purefiction": mode_not_full}
    monkeypatch.setattr(challenge_mod.cfg, "get_value", lambda k, d=None: True if k == "challenge_auto_stellar_after_full_stars" else False)
    mgr.run("purefiction")
    assert len(calls) == 1  # 未确认满星时不追打星启

    # 范围不含最高关时不追打
    calls.clear()
    mode_out_of_range = FakeMode(full_stars=True, level_range=(1, 2))
    mgr.game_modes = {"purefiction": mode_out_of_range}
    mgr.run("purefiction")
    assert len(calls) == 1

    # 确认满星且含最高关时，仅追打最高关 [4, 4]，结束后还原范围与开关
    calls.clear()
    mode_full = FakeMode(full_stars=True, level_range=(3, 4))
    mgr.game_modes = {"purefiction": mode_full}
    mgr.run("purefiction")
    assert calls == [
        (False, [3, 4], ["ManualA"]),
        (True, [4, 4], ["ManualA"]),
    ]
    assert mode_full.stellar.enabled is False
    assert mode_full.level_range == [3, 4]

    # 本轮刚打满星（开打前未满，打完后 verify_total_full_stars 返回 True）应触发追打
    calls.clear()
    mode_just_cleared = FakeMode(full_stars=False, level_range=(10, 12))
    mode_just_cleared.stellar.highest_level = 12
    mode_just_cleared.regular_completed = True
    mode_just_cleared.verify_total_full_stars = lambda: True
    mgr.game_modes = {"memoryofchaos": mode_just_cleared}
    mgr.run("memoryofchaos")
    assert calls == [
        (False, [10, 12], ["ManualA"]),
        (True, [12, 12], ["ManualA"]),
    ]

    # 最高关 3 星但总星未满（如 35/36，verify_total_full_stars 返回 False）不得追打
    calls.clear()
    mode_35_36 = FakeMode(full_stars=False, level_range=(10, 12))
    mode_35_36.stellar.highest_level = 12
    mode_35_36.regular_completed = True
    mode_35_36.verify_total_full_stars = lambda: False
    mgr.game_modes = {"memoryofchaos": mode_35_36}
    mgr.run("memoryofchaos")
    assert len(calls) == 1

    # 复核总星导航抛普通异常但成功确认回到主界面时，跳过追打且不把已完成常规任务判失败
    calls.clear()
    mode_verify_err = FakeMode(full_stars=False, level_range=(10, 12))
    mode_verify_err.stellar.highest_level = 12
    mode_verify_err.regular_completed = True

    def _verify_timeout():
        raise RuntimeError("guide4 nav timeout")

    mode_verify_err.verify_total_full_stars = _verify_timeout
    mgr.game_modes = {"memoryofchaos": mode_verify_err}
    monkeypatch.setattr(challenge_mod.ChallengeManager, "_recover_after_stellar_failure", staticmethod(lambda: True))
    mgr.run("memoryofchaos")
    assert len(calls) == 1

    # 复核总星失败且未能确认恢复界面时，必须继续上抛
    import pytest
    monkeypatch.setattr(challenge_mod.ChallengeManager, "_recover_after_stellar_failure", staticmethod(lambda: False))
    with pytest.raises(RuntimeError, match="guide4 nav timeout"):
        mgr.run("memoryofchaos")


def test_character_list_matches_skin_variants():
    from PIL import Image
    from tasks.challenge.character_list import CharacterList

    auto = Mock()
    auto.find_element.side_effect = lambda path, *args, **kwargs: (
        ((100, 120), (180, 200)) if path.endswith("HyacineWarmCottonSkies.png") else None
    )
    clist = CharacterList(auto)
    frame = Image.new("RGB", (560, 766), (30, 30, 30))
    pos = clist._match("Hyacine", frame)
    assert pos is not None
    assert (pos.x, pos.y) == (140, 160)


def test_naked_and_missing_lc_characters_are_excluded_and_penalized():
    naked_jade = _char("翡翠", "智识", "量子", level=80, lc_level=0, relic_level=0)
    naked_jade["relics"] = {"sets": [], "pieces": []}
    naked_jade["stats"] = {
        "base": {"hp": {"total": 892}, "atk": {"total": 620}, "def": {"total": 450}, "spd": {"total": 103}},
        "advanced": {"crit_rate": 5.0, "crit_dmg": 50.0},
    }
    readiness, is_ready, _ = auto_team.equipment_readiness(naked_jade, "support")
    assert is_ready is False
    assert readiness < 0.15

    # 替换掉 SAMPLE_BOX 里的满配翡翠为裸装翡翠，大黑塔队绝不得选入裸装翡翠
    box = [c for c in SAMPLE_BOX if c["name"] != "翡翠"] + [naked_jade, _char("黑塔", "智识", "冰", eidolon=6)]
    teams = auto_team.build_teams_for_mode(box, "purefiction", team_count=2, assets_dir=None)
    picked = {m[0] for team in teams for m in team}
    assert "Jade" not in picked


def test_real_stats_support_scaling_sustain_inference_and_survival_floor():
    meta = auto_team.load_challenge_meta()

    # 1. 同角色高练度双暴/速度面板严格高于低练度面板
    strong = _char("飞霄", "巡猎", "风", eidolon=1)
    strong["stats"] = {
        "base": {"hp": {"total": 3100}, "atk": {"total": 2900}, "def": {"total": 1100}, "spd": {"total": 145}},
        "advanced": {"crit_rate": 85.0, "crit_dmg": 185.0},
        "damage": {"wind_dmg": 38.8},
    }
    weak = _char("飞霄", "巡猎", "风", eidolon=0, skill_level=4, relic_level=9)
    weak["stats"] = {
        "base": {"hp": {"total": 2400}, "atk": {"total": 1800}, "def": {"total": 900}, "spd": {"total": 112}},
        "advanced": {"crit_rate": 25.0, "crit_dmg": 75.0},
        "damage": {"wind_dmg": 0.0},
    }
    assert auto_team.investment_score(strong, char_key="Feixiao", role="dps", meta=meta) > (
        auto_team.investment_score(weak, char_key="Feixiao", role="dps", meta=meta) * 1.8
    )

    # 2. 知更鸟（高攻+低速翁瓦克）与花火（高暴伤+高速）均获得高额团队增幅，不再被误判低分
    robin = _char("知更鸟", "同谐", "物理")
    robin["stats"] = {
        "base": {"hp": {"total": 3446}, "atk": {"total": 3423}, "def": {"total": 1003}, "spd": {"total": 118}},
        "advanced": {"crit_rate": 20.0, "crit_dmg": 55.0, "energy_regen": 124.4},
    }
    sparkle = _char("花火", "同谐", "量子")
    sparkle["stats"] = {
        "base": {"hp": {"total": 4602}, "atk": {"total": 1446}, "def": {"total": 1568}, "spd": {"total": 141}},
        "advanced": {"crit_rate": 14.0, "crit_dmg": 192.8, "energy_regen": 119.4},
    }
    m_robin = auto_team._compute_character_metrics("Robin", robin, "support", meta)
    m_sparkle = auto_team._compute_character_metrics("Sparkle", sparkle, "support", meta)
    assert m_robin["support_amp"] >= 0.45
    assert m_sparkle["support_amp"] >= 0.45

    # 3. 欢愉/新命途带治疗加成躯干（如真珠或未知新角色）自动识别为生存位
    pearl = _char("真珠", "欢愉", "冰")
    pearl["stats"] = {
        "base": {"hp": {"total": 2865}, "atk": {"total": 1404}, "def": {"total": 3262}, "spd": {"total": 136}},
        "advanced": {"outgoing_healing": 34.5, "energy_regen": 124.4, "elation": 30.0},
    }
    assert auto_team.classify_role("Pearl", pearl, meta) == "sustain"
    unknown_healer = _char("未知欢愉奶", "欢愉", "风")
    unknown_healer["stats"] = {
        "base": {"hp": {"total": 5000}, "atk": {"total": 1400}, "def": {"total": 1200}, "spd": {"total": 140}},
        "advanced": {"outgoing_healing": 34.5},
    }
    assert auto_team.classify_role("UnknownHealer", unknown_healer, meta) == "sustain"

    # 4. 烧血充能主 C（遐蝶）配治疗位（风堇）显著优于配纯盾（符玄），且高行迹生存位显著优于低行迹生存位
    low_trace_av = _char("砂金", "存护", "虚数", skill_level=3)
    low_trace_av["stats"] = {
        "base": {"hp": {"total": 3331}, "atk": {"total": 1482}, "def": {"total": 2502}, "spd": {"total": 137}},
        "advanced": {},
    }
    full_hyacine = _char("风堇", "记忆", "风", skill_level=10)
    full_hyacine["stats"] = {
        "base": {"hp": {"total": 4904}, "atk": {"total": 1723}, "def": {"total": 1261}, "spd": {"total": 177}},
        "advanced": {"outgoing_healing": 34.5, "energy_regen": 119.4},
    }
    m_av = auto_team._compute_character_metrics("Aventurine", low_trace_av, "sustain", meta)
    m_hy = auto_team._compute_character_metrics("Hyacine", full_hyacine, "sustain", meta)
    assert m_hy["sustain_power"] > m_av["sustain_power"] * 2.0


def test_prefight_box_refresh_semantics_and_session_reuse(tmp_path):
    cache = tmp_path / "characters.json"
    # refresh_days=0（新默认）：超过 60 分钟判定过期，自动刷新；60 分钟内复用不重复导出
    old_2h = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    cache.write_text(json.dumps({"exported_at": old_2h, "complete": True, "characters": SAMPLE_BOX}), encoding="utf-8")

    exported = Mock()

    def refresh():
        cache.write_text(
            json.dumps({"exported_at": datetime.now(timezone.utc).isoformat(), "complete": True, "characters": SAMPLE_BOX}),
            encoding="utf-8",
        )
        exported()

    cfg = Mock()
    cfg.bound_account = None
    values = {
        "challenge_auto_team_enable": True,
        "challenge_auto_team_auto_export_enable": True,
        "challenge_auto_team_refresh_days": 0,
    }
    cfg.get_value.side_effect = lambda key, default=None: values.get(key, default)

    assert auto_team.needs_box_refresh(cfg, export_path=cache) is True
    chars = auto_team.load_exported_characters(cfg, export_path=cache, exporter=refresh)
    assert len(chars) == len(SAMPLE_BOX)
    exported.assert_called_once()

    # 刚刚导出完（<60 分钟），连续挑战下一个深渊应直接复用，不再重复导出
    assert auto_team.needs_box_refresh(cfg, export_path=cache) is False
    auto_team.load_exported_characters(cfg, export_path=cache, exporter=refresh)
    exported.assert_called_once()

    # refresh_days=-1：仅缺失时导出，即使缓存很旧也不重复导出
    cache.write_text(json.dumps({"exported_at": old_2h, "complete": True, "characters": SAMPLE_BOX}), encoding="utf-8")
    values["challenge_auto_team_refresh_days"] = -1
    assert auto_team.needs_box_refresh(cfg, export_path=cache) is False


def test_smart_four_tp_technique_plan_slot1_dps_and_no_conflict():
    meta = auto_team.load_challenge_meta()
    # 1) 记忆战舰：遐蝶 1 号位且作为 -1 开怪，风堇/昔涟/长夜月全部 1（满用 4 点秘技点）
    mem_team = [
        {"key": "Hyacine", "role": "sustain", "dps_output": 30.0},
        {"key": "Castorice", "role": "dps", "dps_output": 550.0},
        {"key": "Cyrene", "role": "support", "dps_output": 160.0},
        {"key": "Evernight", "role": "support", "dps_output": 110.0},
    ]
    plan = auto_team._format_challenge_team(mem_team, meta)
    assert plan[0][0] == "Castorice" and plan[0][1] == -1
    assert sum(abs(c) for _, c in plan) == 4
    assert {k: c for k, c in plan} == {"Castorice": -1, "Hyacine": 1, "Cyrene": 1, "Evernight": 1}

    # 2) 双领域冲突（昔涟 + 知更鸟，二者官方秘技均为「我方制造的领域效果最多存在1个」）：只保留优先级更高的昔涟领域
    dual_dim = [
        {"key": "Castorice", "role": "dps", "dps_output": 550.0},
        {"key": "Hyacine", "role": "sustain", "dps_output": 30.0},
        {"key": "Cyrene", "role": "support", "dps_output": 160.0},
        {"key": "Robin", "role": "support", "dps_output": 80.0},
    ]
    dim_plan = dict(auto_team._format_challenge_team(dual_dim, meta))
    assert dim_plan["Cyrene"] == 1
    assert dim_plan["Robin"] == 0

    # 3) 大黑塔（状态秘技主 C 坐 1 号位吃露莎卡）+ 远坂凛（攻击开怪副 C 做 -1）：4 点秘技全满且不提前开怪
    herta_team = [
        {"key": "Huohuo", "role": "sustain", "dps_output": 8.0},
        {"key": "TheHerta", "role": "dps", "dps_output": 300.0},
        {"key": "Tribbie", "role": "support", "dps_output": 130.0},
        {"key": "RinTohsaka", "role": "support", "dps_output": 150.0},
    ]
    herta_plan = auto_team._format_challenge_team(herta_team, meta)
    assert herta_plan[0][0] == "TheHerta" and herta_plan[0][1] == 1
    assert dict(herta_plan)["RinTohsaka"] == -1
    assert sum(abs(c) for _, c in herta_plan) == 4

    # 4) 欢愉战舰（星神★阿哈秘技为特殊领域非攻击开怪）：打满全部 4 点秘技（银狼LV.999 -1，真珠/爻光/阿哈 均为 1）
    elation_team = [
        {"key": "SilverWolfLV999", "role": "dps", "dps_output": 380.0},
        {"key": "Pearl", "role": "sustain", "dps_output": 28.0},
        {"key": "YaoGuang", "role": "support", "dps_output": 130.0},
        {"key": "AeonAha", "role": "support", "dps_output": 220.0},
    ]
    elation_plan = dict(auto_team._format_challenge_team(elation_team, meta))
    assert elation_plan == {"SilverWolfLV999": -1, "Pearl": 1, "YaoGuang": 1, "AeonAha": 1}

    # 5) 纯攻击开怪双 C（银狼LV.999 + 黄泉）：只允许唯一 -1 角色开怪，另一名攻击开怪位设 0 防止提前进战
    dual_atk = [
        {"key": "SilverWolfLV999", "role": "dps", "dps_output": 380.0},
        {"key": "Pearl", "role": "sustain", "dps_output": 28.0},
        {"key": "YaoGuang", "role": "support", "dps_output": 130.0},
        {"key": "Acheron", "role": "dps", "dps_output": 300.0},
    ]
    atk_plan = dict(auto_team._format_challenge_team(dual_atk, meta))
    assert atk_plan["SilverWolfLV999"] == -1
    assert atk_plan["Acheron"] == 0
    assert atk_plan["Pearl"] == 1 and atk_plan["YaoGuang"] == 1


def test_requires_any_enabler_missing_does_not_activate_archetype():
    meta = auto_team.load_challenge_meta()
    name_map = auto_team.load_character_name_map()

    def _mk(name, path, elem):
        c = _char(name, path, elem)
        k = auto_team.resolve_character_key(c, name_map, trailblazer_gender="stelle")
        role = auto_team.classify_role(k, c, meta)
        m = auto_team._compute_character_metrics(k, c, role, meta)
        m.update({"key": k, "role": role, "path": path, "element": elem, "mode_mult": 1.0})
        return m

    # 缺少核心开启位爻光时，火花+绯英+真珠+缇宝不得激活「欢愉战舰」并白嫖双核与模式红利
    no_yaoguang = [
        _mk("火花", "欢愉", "火"),
        _mk("绯英", "欢愉", "物理"),
        _mk("真珠", "欢愉", "冰"),
        _mk("缇宝", "同谐", "量子"),
    ]
    with_yaoguang = [
        _mk("火花", "欢愉", "火"),
        _mk("银狼LV.999", "欢愉", "虚数"),
        _mk("真珠", "欢愉", "冰"),
        _mk("爻光", "欢愉", "物理"),
    ]
    score_no, _ = auto_team.evaluate_team_composition(no_yaoguang, "memoryofchaos", meta=meta)
    score_yes, arch_yes = auto_team.evaluate_team_composition(with_yaoguang, "memoryofchaos", meta=meta)
    assert arch_yes == "欢愉战舰"
    assert score_yes > score_no * 1.25


def test_anti_oneshot_fuxuan_beats_slow_huohuo_while_castorice_keeps_true_healer():
    meta = auto_team.load_challenge_meta()
    name_map = auto_team.load_character_name_map()

    def _mk(name, path, elem, *, eidolon=0, hp=3200, atk=2800, spd=135, cr=70, cd=140, ohb=0):
        c = _char(name, path, elem, eidolon=eidolon)
        c["stats"] = {
            "base": {
                "hp": {"total": hp, "base": 1200, "extra": hp - 1200},
                "atk": {"total": atk, "base": 1200, "extra": atk - 1200},
                "def": {"total": 1200, "base": 600, "extra": 600},
                "spd": {"total": spd, "base": 100, "extra": spd - 100},
            },
            "advanced": {
                "crit_rate": cr, "crit_dmg": cd, "break_effect": 0.0,
                "outgoing_healing": ohb, "energy_regen": 119.4, "effect_hit_rate": 0.0,
                "effect_res": 0.0, "elation": 0.0,
            },
            "damage": {},
        }
        k = auto_team.resolve_character_key(c, name_map, trailblazer_gender="stelle")
        role = auto_team.classify_role(k, c, meta)
        m = auto_team._compute_character_metrics(k, c, role, meta)
        m.update({"key": k, "role": role, "path": path, "element": elem, "mode_mult": 1.0})
        return m

    herta = _mk("大黑塔", "智识", "冰", hp=3010, atk=3100, spd=144, cr=72, cd=120)
    tribbie = _mk("缇宝", "同谐", "量子", hp=6000, spd=88, cr=70, cd=150)
    rin = _mk("远坂凛", "智识", "量子", hp=3190, atk=2700, spd=140, cr=55, cd=170)
    slow_huohuo = _mk("藿藿", "丰饶", "风", hp=8500, spd=105, ohb=34.5)
    fuxuan_e2 = _mk("符玄", "存护", "量子", eidolon=2, hp=6600, spd=128)

    s_fuxuan, _ = auto_team.evaluate_team_composition([herta, fuxuan_e2, tribbie, rin], "memoryofchaos", meta=meta)
    s_huohuo, _ = auto_team.evaluate_team_composition([herta, slow_huohuo, tribbie, rin], "memoryofchaos", meta=meta)
    assert s_fuxuan > s_huohuo

    # 遐蝶等烧血充能主 C 必须搭配高频治疗位（风堇），符玄不可替代真奶
    castorice = _mk("遐蝶", "记忆", "量子", hp=8100, spd=87, cr=72, cd=176)
    cyrene = _mk("昔涟", "记忆", "冰", eidolon=2, hp=5500, spd=170, cr=45, cd=200)
    evernight = _mk("长夜月", "记忆", "冰", hp=5100, spd=137, cr=58, cd=185)
    hyacine = _mk("风堇", "记忆", "风", hp=4900, spd=175, ohb=34.5)
    s_cas_hya, _ = auto_team.evaluate_team_composition([castorice, hyacine, cyrene, evernight], "memoryofchaos", meta=meta)
    s_cas_fx, _ = auto_team.evaluate_team_composition([castorice, fuxuan_e2, cyrene, evernight], "memoryofchaos", meta=meta)
    assert s_cas_hya > s_cas_fx * 1.4


def test_trailblazer_free_e6_does_not_inflate_above_limited_five_star_harmony():
    meta = auto_team.load_challenge_meta()
    tb_e6 = _char("恒星", "欢愉", "雷", eidolon=6, is_trailblazer=True)
    robin_e0 = _char("知更鸟", "同谐", "物理", eidolon=0)
    m_tb = auto_team._compute_character_metrics("StelleElation", tb_e6, "support", meta)
    m_robin = auto_team._compute_character_metrics("Robin", robin_e0, "support", meta)
    assert m_robin["support_amp"] > m_tb["support_amp"]


def test_validate_meta_rejects_malformed_new_fields_and_preserves_good_cache(tmp_path):
    base = json.loads(auto_team.BUNDLED_META_PATH.read_text(encoding="utf-8"))
    assert auto_team._validate_meta(base) is True

    bad_cases = [
        {"support_amp_overrides": {"Robin": "124%"}},
        {"support_amp_overrides": {"Robin": True}},
        {"sustain_amp_overrides": {"FuXuan": {"base": "0.18"}}},
        {"sustain_eidolon_survival_bonus": {"FuXuan": {"min_eidolon": "2", "mult": 1.05}}},
        {"sustain_path_synergy": {"Pearl": {"path": "欢愉", "tiers": [["4", 1.22]]}}},
        {"specialist_support_rules": {"Cyrene": {"path": "记忆", "min_path_count": "2", "off_fit": 0.45}}},
        {"dps_path_requirements": {"TheHerta": {"path": "智识", "min_count": 2, "penalty": "0.76"}}},
        {"anti_synergy_pairs": [["Castorice", "Huohuo", "0.85"]]},
        {"weakness_implant_keys": [123]},
    ]
    for patch in bad_cases:
        bad = dict(base, **patch)
        assert auto_team._validate_meta(bad) is False, f"应拒绝非法字段：{patch}"

    # 已有正常缓存过期后，远程返回含 "124%" 的非法 JSON 时不得覆盖旧缓存
    cache = tmp_path / "challenge_meta.json"
    good_cached = dict(
        base,
        updated_at="2026-12-20",
        _source_url="https://example.invalid/meta.json",
        _fetched_at=(datetime.now(timezone.utc) - timedelta(days=10)).isoformat(),
    )
    cache.write_text(json.dumps(good_cached, ensure_ascii=False), encoding="utf-8")

    cfg = Mock()
    cfg.get_value.side_effect = lambda k, d=None: {
        "challenge_auto_team_meta_url": "https://example.invalid/meta.json",
        "challenge_auto_team_meta_refresh_days": 7,
    }.get(k, d)
    bad_remote = dict(base, updated_at="2027-01-01", support_amp_overrides={"Robin": "124%"})
    loaded = auto_team.load_challenge_meta(cfg, cache_path=cache, fetcher=lambda url: bad_remote)
    assert loaded["updated_at"] == "2026-12-20"
    assert loaded["support_amp_overrides"]["Robin"] == base["support_amp_overrides"]["Robin"]
    assert json.loads(cache.read_text(encoding="utf-8"))["updated_at"] == "2026-12-20"


def test_real_candidate_builder_propagates_hp_and_spd_for_low_hp_slow_healer_discount():
    def _mk_char(name, path, elem, *, hp=3010, atk=3100, spd=140, cr=72, cd=130, ohb=0.0):
        c = _char(name, path, elem)
        c["stats"] = {
            "base": {
                "hp": {"total": hp, "base": 1200, "extra": hp - 1200},
                "atk": {"total": atk, "base": 1200, "extra": atk - 1200},
                "def": {"total": 1200, "base": 600, "extra": 600},
                "spd": {"total": spd, "base": 100, "extra": spd - 100},
            },
            "advanced": {
                "crit_rate": cr, "crit_dmg": cd, "break_effect": 0.0,
                "outgoing_healing": ohb, "energy_regen": 119.4, "effect_hit_rate": 0.0,
                "effect_res": 0.0, "elation": 0.0,
            },
            "damage": {},
        }
        return c

    def _team_score_with_huohuo_spd(hh_spd: float) -> float:
        box = [
            _mk_char("大黑塔", "智识", "冰", hp=3010, atk=3100, spd=144),
            _mk_char("缇宝", "同谐", "量子", hp=6000, atk=1200, spd=88),
            _mk_char("远坂凛", "智识", "量子", hp=3190, atk=2700, spd=140),
            _mk_char("藿藿", "丰饶", "风", hp=8500, atk=1400, spd=hh_spd, ohb=34.5),
            # 凑满第 2 队让 build_ranked_plans_with_scores 走完整真实候选构建入口
            _mk_char("遐蝶", "记忆", "量子", hp=8100, atk=1200, spd=87),
            _mk_char("风堇", "记忆", "风", hp=5200, atk=1600, spd=175, ohb=34.5),
            _mk_char("昔涟", "记忆", "冰", hp=5500, atk=1400, spd=170),
            _mk_char("长夜月", "记忆", "冰", hp=5100, atk=1400, spd=137),
        ]
        plans = auto_team.build_ranked_plans_with_scores(
            box, "memoryofchaos", team_count=2, top_k=1, assets_dir=None
        )
        herta_team = next(d for d in plans[0]["details"] if "TheHerta" in d["members"])
        return herta_team["score"]

    # 105 速藿藿搭 3010 血大黑塔会触发 <120 速 0.86 折扣，且比 122 速（不触发折扣）出现明显断崖
    score_105 = _team_score_with_huohuo_spd(105.0)
    score_122 = _team_score_with_huohuo_spd(122.0)
    assert score_105 < score_122 * 0.84


def test_partial_refresh_failure_preserves_previous_complete_box_across_stage_resolves(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import tasks.challenge as challenge_mod

    cache = tmp_path / "characters.json"
    old_2h = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    cache.write_text(
        json.dumps({"exported_at": old_2h, "complete": True, "characters": SAMPLE_BOX}),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        auto_team.paths,
        "characters_path",
        lambda partial=False: str(tmp_path / ("characters.partial.json" if partial else "characters.json")),
    )

    # 模拟本次刷新只导出一部分角色，写入 complete=false
    class PartialExporter:
        def __init__(self, output, partial):
            self.output = output

        def run(self):
            with open(self.output, "w", encoding="utf-8") as fh:
                json.dump({"exported_at": datetime.now(timezone.utc).isoformat(), "complete": False, "characters": SAMPLE_BOX[:2]}, fh)

    monkeypatch.setattr("tasks.character_export.CharacterExport", PartialExporter)
    fake_cfg = Mock()
    fake_cfg.bound_account = None
    cfg_vals = {
        "challenge_auto_team_enable": True,
        "challenge_auto_team_auto_export_enable": True,
        "challenge_auto_team_refresh_days": 0,
        "challenge_auto_team_trailblazer_gender": "stelle",
    }
    fake_cfg.get_value.side_effect = lambda k, d=None: cfg_vals.get(k, d)
    monkeypatch.setattr(challenge_mod, "cfg", fake_cfg)
    monkeypatch.setattr(auto_team, "_is_multi_account_enabled", lambda: False)

    # 1) load_exported_characters 保留磁盘旧完整缓存并返回完整列表
    chars = auto_team.load_exported_characters(fake_cfg, allow_export=True)
    assert len(chars) == len(SAMPLE_BOX)
    on_disk = json.loads(cache.read_text(encoding="utf-8"))
    assert on_disk["complete"] is True
    assert len(on_disk["characters"]) == len(SAMPLE_BOX)

    # 2) ChallengeManager 刷新失败后，刷新回调与后续关卡解析都继续复用旧完整数据而非退回手动队
    mgr = object.__new__(challenge_mod.ChallengeManager)
    fake_mode = SimpleNamespace(
        team1=[["ManualA", -1]],
        team2=[["ManualB", -1]],
        level_range=[1, 4],
        stellar=SimpleNamespace(enabled=False, highest_level=4, team3=[["ManualC", -1]]),
    )
    monkeypatch.setattr(
        auto_team,
        "build_teams_for_mode",
        lambda c, mode, team_count=2, **kw: [
            [[f"Auto{t}_{i}", -1 if i == 0 else 1] for i in range(4)] for t in range(team_count)
        ],
    )
    mgr._apply_auto_team("purefiction", fake_mode)
    assert fake_mode._auto_team_refresh_box() is True
    assert fake_mode.team1[0][0] == "Auto0_0"
    fake_mode._auto_team_stage_resolver(auto_team.StageContext(), 2)
    assert fake_mode.team1[0][0] == "Auto0_0"
    assert fake_mode.team2[0][0] == "Auto1_0"


def test_corrupted_utf16_or_bad_bytes_cache_falls_back_to_manual_teams(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import tasks.challenge as challenge_mod

    cache = tmp_path / "characters.json"
    # 写入非法 UTF-8 / UTF-16 BOM 坏字节
    cache.write_bytes(b"\xff\xfe{\x00}\x00")
    monkeypatch.setattr(
        auto_team.paths,
        "characters_path",
        lambda partial=False: str(tmp_path / ("characters.partial.json" if partial else "characters.json")),
    )
    monkeypatch.setattr(auto_team, "_is_multi_account_enabled", lambda: False)

    fake_cfg = Mock()
    fake_cfg.bound_account = None
    cfg_vals = {
        "challenge_auto_team_enable": True,
        "challenge_auto_team_auto_export_enable": False,
        "challenge_auto_team_refresh_days": 0,
        "challenge_auto_team_trailblazer_gender": "stelle",
    }
    fake_cfg.get_value.side_effect = lambda k, d=None: cfg_vals.get(k, d)
    monkeypatch.setattr(challenge_mod, "cfg", fake_cfg)

    # 1) 关闭自动导出时，坏编码缓存返回空列表且不抛 UnicodeDecodeError
    assert auto_team.load_exported_characters(fake_cfg, allow_export=False) == []
    assert auto_team.needs_box_refresh(fake_cfg) is False

    # 2) 开启自动导出时，needs_box_refresh 将坏编码缓存判为需要刷新且不抛异常
    cfg_vals["challenge_auto_team_auto_export_enable"] = True
    assert auto_team.needs_box_refresh(fake_cfg) is True
    cfg_vals["challenge_auto_team_auto_export_enable"] = False

    # 3) ChallengeManager._apply_auto_team 遇到坏编码缓存安全回退手动队伍，不中断流程
    mgr = object.__new__(challenge_mod.ChallengeManager)
    manual_t1 = [["ManualA", -1]]
    manual_t2 = [["ManualB", -1]]
    manual_t3 = [["ManualC", -1]]
    fake_mode = SimpleNamespace(
        team1=list(manual_t1),
        team2=list(manual_t2),
        level_range=[1, 4],
        stellar=SimpleNamespace(enabled=False, highest_level=4, team3=list(manual_t3)),
    )
    mgr._apply_auto_team("memoryofchaos", fake_mode)
    assert fake_mode.team1 == manual_t1
    assert fake_mode.team2 == manual_t2
    assert fake_mode.stellar.team3 == manual_t3


def test_eidolon_breakpoints_unlock_mechanics_and_scale_value():
    meta = auto_team.load_challenge_meta()
    name_map = auto_team.load_character_name_map()

    def _mk(name, path, elem, *, eidolon=0, hp=3400, atk=2800, spd=135, cr=70, cd=140, ohb=0):
        c = _char(name, path, elem, eidolon=eidolon)
        c["stats"] = {
            "base": {
                "hp": {"total": hp, "base": 1200, "extra": hp - 1200},
                "atk": {"total": atk, "base": 1200, "extra": atk - 1200},
                "def": {"total": 1200, "base": 600, "extra": 600},
                "spd": {"total": spd, "base": 100, "extra": spd - 100},
            },
            "advanced": {
                "crit_rate": cr, "crit_dmg": cd, "break_effect": 0.0,
                "outgoing_healing": ohb, "energy_regen": 119.4, "effect_hit_rate": 0.0,
                "effect_res": 0.0, "elation": 0.0,
            },
            "damage": {},
        }
        k = auto_team.resolve_character_key(c, name_map, trailblazer_gender="stelle")
        role = auto_team.classify_role(k, c, meta)
        m = auto_team._compute_character_metrics(k, c, role, meta)
        m.update({"key": k, "role": role, "path": path, "element": elem, "mode_mult": 1.0})
        return m

    # 1) 昔涟 E2 放宽跨体系专拐折扣并显著提升团队真伤增幅，E2 昔涟跨队远强于 E0 昔涟跨队
    herta = _mk("大黑塔", "智识", "冰", hp=3010, atk=3100, spd=144)
    rin = _mk("远坂凛", "智识", "量子", hp=3190, atk=2700, spd=140)
    fuxuan = _mk("符玄", "存护", "量子", eidolon=4, hp=6600, spd=130)
    cyrene_e0 = _mk("昔涟", "记忆", "冰", eidolon=0, hp=5500, spd=170)
    cyrene_e2 = _mk("昔涟", "记忆", "冰", eidolon=2, hp=5500, spd=170)
    assert cyrene_e0["eidolon_relax_off_fit"] is None
    assert cyrene_e2["eidolon_relax_off_fit"] >= 0.85
    s_off_e0, _ = auto_team.evaluate_team_composition([herta, fuxuan, rin, cyrene_e0], "memoryofchaos", meta=meta)
    s_off_e2, _ = auto_team.evaluate_team_composition([herta, fuxuan, rin, cyrene_e2], "memoryofchaos", meta=meta)
    assert s_off_e2 > s_off_e0 * 1.18

    # 2) 黄泉 E2 将 3 虚无（自身+2名虚无队友）门槛降为 2 虚无（自身+1名虚无队友），配单虚无+同谐拐时不再吃 0.80 惩罚
    ach_e0 = _mk("黄泉", "虚无", "雷", eidolon=0)
    ach_e2 = _mk("黄泉", "虚无", "雷", eidolon=2)
    jiaoqiu = _mk("椒丘", "虚无", "火")
    sparkle = _mk("花火", "同谐", "量子", cd=190)
    assert ach_e0["eidolon_dps_path_min_count"] is None
    assert ach_e2["eidolon_dps_path_min_count"] == 2
    s_ach_e0, _ = auto_team.evaluate_team_composition([ach_e0, fuxuan, jiaoqiu, sparkle], "memoryofchaos", meta=meta)
    s_ach_e2, _ = auto_team.evaluate_team_composition([ach_e2, fuxuan, jiaoqiu, sparkle], "memoryofchaos", meta=meta)
    # 若 E2 生效，既免除 0.80 惩罚又叠加星魂质变，增幅应明显超过单纯线性星魂倍率（1.18x）
    assert s_ach_e2 > s_ach_e0 * 1.65

    # 3) 流萤 E1 解除耗点标记，与另一耗点队友同队时不再触发双耗点 SP 惩罚
    ff_e0 = _mk("流萤", "毁灭", "火", eidolon=0)
    ff_e1 = _mk("流萤", "毁灭", "火", eidolon=1)
    assert ff_e0["eidolon_clear_sp_hungry"] is False
    assert ff_e1["eidolon_clear_sp_hungry"] is True

    # 4) 符玄 E4 与防秒杀机制：3010 血脆皮主 C（大黑塔）在混沌回忆中配真减伤防秒杀 E4 符玄高于纯奶灵砂
    lingsha_e0 = _mk("灵砂", "丰饶", "火", eidolon=0, hp=3950, atk=2600, spd=145, ohb=34.5)
    tribbie = _mk("缇宝", "同谐", "量子", hp=6000, spd=88)
    s_fx4, _ = auto_team.evaluate_team_composition([herta, fuxuan, tribbie, rin], "memoryofchaos", meta=meta)
    s_ls0, _ = auto_team.evaluate_team_composition([herta, lingsha_e0, tribbie, rin], "memoryofchaos", meta=meta)
    assert s_fx4 > s_ls0

    # 5) eidolon_breakpoints 非法 schema 必须被 _validate_meta 拒绝
    base_meta = json.loads(auto_team.BUNDLED_META_PATH.read_text(encoding="utf-8"))
    for bad_eb in (
        {"Cyrene": {"7": {"support_mult": 1.2}}},
        {"Cyrene": {"2": {"support_mult": True}}},
        {"Cyrene": {"2": {"support_mult": -1.0}}},
        {"Cyrene": {"2": {"relax_specialist_off_fit": "0.88"}}},
        {"Acheron": {"2": {"dps_path_min_count": True}}},
        {"Firefly": {"1": {"clear_sp_hungry": "yes"}}},
    ):
        assert auto_team._validate_meta(dict(base_meta, eidolon_breakpoints=bad_eb)) is False

    # 6) 固定面板双 DoT 队：输出位卡芙卡的团队星魂增幅（support_mult）在固定个人 dps_mult 时仍真实提升队伍总分
    base_meta_zero_aura = json.loads(auto_team.BUNDLED_META_PATH.read_text(encoding="utf-8"))
    base_meta_zero_aura["eidolon_breakpoints"]["Kafka"]["1"] = {"dps_mult": 1.14}
    base_meta_zero_aura["eidolon_breakpoints"]["Kafka"]["2"] = {"dps_mult": 1.08}
    base_meta_with_aura = json.loads(auto_team.BUNDLED_META_PATH.read_text(encoding="utf-8"))
    base_meta_with_aura["eidolon_breakpoints"]["Kafka"]["1"] = {"dps_mult": 1.14, "support_mult": 1.12}
    base_meta_with_aura["eidolon_breakpoints"]["Kafka"]["2"] = {"dps_mult": 1.08, "support_mult": 1.12}

    def _mk_with(meta_obj, name, path, elem, *, eidolon=0):
        c = _char(name, path, elem, eidolon=eidolon)
        k = auto_team.resolve_character_key(c, name_map, trailblazer_gender="stelle")
        role = auto_team.classify_role(k, c, meta_obj)
        m = auto_team._compute_character_metrics(k, c, role, meta_obj)
        m.update({"key": k, "role": role, "path": path, "element": elem, "mode_mult": 1.0})
        return m

    dot_no_aura = [
        _mk_with(base_meta_zero_aura, "卡芙卡", "虚无", "雷", eidolon=2),
        _mk_with(base_meta_zero_aura, "黑天鹅", "虚无", "风", eidolon=0),
        _mk_with(base_meta_zero_aura, "阮·梅", "同谐", "冰", eidolon=0),
        _mk_with(base_meta_zero_aura, "藿藿", "丰饶", "风", eidolon=0),
    ]
    dot_with_aura = [
        _mk_with(base_meta_with_aura, "卡芙卡", "虚无", "雷", eidolon=2),
        _mk_with(base_meta_with_aura, "黑天鹅", "虚无", "风", eidolon=0),
        _mk_with(base_meta_with_aura, "阮·梅", "同谐", "冰", eidolon=0),
        _mk_with(base_meta_with_aura, "藿藿", "丰饶", "风", eidolon=0),
    ]
    s_no_aura, _ = auto_team.evaluate_team_composition(dot_no_aura, "memoryofchaos", meta=base_meta_zero_aura)
    s_with_aura, _ = auto_team.evaluate_team_composition(dot_with_aura, "memoryofchaos", meta=base_meta_with_aura)
    assert s_with_aura > s_no_aura * 1.06

    # 6b) 卡芙卡单主 C 搭配同体系 DoT 辅助（桑博/桂乃芬，role=support 且非 is_sub_dps）时，团队 DoT 光环同样生效
    dot_sampo_no_aura = [
        _mk_with(base_meta_zero_aura, "卡芙卡", "虚无", "雷", eidolon=2),
        _mk_with(base_meta_zero_aura, "桑博", "虚无", "风", eidolon=0),
        _mk_with(base_meta_zero_aura, "阮·梅", "同谐", "冰", eidolon=0),
        _mk_with(base_meta_zero_aura, "藿藿", "丰饶", "风", eidolon=0),
    ]
    dot_sampo_with_aura = [
        _mk_with(base_meta_with_aura, "卡芙卡", "虚无", "雷", eidolon=2),
        _mk_with(base_meta_with_aura, "桑博", "虚无", "风", eidolon=0),
        _mk_with(base_meta_with_aura, "阮·梅", "同谐", "冰", eidolon=0),
        _mk_with(base_meta_with_aura, "藿藿", "丰饶", "风", eidolon=0),
    ]
    assert dot_sampo_with_aura[1]["role"] == "support" and not dot_sampo_with_aura[1]["is_sub_dps"]
    s_sampo_no, _ = auto_team.evaluate_team_composition(dot_sampo_no_aura, "memoryofchaos", meta=base_meta_zero_aura)
    s_sampo_yes, _ = auto_team.evaluate_team_composition(dot_sampo_with_aura, "memoryofchaos", meta=base_meta_with_aura)
    assert s_sampo_yes > s_sampo_no * 1.05

    # 反例：卡芙卡队内无其他 DoT 队友时，不重复计入团队 DoT 光环
    dot_solo_no_aura = [
        _mk_with(base_meta_zero_aura, "卡芙卡", "虚无", "雷", eidolon=2),
        _mk_with(base_meta_zero_aura, "停云", "同谐", "雷", eidolon=0),
        _mk_with(base_meta_zero_aura, "阮·梅", "同谐", "冰", eidolon=0),
        _mk_with(base_meta_zero_aura, "藿藿", "丰饶", "风", eidolon=0),
    ]
    dot_solo_with_aura = [
        _mk_with(base_meta_with_aura, "卡芙卡", "虚无", "雷", eidolon=2),
        _mk_with(base_meta_with_aura, "停云", "同谐", "雷", eidolon=0),
        _mk_with(base_meta_with_aura, "阮·梅", "同谐", "冰", eidolon=0),
        _mk_with(base_meta_with_aura, "藿藿", "丰饶", "风", eidolon=0),
    ]
    s_solo_no, _ = auto_team.evaluate_team_composition(dot_solo_no_aura, "memoryofchaos", meta=base_meta_zero_aura)
    s_solo_yes, _ = auto_team.evaluate_team_composition(dot_solo_with_aura, "memoryofchaos", meta=base_meta_with_aura)
    assert s_solo_yes == pytest.approx(s_solo_no)

    # 6c) 实际 DoT 受益能力与面板缩放 profile 解耦：
    # 高命中（EHR>=60%）佩拉即使被面板推断为 dot，也不得误触发卡芙卡团队 DoT 光环；
    # 相反，双暴希露瓦虽为 crit_atk 面板，但具备触电 DoT，应正常受益于卡芙卡团队 DoT 光环
    def _mk_with_stats(meta_obj, name, path, elem, *, eidolon=0, ehr=0.0, cr=60.0, cd=120.0):
        c = _char(name, path, elem, eidolon=eidolon)
        c["stats"] = {
            "base": {
                "hp": {"total": 3400, "base": 1200, "extra": 2200},
                "atk": {"total": 2600, "base": 1200, "extra": 1400},
                "def": {"total": 1100, "base": 600, "extra": 500},
                "spd": {"total": 140, "base": 100, "extra": 40},
            },
            "advanced": {
                "crit_rate": cr, "crit_dmg": cd, "break_effect": 0.0,
                "outgoing_healing": 0.0, "energy_regen": 119.4, "effect_hit_rate": ehr,
                "effect_res": 0.0, "elation": 0.0,
            },
            "damage": {},
        }
        k = auto_team.resolve_character_key(c, name_map, trailblazer_gender="stelle")
        role = auto_team.classify_role(k, c, meta_obj)
        m = auto_team._compute_character_metrics(k, c, role, meta_obj)
        m.update({"key": k, "role": role, "path": path, "element": elem, "mode_mult": 1.0})
        return m

    pela_no = [
        _mk_with_stats(base_meta_zero_aura, "卡芙卡", "虚无", "雷", eidolon=2, ehr=40.0),
        _mk_with_stats(base_meta_zero_aura, "佩拉", "虚无", "冰", eidolon=6, ehr=75.0),
        _mk_with_stats(base_meta_zero_aura, "阮·梅", "同谐", "冰", eidolon=0),
        _mk_with_stats(base_meta_zero_aura, "藿藿", "丰饶", "风", eidolon=0),
    ]
    pela_yes = [
        _mk_with_stats(base_meta_with_aura, "卡芙卡", "虚无", "雷", eidolon=2, ehr=40.0),
        _mk_with_stats(base_meta_with_aura, "佩拉", "虚无", "冰", eidolon=6, ehr=75.0),
        _mk_with_stats(base_meta_with_aura, "阮·梅", "同谐", "冰", eidolon=0),
        _mk_with_stats(base_meta_with_aura, "藿藿", "丰饶", "风", eidolon=0),
    ]
    assert pela_yes[1]["profile"] == "dot"
    s_pela_no, _ = auto_team.evaluate_team_composition(pela_no, "memoryofchaos", meta=base_meta_zero_aura)
    s_pela_yes, _ = auto_team.evaluate_team_composition(pela_yes, "memoryofchaos", meta=base_meta_with_aura)
    assert s_pela_yes == pytest.approx(s_pela_no)

    serval_no = [
        _mk_with_stats(base_meta_zero_aura, "卡芙卡", "虚无", "雷", eidolon=2, ehr=40.0),
        _mk_with_stats(base_meta_zero_aura, "希露瓦", "智识", "雷", eidolon=6, cr=72.0, cd=145.0),
        _mk_with_stats(base_meta_zero_aura, "阮·梅", "同谐", "冰", eidolon=0),
        _mk_with_stats(base_meta_zero_aura, "藿藿", "丰饶", "风", eidolon=0),
    ]
    serval_yes = [
        _mk_with_stats(base_meta_with_aura, "卡芙卡", "虚无", "雷", eidolon=2, ehr=40.0),
        _mk_with_stats(base_meta_with_aura, "希露瓦", "智识", "雷", eidolon=6, cr=72.0, cd=145.0),
        _mk_with_stats(base_meta_with_aura, "阮·梅", "同谐", "冰", eidolon=0),
        _mk_with_stats(base_meta_with_aura, "藿藿", "丰饶", "风", eidolon=0),
    ]
    assert serval_yes[1]["profile"] == "crit_atk"
    s_serval_no, _ = auto_team.evaluate_team_composition(serval_no, "memoryofchaos", meta=base_meta_zero_aura)
    s_serval_yes, _ = auto_team.evaluate_team_composition(serval_yes, "memoryofchaos", meta=base_meta_with_aura)
    assert s_serval_yes > s_serval_no * 1.05

    # 7) 条件返还战技点（Archer E1 / 布洛妮娅 E1）不再移除耗点标记，与流萤 E1 无条件不耗点区分
    archer_e1 = _mk("Archer", "巡猎", "量子", eidolon=1)
    bronya_e1 = _mk("布洛妮娅", "同谐", "风", eidolon=1)
    assert archer_e1["eidolon_clear_sp_hungry"] is False
    assert bronya_e1["eidolon_clear_sp_hungry"] is False


def test_kqm_fribbels_combat_equations_level_lc_relic_and_preset_coexistence(monkeypatch):
    """验证社区标准（KQM / Fribbels）防御/抗性/双暴/击破/行迹公式、光锥叠影、遗器套装与预设编队共存。"""
    from types import SimpleNamespace
    import tasks.challenge as challenge_mod
    from tasks.challenge import combat_model
    from tasks.challenge.presets import PresetTeam

    # 1) 防御乘区：等级越高 DEFMult 越高；减防/无视防御在 0->40%->80% 呈现超线性递增且上限 100%
    d_lv60 = combat_model.calc_def_mult(60, 0.0)
    d_lv80 = combat_model.calc_def_mult(80, 0.0)
    d_def40 = combat_model.calc_def_mult(80, 40.0)
    d_def80 = combat_model.calc_def_mult(80, 80.0)
    assert d_lv80 > d_lv60
    assert (d_def80 / d_def40) > (d_def40 / d_lv80)
    assert combat_model.calc_def_mult(80, 120.0) == pytest.approx(1.0)

    # 2) 双暴乘区封顶 100% 暴击率（防溢暴虚高）；击破等级曲线与行迹 Lv1/10/12 曲线严格递增
    assert combat_model.calc_crit_mult(130.0, 200.0) == pytest.approx(combat_model.calc_crit_mult(100.0, 200.0))
    assert combat_model.calc_break_level_mult(80) == pytest.approx(3767.55)
    assert combat_model.calc_break_level_mult(80) > combat_model.calc_break_level_mult(70) * 1.35
    tm1 = combat_model.calc_trace_multiplier([{"type": "战技", "level": 1}])
    tm10 = combat_model.calc_trace_multiplier([{"type": "战技", "level": 10}])
    tm12 = combat_model.calc_trace_multiplier([{"type": "战技", "level": 12}])
    assert tm1 == pytest.approx(0.50) and tm10 == pytest.approx(1.00) and tm12 > tm10

    # 3) 光锥被动与叠影（含 OCR 标点差异「当第一声阿哈：响起」）：专武高叠影显著优于白板光锥
    meta = auto_team.load_challenge_meta()
    name_map = auto_team.load_character_name_map()

    def _mk_full(name, path, elem, *, lc_name="白板光锥", lc_s=1, sets=None):
        c = _char(name, path, elem)
        c["light_cone"] = {"name": lc_name, "level": 80, "superimposition": lc_s}
        c["relics"]["sets"] = sets or []
        k = auto_team.resolve_character_key(c, name_map, trailblazer_gender="stelle")
        role = auto_team.classify_role(k, c, meta)
        m = auto_team._compute_character_metrics(k, c, role, meta)
        m.update({"key": k, "role": role, "path": path, "element": elem, "mode_mult": 1.0, "char": c})
        return m

    team_blank = [
        _mk_full("银狼LV.999", "欢愉", "虚数"),
        _mk_full("真珠", "欢愉", "冰"),
        _mk_full("爻光", "欢愉", "物理"),
        _mk_full("星神★阿哈", "欢愉", "量子"),
    ]
    team_bis_gear = [
        _mk_full("银狼LV.999", "欢愉", "虚数", lc_name="欢迎来到银河城", lc_s=1, sets=[{"name": "闪耀功勋的魔法少女", "pieces": 4}, {"name": "零号关卡朋克洛德", "pieces": 2}]),
        _mk_full("真珠", "欢愉", "冰", lc_name="菇菇嘎嘎历险记", lc_s=5, sets=[{"name": "戏梦点星的伶人", "pieces": 4}]),
        _mk_full("爻光", "欢愉", "物理", lc_name="菇菇嘎嘎历险记", lc_s=5, sets=[{"name": "应天涉远的卜者", "pieces": 4}]),
        _mk_full("星神★阿哈", "欢愉", "量子", lc_name="当第一声阿哈：响起", lc_s=1, sets=[{"name": "戏梦点星的伶人", "pieces": 4}]),
    ]
    s_blank, _ = auto_team.evaluate_team_composition(team_blank, "memoryofchaos", meta=meta)
    s_bis, _ = auto_team.evaluate_team_composition(team_bis_gear, "memoryofchaos", meta=meta)
    assert s_bis > s_blank * 1.45

    # 4) 与上游 #1491 PresetTeam 共存：关闭自动配队或自动配队回退时不得对 PresetTeam 调用 list() 抛异常
    preset1 = PresetTeam("预设队1", [["Castorice", -1]])
    preset2 = PresetTeam("预设队2", [["Firefly", -1]])
    preset3 = PresetTeam("预设队3", [["TheHerta", -1]])
    ran = []

    class FakePresetMode:
        def __init__(self):
            self.team1 = preset1
            self.team2 = preset2
            self.level_range = [1, 4]
            self.stellar = SimpleNamespace(enabled=False, highest_level=4, team3=preset3)

        def run(self):
            ran.append((self.team1, self.team2, self.stellar.team3))
            return True

    mgr = object.__new__(challenge_mod.ChallengeManager)
    mgr.game_modes = {"purefiction": FakePresetMode()}
    monkeypatch.setattr(challenge_mod.cfg, "get_value", lambda k, d=None: False)
    assert mgr.run("purefiction") is True
    assert ran == [(preset1, preset2, preset3)]


def test_combat_model_p2_regressions(monkeypatch):
    """回归覆盖 8 项审查边界：预设回退保类型、跨命途光锥门控、双核弱点上下文、战技点去重、击破通道、忆灵门控、天国@直播间与舞舞舞开大绑定。"""
    from types import SimpleNamespace
    import tasks.challenge as challenge_mod
    from tasks.challenge import combat_model
    from tasks.challenge.presets import PresetTeam

    meta = auto_team.load_challenge_meta()
    name_map = auto_team.load_character_name_map()

    def _mk_entry(name, path, elem, *, lc=None, sets=None, spd=134.0, err=100.0, be=20.0, cr=70.0, cd=140.0, atk=2800.0, hp=3400.0):
        c = _char(name, path, elem)
        c["light_cone"] = lc if lc is not None else {"name": "白板光锥", "path": path, "level": 80, "superimposition": 1}
        c["relics"]["sets"] = sets or []
        c["stats"] = {
            "base": {
                "hp": {"total": hp, "base": 1100.0, "extra": max(hp - 1100.0, 0.0)},
                "atk": {"total": atk, "base": 1200.0, "extra": max(atk - 1200.0, 0.0)},
                "def": {"total": 1100.0, "base": 600.0, "extra": 500.0},
                "spd": {"total": spd, "base": 100.0, "extra": max(spd - 100.0, 0.0)},
            },
            "advanced": {
                "crit_rate": cr, "crit_dmg": cd, "break_effect": be,
                "energy_regen": err, "effect_hit_rate": 70.0 if path == "虚无" else 10.0,
            },
        }
        k = auto_team.resolve_character_key(c, name_map, trailblazer_gender="stelle")
        role = auto_team.classify_role(k, c, meta)
        m = auto_team._compute_character_metrics(k, c, role, meta)
        m.update({"key": k, "role": role, "path": path, "element": elem, "mode_mult": 1.0, "char": c})
        return m

    # 1) 开启自动配队但无可用角色缓存时，回退必须完整保留 PresetTeam 类型、名称及星启空角色栏合法预设
    preset1 = PresetTeam("星启一队", [["Castorice", -1]])
    preset2 = PresetTeam("星启二队", [["Firefly", -1]])
    preset3 = PresetTeam("星启空栏三队", [["", 0]])
    captured = []

    class FakeFallbackMode:
        def __init__(self):
            self.team1 = preset1
            self.team2 = preset2
            self.level_range = [1, 4]
            self.stellar = SimpleNamespace(enabled=True, highest_level=4, team3=preset3)

        def run(self):
            captured.append((self.team1, self.team2, self.stellar.team3))
            return True

    mgr = object.__new__(challenge_mod.ChallengeManager)
    mgr.game_modes = {"purefiction": FakeFallbackMode()}
    monkeypatch.setattr(challenge_mod, "load_exported_characters", lambda cfg, allow_export=False: [])
    monkeypatch.setattr(
        challenge_mod.cfg,
        "get_value",
        lambda k, d=None: True if k == "challenge_auto_team_enable" else (False if k == "challenge_auto_team_auto_export_enable" else d),
    )
    assert mgr.run("purefiction") is True
    fb1, fb2, fb3 = captured[0]
    assert isinstance(fb1, PresetTeam) and fb1.name == "星启一队"
    assert isinstance(fb2, PresetTeam) and fb2.name == "星启二队"
    assert isinstance(fb3, PresetTeam) and fb3.name == "星启空栏三队" and fb3 == [["", 0]]

    # 2) 跨命途光锥被动门控：虚无佩拉带同谐「舞！舞！舞！」不得激活被动（单卡与队伍均归零）
    ddd_wrong = {"name": "舞！舞！舞！", "path": "同谐", "level": 80, "superimposition": 5}
    ddd_right = {"name": "舞！舞！舞！", "path": "同谐", "level": 80, "superimposition": 5}
    mod_wrong = combat_model.get_light_cone_modifiers(ddd_wrong, role="support", char_path="虚无")
    mod_right = combat_model.get_light_cone_modifiers(ddd_right, role="support", char_path="同谐")
    assert mod_wrong.team_aa_per_ult == 0.0
    assert mod_right.team_aa_per_ult == pytest.approx(0.24)
    pela_ddd = _mk_entry("佩拉", "虚无", "冰", lc=ddd_wrong)
    pela_blank = _mk_entry("佩拉", "虚无", "冰", lc={"name": "白板光锥", "path": "同谐", "level": 80, "superimposition": 5})
    assert pela_ddd["overall"] == pytest.approx(pela_blank["overall"])

    # 3) 节点弱点评分必须沿用已识别的 DoT 双核上下文（副 C 权重 0.80 而非 0.22）
    dot_team = [
        _mk_entry("卡芙卡", "虚无", "雷", atk=3600.0),
        _mk_entry("黑天鹅", "虚无", "风", atk=3400.0),
        _mk_entry("阮·梅", "同谐", "冰"),
        _mk_entry("藿藿", "丰饶", "风"),
    ]
    w_wind = auto_team._weakness_multiplier_for_node(dot_team, {"风"}, "memoryofchaos", meta)
    w_fire = auto_team._weakness_multiplier_for_node(dot_team, {"火"}, "memoryofchaos", meta)
    assert w_wind > w_fire * 1.08
    # 直接校验与传入相同 synergistic_dual_keys 的完整模拟比值一致，且显著高于丢失双核上下文（副 C 权重退化为 0.22）的旧比值
    ctx = auto_team._analyze_team_context(dot_team, "memoryofchaos", meta)
    assert "BlackSwan" in ctx["synergistic_dual_keys"]
    s0 = combat_model.simulate_team_damage(
        dot_team, "memoryofchaos", meta=meta, node_weaknesses=None,
        support_fit_fn=ctx["support_fit_fn"], synergistic_dual_keys=ctx["synergistic_dual_keys"],
        archetype_enabler_ok=ctx["best_pkg_enabler_ok"],
    )["total_team_damage"]
    s1 = combat_model.simulate_team_damage(
        dot_team, "memoryofchaos", meta=meta, node_weaknesses={"风"},
        support_fit_fn=ctx["support_fit_fn"], synergistic_dual_keys=ctx["synergistic_dual_keys"],
        archetype_enabler_ok=ctx["best_pkg_enabler_ok"],
    )["total_team_damage"]
    s0_no_dual = combat_model.simulate_team_damage(dot_team, "memoryofchaos", meta=meta, node_weaknesses=None)["total_team_damage"]
    s1_no_dual = combat_model.simulate_team_damage(dot_team, "memoryofchaos", meta=meta, node_weaknesses={"风"})["total_team_damage"]
    assert w_wind == pytest.approx(s1 / s0)
    assert w_wind > (s1_no_dual / s0_no_dual) + 0.03

    # 4) 角色本体产点能力不得再被计入 sp_bonus_from_gear（避免罗刹等被重复计数绕过缺点惩罚）
    sp_hungry_team = [
        _mk_entry("丹恒•饮月", "毁灭", "虚数"),
        _mk_entry("布洛妮娅", "同谐", "风"),
        _mk_entry("驭空", "同谐", "虚数"),
        _mk_entry("罗刹", "丰饶", "虚数"),
    ]
    sim_no_sp_gear = combat_model.simulate_team_damage(sp_hungry_team, "memoryofchaos", meta=meta)
    assert sim_no_sp_gear["sp_bonus_from_gear"] == pytest.approx(0.0)
    # 换成携带「回到大地的飞行」产点光锥后，sp_bonus_from_gear 才应反映装备增量
    sp_hungry_with_lc = list(sp_hungry_team)
    sp_hungry_with_lc[1] = _mk_entry(
        "布洛妮娅", "同谐", "风",
        lc={"name": "回到大地的飞行", "path": "同谐", "level": 80, "superimposition": 1},
    )
    sim_with_sp_gear = combat_model.simulate_team_damage(sp_hungry_with_lc, "memoryofchaos", meta=meta)
    assert sim_with_sp_gear["sp_bonus_from_gear"] >= 0.45

    # 5) 「勿忘她的火焰」仅增益击破伤害乘区，不给直伤主 C 增加普通增伤
    flame_lc = {"name": "勿忘她的火焰", "path": "虚无", "level": 80, "superimposition": 1}
    blank_nihility_lc = {"name": "白板光锥", "path": "虚无", "level": 80, "superimposition": 1}
    break_no = [
        _mk_entry("流萤", "毁灭", "火", be=260.0),
        _mk_entry("大丽花", "虚无", "火", be=180.0, lc=blank_nihility_lc),
        _mk_entry("阮·梅", "同谐", "冰", be=180.0),
        _mk_entry("灵砂", "丰饶", "火", be=160.0),
    ]
    break_yes = [break_no[0], _mk_entry("大丽花", "虚无", "火", be=180.0, lc=flame_lc), break_no[2], break_no[3]]
    crit_no = [
        _mk_entry("Archer", "巡猎", "量子", cr=85.0, cd=180.0),
        _mk_entry("大丽花", "虚无", "火", be=180.0, lc=blank_nihility_lc),
        _mk_entry("花火", "同谐", "量子", cd=200.0),
        _mk_entry("符玄", "存护", "量子"),
    ]
    crit_yes = [crit_no[0], _mk_entry("大丽花", "虚无", "火", be=180.0, lc=flame_lc), crit_no[2], crit_no[3]]
    sim_b0 = combat_model.simulate_team_damage(break_no, "memoryofchaos", meta=meta)
    sim_b1 = combat_model.simulate_team_damage(break_yes, "memoryofchaos", meta=meta)
    sim_c0 = combat_model.simulate_team_damage(crit_no, "memoryofchaos", meta=meta)
    sim_c1 = combat_model.simulate_team_damage(crit_yes, "memoryofchaos", meta=meta)
    # 击破主 C 流萤按大丽花装备完整度吃到 +32% 击破伤害；直伤主 C Archer 的个人伤害完全不变
    expected_break_mult = 1.0 + 0.32 * min(break_yes[1]["readiness"], 1.0)
    assert sim_b1["member_damages"][0] == pytest.approx(sim_b0["member_damages"][0] * expected_break_mult, rel=1e-4)
    assert sim_c1["member_damages"][0] == pytest.approx(sim_c0["member_damages"][0], rel=1e-6)

    # 6) 需要自身忆灵的套装（永恒之地翁法罗斯 / 再创天地 / 凯歌祝捷）在非记忆角色（含普通召唤物角色）上不得生效
    non_memo_char = {
        "relics": {
            "sets": [
                {"name": "再创天地的救世主", "pieces": 4},
                {"name": "凯歌祝捷的英豪", "pieces": 4},
                {"name": "永恒之地翁法罗斯", "pieces": 2},
                {"name": "奇想蕉乐园", "pieces": 2},
            ]
        }
    }
    mod_summon_only = combat_model.get_relic_set_modifiers(
        non_memo_char, spd=134.0, hp=3500.0, atk=2800.0, cr=70.0, be=0.0, elation=0.0,
        has_memosprite=False, has_summon_or_memo=True,
    )
    assert mod_summon_only.team_dmg_pct == 0.0
    assert mod_summon_only.hp_pct == 0.0
    assert mod_summon_only.spd_pct == 0.0
    assert not any(tag == "relic:永恒之地" for tag, _, _ in mod_summon_only.unique_team_effects)
    assert mod_summon_only.cd == pytest.approx(32.0)  # 奇想蕉乐园（召唤物）正常生效，凯歌祝捷（忆灵）不生效

    mod_memo = combat_model.get_relic_set_modifiers(
        non_memo_char, spd=134.0, hp=3500.0, atk=2800.0, cr=70.0, be=0.0, elation=0.0,
        has_memosprite=True, has_summon_or_memo=True,
    )
    assert mod_memo.team_dmg_pct == pytest.approx(15.0)
    assert mod_memo.hp_pct == pytest.approx(24.0)
    assert mod_memo.spd_pct == pytest.approx(6.0)
    assert mod_memo.cd == pytest.approx(62.0)  # 凯歌祝捷 30 + 奇想蕉乐园 32
    assert any(tag == "relic:永恒之地" and val == pytest.approx(8.0) for tag, _, val in mod_memo.unique_team_effects)

    # 7) 正式导出名「天国@直播间」正确命中 2 件套，且仅对单回合可耗 >=3 战技点的角色生效（飞霄不触发，Archer/火花触发）
    livestream_char = {"relics": {"sets": [{"name": "天国@直播间", "pieces": 2}]}}
    mod_live_ok = combat_model.get_relic_set_modifiers(
        livestream_char, spd=134.0, hp=3200.0, atk=2800.0, cr=80.0, be=0.0, elation=0.0,
        can_spend_3sp_per_turn=True,
    )
    mod_live_no = combat_model.get_relic_set_modifiers(
        livestream_char, spd=134.0, hp=3200.0, atk=2800.0, cr=80.0, be=0.0, elation=0.0,
        can_spend_3sp_per_turn=False,
    )
    assert mod_live_ok.cd == pytest.approx(32.0)
    assert mod_live_no.cd == pytest.approx(0.0)
    feixiao_live = _mk_entry("飞霄", "巡猎", "风", sets=[{"name": "天国@直播间", "pieces": 2}])
    feixiao_none = _mk_entry("飞霄", "巡猎", "风", sets=[])
    assert feixiao_live["dps_output"] == pytest.approx(feixiao_none["dps_output"])
    rin_live = _mk_entry("远坂凛", "智识", "量子", sets=[{"name": "天国@直播间", "pieces": 2}])
    rin_none = _mk_entry("远坂凛", "智识", "量子", sets=[])
    assert rin_live["dps_output"] > rin_none["dps_output"] * 1.05

    # 5b) 「勿忘她的火焰」受赠对象遵循实际开战规则：击破姬子 + 大丽花 + 佩拉(攻击开怪) + 灵砂时，开战位为佩拉，姬子不误吃 32% 击破增伤
    himeko_break_no = [
        _mk_entry("姬子", "智识", "火", be=240.0),
        _mk_entry("大丽花", "虚无", "火", be=180.0, lc=blank_nihility_lc),
        _mk_entry("佩拉", "虚无", "冰", be=20.0),
        _mk_entry("灵砂", "丰饶", "火", be=160.0),
    ]
    himeko_break_no[0]["profile"] = "break"
    himeko_break_yes = [
        dict(himeko_break_no[0]),
        _mk_entry("大丽花", "虚无", "火", be=180.0, lc=flame_lc),
        himeko_break_no[2],
        himeko_break_no[3],
    ]
    assert combat_model._select_combat_starter_key(himeko_break_yes, meta) == "Pela"
    sim_hb0 = combat_model.simulate_team_damage(himeko_break_no, "memoryofchaos", meta=meta)
    sim_hb1 = combat_model.simulate_team_damage(himeko_break_yes, "memoryofchaos", meta=meta)
    assert sim_hb1["member_damages"][0] == pytest.approx(sim_hb0["member_damages"][0], rel=1e-6)

    # 8) 「舞！舞！舞！」全队拉条增量严格绑定装备者终结技次数，而非机械乘以高速队友的行动次数
    dps_base = _mk_entry("Archer", "巡猎", "量子", spd=160.0)
    sup_slow_no = _mk_entry("停云", "同谐", "雷", spd=100.0, err=100.0)
    sup_slow_ddd = _mk_entry("停云", "同谐", "雷", spd=100.0, err=100.0, lc=ddd_right)
    sup_fast_no = _mk_entry("停云", "同谐", "雷", spd=160.0, err=124.4)
    sup_fast_ddd = _mk_entry("停云", "同谐", "雷", spd=160.0, err=124.4, lc=ddd_right)
    mate3 = _mk_entry("佩拉", "虚无", "冰", spd=134.0)
    mate4 = _mk_entry("符玄", "存护", "量子", spd=134.0)
    slow_ratio = (
        combat_model.simulate_team_damage([dps_base, sup_slow_ddd, mate3, mate4], "memoryofchaos", meta=meta)["member_damages"][0]
        / combat_model.simulate_team_damage([dps_base, sup_slow_no, mate3, mate4], "memoryofchaos", meta=meta)["member_damages"][0]
    )
    fast_ratio = (
        combat_model.simulate_team_damage([dps_base, sup_fast_ddd, mate3, mate4], "memoryofchaos", meta=meta)["member_damages"][0]
        / combat_model.simulate_team_damage([dps_base, sup_fast_no, mate3, mate4], "memoryofchaos", meta=meta)["member_damages"][0]
    )
    # 慢速低充能装备者（约 1.65 次大招 -> +0.396 行动，8.8 动主 C 仅增幅 ~4.5%，远低于旧实现的 +24%）
    assert 1.02 < slow_ratio < 1.10
    # 高速高充能装备者开大更频繁，给同一名主 C 带来的拉条收益明显高于慢速低充能装备者
    assert fast_ratio > slow_ratio + 0.03


def test_apocalyptic_stellar_confirm_reset_popup_and_corruption_alignment(monkeypatch):
    """验证末日幻影星启自动追打确认编队时自动处理重置成绩弹窗，以及节点顶部污染等级归属。"""
    import numpy as np
    from types import SimpleNamespace
    from tasks.challenge import stellar as stellar_mod

    # 1) 末日星启编队确认后弹出「重置对应关卡」弹窗时，自动配队/星启追打模式下自动点击确认并成功返回节点详情页
    state = {"popup_confirmed": False, "clicks": []}

    class FakeAuto:
        matched_text = "确认"

        def find_element(self, target, find_type="text", **kwargs):
            if target == ["确认", "前往挑战"]:
                self.matched_text = "确认"
                return ((1680, 980), (1720, 1000))
            if target == "当前队伍":
                return ((720, 780), (820, 810)) if state["popup_confirmed"] else None
            if target == "重置对应关卡":
                return ((640, 460), (960, 500)) if not state["popup_confirmed"] else None
            return None

        def click_element_with_pos(self, pos):
            state["clicks"].append(("pos", pos))
            return True

        def click_element(self, target, find_type="text", **kwargs):
            state["clicks"].append(("text", target))
            if target == "确认":
                state["popup_confirmed"] = True
                return True
            return False

    fake_challenge = SimpleNamespace(
        name="末日幻影",
        _auto_stellar_chase=True,
        _auto_team_stage_resolver=None,
    )
    sc = object.__new__(stellar_mod.StellarChallenge)
    sc.challenge = fake_challenge
    monkeypatch.setattr(sc, "_apocalyptic_team_screen", lambda: True)
    monkeypatch.setattr(stellar_mod, "auto", FakeAuto())
    monkeypatch.setattr(stellar_mod.time, "sleep", lambda _s: None)
    sc._confirm_apocalyptic_teams()
    assert state["popup_confirmed"] is True
    assert ("text", "确认") in state["clicks"]

    # 2) 末日星启「污染等级3」位于节点立绘顶部（距「建议属性」约 168px），仍应准确归属到节点 1
    blank = np.zeros((1080, 1920, 3), dtype=np.uint8)
    ocr_results = [
        ([[734, 202], [836, 202], [836, 229], [734, 229]], ("污染等级3", 0.99)),
        ([[709, 371], [791, 371], [791, 395], [709, 395]], ("建议属性", 0.99)),
        ([[708, 587], [793, 587], [793, 610], [708, 610]], ("建议属性", 0.99)),
        ([[709, 804], [791, 804], [791, 825], [709, 825]], ("建议属性", 0.99)),
    ]
    ctx = auto_team.extract_stage_context_from_image(blank, team_count=3, ocr_results=ocr_results)
    assert ctx.node_weights == [1.18, 1.0, 1.0]







