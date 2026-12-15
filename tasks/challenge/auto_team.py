"""基于导出角色面板（characters.json）与可更新元数据的三深渊全局最优自动配队模块。

设计亮点：
1. 数据驱动 + 自动更新：体系、核心搭档、Buff 规则等收敛至 `assets/config/challenge_meta.json`，
   支持配置远程 JSON 地址按周期自动热更新（本地缓存 + 严格校验 + 离线安全回退）；
2. 零硬编码新角色兼容：对尚未录入元数据的未来新角色，直接根据导出的真实面板属性
   （双暴有效值、速度阈值、生命/防御/击破/欢愉/命中、4+2 套装、5 星光锥与行迹）及命途自动推断定位与同命途协同；
3. 关卡环境与弱点动态适配：支持传入（或实机 OCR 读取）当期环境 Buff 描述与各节点敌人弱点，
   通过分支限界全局搜索求解「总战力 + 体系协同 + Buff 契合 + 节点弱点匹配」最高的无冲突多队及最优上下半分配。
"""

from __future__ import annotations

import itertools
import json
import os
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from module.logger import log
from tasks.base.task_steps import FATAL_GAME_ERRORS
from utils import paths


CHARACTER_NAMES_PATH = Path("assets/config/character_names.json")
CHARACTER_ASSETS_DIR = Path("assets/images/share/character")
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


@dataclass
class StageContext:
    """当前深渊关卡的实时环境信息（当期 Buff 文案 + 各节点敌人弱点集合）。"""
    buff_text: str = ""
    node_weaknesses: list[set[str]] = field(default_factory=list)


def _load_json_file(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _is_number(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool)


def _is_str_list(val: Any) -> bool:
    return isinstance(val, list) and all(isinstance(item, str) for item in val)


def _validate_meta(data: Any) -> bool:
    if not isinstance(data, dict):
        return False
    version = data.get("schema_version")
    if not isinstance(version, int) or isinstance(version, bool) or version != 1:
        return False
    packages = data.get("archetype_packages")
    if not isinstance(packages, list):
        return False
    for pkg in packages:
        if not isinstance(pkg, dict):
            return False
        if not isinstance(pkg.get("name"), str) or not pkg["name"]:
            return False
        for key in ("paths", "anchors", "partners"):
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
        "hp_scaling_keys", "def_scaling_keys", "break_scaling_keys", "dot_scaling_keys",
        "dual_dps_allowed_archetypes",
    ):
        if list_key in data and not _is_str_list(data[list_key]):
            return False
    if "bis_core_pairs" in data:
        pairs = data["bis_core_pairs"]
        if not isinstance(pairs, list):
            return False
        for entry in pairs:
            if not (
                isinstance(entry, list)
                and len(entry) == 3
                and isinstance(entry[0], str)
                and isinstance(entry[1], str)
                and _is_number(entry[2])
            ):
                return False
    if "buff_rules" in data:
        rules = data["buff_rules"]
        if not isinstance(rules, list):
            return False
        for rule in rules:
            if not isinstance(rule, dict):
                return False
            if "keywords" in rule and not _is_str_list(rule["keywords"]):
                return False
            if "bonus" in rule and not _is_number(rule["bonus"]):
                return False
    return True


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
        refresh_days = int(cfg.get_value("challenge_auto_team_meta_refresh_days", 7) or 0)

    # 未配置远程地址时直接读内置数据，不复用旧来源缓存
    if not meta_url:
        return _load_json_file(bundled)

    cached_data = None
    if cache.is_file():
        try:
            loaded = _load_json_file(cache)
            if _validate_meta(loaded) and loaded.get("_source_url") == meta_url:
                cached_data = loaded
        except (OSError, json.JSONDecodeError) as error:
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

    # 对尚未收录到 character_names.json 的未来新角色，保留规范化名称作为兜底 Key（仅在资产校验关闭或单元测试时可用）
    return None


def _identity_group(char_key: str, char: dict[str, Any]) -> str:
    if char.get("is_trailblazer") or char_key.startswith(("Stelle", "Caelum")):
        return "__trailblazer__"
    if char_key in ("March7th", "March7thImaginary"):
        return "__march7th__"
    return char_key


def classify_role(char_key: str, char: dict[str, Any], meta: dict[str, Any] | None = None) -> str:
    """将角色分类为 sustain / dps / support（兼容未知未来新角色）。"""
    m = meta or load_challenge_meta()
    path = (char.get("path") or "").strip()
    if char_key in set(m.get("extra_sustains", ())) or path in SUSTAIN_PATHS:
        return "sustain"
    if char_key in set(m.get("extra_dps", ())):
        return "dps"
    if char_key in set(m.get("extra_supports", ())) or path in SUPPORT_PATHS:
        return "support"
    if path in DPS_PATHS:
        return "dps"
    return "support"


def _stat_total(stats: dict[str, Any], key: str) -> float:
    base = stats.get("base") if isinstance(stats, dict) else None
    entry = base.get(key) if isinstance(base, dict) else None
    if isinstance(entry, dict):
        return float(entry.get("total") or 0.0)
    return float(entry or 0.0)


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


def _speed_breakpoint_bonus(spd: float) -> float:
    if spd >= 170:
        return 14.0
    if spd >= 160:
        return 11.0
    if spd >= 143:
        return 8.0
    if spd >= 134:
        return 5.5
    if spd >= 120:
        return 2.5
    return 0.0


def infer_scaling_profile(char_key: str, char: dict[str, Any], meta: dict[str, Any]) -> str:
    """推断角色属性缩放模型：先查元数据，未知新角色直接从真实导出面板动态推断。"""
    if char_key in set(meta.get("break_scaling_keys", ())):
        return "break"
    if char_key in set(meta.get("dot_scaling_keys", ())):
        return "dot"
    if char_key in set(meta.get("def_scaling_keys", ())):
        return "def"
    if char_key in set(meta.get("hp_scaling_keys", ())):
        return "hp"

    stats = char.get("stats") or {}
    if isinstance(stats, dict) and stats:
        if _stat_adv(stats, "break_effect") >= 120.0:
            return "break"
        if _stat_adv(stats, "elation") > 0 or char.get("path") == "欢愉":
            return "elation"
        if _stat_total(stats, "def") >= 2600.0:
            return "def"
        if _stat_total(stats, "hp") >= 5500.0 and _stat_total(stats, "atk") < 2200.0:
            return "hp"
        if _stat_adv(stats, "effect_hit_rate") >= 60.0 and char.get("path") == "虚无":
            return "dot"
    return "crit_atk"


def _panel_combat_score(char_key: str, char: dict[str, Any], role: str, meta: dict[str, Any]) -> float:
    """仿 Fribbels 面板评分：基于真实导出属性评估双暴/速度/击破/生命防御/套装质量。"""
    stats = char.get("stats")
    if not isinstance(stats, dict) or not stats:
        return 0.0

    hp = _stat_total(stats, "hp")
    atk = _stat_total(stats, "atk")
    defense = _stat_total(stats, "def")
    spd = _stat_total(stats, "spd")
    cr = _stat_adv(stats, "crit_rate")
    cd = _stat_adv(stats, "crit_dmg")
    be = _stat_adv(stats, "break_effect")
    ehr = _stat_adv(stats, "effect_hit_rate")
    ohb = _stat_adv(stats, "outgoing_healing")
    err = _stat_adv(stats, "energy_regen")
    elation = _stat_adv(stats, "elation")
    elem_dmg = _stat_max_dmg(stats)

    profile = infer_scaling_profile(char_key, char, meta)
    score = 0.0
    eff_cv = min(cr, 100.0) * 2.0 + cd

    if role == "sustain":
        score += min(defense / 250.0, 20.0) if profile == "def" else min(hp / 400.0, 22.0)
        score += _speed_breakpoint_bonus(spd)
        score += min(ohb * 0.25, 10.0) + min(max(err - 100.0, 0.0) * 0.35, 8.0)
    elif profile == "break":
        score += min(be / 10.0, 28.0) + _speed_breakpoint_bonus(spd) + min(atk / 450.0, 8.0)
    elif profile == "dot":
        score += min(atk / 220.0, 20.0) + min(ehr / 8.0, 15.0) + _speed_breakpoint_bonus(spd)
    elif role == "support":
        score += _speed_breakpoint_bonus(spd) * 1.25 + min(max(err - 100.0, 0.0) * 0.4, 9.0)
        if profile == "hp":
            score += min(hp / 500.0, 14.0)
        if eff_cv >= 180.0:
            score += min((eff_cv - 120.0) / 14.0, 14.0)
        if elation > 0:
            score += min(elation / 8.0, 12.0)
    else:
        score += min(eff_cv / 10.0, 36.0)
        score += min(hp / 450.0, 20.0) if profile == "hp" else min(atk / 260.0, 16.0)
        score += min(elem_dmg / 12.0, 8.0)
        if elation > 0 or profile == "elation":
            score += min(elation / 8.0, 14.0)
        if spd >= 120:
            score += _speed_breakpoint_bonus(spd) * 0.7

    relics = char.get("relics") or {}
    sets = relics.get("sets") if isinstance(relics, dict) else []
    if isinstance(sets, list):
        has_4pc = any(isinstance(s, dict) and int(s.get("pieces") or 0) >= 4 for s in sets)
        has_2pc_list = sum(1 for s in sets if isinstance(s, dict) and int(s.get("pieces") or 0) >= 2)
        if has_4pc:
            score += 8.0
        if has_2pc_list >= 2:
            score += 6.0

    return score


def investment_score(
    char: dict[str, Any],
    *,
    char_key: str = "",
    role: str = "dps",
    meta: dict[str, Any] | None = None,
) -> float:
    """综合评估角色基础练度 + 光锥星级 + 行迹完整度 + Fribbels 风格面板战力。"""
    m = meta or load_challenge_meta()
    level = float(char.get("level") or 0)
    max_level = float(char.get("max_level") or level)
    score = level * 0.55 + max_level * 0.15

    light_cone = char.get("light_cone")
    if isinstance(light_cone, dict):
        lc_level = float(light_cone.get("level") or 0)
        lc_super = float(light_cone.get("superimposition") or 1)
        score += lc_level * 0.22 + min(lc_super, 5.0) * 1.0
        if light_cone.get("path") == char.get("path"):
            score += 4.0
        lc_stats = light_cone.get("stats") or {}
        if isinstance(lc_stats, dict):
            lc_sum = sum(float(lc_stats.get(k) or 0) for k in ("hp", "atk", "def"))
            if lc_sum >= 1950:
                score += 8.0

    skills = char.get("skills") or []
    skill_levels = [
        float(s.get("level") or 0)
        for s in skills
        if isinstance(s, dict) and s.get("level") is not None
    ]
    if skill_levels:
        avg_skill = sum(skill_levels) / len(skill_levels)
        score += min(avg_skill, 10.0) * 2.0

    relics = char.get("relics") or {}
    pieces = relics.get("pieces") if isinstance(relics, dict) else []
    if pieces:
        piece_count = min(len(pieces), 6)
        avg_relic_lv = sum(float(p.get("level") or 0) for p in pieces if isinstance(p, dict)) / len(pieces)
        score += piece_count * 1.8 + (avg_relic_lv / 15.0) * 10.0

    eidolon = float(char.get("eidolon") or 0)
    if char_key in set(m.get("four_star_keys", ())):
        score += min(eidolon, 6.0) * 0.5 - 12.0
    else:
        score += min(eidolon, 6.0) * 2.5 + 8.0

    score += _panel_combat_score(char_key, char, role, m)
    return score


def _mode_bonus(char_key: str, char: dict[str, Any], mode: str, meta: dict[str, Any]) -> float:
    path = (char.get("path") or "").strip()
    path_bonus = float((meta.get("mode_path_bonus") or {}).get(mode, {}).get(path, 0.0))
    char_bonus = float((meta.get("mode_character_bonus") or {}).get(mode, {}).get(char_key, 0.0))
    return path_bonus + char_bonus


def _buff_bonus_for_team(
    members: list[dict[str, Any]],
    archetype_name: str,
    stage_context: StageContext | None,
    meta: dict[str, Any],
) -> float:
    if not stage_context or not stage_context.buff_text:
        return 0.0
    buff_text = stage_context.buff_text
    member_paths = {m["path"] for m in members}
    bonus = 0.0
    for rule in meta.get("buff_keyword_rules") or []:
        if any(kw in buff_text for kw in rule.get("keywords", ())):
            if archetype_name == rule.get("archetype"):
                bonus += float(rule.get("bonus", 0.0))
            elif member_paths & set(rule.get("paths", ())):
                bonus += float(rule.get("bonus", 0.0)) * 0.55
    return bonus


def _weakness_bonus_for_node(
    members: list[dict[str, Any]],
    node_weaknesses: set[str] | None,
    mode: str,
) -> float:
    """计算某支队伍对特定节点敌人弱点的契合加分（末日幻影削韧权重最高）。"""
    if not node_weaknesses:
        return 0.0
    mult = 1.35 if mode == "apocalyptic" else (1.0 if mode == "memoryofchaos" else 0.7)
    bonus = 0.0
    for m in members:
        elem = m.get("element") or ""
        if elem and elem in node_weaknesses:
            bonus += (42.0 if m["role"] == "dps" else 12.0) * mult
    return bonus


def evaluate_team_composition(
    members: list[dict[str, Any]],
    mode: str,
    *,
    meta: dict[str, Any] | None = None,
    stage_context: StageContext | None = None,
) -> tuple[float, str]:
    """对一支 4 人候选队进行综合评分，返回 (总分, 匹配的体系名称)。"""
    m = meta or load_challenge_meta()
    keys = {member["key"] for member in members}
    paths_in_team = [member["path"] for member in members]
    base_total = sum(member["mode_score"] for member in members)

    sustain_count = sum(1 for member in members if member["role"] == "sustain")
    dps_count = sum(1 for member in members if member["role"] == "dps")
    structure_bonus = 0.0
    if sustain_count == 1:
        structure_bonus += 22.0
    elif sustain_count == 0:
        structure_bonus -= 45.0
    else:
        structure_bonus -= 18.0 * (sustain_count - 1)

    if dps_count == 0:
        structure_bonus -= 30.0
    elif dps_count >= 3:
        structure_bonus -= 14.0

    best_pkg_bonus = 0.0
    best_pkg_name = "泛用配队"
    best_mode_mult = 1.0
    for pkg in m.get("archetype_packages") or []:
        anchors = set(pkg.get("anchors", ()))
        partners = set(pkg.get("partners", ()))
        pkg_paths = set(pkg.get("paths", ()))

        anchor_hits = len(keys & anchors)
        partner_hits = len((keys - anchors) & partners) + max(0, anchor_hits - 1)
        # 零硬编码新角色协同：同命途（如记忆/欢愉/智识）新角色自动计入对应体系协同
        if pkg_paths:
            path_members = [member for member in members if member["path"] in pkg_paths]
            if len(path_members) >= 2 and anchor_hits == 0:
                anchor_hits = 1
                partner_hits = max(partner_hits, len(path_members) - 1)
            elif anchor_hits > 0:
                unknown_same_path = sum(
                    1 for member in path_members
                    if member["key"] not in anchors and member["key"] not in partners
                )
                partner_hits += unknown_same_path

        if anchor_hits == 0 or partner_hits == 0:
            continue
        pkg_score = partner_hits * float(pkg.get("pair_bonus", 20.0))
        if partner_hits >= 2:
            pkg_score += float(pkg.get("full_bonus", 30.0)) * (1.2 if partner_hits >= 3 else 0.75)
        if pkg_score > best_pkg_bonus:
            best_pkg_bonus = pkg_score
            best_pkg_name = str(pkg.get("name", "泛用配队"))
            best_mode_mult = float((pkg.get("mode_mult") or {}).get(mode, 1.0))

    bis_bonus = 0.0
    for pair in m.get("bis_core_pairs") or []:
        if len(pair) == 3 and pair[0] in keys and pair[1] in keys:
            bis_bonus += float(pair[2])

    dual_allowed = set(m.get("dual_dps_allowed_archetypes", ()))
    if dps_count >= 2 and best_pkg_name not in dual_allowed:
        structure_bonus -= 22.0 * (dps_count - 1)

    buff_bonus = _buff_bonus_for_team(members, best_pkg_name, stage_context, m)
    total = (base_total + structure_bonus + best_pkg_bonus + bis_bonus + buff_bonus) * best_mode_mult
    return total, best_pkg_name


def _format_challenge_team(entries: list[dict[str, Any]]) -> list[list[Any]]:
    if not entries:
        return []
    initiator_idx = 0
    for idx, item in enumerate(entries):
        if item["role"] == "dps":
            initiator_idx = idx
            break
    return [[item["key"], -1 if idx == initiator_idx else 1] for idx, item in enumerate(entries)]


def _generate_candidate_teams(
    eligible: list[dict[str, Any]],
    mode: str,
    meta: dict[str, Any],
    stage_context: StageContext | None = None,
    *,
    team_count: int = 2,
    max_candidates: int = 80,
) -> list[dict[str, Any]]:
    dps_list = sorted([c for c in eligible if c["role"] == "dps"], key=lambda c: -c["mode_score"])[:14]
    sustain_list = sorted([c for c in eligible if c["role"] == "sustain"], key=lambda c: -c["mode_score"])[:6]
    support_list = sorted([c for c in eligible if c["role"] != "sustain"], key=lambda c: -c["mode_score"])[:22]

    if not dps_list:
        dps_list = sorted(eligible, key=lambda c: -c["mode_score"])[:8]

    candidates_by_sig: dict[frozenset[str], dict[str, Any]] = {}
    need_sustain_free = len(sustain_list) < team_count

    def _pair_affinity(anchor: dict[str, Any], cand: dict[str, Any]) -> float:
        best = 0.0
        for pkg in meta.get("archetype_packages") or []:
            anchors = set(pkg.get("anchors", ()))
            partners = set(pkg.get("partners", ()))
            pkg_paths = set(pkg.get("paths", ()))
            if (anchor["key"] in anchors and cand["key"] in partners) or (
                pkg_paths and anchor["path"] in pkg_paths and cand["path"] in pkg_paths
            ):
                mult = float((pkg.get("mode_mult") or {}).get(mode, 1.0))
                best = max(best, float(pkg.get("pair_bonus", 20.0)) * mult)
        return best

    for dps in dps_list:
        ranked_sustains = sorted(
            [s for s in sustain_list if s["identity"] != dps["identity"]],
            key=lambda s: -(s["mode_score"] + _pair_affinity(dps, s)),
        )[:3]
        sustain_options: list[dict[str, Any] | None] = list(ranked_sustains)
        # 当生存位数量不足以支撑多队时，保留无生存位候选以支持全局无冲突求解
        if not sustain_options or need_sustain_free:
            sustain_options.append(None)

        ranked_mates = sorted(
            [m for m in support_list if m["identity"] != dps["identity"]],
            key=lambda m: -(m["mode_score"] + _pair_affinity(dps, m) + (10.0 if m["role"] == "support" else 0.0)),
        )[:7]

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
                    for j in range(i + 1, min(len(mates), i + 6))
                    if mates[i]["identity"] != mates[j]["identity"]
                ]
            elif need == 3:
                # C(6, 3) = 20，保留全部组合避免截取前 10 组时所有候选都包含 mates[0] 导致无互斥解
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
                    continue
                score, pkg_name = evaluate_team_composition(members, mode, meta=meta, stage_context=stage_context)
                candidates_by_sig[sig] = {
                    "members": members,
                    "identities": identities,
                    "score": score,
                    "archetype": pkg_name,
                    "has_sustain": sustain is not None,
                }

    ranked = sorted(candidates_by_sig.values(), key=lambda item: -item["score"])
    if need_sustain_free:
        with_sustain = [c for c in ranked if c.get("has_sustain")]
        without_sustain = [c for c in ranked if not c.get("has_sustain")]
        half = max_candidates // 2
        merged = with_sustain[:half] + without_sustain[: max_candidates - min(len(with_sustain), half)]
        merged.sort(key=lambda item: -item["score"])
        return merged[:max_candidates]
    return ranked[:max_candidates]


def _best_node_ordering(
    combo: list[dict[str, Any]],
    mode: str,
    stage_context: StageContext | None,
) -> tuple[float, list[dict[str, Any]]]:
    """根据各节点弱点与木桶均衡度（最弱队下限保护），求最优多队总收益及节点分配顺序。

    对最后一间的 2 队（常规）或 3 队（星启），不能让 1 队战力严重溢出而另 1 队翻车，
    因此目标函数为：总分 + 0.35 * 最弱队得分 - 0.15 * (最强队 - 最弱队) + 节点弱点契合分。
    """
    team_scores = [t["score"] for t in combo]
    base_sum = sum(team_scores)
    min_score = min(team_scores)
    spread = max(team_scores) - min_score
    balance_term = 0.35 * min_score - 0.15 * spread

    if not stage_context or not stage_context.node_weaknesses:
        return base_sum + balance_term, list(combo)

    best_total = float("-inf")
    best_order = list(combo)
    for perm in itertools.permutations(combo):
        node_scores = []
        for idx, team_info in enumerate(perm):
            w_bonus = (
                _weakness_bonus_for_node(team_info["members"], stage_context.node_weaknesses[idx], mode)
                if idx < len(stage_context.node_weaknesses)
                else 0.0
            )
            node_scores.append(team_info["score"] + w_bonus)
        n_min = min(node_scores)
        n_spread = max(node_scores) - n_min
        total = sum(node_scores) + 0.35 * n_min - 0.15 * n_spread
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
    top_k: int = 1,
) -> list[list[dict[str, Any]]]:
    """分支限界搜索：返回前 top_k 套无角色冲突且（总分 + 木桶均衡下限 + 节点弱点）最高的方案。"""
    if len(candidates) < team_count:
        return []

    top_results: list[tuple[float, list[dict[str, Any]]]] = []
    n = len(candidates)
    # 乐观上界：sum(top rem) + 0.35 * candidates[start]（最弱队上限）+ 弱点预留
    max_weakness_slack = 140.0 * team_count if (stage_context and stage_context.node_weaknesses) else 0.0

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

    def dfs(start: int, picked: list[dict[str, Any]], used: set[str], current_score: float):
        rem = team_count - len(picked)
        if rem == 0:
            total, ordered = _best_node_ordering(picked, mode, stage_context)
            if total > threshold():
                record(total, ordered)
            return
        if start + rem > n:
            return
        max_possible_min = min(
            [t["score"] for t in picked] + [candidates[start]["score"]]
        )
        upper_bound = (
            current_score
            + sum(candidates[start + k]["score"] for k in range(rem))
            + 0.35 * max_possible_min
            + max_weakness_slack
        )
        if upper_bound <= threshold():
            return

        for idx in range(start, n - rem + 1):
            cand = candidates[idx]
            if not cand["identities"].isdisjoint(used):
                continue
            picked.append(cand)
            dfs(idx + 1, picked, used | cand["identities"], current_score + cand["score"])
            picked.pop()

    dfs(0, [], set(), 0.0)
    return [ordered for _, ordered in top_results]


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
    """返回前 top_k 套全局最优无冲突多队方案（供最后一间未满星时切换备选方案重试）。"""
    if team_count not in (2, 3):
        raise ValueError(f"team_count 必须为 2 或 3，收到：{team_count}")

    active_meta = meta if meta is not None else load_challenge_meta()
    mapping = name_map if name_map is not None else load_character_name_map()
    asset_root = Path(assets_dir) if assets_dir is not None else None

    pool: list[dict[str, Any]] = []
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
        base_score = investment_score(char, char_key=key, role=role, meta=active_meta)
        pool.append(
            {
                "key": key,
                "identity": _identity_group(key, char),
                "role": role,
                "path": (char.get("path") or "").strip(),
                "element": (char.get("element") or "").strip(),
                "level": int(char.get("level") or 0),
                "base_score": base_score,
                "mode_score": base_score + _mode_bonus(key, char, mode, active_meta),
                "char": char,
            }
        )

    eligible = [c for c in pool if c["level"] >= min_level]
    if len({c["identity"] for c in eligible}) < team_count * 4:
        eligible = pool

    if len({c["identity"] for c in eligible}) < team_count:
        raise RuntimeError(f"可用角色不足，无法为 {mode} 构建 {team_count} 支队伍")

    candidates = _generate_candidate_teams(
        eligible, mode, active_meta, stage_context=stage_context, team_count=team_count
    )
    ranked_solutions = _solve_disjoint_teams(
        candidates, team_count, mode, stage_context=stage_context, top_k=max(1, top_k)
    )
    if ranked_solutions:
        best = ranked_solutions[0]
        for idx, team_info in enumerate(best, 1):
            log.info(
                f"[{mode}] 自动配队 第{idx}队（{team_info['archetype']}，评分 {team_info['score']:.1f}）："
                f"{[m['key'] for m in team_info['members']]}"
            )
        return [
            [_format_challenge_team(team_info["members"]) for team_info in solution]
            for solution in ranked_solutions
        ]

    used_identities: set[str] = set()
    raw_teams: list[list[dict[str, Any]]] = [[] for _ in range(team_count)]
    ordered = sorted(eligible, key=lambda c: -c["mode_score"])
    for _slot in range(4):
        for idx in range(team_count):
            for c in ordered:
                if c["identity"] not in used_identities:
                    raw_teams[idx].append(c)
                    used_identities.add(c["identity"])
                    break
    teams = [_format_challenge_team(members) for members in raw_teams]
    if any(not t for t in teams):
        raise RuntimeError(f"未能为 {mode} 凑齐 {team_count} 支有效队伍")
    return [teams]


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


def read_stage_context() -> StageContext:
    """在深渊关卡详情/编队页安全 OCR 读取当期环境 Buff 文案，读取失败时返回空上下文。"""
    try:
        from module.automation import auto
        auto.take_screenshot(crop=(0.05, 0.12, 0.90, 0.72))
        auto.perform_ocr()
        texts = [text for _, (text, _) in (auto.ocr_result or []) if text]
        buff_text = " ".join(texts)
        return StageContext(buff_text=buff_text)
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
    # 不接受部分失败写出的未完成导出（complete=False）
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


def load_exported_characters(
    cfg,
    *,
    export_path: str | Path | None = None,
    exporter=None,
) -> list[dict[str, Any]]:
    """读取 characters.json；按账号隔离缓存，校验导出完整性并透传致命异常。"""
    uid = _current_account_uid(cfg)
    if export_path is not None:
        target = Path(export_path)
    else:
        base = Path(paths.characters_path())
        if uid is not None:
            target = base.parent / f"characters.{uid}.json"
        elif _is_multi_account_enabled():
            log.warning("自动配队：多账号模式下未能确认当前绑定账号 UID，不复用共享角色缓存")
            return []
        else:
            target = base

    auto_export = bool(cfg.get_value("challenge_auto_team_auto_export_enable", True))
    refresh_days = int(cfg.get_value("challenge_auto_team_refresh_days", 7) or 0)

    previous_valid: dict[str, Any] | None = None
    data = None
    if target.is_file():
        try:
            loaded = _load_json_file(target)
            if _is_valid_export_payload(loaded, uid):
                data = loaded
                previous_valid = loaded
            elif isinstance(loaded, dict) and loaded.get("complete") is False:
                log.warning("自动配队：本地角色面板为未完成导出（complete=false），不作为完整角色池使用")
        except (OSError, json.JSONDecodeError) as error:
            log.warning(f"读取角色面板缓存失败：{error}")
            data = None

    needs_export = data is None or _is_iso_stale(data.get("exported_at"), refresh_days)
    if needs_export and auto_export:
        log.info("自动配队：角色面板数据缺失、未完成或已过期，开始自动导出角色 Box")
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
                log.warning("自动配队：本次角色面板导出不完整或归属校验失败，回退至同账号上次完整缓存或手动配队")
                data = previous_valid
        except FATAL_GAME_ERRORS:
            raise
        except Exception as error:
            log.warning(f"自动导出角色面板失败，将尝试使用同账号上次完整缓存或手动配队：{error}")
            data = previous_valid

    if not _is_valid_export_payload(data, uid):
        return []
    return list(data["characters"])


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
):
    """为深渊模式返回 (team1, team2, team3)；未开启自动配队或可恢复失败时安全回退手动配队，致命异常向上透传。"""
    if not cfg.get_value("challenge_auto_team_enable", False):
        return fallback_team1, fallback_team2, fallback_team3

    try:
        characters = load_exported_characters(cfg, export_path=export_path, exporter=exporter)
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
