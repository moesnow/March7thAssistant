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
