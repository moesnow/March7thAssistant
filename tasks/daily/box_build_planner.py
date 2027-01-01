"""全角色满级 + 满行迹（技能）培养目标计算与体力刷取计划生成。"""

from __future__ import annotations

import hashlib
import json
import math
import os
import urllib.request
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from module.logger import log
from tasks.base.task_steps import FATAL_GAME_ERRORS
from tasks.daily.mihoyo_material_api import MihoyoMaterialClient
from utils import paths


def _is_iso_stale(timestamp_text: str | None, refresh_days: int) -> bool:
    if refresh_days <= 0:
        return False
    if not timestamp_text:
        return True
    try:
        raw = str(timestamp_text)
        ts = datetime.fromisoformat(raw if "T" in raw else f"{raw}T00:00:00+00:00")
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        age_days = (datetime.now(timezone.utc) - ts.astimezone(timezone.utc)).total_seconds() / 86400.0
        return age_days >= refresh_days
    except ValueError:
        return True


def _current_account_uid(cfg) -> str | None:
    bound = getattr(cfg, "bound_account", None)
    try:
        uid = bound() if callable(bound) else bound
    except Exception:
        return None
    if isinstance(uid, str) and uid.strip():
        return uid.strip()
    return None


def _is_multi_account_enabled() -> bool:
    try:
        from module.accounts.store import AccountStore
        index = AccountStore().index()
        return bool(index.get("enabled") and index.get("accounts"))
    except Exception:
        return False


def _is_valid_export_payload(data: Any, expected_uid: str | None) -> bool:
    if not isinstance(data, dict):
        return False
    if data.get("complete") is False:
        return False
    chars = data.get("characters")
    if not isinstance(chars, list) or not chars:
        return False
    if expected_uid is not None and data.get("account_uid") != expected_uid:
        return False
    return True


def _tag_export_account(target: Path, uid: str | None) -> dict[str, Any] | None:
    if not target.is_file():
        return None
    data = json.loads(target.read_text(encoding="utf-8"))
    if isinstance(data, dict) and uid is not None and data.get("account_uid") != uid:
        data["account_uid"] = uid
        tmp = target.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, target)
    return data


def load_exported_payload(
    cfg,
    *,
    export_path: str | Path | None = None,
    exporter=None,
) -> dict[str, Any] | None:
    """读取 characters.json（按账号隔离、拒绝 complete=false、透传致命异常）。"""
    uid = _current_account_uid(cfg)
    if export_path is not None:
        target = Path(export_path)
    else:
        base = Path(paths.characters_path())
        if uid is not None:
            target = base.parent / f"characters.{uid}.json"
        elif _is_multi_account_enabled():
            log.warning("全角色培养：多账号模式下未能确认当前绑定账号 UID，不复用共享角色缓存")
            return None
        else:
            target = base

    get_val = getattr(cfg, "get_value", None)
    auto_export = bool(get_val("challenge_auto_team_auto_export_enable", True) if callable(get_val) else True)
    refresh_days = int((get_val("challenge_auto_team_refresh_days", 7) if callable(get_val) else 7) or 0)

    previous_valid: dict[str, Any] | None = None
    data = None
    if target.is_file():
        try:
            loaded = json.loads(target.read_text(encoding="utf-8"))
            if _is_valid_export_payload(loaded, uid):
                data = loaded
                previous_valid = loaded
            elif isinstance(loaded, dict) and loaded.get("complete") is False:
                log.warning("全角色培养：本地角色面板为未完成导出（complete=false），不用于驱动刷取或培养")
        except (OSError, json.JSONDecodeError) as error:
            log.warning(f"读取角色面板缓存失败：{error}")
            data = None

    needs_export = (
        data is None
        or data.get("needs_refresh") is True
        or _is_iso_stale(data.get("exported_at"), refresh_days)
    )
    if needs_export and auto_export:
        log.info("全角色培养：角色面板数据缺失、未完成或已过期，开始自动导出角色 Box")
        try:
            if exporter is not None:
                exporter()
            else:
                from tasks.character_export import CharacterExport
                partial = target.with_name(target.stem + ".partial.json")
                CharacterExport(output=str(target), partial=str(partial)).run()
            fresh = _tag_export_account(target, uid)
            if _is_valid_export_payload(fresh, uid):
                data = fresh
            else:
                log.warning("全角色培养：本次角色面板导出不完整或归属校验失败，回退至同账号上次完整缓存")
                data = previous_valid
        except FATAL_GAME_ERRORS:
            raise
        except Exception as error:
            log.warning(f"自动导出角色面板失败，将尝试使用同账号上次完整缓存：{error}")
            data = previous_valid

    if not _is_valid_export_payload(data, uid):
        return None
    return data


def load_exported_characters(
    cfg,
    *,
    export_path: str | Path | None = None,
    exporter=None,
) -> list[dict[str, Any]]:
    payload = load_exported_payload(cfg, export_path=export_path, exporter=exporter)
    if not payload:
        return []
    return list(payload["characters"])


def mark_exported_characters_stale(
    cfg,
    *,
    export_path: str | Path | None = None,
) -> bool:
    """在角色升级/行迹/装配实际产生进度后，将本地角色面板缓存标记为待刷新，避免下次沿用过期进度。"""
    uid = _current_account_uid(cfg)
    if export_path is not None:
        target = Path(export_path)
    else:
        base = Path(paths.characters_path())
        target = base.parent / f"characters.{uid}.json" if uid is not None else base
    if not target.is_file():
        return False
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return False
        data["needs_refresh"] = True
        tmp = target.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, target)
        log.info("角色实际培养产生进度，已标记角色面板缓存为待刷新，下次将自动重新采集并重算缺口")
        return True
    except (OSError, json.JSONDecodeError) as error:
        log.warning(f"标记角色面板缓存待刷新失败：{error}")
        return False


INSTANCE_NAMES_PATH = Path("assets/config/instance_names.json")
BUNDLED_BUILD_META_PATH = Path("assets/config/box_build_meta.json")


def _validate_box_build_meta(data: Any) -> bool:
    if not isinstance(data, dict):
        return False
    version = data.get("schema_version")
    if not isinstance(version, int) or isinstance(version, bool) or version != 1:
        return False
    for list_key in ("four_star_names", "legacy_characters"):
        val = data.get(list_key)
        if not isinstance(val, list) or not all(isinstance(x, str) for x in val):
            return False
    for dict_key in ("legacy_calyx_by_path", "character_calyx_map"):
        val = data.get(dict_key)
        if not isinstance(val, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in val.items()):
            return False
    return True


def load_box_build_meta(
    cfg=None,
    *,
    bundled_path: Path | str = BUNDLED_BUILD_META_PATH,
    cache_path: Path | str | None = None,
    fetcher=None,
) -> dict[str, Any]:
    """加载角色培养材料映射元数据；配置远程 URL 时按来源绑定缓存热更新，校验失败或离线安全回退内置数据。"""
    bundled = Path(bundled_path)
    cache = Path(cache_path) if cache_path is not None else (Path(paths.characters_path()).parent / "box_build_meta.json")

    meta_url = ""
    refresh_days = 7
    if cfg is not None:
        get_val = getattr(cfg, "get_value", None)
        if callable(get_val):
            meta_url = str(get_val("build_target_all_box_meta_url", "") or "").strip()
            refresh_days = int(get_val("build_target_all_box_meta_refresh_days", 7) or 0)

    if not meta_url:
        return json.loads(bundled.read_text(encoding="utf-8"))

    cached_data = None
    if cache.is_file():
        try:
            loaded = json.loads(cache.read_text(encoding="utf-8"))
            if _validate_box_build_meta(loaded) and loaded.get("_source_url") == meta_url:
                cached_data = loaded
        except (OSError, json.JSONDecodeError) as error:
            log.warning(f"读取本地培养元数据缓存失败：{error}")

    cache_ts = cached_data.get("_fetched_at") if cached_data else None
    if cached_data is None or _is_iso_stale(cache_ts, refresh_days):
        try:
            if fetcher is not None:
                remote = fetcher(meta_url)
            else:
                with urllib.request.urlopen(meta_url, timeout=8) as resp:
                    remote = json.loads(resp.read().decode("utf-8"))
            if _validate_box_build_meta(remote):
                remote = dict(remote)
                remote["_fetched_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
                remote["_source_url"] = meta_url
                os.makedirs(cache.parent, exist_ok=True)
                tmp = cache.with_suffix(".json.tmp")
                tmp.write_text(json.dumps(remote, ensure_ascii=False, indent=2), encoding="utf-8")
                os.replace(tmp, cache)
                log.info(f"已自动更新全角色培养元数据（updated_at={remote.get('updated_at')}）")
                return remote
            log.warning("远程培养元数据格式校验未通过，保留上次可用数据")
        except Exception as error:
            log.warning(f"自动更新培养元数据失败，安全回退本地数据：{error}")

    if cached_data is not None:
        return cached_data
    return json.loads(bundled.read_text(encoding="utf-8"))

# 5★ 角色升级分段经验需求（按区间线性插值）
LEVEL_SEGMENTS: list[tuple[int, int, int]] = [
    (1, 20, 75_440),
    (20, 30, 145_550),
    (30, 40, 267_320),
    (40, 50, 456_720),
    (50, 60, 725_540),
    (60, 70, 1_195_340),
    (70, 80, 2_932_010),
]

# 各突破上限节点对应的凝滞虚影掉落数量与突破信用点（按稀有度区分 5★ / 4★）
ASCENSION_PHASES: list[tuple[int, int, int]] = [
    # (突破前等级上限, 凝滞虚影掉落数, 信用点)
    (20, 0, 4_000),
    (30, 0, 8_000),
    (40, 3, 16_000),
    (50, 7, 40_000),
    (60, 20, 80_000),
    (70, 35, 160_000),
]

ASCENSION_PHASES_4STAR: list[tuple[int, int, int]] = [
    (20, 0, 3_200),
    (30, 0, 6_400),
    (40, 2, 12_800),
    (50, 5, 32_000),
    (60, 15, 64_000),
    (70, 28, 128_000),
]

# 普攻 / 忆灵技（最高 6 级）每升一级所需：绿色等价行迹材料数、周本材料数、信用点
# 5★ 官方消耗：3g, 3b(9), 5b(15), 3p(27), 8p(72)
BASIC_SKILL_COSTS: dict[int, tuple[int, int, int]] = {
    2: (3, 0, 5_000),
    3: (9, 0, 10_000),
    4: (15, 0, 20_000),
    5: (27, 0, 45_000),
    6: (72, 0, 160_000),
}

BASIC_SKILL_COSTS_4STAR: dict[int, tuple[int, int, int]] = {
    2: (2, 0, 4_000),
    3: (6, 0, 8_000),
    4: (12, 0, 16_000),
    5: (18, 0, 36_000),
    6: (54, 0, 128_000),
}

# 战技 / 终结技 / 天赋 / 欢愉技（最高 10 级）每升一级所需：绿色等价行迹材料数、周本材料数、信用点
# 5★ 官方消耗（1->2 仅需小怪材料，0 花萼材料；升 8/9/10 各需 1 周本材料）：0, 3g, 3b(9), 5b(15), 7b(21), 3p(27), 5p(45), 8p(72), 14p(126)
MAIN_SKILL_COSTS: dict[int, tuple[int, int, int]] = {
    2: (0, 0, 2_500),
    3: (3, 0, 5_000),
    4: (9, 0, 10_000),
    5: (15, 0, 20_000),
    6: (21, 0, 30_000),
    7: (27, 0, 45_000),
    8: (45, 1, 80_000),
    9: (72, 1, 160_000),
    10: (126, 1, 300_000),
}

# 4★ 主技能官方消耗（1->2 仅需小怪材料，0 花萼材料；1 蓝 = 3 绿，1 紫 = 9 绿）：0, 2g, 2b(6), 4b(12), 6b(18), 2p(18), 4p(36), 6p(54), 11p(99)
MAIN_SKILL_COSTS_4STAR: dict[int, tuple[int, int, int]] = {
    2: (0, 0, 2_000),
    3: (2, 0, 4_000),
    4: (6, 0, 8_000),
    5: (12, 0, 16_000),
    6: (18, 0, 24_000),
    7: (18, 0, 36_000),
    8: (36, 1, 64_000),
    9: (54, 1, 128_000),
    10: (99, 1, 240_000),
}

FOUR_STAR_NAMES = {
    "阿兰", "艾丝妲", "丹恒", "加拉赫", "桂乃芬", "寒鸦", "黑塔", "虎克",
    "卢卡", "玲可", "三月七", "米沙", "貊泽", "娜塔莎", "佩拉", "青雀",
    "桑博", "希露瓦", "素裳", "停云", "雪衣", "驭空",
}

# 额外能力 + 小行迹属性点满的保守估算（当角色尚未满级且未点满主技能时计入）
BONUS_TRACE_GREEN_EQUIV = 156
BONUS_TRACE_ECHO_DROPS = 3
BONUS_TRACE_CREDITS = 416_000

# 最高均衡等级单次副本保守产出
STAGNANT_DROPS_PER_RUN = 5       # 凝滞虚影：30 体力 / 次
CRIMSON_GREEN_EQUIV_PER_WAVE = 5.5  # 拟造花萼（赤）：10 体力 / 波（绿/蓝/紫折合绿材）
EXP_PER_GOLDEN_WAVE = 100_000    # 回忆之蕾：10 体力 / 波
CREDITS_PER_GOLDEN_WAVE = 24_000  # 藏珍之蕾：10 体力 / 波
ECHO_DROPS_PER_RUN = 3           # 历战余响：30 体力 / 次

# 经验书（漫游指南）单本经验
TRAVELERS_GUIDE_EXP = 20_000

# 技能类型 -> 上限等级
SKILL_MAX_LEVEL = {
    "普攻": 6,
    "忆灵技": 6,
    "忆灵天赋": 6,
    "战技": 10,
    "终结技": 10,
    "天赋": 10,
    "欢愉技": 10,
}

# 1.x 旧角色使用老花萼（赤）；未列出的新角色默认使用该命途最新的花萼（赤）
LEGACY_CALYX_BY_PATH: dict[str, str] = {
    "毁灭": "收容舱段",
    "存护": "支援舱段",
    "巡猎": "城郊雪原",
    "丰饶": "边缘通路",
    "智识": "铆钉镇",
    "同谐": "机械聚落",
    "虚无": "大矿区",
}

LEGACY_CHARACTERS = {
    "阿兰", "艾丝妲", "白露", "布洛妮娅", "丹恒", "丹恒·饮月", "符玄", "桂乃芬",
    "藿藿", "虎克", "黑塔", "寒鸦", "镜流", "杰帕德", "景元", "姬子", "卡芙卡",
    "克拉拉", "罗刹", "卢卡", "玲可", "娜塔莎", "佩拉", "青雀", "刃", "阮·梅",
    "桑博", "素裳", "三月七", "托帕&账账", "停云", "瓦尔特", "希儿", "希露瓦",
    "雪衣", "驭空", "银狼", "彦卿", "银枝", "真理医生",
}


# 显式确认的 2.x/3.x 角色 -> 拟造花萼（赤）映射；多花萼命途下未确认的角色绝不按命途瞎猜
CHARACTER_CALYX_MAP: dict[str, str] = {
    # 毁灭（鳞渊境）
    "流萤": "鳞渊境", "米沙": "鳞渊境", "云璃": "鳞渊境", "万敌": "鳞渊境", "白厄": "鳞渊境", "Saber": "鳞渊境",
    # 虚无（丹鼎司）
    "黑天鹅": "丹鼎司", "黄泉": "丹鼎司", "椒丘": "丹鼎司", "忘归人": "丹鼎司", "赛飞儿": "丹鼎司", "海瑟音": "丹鼎司",
    # 同谐（「白日梦」酒店-梦境）
    "花火": "「白日梦」酒店-梦境", "知更鸟": "「白日梦」酒店-梦境", "星期日": "「白日梦」酒店-梦境", "缇宝": "「白日梦」酒店-梦境",
    # 存护（克劳克影视乐园）
    "砂金": "克劳克影视乐园", "丹恒·腾荒": "克劳克影视乐园",
    # 丰饶（绥园）
    "加拉赫": "绥园", "灵砂": "绥园",
    # 巡猎（苏乐达™热砂海选会场）
    "波提欧": "苏乐达™热砂海选会场", "飞霄": "苏乐达™热砂海选会场", "貊泽": "苏乐达™热砂海选会场", "Archer": "苏乐达™热砂海选会场",
    "三月七::巡猎": "苏乐达™热砂海选会场",
    "三月七::存护": "支援舱段",
    # 智识（匹诺康尼大剧院）
    "翡翠": "匹诺康尼大剧院", "乱破": "匹诺康尼大剧院", "大黑塔": "匹诺康尼大剧院", "那刻夏": "匹诺康尼大剧院",
}

# 周本（历战余响）仅统计缺口数量供参考，不自动写入 power_plan（避免无材料 ID 映射时错配副本或耗尽周奖励后练习误扣计划）


def _is_four_star(char: dict[str, Any], four_star_names: set[str] | None = None) -> bool:
    rarity = char.get("rarity")
    if isinstance(rarity, int) and not isinstance(rarity, bool):
        return rarity == 4
    names = four_star_names if four_star_names is not None else FOUR_STAR_NAMES
    return _normalize_name(str(char.get("name") or "")) in names


def _normalize_name(name: str) -> str:
    return (
        (name or "")
        .strip()
        .replace("•", "·")
        .replace("・", "·")
        .replace("．", "·")
        .replace(" ", "")
    )


def load_instance_mappings(
    path: Path | str = INSTANCE_NAMES_PATH,
) -> tuple[dict[str, str], dict[str, list[str]]]:
    """从 instance_names.json 自动解析：
    1. character_to_shadow: {规范化角色名: 凝滞虚影副本名}
    2. path_to_calyxes: {命途名: [花萼（赤）副本名列表，按配置顺序，越靠前越新]}
    """
    data = json.loads(Path(path).read_text(encoding="utf-8"))

    character_to_shadow: dict[str, str] = {}
    for instance_name, desc in (data.get("凝滞虚影") or {}).items():
        if instance_name == "无":
            continue
        for token in str(desc).split("/"):
            norm = _normalize_name(token)
            if norm:
                character_to_shadow[norm] = instance_name

    path_to_calyxes: dict[str, list[str]] = defaultdict(list)
    for instance_name, desc in (data.get("拟造花萼（赤）") or {}).items():
        if instance_name == "无":
            continue
        desc_str = str(desc).strip()
        if desc_str.endswith("之蕾"):
            path_name = desc_str[:-2]
            path_to_calyxes[path_name].append(instance_name)

    return character_to_shadow, dict(path_to_calyxes)


def estimate_level_exp_and_credits(level: int, target_level: int = 80) -> tuple[int, int]:
    """计算从当前等级升到目标等级所需经验与升级信用点（约 1 信用点 / 10 EXP）。"""
    cur = max(1, min(int(level or 1), target_level))
    if cur >= target_level:
        return 0, 0
    total_exp = 0
    for start, end, seg_exp in LEVEL_SEGMENTS:
        if cur >= end:
            continue
        if target_level <= start:
            break
        lo = max(cur, start)
        hi = min(target_level, end)
        ratio = (hi - lo) / (end - start)
        total_exp += int(math.ceil(seg_exp * ratio))
    level_credits = int(math.ceil(total_exp / 10))
    return total_exp, level_credits


def estimate_ascension_cost(
    max_level: int,
    *,
    is_trailblazer: bool = False,
    is_four_star: bool = False,
    target_level: int = 80,
) -> tuple[int, int]:
    """计算从当前突破上限到 target_level 所需凝滞虚影掉落数与突破信用点（按 4★/5★ 区分）。"""
    cur_max = int(max_level or 20)
    phases = ASCENSION_PHASES_4STAR if is_four_star else ASCENSION_PHASES
    drops = 0
    credits = 0
    for cap, shadow_need, credit_need in phases:
        if cur_max <= cap < target_level:
            if not is_trailblazer:
                drops += shadow_need
            credits += credit_need
    return drops, credits


def estimate_skills_cost(
    skills: list[dict[str, Any]],
    *,
    target_basic_level: int = 6,
    target_main_level: int = 10,
    include_bonus_traces: bool = True,
    is_four_star: bool = False,
    level: int = 80,
) -> tuple[int, int, int]:
    """计算技能与行迹点满所需（绿材等价数、周本材料数、信用点）；缺少技能列表时不凭空按 1 级估算。"""
    valid_skills = [
        s for s in (skills or [])
        if isinstance(s, dict) and str(s.get("type") or "").strip() and isinstance(s.get("level"), int)
    ]
    if not valid_skills:
        return 0, 0, 0

    basic_table = BASIC_SKILL_COSTS_4STAR if is_four_star else BASIC_SKILL_COSTS
    main_table = MAIN_SKILL_COSTS_4STAR if is_four_star else MAIN_SKILL_COSTS
    green_equiv = 0
    echo_drops = 0
    credits = 0

    for skill in valid_skills:
        skill_type = str(skill.get("type") or "").strip()
        cur_lv = int(skill["level"])
        if skill_type in ("普攻", "忆灵技", "忆灵天赋"):
            target = min(SKILL_MAX_LEVEL.get(skill_type, 6), target_basic_level)
            table = basic_table
        else:
            target = min(SKILL_MAX_LEVEL.get(skill_type, 10), target_main_level)
            table = main_table
        for nxt in range(cur_lv + 1, target + 1):
            g, e, c = table.get(nxt, (0, 0, 0))
            green_equiv += g
            echo_drops += e
            credits += c

    # 角色尚未满级且仍有技能未点满时，按比例估算尚未解锁的额外能力/属性行迹
    if include_bonus_traces and (int(level or 1) < 80 or green_equiv > 0):
        ratio = 1.0 if int(level or 1) < 70 else (0.5 if green_equiv > 0 else 0.0)
        scale = 0.8 if is_four_star else 1.0
        green_equiv += int(math.ceil(BONUS_TRACE_GREEN_EQUIV * ratio * scale))
        echo_drops += int(math.ceil(BONUS_TRACE_ECHO_DROPS * ratio))
        credits += int(math.ceil(BONUS_TRACE_CREDITS * ratio * scale))

    return green_equiv, echo_drops, credits


TRAILBLAZER_CALYX_BY_PATH: dict[str, str] = {
    "毁灭": "收容舱段",
    "存护": "支援舱段",
    "同谐": "「白日梦」酒店-梦境",
}


def _pick_calyx_for_character(
    char_name: str,
    path: str,
    path_to_calyxes: dict[str, list[str]],
    *,
    meta: dict[str, Any] | None = None,
    is_trailblazer: bool = False,
) -> str | None:
    calyxes = path_to_calyxes.get(path) or []
    if not calyxes:
        return None
    # 该命途只有唯一花萼（赤）时直接确定（如记忆/欢愉）
    if len(calyxes) == 1:
        return calyxes[0]
    # 开拓者不按玩家昵称查表，避免昵称撞名流萤/三月七等角色导致错配副本
    if is_trailblazer:
        tb_calyx = TRAILBLAZER_CALYX_BY_PATH.get(path)
        return tb_calyx if tb_calyx and tb_calyx in calyxes else None
    norm = _normalize_name(char_name)
    calyx_map = (meta.get("character_calyx_map") if isinstance(meta, dict) else None) or CHARACTER_CALYX_MAP
    # 优先按「角色名::命途」匹配，区分同角色多命途（如三月七·存护 vs 三月七·巡猎）；
    # 若旧远程元数据尚未包含该组合键，回退内置组合键，避免误落入 legacy_characters
    composite_key = f"{norm}::{path}"
    explicit_path = calyx_map.get(composite_key) or CHARACTER_CALYX_MAP.get(composite_key)
    if explicit_path and explicit_path in calyxes:
        return explicit_path
    explicit = calyx_map.get(norm)
    if explicit and explicit in calyxes:
        return explicit
    legacy_chars = set(meta["legacy_characters"]) if isinstance(meta, dict) and "legacy_characters" in meta else LEGACY_CHARACTERS
    legacy_by_path = (meta.get("legacy_calyx_by_path") if isinstance(meta, dict) else None) or LEGACY_CALYX_BY_PATH
    if norm in legacy_chars:
        legacy = legacy_by_path.get(path)
        if legacy and legacy in calyxes:
            return legacy
    # 存在多个同名途花萼且未在显式映射中确认时，返回 None 避免刷错副本
    return None


def calculate_box_build_plan(
    characters: list[dict[str, Any]],
    *,
    target_level: int = 80,
    target_basic_level: int = 6,
    target_main_level: int = 10,
    include_bonus_traces: bool = True,
    instance_names_path: Path | str = INSTANCE_NAMES_PATH,
    meta: dict[str, Any] | None = None,
    mihoyo_client: MihoyoMaterialClient | None = None,
) -> dict[str, Any]:
    """统计全 Box 所有未满级/未满技能角色的材料缺口并生成优先级体力刷取计划。"""
    active_meta = meta if meta is not None else load_box_build_meta()
    four_star_names = set(active_meta.get("four_star_names") or FOUR_STAR_NAMES)
    char_to_shadow, path_to_calyxes = load_instance_mappings(instance_names_path)
    valid_calyxes = {inst for insts in path_to_calyxes.values() for inst in insts}

    per_character: list[dict[str, Any]] = []
    shadow_drops_by_instance: dict[str, int] = defaultdict(int)
    calyx_green_by_instance: dict[str, int] = defaultdict(int)
    incomplete_characters: list[str] = []
    unmapped_calyx_characters: list[str] = []
    material_sources: dict[str, int] = defaultdict(int)

    total_exp = 0
    total_credits = 0
    total_shadow_drops = 0
    total_trace_green = 0
    total_echo_drops = 0

    for char in characters:
        if not isinstance(char, dict):
            continue
        name = str(char.get("name") or "未知角色").strip()
        norm_name = _normalize_name(name)
        path = str(char.get("path") or "").strip()
        is_tb = bool(char.get("is_trailblazer"))
        four_star = _is_four_star(char, four_star_names)
        raw_level = char.get("level")
        raw_max_level = char.get("max_level")
        if not isinstance(raw_level, int) or isinstance(raw_level, bool):
            incomplete_characters.append(name)
            continue
        level = raw_level
        max_level = raw_max_level if isinstance(raw_max_level, int) and not isinstance(raw_max_level, bool) else max(level, 20)
        skills = char.get("skills")
        if not isinstance(skills, list) or not skills:
            incomplete_characters.append(name)

        mihoyo_res = None
        if mihoyo_client is not None:
            mihoyo_res = mihoyo_client.calculate_character_materials(
                char,
                target_level=target_level,
                target_basic_level=target_basic_level,
                target_main_level=target_main_level,
                include_bonus_traces=include_bonus_traces,
                char_to_shadow=char_to_shadow,
                valid_calyxes=valid_calyxes,
            )

        if mihoyo_res is not None:
            exp_need = int(mihoyo_res["exp_needed"])
            shadow_need = int(mihoyo_res["shadow_drops_needed"])
            green_need = int(mihoyo_res["trace_green_equiv_needed"])
            echo_need = int(mihoyo_res["echo_drops_needed"])
            char_credits = int(mihoyo_res["credits_needed"])
            rarity = int(mihoyo_res.get("rarity") or (4 if four_star else 5))
            shadow_instance = mihoyo_res.get("shadow_instance")
            calyx_instance = mihoyo_res.get("calyx_instance")
            if (
                calyx_instance is None
                and not mihoyo_res.get("calyx_known_unavailable")
                and green_need > 0
                and len(path_to_calyxes.get(path) or []) == 1
            ):
                calyx_instance = path_to_calyxes[path][0]
            echo_instance = mihoyo_res.get("echo_instance")
            echo_material = mihoyo_res.get("echo_material")
            source_tag = str(mihoyo_res.get("material_source") or "mihoyo_rpgcalc")
        else:
            exp_need, lv_credits = estimate_level_exp_and_credits(level, target_level=target_level)
            shadow_need, asc_credits = estimate_ascension_cost(
                max_level, is_trailblazer=is_tb, is_four_star=four_star, target_level=target_level
            )
            green_need, echo_need, skill_credits = estimate_skills_cost(
                skills or [],
                target_basic_level=target_basic_level,
                target_main_level=target_main_level,
                include_bonus_traces=include_bonus_traces,
                is_four_star=four_star,
                level=level,
            )
            char_credits = lv_credits + asc_credits + skill_credits
            rarity = 4 if four_star else 5
            shadow_instance = None if is_tb else char_to_shadow.get(norm_name)
            calyx_instance = _pick_calyx_for_character(
                name, path, path_to_calyxes, meta=active_meta, is_trailblazer=is_tb
            )
            echo_instance = None
            echo_material = None
            source_tag = "local"

        if exp_need == 0 and shadow_need == 0 and green_need == 0 and echo_need == 0 and char_credits == 0:
            continue

        if shadow_need > 0 and shadow_instance:
            shadow_drops_by_instance[shadow_instance] += shadow_need
        if green_need > 0:
            if calyx_instance:
                calyx_green_by_instance[calyx_instance] += green_need
            else:
                unmapped_calyx_characters.append(name)

        total_exp += exp_need
        total_credits += char_credits
        total_shadow_drops += shadow_need
        total_trace_green += green_need
        total_echo_drops += echo_need
        material_sources[source_tag] += 1

        char_entry: dict[str, Any] = {
            "name": name,
            "is_trailblazer": is_tb,
            "path": path,
            "rarity": rarity,
            "level": level,
            "max_level": max_level,
            "exp_needed": exp_need,
            "travelers_guides": math.ceil(exp_need / TRAVELERS_GUIDE_EXP),
            "credits_needed": char_credits,
            "shadow_instance": shadow_instance,
            "shadow_drops_needed": shadow_need,
            "calyx_instance": calyx_instance,
            "trace_green_equiv_needed": green_need,
            "echo_drops_needed": echo_need,
            "material_source": source_tag,
        }
        if echo_instance:
            char_entry["echo_instance"] = echo_instance
        if echo_material:
            char_entry["echo_material"] = echo_material
        per_character.append(char_entry)

    if mihoyo_client is not None:
        mihoyo_client.save_cache()

    power_plan: list[list[Any]] = []
    target_instances: dict[str, list[str]] = {}
    total_stamina = 0

    # 1. 优先凝滞虚影（突破等级上限）
    for inst, drops in sorted(shadow_drops_by_instance.items(), key=lambda kv: -kv[1]):
        runs = math.ceil(drops / STAGNANT_DROPS_PER_RUN)
        if runs > 0:
            power_plan.append(["凝滞虚影", inst, runs])
            target_instances.setdefault("凝滞虚影", []).append(inst)
            total_stamina += runs * 30

    # 2. 角色经验花萼（金）
    if total_exp > 0:
        exp_waves = math.ceil(total_exp / EXP_PER_GOLDEN_WAVE)
        power_plan.append(["拟造花萼（金）", "回忆之蕾", exp_waves])
        target_instances.setdefault("拟造花萼（金）", []).append("回忆之蕾")
        total_stamina += exp_waves * 10

    # 3. 命途行迹花萼（赤）
    for inst, green in sorted(calyx_green_by_instance.items(), key=lambda kv: -kv[1]):
        waves = math.ceil(green / CRIMSON_GREEN_EQUIV_PER_WAVE)
        if waves > 0:
            power_plan.append(["拟造花萼（赤）", inst, waves])
            target_instances.setdefault("拟造花萼（赤）", []).append(inst)
            total_stamina += waves * 10

    # 4. 信用点花萼（金）
    if total_credits > 0:
        credit_waves = math.ceil(total_credits / CREDITS_PER_GOLDEN_WAVE)
        power_plan.append(["拟造花萼（金）", "藏珍之蕾", credit_waves])
        target_instances.setdefault("拟造花萼（金）", []).append("藏珍之蕾")
        total_stamina += credit_waves * 10

    echo_runs = math.ceil(total_echo_drops / ECHO_DROPS_PER_RUN) if total_echo_drops > 0 else 0
    total_stamina += echo_runs * 30

    return {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "target_level": target_level,
        "target_basic_level": target_basic_level,
        "target_main_level": target_main_level,
        "unfinished_characters": len(per_character),
        "total_characters": len(characters),
        "incomplete_characters": incomplete_characters,
        "unmapped_calyx_characters": unmapped_calyx_characters,
        "material_sources": dict(material_sources),
        "summary": {
            "total_exp": total_exp,
            "travelers_guides": math.ceil(total_exp / TRAVELERS_GUIDE_EXP),
            "total_credits": total_credits,
            "total_shadow_drops": total_shadow_drops,
            "total_trace_green_equiv": total_trace_green,
            "total_echo_drops": total_echo_drops,
            "echo_runs": echo_runs,
            "estimated_stamina": total_stamina,
            "estimated_days": round(total_stamina / 240.0, 1),
        },
        "target_instances": target_instances,
        "power_plan": power_plan,
        "characters": per_character,
    }


def _resolve_report_path(cfg, output_path: Path | str | None = None) -> Path:
    if output_path is not None:
        return Path(output_path)
    base_dir = Path(paths.characters_path()).parent
    uid = _current_account_uid(cfg)
    if uid is not None:
        return base_dir / f"box_build_plan.{uid}.json"
    return base_dir / "box_build_plan.json"


def save_box_build_report(report: dict[str, Any], output_path: Path | str | None = None) -> Path:
    target = Path(output_path or (Path(paths.characters_path()).parent / "box_build_plan.json"))
    os.makedirs(target.parent, exist_ok=True)
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, target)
    return target


def _plan_entry_key(entry: Any) -> tuple[str, str] | None:
    if isinstance(entry, (list, tuple)) and len(entry) >= 3:
        itype, iname = str(entry[0] or "").strip(), str(entry[1] or "").strip()
        if itype and iname:
            return (itype, iname)
    return None


def _plan_runs_map(plan: list[Any] | None) -> dict[tuple[str, str], int]:
    result: dict[tuple[str, str], int] = {}
    for entry in plan or []:
        key = _plan_entry_key(entry)
        if key is None:
            continue
        try:
            runs = int(entry[2])
        except (TypeError, ValueError):
            continue
        if runs > 0:
            result[key] = result.get(key, 0) + runs
    return result


def _reconcile_power_plan(
    existing_plan: list[Any] | None,
    prev_applied_plan: list[Any] | None,
    new_plan: list[Any] | None,
) -> tuple[list[list[Any]], bool]:
    """按有效材料计划条目对账：仅更新新增/变更/失效的副本，保留未变项在现有 power_plan 中的已刷进度。"""
    new_list = [list(e) for e in (new_plan or []) if _plan_entry_key(e) is not None]
    existing_list = [list(e) for e in (existing_plan or []) if _plan_entry_key(e) is not None]

    if prev_applied_plan is None:
        return new_list, bool(new_list)

    prev_map = _plan_runs_map(prev_applied_plan)
    new_map = _plan_runs_map(new_list)
    if prev_map == new_map:
        return existing_list, False

    existing_remaining = _plan_runs_map(existing_list)
    reconciled: list[list[Any]] = []
    seen_keys: set[tuple[str, str]] = set()

    for entry in new_list:
        key = _plan_entry_key(entry)
        if key is None or key in seen_keys:
            continue
        seen_keys.add(key)
        itype, iname = key
        new_runs = new_map.get(key, 0)
        if new_runs <= 0:
            continue
        if key not in prev_map:
            reconciled.append([itype, iname, new_runs])
        elif prev_map[key] == new_runs:
            rem = existing_remaining.get(key, 0)
            if rem > 0:
                reconciled.append([itype, iname, rem])
        else:
            cur_rem = existing_remaining.get(key, 0)
            delta = new_runs - prev_map[key]
            updated = min(new_runs, max(0, cur_rem + delta)) if delta > 0 else min(cur_rem, new_runs)
            if updated > 0:
                reconciled.append([itype, iname, updated])

    # 保留用户手动添加且不属于上次自动应用集合的条目
    for entry in existing_list:
        key = _plan_entry_key(entry)
        if key is not None and key not in prev_map and key not in new_map:
            reconciled.append(entry)

    return reconciled, True


def _current_remaining_power_plan(cfg) -> list[Any]:
    """读取当前生效的剩余体力计划（独立账号优先读取 remaining_power_plan() 结算后剩余次数）。"""
    if hasattr(type(cfg), "remaining_power_plan"):
        try:
            rem = cfg.remaining_power_plan()
            if isinstance(rem, list):
                return rem
        except Exception:
            pass
    raw = cfg.get_value("power_plan", [])
    return list(raw) if isinstance(raw, list) else []


def _cultivation_fingerprint(
    characters: list[dict[str, Any]],
    *,
    account_uid: str | None,
    target_level: int,
    target_basic: int,
    target_main: int,
    include_bonus: bool,
) -> str:
    """仅基于角色真实培养状态（身份/命途/等级/突破上限/技能等级）与培养目标生成稳定指纹，不受遗器/光锥变更重导时间戳影响。"""
    rows: list[tuple[Any, ...]] = []
    for char in characters:
        if not isinstance(char, dict):
            continue
        skills = sorted(
            (str(sk.get("type") or ""), int(sk.get("level") or 0))
            for sk in (char.get("skills") or [])
            if isinstance(sk, dict) and isinstance(sk.get("level"), (int, float))
        )
        rows.append(
            (
                int(bool(char.get("is_trailblazer"))),
                str(char.get("name") or "").strip(),
                str(char.get("path") or "").strip(),
                int(char.get("level") or 0),
                int(char.get("max_level") or 0),
                tuple(skills),
            )
        )
    rows.sort()
    payload = {
        "uid": account_uid,
        "targets": [target_level, target_basic, target_main, bool(include_bonus)],
        "rows": rows,
    }
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _character_source_ident(item: dict[str, Any]) -> str:
    """区分开拓者与同名同命途普通角色（如昵称「三月七」的存护开拓者 vs 存护三月七）。"""
    return f"{int(bool(item.get('is_trailblazer')))}|{item.get('name') or ''}|{item.get('path') or ''}"


def sync_all_box_build_plan(
    cfg,
    *,
    export_path: str | Path | None = None,
    report_path: str | Path | None = None,
    exporter=None,
    mihoyo_client: MihoyoMaterialClient | None = None,
) -> dict[str, Any] | None:
    """加载全 Box 面板、计算材料缺口、落盘报告；按有效材料计划条目对账更新 power_plan，避免覆盖手动计划或回填已刷进度。"""
    payload = load_exported_payload(cfg, export_path=export_path, exporter=exporter)
    if not payload:
        log.warning("全角色培养目标：未获取到有效角色面板数据，无法生成刷取计划")
        return None

    characters = list(payload["characters"])
    target_level = int(cfg.get_value("build_target_all_box_target_level", 80) or 80)
    target_basic = int(cfg.get_value("build_target_all_box_basic_level", 6) or 6)
    target_main = int(cfg.get_value("build_target_all_box_skill_level", 10) or 10)
    include_bonus = bool(cfg.get_value("build_target_all_box_include_bonus_traces", True))

    uid = _current_account_uid(cfg)
    cult_fp = _cultivation_fingerprint(
        characters,
        account_uid=uid,
        target_level=target_level,
        target_basic=target_basic,
        target_main=target_main,
        include_bonus=include_bonus,
    )
    source_snapshot = {
        "account_uid": uid,
        "exported_at": payload.get("exported_at"),
        "target_level": target_level,
        "target_basic_level": target_basic,
        "target_main_level": target_main,
        "include_bonus_traces": include_bonus,
        "cultivation_fingerprint": cult_fp,
    }

    target_report_path = _resolve_report_path(cfg, report_path)
    prev_applied_snapshot = None
    prev_applied_plan = None
    prev_applied_sources = None
    prev_manual_backup = None
    if target_report_path.is_file():
        try:
            prev_report = json.loads(target_report_path.read_text(encoding="utf-8"))
            if isinstance(prev_report, dict):
                prev_applied_snapshot = prev_report.get("applied_power_plan_snapshot")
                prev_applied_plan = prev_report.get("applied_power_plan")
                prev_applied_sources = prev_report.get("applied_material_sources")
                prev_applied_char_sources = prev_report.get("applied_character_sources")
                if prev_applied_plan is None and prev_applied_snapshot is not None:
                    # 兼容旧版报告：仅存有 applied_power_plan_snapshot 时复用其 power_plan 作为上次已应用明细
                    prev_applied_plan = prev_report.get("power_plan")
                prev_manual_backup = prev_report.get("manual_power_plan_backup")
        except (OSError, json.JSONDecodeError):
            prev_applied_snapshot = None
            prev_applied_plan = None
            prev_applied_sources = None
            prev_applied_char_sources = None
    else:
        prev_applied_char_sources = None

    active_meta = load_box_build_meta(cfg)
    active_mihoyo_client = mihoyo_client
    if active_mihoyo_client is None and bool(cfg.get_value("build_target_all_box_mihoyo_api_enable", False)):
        refresh_days = int(cfg.get_value("build_target_all_box_meta_refresh_days", 7) or 0)
        cache_dir = Path(export_path).parent if export_path is not None else Path(paths.characters_path()).parent
        cache_file = cache_dir / "mihoyo_rpgcalc_cache.json"
        active_mihoyo_client = MihoyoMaterialClient(cache_path=cache_file, refresh_days=refresh_days)
    report = calculate_box_build_plan(
        characters,
        target_level=target_level,
        target_basic_level=target_basic,
        target_main_level=target_main,
        include_bonus_traces=include_bonus,
        meta=active_meta,
        mihoyo_client=active_mihoyo_client,
    )
    report["source_snapshot"] = source_snapshot
    report["applied_power_plan_snapshot"] = prev_applied_snapshot
    if prev_applied_plan is not None:
        report["applied_power_plan"] = prev_applied_plan
    if prev_applied_sources is not None:
        report["applied_material_sources"] = prev_applied_sources
    if prev_applied_char_sources is not None:
        report["applied_character_sources"] = prev_applied_char_sources
    if prev_manual_backup is not None:
        report["manual_power_plan_backup"] = prev_manual_backup

    sync_enabled = bool(cfg.get_value("build_target_all_box_sync_power_plan", False))
    # 多账号模式下若当前账号使用共享体力计划（非 independent），只生成按 UID 隔离的报告，不写入共享 power_plan 避免串号
    if sync_enabled and uid is not None:
        layer = getattr(cfg, "_account_layer", None)
        plan_mode = (getattr(layer, "row", None) or {}).get("plan") if layer is not None else None
        if plan_mode != "independent":
            log.info(f"账号 {uid} 当前使用共享体力计划，全角色培养仅生成个人报告，不写入共享 power_plan")
            sync_enabled = False

    cur_char_sources = {
        _character_source_ident(item): str(item.get("material_source") or "local")
        for item in (report.get("characters") or [])
        if isinstance(item, dict) and item.get("name")
    }
    if isinstance(prev_applied_char_sources, dict) and prev_applied_char_sources:
        any_char_degraded = any(
            prev_src == "mihoyo_rpgcalc" and cur_char_sources.get(ident) == "local"
            for ident, prev_src in prev_applied_char_sources.items()
        )
    else:
        any_char_degraded = (
            isinstance(prev_applied_sources, dict)
            and int(prev_applied_sources.get("mihoyo_rpgcalc", 0)) > 0
            and int((report.get("material_sources") or {}).get("local", 0))
            > int(prev_applied_sources.get("local", 0))
        )

    prev_fp = (
        prev_applied_snapshot.get("cultivation_fingerprint")
        if isinstance(prev_applied_snapshot, dict)
        else None
    )
    same_cultivation_state = (
        prev_applied_snapshot == source_snapshot
        or (isinstance(prev_fp, str) and prev_fp == cult_fp)
    )

    # 同一账号/真实培养状态/目标下（即使因换装备重导改变了 exported_at 时间戳），
    # 若上次已同步在线精算计划、本次存在角色从在线回退本地估算产生偏差，
    # 不得用降级本地估算覆盖或回填当前已消耗的 power_plan 剩余进度
    degraded_fallback_same_snapshot = (
        prev_applied_plan is not None
        and same_cultivation_state
        and any_char_degraded
    )

    existing_base_plan = cfg.get_value("power_plan", [])
    current_remaining_plan = _current_remaining_power_plan(cfg)
    reconciled_plan, plan_changed = _reconcile_power_plan(
        current_remaining_plan, prev_applied_plan, report["power_plan"]
    )
    need_apply = sync_enabled and plan_changed and not degraded_fallback_same_snapshot

    if need_apply:
        if prev_manual_backup is None and existing_base_plan:
            report["manual_power_plan_backup"] = existing_base_plan
        # 先把备份与待应用报告原子落盘；若落盘失败则不触碰原手动 power_plan
        saved = save_box_build_report(report, target_report_path)
        has_account_progress = (
            getattr(cfg, "_account_layer", None) is not None
            and hasattr(type(cfg), "consume_power_plan")
        )
        cfg.set_value("power_plan", reconciled_plan)
        migrated_progress = False
        try:
            if has_account_progress:
                cfg.consume_power_plan(reconciled_plan, base=reconciled_plan)
                migrated_progress = True
            report["applied_power_plan_snapshot"] = source_snapshot
            report["applied_power_plan"] = report["power_plan"]
            report["applied_material_sources"] = dict(report.get("material_sources") or {})
            report["applied_character_sources"] = cur_char_sources
            saved = save_box_build_report(report, target_report_path)
        except Exception:
            # 进度迁移或报告落盘任一步失败时，均回滚已改写的 power_plan（及已迁移的账号进度），避免重试重复叠加差额
            cfg.set_value("power_plan", existing_base_plan)
            if migrated_progress:
                cfg.consume_power_plan(current_remaining_plan, base=existing_base_plan)
            raise
        log.info(f"已按有效材料计划对账同步 {len(reconciled_plan)} 项材料刷取任务至体力计划")
    else:
        if sync_enabled and degraded_fallback_same_snapshot:
            log.info("本次因米游社接口临时回退本地估算且角色快照未变，保留上次在线精算已同步的体力计划剩余进度不回填")
        elif sync_enabled and not plan_changed and prev_applied_plan is not None:
            if not any_char_degraded:
                # 有效材料计划一致且未降级时，同步刷新来源快照与逐角色来源记录（不改写 power_plan 已刷进度）
                report["applied_power_plan_snapshot"] = source_snapshot
                report["applied_material_sources"] = dict(report.get("material_sources") or {})
                report["applied_character_sources"] = cur_char_sources
            log.info("全角色培养有效材料计划未变化，保留当前 power_plan 剩余进度不回填")
        saved = save_box_build_report(report, target_report_path)
    summary = report["summary"]
    log.info(
        f"全角色满级满技能培养计划已更新：{report['unfinished_characters']}/{report['total_characters']} 名角色待培养，"
        f"预计总开拓力 {summary['estimated_stamina']}（约 {summary['estimated_days']} 天），详情已保存至 {saved}"
    )

    return report
