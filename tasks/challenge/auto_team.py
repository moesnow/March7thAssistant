"""基于导出角色面板（characters.json）与社区标准数值模型的三深渊全局最优自动配队模块。

设计亮点：
1. 社区公认乘区数值模型（仿 Fribbels Combo DMG / KQM 星铁乘区与行动值公式）：
   - 严格区分装备完整度门槛（缺光锥、少遗器、低行迹、低血防脆皮默认移出主力池并按装备完好度等比折扣协同分）；
   - 伤害输出按真实星铁乘区计算：基础缩放（ATK/HP/DEF/击破/欢愉）× 双暴期望（含诗人 4 件套等实战暴击/暴伤套装加成）
     × 属伤增伤 × 速度行动值阈值（120/134/143/160/170）× 行迹/光锥/遗器/星魂；
   - 拐位按真实增幅模型评分（知更鸟看攻击+充能、花火/星期日/鸭鸭看暴伤+速度、阮·梅看击破、缇宝/昔涟看生命+副C输出、爻光看欢愉+速度），
     与主 C / 副 C 构成乘法队伍收益而非简单加法；
   - 生存底线约束：按生存位真实血/防/攻/治疗加成/速度/行迹计算生存可靠性，无生存位或低练度生存位施加硬折扣，优先确保无人值守“先活下去”；
2. 关卡环境实时读取与弱点抗性乘区：
   - 进入编队界面后实时 OCR 读取当期环境 Buff（记忆紊流 / 荒腔走板 / 末日灾厄）与污染等级，并用内置属性图标模板识别各节点“建议属性”弱点；
   - 弱点匹配按真实抗性乘区（0% 抗性 1.0x vs 非弱点 20% 抗性 0.8x + 削韧增益，兼顾植入/无视弱点角色）计算；
3. 按主 C 分桶的多样化候选池 + 分支限界全局求解：
   - 彻底避免全局截断导致 3 队星启无解而退化为 4C 自杀队；
4. 开打前自动刷新 Box + 同次任务短窗复用：
   - 默认 `challenge_auto_team_refresh_days: 0`（每次实际进入未满星深渊前自动更新角色面板，60 分钟内连续挑战多深渊自动复用，已满星跳过时不导出）。
"""

from __future__ import annotations

import itertools
import json
import math
import os
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from module.logger import log
from tasks.base.task_steps import FATAL_GAME_ERRORS
from utils import paths
from .combat_model import (
    THREE_SP_PER_TURN_KEYS,
    calc_break_level_mult,
    calc_crit_mult,
    calc_def_mult,
    calc_relic_quality_factor,
    calc_trace_multiplier,
    get_light_cone_modifiers,
    get_relic_set_modifiers,
    simulate_team_damage,
)


CHARACTER_NAMES_PATH = Path("assets/config/character_names.json")
CHARACTER_ASSETS_DIR = Path("assets/images/share/character")
ELEMENT_ASSETS_DIR = Path("assets/images/share/character_panel")
BUNDLED_META_PATH = Path("assets/config/challenge_meta.json")

TRAILBLAZER_PATH_SUFFIX = {
    "毁灭": "Destruction",
    "存护": "Preservation",
    "同谐": "Imaginary",
    "记忆": "Remembrance",
    "欢愉": "Elation",
}

SUSTAIN_PATHS = {"存护", "丰饶"}
DPS_PATHS = {"毁灭", "巡猎", "智识", "记忆", "欢愉"}
SUPPORT_PATHS = {"同谐", "虚无"}
ELEMENT_NAMES = ("物理", "火", "冰", "雷", "风", "量子", "虚数")
ELEMENT_TEMPLATE_FILES = {
    "物理": "element_physical.png",
    "火": "element_fire.png",
    "冰": "element_ice.png",
    "雷": "element_lightning.png",
    "风": "element_wind.png",
    "量子": "element_quantum.png",
    "虚数": "element_imaginary.png",
}

# refresh_days == 0 时，同一次任务/60 分钟内连续挑战多深渊或追打星启直接复用刚导出的最新面板
SESSION_REUSE_SECONDS = 60 * 60


@dataclass
class StageContext:
    """当前深渊关卡的实时环境信息（当期 Buff 文案 + 各节点敌人弱点集合 + 节点难度权重）。"""

    buff_text: str = ""
    node_weaknesses: list[set[str]] = field(default_factory=list)
    node_weights: list[float] = field(default_factory=list)


def _load_json_file(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _is_number(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val)


def _is_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _is_str_list(val: Any) -> bool:
    return isinstance(val, list) and all(isinstance(item, str) for item in val)


def _is_pair_triples(val: Any) -> bool:
    if not isinstance(val, list):
        return False
    return all(
        isinstance(entry, list)
        and len(entry) == 3
        and isinstance(entry[0], str)
        and isinstance(entry[1], str)
        and _is_number(entry[2])
        for entry in val
    )


def _validate_meta(data: Any) -> bool:
    if not isinstance(data, dict):
        return False
    version = data.get("schema_version")
    if not _is_int(version) or version != 1:
        return False
    packages = data.get("archetype_packages")
    if not isinstance(packages, list):
        return False
    for pkg in packages:
        if not isinstance(pkg, dict):
            return False
        if not isinstance(pkg.get("name"), str) or not pkg["name"]:
            return False
        for key in ("paths", "anchors", "partners", "requires_any"):
            if key in pkg and not _is_str_list(pkg[key]):
                return False
        for key in ("pair_bonus", "full_bonus"):
            if key in pkg and not _is_number(pkg[key]):
                return False
        if "mode_mult" in pkg:
            mm = pkg["mode_mult"]
            if not isinstance(mm, dict) or not all(isinstance(k, str) and _is_number(v) for k, v in mm.items()):
                return False
    for dict_key in ("mode_path_bonus", "mode_character_bonus"):
        mapping = data.get(dict_key)
        if not isinstance(mapping, dict):
            return False
        for mode_name, inner in mapping.items():
            if not isinstance(mode_name, str) or not isinstance(inner, dict):
                return False
            if not all(isinstance(k, str) and _is_number(v) for k, v in inner.items()):
                return False
    for list_key in (
        "four_star_keys", "extra_sustains", "extra_dps", "extra_supports",
        "sub_dps_keys", "weakness_bypass_keys", "weakness_implant_keys", "superbreak_enablers",
        "requires_healer_keys", "true_healer_keys", "pure_shielder_keys",
        "anti_oneshot_sustain_keys", "cleanse_healer_keys",
        "fixed_speed_support_keys", "sp_battery_keys", "sp_hungry_keys", "sp_positive_keys",
        "crit_only_support_keys", "break_friendly_support_keys",
        "technique_priority_starter_keys", "technique_state_engage_keys",
        "technique_attack_engage_keys", "technique_dimension_keys", "technique_buff_override_keys",
        "hp_scaling_keys", "def_scaling_keys", "atk_sustain_keys",
        "atk_support_keys", "cd_support_keys",
        "break_scaling_keys", "dot_scaling_keys", "dot_beneficiary_keys",
        "dual_dps_allowed_archetypes",
    ):
        if list_key in data and not _is_str_list(data[list_key]):
            return False
    if "support_amp_overrides" in data:
        overrides = data["support_amp_overrides"]
        if not isinstance(overrides, dict) or not all(isinstance(k, str) and _is_number(v) for k, v in overrides.items()):
            return False
    if "sustain_amp_overrides" in data:
        sus_ov = data["sustain_amp_overrides"]
        if not isinstance(sus_ov, dict):
            return False
        for k, inner in sus_ov.items():
            if not isinstance(k, str) or not isinstance(inner, dict):
                return False
            if not all(isinstance(ik, str) and _is_number(iv) for ik, iv in inner.items()):
                return False
    if "sustain_eidolon_survival_bonus" in data:
        eid_ov = data["sustain_eidolon_survival_bonus"]
        if not isinstance(eid_ov, dict):
            return False
        for k, rule in eid_ov.items():
            if not isinstance(k, str) or not isinstance(rule, dict):
                return False
            if "min_eidolon" in rule and not _is_number(rule["min_eidolon"]):
                return False
            if "mult" in rule and not _is_number(rule["mult"]):
                return False
    if "eidolon_breakpoints" in data:
        eb = data["eidolon_breakpoints"]
        if not isinstance(eb, dict):
            return False
        for char_key, tiers in eb.items():
            if not isinstance(char_key, str) or not isinstance(tiers, dict):
                return False
            for threshold_key, rule in tiers.items():
                if not isinstance(threshold_key, str) or not threshold_key.isdigit():
                    return False
                th_int = int(threshold_key)
                if th_int < 1 or th_int > 6 or not isinstance(rule, dict):
                    return False
                for num_k in ("dps_mult", "support_mult", "sustain_mult"):
                    if num_k in rule and (not _is_number(rule[num_k]) or float(rule[num_k]) <= 0):
                        return False
                if "relax_specialist_off_fit" in rule:
                    val = rule["relax_specialist_off_fit"]
                    if not _is_number(val) or float(val) < 0 or float(val) > 1.5:
                        return False
                if "dps_path_min_count" in rule:
                    val = rule["dps_path_min_count"]
                    if not _is_int(val) or val < 0:
                        return False
                if "clear_sp_hungry" in rule and not isinstance(rule["clear_sp_hungry"], bool):
                    return False
    if "sustain_path_synergy" in data:
        syn = data["sustain_path_synergy"]
        if not isinstance(syn, dict):
            return False
        for k, rule in syn.items():
            if not isinstance(k, str) or not isinstance(rule, dict):
                return False
            if "path" in rule and not isinstance(rule["path"], str):
                return False
            if "tiers" in rule:
                tiers = rule["tiers"]
                if not isinstance(tiers, list) or not all(
                    isinstance(t, list) and len(t) == 2 and _is_int(t[0]) and _is_number(t[1])
                    for t in tiers
                ):
                    return False
    if "specialist_support_rules" in data:
        spec = data["specialist_support_rules"]
        if not isinstance(spec, dict):
            return False
        for k, rule in spec.items():
            if not isinstance(k, str) or not isinstance(rule, dict):
                return False
            if "path" in rule and not isinstance(rule["path"], str):
                return False
            if "min_path_count" in rule and not _is_int(rule["min_path_count"]):
                return False
            if "allowed_dps" in rule and not _is_str_list(rule["allowed_dps"]):
                return False
            if "off_fit" in rule and not _is_number(rule["off_fit"]):
                return False
    if "dps_path_requirements" in data:
        reqs = data["dps_path_requirements"]
        if not isinstance(reqs, dict):
            return False
        for k, rule in reqs.items():
            if not isinstance(k, str) or not isinstance(rule, dict):
                return False
            if "path" in rule and not isinstance(rule["path"], str):
                return False
            if "min_count" in rule and not _is_int(rule["min_count"]):
                return False
            if "penalty" in rule and not _is_number(rule["penalty"]):
                return False
    for pair_key in ("bis_core_pairs", "anti_synergy_pairs"):
        if pair_key in data and not _is_pair_triples(data[pair_key]):
            return False
    for rules_key in ("buff_rules", "buff_keyword_rules"):
        if rules_key in data:
            rules = data[rules_key]
            if not isinstance(rules, list):
                return False
            for rule in rules:
                if not isinstance(rule, dict):
                    return False
                if "archetype" in rule and not isinstance(rule["archetype"], str):
                    return False
                if "keywords" in rule and not _is_str_list(rule["keywords"]):
                    return False
                if "paths" in rule and not _is_str_list(rule["paths"]):
                    return False
                if "bonus" in rule and not _is_number(rule["bonus"]):
                    return False
    return True


def _parse_iso_age_seconds(timestamp_text: str | None) -> float | None:
    if not timestamp_text:
        return None
    try:
        raw = str(timestamp_text)
        ts = datetime.fromisoformat(raw if "T" in raw else f"{raw}T00:00:00+00:00")
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - ts.astimezone(timezone.utc)).total_seconds()
    except ValueError:
        return None


def _is_iso_stale(timestamp_text: str | None, refresh_days: int) -> bool:
    if refresh_days <= 0:
        return False
    age_seconds = _parse_iso_age_seconds(timestamp_text)
    if age_seconds is None:
        return True
    return (age_seconds / 86400.0) >= refresh_days


def _is_box_stale(timestamp_text: str | None, refresh_days: int) -> bool:
    """判断角色面板缓存是否需要刷新。

    - refresh_days < 0：仅缺失/损坏时导出；
    - refresh_days == 0：每次实际开打深渊前自动刷新（60 分钟内连打多深渊直接复用）；
    - refresh_days > 0：超过指定天数后自动刷新。
    """
    if refresh_days < 0:
        return False
    age_seconds = _parse_iso_age_seconds(timestamp_text)
    if age_seconds is None:
        return True
    if refresh_days == 0:
        return age_seconds >= SESSION_REUSE_SECONDS
    return (age_seconds / 86400.0) >= refresh_days


def load_challenge_meta(
    cfg=None,
    *,
    bundled_path: Path | str = BUNDLED_META_PATH,
    cache_path: Path | str | None = None,
    fetcher=None,
) -> dict[str, Any]:
    """加载配队元数据；未配置远程地址时直接使用内置数据；配置了远程 URL 时按来源绑定缓存并严格校验。"""
    bundled = Path(bundled_path)
    cache = Path(cache_path) if cache_path is not None else (Path(paths.characters_path()).parent / "challenge_meta.json")

    meta_url = ""
    refresh_days = 7
    if cfg is not None:
        meta_url = str(cfg.get_value("challenge_auto_team_meta_url", "") or "").strip()
        raw_days = cfg.get_value("challenge_auto_team_meta_refresh_days", 7)
        refresh_days = int(7 if raw_days is None else raw_days)

    if not meta_url:
        return _load_json_file(bundled)

    cached_data = None
    if cache.is_file():
        try:
            loaded = _load_json_file(cache)
            if _validate_meta(loaded) and loaded.get("_source_url") == meta_url:
                cached_data = loaded
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            log.warning(f"读取本地配队元数据缓存失败：{error}")

    cache_ts = cached_data.get("_fetched_at") if cached_data else None
    if cached_data is None or _is_iso_stale(cache_ts, refresh_days):
        try:
            if fetcher is not None:
                remote = fetcher(meta_url)
            else:
                with urllib.request.urlopen(meta_url, timeout=8) as resp:
                    remote = json.loads(resp.read().decode("utf-8"))
            if _validate_meta(remote):
                remote = dict(remote)
                remote["_fetched_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
                remote["_source_url"] = meta_url
                os.makedirs(cache.parent, exist_ok=True)
                tmp = cache.with_suffix(".json.tmp")
                tmp.write_text(json.dumps(remote, ensure_ascii=False, indent=2), encoding="utf-8")
                os.replace(tmp, cache)
                log.info(f"已自动更新深渊配队元数据（updated_at={remote.get('updated_at')}）")
                return remote
            log.warning("远程深渊配队元数据格式校验未通过，继续使用本地数据")
        except Exception as error:
            log.warning(f"自动更新深渊配队元数据失败，安全回退本地数据：{error}")

    if cached_data is not None:
        return cached_data
    return _load_json_file(bundled)


def _normalize_name(name: str) -> str:
    return (
        (name or "")
        .strip()
        .replace("•", "·")
        .replace("・", "·")
        .replace("．", "·")
        .replace(" ", "")
    )


def load_character_name_map(path: Path | str = CHARACTER_NAMES_PATH) -> dict[str, str]:
    """返回 {规范化中文名: 英文角色Key}（跳过时装皮肤重复项，优先基础立绘 Key）。"""
    data = _load_json_file(Path(path))
    reverse: dict[str, str] = {}
    for key, cn_name in data.items():
        if "「" in cn_name:
            continue
        norm = _normalize_name(cn_name)
        reverse.setdefault(norm, key)
    return reverse


def resolve_character_key(
    char: dict[str, Any],
    name_map: dict[str, str],
    *,
    trailblazer_gender: str = "stelle",
) -> str | None:
    """将 characters.json 中的角色条目解析为 challenge 使用的英文头像 Key。"""
    path = (char.get("path") or "").strip()
    name = _normalize_name(char.get("name") or "")

    if char.get("is_trailblazer"):
        suffix = TRAILBLAZER_PATH_SUFFIX.get(path)
        if not suffix:
            return None
        prefix = "Caelum" if str(trailblazer_gender).lower() == "caelum" else "Stelle"
        return f"{prefix}{suffix}"

    if name == "三月七":
        if path == "巡猎" or char.get("element") == "虚数":
            return "March7thImaginary"
        return "March7th"

    if name in name_map:
        return name_map[name]

    for suffix_char in ("（", "("):
        if suffix_char in name:
            base = name.split(suffix_char, 1)[0]
            if base in name_map:
                return name_map[base]

    return None


def _identity_group(char_key: str, char: dict[str, Any]) -> str:
    if char.get("is_trailblazer") or char_key.startswith(("Stelle", "Caelum")):
        return "__trailblazer__"
    if char_key in ("March7th", "March7thImaginary"):
        return "__march7th__"
    return char_key


def _stat_total(stats: dict[str, Any], key: str) -> float:
    base = stats.get("base") if isinstance(stats, dict) else None
    entry = base.get(key) if isinstance(base, dict) else None
    if isinstance(entry, dict):
        return float(entry.get("total") or 0.0)
    return float(entry or 0.0)


def _stat_base(stats: dict[str, Any], key: str) -> float:
    base = stats.get("base") if isinstance(stats, dict) else None
    entry = base.get(key) if isinstance(base, dict) else None
    if isinstance(entry, dict) and entry.get("base"):
        return float(entry.get("base") or 0.0)
    return 0.0


def _stat_adv(stats: dict[str, Any], key: str) -> float:
    adv = stats.get("advanced") if isinstance(stats, dict) else None
    if isinstance(adv, dict):
        return float(adv.get(key) or 0.0)
    return 0.0


def _stat_max_dmg(stats: dict[str, Any]) -> float:
    dmg = stats.get("damage") if isinstance(stats, dict) else None
    if not isinstance(dmg, dict):
        return 0.0
    vals = [float(v or 0.0) for k, v in dmg.items() if k.endswith("_dmg")]
    return max(vals, default=0.0)


def classify_role(char_key: str, char: dict[str, Any], meta: dict[str, Any] | None = None) -> str:
    """将角色分类为 sustain / dps / support（支持按真实治疗加成面板自动识别新命途生存位）。"""
    m = meta or load_challenge_meta()
    path = (char.get("path") or "").strip()
    if char_key in set(m.get("extra_sustains", ())) or path in SUSTAIN_PATHS:
        return "sustain"
    # 零硬编码新生存位推断：记忆/欢愉等新命途若实装治疗加成躯干（>= 20% OHB），直接识别为生存位
    stats = char.get("stats")
    if isinstance(stats, dict) and _stat_adv(stats, "outgoing_healing") >= 20.0:
        return "sustain"
    if char_key in set(m.get("extra_dps", ())):
        return "dps"
    if char_key in set(m.get("extra_supports", ())) or path in SUPPORT_PATHS:
        return "support"
    if path in DPS_PATHS:
        return "dps"
    return "support"


def _set_piece_counts(char: dict[str, Any]) -> dict[str, int]:
    relics = char.get("relics") or {}
    sets = relics.get("sets") if isinstance(relics, dict) else []
    counts: dict[str, int] = {}
    if isinstance(sets, list):
        for entry in sets:
            if isinstance(entry, dict) and entry.get("name"):
                name = str(entry["name"])
                counts[name] = max(counts.get(name, 0), int(entry.get("pieces") or 0))
    return counts


def _has_set(set_counts: dict[str, int], prefix: str, min_pieces: int) -> bool:
    return any(prefix in name and pieces >= min_pieces for name, pieces in set_counts.items())


def _core_skill_average(char: dict[str, Any]) -> float:
    """计算核心行迹均值（优先排除普攻，避免 6 级满级普攻拉低 10/10/10 核心技能评分）。"""
    skills = char.get("skills") or []
    core = []
    all_lv = []
    for s in skills:
        if not isinstance(s, dict) or s.get("level") is None:
            continue
        lv = float(s["level"])
        max_lv = float(s.get("max_level") or 0)
        stype = str(s.get("type") or "")
        # 归一化到 10 级制（如 6 级满的忆灵技/普攻按 10/6 折算）
        norm = min(lv / max_lv * 10.0, 10.5) if max_lv > 0 else min(lv, 10.5)
        all_lv.append(norm)
        if stype != "普攻":
            core.append(norm)
    target = core or all_lv
    if not target:
        return 6.0
    return sum(target) / len(target)


def equipment_readiness(char: dict[str, Any], role: str = "dps") -> tuple[float, bool, dict[str, float]]:
    """评估角色装备与练度完好度，返回 (readiness_mult, is_combat_ready, breakdown)。

    社区共识硬底线：
    - 无光锥 / 光锥等级 < 40：损失 ~45% 基础面板与整个光锥特效 -> 标记为未整备（is_combat_ready=False）；
    - 遗器 < 4 件或平均强化 < +6：面板与血防严重残缺、极易暴毙 -> 标记为未整备；
    - 导出真实面板血量 < 2100 且防御 < 900：高难本单次 AoE 即阵亡 -> 标记为未整备；
    - 行迹均级过低（如核心技能 < 5）：大幅折损实战倍率与保人能力。
    """
    level = float(char.get("level") or 0)
    level_factor = min(max(level, 1.0) / 80.0, 1.0) ** 1.5

    is_ready = level >= 60.0

    # 1. 光锥完好度
    lc = char.get("light_cone")
    if not isinstance(lc, dict) or float(lc.get("level") or 0) < 40.0:
        lc_factor = 0.28
        is_ready = False
    else:
        lc_level = float(lc.get("level") or 0)
        lc_super = float(lc.get("superimposition") or 1)
        lc_path = (lc.get("path") or "").strip()
        char_path = (char.get("path") or "").strip()
        path_match = 1.0 if (not lc_path or not char_path or lc_path == char_path) else 0.72
        lc_stats = lc.get("stats") or {}
        is_five_star_lc = (
            isinstance(lc_stats, dict)
            and sum(float(lc_stats.get(k) or 0) for k in ("hp", "atk", "def")) >= 1950.0
        )
        rarity_mult = 1.08 if is_five_star_lc else 0.98
        super_mult = 1.0 + 0.025 * min(max(lc_super - 1.0, 0.0), 4.0)
        lc_factor = (0.55 + 0.45 * min(lc_level / 80.0, 1.0)) * path_match * rarity_mult * super_mult

    # 2. 遗器完好度
    relics = char.get("relics") or {}
    pieces = relics.get("pieces") if isinstance(relics, dict) else []
    piece_count = min(len(pieces), 6) if isinstance(pieces, list) else 0
    avg_relic_lv = (
        sum(float(p.get("level") or 0) for p in pieces if isinstance(p, dict)) / len(pieces)
        if pieces
        else 0.0
    )
    if piece_count < 4 or avg_relic_lv < 6.0:
        relic_factor = 0.25
        is_ready = False
    elif piece_count < 6:
        relic_factor = (0.62 + 0.14 * (piece_count - 4)) * (0.65 + 0.35 * min(avg_relic_lv / 15.0, 1.0))
    else:
        relic_factor = 0.62 + 0.38 * min(avg_relic_lv / 15.0, 1.0)

    # 3. 核心行迹完好度
    avg_core_skill = _core_skill_average(char)
    trace_factor = 0.48 + 0.52 * min(avg_core_skill / 10.0, 1.04)
    if avg_core_skill < 5.0:
        trace_factor *= 0.80

    # 4. 真实面板生存底线检查（防止扒光遗器/光锥的脆皮上场即阵亡）
    stats = char.get("stats")
    survival_floor_mult = 1.0
    if isinstance(stats, dict) and stats:
        hp = _stat_total(stats, "hp")
        defense = _stat_total(stats, "def")
        if hp > 0 and hp < 2100.0 and defense < 900.0:
            is_ready = False
            survival_floor_mult = 0.45
        elif hp > 0 and hp < 2500.0 and defense < 950.0:
            survival_floor_mult = 0.82

    readiness = level_factor * lc_factor * relic_factor * trace_factor * survival_floor_mult
    return readiness, is_ready, {
        "level_factor": level_factor,
        "lc_factor": lc_factor,
        "relic_factor": relic_factor,
        "trace_factor": trace_factor,
        "survival_floor_mult": survival_floor_mult,
        "piece_count": float(piece_count),
        "avg_relic_lv": avg_relic_lv,
        "avg_core_skill": avg_core_skill,
    }


def _action_rate_mult(spd: float, *, slow_poet: bool = False, fixed_speed_support: bool = False) -> float:
    """基于星铁标准 5 轮（550 AV）行动值公式计算速度行动倍率，体现 120/134/143/160/170 真实阈值。"""
    if slow_poet:
        # 哀歌覆国的诗人 4 件套专为 <95 低速主/副 C 设计，不能按低速惩罚
        return 1.12
    if fixed_speed_support:
        # 知更鸟大招期间固定 90 速（常见 118-122 速配翁瓦克首动开大），按标准循环倍率计
        return 1.10
    if spd <= 0:
        return 0.95
    # 5 轮 = 150 + 4 * 100 = 550 AV；134 速为 7.37 动（经典首轮 2 动门槛），160 速为 8.8 动
    raw_actions = (550.0 * spd) / 10000.0
    discrete_bonus = 0.0
    if spd >= 170.0:
        discrete_bonus = 0.08
    elif spd >= 160.0:
        discrete_bonus = 0.06
    elif spd >= 143.0:
        discrete_bonus = 0.04
    elif spd >= 134.0:
        discrete_bonus = 0.03
    elif spd >= 120.0:
        discrete_bonus = 0.01
    # 以 120 速（6.6 动）为 1.0 基准，平滑限制在 [0.85, 1.48]
    return min(max((raw_actions / 6.6) + discrete_bonus, 0.85), 1.48)


def infer_scaling_profile(char_key: str, char: dict[str, Any], meta: dict[str, Any]) -> str:
    """推断角色属性缩放模型：先查元数据，未知新角色直接从真实导出面板动态推断。"""
    if char_key in set(meta.get("break_scaling_keys", ())):
        return "break"
    if char_key in set(meta.get("dot_scaling_keys", ())):
        return "dot"
    if char_key in set(meta.get("atk_sustain_keys", ())):
        return "atk_sustain"
    if char_key in set(meta.get("atk_support_keys", ())):
        return "atk_support"
    if char_key in set(meta.get("cd_support_keys", ())):
        return "cd_support"
    if char_key in set(meta.get("def_scaling_keys", ())):
        return "def"
    if char_key in set(meta.get("hp_scaling_keys", ())):
        return "hp"
    if char.get("path") == "欢愉":
        return "elation"

    stats = char.get("stats") or {}
    if isinstance(stats, dict) and stats:
        if _stat_adv(stats, "break_effect") >= 120.0:
            return "break"
        if _stat_adv(stats, "elation") > 0:
            return "elation"
        if _stat_total(stats, "def") >= 2500.0:
            return "def"
        if _stat_total(stats, "hp") >= 5200.0 and _stat_total(stats, "atk") < 2200.0:
            return "hp"
        if _stat_adv(stats, "effect_hit_rate") >= 60.0 and char.get("path") == "虚无":
            return "dot"
    return "crit_atk"


def _combat_set_bonuses(char: dict[str, Any], spd: float, hp: float) -> tuple[float, float, float, float]:
    """根据已装备遗器套装返回 (额外暴击率%, 额外暴伤%, 额外增伤%, 额外通用/无视防御倍率)。"""
    sets = _set_piece_counts(char)
    bonus_cr = 0.0
    bonus_cd = 0.0
    bonus_dmg = 0.0
    special_mult = 1.0

    # 4 件套实战效果
    if _has_set(sets, "哀歌覆国", 4):
        if spd > 0 and spd < 95.0:
            bonus_cr += 32.0
        elif spd > 0 and spd < 110.0:
            bonus_cr += 20.0
    if _has_set(sets, "死水深潜", 4):
        bonus_cr += 4.0
        bonus_cd += 24.0
        bonus_dmg += 12.0
    if _has_set(sets, "荡除蠹灾", 4):
        special_mult *= 1.15  # 击破/超击破无视防御
    if _has_set(sets, "幽锁深牢", 4):
        special_mult *= 1.13  # DoT 无视防御
    if _has_set(sets, "繁星璀璨", 4):
        special_mult *= 1.11  # 量子无视防御
    if any(_has_set(sets, p, 4) for p in ("识海迷坠", "闪耀功勋", "再创天地", "戏梦点星", "星如我见", "风举云飞", "毁烬焚骨", "恶海逐波")):
        special_mult *= 1.10
    elif any(pieces >= 4 for pieces in sets.values()):
        special_mult *= 1.06

    # 2 件套位面饰品实战效果
    if _has_set(sets, "谧宁拾骨", 2) and (hp <= 0 or hp >= 5000.0):
        bonus_cd += 28.0
    if _has_set(sets, "出云显世", 2):
        bonus_cr += 12.0
    if _has_set(sets, "奔狼的都", 2):
        bonus_cd += 25.0
        bonus_dmg += 20.0
    if _has_set(sets, "繁星竞技", 2) or _has_set(sets, "停转的萨", 2) or _has_set(sets, "天国", 2) or _has_set(sets, "零号关卡", 2):
        bonus_dmg += 16.0
    if _has_set(sets, "沉陆海域", 2) or _has_set(sets, "生命的翁", 2) or _has_set(sets, "折断的龙", 2) or _has_set(sets, "永恒之地", 2):
        special_mult *= 1.05
    elif sum(1 for pieces in sets.values() if pieces >= 2) >= 2:
        special_mult *= 1.03

    return bonus_cr, bonus_cd, bonus_dmg, special_mult


def _resolve_eidolon_breakpoints(char_key: str, eidolon: float, meta: dict[str, Any]) -> dict[str, Any]:
    """按社区元数据汇总角色在当前星魂下已激活的关键质变倍率与机制解锁。"""
    dps_mult = 1.0
    support_mult = 1.0
    sustain_mult = 1.0
    relax_off_fit: float | None = None
    dps_path_min_count: int | None = None
    clear_sp_hungry = False

    tiers = (meta.get("eidolon_breakpoints") or {}).get(char_key)
    if isinstance(tiers, dict) and eidolon >= 1:
        for threshold_key, rule in sorted(tiers.items(), key=lambda kv: int(kv[0])):
            if not isinstance(rule, dict) or eidolon < int(threshold_key):
                continue
            if "dps_mult" in rule:
                dps_mult *= float(rule["dps_mult"])
            if "support_mult" in rule:
                support_mult *= float(rule["support_mult"])
            if "sustain_mult" in rule:
                sustain_mult *= float(rule["sustain_mult"])
            if "relax_specialist_off_fit" in rule:
                val = float(rule["relax_specialist_off_fit"])
                relax_off_fit = val if relax_off_fit is None else max(relax_off_fit, val)
            if "dps_path_min_count" in rule:
                val = int(rule["dps_path_min_count"])
                dps_path_min_count = val if dps_path_min_count is None else min(dps_path_min_count, val)
            if rule.get("clear_sp_hungry") is True:
                clear_sp_hungry = True

    return {
        "dps_mult": min(max(dps_mult, 0.5), 1.65),
        "support_mult": min(max(support_mult, 0.5), 1.55),
        "sustain_mult": min(max(sustain_mult, 0.5), 1.45),
        "relax_specialist_off_fit": relax_off_fit,
        "dps_path_min_count": dps_path_min_count,
        "clear_sp_hungry": clear_sp_hungry,
    }


def _compute_character_metrics(
    char_key: str,
    char: dict[str, Any],
    role: str,
    meta: dict[str, Any],
) -> dict[str, Any]:
    """按社区公认乘区模型计算角色三项核心指标：dps_output / support_amp / sustain_power。"""
    readiness, is_ready, eq = equipment_readiness(char, role)
    profile = infer_scaling_profile(char_key, char, meta)
    sets = _set_piece_counts(char)
    is_four_star = char_key in set(meta.get("four_star_keys", ()))
    is_trailblazer = char_key.startswith(("Stelle", "Caelum", "Caelus"))
    is_sub_dps = char_key in set(meta.get("sub_dps_keys", ()))

    eidolon = float(char.get("eidolon") or 0)
    bp = _resolve_eidolon_breakpoints(char_key, eidolon, meta)
    if is_four_star:
        eidolon_mult = 1.0 + 0.025 * min(eidolon, 6.0)
        rarity_mult = 0.84
    elif is_trailblazer:
        # 开拓者 E6 为主线免费星魂，按稳健成长曲线计，避免虚高盖过限定同谐/辅助
        eidolon_mult = 1.0 + 0.025 * min(eidolon, 6.0)
        rarity_mult = 0.96
    else:
        eidolon_mult = 1.0 + 0.09 * min(eidolon, 2.0) + 0.04 * max(min(eidolon, 6.0) - 2.0, 0.0)
        rarity_mult = 1.0

    stats = char.get("stats")
    has_real_stats = isinstance(stats, dict) and bool(stats.get("base") or stats.get("advanced"))
    char_lv = float(char.get("level") or 80.0)
    trace_mult = calc_trace_multiplier(char.get("skills"))
    relic_quality = calc_relic_quality_factor(char)

    if has_real_stats:
        hp = _stat_total(stats, "hp")
        atk = _stat_total(stats, "atk")
        defense = _stat_total(stats, "def")
        spd = _stat_total(stats, "spd")
        base_hp = _stat_base(stats, "hp") or max(hp * 0.40, 900.0)
        base_atk = _stat_base(stats, "atk") or max(atk * 0.45, 900.0)
        base_def = _stat_base(stats, "def") or max(defense * 0.50, 500.0)
        base_spd = _stat_base(stats, "spd") or 100.0
        cr = _stat_adv(stats, "crit_rate")
        cd = _stat_adv(stats, "crit_dmg")
        be = _stat_adv(stats, "break_effect")
        ehr = _stat_adv(stats, "effect_hit_rate")
        effect_res = _stat_adv(stats, "effect_res")
        ohb = _stat_adv(stats, "outgoing_healing")
        err = _stat_adv(stats, "energy_regen") or 100.0
        elation = _stat_adv(stats, "elation")
        elem_dmg = _stat_max_dmg(stats)
    else:
        # 兼容极简测试样例（无 stats 字段时按练度估算基准面板）
        hp = 6000.0 if profile == "hp" else (4800.0 if role == "sustain" else 3200.0)
        atk = 3200.0 if profile == "atk_support" else (2600.0 if profile != "hp" else 1600.0)
        defense = 3400.0 if profile == "def" else 1100.0
        spd = 136.0
        base_hp = max(hp * 0.40, 900.0)
        base_atk = max(atk * 0.45, 900.0)
        base_def = max(defense * 0.50, 500.0)
        base_spd = 100.0
        cr = 62.0 if role == "dps" else 20.0
        cd = 160.0 if profile == "cd_support" else (140.0 if role == "dps" else 70.0)
        be = 180.0 if profile == "break" else 20.0
        ehr = 75.0 if profile == "dot" else 10.0
        effect_res = 30.0 if role in ("support", "sustain") else 0.0
        ohb = 34.5 if role == "sustain" and profile != "def" else 0.0
        err = 119.4 if role in ("support", "sustain") else 100.0
        elation = 25.0 if profile == "elation" else 0.0
        elem_dmg = 38.8 if role == "dps" else 0.0

    slow_poet = _has_set(sets, "哀歌覆国", 4) and spd > 0 and spd < 95.0
    fixed_spd_support = char_key in set(meta.get("fixed_speed_support_keys", ()))
    char_path = str(char.get("path") or "")
    lc_mod = get_light_cone_modifiers(
        char.get("light_cone"),
        role=role,
        profile=profile,
        char_path=char_path,
    )
    relic_mod = get_relic_set_modifiers(
        char,
        spd=spd,
        hp=hp,
        atk=atk,
        cr=cr,
        be=be,
        elation=elation,
        effect_res=effect_res,
        same_path_count=2,
        has_memosprite=(char_path == "记忆"),
        has_summon_or_memo=(char_path == "记忆" or char_key in ("JingYuan", "TopazandNumby", "Lingsha")),
        can_spend_3sp_per_turn=(char_key in THREE_SP_PER_TURN_KEYS),
        source_element=str(char.get("element") or ""),
    )

    eff_atk = atk + base_atk * (lc_mod.atk_pct + relic_mod.atk_pct) / 100.0
    eff_hp = hp + base_hp * (lc_mod.hp_pct + relic_mod.hp_pct) / 100.0
    eff_def = defense + base_def * (lc_mod.def_pct + relic_mod.def_pct) / 100.0
    eff_spd = spd + base_spd * (lc_mod.spd_pct + relic_mod.spd_pct) / 100.0
    crit_mult = calc_crit_mult(cr + lc_mod.cr + relic_mod.cr, cd + lc_mod.cd + relic_mod.cd)
    dmg_mult = 1.0 + (elem_dmg + lc_mod.dmg_pct + relic_mod.dmg_pct) / 100.0
    def_ignore_self = lc_mod.def_ignore + relic_mod.def_ignore
    if profile == "break":
        def_ignore_self += lc_mod.break_def_ignore + relic_mod.break_def_ignore
    elif profile == "dot":
        def_ignore_self += lc_mod.dot_def_ignore + relic_mod.dot_def_ignore
    elif profile == "elation":
        def_ignore_self += lc_mod.elation_def_ignore + relic_mod.elation_def_ignore
    def_mult = calc_def_mult(char_lv, def_ignore_self)
    action_mult = _action_rate_mult(eff_spd, slow_poet=slow_poet, fixed_speed_support=fixed_spd_support)

    # 1. DPS 单卡基准输出指数（标准 KQM / Fribbels 乘区方程）
    if profile == "break":
        lv_mult = calc_break_level_mult(char_lv) / 3767.55
        be_mult = 1.0 + max(be + lc_mod.be + relic_mod.be, 0.0) / 100.0
        break_dmg_mult = 1.0 + max(lc_mod.break_dmg_pct + relic_mod.break_dmg_pct, 0.0) / 100.0
        vuln_self = 1.0 + max(lc_mod.break_vuln + relic_mod.break_vuln, 0.0) / 100.0
        raw_dps = 95.0 * lv_mult * be_mult * break_dmg_mult * def_mult * vuln_self * action_mult
    elif profile == "dot":
        ehr_reliability = min(0.68 + max(ehr, 0.0) / 150.0, 1.16)
        raw_dps = 165.0 * max(eff_atk / 2800.0, 0.30) * trace_mult * dmg_mult * ehr_reliability * def_mult * action_mult
    elif profile == "elation":
        elation_base = max(eff_atk / 2800.0, eff_hp / 5600.0, eff_def / 2800.0, 0.85)
        elation_mult = 1.0 + max(elation + lc_mod.elation + relic_mod.elation, 0.0) / 100.0
        raw_dps = 115.0 * elation_base * trace_mult * crit_mult * max(dmg_mult, 1.25) * elation_mult * def_mult * action_mult
    else:
        if profile == "hp":
            base_scale = max(eff_hp / 6000.0, 0.30)
        elif profile == "def":
            base_scale = max(eff_def / 3200.0, 0.30)
        else:
            base_scale = max(eff_atk / 2800.0, 0.30)
        raw_dps = 128.0 * base_scale * trace_mult * crit_mult * dmg_mult * def_mult * action_mult

    dps_output = raw_dps * readiness * relic_quality * eidolon_mult * rarity_mult

    # 2. 拐位团队增幅系数 support_amp（表示给全队输出带来的乘法增幅，典型顶配拐在 0.42~0.68）
    support_amp = 0.0
    if role == "support":
        err_factor = 1.0 + min(max(err - 100.0, 0.0) / 100.0, 0.30) * 0.55
        if profile == "atk_support":
            stat_quality = min(max(atk / 3200.0, 0.45), 1.25)
        elif profile == "cd_support":
            stat_quality = min(max((cd + 60.0) / 230.0, 0.50), 1.28)
        elif profile == "break":
            stat_quality = min(max((be + 60.0) / 220.0, 0.55), 1.25)
        elif profile == "elation":
            stat_quality = min(max(0.85 + elation / 100.0 * 0.7 + max(spd - 120.0, 0.0) / 180.0, 0.65), 1.28)
        elif profile == "hp":
            stat_quality = min(max(hp / 5200.0, 0.55), 1.25)
        elif char.get("path") == "虚无":
            stat_quality = min(max(0.75 + ehr / 140.0 * 0.35 + max(spd - 120.0, 0.0) / 180.0, 0.65), 1.22)
        else:
            stat_quality = min(max(0.80 + max(spd - 120.0, 0.0) / 180.0, 0.65), 1.22)
        support_amp = 0.44 * stat_quality * err_factor * (0.65 + 0.35 * action_mult) * readiness * eidolon_mult * (0.85 if is_four_star else (0.90 if is_trailblazer else 1.0))
        # 由社区元数据驱动的拐位机制系数（如全队拉条/抗穿/回能等面板无法直接体现的机制价值）
        amp_override = float((meta.get("support_amp_overrides") or {}).get(char_key, 1.0))
        support_amp *= amp_override
        # 兼职副 C 的拐位保留实测副 C 输出
        if not is_sub_dps:
            dps_output *= 0.14
        else:
            dps_output *= 0.52
    elif role == "sustain":
        # 由社区元数据驱动的生存位团队增益基准，未收录新角色按通用默认值计算
        sus_override = (meta.get("sustain_amp_overrides") or {}).get(char_key)
        if isinstance(sus_override, dict):
            base_sus_amp = float(sus_override.get("e1", sus_override.get("base", 0.16))) if eidolon >= 1 else float(sus_override.get("base", 0.16))
        else:
            base_sus_amp = 0.16
        support_amp = base_sus_amp * readiness * (1.0 + 0.04 * min(eidolon, 4.0)) * (0.85 if is_four_star else 1.0)
        dps_output *= 0.28 if is_sub_dps else 0.08

    # 3. 生存保人能力 sustain_power（>= 1.05 代表高难本稳保生存）
    # 通用分级：兼具群奶+解控+急救/护盾（长短线稳健）> 厚盾（抗爆发）> 单维减伤/回合奶，叠加真实面板与速度行动值
    sustain_power = 0.0
    if role == "sustain":
        eff_ohb = ohb + lc_mod.ohb + relic_mod.ohb
        shield_bonus = 1.0 + min(max(lc_mod.shield_pct + relic_mod.shield_pct, 0.0) / 100.0, 0.45) * 0.70
        err_bonus = 1.0 + min(max(err + lc_mod.err_pct - 100.0, 0.0) / 100.0, 0.35) * 0.45
        ohb_bonus = 1.0 + min(max(eff_ohb, 0.0) / 100.0, 0.75) * 0.50
        is_cleanse_healer = char_key in set(meta.get("cleanse_healer_keys", ())) or ohb >= 20.0
        is_anti_oneshot = char_key in set(meta.get("anti_oneshot_sustain_keys", ()))
        is_pure_shielder = char_key in set(meta.get("pure_shielder_keys", ()))
        if profile == "def":
            def_scale = min(max(eff_def / 3200.0, 0.45), 1.24)
            sustain_base = def_scale * (ohb_bonus if ohb >= 15.0 else 1.08) * shield_bonus
        elif profile == "atk_sustain":
            atk_scale = min(max(eff_atk / 2450.0, 0.50), 1.24)
            sustain_base = atk_scale * (ohb_bonus if ohb >= 15.0 else 1.08) * shield_bonus
        else:
            hp_scale = min(max(eff_hp / 5000.0, 0.55), 1.18)
            sustain_base = hp_scale * (ohb_bonus if ohb >= 15.0 else 1.02) * shield_bonus
        if is_anti_oneshot and is_cleanse_healer:
            healer_reliability = 1.24
        elif is_anti_oneshot and is_pure_shielder:
            healer_reliability = 1.10
        elif is_anti_oneshot:
            healer_reliability = 1.00
        elif is_cleanse_healer:
            healer_reliability = 1.00
        elif is_pure_shielder:
            healer_reliability = 0.92
        else:
            healer_reliability = 0.90
        eid_rule = (meta.get("sustain_eidolon_survival_bonus") or {}).get(char_key)
        if isinstance(eid_rule, dict) and eidolon >= float(eid_rule.get("min_eidolon", 99)):
            healer_reliability *= float(eid_rule.get("mult", 1.0))
        # 生存位速度直接决定保人覆盖率与产点循环
        spd_sustain = min(max(action_mult, 0.78), 1.22)
        capped_ready = min(readiness, 1.08)
        sustain_power = (
            sustain_base * healer_reliability * err_bonus * spd_sustain * capped_ready
            * (1.0 + 0.04 * min(eidolon, 4.0)) * (0.90 if is_four_star else 1.0)
        )

    # 叠加星魂关键质变倍率（数据驱动，避免所有星魂被当成同等线性微涨）
    dps_output *= bp["dps_mult"]
    if role == "dps":
        # 输出位自带明确团队星魂光环（如卡芙卡/黑天鹅/海瑟音全队 DoT 增伤与减抗）时，记录其团队增幅贡献
        if bp["support_mult"] > 1.0:
            support_amp = (bp["support_mult"] - 1.0) * readiness
    else:
        support_amp *= bp["support_mult"]
    sustain_power *= bp["sustain_mult"]

    # 综合单卡参考分（用于候选排序与对外 investment_score 展示）
    if role == "dps":
        overall = dps_output
    elif role == "support":
        overall = support_amp * 360.0 + dps_output * 0.85
    else:
        overall = sustain_power * 210.0 + support_amp * 180.0 + dps_output * 0.60

    return {
        "readiness": readiness,
        "is_ready": is_ready,
        "profile": profile,
        "dps_output": dps_output,
        "support_amp": support_amp,
        "sustain_power": sustain_power,
        "overall": overall,
        "is_sub_dps": is_sub_dps,
        "is_four_star": is_four_star,
        "is_trailblazer": is_trailblazer,
        "hp": hp,
        "atk": atk,
        "defense": defense,
        "spd": spd,
        "base_hp": base_hp,
        "base_atk": base_atk,
        "base_def": base_def,
        "base_spd": base_spd,
        "cr": cr,
        "cd": cd,
        "be": be,
        "ehr": ehr,
        "effect_res": effect_res,
        "ohb": ohb,
        "err": err,
        "elation": elation,
        "elem_dmg": elem_dmg,
        "trace_mult": trace_mult,
        "relic_quality": relic_quality,
        "slow_poet": slow_poet,
        "raw_char": char,
        "eidolon_relax_off_fit": bp["relax_specialist_off_fit"],
        "eidolon_dps_path_min_count": bp["dps_path_min_count"],
        "eidolon_clear_sp_hungry": bp["clear_sp_hungry"],
        "eq": eq,
    }


def investment_score(
    char: dict[str, Any],
    *,
    char_key: str = "",
    role: str = "dps",
    meta: dict[str, Any] | None = None,
) -> float:
    """对外保留的综合单卡战力评分（基于真实面板乘区、装备完好度与行迹光锥）。"""
    m = meta or load_challenge_meta()
    metrics = _compute_character_metrics(char_key, char, role, m)
    return float(metrics["overall"])


def _mode_mult_for_char(char_key: str, char: dict[str, Any], mode: str, meta: dict[str, Any]) -> float:
    """将模式命途/角色权重统一转换为乘法系数（兼容旧版加分型远程元数据）。"""
    path = (char.get("path") or "").strip()
    raw_path = float((meta.get("mode_path_bonus") or {}).get(mode, {}).get(path, 1.0))
    raw_char = float((meta.get("mode_character_bonus") or {}).get(mode, {}).get(char_key, 1.0))
    # 兼容旧版远程 JSON（数值 > 3.0 时视为旧版线性加分，自动平滑折算为乘法系数）
    path_mult = (1.0 + raw_path / 160.0) if (raw_path > 3.0 or raw_path < 0.0) else max(raw_path, 0.5)
    char_mult = (1.0 + raw_char / 160.0) if (raw_char > 3.0 or raw_char < 0.0) else max(raw_char, 0.5)
    return path_mult * char_mult


def _normalize_synergy_weight(raw: float) -> float:
    """兼容新版乘区增量（<= 1.5）与旧版加分型远程元数据（> 1.5 时自动按 1/120 折算）。"""
    if raw > 1.5:
        return raw / 120.0
    return raw


def _buff_multiplier_for_team(
    members: list[dict[str, Any]],
    archetype_name: str,
    stage_context: StageContext | None,
    meta: dict[str, Any],
) -> float:
    if not stage_context or not stage_context.buff_text:
        return 1.0
    buff_text = stage_context.buff_text
    member_paths = {m["path"] for m in members}
    total_amp = 0.0
    for rule in meta.get("buff_keyword_rules") or []:
        if any(kw in buff_text for kw in rule.get("keywords", ())):
            w = _normalize_synergy_weight(float(rule.get("bonus", 0.0)))
            if archetype_name == rule.get("archetype"):
                total_amp += w
            elif member_paths & set(rule.get("paths", ())):
                total_amp += w * 0.55
    return 1.0 + min(total_amp, 0.35)


def _analyze_team_context(
    members: list[dict[str, Any]],
    mode: str,
    meta: dict[str, Any],
) -> dict[str, Any]:
    """统一识别主 C、体系包、双核协同集合与辅助适配函数，确保基础评分与节点弱点评分共享完全一致的队伍上下文。"""
    keys = {member["key"] for member in members}
    readiness_by_key = {member["key"]: float(member.get("readiness", 1.0)) for member in members}

    dps_members = sorted(
        [mem for mem in members if mem["role"] == "dps"],
        key=lambda mem: -float(mem.get("dps_output", 0.0)) * float(mem.get("mode_mult", 1.0)),
    )
    support_members = [mem for mem in members if mem["role"] == "support"]
    sustain_members = [mem for mem in members if mem["role"] == "sustain"]
    primary_dps = dps_members[0] if dps_members else None
    primary_dps_key = primary_dps["key"] if primary_dps else ""
    primary_profile = primary_dps.get("profile", "crit_atk") if primary_dps else "crit_atk"

    best_pkg_amp = 0.0
    best_pkg_name = "泛用配队"
    best_mode_mult = 1.0
    best_pkg_member_keys: set[str] = set()
    best_pkg_enabler_ok = True
    for pkg in meta.get("archetype_packages") or []:
        anchors = set(pkg.get("anchors", ()))
        partners = set(pkg.get("partners", ()))
        pkg_paths = set(pkg.get("paths", ()))
        requires_any = set(pkg.get("requires_any", ()))

        anchor_members = [mem for mem in members if mem["key"] in anchors]
        partner_members = [mem for mem in members if mem["key"] in (partners - anchors)]
        anchor_hits = len(anchor_members)
        partner_hits = len(partner_members) + max(0, anchor_hits - 1)

        if pkg_paths:
            path_members = [mem for mem in members if mem["path"] in pkg_paths]
            if len(path_members) >= 2 and anchor_hits == 0:
                anchor_hits = 1
                partner_hits = max(partner_hits, len(path_members) - 1)
                anchor_members = path_members[:1]
                partner_members = path_members[1:]
            elif anchor_hits > 0:
                unknown_same_path = [
                    mem for mem in path_members
                    if mem["key"] not in anchors and mem["key"] not in partners
                ]
                partner_hits += len(unknown_same_path)
                partner_members = partner_members + unknown_same_path

        if anchor_hits == 0 or partner_hits == 0:
            continue

        involved = anchor_members + partner_members
        involved_keys = {mem["key"] for mem in involved}
        if primary_dps_key and primary_dps_key not in involved_keys:
            continue

        avg_ready = sum(min(float(mem.get("readiness", 1.0)), 1.0) for mem in involved) / max(len(involved), 1)
        pair_w = _normalize_synergy_weight(float(pkg.get("pair_bonus", 0.12)))
        full_w = _normalize_synergy_weight(float(pkg.get("full_bonus", 0.22)))
        pkg_amp = partner_hits * pair_w
        if partner_hits >= 2:
            pkg_amp += full_w * (1.20 if partner_hits >= 3 else 0.70)
        pkg_mode_mult = float((pkg.get("mode_mult") or {}).get(mode, 1.0))
        enabler_ok = not requires_any or bool(keys & requires_any)
        if not enabler_ok:
            pkg_amp *= 0.30
            pkg_mode_mult = 1.0 + (pkg_mode_mult - 1.0) * 0.30
        pkg_amp *= avg_ready

        if pkg_amp * pkg_mode_mult > best_pkg_amp * best_mode_mult:
            best_pkg_amp = pkg_amp
            best_pkg_name = str(pkg.get("name", "泛用配队"))
            best_mode_mult = pkg_mode_mult
            best_pkg_member_keys = involved_keys
            best_pkg_enabler_ok = enabler_ok

    bis_amp = 0.0
    bis_pairs_hit: set[tuple[str, str]] = set()
    for pair in meta.get("bis_core_pairs") or []:
        if len(pair) == 3 and pair[0] in keys and pair[1] in keys:
            pair_ready = min(readiness_by_key.get(pair[0], 0.0), readiness_by_key.get(pair[1], 0.0), 1.0)
            bis_amp += _normalize_synergy_weight(float(pair[2])) * pair_ready
            bis_pairs_hit.add((pair[0], pair[1]))
            bis_pairs_hit.add((pair[1], pair[0]))

    dual_allowed = set(meta.get("dual_dps_allowed_archetypes", ()))
    synergistic_dual_keys: set[str] = set()
    for idx, mem in enumerate(dps_members):
        if idx == 0:
            continue
        mem_profile = mem.get("profile", "crit_atk")
        profile_compatible = (
            (mem_profile == "break" and best_pkg_name == "超击破")
            or (mem_profile == "dot" and best_pkg_name == "DoT队")
            or (mem_profile not in ("break", "dot") and best_pkg_name not in ("超击破", "DoT队"))
        )
        if idx == 1 and profile_compatible and (
            (best_pkg_name in dual_allowed and mem["key"] in best_pkg_member_keys and primary_dps_key in best_pkg_member_keys)
            or (primary_dps_key, mem["key"]) in bis_pairs_hit
        ):
            synergistic_dual_keys.add(mem["key"])

    cd_only_supports = set(meta.get("crit_only_support_keys", ())) | set(meta.get("cd_support_keys", ()))
    break_friendly = set(meta.get("break_friendly_support_keys", ()))
    specialist_rules = meta.get("specialist_support_rules") or {}

    def _support_fit(mem: dict[str, Any]) -> float:
        if primary_profile == "break":
            if mem["key"] in cd_only_supports:
                return 0.35
            if mem.get("profile") == "break" or mem["key"] in break_friendly:
                return 1.0
            return 0.75
        if primary_profile == "dot":
            if mem["key"] in cd_only_supports:
                return 0.40
            return 1.0
        rule = specialist_rules.get(mem["key"])
        if isinstance(rule, dict):
            req_path = rule.get("path")
            min_cnt = int(rule.get("min_path_count", 2))
            allowed_dps = set(rule.get("allowed_dps", ()))
            path_ok = bool(req_path) and sum(1 for x in members if x["path"] == req_path) >= min_cnt
            dps_ok = bool(allowed_dps) and primary_dps_key in allowed_dps
            if not (path_ok or dps_ok):
                base_off_fit = float(rule.get("off_fit", 0.6))
                relax = mem.get("eidolon_relax_off_fit")
                if relax is not None:
                    return max(base_off_fit, float(relax))
                return base_off_fit
        return 1.0

    return {
        "keys": keys,
        "dps_members": dps_members,
        "support_members": support_members,
        "sustain_members": sustain_members,
        "primary_dps": primary_dps,
        "primary_dps_key": primary_dps_key,
        "best_pkg_amp": best_pkg_amp,
        "best_pkg_name": best_pkg_name,
        "best_mode_mult": best_mode_mult,
        "best_pkg_enabler_ok": best_pkg_enabler_ok,
        "bis_amp": bis_amp,
        "synergistic_dual_keys": synergistic_dual_keys,
        "support_fit_fn": _support_fit,
    }


def _weakness_multiplier_for_node(
    members: list[dict[str, Any]],
    node_weaknesses: set[str] | None,
    mode: str,
    meta: dict[str, Any],
) -> float:
    """按星铁标准抗性乘区（RESMult）与破韧窗口（BrokenMult / 量子套 / 劫火套）计算队伍对特定节点的输出倍率。"""
    if not node_weaknesses or not members:
        return 1.0
    if any("trace_mult" in m or "raw_char" in m for m in members):
        ctx = _analyze_team_context(members, mode, meta)
        base_sim = simulate_team_damage(
            members,
            mode,
            meta=meta,
            node_weaknesses=None,
            support_fit_fn=ctx["support_fit_fn"],
            synergistic_dual_keys=ctx["synergistic_dual_keys"],
            archetype_enabler_ok=ctx["best_pkg_enabler_ok"],
        )
        node_sim = simulate_team_damage(
            members,
            mode,
            meta=meta,
            node_weaknesses=node_weaknesses,
            support_fit_fn=ctx["support_fit_fn"],
            synergistic_dual_keys=ctx["synergistic_dual_keys"],
            archetype_enabler_ok=ctx["best_pkg_enabler_ok"],
        )
        base_dmg = float(base_sim.get("total_team_damage") or 0.0)
        node_dmg = float(node_sim.get("total_team_damage") or 0.0)
        if base_dmg > 0:
            return node_dmg / base_dmg

    bypass_keys = set(meta.get("weakness_bypass_keys", ()))
    implant_keys = set(meta.get("weakness_implant_keys", ()))
    team_has_implant = any(m["key"] in implant_keys for m in members)

    off_elem_res = 0.74 if mode == "apocalyptic" else (0.88 if mode == "purefiction" else 0.82)
    on_elem_mult = 1.18 if mode == "apocalyptic" else (1.08 if mode == "purefiction" else 1.12)

    weighted_sum = 0.0
    total_weight = 0.0
    for m in members:
        share = max(float(m.get("dps_output", 0.0)), 1.0) if m["role"] == "dps" else (
            max(float(m.get("dps_output", 0.0)), 0.0) * 0.65 if m.get("is_sub_dps") else 8.0
        )
        elem = m.get("element") or ""
        if elem and elem in node_weaknesses:
            mult = on_elem_mult
        elif m["key"] in bypass_keys or team_has_implant:
            mult = 1.02 if mode != "apocalyptic" else 1.06
        else:
            mult = off_elem_res
        weighted_sum += share * mult
        total_weight += share
    return weighted_sum / total_weight if total_weight > 0 else 1.0


def evaluate_team_composition(
    members: list[dict[str, Any]],
    mode: str,
    *,
    meta: dict[str, Any] | None = None,
    stage_context: StageContext | None = None,
    node_weaknesses: set[str] | None = None,
) -> tuple[float, str]:
    """按社区公认 KQM / Fribbels 全因素战斗乘区方程评估 4 人候选队实战输出与生存综合得分，返回 (总分, 体系名称)。"""
    m = meta or load_challenge_meta()
    ctx = _analyze_team_context(members, mode, m)
    keys = ctx["keys"]
    sustain_members = ctx["sustain_members"]
    primary_dps = ctx["primary_dps"]
    primary_dps_key = ctx["primary_dps_key"]
    best_pkg_amp = ctx["best_pkg_amp"]
    best_pkg_name = ctx["best_pkg_name"]
    best_mode_mult = ctx["best_mode_mult"]
    best_pkg_enabler_ok = ctx["best_pkg_enabler_ok"]
    bis_amp = ctx["bis_amp"]
    synergistic_dual_keys = ctx["synergistic_dual_keys"]
    _support_fit = ctx["support_fit_fn"]

    # 4. 核心：调用星铁标准 KQM / Fribbels 全因素战斗方程计算 4 人队伍周期总期望伤害
    sim = simulate_team_damage(
        members,
        mode,
        meta=m,
        node_weaknesses=node_weaknesses,
        support_fit_fn=_support_fit,
        synergistic_dual_keys=synergistic_dual_keys,
        archetype_enabler_ok=best_pkg_enabler_ok,
    )
    sim_damage = float(sim["total_team_damage"])

    # 非静态面板可完全覆盖的技能循环机制协同（叠层/烧血充能/引爆频率，严格封顶 1.32x，由真实乘区主导排名）
    mech_synergy_mult = 1.0 + min(0.32, best_pkg_amp * 0.32 + min(bis_amp, 0.80) * 0.20)

    # 角色自带命途编队行迹约束（如大黑塔双智识 +80% 暴伤、黄泉双虚无 / E2 单虚无独立乘区）
    path_req_mult = 1.0
    dps_req = (m.get("dps_path_requirements") or {}).get(primary_dps_key)
    if isinstance(dps_req, dict):
        req_path = dps_req.get("path")
        min_cnt = int(dps_req.get("min_count", 2))
        eid_min = primary_dps.get("eidolon_dps_path_min_count") if primary_dps else None
        if eid_min is not None:
            min_cnt = min(min_cnt, int(eid_min))
        if req_path and sum(1 for mem in members if mem["path"] == req_path) < min_cnt:
            path_req_mult = float(dps_req.get("penalty", 0.80))

    # 5. 生存底线乘区（核心原则：先活下去才能拿无阵亡星与打满轮次）
    sustain_count = len(sustain_members)
    if sustain_count == 0:
        survival_mult = 0.50
    elif sustain_count == 1:
        sp = float(sustain_members[0].get("sustain_power", 0.8))
        sus_key = sustain_members[0]["key"]
        sus_syn = (m.get("sustain_path_synergy") or {}).get(sus_key)
        if isinstance(sus_syn, dict):
            syn_path = sus_syn.get("path")
            if syn_path:
                cnt = sum(1 for mem in members if mem["path"] == syn_path)
                for min_cnt, mult in sorted(sus_syn.get("tiers") or [], key=lambda t: -int(t[0])):
                    if cnt >= int(min_cnt):
                        sp *= float(mult)
                        break
        if sp >= 1.05:
            survival_mult = min(1.0 + (sp - 1.05) * 0.22, 1.18)
        else:
            survival_mult = max(0.56, 0.56 + (sp / 1.05) * 0.44)
        req_healer = set(m.get("requires_healer_keys", ()))
        pure_shielders = set(m.get("pure_shielder_keys", ()))
        true_healers = set(m.get("true_healer_keys", ())) or (set(m.get("cleanse_healer_keys", ())) - pure_shielders)
        anti_oneshot = set(m.get("anti_oneshot_sustain_keys", ()))
        if (keys & req_healer) and (sus_key in pure_shielders or sus_key not in true_healers):
            survival_mult *= 0.65
        for pair in m.get("anti_synergy_pairs") or []:
            if len(pair) == 3 and pair[0] in keys and pair[1] in keys:
                survival_mult *= float(pair[2])
        has_fragile_carry = any(
            mem["role"] != "sustain" and 0 < float(mem.get("hp", 0.0)) < 3400.0
            for mem in members
        )
        has_hp_drain_carry = bool(keys & req_healer)
        if (has_fragile_carry or has_hp_drain_carry) and sus_key not in anti_oneshot:
            if float(sustain_members[0].get("spd", 130.0)) < 120.0:
                survival_mult *= 0.81
            elif has_fragile_carry and mode in ("memoryofchaos", "apocalyptic"):
                survival_mult *= 0.94
    else:
        best_sp = max(float(s.get("sustain_power", 0.8)) for s in sustain_members)
        survival_mult = min(0.76, 0.68 + 0.08 * min(best_sp, 1.0))

    unready_count = sum(1 for mem in members if not mem.get("is_ready", True))
    if unready_count > 0:
        survival_mult *= (0.55 ** unready_count)

    # 5.5 战技点（SP）收支经济校验（纳入光锥如镜中故我/过往/飞行、遗器过客套与星魂如流萤 E1 的真实产点）
    sp_hungry_keys = set(m.get("sp_hungry_keys", ()))
    sp_positive_keys = set(m.get("sp_positive_keys", ()))
    sp_battery_keys = set(m.get("sp_battery_keys", ()))
    hungry_cnt = sum(
        1 for mem in members
        if mem["key"] in sp_hungry_keys and not mem.get("eidolon_clear_sp_hungry")
    )
    gear_sp_equiv = int(float(sim.get("sp_bonus_from_gear", 0.0)) >= 0.45)
    positive_cnt = len(keys & sp_positive_keys) + gear_sp_equiv
    sp_mult = 1.0
    if hungry_cnt >= 2 and positive_cnt == 0:
        sp_mult = 0.80
    elif hungry_cnt >= 2 and positive_cnt == 1:
        sp_mult = 0.92
    elif hungry_cnt >= 1 and (keys & sp_battery_keys):
        sp_mult = 1.08

    # 6. 环境 Buff 乘区
    buff_mult = _buff_multiplier_for_team(members, best_pkg_name, stage_context, m)

    total = sim_damage * mech_synergy_mult * path_req_mult * survival_mult * sp_mult * best_mode_mult * buff_mult
    return total, best_pkg_name


def _format_challenge_team(entries: list[dict[str, Any]], meta: dict[str, Any] | None = None) -> list[list[Any]]:
    """按星铁实战规则编排站位与 4 点秘技点计划：
    1. 站位：主 C 放 1 号位（自动吃满沉陆海域露莎卡等 1 号位专属增益）；
    2. 开怪位（-1）：优先选状态入战/强攻击开怪主 C（如遐蝶冥茫拉死龙、流萤、飞霄、银狼LV.999 等），最后施放秘技进战；
    3. 其余 3 位按秘技类型规划（预算共 4 点秘技点）：
       - 状态/强化/治疗/护盾类：全部设为 1；
       - 领域类（全场最多 1 个生效）：只保留优先级最高的 1 名为 1，冲突领域设为 0 避免互相覆盖浪费秘技点；
       - 非开怪位的纯攻击开怪秘技：设为 0，避免在增益位放秘技前提前打怪进战导致后排秘技全部跳过。
    """
    if not entries:
        return []
    m = meta or load_challenge_meta()
    priority_starters = set(m.get("technique_priority_starter_keys", ()))
    state_engage = set(m.get("technique_state_engage_keys", ()))
    attack_engage = set(m.get("technique_attack_engage_keys", ()))
    dim_order = list(m.get("technique_dimension_keys", ()))
    dim_rank = {k: idx for idx, k in enumerate(dim_order)}

    # 1. 将最强输出主 C 排至 1 号位（吃满露莎卡 1 号位攻击加成）
    primary_idx = 0
    best_dps = -1.0
    for idx, item in enumerate(entries):
        if item["role"] == "dps" and float(item.get("dps_output", 0.0)) > best_dps:
            best_dps = float(item.get("dps_output", 0.0))
            primary_idx = idx
    ordered = [entries[primary_idx]] + [e for i, e in enumerate(entries) if i != primary_idx]

    # 2. 选择唯一开怪位（-1）：优先开怪核心 > 状态开怪主C > 攻击开怪主C > 队内其它攻击开怪副C > 1号位主C
    def _starter_priority(idx_item: tuple[int, dict[str, Any]]) -> tuple[int, float]:
        idx, item = idx_item
        key = item["key"]
        dps_val = float(item.get("dps_output", 0.0))
        if key in priority_starters:
            return (5, dps_val)
        if key in state_engage and item["role"] == "dps":
            return (4, dps_val)
        if key in attack_engage and item["role"] == "dps":
            return (3, dps_val)
        if key in attack_engage:
            return (2, dps_val)
        if item["role"] == "dps":
            return (1, dps_val)
        return (0, dps_val)

    starter_idx = max(enumerate(ordered), key=_starter_priority)[0]

    # 3. 在其余位置挑选最多 1 个最高优先级领域类秘技，避免双领域互相覆盖
    best_dim_idx = None
    best_dim_rank = 10**9
    for idx, item in enumerate(ordered):
        if idx == starter_idx:
            continue
        if item["key"] in dim_rank and dim_rank[item["key"]] < best_dim_rank:
            best_dim_rank = dim_rank[item["key"]]
            best_dim_idx = idx

    # 4. 规划全部 4 点秘技点（开怪位 -1 占 1 点，其余最多用 3 点）
    tp_left = 3
    result: list[list[Any]] = []
    for idx, item in enumerate(ordered):
        key = item["key"]
        if idx == starter_idx:
            result.append([key, -1])
            continue
        if tp_left <= 0:
            result.append([key, 0])
            continue
        # 纯攻击开怪类非开怪位不设 1，防止提前进战打断其余角色放秘技
        if key in attack_engage:
            result.append([key, 0])
            continue
        # 冲突的次级领域不施放，防止顶掉更强领域
        if key in dim_rank and idx != best_dim_idx:
            result.append([key, 0])
            continue
        result.append([key, 1])
        tp_left -= 1
    return result


def _generate_candidate_teams(
    eligible: list[dict[str, Any]],
    mode: str,
    meta: dict[str, Any],
    stage_context: StageContext | None = None,
    *,
    team_count: int = 2,
    max_candidates: int = 220,
    per_anchor_limit: int = 16,
) -> list[dict[str, Any]]:
    """按主 C 分桶生成多样化候选队，确保 3 队星启不会因头部 2 体系刷屏而无互斥解。"""
    dps_list = sorted([c for c in eligible if c["role"] == "dps"], key=lambda c: -c["mode_score"])[:16]
    sustain_list = sorted([c for c in eligible if c["role"] == "sustain"], key=lambda c: -c["mode_score"])[:8]
    true_supports = sorted([c for c in eligible if c["role"] == "support"], key=lambda c: -c["mode_score"])[:20]
    all_non_sustains = sorted([c for c in eligible if c["role"] != "sustain"], key=lambda c: -c["mode_score"])[:28]

    if not dps_list:
        dps_list = sorted(eligible, key=lambda c: -c["mode_score"])[:8]

    candidates_by_sig: dict[frozenset[str], dict[str, Any]] = {}
    anchor_buckets: dict[str, list[dict[str, Any]]] = {}
    need_sustain_free = len(sustain_list) < team_count

    bis_lookup: dict[tuple[str, str], float] = {}
    for pair in meta.get("bis_core_pairs") or []:
        if len(pair) == 3:
            w = _normalize_synergy_weight(float(pair[2]))
            bis_lookup[(pair[0], pair[1])] = max(bis_lookup.get((pair[0], pair[1]), 0.0), w)
            bis_lookup[(pair[1], pair[0])] = max(bis_lookup.get((pair[1], pair[0]), 0.0), w)

    def _pair_affinity(anchor: dict[str, Any], cand: dict[str, Any]) -> float:
        best = bis_lookup.get((anchor["key"], cand["key"]), 0.0) * 260.0
        for pkg in meta.get("archetype_packages") or []:
            anchors = set(pkg.get("anchors", ()))
            partners = set(pkg.get("partners", ()))
            pkg_paths = set(pkg.get("paths", ()))
            if (anchor["key"] in anchors and cand["key"] in partners) or (
                pkg_paths and anchor["path"] in pkg_paths and cand["path"] in pkg_paths
            ):
                mult = float((pkg.get("mode_mult") or {}).get(mode, 1.0))
                best = max(best, _normalize_synergy_weight(float(pkg.get("pair_bonus", 0.12))) * 240.0 * mult)
        return best

    for dps in dps_list:
        ranked_sustains = sorted(
            [s for s in sustain_list if s["identity"] != dps["identity"]],
            key=lambda s: -(s["mode_score"] + _pair_affinity(dps, s) * 1.4),
        )[:6]
        sustain_options: list[dict[str, Any] | None] = list(ranked_sustains)
        if not sustain_options or need_sustain_free:
            sustain_options.append(None)

        # 队友池只吸收真辅助（含全部拐与副C）+ 与当前主 C 缩放模型兼容且有明确体系/BiS 协同的双核 DPS，杜绝跨体系抢主 C
        dps_profile = dps.get("profile", "crit_atk")
        synergistic_dps = [
            m for m in all_non_sustains
            if m["role"] == "dps"
            and m["identity"] != dps["identity"]
            and _pair_affinity(dps, m) > 0
            and (
                (m.get("profile", "crit_atk") == dps_profile)
                or (m.get("profile", "crit_atk") not in ("break", "dot") and dps_profile not in ("break", "dot"))
            )
        ]
        mate_pool_map = {m["key"]: m for m in true_supports if m["identity"] != dps["identity"]}
        for m in synergistic_dps:
            mate_pool_map.setdefault(m["key"], m)
        if len(mate_pool_map) < 3:
            for m in all_non_sustains:
                if m["identity"] != dps["identity"]:
                    mate_pool_map.setdefault(m["key"], m)
        ranked_mates = sorted(
            mate_pool_map.values(),
            key=lambda m: -(
                m["mode_score"]
                + _pair_affinity(dps, m) * 1.6
                + (55.0 if m["role"] == "support" else 0.0)
            ),
        )[:10]

        bucket: list[dict[str, Any]] = []
        for sustain in sustain_options:
            used_base = {dps["identity"]}
            base_members = [dps]
            if sustain is not None:
                used_base.add(sustain["identity"])
                base_members.append(sustain)

            mates = [m for m in ranked_mates if m["identity"] not in used_base]
            need = 4 - len(base_members)
            if need <= 0:
                combos = [()]
            elif len(mates) < need:
                combos = [tuple(mates)]
            elif need == 2:
                combos = [
                    (mates[i], mates[j])
                    for i in range(len(mates))
                    for j in range(i + 1, min(len(mates), i + 7))
                    if mates[i]["identity"] != mates[j]["identity"]
                ]
            elif need == 3:
                combos = [
                    combo
                    for combo in itertools.combinations(mates[:6], 3)
                    if len({m["identity"] for m in combo}) == 3
                ]
            else:
                combos = [tuple(mates[:need])]

            for extra in combos:
                members = base_members + list(extra)
                identities = frozenset(m["identity"] for m in members)
                if len(identities) != len(members):
                    continue
                sig = frozenset(m["key"] for m in members)
                if sig in candidates_by_sig:
                    bucket.append(candidates_by_sig[sig])
                    continue
                score, pkg_name = evaluate_team_composition(members, mode, meta=meta, stage_context=stage_context)
                entry = {
                    "members": members,
                    "identities": identities,
                    "score": score,
                    "archetype": pkg_name,
                    "has_sustain": sustain is not None,
                    "anchor": dps["key"],
                }
                candidates_by_sig[sig] = entry
                bucket.append(entry)

        bucket.sort(key=lambda item: -item["score"])
        anchor_buckets[dps["key"]] = bucket

    # 先按主 C 分桶保留各自最优且生存位、辅助位均多样的候选队，确保所有主 C 体系都能参与 3 队互斥求解
    # 防止单一高魂专拐（如 E2 昔涟 / E1 爻光）占满某个 (主C, 生存位) 全部坑位而挤掉无冲突最优解
    selected_sigs: set[frozenset[str]] = set()
    selected: list[dict[str, Any]] = []
    for bucket in anchor_buckets.values():
        per_sustain_seen: dict[str, int] = {}
        per_sustain_sup_seen: dict[tuple[str, str], int] = {}
        kept = 0
        for cand in bucket:
            if kept >= per_anchor_limit:
                break
            sig = frozenset(m["key"] for m in cand["members"])
            if sig in selected_sigs:
                continue
            sus_key = next((m["key"] for m in cand["members"] if m["role"] == "sustain"), "__none__")
            sup_keys = [m["key"] for m in cand["members"] if m["role"] == "support"]
            if per_sustain_seen.get(sus_key, 0) >= 4 and len(bucket) > per_anchor_limit:
                continue
            if any(per_sustain_sup_seen.get((sus_key, sk), 0) >= 2 for sk in sup_keys) and len(bucket) > per_anchor_limit:
                continue
            per_sustain_seen[sus_key] = per_sustain_seen.get(sus_key, 0) + 1
            for sk in sup_keys:
                per_sustain_sup_seen[(sus_key, sk)] = per_sustain_sup_seen.get((sus_key, sk), 0) + 1
            selected_sigs.add(sig)
            selected.append(cand)
            kept += 1

    # 补足高分全局候选
    all_ranked = sorted(candidates_by_sig.values(), key=lambda item: -item["score"])
    for cand in all_ranked:
        if len(selected) >= max_candidates:
            break
        sig = frozenset(m["key"] for m in cand["members"])
        if sig not in selected_sigs:
            selected_sigs.add(sig)
            selected.append(cand)

    selected.sort(key=lambda item: -item["score"])
    if need_sustain_free:
        with_sustain = [c for c in selected if c.get("has_sustain")]
        without_sustain = [c for c in selected if not c.get("has_sustain")]
        half = max_candidates // 2
        merged = with_sustain[:half] + without_sustain[: max_candidates - min(len(with_sustain), half)]
        merged.sort(key=lambda item: -item["score"])
        return merged[:max_candidates]
    return selected[:max_candidates]


def _combine_node_scores(node_scores: list[float], node_weights: list[float], mode: str) -> float:
    """按星铁真实通关物理目标聚合多节点得分（严格单调递增，天然保护最弱短板队）。

    - 混沌回忆 / 末日幻影：总轮数 / 总行动值 ∝ Σ(w_i / Score_i)，最小化总耗时等价于最大化加权调和平均；
    - 虚构叙事：各节点积分相加，使用 0.55 加权和 + 0.45 调和平均兼顾上限与防翻车。
    """
    k = len(node_scores)
    if k == 0:
        return 0.0
    eps = 1e-6
    w_total = sum(node_weights)
    inv_sum = sum(w / max(s, eps) for s, w in zip(node_scores, node_weights))
    harmonic_scaled = (k * w_total / inv_sum) if inv_sum > 0 else 0.0
    if mode == "purefiction":
        weighted_sum = sum(s * w for s, w in zip(node_scores, node_weights))
        return 0.55 * weighted_sum + 0.45 * harmonic_scaled
    return harmonic_scaled


def _best_node_ordering(
    combo: list[dict[str, Any]],
    mode: str,
    stage_context: StageContext | None,
    *,
    meta: dict[str, Any] | None = None,
) -> tuple[float, list[dict[str, Any]]]:
    """根据各节点弱点抗性乘区、节点难度权重（如污染等级 3）与调和平均短板保护求最优多队总收益及节点分配。"""
    active_meta = meta or load_challenge_meta()
    k = len(combo)
    has_weaknesses = bool(stage_context and stage_context.node_weaknesses)
    has_weights = bool(stage_context and stage_context.node_weights)
    node_weights = [
        float(stage_context.node_weights[idx]) if (has_weights and idx < len(stage_context.node_weights)) else 1.0
        for idx in range(k)
    ]

    if not has_weaknesses and not has_weights:
        team_scores = [t["score"] for t in combo]
        return _combine_node_scores(team_scores, node_weights, mode), list(combo)

    best_total = float("-inf")
    best_order = list(combo)
    for perm in itertools.permutations(combo):
        node_scores = []
        for idx, team_info in enumerate(perm):
            w_mult = (
                _weakness_multiplier_for_node(
                    team_info["members"], stage_context.node_weaknesses[idx], mode, active_meta
                )
                if (has_weaknesses and idx < len(stage_context.node_weaknesses))
                else 1.0
            )
            node_scores.append(team_info["score"] * w_mult)
        total = _combine_node_scores(node_scores, node_weights, mode)
        if total > best_total:
            best_total = total
            best_order = list(perm)
    return best_total, best_order


def _solve_disjoint_teams(
    candidates: list[dict[str, Any]],
    team_count: int,
    mode: str,
    stage_context: StageContext | None = None,
    *,
    meta: dict[str, Any] | None = None,
    top_k: int = 1,
) -> list[tuple[float, list[dict[str, Any]]]]:
    """分支限界搜索（预计算节点弱点乘区矩阵 + 调和平均紧致上界）：返回前 top_k 套无角色冲突且综合实战得分最高的方案。"""
    if len(candidates) < team_count:
        return []

    active_meta = meta or load_challenge_meta()
    n = len(candidates)
    has_weaknesses = bool(stage_context and stage_context.node_weaknesses)
    has_weights = bool(stage_context and stage_context.node_weights)
    node_weights = [
        float(stage_context.node_weights[j]) if (has_weights and j < len(stage_context.node_weights)) else 1.0
        for j in range(team_count)
    ]
    max_node_w = max(node_weights) if node_weights else 1.0

    # 预计算每支候选队在各节点上的实际弱点后得分，避免在 DFS 叶子中重复计算
    eff_matrix: list[list[float]] = []
    best_eff: list[float] = []
    for cand in candidates:
        row = []
        for j in range(team_count):
            w_mult = (
                _weakness_multiplier_for_node(
                    cand["members"], stage_context.node_weaknesses[j], mode, active_meta
                )
                if (has_weaknesses and j < len(stage_context.node_weaknesses))
                else 1.0
            )
            row.append(cand["score"] * w_mult)
        eff_matrix.append(row)
        best_eff.append(max(row))

    order_idx = sorted(range(n), key=lambda i: -best_eff[i])
    sorted_cands = [candidates[i] for i in order_idx]
    sorted_eff = [eff_matrix[i] for i in order_idx]
    sorted_be = [best_eff[i] for i in order_idx]
    perms = list(itertools.permutations(range(team_count)))

    top_results: list[tuple[float, list[dict[str, Any]]]] = []

    def threshold() -> float:
        return top_results[-1][0] if len(top_results) >= top_k else float("-inf")

    def record(total: float, ordered: list[dict[str, Any]]):
        sig = tuple(frozenset(m["key"] for m in t["members"]) for t in ordered)
        for existing_score, existing_order in top_results:
            existing_sig = tuple(frozenset(m["key"] for m in t["members"]) for t in existing_order)
            if existing_sig == sig:
                return
        top_results.append((total, ordered))
        top_results.sort(key=lambda item: -item[0])
        if len(top_results) > top_k:
            top_results.pop()

    def eval_leaf(picked_idxs: list[int]) -> tuple[float, list[dict[str, Any]]]:
        if not has_weaknesses and not has_weights:
            scores = [sorted_cands[i]["score"] for i in picked_idxs]
            return _combine_node_scores(scores, node_weights, mode), [sorted_cands[i] for i in picked_idxs]
        best_tot = float("-inf")
        best_ord = picked_idxs
        for perm in perms:
            n_scores = [sorted_eff[picked_idxs[perm[j]]][j] for j in range(team_count)]
            tot = _combine_node_scores(n_scores, node_weights, mode)
            if tot > best_tot:
                best_tot = tot
                best_ord = [picked_idxs[perm[j]] for j in range(team_count)]
        return best_tot, [sorted_cands[i] for i in best_ord]

    def dfs(start: int, picked: list[int], used: set[str]):
        rem = team_count - len(picked)
        if rem == 0:
            total, ordered = eval_leaf(picked)
            if total > threshold():
                record(total, ordered)
            return
        if start + rem > n:
            return
        # 严格单调上界：用每个已选队的最大可能节点分 + 剩余前 rem 个最高分代入聚合函数（按权重最优配对）
        opt_scores = [sorted_be[i] for i in picked] + [sorted_be[start + k] for k in range(rem)]
        opt_scores.sort(reverse=True)
        opt_weights = sorted(node_weights, reverse=True)
        upper_bound = _combine_node_scores(opt_scores, opt_weights, mode) * (max_node_w if mode == "purefiction" else 1.0)
        if upper_bound <= threshold():
            return

        for idx in range(start, n - rem + 1):
            cand = sorted_cands[idx]
            if not cand["identities"].isdisjoint(used):
                continue
            picked.append(idx)
            dfs(idx + 1, picked, used | cand["identities"])
            picked.pop()

    dfs(0, [], set())
    return top_results


def build_ranked_plans_with_scores(
    characters: list[dict[str, Any]],
    mode: str,
    *,
    team_count: int = 2,
    top_k: int = 3,
    trailblazer_gender: str = "stelle",
    name_map: dict[str, str] | None = None,
    assets_dir: Path | str | None = CHARACTER_ASSETS_DIR,
    min_level: int = 50,
    meta: dict[str, Any] | None = None,
    stage_context: StageContext | None = None,
) -> list[dict[str, Any]]:
    """返回带详细评分与体系解释的前 top_k 套方案（供实测对比校准与调试分析）。"""
    if team_count not in (2, 3):
        raise ValueError(f"team_count 必须为 2 或 3，收到：{team_count}")

    active_meta = meta if meta is not None else load_challenge_meta()
    mapping = name_map if name_map is not None else load_character_name_map()
    asset_root = Path(assets_dir) if assets_dir is not None else None

    pool: list[dict[str, Any]] = []
    skipped_unready = 0
    for char in characters:
        key = resolve_character_key(char, mapping, trailblazer_gender=trailblazer_gender)
        if not key:
            if asset_root is None and char.get("name"):
                key = _normalize_name(char["name"])
            else:
                continue
        if asset_root is not None and not (asset_root / f"{key}.png").is_file():
            continue
        role = classify_role(key, char, active_meta)
        metrics = _compute_character_metrics(key, char, role, active_meta)
        mode_mult = _mode_mult_for_char(key, char, mode, active_meta)
        if not metrics["is_ready"]:
            skipped_unready += 1
        pool.append(
            {
                **metrics,
                "key": key,
                "identity": _identity_group(key, char),
                "role": role,
                "path": (char.get("path") or "").strip(),
                "element": (char.get("element") or "").strip(),
                "level": int(char.get("level") or 0),
                "base_score": metrics["overall"],
                "mode_mult": mode_mult,
                "mode_score": metrics["overall"] * mode_mult,
                "char": char,
            }
        )

    # 严格优先使用「装备齐全 + 满足等级」的整备角色池，杜绝无光锥/少遗器/低血防裸装角色混入
    ready_eligible = [c for c in pool if c["is_ready"] and c["level"] >= min_level]
    if len({c["identity"] for c in ready_eligible}) >= team_count * 4:
        eligible = ready_eligible
    else:
        level_eligible = [c for c in pool if c["level"] >= min_level]
        eligible = level_eligible if len({c["identity"] for c in level_eligible}) >= team_count * 4 else pool

    if len({c["identity"] for c in eligible}) < team_count:
        raise RuntimeError(f"可用角色不足，无法为 {mode} 构建 {team_count} 支队伍")

    candidates = _generate_candidate_teams(
        eligible, mode, active_meta, stage_context=stage_context, team_count=team_count
    )
    ranked_solutions = _solve_disjoint_teams(
        candidates, team_count, mode, stage_context=stage_context, meta=active_meta, top_k=max(1, top_k)
    )
    if ranked_solutions:
        best_total, best = ranked_solutions[0]
        log.info(
            f"[{mode}] 自动配队完成（主力整备池 {len(eligible)} 人，过滤未整备 {skipped_unready} 人，全局综合分 {best_total:.1f}）"
        )
        for idx, team_info in enumerate(best, 1):
            w_mult = (
                _weakness_multiplier_for_node(
                    team_info["members"], stage_context.node_weaknesses[idx - 1], mode, active_meta
                )
                if (stage_context and stage_context.node_weaknesses and idx - 1 < len(stage_context.node_weaknesses))
                else 1.0
            )
            log.info(
                f"[{mode}] 自动配队 节点{idx}（{team_info['archetype']}，基础分 {team_info['score']:.1f}，弱点倍率 {w_mult:.2f}x）："
                f"{[m['key'] for m in team_info['members']]}"
            )
        results = []
        for total_score, solution in ranked_solutions:
            results.append(
                {
                    "total_score": total_score,
                    "teams": [_format_challenge_team(t["members"], active_meta) for t in solution],
                    "details": [
                        {
                            "archetype": t["archetype"],
                            "score": t["score"],
                            "members": [m["key"] for m in t["members"]],
                        }
                        for t in solution
                    ],
                }
            )
        return results

    # 极端小 Box 兜底（仍然保持每队最多 1 生存位与角色互斥）
    used_identities: set[str] = set()
    raw_teams: list[list[dict[str, Any]]] = [[] for _ in range(team_count)]
    ordered = sorted(eligible, key=lambda c: (-int(c["is_ready"]), -c["mode_score"]))
    for _slot in range(4):
        for idx in range(team_count):
            for c in ordered:
                if c["identity"] not in used_identities:
                    raw_teams[idx].append(c)
                    used_identities.add(c["identity"])
                    break
    teams = [_format_challenge_team(members, active_meta) for members in raw_teams]
    if any(not t for t in teams):
        raise RuntimeError(f"未能为 {mode} 凑齐 {team_count} 支有效队伍")
    return [{"total_score": 0.0, "teams": teams, "details": []}]


def build_ranked_plans_for_mode(
    characters: list[dict[str, Any]],
    mode: str,
    *,
    team_count: int = 2,
    top_k: int = 3,
    trailblazer_gender: str = "stelle",
    name_map: dict[str, str] | None = None,
    assets_dir: Path | str | None = CHARACTER_ASSETS_DIR,
    min_level: int = 50,
    meta: dict[str, Any] | None = None,
    stage_context: StageContext | None = None,
) -> list[list[list[list[Any]]]]:
    """返回前 top_k 套全局最优无冲突多队方案（供最后一间未满星时切换备选方案或对比测试）。"""
    plans = build_ranked_plans_with_scores(
        characters,
        mode,
        team_count=team_count,
        top_k=top_k,
        trailblazer_gender=trailblazer_gender,
        name_map=name_map,
        assets_dir=assets_dir,
        min_level=min_level,
        meta=meta,
        stage_context=stage_context,
    )
    return [plan["teams"] for plan in plans]


def build_teams_for_mode(
    characters: list[dict[str, Any]],
    mode: str,
    *,
    team_count: int = 2,
    trailblazer_gender: str = "stelle",
    name_map: dict[str, str] | None = None,
    assets_dir: Path | str | None = CHARACTER_ASSETS_DIR,
    min_level: int = 50,
    meta: dict[str, Any] | None = None,
    stage_context: StageContext | None = None,
) -> list[list[list[Any]]]:
    """根据导出的角色列表、可更新元数据与关卡环境（Buff/弱点）全局最优构建 2 队或 3 队。"""
    return build_ranked_plans_for_mode(
        characters,
        mode,
        team_count=team_count,
        top_k=1,
        trailblazer_gender=trailblazer_gender,
        name_map=name_map,
        assets_dir=assets_dir,
        min_level=min_level,
        meta=meta,
        stage_context=stage_context,
    )[0]


def detect_weaknesses_in_roi(
    roi_bgr,
    *,
    templates_dir: Path | str = ELEMENT_ASSETS_DIR,
    threshold: float = 0.62,
) -> set[str]:
    """使用项目内置的 7 属性图标模板在节点“建议属性”条带内匹配敌人弱点，并做水平空间 NMS 去重。"""
    if roi_bgr is None or getattr(roi_bgr, "size", 0) == 0:
        return set()
    import cv2

    tdir = Path(templates_dir)
    roi_h, roi_w = roi_bgr.shape[:2]
    if roi_h < 16 or roi_w < 16:
        return set()

    hits: list[tuple[float, str, int, int]] = []
    for elem_name, filename in ELEMENT_TEMPLATE_FILES.items():
        tpl_path = tdir / filename
        if not tpl_path.is_file():
            continue
        tpl = cv2.imread(str(tpl_path))
        if tpl is None:
            continue
        best_score = -1.0
        best_cx = 0
        best_tw = 20
        for scale in (0.28, 0.32, 0.36, 0.42, 0.50, 0.54, 0.58, 0.62, 0.66, 0.70):
            tw = max(8, int(tpl.shape[1] * scale))
            th = max(8, int(tpl.shape[0] * scale))
            if tw >= roi_w or th >= roi_h:
                continue
            resized = cv2.resize(tpl, (tw, th))
            res = cv2.matchTemplate(roi_bgr, resized, cv2.TM_CCOEFF_NORMED)
            _, val, _, loc = cv2.minMaxLoc(res)
            if val > best_score:
                best_score = float(val)
                best_cx = loc[0] + tw // 2
                best_tw = tw
        if best_score >= threshold:
            hits.append((best_score, elem_name, best_cx, best_tw))

    hits.sort(reverse=True)
    chosen: list[tuple[float, str, int, int]] = []
    for sc, elem_name, cx, tw in hits:
        if all(abs(cx - existing_cx) > max(12, int(min(tw, existing_tw) * 0.65)) for _, _, existing_cx, existing_tw in chosen):
            chosen.append((sc, elem_name, cx, tw))
    return {elem_name for _, elem_name, _, _ in chosen}


def extract_stage_context_from_image(
    img_bgr,
    *,
    team_count: int = 2,
    ocr_results: list | None = None,
    templates_dir: Path | str = ELEMENT_ASSETS_DIR,
) -> StageContext:
    """从编队界面截图（1920x1080 归一化）提取环境 Buff、各节点建议弱点与污染等级权重。"""
    import cv2

    if img_bgr is None or getattr(img_bgr, "size", 0) == 0:
        return StageContext()
    h, w = img_bgr.shape[:2]
    if (w, h) != (1920, 1080):
        img1080 = cv2.resize(img_bgr, (1920, 1080), interpolation=cv2.INTER_CUBIC)
    else:
        img1080 = img_bgr

    buff_parts: list[str] = []
    label_boxes: list[tuple[float, float, float, float]] = []
    corruption_ys: list[float] = []
    scale_x = 1920.0 / max(w, 1)
    scale_y = 1080.0 / max(h, 1)

    for box, (text, _) in (ocr_results or []):
        if not text:
            continue
        xs = [p[0] * scale_x for p in box]
        ys = [p[1] * scale_y for p in box]
        x1, x2, y1, y2 = min(xs), max(xs), min(ys), max(ys)
        cx, cy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
        if x1 < 620 and 120 <= cy <= 520:
            buff_parts.append(text)
        if "建议属性" in text and x1 > 600:
            label_boxes.append((x1, y1, x2, y2))
        if "污染等级" in text:
            corruption_ys.append(cy)

    label_boxes.sort(key=lambda b: b[1])
    node_crops: list[tuple[int, int, int, int]] = []
    if len(label_boxes) == team_count:
        for x1, y1, x2, y2 in label_boxes:
            rx1 = max(0, int(x2 - 8))
            ry1 = max(0, int(y1 - 24))
            rx2 = min(1920, int(x2 + 220))
            ry2 = min(1080, int(y2 + 24))
            node_crops.append((rx1, ry1, rx2, ry2))
    elif team_count == 3:
        # 3 节点星启编队默认行位置（实测 1920x1080）
        for cy in (0.21, 0.41, 0.61):
            node_crops.append((int(0.87 * 1920), int(cy * 1080), int(0.98 * 1920), int((cy + 0.065) * 1080)))
    else:
        # 2 节点常规编队常见行位置
        for cy in (0.48, 0.72):
            node_crops.append((int(0.80 * 1920), int(cy * 1080), int(0.98 * 1920), int((cy + 0.09) * 1080)))

    node_weaknesses: list[set[str]] = []
    node_mids = [(ry1 + ry2) / 2.0 for _, ry1, _, ry2 in node_crops]
    corrupted_nodes: set[int] = set()
    for cy in corruption_ys:
        # 末日幻影星启的「污染等级」在节点立绘顶部（位于「建议属性」上方约 168px），混沌/虚构位于同栏附近；
        # 按最近节点归属且限定合理纵向跨度（[-90, +210]），同时兼容三模式
        best_idx = None
        best_dist = float("inf")
        for idx, mid in enumerate(node_mids):
            delta = mid - cy
            if -90.0 <= delta <= 210.0 and abs(delta) < best_dist:
                best_dist = abs(delta)
                best_idx = idx
        if best_idx is not None:
            corrupted_nodes.add(best_idx)

    node_weights: list[float] = []
    for idx, (rx1, ry1, rx2, ry2) in enumerate(node_crops):
        roi = img1080[ry1:ry2, rx1:rx2]
        node_weaknesses.append(detect_weaknesses_in_roi(roi, templates_dir=templates_dir))
        node_weights.append(1.18 if idx in corrupted_nodes else 1.0)

    return StageContext(
        buff_text=" ".join(buff_parts),
        node_weaknesses=node_weaknesses,
        node_weights=node_weights,
    )


def read_stage_context(*, team_count: int = 2) -> StageContext:
    """在深渊编队界面实时读取当期环境 Buff 文案、各节点弱点图标与污染等级，失败时安全返回空上下文。"""
    try:
        import cv2
        import numpy as np
        from module.automation import auto

        auto.take_screenshot()
        shot = getattr(auto, "screenshot", None)
        if shot is None:
            return StageContext()
        auto.perform_ocr()
        img_rgb = np.array(shot)
        img_bgr = cv2.cvtColor(img_rgb, cv2.COLOR_RGB2BGR) if img_rgb.ndim == 3 else img_rgb
        ctx = extract_stage_context_from_image(
            img_bgr, team_count=team_count, ocr_results=auto.ocr_result or []
        )
        if ctx.buff_text or any(ctx.node_weaknesses):
            log.info(
                f"已读取关卡环境：弱点={ctx.node_weaknesses}，节点权重={ctx.node_weights}，"
                f"Buff={(ctx.buff_text[:60] + '…') if len(ctx.buff_text) > 60 else ctx.buff_text}"
            )
        return ctx
    except FATAL_GAME_ERRORS:
        raise
    except Exception as error:
        log.debug(f"读取关卡环境上下文失败（将使用常规最优配队）：{error}")
        return StageContext()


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
    data = _load_json_file(target)
    if isinstance(data, dict) and uid is not None and data.get("account_uid") != uid:
        data["account_uid"] = uid
        tmp = target.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, target)
    return data


def _resolve_export_target(cfg, export_path: str | Path | None = None) -> tuple[Path | None, str | None]:
    uid = _current_account_uid(cfg)
    if export_path is not None:
        return Path(export_path), uid
    base = Path(paths.characters_path())
    if uid is not None:
        return base.parent / f"characters.{uid}.json", uid
    if _is_multi_account_enabled():
        log.warning("自动配队：多账号模式下未能确认当前绑定账号 UID，不复用共享角色缓存")
        return None, None
    return base, None


def load_exported_characters(
    cfg,
    *,
    export_path: str | Path | None = None,
    exporter=None,
    allow_export: bool = True,
) -> list[dict[str, Any]]:
    """读取 characters.json；按账号隔离缓存，校验导出完整性并透传致命异常。

    - `challenge_auto_team_refresh_days` 默认 `0`：实际开打前自动刷新（60 分钟内复用）；
    - `allow_export=False` 时仅读取本地已存在的完整缓存（用于开打前的轻量占位校验，避免已满星跳过时白白导出）。
    """
    target, uid = _resolve_export_target(cfg, export_path)
    if target is None:
        return []

    auto_export = bool(cfg.get_value("challenge_auto_team_auto_export_enable", True))
    raw_refresh = cfg.get_value("challenge_auto_team_refresh_days", 0)
    refresh_days = int(0 if raw_refresh is None else raw_refresh)

    previous_valid: dict[str, Any] | None = None
    previous_raw: str | None = None
    data = None
    if target.is_file():
        try:
            raw_text = target.read_text(encoding="utf-8")
            loaded = json.loads(raw_text)
            if _is_valid_export_payload(loaded, uid):
                data = loaded
                previous_valid = loaded
                previous_raw = raw_text
            elif isinstance(loaded, dict) and loaded.get("complete") is False:
                log.warning("自动配队：本地角色面板为未完成导出（complete=false），不作为完整角色池使用")
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            log.warning(f"读取角色面板缓存失败：{error}")
            data = None

    needs_export = data is None or _is_box_stale(data.get("exported_at"), refresh_days)
    if needs_export and auto_export and allow_export:
        log.info("自动配队：角色面板数据缺失、未完成或需开打前刷新，开始自动导出最新角色 Box")
        staged = target.with_name(target.stem + ".staging.json")
        try:
            if exporter is not None:
                exporter()
                fresh = _tag_export_account(target, uid)
                if _is_valid_export_payload(fresh, uid):
                    data = fresh
                else:
                    log.warning("自动配队：本次角色面板导出不完整或归属校验失败，回退至同账号上次完整缓存或手动配队")
                    if previous_raw is not None:
                        tmp = target.with_suffix(".json.tmp")
                        tmp.write_text(previous_raw, encoding="utf-8")
                        os.replace(tmp, target)
                    data = previous_valid
            else:
                from tasks.character_export import CharacterExport
                partial = target.with_name(target.stem + ".partial.json")
                CharacterExport(output=str(staged), partial=str(partial)).run()
                fresh = _tag_export_account(staged, uid)
                if _is_valid_export_payload(fresh, uid):
                    os.replace(staged, target)
                    data = fresh
                else:
                    log.warning("自动配队：本次角色面板导出不完整或归属校验失败，保留同账号上次完整缓存或回退手动配队")
                    try:
                        staged.unlink(missing_ok=True)
                    except OSError:
                        pass
                    data = previous_valid
        except FATAL_GAME_ERRORS:
            raise
        except Exception as error:
            log.warning(f"自动导出角色面板失败，将尝试使用同账号上次完整缓存或手动配队：{error}")
            try:
                staged.unlink(missing_ok=True)
            except OSError:
                pass
            if exporter is not None and previous_raw is not None:
                try:
                    tmp = target.with_suffix(".json.tmp")
                    tmp.write_text(previous_raw, encoding="utf-8")
                    os.replace(tmp, target)
                except OSError:
                    pass
            data = previous_valid

    if not _is_valid_export_payload(data, uid):
        return []
    return list(data["characters"])


def needs_box_refresh(cfg, *, export_path: str | Path | None = None) -> bool:
    """判断当前是否需要在进入深渊前执行一次角色 Box 刷新（不含 I/O 导出动作）。"""
    if not cfg.get_value("challenge_auto_team_enable", False):
        return False
    if not cfg.get_value("challenge_auto_team_auto_export_enable", True):
        return False
    target, uid = _resolve_export_target(cfg, export_path)
    if target is None:
        return False
    raw_refresh = cfg.get_value("challenge_auto_team_refresh_days", 0)
    refresh_days = int(0 if raw_refresh is None else raw_refresh)
    if not target.is_file():
        return True
    try:
        loaded = _load_json_file(target)
        if not _is_valid_export_payload(loaded, uid):
            return True
        return _is_box_stale(loaded.get("exported_at"), refresh_days)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return True


def resolve_teams_for_mode(
    mode: str,
    cfg,
    *,
    fallback_team1,
    fallback_team2,
    fallback_team3,
    stellar_enable: bool = False,
    export_path: str | Path | None = None,
    exporter=None,
    stage_context: StageContext | None = None,
    allow_export: bool = True,
    characters: list[dict[str, Any]] | None = None,
):
    """为深渊模式返回 (team1, team2, team3)；未开启自动配队或可恢复失败时安全回退手动配队，致命异常向上透传。"""
    if not cfg.get_value("challenge_auto_team_enable", False):
        return fallback_team1, fallback_team2, fallback_team3

    try:
        if characters is None:
            characters = load_exported_characters(
                cfg, export_path=export_path, exporter=exporter, allow_export=allow_export
            )
        if not characters:
            log.warning(f"{mode} 自动配队未找到有效角色 Box 数据，回退为手动配置的队伍")
            return fallback_team1, fallback_team2, fallback_team3

        meta = load_challenge_meta(cfg)
        team_count = 3 if stellar_enable else 2
        gender = cfg.get_value("challenge_auto_team_trailblazer_gender", "stelle")
        teams = build_teams_for_mode(
            characters,
            mode,
            team_count=team_count,
            trailblazer_gender=gender,
            meta=meta,
            stage_context=stage_context,
        )
        team1 = teams[0]
        team2 = teams[1]
        team3 = teams[2] if len(teams) >= 3 else fallback_team3
        log.info(
            f"{mode} 已根据 Box 自动配队：一队={[c[0] for c in team1]}，二队={[c[0] for c in team2]}"
            + (f"，三队={[c[0] for c in team3]}" if stellar_enable else "")
        )
        return team1, team2, team3
    except FATAL_GAME_ERRORS:
        raise
    except Exception as error:
        log.warning(f"{mode} 自动配队失败，安全回退手动配队：{error}")
        return fallback_team1, fallback_team2, fallback_team3
