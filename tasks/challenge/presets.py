"""逐光捡金游戏内「预设编队」的数据模型、校验与解析。"""

from __future__ import annotations

from copy import deepcopy
import re
from typing import Iterable, Mapping, Sequence


VALID_TECHNIQUE_COUNTS = (-1, 0, 1, 2)
MAX_TEAM_SLOTS = 4
TRAILBLAZER_PREFIXES = ("Stelle", "Caelum")

_NAME_DOT_RE = re.compile(r"(?<=[\u4e00-\u9fff])[?？.．・•‧∙](?=[\u4e00-\u9fff])")
_NOISE_EDGES_RE = re.compile(
    r"^[\s✦✧★☆•·.,:;!?/\\|<>()\[\]{}✎✏️+\-：，、。；！？（）【】《》“”‘’]+|"
    r"[\s✦✧★☆•·.,:;!?/\\|<>()\[\]{}✎✏️+\-：，、。；！？（）【】《》“”‘’]+$"
)


def normalize_preset_ocr_text(text: str) -> str:
    """统一清洗预设编队扫描与运行时选队的 OCR 文本（去首尾标点/图标并规范汉字间中点）。"""
    cleaned = _NOISE_EDGES_RE.sub("", str(text or "").strip())
    return _NAME_DOT_RE.sub("·", cleaned).strip()


def is_trailblazer_id(character_id: str) -> bool:
    return isinstance(character_id, str) and character_id.startswith(TRAILBLAZER_PREFIXES)


def _default_known_character_ids() -> frozenset[str]:
    try:
        from module.localization import get_raw_character_names
        return frozenset(get_raw_character_names().keys())
    except Exception:
        return frozenset()


class PresetTeam(list):
    """已解析的游戏内预设编队，保持与 ``[[角色, 秘技次数], ...]`` 列表兼容。"""

    def __init__(self, name: str, members: Sequence[Sequence] = (), *, missing: bool = False):
        super().__init__([[str(slot[0]).strip(), slot[1]] for slot in members])
        self.name = str(name or "").strip()
        self.missing = bool(missing)

    def __repr__(self) -> str:
        return f"PresetTeam(name={self.name!r}, members={list.__repr__(self)}, missing={self.missing!r})"


def compact_preset_members(raw_slots: Sequence[Sequence]) -> list[list]:
    """保留 1~4 号位真实站位顺序，仅裁去尾部完全未配置（空名且不放秘技）的槽位。"""
    slots: list[list] = []
    for item in list(raw_slots)[:MAX_TEAM_SLOTS]:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            continue
        character = str(item[0] or "").strip()
        technique = item[1]
        slots.append([character, technique])
    while len(slots) > 1 and not slots[-1][0] and slots[-1][1] == 0:
        slots.pop()
    if not slots:
        slots.append(["", 0])
    return slots


def normalize_preset_library(raw) -> list[dict]:
    """宽容读取配置中的预设编队库，供界面展示与编辑。"""
    if not isinstance(raw, (list, tuple)):
        return []
    result: list[dict] = []
    for entry in raw:
        if not isinstance(entry, Mapping):
            continue
        name = str(entry.get("name", "") or "").strip()
        raw_members = entry.get("members", ())
        members: list[list] = []
        if isinstance(raw_members, (list, tuple)):
            for slot in raw_members[:MAX_TEAM_SLOTS]:
                if isinstance(slot, (list, tuple)) and len(slot) == 2:
                    character = str(slot[0] or "").strip()
                    technique = slot[1] if isinstance(slot[1], int) and not isinstance(slot[1], bool) and slot[1] in VALID_TECHNIQUE_COUNTS else 0
                    members.append([character, technique])
        item = {"name": name, "members": compact_preset_members(members)}
        slot_num = entry.get("slot")
        if isinstance(slot_num, int) and not isinstance(slot_num, bool) and slot_num > 0:
            item["slot"] = slot_num
        result.append(item)
    return result


_ERROR_TEMPLATES = {
    "invalid_entry": "预设编队格式无效。",
    "empty_name": "预设编队名称不能为空。",
    "invalid_slots_count": "预设编队「{name}」需要包含 1 至 4 个槽位。",
    "invalid_slot_format": "预设编队「{name}」的槽位格式无效。",
    "invalid_member_or_technique": "预设编队「{name}」的成员或秘技配置无效。",
    "duplicate_member_in_preset": "预设编队「{name}」内不能重复配置同一角色。",
    "too_many_starters": "预设编队「{name}」只允许一名角色配置为“秘技 / 开怪”。",
    "duplicate_preset_name": "预设编队名称「{name}」重复，请保持与游戏内唯一的名称。",
    "team_unselected": "{prefix}队伍{index}未选择预设编队。",
    "team_missing": "{prefix}队伍{index}指定的预设编队「{name}」不存在，请先在预设编队库中添加。",
    "team_duplicate_preset": "{prefix}出战队伍不能重复选择同一预设编队「{name}」。",
    "team_duplicate_character": "{prefix}出战预设编队之间存在重复角色：{character}。",
}


def format_preset_error(code: str, params: Mapping | None = None) -> str:
    """将结构化校验错误码格式化为中文说明。"""
    return _ERROR_TEMPLATES[code].format(**(params or {}))


def validate_preset_entry_detail(entry: Mapping) -> tuple[str, dict] | None:
    """校验单条预设编队定义，合法返回 None，否则返回 ``(错误码, 参数字典)``。"""
    if not isinstance(entry, Mapping):
        return ("invalid_entry", {})
    name = str(entry.get("name", "") or "").strip()
    if not name:
        return ("empty_name", {})
    members = entry.get("members")
    if not isinstance(members, (list, tuple)) or not 1 <= len(members) <= MAX_TEAM_SLOTS:
        return ("invalid_slots_count", {"name": name})
    seen_characters: set[str] = set()
    starters = 0
    for slot in members:
        if not isinstance(slot, (list, tuple)) or len(slot) != 2:
            return ("invalid_slot_format", {"name": name})
        character, technique = slot
        if not isinstance(character, str) or isinstance(technique, bool) or technique not in VALID_TECHNIQUE_COUNTS:
            return ("invalid_member_or_technique", {"name": name})
        cleaned = character.strip()
        if cleaned:
            if cleaned in seen_characters:
                return ("duplicate_member_in_preset", {"name": name})
            seen_characters.add(cleaned)
        starters += technique == -1
    if starters > 1:
        return ("too_many_starters", {"name": name})
    return None


def validate_preset_entry(entry: Mapping) -> str | None:
    """校验单条预设编队定义，合法返回 None，否则返回中文错误原因。"""
    detail = validate_preset_entry_detail(entry)
    return None if detail is None else format_preset_error(*detail)


def validate_preset_library_detail(entries: Sequence[Mapping]) -> tuple[str, dict] | None:
    """校验整份预设编队库，返回 ``(错误码, 参数字典)`` 或 None。"""
    seen_names: set[str] = set()
    for entry in entries:
        detail = validate_preset_entry_detail(entry)
        if detail is not None:
            return detail
        name = str(entry["name"]).strip()
        if name in seen_names:
            return ("duplicate_preset_name", {"name": name})
        seen_names.add(name)
    return None


def validate_preset_library(entries: Sequence[Mapping]) -> str | None:
    """校验整份预设编队库，确保名称唯一且每条配置有效。"""
    detail = validate_preset_library_detail(entries)
    return None if detail is None else format_preset_error(*detail)


def find_preset_entry(library: Sequence[Mapping], name: str) -> dict | None:
    """按精确名称查找预设编队。"""
    target = str(name or "").strip()
    if not target:
        return None
    for entry in library:
        if isinstance(entry, Mapping) and str(entry.get("name", "") or "").strip() == target:
            return deepcopy(dict(entry))
    return None


def build_preset_team(library: Sequence[Mapping], name: str) -> PresetTeam:
    """将配置中的预设名称解析为运行时 ``PresetTeam`` 对象。"""
    target = str(name or "").strip()
    entry = find_preset_entry(library, target)
    if entry is None:
        return PresetTeam(target, (), missing=True)
    raw_members = entry.get("members", ())
    members = []
    if isinstance(raw_members, (list, tuple)):
        for slot in raw_members[:MAX_TEAM_SLOTS]:
            if isinstance(slot, (list, tuple)) and len(slot) == 2:
                members.append([str(slot[0] or "").strip(), slot[1]])
    return PresetTeam(target, members, missing=False)


def validate_preset_selection_detail(
    library: Sequence[Mapping],
    selected_names: Sequence[str],
    *,
    active_count: int,
    challenge_name: str = "",
) -> tuple[str, dict] | None:
    """校验某项挑战当前生效队伍（2 队或星启 3 队）所选的预设编队，返回 ``(错误码, 参数字典)``。"""
    prefix = f"{challenge_name}" if challenge_name else ""
    seen_presets: set[str] = set()
    seen_characters: set[str] = set()
    for index, raw_name in enumerate(selected_names[:active_count], 1):
        name = str(raw_name or "").strip()
        if not name:
            return ("team_unselected", {"prefix": prefix, "index": index})
        entry = find_preset_entry(library, name)
        if entry is None:
            return ("team_missing", {"prefix": prefix, "index": index, "name": name})
        entry_detail = validate_preset_entry_detail(entry)
        if entry_detail is not None:
            return entry_detail
        if name in seen_presets:
            return ("team_duplicate_preset", {"prefix": prefix, "name": name})
        seen_presets.add(name)
        for character, _ in entry.get("members", ()):
            cleaned = str(character or "").strip()
            if not cleaned:
                continue
            if cleaned in seen_characters:
                return ("team_duplicate_character", {"prefix": prefix, "character": cleaned})
            seen_characters.add(cleaned)
    return None


def validate_preset_selection(
    library: Sequence[Mapping],
    selected_names: Sequence[str],
    *,
    active_count: int,
    challenge_name: str = "",
) -> str | None:
    """校验某项挑战当前生效队伍（2 队或星启 3 队）所选的预设编队。"""
    detail = validate_preset_selection_detail(
        library, selected_names, active_count=active_count, challenge_name=challenge_name,
    )
    return None if detail is None else format_preset_error(*detail)


def validate_runtime_preset_teams(
    teams: Sequence[PresetTeam],
    *,
    challenge_name: str = "",
) -> None:
    """运行时校验已解析的 ``PresetTeam`` 列表，不合法直接抛出 ``ValueError``。"""
    prefix = f"{challenge_name}" if challenge_name else ""
    seen_presets: set[str] = set()
    seen_characters: set[str] = set()
    for index, team in enumerate(teams, 1):
        if not isinstance(team, PresetTeam):
            raise ValueError(f"{prefix}队伍{index}不是有效的预设编队配置")
        if not team.name:
            raise ValueError(f"{prefix}队伍{index}未选择预设编队")
        if team.missing:
            raise ValueError(f"{prefix}队伍{index}指定的预设编队「{team.name}」不存在")
        error = validate_preset_entry({"name": team.name, "members": list(team)})
        if error:
            raise ValueError(f"{prefix}队伍{index}：{error}")
        if team.name in seen_presets:
            raise ValueError(f"{prefix}不能重复使用同一预设编队「{team.name}」")
        seen_presets.add(team.name)
        for character, _ in team:
            cleaned = str(character or "").strip()
            if not cleaned:
                continue
            if cleaned in seen_characters:
                raise ValueError(f"{prefix}预设编队不能重复使用角色：{cleaned}")
            seen_characters.add(cleaned)


def format_preset_members_summary(
    members: Sequence[Sequence],
    character_names: Mapping[str, str] | None = None,
    *,
    empty_label: str = "{count} 槽位（仅按站位放秘技）",
) -> str:
    """生成预设编队的简洁人员摘要（供下拉框和设置卡展示）。"""
    mapping = character_names or {}
    labels = [
        mapping.get(str(slot[0]).strip(), str(slot[0]).strip())
        for slot in members
        if isinstance(slot, (list, tuple)) and len(slot) == 2 and str(slot[0] or "").strip()
    ]
    if labels:
        return " / ".join(labels)
    return empty_label.format(count=len(members))


def next_default_preset_name(existing_names: Iterable[str]) -> str:
    """返回下一个未占用的游戏默认编队名（队伍1、队伍2……）。"""
    taken = {str(name or "").strip() for name in existing_names}
    index = 1
    while f"队伍{index}" in taken:
        index += 1
    return f"队伍{index}"


def collect_existing_challenge_teams(config) -> list[list[list]]:
    """从现有三模式配队中提取去重后的有效队伍列表，便于一键导入预设库。"""
    unique: list[list[list]] = []
    seen: set[tuple[tuple[str, int], ...]] = set()
    for prefix in ("forgottenhall", "purefiction", "apocalyptic"):
        for index in (1, 2, 3):
            raw = config.get_value(f"{prefix}_team{index}", []) or []
            if not isinstance(raw, (list, tuple)) or not raw:
                continue
            members = []
            for slot in raw[:MAX_TEAM_SLOTS]:
                if isinstance(slot, (list, tuple)) and len(slot) == 2:
                    char = str(slot[0] or "").strip()
                    tech = slot[1]
                    if char and not isinstance(tech, bool) and tech in VALID_TECHNIQUE_COUNTS:
                        members.append([char, tech])
            if not members:
                continue
            signature = tuple((char, tech) for char, tech in members)
            if signature in seen:
                continue
            seen.add(signature)
            unique.append(members)
    return unique


def has_duplicate_preset_members(members: Sequence) -> bool:
    """检查单支编队的非空角色成员中是否存在重复角色 ID。"""
    seen: set[str] = set()
    for item in members:
        if isinstance(item, (list, tuple)) and len(item) == 2:
            cleaned = str(item[0] or "").strip()
        elif isinstance(item, str):
            cleaned = item.strip()
        else:
            continue
        if not cleaned:
            continue
        if cleaned in seen:
            return True
        seen.add(cleaned)
    return False


def _member_overlap_score(
    old_entry: Mapping,
    new_members: Sequence[str],
    known_ids: frozenset[str],
) -> tuple[int, float]:
    """计算旧预设与新扫描成员的重合人数与 Jaccard 相似度（兼容开拓者自定义昵称同号位）。"""
    old_slots = list(old_entry.get("members", ()))
    old_chars = {str(char or "").strip() for char, _ in old_slots if str(char or "").strip()}
    new_chars = {char for char in new_members if char}
    if not old_chars or not new_chars:
        return 0, 0.0
    overlap = len(old_chars & new_chars)
    for idx, new_char in enumerate(new_members):
        if not new_char or new_char in old_chars or new_char in known_ids:
            continue
        if idx < len(old_slots):
            old_char = str(old_slots[idx][0] or "").strip()
            if is_trailblazer_id(old_char) and old_char not in new_chars:
                overlap += 1
    union_size = len(old_chars | new_chars)
    return overlap, (overlap / union_size) if union_size else 0.0


def merge_synced_presets(
    existing_library: Sequence[Mapping],
    scanned_teams: Sequence[Mapping],
    *,
    complete: bool = True,
    known_character_ids: Iterable[str] | None = None,
) -> tuple[list[dict], dict[str, str]]:
    """将游戏内扫描出的编队合并进预设库，尽量保留既有秘技配置并追踪改名映射。

    scanned_teams 每项格式: ``{"name": str, "members": list[str], "slot": int (可选)}``
    或 ``members`` 为 ``[[char, tech], ...]``。
    当 ``complete=False``（不完整扫描）时，保留未被本次扫描覆盖的旧编队，避免漏扫误删配置；
    若被保留旧条目的 ``slot`` 与本次已确认扫描的 ``slot`` 冲突，清除该旧条目的过期 ``slot``。
    返回 ``(merged_library, renamed_map)``，其中 ``renamed_map`` 为 ``{旧编队名: 新编队名}``。
    """
    existing = normalize_preset_library(existing_library)
    known_ids = (
        frozenset(known_character_ids)
        if known_character_ids is not None
        else _default_known_character_ids()
    )

    candidates_raw: list[dict] = []
    name_counts: dict[str, int] = {}
    for raw in scanned_teams:
        if not isinstance(raw, Mapping):
            continue
        raw_name = str(raw.get("name", "") or "").strip()
        name_confirmed = bool(raw.get("name_confirmed", bool(raw_name)))
        slot_num = raw.get("slot")
        if not isinstance(slot_num, int) or isinstance(slot_num, bool) or slot_num <= 0:
            slot_num = None
        if not raw_name:
            if slot_num is None:
                continue
            name_confirmed = False

        raw_members = raw.get("members", ())
        member_names: list[str] = []
        if isinstance(raw_members, (list, tuple)):
            for item in raw_members[:MAX_TEAM_SLOTS]:
                if isinstance(item, (list, tuple)) and len(item) == 2:
                    member_names.append(str(item[0] or "").strip())
                elif isinstance(item, str):
                    member_names.append(item.strip())
        if not any(member_names) or has_duplicate_preset_members(member_names):
            continue

        if name_confirmed and raw_name:
            name_counts[raw_name] = name_counts.get(raw_name, 0) + 1

        candidates_raw.append({
            "raw_name": raw_name,
            "name_confirmed": name_confirmed,
            "slot": slot_num,
            "members": member_names,
            "name_collided": False,
        })

    # 若多支编队名称归一化后碰撞，仅保留能与既有同名条目唯一明确匹配的一支（或无既有条目冲突时的首支新增），
    # 并强制保留所有未被消费的旧条目，防止碰撞重名覆盖或误删其他旧编队。
    colliding_names = {name for name, count in name_counts.items() if count > 1}
    prepared: list[dict] = []
    if not colliding_names:
        prepared = candidates_raw
    else:
        kept_colliding: set[int] = set()
        for cname in colliding_names:
            group = [
                (idx, item) for idx, item in enumerate(candidates_raw)
                if item["name_confirmed"] and item["raw_name"] == cname
            ]
            old_same_name = next((entry for entry in existing if entry.get("name") == cname), None)
            if old_same_name is not None:
                old_has_members = any(
                    str(char or "").strip() for char, _tech in old_same_name.get("members", ())
                )
                scored = []
                for idx, item in group:
                    same_slot = int(item["slot"] is not None and old_same_name.get("slot") == item["slot"])
                    overlap, jaccard = _member_overlap_score(old_same_name, item["members"], known_ids)
                    scored.append(((overlap, jaccard, same_slot), idx))
                scored.sort(key=lambda pair: pair[0], reverse=True)
                best_overlap, _best_jaccard, best_same_slot = scored[0][0]
                has_evidence = best_overlap > 0 or (not old_has_members and best_same_slot > 0)
                no_other_evidence = len(scored) == 1 or scored[1][0] == (0, 0.0, 0)
                if has_evidence and no_other_evidence:
                    kept_colliding.add(scored[0][1])
            else:
                overlaps_existing = any(
                    (item["slot"] is not None and old_entry.get("slot") == item["slot"])
                    or _member_overlap_score(old_entry, item["members"], known_ids)[0] > 0
                    for _idx, item in group
                    for old_entry in existing
                )
                if not overlaps_existing:
                    kept_colliding.add(group[0][0])

        for idx, item in enumerate(candidates_raw):
            if item["name_confirmed"] and item["raw_name"] in colliding_names:
                if idx not in kept_colliding:
                    continue
                item = {**item, "name_collided": True}
            prepared.append(item)

    matched_existing: dict[int, int] = {}
    consumed_existing: set[int] = set()

    # Pass 1：同 slot 且同名，直接确认同一编队
    for scan_idx, item in enumerate(prepared):
        if item["slot"] is None or not item["name_confirmed"] or not item["raw_name"]:
            continue
        for old_idx, old_entry in enumerate(existing):
            if old_idx in consumed_existing:
                continue
            if old_entry.get("slot") == item["slot"] and old_entry.get("name") == item["raw_name"]:
                matched_existing[scan_idx] = old_idx
                consumed_existing.add(old_idx)
                break

    # Pass 2：结合 slot / 名称与成员重合度进行全局优先匹配，避免复用旧名、互换队名或链式改名时错配
    candidates: list[tuple[int, float, int, int, int, int]] = []
    for scan_idx, item in enumerate(prepared):
        if scan_idx in matched_existing:
            continue
        for old_idx, old_entry in enumerate(existing):
            if old_idx in consumed_existing:
                continue
            if item.get("name_collided") and old_entry.get("name") != item["raw_name"]:
                continue
            same_slot = item["slot"] is not None and old_entry.get("slot") == item["slot"]
            same_name = bool(item["name_confirmed"] and item["raw_name"] and old_entry.get("name") == item["raw_name"])
            if not same_slot and not same_name:
                continue
            overlap, jaccard = _member_overlap_score(old_entry, item["members"], known_ids)
            if overlap <= 0:
                continue
            candidates.append((overlap, jaccard, int(same_slot), int(same_name), -scan_idx, -old_idx))
    candidates.sort(reverse=True)
    for _overlap, _jaccard, _same_slot, _same_name, neg_scan_idx, neg_old_idx in candidates:
        scan_idx = -neg_scan_idx
        old_idx = -neg_old_idx
        if scan_idx in matched_existing or old_idx in consumed_existing:
            continue
        matched_existing[scan_idx] = old_idx
        consumed_existing.add(old_idx)

    # Pass 3：无成员重合但已确认同名（例如手动录入纯站位留空预设的首次同步）
    for scan_idx, item in enumerate(prepared):
        if scan_idx in matched_existing or item.get("name_collided") or not item["name_confirmed"] or not item["raw_name"]:
            continue
        for old_idx, old_entry in enumerate(existing):
            if old_idx in consumed_existing:
                continue
            if old_entry.get("name") == item["raw_name"]:
                matched_existing[scan_idx] = old_idx
                consumed_existing.add(old_idx)
                break

    # Pass 4：无成员重合但同 slot（例如同槽位整队改名，或未确认队名时按 slot 还原旧名）
    for scan_idx, item in enumerate(prepared):
        if scan_idx in matched_existing or item.get("name_collided") or item["slot"] is None:
            continue
        for old_idx, old_entry in enumerate(existing):
            if old_idx in consumed_existing:
                continue
            if old_entry.get("slot") == item["slot"]:
                matched_existing[scan_idx] = old_idx
                consumed_existing.add(old_idx)
                break

    merged: list[dict] = []
    seen_names: set[str] = set()
    scanned_slots: set[int] = set()
    renamed: dict[str, str] = {}

    for scan_idx, item in enumerate(prepared):
        raw_name = item["raw_name"]
        name_confirmed = item["name_confirmed"]
        slot_num = item["slot"]
        member_names = item["members"]

        old_idx = matched_existing.get(scan_idx)
        previous = existing[old_idx] if old_idx is not None else None
        if previous is not None:
            old_name = previous.get("name", "")
            if not name_confirmed and old_name:
                final_name = old_name
            else:
                final_name = raw_name or old_name
        else:
            final_name = raw_name or (f"队伍{slot_num}" if slot_num is not None else "")

        if not final_name or final_name in seen_names:
            continue
        if previous is not None:
            old_name = previous.get("name", "")
            if name_confirmed and old_name and old_name != final_name:
                renamed[old_name] = final_name

        # 优先按角色 ID 继承已配置的秘技次数；
        # 若旧配置该号位留空（仅按号位配秘技），或旧号位为开拓者 ID 而新识别为自定义昵称，按同号位继承
        prev_by_char: dict[str, int] = {}
        prev_by_index: dict[int, int] = {}
        prev_trailblazer_by_index: dict[int, tuple[str, int]] = {}
        if previous is not None:
            for idx, (prev_char, prev_tech) in enumerate(previous.get("members", ())):
                if prev_tech in VALID_TECHNIQUE_COUNTS:
                    if prev_char:
                        prev_by_char.setdefault(prev_char, prev_tech)
                        if is_trailblazer_id(prev_char):
                            prev_trailblazer_by_index[idx] = (prev_char, prev_tech)
                    else:
                        prev_by_index[idx] = prev_tech

        scanned_member_set = {char for char in member_names if char}
        slots: list[list] = []
        has_starter = False
        for idx, char in enumerate(member_names):
            if char and char in prev_by_char:
                tech = prev_by_char[char]
            elif idx in prev_by_index:
                tech = prev_by_index[idx]
            elif (
                char
                and idx in prev_trailblazer_by_index
                and char not in known_ids
                and prev_trailblazer_by_index[idx][0] not in scanned_member_set
            ):
                tech = prev_trailblazer_by_index[idx][1]
            else:
                tech = 0
            if tech == -1:
                if has_starter:
                    tech = 0
                else:
                    has_starter = True
            slots.append([char, tech])

        # 新发现的编队默认将首位非空角色设为开怪位 (-1)，开箱即可使用
        if previous is None and not has_starter:
            for slot in slots:
                if slot[0]:
                    slot[1] = -1
                    break

        entry: dict = {"name": final_name, "members": compact_preset_members(slots)}
        if slot_num is not None:
            entry["slot"] = slot_num
            scanned_slots.add(slot_num)
        merged.append(entry)
        seen_names.add(final_name)

    if not complete or colliding_names:
        for idx, old_entry in enumerate(existing):
            if idx in consumed_existing:
                continue
            old_name = old_entry.get("name", "")
            if not old_name or old_name in seen_names:
                continue
            copied = deepcopy(old_entry)
            if copied.get("slot") in scanned_slots:
                copied.pop("slot", None)
            merged.append(copied)
            seen_names.add(old_name)

    return merged, renamed


def build_preset_rename_updates(config, renamed: Mapping[str, str]) -> dict:
    """根据 ``{旧编队名: 新编队名}`` 生成需要同步更新的三模式预设引用配置。"""
    if not renamed:
        return {}
    updates: dict = {}
    for prefix in ("forgottenhall", "purefiction", "apocalyptic"):
        for index in (1, 2, 3):
            key = f"{prefix}_preset_team{index}"
            current = str(config.get_value(key, "") or "").strip()
            if current in renamed:
                updates[key] = renamed[current]
    return updates


def build_manual_preset_updates(
    config,
    updated_library: Sequence[Mapping],
    renamed: Mapping[str, str] | None = None,
) -> dict:
    """构造手动编辑预设编队库后的待写入配置（含三模式改名引用同步）。"""
    updates: dict = {"challenge_preset_teams": deepcopy(list(updated_library))}
    if renamed:
        updates.update(build_preset_rename_updates(config, renamed))
    return updates


def build_synced_config_updates(
    config,
    scanned_teams: Sequence[Mapping],
    *,
    timestamp: int | None = None,
    complete: bool = True,
    known_character_ids: Iterable[str] | None = None,
) -> tuple[dict, list[dict]]:
    """根据扫描结果构造待写入配置字典（含改名同步与同步时间戳）。"""
    existing = config.get_value("challenge_preset_teams", [])
    merged, renamed = merge_synced_presets(
        existing,
        scanned_teams,
        complete=complete,
        known_character_ids=known_character_ids,
    )
    updates: dict = {"challenge_preset_teams": merged}
    if timestamp is not None:
        updates["challenge_preset_sync_timestamp"] = int(timestamp)
    if renamed:
        updates.update(build_preset_rename_updates(config, renamed))
    return updates, merged

