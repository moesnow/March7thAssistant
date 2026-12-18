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
