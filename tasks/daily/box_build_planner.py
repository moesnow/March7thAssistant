"""全角色满级 + 满行迹（技能）培养目标计算与体力刷取计划生成。"""

from __future__ import annotations

import json
import math
import os
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from module.logger import log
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


def load_exported_characters(
    cfg,
    *,
    export_path: str | Path | None = None,
    exporter=None,
) -> list[dict[str, Any]]:
    """读取 characters.json；若缺失或已过期且允许自动导出，则先触发角色面板导出。"""
    target = Path(export_path or paths.characters_path())
    auto_export = bool(cfg.get_value("challenge_auto_team_auto_export_enable", True))
    refresh_days = int(cfg.get_value("challenge_auto_team_refresh_days", 7) or 0)

    data = None
    if target.is_file():
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            log.warning(f"读取角色面板缓存失败：{error}")
            data = None

    needs_export = data is None or not data.get("characters") or _is_iso_stale(data.get("exported_at"), refresh_days)
    if needs_export and auto_export:
        log.info("全角色培养：角色面板数据缺失或已过期，开始自动导出角色 Box")
        run_export = exporter
        if run_export is None:
            from tasks import character_export
            run_export = character_export.run
        try:
            run_export()
            if target.is_file():
                data = json.loads(target.read_text(encoding="utf-8"))
        except Exception as error:
            log.warning(f"自动导出角色面板失败，将尝试使用现有缓存：{error}")

    if not data or not data.get("characters"):
        return []
    return list(data["characters"])


INSTANCE_NAMES_PATH = Path("assets/config/instance_names.json")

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

# 各突破上限节点对应的凝滞虚影掉落数量与突破信用点（按 5★ 标准保守估算，避免少刷）
ASCENSION_PHASES: list[tuple[int, int, int]] = [
    # (突破前等级上限, 凝滞虚影掉落数, 信用点)
    (20, 0, 4_000),
    (30, 0, 8_000),
    (40, 3, 16_000),
    (50, 7, 40_000),
    (60, 20, 80_000),
    (70, 35, 160_000),
]

# 普攻 / 忆灵技（最高 6 级）每升一级所需：绿色等价行迹材料数、周本材料数、信用点
BASIC_SKILL_COSTS: dict[int, tuple[int, int, int]] = {
    2: (3, 0, 5_000),
    3: (9, 0, 10_000),
    4: (18, 0, 20_000),
    5: (27, 0, 45_000),
    6: (72, 0, 160_000),
}

# 战技 / 终结技 / 天赋 / 欢愉技（最高 10 级）每升一级所需：绿色等价行迹材料数、周本材料数、信用点
MAIN_SKILL_COSTS: dict[int, tuple[int, int, int]] = {
    2: (3, 0, 2_500),
    3: (3, 0, 5_000),
    4: (9, 0, 10_000),
    5: (15, 0, 20_000),
    6: (21, 0, 30_000),
    7: (27, 0, 45_000),
    8: (45, 0, 80_000),
    9: (72, 1, 160_000),
    10: (126, 2, 300_000),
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
    target_level: int = 80,
) -> tuple[int, int]:
    """计算从当前突破上限到 target_level 所需凝滞虚影掉落数与突破信用点。"""
    cur_max = int(max_level or 20)
    drops = 0
    credits = 0
    for cap, shadow_need, credit_need in ASCENSION_PHASES:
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
    level: int = 80,
) -> tuple[int, int, int]:
    """计算技能与行迹点满所需（绿材等价数、周本材料数、信用点）。"""
    green_equiv = 0
    echo_drops = 0
    credits = 0

    seen_types: set[str] = set()
    for skill in skills or []:
        if not isinstance(skill, dict):
            continue
        skill_type = str(skill.get("type") or "").strip()
        seen_types.add(skill_type)
        cur_lv = int(skill.get("level") or 1)
        if skill_type in ("普攻", "忆灵技", "忆灵天赋"):
            target = min(SKILL_MAX_LEVEL.get(skill_type, 6), target_basic_level)
            table = BASIC_SKILL_COSTS
        else:
            target = min(SKILL_MAX_LEVEL.get(skill_type, 10), target_main_level)
            table = MAIN_SKILL_COSTS
        for nxt in range(cur_lv + 1, target + 1):
            g, e, c = table.get(nxt, (0, 0, 0))
            green_equiv += g
            echo_drops += e
            credits += c

    # 若角色导出中缺少技能记录，按全 1 级（普攻+战技+终结技+天赋）保守估算
    if not seen_types:
        for nxt in range(2, target_basic_level + 1):
            g, e, c = BASIC_SKILL_COSTS.get(nxt, (0, 0, 0))
            green_equiv += g
            echo_drops += e
            credits += c
        for _ in range(3):
            for nxt in range(2, target_main_level + 1):
                g, e, c = MAIN_SKILL_COSTS.get(nxt, (0, 0, 0))
                green_equiv += g
                echo_drops += e
                credits += c

    # 角色尚未满级且仍有技能未点满时，按比例估算尚未解锁的额外能力/属性行迹
    if include_bonus_traces and (int(level or 1) < 80 or green_equiv > 0):
        ratio = 1.0 if int(level or 1) < 70 else (0.5 if green_equiv > 0 else 0.0)
        green_equiv += int(math.ceil(BONUS_TRACE_GREEN_EQUIV * ratio))
        echo_drops += int(math.ceil(BONUS_TRACE_ECHO_DROPS * ratio))
        credits += int(math.ceil(BONUS_TRACE_CREDITS * ratio))

    return green_equiv, echo_drops, credits


def _pick_calyx_for_character(
    char_name: str,
    path: str,
    path_to_calyxes: dict[str, list[str]],
) -> str | None:
    calyxes = path_to_calyxes.get(path) or []
    if not calyxes:
        return None
    norm = _normalize_name(char_name)
    if norm in LEGACY_CHARACTERS:
        legacy = LEGACY_CALYX_BY_PATH.get(path)
        if legacy and legacy in calyxes:
            return legacy
    return calyxes[0]


def calculate_box_build_plan(
    characters: list[dict[str, Any]],
    *,
    target_level: int = 80,
    target_basic_level: int = 6,
    target_main_level: int = 10,
    include_bonus_traces: bool = True,
    instance_names_path: Path | str = INSTANCE_NAMES_PATH,
) -> dict[str, Any]:
    """统计全 Box 所有未满级/未满技能角色的材料缺口并生成优先级体力刷取计划。"""
    char_to_shadow, path_to_calyxes = load_instance_mappings(instance_names_path)

    per_character: list[dict[str, Any]] = []
    shadow_drops_by_instance: dict[str, int] = defaultdict(int)
    calyx_green_by_instance: dict[str, int] = defaultdict(int)

    total_exp = 0
    total_credits = 0
    total_shadow_drops = 0
    total_trace_green = 0
    total_echo_drops = 0

    for char in characters:
        name = str(char.get("name") or "未知角色").strip()
        norm_name = _normalize_name(name)
        path = str(char.get("path") or "").strip()
        is_tb = bool(char.get("is_trailblazer"))
        level = int(char.get("level") or 1)
        max_level = int(char.get("max_level") or max(level, 20))
        skills = char.get("skills") or []

        exp_need, lv_credits = estimate_level_exp_and_credits(level, target_level=target_level)
        shadow_need, asc_credits = estimate_ascension_cost(
            max_level, is_trailblazer=is_tb, target_level=target_level
        )
        green_need, echo_need, skill_credits = estimate_skills_cost(
            skills,
            target_basic_level=target_basic_level,
            target_main_level=target_main_level,
            include_bonus_traces=include_bonus_traces,
            level=level,
        )
        char_credits = lv_credits + asc_credits + skill_credits

        if exp_need == 0 and shadow_need == 0 and green_need == 0 and echo_need == 0:
            continue

        shadow_instance = None if is_tb else char_to_shadow.get(norm_name)
        calyx_instance = _pick_calyx_for_character(name, path, path_to_calyxes)

        if shadow_need > 0 and shadow_instance:
            shadow_drops_by_instance[shadow_instance] += shadow_need
        if green_need > 0 and calyx_instance:
            calyx_green_by_instance[calyx_instance] += green_need

        total_exp += exp_need
        total_credits += char_credits
        total_shadow_drops += shadow_need
        total_trace_green += green_need
        total_echo_drops += echo_need

        per_character.append(
            {
                "name": name,
                "path": path,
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
            }
        )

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


def save_box_build_report(report: dict[str, Any], output_path: Path | str | None = None) -> Path:
    target = Path(output_path or (Path(paths.characters_path()).parent / "box_build_plan.json"))
    os.makedirs(target.parent, exist_ok=True)
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, target)
    return target


def sync_all_box_build_plan(
    cfg,
    *,
    export_path: str | Path | None = None,
    report_path: str | Path | None = None,
    exporter=None,
) -> dict[str, Any] | None:
    """加载全 Box 面板、计算材料缺口、落盘报告，并按配置同步写入 power_plan。"""
    characters = load_exported_characters(cfg, export_path=export_path, exporter=exporter)
    if not characters:
        log.warning("全角色培养目标：未获取到角色面板数据，无法生成刷取计划")
        return None

    target_level = int(cfg.get_value("build_target_all_box_target_level", 80) or 80)
    target_basic = int(cfg.get_value("build_target_all_box_basic_level", 6) or 6)
    target_main = int(cfg.get_value("build_target_all_box_skill_level", 10) or 10)
    include_bonus = bool(cfg.get_value("build_target_all_box_include_bonus_traces", True))

    report = calculate_box_build_plan(
        characters,
        target_level=target_level,
        target_basic_level=target_basic,
        target_main_level=target_main,
        include_bonus_traces=include_bonus,
    )
    saved = save_box_build_report(report, report_path)
    summary = report["summary"]
    log.info(
        f"全角色满级满技能培养计划已更新：{report['unfinished_characters']}/{report['total_characters']} 名角色待培养，"
        f"预计总开拓力 {summary['estimated_stamina']}（约 {summary['estimated_days']} 天），详情已保存至 {saved}"
    )

    if cfg.get_value("build_target_all_box_sync_power_plan", True) and report["power_plan"]:
        cfg.set_value("power_plan", report["power_plan"])
        log.info(f"已自动将 {len(report['power_plan'])} 项材料刷取任务同步至体力计划")

    return report
